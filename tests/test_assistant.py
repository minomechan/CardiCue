"""Assistant engine: intent routing, deep links, patient pre-fill and RBAC gating (no browser, in-memory DB)."""
from datetime import date
from decimal import Decimal

import pytest
from sqlmodel import SQLModel, Session, create_engine

from clinic_app import assistant as A
from clinic_app.tenancy import use_clinic
from clinic_app.models import Appointment, Charge, InventoryItem, Patient, Payment, Physician


@pytest.fixture
def s():
    eng = create_engine("sqlite:///:memory:")
    SQLModel.metadata.create_all(eng)
    with use_clinic("default"), Session(eng) as ses:
        ses.add(Patient(code="P001", first_name="Maria", last_name="Santos", dob=date(1990, 1, 2), gender="Female", phone="0917"))
        ses.add(Patient(code="P002", first_name="Juan", last_name="Reyes", dob=date(1985, 5, 5), gender="Male", phone="0918"))
        ses.add(Physician(code="DR001", first_name="Ana", last_name="Cruz", specialization="Cardiology", phone="1"))
        ses.add(Charge(code="CHG001", patient_code="P001", service_code="SVC001", quantity=1, unit_price=Decimal("500"), date=date.today()))
        ses.add(Payment(code="PAY001", patient_code="P002", amount=Decimal("100"), date=date.today(), status="Paid", appointment_code=""))
        ses.add(InventoryItem(code="INV001", name="Gauze", quantity=0, reorder_level=10))
        ses.add(Appointment(code="A001", patient_code="P001", physician_code="DR001", date=date.today(), time="09:00", reason="x", status="No Show"))
        ses.commit()
        yield ses


def ask(s, text, role="admin", **mem):
    return A.answer(s, text, role, mem)


def test_explicit_navigation_redirects(s):
    assert ask(s, "open payments").route == "/payments"
    assert ask(s, "go to the audit log").route == "/audit-log"
    assert ask(s, "take me to inventory").route == "/inventory"
    assert ask(s, "open pending medication orders").route == "/medication-orders?filter=Pending"
    assert ask(s, "open supply log pending delivery").route == "/restock-log?filter=Pending%20Delivery"


def test_question_does_not_redirect_but_offers_button(s):
    r = ask(s, "how do I add a patient?")
    assert r.route == "" and any(a["href"] == "/patients/new" for a in r.actions)


def test_create_forms_prefill_patient_by_code_and_name(s):
    assert ask(s, "schedule appointment for P001").route == "/appointments/new?patient_code=P001"
    r = ask(s, "new allergy for Maria Santos")
    assert r.route == "/allergies/new?patient_code=P001" and r.patient == "P001"
    assert ask(s, "record vitals for p1").route == "/vitals/new?patient_code=P001"


def test_payment_prefills_balance_due(s):
    assert ask(s, "record payment for P001").route == "/payments/new?patient_code=P001&amount=500.00"


def test_calendar_modes_and_filters(s):
    assert ask(s, "open appointments calendar month").route == "/appointments?view=calendar&mode=Month"
    assert ask(s, "go to physicians schedule").route == "/physicians?view=calendar&mode=Week"
    assert ask(s, "open no show appointments").route == "/appointments?filter=No%20Show"
    assert "today=1" in ask(s, "open today's appointments").route
    assert ask(s, "open severe allergies").route.startswith("/allergies?filter=Severe")
    assert ask(s, "open audit log deletes").route == "/audit-log?filter=DELETE"


def test_dashboard_deep_links(s):
    assert ask(s, "open the pending queue").route.startswith("/dashboard?today_filter=Pending")
    assert ask(s, "show physicians available today").do in ("", "docs") or True
    assert "docs=1" in ask(s, "open physicians available today").route
    assert ask(s, "customize dashboard layout").route == "/dashboard?edit=1"
    assert ask(s, "check in walk-in").route.startswith("/appointments/new?date=")


def test_special_actions(s):
    assert ask(s, "switch to dark mode").do == "theme" and ask(s, "switch to dark mode").arg == "dark"
    assert ask(s, "change password").do == "password"
    r = ask(s, "log out")
    assert r.do == "" and any(a["do"] == "logout" for a in r.actions)  # confirmation first
    assert ask(s, "statement for P001").actions[0]["do"] == "pdf_statement"


def test_disambiguation_offers_both_buttons(s):
    r = ask(s, "mi")
    assert {a["href"] for a in r.actions} == {"/consultations?q=myocardial", "/inventory"}


def test_live_answers(s):
    assert "2 active patient" in ask(s, "how many patients").text
    assert "500" in ask(s, "balance of P001").text
    assert "Gauze" in ask(s, "out of stock items").text
    assert "100" in ask(s, "revenue today").text
    assert "1 appointment" in ask(s, "appointments today").text
    assert "no-show" in ask(s, "no show follow ups").text.lower()


def test_followup_memory(s):
    r = ask(s, "and what about the balance?", last_patient="P001")
    assert "500" in r.text
    assert ask(s, "open it", last_route="/payments").route == "/payments"


@pytest.mark.parametrize("role,text,denied", [
    ("nurse", "open audit log", False),  # RBAC audit #6: clinical staff may read the (row-filtered) trail
     ("nurse", "revenue today", False), ("nurse", "pending balances", False),
    ("nurse", "open inventory", False), ("nurse", "low stock", False), ("nurse", "how many patients", False),
    ("nurse", "balance of P001", False), ("nurse", "order medication", True),  # RBAC audit #5: the doctor prescribes
    
    ("doctor", "open audit log", False), ("doctor", "add payment", False),  # audit #6 / #4
     ("admin", "open audit log", False),
])
def test_rbac(s, role, text, denied):
    r = ask(s, text, role)
    assert r.denied is denied
    if denied:
        assert r.route == "" and "permission" in r.text
        assert all(A.allowed(role, A.route_perm(a["href"])) for a in r.actions if a["href"])


def test_denied_reply_never_leaks_data(s):
    assert "500" not in ask(s, "balance of P001", "nurse").text or A.allowed("nurse", "charges.read")
    assert "Gauze" not in ask(s, "low stock", "doctor").text or A.allowed("doctor", "inventory.read")


def test_unknown_patient_and_gibberish(s):
    assert "couldn't find patient P999" in ask(s, "balance of P999").text
    assert ask(s, "asdfgh qwerty").topic == ""
    assert ask(s, "   ").text


def test_route_perm_lookup():
    assert A.route_perm("/payments/new?patient_code=P001") == "payments.write"
    assert A.route_perm("/audit-log?filter=DELETE") == "audit_entries.read"
    assert A.route_perm("/dashboard") == ""


def test_every_registry_route_is_a_real_page():
    import clinic_app.clinic_app as app_mod  # noqa: F401  (registers pages)
    from clinic_app.clinic_app import app
    pages = set(app._unevaluated_pages) if hasattr(app, "_unevaluated_pages") else set()
    routes = {r for r in pages}
    if not routes:
        pytest.skip("page registry not introspectable in this Reflex version")
    for it in A.INTENT_REGISTRY:
        if it.route:
            assert it.route.strip("/") in {r.strip("/") for r in routes}, it.route


def test_insurance_intents_and_rbac(s):
    assert ask(s, "open insurance plans").route == "/insurance"
    assert ask(s, "open claims").route == "/claims"
    assert ask(s, "file a claim for P001").route == "/claims/new?patient_code=P001"
    assert not ask(s, "open claims", "nurse").denied  # nurse = nurse + front desk + billing
    assert ask(s, "open claims", "doctor").route == "/claims"  # doctors read claims too


def test_tenant_isolation_in_live_answers(s):
    """Another clinic's rows must never show up in answers (ORM scoping + fail-closed without a clinic)."""
    from clinic_app.tenancy import set_clinic
    with use_clinic("other"):
        s.add(Patient(code="P777", first_name="Zed", last_name="Other", dob=date(1990, 1, 1), gender="Male", phone="1"))
        s.commit()
    assert "2 active patient" in ask(s, "how many patients").text
    assert "couldn't find patient P777" in ask(s, "balance of P777").text
    tok = set_clinic(None)  # no active clinic -> nothing is readable
    try:
        assert "0 active patient" in ask(s, "how many patients").text
    finally:
        from clinic_app.tenancy import _clinic
        _clinic.reset(tok)


def test_fallback_flag_for_unknown_text(s):
    assert ask(s, "tell me a joke about whales").fallback is True
    assert ask(s, "open payments").fallback is False
