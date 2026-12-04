"""Void a charge (mistaken / duplicate bill): kept + audited, counts nowhere, can be re-billed, locked until reinstated."""
import types
from datetime import date
from decimal import Decimal

import pytest
from sqlmodel import Session, SQLModel, create_engine, select

from clinic_app import audit_integrity, documents, lookups  # noqa: F401  (audit_integrity registers the audit hooks, as seed.py does in the app)
from clinic_app.models import AuditLog, Appointment, Charge, Patient, Payment, Service
from clinic_app.states.billing import ChargeState
from clinic_app.tenancy import use_clinic
from clinic_app.utils import has_permission

TODAY = date.today()


@pytest.fixture
def s():
    eng = create_engine("sqlite:///:memory:")
    SQLModel.metadata.create_all(eng)
    with use_clinic("default"), Session(eng) as s:
        s.add(Patient(code="P001", first_name="A", last_name="B", dob=date(1990, 1, 1), gender="Female", phone="09171234567"))
        s.add(Appointment(code="A001", patient_code="P001", physician_code="DR001", date=TODAY, time="09:00"))
        s.add(Service(code="S001", name="General Consultation", category="Consultation", price=Decimal("500"), status="Active"))
        s.add(Charge(code="CHG001", patient_code="P001", appointment_code="A001", service_code="S001", quantity=1, unit_price=Decimal("500"), date=TODAY))
        s.add(Charge(code="CHG002", patient_code="P001", appointment_code="A001", service_code="S002", quantity=2, unit_price=Decimal("100"), date=TODAY))
        s.add(Payment(code="PAY001", patient_code="P001", appointment_code="A001", amount=Decimal("100"), date=TODAY, method="Cash", status="Paid"))
        s.commit()
        yield s


def _state():
    """Just enough of a ChargeState to run the real _apply_record business path."""
    st = types.SimpleNamespace(CFG=ChargeState.CFG, addons=[], _actor_name="nina", _ctx={"short": {"service": {}}, "info": {"service": {}}})
    st._validate_extra = lambda s, d, e: ChargeState._validate_extra(st, s, d, e)
    st._after_save = lambda *a: None
    st._audit = lambda s, actor, act, code, detail: s.add(AuditLog(username=actor, action=act, entity="Charge", entity_code=code, detail=detail))
    return st


def _set(s, code, **ch):
    st = _state()
    err = ChargeState._apply_record(st, s, "nina", code, ch)
    s.commit()
    return err


def test_new_charges_default_to_active_and_old_rows_migrate_as_active(s):
    assert all(c.status == "Active" for c in s.exec(select(Charge)).all())
    assert Charge.__table__.c.status.default.arg == "Active"


def test_void_removes_the_charge_from_balance_statement_receipt_and_estimates(s):
    assert lookups.patient_balance(s, "P001") == Decimal("600.00")       # 500 + 2x100 - 100 paid
    assert lookups.compute_balances(s)["P001"] == Decimal("600.00")
    assert _set(s, "CHG001", status="Voided") == ""
    assert lookups.patient_balance(s, "P001") == Decimal("100.00")
    assert lookups.compute_balances(s)["P001"] == Decimal("100.00")
    assert [t for _, t in lookups.visit_lines(s, {"info": {"service": {}}}, "A001")] == [Decimal("200")]
    refs = [e["ref"] for e in documents.gather_statement(s, "P001")["entries"] if e.get("ref", "").startswith("CHG")]
    assert refs == ["CHG002"]
    # the row itself is kept and the void is audited with who + before/after
    assert s.exec(select(Charge).where(Charge.code == "CHG001")).first().status == "Voided"
    a = s.exec(select(AuditLog).where(AuditLog.entity_code == "CHG001")).all()[-1]
    assert a.username == "nina" and "Active → Voided" in a.detail and a.patient_code == "P001"


def test_voided_charge_is_locked_but_can_be_reinstated(s):
    assert _set(s, "CHG001", status="Voided") == ""
    assert "locked" in _set(s, "CHG001", status="Voided", quantity="3")
    assert _set(s, "CHG001", status="Active") == ""
    assert lookups.patient_balance(s, "P001") == Decimal("600.00")


def test_voided_line_does_not_block_rebilling_and_reinstating_a_duplicate_is_refused(s):
    assert _set(s, "CHG001", status="Voided") == ""
    st = _state()
    data = {"patient_code": "P001", "appointment_code": "A001", "service_code": "S001", "date": str(TODAY), "status": "Active", "quantity": "1", "unit_price": "500"}
    assert "service_code" not in ChargeState._validate_extra(st, s, data, None)       # re-bill is fine now
    s.add(Charge(code="CHG003", patient_code="P001", appointment_code="A001", service_code="S001", quantity=1, unit_price=Decimal("500"), date=TODAY))
    s.commit()
    assert "Already billed" in _set(s, "CHG001", status="Active")                      # ... but not two active lines again


def test_a_new_charge_cannot_start_voided(s):
    data = {"patient_code": "P001", "appointment_code": "", "service_code": "S001", "date": str(TODAY), "status": "Voided"}
    assert "status" in ChargeState._validate_extra(_state(), s, data, None)


def test_who_may_void():
    assert has_permission("nurse", "charges.write") and has_permission("doctor", "charges.write")  # row menu "Set status" -> void
    assert not has_permission("nurse", "charges.delete") and not has_permission("doctor", "charges.delete")  # deleting stays admin-only
    assert has_permission("admin", "charges.delete")


def test_charge_module_exposes_status_in_row_menu_and_filter():
    cfg = ChargeState.CFG
    assert cfg.status_key == "status" and cfg.filter_key == "status" and cfg.filter_options == ["Active", "Voided"]
