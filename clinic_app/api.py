# Copyright (c) 2026 Frances Angelica V. Tomales. All rights reserved.
# This source code is for educational/portfolio use only.
# Commercial use is strictly prohibited without written permission.
"""REST API endpoints for CardiCue.

Provides JSON API for external integrations (EHR, lab systems, mobile apps).
Authentication via Bearer token (same AuthSession tokens used by the web UI).
"""
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, NamedTuple
from fastapi import FastAPI, Depends, HTTPException, Query
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from sqlalchemy import func
from sqlmodel import select

from .models import (Patient, Physician, Appointment, Consultation, Payment,
                     MedicationOrder, InventoryItem, Pharmacy, AuditLog, User, Role, AuthSession,
                     Service, Charge, Vitals, Allergy)
import logging
import time

from fastapi import Request
from fastapi.responses import JSONResponse

import hashlib
import os

from . import ratelimit
from .observability import capture, new_request_id
from .utils import has_permission

log = logging.getLogger("api")

security = HTTPBearer()


from .lookups import model_to_dict
from .scope import audit_visible_clause, resolve_physician_code, scope_for, set_scope
from .tenancy import set_clinic


class Caller(NamedTuple):
    user: User
    role: str
    physician_code: str


def create_api_app() -> FastAPI:
    app = FastAPI(title="CardiCue API", version="1.0.0")

    @app.middleware("http")
    async def _access_log(request: Request, call_next):
        rid = new_request_id()
        t0 = time.perf_counter()
        path = request.url.path
        is_api = path.startswith("/api/")
        # Rate limit ONLY the REST API. In single-port (prod) mode this app also serves the web UI (JS bundles, icons, pages), and throttling
        # those made the browser get HTTP 429 for its own files: the whole site crawled.
        if is_api:
            wait = ratelimit.api_ip.hit(ratelimit.client_ip(request))
            auth = request.headers.get("authorization")
            if not wait and auth:
                wait = ratelimit.api_token.hit(hashlib.sha256(auth.encode()).hexdigest()[:24])
            if wait:
                log.warning("rate limited %s %s", request.method, path)
                return JSONResponse({"detail": "Too many requests", "retry_after": wait}, status_code=429,
                                    headers={"Retry-After": str(wait), "X-Request-ID": rid})
        try:
            resp = await call_next(request)
        except Exception as exc:  # never leak internals to the client
            log.exception("unhandled error on %s %s", request.method, request.url.path)
            capture(exc)
            resp = JSONResponse({"detail": "Internal server error", "request_id": rid}, status_code=500)
        resp.headers["X-Request-ID"] = rid
        resp.headers.update({"X-Content-Type-Options": "nosniff", "X-Frame-Options": "SAMEORIGIN", "Referrer-Policy": "no-referrer",
                             "Permissions-Policy": "camera=(), microphone=(), geolocation=()"})
        if path.startswith("/api/"):
            resp.headers["Cache-Control"] = "no-store"  # PHI must not sit in shared caches
        if os.environ.get("FORCE_HTTPS") == "1":
            resp.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        if is_api or resp.status_code >= 500:  # no access-log line for every static file of the web UI
            log.info("%s %s -> %s", request.method, request.url.path, resp.status_code,
                     extra={"ctx": {"ms": round((time.perf_counter() - t0) * 1000, 1)}})
        return resp

    def get_session():
        from reflex.model import get_engine
        from sqlmodel import Session
        engine = get_engine()
        with Session(engine) as session:
            yield session

    async def get_caller(
        credentials: HTTPAuthorizationCredentials = Depends(security),
        session=Depends(get_session),
    ) -> Caller:
        """Who is calling: validates the token, activates the caller's clinic AND record-level scope for every later query of this request."""
        token = credentials.credentials
        sess = session.exec(select(AuthSession).where(AuthSession.token == token)).first()
        if not sess or sess.expires_at < datetime.now(timezone.utc):
            raise HTTPException(status_code=401, detail="Invalid or expired token")
        user = session.get(User, sess.user_id)
        if not user or not user.is_active:
            raise HTTPException(status_code=401, detail="User inactive or not found")
        from .models import Clinic
        clinic = session.exec(select(Clinic).where(Clinic.code == user.clinic_id)).first()
        if not clinic or clinic.status != "Active":
            raise HTTPException(status_code=403, detail="Clinic account is not active")
        role = session.get(Role, user.role_id) if user.role_id else None
        role_name = role.name if role else ""
        set_clinic(user.clinic_id)  # every later query in this request is scoped to the caller's clinic
        phys = resolve_physician_code(session, user) if role_name == "doctor" else ""
        set_scope(scope_for(role_name, phys))  # doctors: only their own patients (always set, never inherited)
        return Caller(user, role_name, phys)

    def require(permission: str):
        """Dependency: the caller's ROLE must hold `permission` (same table as the web UI, utils.PERMISSIONS)."""
        async def dep(caller: Caller = Depends(get_caller)) -> Caller:
            if not has_permission(caller.role, permission):
                raise HTTPException(status_code=403, detail="Your role may not access this resource")
            return caller
        return dep

    def model_list(session, model, page: int = 1, page_size: int = 50, where=None):
        cnt, q = select(func.count()).select_from(model), select(model)
        if where is not None:  # e.g. the audit trail, narrowed to what this role may see
            cnt, q = cnt.where(where), q.where(where)
        total = session.exec(cnt).one()  # a COUNT, not len() of every row
        items = session.exec(q.order_by(model.id).offset((page - 1) * page_size).limit(page_size)).all()
        return {"items": [model_to_dict(i) for i in items], "total": total, "page": page, "page_size": page_size}

    @app.get("/health")
    async def health():
        return {"status": "ok"}  # liveness: the process is up

    @app.get("/ready")
    async def ready():
        """Readiness: can we reach the database? Use this for load balancer / orchestrator checks."""
        from reflex.model import get_engine
        from sqlalchemy import text
        try:
            with get_engine().connect() as c:
                c.execute(text("SELECT 1"))
        except Exception:
            log.exception("readiness check failed")
            return JSONResponse({"status": "unavailable"}, status_code=503)
        return {"status": "ready"}

    # Plain `def` handlers: FastAPI runs them in a worker thread, so a database read never blocks the event loop (the web UI shares it).
    for path, model, perm in (("patients", Patient, "patients.read"), ("physicians", Physician, "physicians.read"),
                              ("appointments", Appointment, "appointments.read"), ("payments", Payment, "payments.read"),
                              ("inventory", InventoryItem, "inventory.read"), ("services", Service, "services.read"),
                              ("charges", Charge, "charges.read"), ("vitals", Vitals, "vitals.read"), ("allergies", Allergy, "allergies.read"),
                              ("consultations", Consultation, "consultations.read"),
                              ("medication-orders", MedicationOrder, "medication_orders.read"), ("audit-log", AuditLog, "audit_entries.read")):
        def make(model=model, perm=perm):
            def listing(page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=100),
                        caller: Caller = Depends(require(perm)), session=Depends(get_session)):
                where = audit_visible_clause(caller.role, caller.user.username) if model is AuditLog else None
                return model_list(session, model, page, page_size, where)
            return listing
        app.get(f"/api/v1/{path}")(make())

    @app.get("/api/v1/patients/{code}")
    def get_patient(code: str, caller: Caller = Depends(require("patients.read")), session=Depends(get_session)):
        item = session.exec(select(Patient).where(Patient.code == code)).first()
        if not item:  # also what a doctor gets for somebody else's patient: no hint that the record exists
            raise HTTPException(status_code=404, detail="Patient not found")
        return model_to_dict(item)

    @app.get("/api/v1/patients/{code}/balance")
    def patient_balance(code: str, caller: Caller = Depends(require("charges.read")), session=Depends(get_session)):
        from .lookups import patient_balance as balance_of
        if not session.exec(select(Patient).where(Patient.code == code)).first():
            raise HTTPException(status_code=404, detail="Patient not found")
        return {"patient_code": code, "balance": str(balance_of(session, code))}

    return app
