from datetime import date, timedelta

from sqlmodel import Session, SQLModel, create_engine, select

from clinic_app.models import Appointment
from clinic_app.rollover import rollover_open_visits
from clinic_app.tenancy import use_clinic

import pytest


@pytest.fixture(autouse=True)
def _clinic():
    with use_clinic("default"):  # tenant data can only be read / written inside an active clinic
        yield


def _s():
    e = create_engine("sqlite://")
    SQLModel.metadata.create_all(e)
    return Session(e)


def _appt(code, status, d):
    return Appointment(code=code, patient_code="P1", physician_code="D1", date=d, time="09:00", reason="x", status=status)


def test_rollover_rules():
    s = _s()
    y, t = date.today() - timedelta(days=1), date.today()
    s.add_all([_appt("A1", "Pending Arrival", y), _appt("A2", "In Lobby", y), _appt("A3", "In Exam Room", y),
               _appt("A5", "Pending Arrival", t), _appt("A6", "Completed", y)])
    s.commit()
    assert rollover_open_visits(s, y) == 1  # only the never-arrived visit; today's visit untouched
    st = {a.code: a.status for a in s.exec(select(Appointment)).all()}
    # nothing is ever auto-completed: checked-in visits stay exactly as the clinician left them
    assert st == {"A1": "No Show", "A2": "In Lobby", "A3": "In Exam Room", "A5": "Pending Arrival", "A6": "Completed"}
    assert rollover_open_visits(s, y) == 0  # idempotent
    assert rollover_open_visits(s, t) == 1 and s.exec(select(Appointment).where(Appointment.code == "A5")).one().status == "No Show"


# ---- closing-time rule: pending visits of today become No Show once the LAST present physician has closed ----------------
from datetime import datetime

from clinic_app.models import Physician, PhysicianException
from clinic_app.rollover import closing_minute, rollover_after_close

DAYS = "Mon,Tue,Wed,Thu,Fri,Sat,Sun"


def _doc(code, end, days=DAYS, status="Active", start="08:00"):
    return Physician(code=code, first_name="A", last_name=code, specialization="GP", phone="1", available_days=days,
                     start_time=start, end_time=end, status=status)


def _day(s, now_hhmm, doctors, appts):
    t = date.today()
    s.add_all(doctors)
    s.add_all([_appt(c, st, t) for c, st in appts])
    s.commit()
    h, m = map(int, now_hhmm.split(":"))
    n = rollover_after_close(s, datetime(t.year, t.month, t.day, h, m))
    return n, {a.code: a.status for a in s.exec(select(Appointment)).all()}


def test_pending_stay_until_last_physician_closes():
    s = _s()
    n, st = _day(s, "16:59", [_doc("D1", "15:00"), _doc("D2", "17:00")], [("A1", "Pending Arrival")])
    assert n == 0 and st["A1"] == "Pending Arrival"  # D2 is still working
    assert rollover_after_close(s, datetime.combine(date.today(), datetime.min.time()).replace(hour=17)) == 1
    assert s.exec(select(Appointment)).one().status == "No Show"


def test_after_close_only_pending_become_no_show_lobby_untouched():
    s = _s()
    n, st = _day(s, "18:00", [_doc("D1", "17:00")],
                 [("A1", "Pending Arrival"), ("A2", "In Lobby"), ("A3", "In Exam Room"), ("A4", "Completed"), ("A5", "Cancelled")])
    assert n == 1
    assert st == {"A1": "No Show", "A2": "In Lobby", "A3": "In Exam Room", "A4": "Completed", "A5": "Cancelled"}


def test_only_physicians_present_today_count():
    s = _s()
    other = "Mon" if date.today().strftime("%a") != "Mon" else "Tue"
    docs = [_doc("D1", "12:00"), _doc("D2", "20:00", days=other), _doc("D3", "20:00", status="Inactive")]
    n, st = _day(s, "12:30", docs, [("A1", "Pending Arrival")])
    assert n == 1 and st["A1"] == "No Show"  # D2 is off today and D3 is inactive: D1 is the last one present


def test_time_off_to_end_of_shift_moves_closing_earlier():
    s = _s()
    t = date.today()
    s.add(_doc("D1", "17:00"))
    s.add(PhysicianException(code="X1", physician_code="D1", kind="Time off", date=t, time="14:00", duration=180, days=1))
    s.commit()
    assert closing_minute(s, t) == 14 * 60


def test_nobody_scheduled_does_not_close_early():
    s = _s()
    n, st = _day(s, "23:00", [], [("A1", "Pending Arrival")])
    assert n == 0 and st["A1"] == "Pending Arrival"  # falls back to the 23:59 rule
