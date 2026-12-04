"""Column-only selects (the fast lookup loaders) must be scoped exactly like entity selects, and the optimised loaders must give the
same numbers as the plain arithmetic they replaced."""
from decimal import Decimal

from sqlmodel import select

from clinic_app import lookups
from clinic_app.models import Appointment, Charge, Consultation, Patient, Payment
from clinic_app.scope import use_scope
from clinic_app.utils import fmt_date, fmt_time
from clinic_app.tenancy import use_clinic  # noqa: F401  (world fixture activates the clinic)

from tests.test_scope import AMADA, CAGUIOA, world  # noqa: F401


def test_column_selects_are_scoped(world):
    with use_scope(AMADA):
        assert sorted(world.exec(select(Patient.code)).all()) == ["P001", "P003"]
        assert sorted(world.exec(select(Charge.patient_code, Charge.unit_price, Charge.quantity)).all())[0][0] == "P001"
        assert set(world.exec(select(Charge.patient_code)).all()) == {"P001", "P003"}
        assert set(world.exec(select(Payment.patient_code)).all()) == {"P001", "P003"}
        assert world.exec(select(Appointment.code)).all() == ["A001"]  # own rows only
        assert world.exec(select(Consultation.code)).all() == ["C001"]


def test_balances_are_scoped_and_exact(world):
    with use_scope(AMADA):
        assert lookups.compute_balances(world) == {"P001": Decimal("50.00"), "P003": Decimal("50.00")}
    with use_scope(CAGUIOA):
        assert set(lookups.compute_balances(world)) == {"P002", "P004"}
    full = lookups.compute_balances(world)  # unrestricted
    assert set(full) == {"P001", "P002", "P003", "P004", "P005"} and all(v == Decimal("50.00") for v in full.values())
    assert lookups.patient_balance(world, "P001") == full["P001"]


def test_lookup_sections_match_the_rows(world):
    ctx = lookups._build_ctx(world)
    assert ctx["owner"]["appointment"] == {"A001": "P001", "A002": "P002"}
    assert ctx["info"]["appointment"]["A001"]["time"] == "09:00 AM"
    assert ctx["allergies"]["P001"] == ["Penicillin (Severe)"]


def test_memoised_formatters_stay_correct():
    assert fmt_time("14:05") == "02:05 PM" and fmt_time("14:05") == "02:05 PM"
    assert fmt_time("bad") == "bad" and fmt_time("") == "" and fmt_time(None) == ""
    assert fmt_date("2026-11-28") == "Nov 28, 2026" and fmt_date(None) == "" and fmt_date("") == ""
