"""Doctors can't read colleagues' appointments - but must still see THAT a slot is taken ("Booked"), never who / why."""
import types
from datetime import date, timedelta

import pytest
from sqlmodel import Session, SQLModel, create_engine

from clinic_app.models import Appointment, Patient, Physician
from clinic_app.scope import Scope, booked_counts, patient_booked_at, use_scope
from clinic_app.states.clinical import AppointmentState
from clinic_app.states.people import PhysicianState
from clinic_app.tenancy import use_clinic

D = date.today() + timedelta(days=1)
AMADA = Scope("DR001")


@pytest.fixture
def s():
    eng = create_engine("sqlite:///:memory:")
    SQLModel.metadata.create_all(eng)
    with use_clinic("default"), Session(eng) as s:
        for c in ("DR001", "DR002"):
            s.add(Physician(code=c, first_name=c, last_name="Doc", specialization="GP", phone="09171234567", available_days="Mon,Tue,Wed,Thu,Fri,Sat,Sun",
                            start_time="08:00", end_time="17:00"))
        for c in ("P001", "P002"):
            s.add(Patient(code=c, first_name=c, last_name="X", dob=date(1990, 1, 1), gender="Male", phone="09171234567"))
        s.add(Appointment(code="A001", patient_code="P001", physician_code="DR001", date=D, time="09:00"))
        s.add(Appointment(code="A002", patient_code="P002", physician_code="DR002", date=D, time="10:00"))
        s.add(Appointment(code="A003", patient_code="P002", physician_code="DR002", date=D, time="11:00", status="Cancelled"))
        s.commit()
        yield s


def test_counts_cover_all_doctors_even_in_a_doctors_scope(s):
    with use_scope(AMADA):
        assert len(s.exec(__import__("sqlmodel").select(Appointment)).all()) == 1  # the ORM view really is scoped
        got = booked_counts(s, D, D)
    assert got == {("DR001", str(D)): 1, ("DR002", str(D)): 1}  # colleague's booking counted, cancelled one is not


def test_counts_never_cross_clinics(s):
    with use_clinic("other"):
        assert booked_counts(s, D, D) == {}


def test_patient_clash_sees_a_colleagues_booking_but_not_a_cancelled_or_own_edit(s):
    with use_scope(AMADA):
        assert patient_booked_at(s, "P002", D, "10:00")          # booked with DR002: Amada can't see it, the check still must
        assert not patient_booked_at(s, "P002", D, "11:00")      # cancelled
        assert not patient_booked_at(s, "P002", D, "10:00", "A002")  # editing that very booking
        assert not patient_booked_at(s, "P001", D, "10:00")


def test_validation_blocks_double_booking_across_doctors(s):
    st = types.SimpleNamespace(CFG=AppointmentState.CFG, editing_code="")
    data = {"patient_code": "P002", "physician_code": "DR001", "date": str(D), "time": "10:00", "status": "Scheduled", "visit_type": "Consultation"}
    with use_scope(AMADA):
        errs = AppointmentState._validate_extra(st, s, data, None)
    assert errs.get("patient_code") == "Patient already has an appointment at that time"
    assert "DR002" not in str(errs) and "Doc" not in errs["patient_code"]  # never says with whom


def _grid(s, scope):
    st = types.SimpleNamespace(sched_week="", sched_title="", sched_head=[], sched_rows=[], _all=[
        {"code": c, "name": c, "specialization": "GP", "available_days": "Mon,Tue,Wed,Thu,Fri,Sat,Sun", "status": "Active", "start_time": "08:00", "end_time": "17:00"}
        for c in ("DR001", "DR002", "DR003")])
    st.sched_week = (D - timedelta(days=D.weekday())).isoformat()
    import clinic_app.states.people as P
    orig = P.rx.session
    P.rx.session = lambda: _Ctx(s)
    try:
        with use_scope(scope):
            PhysicianState._build_sched(st)
    finally:
        P.rx.session = orig
    cell = lambda code: next(c for r in st.sched_rows if r["code"] == code for c in r["cells"] if c["iso"] == str(D))  # noqa: E731
    return cell


class _Ctx:
    def __init__(self, s): self.s = s
    def __enter__(self): return self.s
    def __exit__(self, *a): return False


def test_physicians_grid_doctor_sees_booked_for_colleagues_and_counts_for_self(s):
    cell = _grid(s, AMADA)
    assert cell("DR001")["booked"] == "1 booked"   # own: exact
    assert cell("DR002")["booked"] == "Booked"     # colleague: just that it is taken
    assert cell("DR003")["booked"] == "Free"
    assert cell("DR002")["busy"] == "1"


def test_physicians_grid_nurse_and_admin_keep_exact_counts(s):
    cell = _grid(s, None)
    assert cell("DR001")["booked"] == "1 booked" and cell("DR002")["booked"] == "1 booked" and cell("DR003")["booked"] == "Free"
