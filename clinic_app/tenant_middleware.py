# Copyright (c) 2026 Frances Angelica V. Tomales. All rights reserved.
# This source code is for educational/portfolio use only.
# Commercial use is strictly prohibited without written permission.
"""Per-event middleware: (1) activates the signed-in user's clinic for the event (see tenancy.py);
(2) activates the doctor's record-level scope (scope.py: a doctor only reaches their own patients);
(3) enforces an idle timeout - after the role's idle limit (clinical 120 min, admin 30; see idle_seconds) without any event or browser heartbeat the session is ended server-side,
the handler does NOT run, and the browser is sent to /login (HIPAA 'automatic logoff')."""
import logging
import math
import os
import time

from reflex.event import Event
from reflex.middleware import Middleware
from reflex.state import StateUpdate

from .states.auth import AuthState
from .scope import DENY_ALL, scope_for, set_scope
from .tenancy import set_clinic

log = logging.getLogger("auth")


def idle_seconds(role: str = "") -> float:
    """Idle limit in seconds for a role (never 0: the logoff cannot be switched off). RBAC audit #1: the nurse (rooming, vitals, billing window) and the doctor are
    constantly pulled away mid-task, so clinical roles get 120 min; admin (settings, audit log, user management) keeps the strict 30.
    SESSION_IDLE_MINUTES, when set (and a positive number), overrides every role; SESSION_IDLE_MINUTES_CLINICAL / _ADMIN override one group."""
    def mins(name: str, default: str) -> float:
        # only a finite number > 0 is accepted: blank, text, negative, 0, nan and inf all fall back to the default,
        # so a typo or an "off" value can never silently disable the automatic logoff
        try:
            v = float(os.environ.get(name, default).strip())
        except (ValueError, AttributeError):
            return float(default)
        return v if math.isfinite(v) and v > 0 else float(default)
    if "SESSION_IDLE_MINUTES" in os.environ:
        return mins("SESSION_IDLE_MINUTES", "30") * 60
    if role in ("doctor", "nurse"):
        return mins("SESSION_IDLE_MINUTES_CLINICAL", "120") * 60
    return mins("SESSION_IDLE_MINUTES_ADMIN", "30") * 60


def _end_session(token: str, username: str) -> None:
    import reflex as rx
    from sqlmodel import select
    from .models import AuthSession
    with rx.session() as s:
        for sess in s.exec(select(AuthSession).where(AuthSession.token == token)).all():
            s.delete(sess)
        s.commit()
    log.info("session ended after inactivity for user %s", username)


class TenantMiddleware(Middleware):
    async def preprocess(self, app, state, event):
        try:
            auth = await state.get_state(AuthState)
            limit, now = idle_seconds(auth.role), time.time()
            if auth.is_authed and limit and auth._last_active and now - auth._last_active > limit:
                try:
                    _end_session(auth.auth_token, auth.username)
                except Exception:
                    log.exception("could not delete idle session")
                auth.is_authed, auth.auth_token, auth.clinic_id = False, "", ""
                auth.username = auth.full_name = auth.role = ""
                auth._last_active = 0.0
                set_clinic(None)
                set_scope(DENY_ALL)
                toast = ("(() => (refs['__toast']?.[\"info\"](\"You were signed out after a period of inactivity.\")))")
                return StateUpdate(events=[Event(name="_call_function", payload={"function": toast, "callback": None}),
                                           Event(name="_redirect", payload={"path": "/login", "external": False, "popup": False,
                                                                           "replace": True})], final=True)
            set_clinic(auth.clinic_id if auth.is_authed else None)  # always set: never inherit a previous event's clinic
            # always set too: doctors are restricted to their own patients, signed-out events see nothing
            set_scope(scope_for(auth.role, auth._physician_code) if auth.is_authed else DENY_ALL)
            if auth.is_authed:
                auth._last_active = now
        except Exception:
            set_clinic(None)  # fail closed: queries match nothing, writes are refused
            set_scope(DENY_ALL)
        return None
