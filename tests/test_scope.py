"""Record-level access control (clinic_app/scope.py): a doctor only reaches their OWN patients.

Fixture world (clinic "default"):
    DR001 Amada   panel: P001 (appointment), P003 (consultation only)
    DR002 Caguioa panel: P002 (appointment), P004 (attending physician only)
    P005          nobody's patient (registered, never booked)
"""
from datetime import date

import pytest
from sqlalchemy import func
from sqlmodel import Session, SQLModel, create_engine, select

from clinic_app import lookups
from clinic_app.models import (Allergy, Appointment, Charge, Consultation, InsuranceClaim, MedicationOrder, Patient, Payment,
                               Physician, Vitals)
from clinic_app.scope import DENY_ALL, Scope, ScopeViolation, panel_codes, scope_for, scope_key, use_scope
from clinic_app.tenancy import use_clinic

TODAY = date.today()
AMADA, CAGUIOA = Scope("DR001"), Scope("DR002")


def _patient(code, **kw):
    return Patient(code=code, first_name=f"First{code}", last_name=f"Last{code}", dob=date(1990, 1, 1), gender="Female", phone="09171234567", **kw)


@pytest.fixture
def world():
    engine = create_engine("sqlite:///:memory:")
    SQLModel.metadata.create_all(engine)
    with use_clinic("default"), Session(engine) as s:
        for code in ("DR001", "DR002"):
            s.add(Physician(code=code, first_name=code, last_name="Doc", specialization="GP", phone="09171234567"))
        s.add_all([_patient("P001"), _patient("P002"), _patient("P003"), _patient("P004", attending_physician_code="DR002"), _patient("P005")])
        s.add(Appointment(code="A001", patient_code="P001", physician_code="DR001", date=TODAY, time="09:00"))
        s.add(Appointment(code="A002", patient_code="P002", physician_code="DR002", date=TODAY, time="09:30"))
        s.add(Consultation(code="C001", patient_code="P003", appointment_code="", physician_code="DR001", date=TODAY, symptoms="s", diagnosis="x"))
        s.add(Consultation(code="C002", patient_code="P002", appointment_code="A002", physician_code="DR002", date=TODAY, symptoms="s", diagnosis="secret of DR002"))
        for i, pc in enumerate(("P001", "P002", "P003", "P004", "P005"), 1):
            s.add(Vitals(code=f"V00{i}", patient_code=pc, date=TODAY))
            s.add(Allergy(code=f"AL00{i}", patient_code=pc, allergen="Penicillin", severity="Severe"))
            s.add(Charge(code=f"CH00{i}", patient_code=pc, service_code="S001", date=TODAY, quantity=1, unit_price=100))
            s.add(Payment(code=f"PY00{i}", patient_code=pc, appointment_code="", date=TODAY, amount=50))
        s.add(MedicationOrder(code="M001", patient_code="P001", physician_code="DR001", consultation_code="", medication="Aspirin", dosage="1", date=TODAY))
        s.add(MedicationOrder(code="M002", patient_code="P002", physician_code="DR002", consultation_code="", medication="Statin", dosage="1", date=TODAY))
        s.commit()
        yield s


def codes(s, model, col="code"):
    return sorted(s.exec(select(getattr(model, col))).all())


# ------------------------------------------------------------------------------------------------------------ reads --
def test_unrestricted_sees_everything(world):
    assert len(codes(world, Patient)) == 5 and len(codes(world, Appointment)) == 2


def test_doctor_sees_only_own_patients(world):
    with use_scope(AMADA):
        assert codes(world, Patient) == ["P001", "P003"]
    with use_scope(CAGUIOA):
        assert codes(world, Patient) == ["P002", "P004"]  # attending physician counts, appointment / consultation not required


def test_doctor_sees_only_own_appointments_and_consultations(world):
    with use_scope(AMADA):
        assert codes(world, Appointment) == ["A001"]
        assert codes(world, Consultation) == ["C001"]  # DR002's note about P002 is never visible to DR001
    with use_scope(CAGUIOA):
        assert codes(world, Consultation) == ["C002"]


@pytest.mark.parametrize("model", [Vitals, Allergy, Charge, Payment])
def test_patient_bound_rows_follow_the_panel(world, model):
    with use_scope(AMADA):
        assert sorted(r.patient_code for r in world.exec(select(model)).all()) == ["P001", "P003"]
    with use_scope(CAGUIOA):
        assert sorted(r.patient_code for r in world.exec(select(model)).all()) == ["P002", "P004"]


def test_medication_orders_follow_the_panel(world):
    with use_scope(AMADA):
        assert codes(world, MedicationOrder) == ["M001"]


def test_signed_out_or_unlinked_doctor_sees_nothing(world):
    for sc in (DENY_ALL, Scope("")):
        with use_scope(sc):
            for m in (Patient, Appointment, Consultation, Vitals, Charge, Payment, Allergy, MedicationOrder, InsuranceClaim):
                assert world.exec(select(m)).all() == [], m.__name__


def test_aggregates_columns_and_get_are_scoped(world):
    with use_scope(AMADA):
        assert world.exec(select(func.count()).select_from(Patient)).one() == 2
        assert sorted(c for c, _ in world.exec(select(Patient.code, Patient.first_name)).all()) == ["P001", "P003"]
        assert world.exec(select(func.count()).select_from(Charge)).one() == 2
        other = world.exec(select(Patient).where(Patient.code == "P002")).first()
        assert other is None  # direct lookup by code (deep links, ?open=P002) finds nothing
        p2 = world.exec(select(Patient).where(Patient.code == "P001")).first()
        assert p2 is not None and world.get(Patient, p2.id) is not None


def test_scope_is_per_context_and_resets(world):
    with use_scope(AMADA):
        assert codes(world, Patient) == ["P001", "P003"]
    assert len(codes(world, Patient)) == 5  # leaving the block restores unrestricted (system / admin) access


def test_new_appointment_widens_the_panel_immediately(world):
    world.add(Appointment(code="A003", patient_code="P005", physician_code="DR001", date=TODAY, time="10:00"))
    world.commit()
    with use_scope(AMADA):
        assert codes(world, Patient) == ["P001", "P003", "P005"]
    with use_scope(CAGUIOA):
        assert "P005" not in codes(world, Patient)


# ----------------------------------------------------------------------------------------------------------- writes --
def test_cannot_write_for_a_stranger(world):
    with use_scope(AMADA):
        world.add(Vitals(code="V099", patient_code="P002", date=TODAY))  # P002 is DR002's patient
        with pytest.raises(ScopeViolation):
            world.commit()
    world.rollback()
    with use_scope(AMADA):
        world.add(Vitals(code="V098", patient_code="P001", date=TODAY))  # own patient: fine
        world.commit()


@pytest.mark.parametrize("make", [
    lambda: Charge(code="CH099", patient_code="P002", service_code="S001", date=TODAY, quantity=1, unit_price=1),
    lambda: Payment(code="PY099", patient_code="P002", appointment_code="", date=TODAY, amount=1),
    lambda: Allergy(code="AL099", patient_code="P002", allergen="x", severity="Mild"),
    lambda: Consultation(code="C099", patient_code="P002", appointment_code="", physician_code="DR001", date=TODAY, symptoms="s", diagnosis="x"),
    lambda: Appointment(code="A099", patient_code="P002", physician_code="DR001", date=TODAY, time="11:00"),
])
def test_every_patient_table_blocks_strangers(world, make):
    with use_scope(AMADA):
        world.add(make())
        with pytest.raises(ScopeViolation):
            world.commit()
    world.rollback()


def test_cannot_book_or_chart_under_another_doctor(world):
    with use_scope(AMADA):
        world.add(Appointment(code="A098", patient_code="P001", physician_code="DR002", date=TODAY, time="12:00"))
        with pytest.raises(ScopeViolation):
            world.commit()
    world.rollback()
    with use_scope(AMADA):
        world.add(MedicationOrder(code="M098", patient_code="P001", physician_code="DR002", consultation_code="", medication="x", dosage="1", date=TODAY))
        with pytest.raises(ScopeViolation):
            world.commit()
    world.rollback()


def test_cannot_edit_or_delete_another_doctors_record(world):
    with use_scope(AMADA):
        assert world.exec(select(Consultation).where(Consultation.code == "C002")).first() is None  # cannot even load it
        assert world.exec(select(Appointment).where(Appointment.code == "A002")).first() is None


def test_cannot_hand_a_record_to_a_stranger_by_editing_it(world):
    with use_scope(AMADA):
        v = world.exec(select(Vitals).where(Vitals.code == "V001")).first()
        v.patient_code = "P002"
        world.add(v)
        with pytest.raises(ScopeViolation):
            world.commit()
    world.rollback()


def test_unlinked_doctor_cannot_write_anything(world):
    with use_scope(Scope("")):
        world.add(Vitals(code="V097", patient_code="P001", date=TODAY))
        with pytest.raises(ScopeViolation):
            world.commit()
    world.rollback()


def test_doctors_cannot_register_patients(world):
    with use_scope(AMADA):
        world.add(_patient("P099"))
        with pytest.raises(ScopeViolation):
            world.commit()
    world.rollback()


def test_other_roles_are_not_restricted():
    assert scope_for("admin", "") is None and scope_for("nurse", "") is None
    assert scope_for("doctor", "DR001") == AMADA and scope_for("doctor", "") == Scope("")


# --------------------------------------------------------------------------------- lookups / caches never cross users --
def test_lookup_ctx_is_per_doctor(world):
    with use_scope(AMADA):
        a = lookups.build_ctx(world)
    with use_scope(CAGUIOA):
        b = lookups.build_ctx(world)
    admin = lookups.build_ctx(world)
    assert sorted(a["labels"]["patient"]) == ["P001", "P003"]
    assert sorted(b["labels"]["patient"]) == ["P002", "P004"]
    assert len(admin["labels"]["patient"]) == 5
    assert set(a["labels"]["appointment"]) == {"A001"} and set(b["labels"]["consultation"]) == {"C002"}
    assert set(a["balance"]) == {"P001", "P003"}  # outstanding balances of strangers are not in the doctor's lookup either
    with use_scope(AMADA):  # served from cache the second time: still only the doctor's own patients
        assert sorted(lookups.build_ctx(world)["labels"]["patient"]) == ["P001", "P003"]
    assert scope_key() == "" and AMADA.key != CAGUIOA.key


def test_lookup_cache_notices_a_new_booking(world):
    with use_scope(AMADA):
        assert sorted(lookups.build_ctx(world)["labels"]["patient"]) == ["P001", "P003"]
    world.add(Appointment(code="A010", patient_code="P005", physician_code="DR001", date=TODAY, time="13:00"))  # reception books P005 with DR001
    world.commit()
    with use_scope(AMADA):
        assert "P005" in lookups.build_ctx(world)["labels"]["patient"]  # the cached lookup was invalidated, P005 is now in the panel
    with use_scope(CAGUIOA):
        assert "P005" not in lookups.build_ctx(world)["labels"]["patient"]


def test_panel_codes_helper(world):
    assert panel_codes(world, AMADA, "default") == {"P001", "P003"}
    assert panel_codes(world, Scope(""), "default") == set()
