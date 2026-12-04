# Copyright (c) 2026 Frances Angelica V. Tomales. All rights reserved.
# This source code is for educational/portfolio use only.
# Commercial use is strictly prohibited without written permission.
"""Tamper-evident audit log.

Every AuditLog row stores `entry_hash = SHA-256(prev_hash | clinic | timestamp | user | action | entity | entity_code | detail)` where
`prev_hash` is the previous row's hash in the SAME clinic. Editing or deleting a row in the middle breaks the chain and `verify_chain`
reports where. In-app updates/deletes of audit rows are refused. Limits (be honest in audits): someone with raw database access who
recomputes the whole chain, or deletes the newest rows, is not detected unless you also keep the latest hash somewhere else
(`scripts/verify_audit.py --anchor` prints it - store it with your backups). Rows from before this feature have no hash and are skipped.
"""
import hashlib
import re
from datetime import timezone

from sqlalchemy import event, select, text
from sqlalchemy.orm import Session, object_session

from .models import AuditLog


def _ts(ts) -> str:
    if ts.tzinfo is not None:
        ts = ts.astimezone(timezone.utc).replace(tzinfo=None)
    return ts.isoformat()


def compute_hash(prev: str, clinic: str, ts, username: str, action: str, entity: str, entity_code: str, detail: str) -> str:
    return hashlib.sha256("\x1f".join((prev, clinic, _ts(ts), username, action, entity, entity_code, detail)).encode()).hexdigest()


# Audit `entity` text -> model whose row says which patient the entry is about ("Patient" itself: the entity_code IS the patient).
_PATIENT_ENTITIES = {"Appointment": "Appointment", "Consultation": "Consultation", "Vitals": "Vitals", "Allergy": "Allergy",
                     "Charge": "Charge", "Payment": "Payment", "Insurance Claim": "InsuranceClaim", "Medication Order": "MedicationOrder"}
_PCODE = re.compile(r"\bP\d{3,}\b")


def _entity_table(entity: str):
    from sqlmodel import SQLModel
    name = _PATIENT_ENTITIES.get(entity)
    if not name:
        return None
    for m in SQLModel._sa_registry.mappers:
        if m.class_.__name__ == name:
            return m.class_.__table__
    return None


def patient_of(connection, clinic: str, entity: str, entity_code: str, detail: str = "") -> str:
    """Patient an audit entry concerns ('' if none). Core selects only (no ORM scope hook), so it also works inside a doctor's session."""
    if entity == "Patient":
        return entity_code or ""
    tbl = _entity_table(entity)
    if tbl is None or not entity_code:
        return ""
    got = connection.execute(select(tbl.c.patient_code).where(tbl.c.clinic_id == clinic, tbl.c.code == entity_code)).scalar()
    if got:
        return got
    m = _PCODE.search(detail or "")  # row already gone (a delete in the same flush): fall back to the patient named in the text
    return m.group(0) if m else ""


@event.listens_for(AuditLog, "before_insert")
def _chain(mapper, connection, row):
    t = AuditLog.__table__
    if not row.patient_code:
        row.patient_code = patient_of(connection, row.clinic_id, row.entity, row.entity_code, row.detail)
    if connection.dialect.name == "postgresql":  # serialise writers per clinic so the chain cannot fork
        connection.execute(text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": f"audit:{row.clinic_id}"})
    # Rows of ONE flush are not in the database yet when the next one is hashed: remember the newest hash per clinic on the session,
    # otherwise two audit lines committed together (e.g. status change + auto-created draft) both chain to the same parent = a fork
    # that verify_chain reports as tampering. Cleared after every flush / rollback (rows are then readable from the database).
    sess = object_session(row)
    inflight = sess.info.setdefault("_audit_inflight", {}) if sess is not None else {}
    last = inflight.get(row.clinic_id)
    if last is None:
        last = connection.execute(select(t.c.entry_hash).where(t.c.clinic_id == row.clinic_id, t.c.entry_hash != "")
                                  .order_by(t.c.id.desc()).limit(1)).scalar()
    row.prev_hash = last or ""
    row.entry_hash = compute_hash(row.prev_hash, row.clinic_id, row.timestamp, row.username, row.action, row.entity, row.entity_code,
                                  row.detail)
    if sess is not None:
        inflight[row.clinic_id] = row.entry_hash


@event.listens_for(Session, "after_flush_postexec")
def _flush_done(session, flush_context):
    session.info.pop("_audit_inflight", None)


@event.listens_for(Session, "after_soft_rollback")
def _rolled_back(session, previous_transaction):
    session.info.pop("_audit_inflight", None)


@event.listens_for(AuditLog, "before_update")
def _no_update(mapper, connection, row):
    raise PermissionError("Audit log entries are immutable")


@event.listens_for(AuditLog, "before_delete")
def _no_delete(mapper, connection, row):
    raise PermissionError("Audit log entries cannot be deleted")


def verify_chain(connection, clinic: str) -> dict:
    """Walk one clinic's chain. Returns {checked, ok, broken_at (row id) | None, reason, head (latest hash)}."""
    t = AuditLog.__table__
    rows = connection.execute(select(t).where(t.c.clinic_id == clinic, t.c.entry_hash != "").order_by(t.c.id)).all()
    prev, head, first = "", "", True
    for r in rows:
        m = r._mapping
        if not first and m["prev_hash"] != prev:
            return {"checked": len(rows), "ok": False, "broken_at": m["id"], "reason": "chain link broken (a row was removed or altered)", "head": head}
        want = compute_hash(m["prev_hash"], clinic, m["timestamp"], m["username"], m["action"], m["entity"], m["entity_code"], m["detail"])
        if want != m["entry_hash"]:
            return {"checked": len(rows), "ok": False, "broken_at": m["id"], "reason": "row content does not match its hash", "head": head}
        prev, head, first = m["entry_hash"], m["entry_hash"], False
    return {"checked": len(rows), "ok": True, "broken_at": None, "reason": "", "head": head}


def backfill_patient_codes(engine) -> int:
    """Fill `patient_code` on audit rows written before the column existed (idempotent; not hashed, so the chain stays valid)."""
    from sqlalchemy import update
    t = AuditLog.__table__
    n = 0
    with engine.begin() as conn:
        n += conn.execute(update(t).where(t.c.entity == "Patient", t.c.patient_code == "", t.c.entity_code != "")
                          .values(patient_code=t.c.entity_code)).rowcount or 0
        for ent in _PATIENT_ENTITIES:
            tbl = _entity_table(ent)
            if tbl is None:
                continue
            sub = select(tbl.c.patient_code).where(tbl.c.clinic_id == t.c.clinic_id, tbl.c.code == t.c.entity_code).scalar_subquery()
            n += conn.execute(update(t).where(t.c.entity == ent, t.c.patient_code == "", t.c.entity_code != "").values(patient_code=sub)).rowcount or 0
    return n
