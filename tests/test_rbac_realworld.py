"""Rush-hour RBAC rules: ONE nurse role (nurse + front desk + billing), delete is its own permission, status changes are separate from editing."""
import pytest
from clinic_app.utils import has_permission, PERMISSIONS, ROLES


@pytest.mark.parametrize("role,perm,ok", [
    # the merged nurse role covers reception, bedside and billing
    ("nurse", "patients.write", True), ("nurse", "appointments.write", True), ("nurse", "appointments.status", True),
    ("nurse", "vitals.write", True), ("nurse", "allergies.write", True),
    # RBAC audit #5: the doctor prescribes, the nurse only moves an order along (send / dispense / cancel)
    ("nurse", "medication_orders.write", False), ("nurse", "medication_orders.status", True), ("nurse", "medication_orders.read", True),
    ("nurse", "charges.write", True), ("nurse", "payments.write", True), ("nurse", "insurance_claims.write", True),
    ("nurse", "consultations.read", True), ("nurse", "consultations.write", False),
    # RBAC audit #6: clinical staff can check the trail (row-filtered in states/audit.py); writing it is nobody's job
    ("nurse", "audit_entries.read", True), ("doctor", "audit_entries.read", True), ("nurse", "audit_entries.write", False), ("doctor", "audit_entries.write", False),
    # status-only for doctors, who cannot book
    ("doctor", "appointments.status", True),
    # delete is NOT implied by write
    ("nurse", "patients.delete", False), ("nurse", "vitals.delete", False), ("nurse", "medication_orders.delete", False),
    ("nurse", "inventory.delete", False), ("nurse", "payments.delete", False), ("nurse", "insurance_claims.delete", False),
    ("doctor", "consultations.delete", False), ("doctor", "medication_orders.delete", False),
    # narrow, deliberate deletes (a mistaken booking; an unposted charge)
    ("nurse", "appointments.delete", True), ("doctor", "appointments.delete", True),
    # RBAC audit #3: financial deletes are admin-only (a mis-click in rush hour must not erase a bill; no second approver in a 2-person clinic)
    ("nurse", "charges.delete", False), ("doctor", "charges.delete", False), ("admin", "charges.delete", True),
    # doctors bill their own procedures at the point of care AND (RBAC audit #4) can take the payment when the nurse is with a patient
    ("doctor", "charges.write", True), ("doctor", "payments.write", True), ("doctor", "payments.delete", False),
    ("admin", "anything.delete", True),
])
def test_permission_table(role, perm, ok):
    assert has_permission(role, perm) is ok


def test_only_three_roles():
    assert ROLES == ["admin", "doctor", "nurse"] and set(PERMISSIONS) == set(ROLES)
    assert not has_permission("receptionist", "patients.read") and not has_permission("biller", "payments.read")


# ------------------------------------------------------------------------------------------------ idle logoff by role --
def test_idle_limit_is_longer_for_clinical_roles(monkeypatch):
    from clinic_app.tenant_middleware import idle_seconds
    for k in ("SESSION_IDLE_MINUTES", "SESSION_IDLE_MINUTES_CLINICAL", "SESSION_IDLE_MINUTES_ADMIN"):
        monkeypatch.delenv(k, raising=False)
    assert idle_seconds("nurse") == idle_seconds("doctor") == 120 * 60
    assert idle_seconds("admin") == 30 * 60
    monkeypatch.setenv("SESSION_IDLE_MINUTES", "45")  # the legacy single knob still wins for everyone
    assert idle_seconds("nurse") == idle_seconds("admin") == 45 * 60
    for bad in ("0", "-5", "", "  ", "oops", "nan", "inf"):  # nothing invalid can disable the logoff: back to 30 minutes
        monkeypatch.setenv("SESSION_IDLE_MINUTES", bad)
        assert idle_seconds("nurse") == idle_seconds("admin") == 30 * 60, bad


# ------------------------------------------------------------------------- one-doctor clinic: broken link never blacks out --
def _clinic_session(n_physicians, n_doctors, link=""):
    from sqlmodel import Session, SQLModel, create_engine
    from clinic_app.models import Physician, Role, User
    eng = create_engine("sqlite:///:memory:")
    SQLModel.metadata.create_all(eng)
    s = Session(eng)
    s.add(Role(name="doctor"))
    s.commit()
    rid = s.execute(__import__("sqlalchemy").select(Role.id)).scalars().first()
    for i in range(n_physicians):
        s.add(Physician(code=f"DR00{i + 1}", first_name=f"Real{i}", last_name="Name", specialization="GP", phone="09171234567"))
    users = [User(username=f"doc{i}", full_name=f"Totally Different {i}", role_id=rid, physician_code=link if i == 0 else "") for i in range(n_doctors)]
    s.add_all(users)
    s.commit()
    return s, users[0]


def test_single_doctor_clinic_falls_back_to_the_only_physician():
    from clinic_app.scope import resolve_physician_code
    from clinic_app.tenancy import use_clinic
    with use_clinic("default"):
        s, u = _clinic_session(n_physicians=1, n_doctors=1)
        assert resolve_physician_code(s, u) == "DR001"


def test_two_doctor_clinic_still_fails_closed_when_unlinked():
    from clinic_app.scope import resolve_physician_code
    from clinic_app.tenancy import use_clinic
    with use_clinic("default"):
        s, u = _clinic_session(n_physicians=2, n_doctors=2)
        assert resolve_physician_code(s, u) == ""
        s, u = _clinic_session(n_physicians=1, n_doctors=2)  # a second doctor login exists: guessing could mix two doctors up
        assert resolve_physician_code(s, u) == ""
        s, u = _clinic_session(n_physicians=2, n_doctors=1, link="DR002")  # an explicit link always wins
        assert resolve_physician_code(s, u) == "DR002"


# ------------------------------------------------------------------------------ review follow-ups: assistant audit + order flow --
def test_assistant_audit_view_is_row_filtered():
    from sqlmodel import Session, SQLModel, create_engine
    from clinic_app import assistant as A
    from clinic_app.models import AuditLog
    from clinic_app.tenancy import use_clinic
    eng = create_engine("sqlite:///:memory:")
    SQLModel.metadata.create_all(eng)
    with use_clinic("default"), Session(eng) as s:
        for u, act, ent in (("nina", "CREATE", "Charge"), ("caguioa", "LOGIN", "Session"), ("caguioa", "UPDATE", "Consultation"), ("adm", "UPDATE", "User")):
            s.add(AuditLog(username=u, action=act, entity=ent, detail="x"))
        s.commit()
        tok = A.ACTOR.set("nina")
        try:
            txt = A.Live(s, "nurse", [], "audit", "", "").audit().text
        finally:
            A.ACTOR.reset(tok)
        assert txt.startswith("1 audit entries") and "caguioa" not in txt and "User" not in txt
        assert A.Live(s, "admin", [], "audit", "", "").audit().text.startswith("4 audit entries")
        tok = A.ACTOR.set("")  # unknown viewer: nothing
        try:
            assert A.Live(s, "doctor", [], "audit", "", "").audit().text.startswith("0 audit entries")
        finally:
            A.ACTOR.reset(tok)


def test_medication_order_state_machine():
    import types
    from datetime import date
    from sqlmodel import Session, SQLModel, create_engine
    from clinic_app.models import MedicationOrder, Pharmacy
    from clinic_app.states.pharmacy import OrderState
    from clinic_app.tenancy import use_clinic
    eng = create_engine("sqlite:///:memory:")
    SQLModel.metadata.create_all(eng)
    with use_clinic("default"), Session(eng) as s:
        s.add(MedicationOrder(code="MO1", patient_code="P1", physician_code="DR1", consultation_code="", medication="Aspirin", dosage="1", date=date.today(), status="Cancelled"))
        s.add(MedicationOrder(code="MO2", patient_code="P1", physician_code="DR1", consultation_code="", medication="Aspirin", dosage="1", date=date.today(), status="Dispensed"))
        s.commit()
        base = {"consultation_code": "", "patient_code": "P1", "medication": "Aspirin", "pharmacy_code": "PH1", "quantity": "1", "date": str(date.today())}
        chk = lambda code, st: OrderState._validate_extra(types.SimpleNamespace(), s, {**base, "status": st}, code)  # noqa: E731
        assert "status" in chk("MO1", "Dispensed") and "status" in chk("MO1", "Sent to Pharmacy")  # cancelled is final
        assert "status" not in chk("MO1", "Cancelled")
        assert "status" in chk("MO2", "Pending") and "status" in chk("MO2", "Sent to Pharmacy")  # dispensed never goes back
        assert "status" not in chk("MO2", "Cancelled")  # ... but can be cancelled (stock returns)


def test_nurse_can_read_physicians_but_not_edit():
    """Front desk books by who is on duty: reads the Physicians page (same page as Schedule Exceptions), never edits doctors."""
    from clinic_app.utils import has_permission as allowed
    assert allowed("nurse", "physicians.read")
    assert allowed("nurse", "schedule_exceptions.read")
    assert not allowed("nurse", "physicians.write")
    assert not allowed("nurse", "physicians.delete")
    assert not allowed("nurse", "schedule_exceptions.write")
