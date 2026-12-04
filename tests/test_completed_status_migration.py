"""'Completed' is no longer an appointment status; existing rows become 'Seen' on start-up (consultation notes keep their own Completed/Draft)."""
from sqlalchemy import create_engine, text
from clinic_app.states.clinical import APPT_STATUSES


def test_completed_is_not_an_appointment_status():
    assert "Completed" not in APPT_STATUSES and "Seen" in APPT_STATUSES


def test_seed_never_creates_completed_appointments():
    import pathlib, re
    src = pathlib.Path(__file__).resolve().parents[1].joinpath("clinic_app", "seed.py").read_text()
    assert not re.search(r'random\.choices\(\["Completed"', src)
