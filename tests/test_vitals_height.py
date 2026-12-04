"""Vitals: the last recorded height is reused for new readings (adults silently, minors with a 'still growing' note)."""
import contextlib
from datetime import date, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from sqlmodel import select

from clinic_app.models import Patient, Vitals
from clinic_app.states import clinical
from clinic_app.states.clinical import APPT_STATUSES


def test_completed_status_is_gone():
    assert "Completed" not in APPT_STATUSES and "Seen" in APPT_STATUSES


def test_height_logic_source_is_wired():
    src = open(clinical.__file__).read()
    assert 'note_var="height_note"' in src and "_prefill_height" in src and "Renew height yearly" in src


def _patient(s, code, dob):
    s.add(Patient(code=code, first_name="A", last_name=code, dob=dob, gender="Female", phone="09170000000", address="x"))


def _vit(s, code, pc, d, h):
    s.add(Vitals(code=code, patient_code=pc, date=d, height_cm=None if h is None else Decimal(str(h)), systolic=120, diastolic=80))


@pytest.fixture
def run(db_session, monkeypatch):
    @contextlib.contextmanager
    def fake():
        yield db_session

    monkeypatch.setattr(clinical.rx, "session", fake)

    def go(patient_label, height="", auto="", editing=""):
        me = SimpleNamespace(form={"patient_code": patient_label, "height_cm": height}, errors={}, editing_code=editing,
                             _height_auto=auto, height_note="")
        clinical.VitalsState._prefill_height(me)
        return me
    return go


def test_adult_reuses_latest_height_without_note(db_session, run):
    _patient(db_session, "P001", date(1990, 1, 1))
    _vit(db_session, "VS001", "P001", date(2025, 1, 1), 170.0)
    _vit(db_session, "VS002", "P001", date(2026, 3, 1), 171.5)
    _vit(db_session, "VS003", "P001", date(2026, 6, 1), None)   # newer reading without a height must not blank it
    db_session.commit()
    me = run("P001 - A P001")
    assert me.form["height_cm"] == "171.5" and me.height_note == ""


def test_minor_reuses_height_with_growing_note(db_session, run):
    _patient(db_session, "P002", date.today() - timedelta(days=365 * 9))
    _vit(db_session, "VS001", "P002", date.today() - timedelta(days=30), 130)
    db_session.commit()
    me = run("P002 - A P002")
    assert me.form["height_cm"].startswith("130") and "still growing" in me.height_note and "yearly" in me.height_note


def test_no_previous_height_leaves_blank(db_session, run):
    _patient(db_session, "P003", date(1980, 1, 1))
    db_session.commit()
    me = run("P003 - A P003")
    assert me.form["height_cm"] == "" and me.height_note == ""


def test_users_own_height_is_never_overwritten(db_session, run):
    _patient(db_session, "P004", date(1980, 1, 1))
    _vit(db_session, "VS001", "P004", date(2026, 1, 1), 160)
    db_session.commit()
    assert run("P004 - A P004", height="165").form["height_cm"] == "165"


def test_switching_patient_replaces_only_an_autofilled_height(db_session, run):
    _patient(db_session, "P005", date(1980, 1, 1)); _patient(db_session, "P006", date(1980, 1, 1))
    _vit(db_session, "VS001", "P005", date(2026, 1, 1), 160)
    db_session.commit()
    me = run("P006 - A P006", height="160", auto="160")   # 160 was auto-filled for the previous patient; P006 has none
    assert me.form["height_cm"] == ""


def test_editing_a_record_is_untouched(db_session, run):
    _patient(db_session, "P007", date(1980, 1, 1))
    _vit(db_session, "VS001", "P007", date(2026, 1, 1), 160)
    db_session.commit()
    assert run("P007 - A P007", editing="VS001").form["height_cm"] == ""
