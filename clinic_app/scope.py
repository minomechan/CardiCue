# Copyright (c) 2026 Frances Angelica V. Tomales. All rights reserved.
# This source code is for educational/portfolio use only.
# Commercial use is strictly prohibited without written permission.
"""Record-level access control ("need to know") for doctors.

Roles alone (`utils.PERMISSIONS`) only say WHICH TABLES a role may read or write. They never said WHICH ROWS, so any doctor could open,
edit or bill every patient in the clinic. This module adds the missing row-level rule, enforced centrally in the ORM exactly like
tenant isolation (`tenancy.py`), so no list, picker, drawer, search, PDF, assistant answer or REST call can forget to apply it.

A doctor's *panel* = the patients that have a care relationship with that doctor:
    * an appointment booked with the doctor (any status), or
    * a consultation written by the doctor, or
    * the doctor is the patient's attending physician.

What a scoped doctor can see / change:
    Patient                                               only panel patients
    Appointment, Consultation                             only the doctor's own rows (other doctors' notes stay private)
    Vitals, Allergy, MedicationOrder, Charge, Payment,    only rows of panel patients (clinical safety data is shared inside the panel)
    InsuranceClaim (anything with a `patient_code`)
    Writes                                                a new / changed row must belong to a panel patient, and an Appointment,
                                                          Consultation or MedicationOrder must carry the doctor's own physician_code.
Everything else (admin, nurse) is unrestricted by this module; their table-level permissions still apply.

The active scope is a ContextVar, set for every event by `TenantMiddleware` and for every request by the API auth dependency.
`None` = unrestricted (system jobs, admin, non-doctor roles). A doctor whose login is not linked to a physician record gets an
EMPTY scope: sees nothing, writes nothing (fail closed) - EXCEPT in a one-doctor clinic, where the single physician record is used
(resolve_physician_code), so a broken link cannot black out the whole clinical side.
"""
import contextvars
import logging
from contextlib import contextmanager
from dataclasses import dataclass

from sqlalchemy import event, or_, select
from sqlalchemy.orm import Session as _Session, with_loader_criteria

from .tenancy import TenantBase, _NOBODY, _clinic

log = logging.getLogger("access")

SCOPED_ROLES = frozenset({"doctor"})
_NONE_CODE = "__no_physician__"  # matches no real physician: the empty scope


class ScopeViolation(PermissionError):
    """A doctor tried to write a record that is not theirs / not their patient's."""


@dataclass(frozen=True)
class Scope:
    physician_code: str  # "" = login not linked to a physician: sees and writes nothing

    @property
    def code(self) -> str:
        return self.physician_code or _NONE_CODE

    @property
    def key(self) -> str:  # cache key part
        return "dr:" + self.code


_scope: contextvars.ContextVar = contextvars.ContextVar("care_scope", default=None)
DENY_ALL = Scope("")


def current_scope() -> Scope | None:
    return _scope.get()


def scope_key() -> str:
    """'' when unrestricted, else a stable key: include it in every cache key that holds patient data."""
    sc = _scope.get()
    return sc.key if sc else ""


def set_scope(sc: Scope | None):
    return _scope.set(sc)


def scope_for(role: str, physician_code: str) -> Scope | None:
    """The scope of a signed-in user: doctors are restricted, every other role is not (None)."""
    return Scope((physician_code or "").strip()) if role in SCOPED_ROLES else None


@contextmanager
def use_scope(sc: Scope | None):
    tok = _scope.set(sc)
    try:
        yield
    finally:
        _scope.reset(tok)


def resolve_physician_code(s, user) -> str:
    """Physician record a doctor login belongs to: the explicit link, else (older accounts) the physician with the same full name."""
    code = (getattr(user, "physician_code", "") or "").strip()
    if code:
        return code
    from .models import Physician
    name = " ".join((user.full_name or "").lower().replace("dr.", " ").replace("dr ", " ").split())
    if not name:
        return ""
    phys = s.execute(select(Physician).where(Physician.clinic_id == user.clinic_id)).scalars().all()
    hits = [p.code for p in phys
            if " ".join(f"{p.first_name} {p.middle_name} {p.last_name}".lower().split()) == name
            or " ".join(f"{p.first_name} {p.last_name}".lower().split()) == name]
    if len(hits) == 1:
        return hits[0]
    if not hits and len(phys) == 1 and _only_doctor_login(s, user):
        # RBAC audit #2: a one-doctor clinic must not lose its whole clinical side because the login <-> physician link (or the
        # spelling of the name) is off. The clinic's single physician record can only be this doctor's.
        return phys[0].code
    return ""  # ambiguous or none -> not linked (fail closed)


def _only_doctor_login(s, user) -> bool:
    """True when `user` is the clinic's only active doctor login (no second doctor to confuse the single physician record with)."""
    from .models import Role, User
    rid = s.execute(select(Role.id).where(Role.name == "doctor")).scalars().first()
    if rid is None:
        return False
    n = len(s.execute(select(User.id).where(User.clinic_id == user.clinic_id, User.role_id == rid, User.is_active == True)).scalars().all())  # noqa: E712
    return n <= 1


# ---------------------------------------------------------------------------------------------------------------- the rules --
def _tables():
    from .models import Appointment, Consultation, Patient
    return Appointment.__table__, Consultation.__table__, Patient.__table__


def panel_selects(pc: str, cid: str) -> tuple:
    """Three CORE selects (not ORM entities, so the scope hook never recurses into them) yielding the panel's patient codes."""
    a, c, p = _tables()
    return (select(a.c.patient_code).where(a.c.clinic_id == cid, a.c.physician_code == pc),
            select(c.c.patient_code).where(c.c.clinic_id == cid, c.c.physician_code == pc),
            select(p.c.code).where(p.c.clinic_id == cid, p.c.attending_physician_code == pc))


def _in_panel(col, pc: str, cid: str):
    """`col IN (appointments UNION consultations UNION attending)`: ONE compound subquery the database evaluates once, instead of
    three OR'd subqueries (measured on 5,000 patients / 115k rows: Appointment list 66 -> 18 ms, Patient list 73 -> 33 ms, COUNT 61 -> 36 ms)."""
    a, c, p = panel_selects(pc, cid)
    return col.in_(a.union(c, p).scalar_subquery())


def panel_codes(session, sc: Scope, cid: str | None = None) -> set[str]:
    """The panel as a set of patient codes (one UNION query on the session's connection)."""
    cid = cid or _clinic.get() or _NOBODY
    qs = panel_selects(sc.code, cid)
    with session.no_autoflush:
        rows = session.connection().execute(qs[0].union(qs[1], qs[2])).all()
    return {r[0] for r in rows}


def is_in_panel(session, patient_code: str) -> bool:
    sc = _scope.get()
    return sc is None or patient_code in panel_codes(session, sc)


_OWN_ROWS = ("Appointment", "Consultation")  # a doctor sees only their own rows of these
_OWN_WRITES = ("Appointment", "Consultation", "MedicationOrder")  # ... and may only write rows that carry their own physician_code
_RULED: list = []


def _ruled_models() -> list:
    """Tenant tables that hold patient data (a `patient_code` column, or the Patient table itself)."""
    if not _RULED:
        from sqlmodel import SQLModel
        _RULED.extend(m.class_ for m in SQLModel._sa_registry.mappers
                      if issubclass(m.class_, TenantBase) and m.class_.__name__ != "AuditLog"  # the audit trail has its own rule (audit_row_visible)
                      and (hasattr(m.class_, "patient_code") or m.class_.__name__ == "Patient"))
    return _RULED


_CRIT_CACHE: dict[tuple, tuple] = {}


def criteria(sc: Scope, cid: str) -> tuple:
    """with_loader_criteria options that restrict every query on patient data to what the doctor may see.
    They depend only on (doctor, clinic), so they are built once and reused for every statement (building ~10 of them per query cost ~1.5 ms)."""
    key = (sc.code, cid)
    hit = _CRIT_CACHE.get(key)
    if hit is not None:
        return hit
    pc, out = sc.code, []
    for m in _ruled_models():
        name = m.__name__
        if name == "Patient":
            where = _in_panel(m.code, pc, cid)
        elif name in _OWN_ROWS:
            where = m.physician_code == pc
        else:
            where = _in_panel(m.patient_code, pc, cid)
        out.append(with_loader_criteria(m, where, include_aliases=True))
    if len(_CRIT_CACHE) > 500:
        _CRIT_CACHE.clear()
    _CRIT_CACHE[key] = res = tuple(out)
    return res


@event.listens_for(_Session, "do_orm_execute")
def _scope_reads(state):
    sc = _scope.get()
    if sc is None or state.is_column_load or state.is_relationship_load:
        return
    state.statement = state.statement.options(*criteria(sc, _clinic.get() or _NOBODY))


@event.listens_for(_Session, "before_flush")
def _guard_writes(session, flush_context, instances):
    sc = _scope.get()
    if sc is None:
        return
    ruled = tuple(_ruled_models())
    touched = [o for o in list(session.new) + list(session.dirty) if isinstance(o, ruled)]
    if not touched:
        return
    panel = None
    for o in touched:
        name = type(o).__name__
        if name == "Patient":  # a doctor never creates patients; an edit can only reach a panel patient (the load was scoped)
            if o in session.new:
                raise ScopeViolation("Doctors cannot register patients.")
            continue
        if name in _OWN_WRITES and getattr(o, "physician_code", "") != sc.code:
            log.warning("scope violation: %s written with physician_code=%r by %s", name, getattr(o, "physician_code", ""), sc.code)
            raise ScopeViolation("You can only record visits, notes and orders under your own name.")
        code = getattr(o, "patient_code", "")
        if code:
            if panel is None:
                panel = panel_codes(session, sc)
            if code not in panel:
                log.warning("scope violation: %s for patient outside the panel of %s", name, sc.code)
                raise ScopeViolation("This patient is not one of your patients (no appointment or consultation with you yet).")


# ------------------------------------------------------------------------------------------------------- audit trail visibility --
# RBAC audit #6: doctors and nurses may read the audit trail (a billing / medication discrepancy in rush hour should not wait for the
# admin) - but only what concerns their own work. Nurse (clinic-wide role): own actions + clinical / billing entries, never other people's
# sign-ins or account administration. Doctor (panel-scoped): own actions + what ANYONE did to their patients' shared clinical data
# (orders, vitals, allergies, charges, payments, claims, the patient record) + any edit of their OWN appointments - via AuditLog.patient_code.
# Never other doctors' consultation notes or appointments (those stay private, exactly as in scope.criteria).
# ONE rule used by the web page (states/audit.py, python) and the REST API / assistant (SQL) so the two can never drift apart.
AUDIT_HIDDEN_FROM_NURSE = ("User", "Role", "Invite", "Clinic", "Session", "Account", "Consultation")  # + the doctor's notes: entry details can quote them
AUDIT_SIGNIN_ACTIONS = ("LOGIN", "LOGOUT")
AUDIT_PANEL_ENTITIES = ("Patient", "Vitals", "Allergy", "Medication Order", "Charge", "Payment", "Insurance Claim")


def audit_doctor_context(session, sc: "Scope | None" = None) -> tuple[frozenset, frozenset]:
    """(panel patient codes, own appointment codes) of the current doctor: what `audit_row_visible` needs for the doctor rule."""
    sc = sc or _scope.get()
    if sc is None or not sc.physician_code:
        return frozenset(), frozenset()
    cid = _clinic.get() or _NOBODY
    a = _tables()[0]
    with session.no_autoflush:
        own = session.connection().execute(select(a.c.code).where(a.c.clinic_id == cid, a.c.physician_code == sc.code)).all()
    return frozenset(panel_codes(session, sc, cid)), frozenset(r[0] for r in own)


def audit_row_visible(role: str, me: str, username: str, entity: str, action: str, patient_code: str = "", entity_code: str = "",
                      panel: "frozenset | set | None" = None, own_appts: "frozenset | set | None" = None) -> bool:
    if role == "admin":
        return True
    if not me or role not in ("doctor", "nurse"):  # unknown viewer / role: fail closed
        return False
    if username == me:
        return True
    if role == "doctor":  # needs the doctor's panel (audit_doctor_context); without it: own actions only (fail closed)
        if action in AUDIT_SIGNIN_ACTIONS:
            return False
        if entity in AUDIT_PANEL_ENTITIES:
            return bool(panel) and bool(patient_code) and patient_code in panel
        return entity == "Appointment" and bool(own_appts) and entity_code in own_appts
    return entity not in AUDIT_HIDDEN_FROM_NURSE and action not in AUDIT_SIGNIN_ACTIONS


def audit_visible_clause(role: str, me: str):
    """SQLAlchemy WHERE clause equivalent of `audit_row_visible` (None = no restriction, False clause = nothing)."""
    from sqlalchemy import and_, false
    from .models import AuditLog as A
    if role == "admin":
        return None
    if not me or role not in ("doctor", "nurse"):
        return false()
    if role == "doctor":
        sc = _scope.get()
        if sc is None or not sc.physician_code:  # unlinked doctor: own actions only
            return A.username == me
        cid = _clinic.get() or _NOBODY
        ap = _tables()[0]
        own_appts = select(ap.c.code).where(ap.c.clinic_id == cid, ap.c.physician_code == sc.code)
        return or_(A.username == me,
                   and_(A.action.not_in(AUDIT_SIGNIN_ACTIONS), A.entity.in_(AUDIT_PANEL_ENTITIES), A.patient_code != "",
                        _in_panel(A.patient_code, sc.code, cid)),
                   and_(A.action.not_in(AUDIT_SIGNIN_ACTIONS), A.entity == "Appointment", A.entity_code.in_(own_appts)))
    return or_(A.username == me, and_(A.entity.not_in(AUDIT_HIDDEN_FROM_NURSE), A.action.not_in(AUDIT_SIGNIN_ACTIONS)))


# ------------------------------------------------------------------------------------------------------------ "Booked" slots --
# A doctor sees only their OWN appointments (scope.criteria), so a colleague's full day looked "Free" and a patient already booked with a
# colleague at the same time passed the clash check. These helpers answer ONLY "is something booked?" - never who, why or with what status.
# They use CORE selects on purpose (the ORM scope hook does not touch them) and still filter by clinic. Nothing here may return a patient,
# a reason or a visit type; callers show the word "Booked".
_DEAD_STATUS = ("Cancelled", "No Show")


def booked_counts(session, start, end) -> dict[tuple[str, str], int]:
    """{(physician_code, 'YYYY-MM-DD'): number of live bookings} for every doctor of the clinic between two dates (inclusive)."""
    a = _tables()[0]
    cid = _clinic.get() or _NOBODY
    out: dict[tuple[str, str], int] = {}
    with session.no_autoflush:
        rows = session.connection().execute(
            select(a.c.physician_code, a.c.date).where(a.c.clinic_id == cid, a.c.date >= start, a.c.date <= end,
                                                       a.c.status.not_in(_DEAD_STATUS))).all()
    for pc, d in rows:
        k = (pc, str(d))
        out[k] = out.get(k, 0) + 1
    return out


def patient_booked_at(session, patient_code: str, day, time: str, ignore_code: str = "") -> bool:
    """True if the patient already has a live booking at that date + time with ANY doctor (boolean only)."""
    a = _tables()[0]
    cid = _clinic.get() or _NOBODY
    q = select(a.c.code).where(a.c.clinic_id == cid, a.c.patient_code == patient_code, a.c.date == day, a.c.time == time,
                               a.c.status.not_in(_DEAD_STATUS))
    if ignore_code:
        q = q.where(a.c.code != ignore_code)
    with session.no_autoflush:
        return session.connection().execute(q.limit(1)).first() is not None
