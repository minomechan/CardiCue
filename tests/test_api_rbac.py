"""REST API: role permissions (the same table as the web UI) and the doctor's record-level scope, through real HTTP calls."""
from datetime import date, datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, SQLModel, create_engine

from clinic_app import models as m
from clinic_app.tenancy import use_clinic

H = lambda tok: {"Authorization": f"Bearer {tok}"}  # noqa: E731


@pytest.fixture()
def client(tmp_path, monkeypatch):
    eng = create_engine(f"sqlite:///{tmp_path/'api.db'}", connect_args={"check_same_thread": False})
    SQLModel.metadata.create_all(eng)
    import reflex.model as rm
    monkeypatch.setattr(rm, "get_engine", lambda *a, **k: eng)
    with Session(eng) as s:
        roles = {n: m.Role(name=n, permissions="[]") for n in ("admin", "doctor", "nurse")}
        s.add_all(roles.values())
        s.add(m.Clinic(code="default", name="Default"))
        s.commit()
        users = [("adm", "admin", ""), ("amada", "doctor", "DR001"), ("caguioa", "doctor", "DR002"), ("nina", "nurse", ""), ("orphan", "doctor", "")]
        for i, (u, r, pc) in enumerate(users, 1):
            s.add(m.User(username=u, full_name=u.title(), role_id=roles[r].id, clinic_id="default", password_hash="x", salt="y", physician_code=pc))
            s.add(m.AuthSession(token=f"tok-{u}", user_id=i, expires_at=datetime.now(timezone.utc) + timedelta(hours=1)))
        s.commit()
        with use_clinic("default"):
            for pc in ("P001", "P002"):
                s.add(m.Patient(code=pc, first_name=f"Name{pc}", last_name="Z", dob=date(1990, 1, 1), gender="F", phone="09171234567"))
                s.add(m.Charge(code="CH" + pc, patient_code=pc, service_code="S1", date=date.today(), quantity=1, unit_price=100))
                s.add(m.Vitals(code="V" + pc, patient_code=pc, date=date.today()))
            s.add(m.Appointment(code="A1", patient_code="P001", physician_code="DR001", date=date.today(), time="09:00"))
            s.add(m.Appointment(code="A2", patient_code="P002", physician_code="DR002", date=date.today(), time="09:30"))
            s.add(m.Consultation(code="C1", patient_code="P001", appointment_code="A1", physician_code="DR001", date=date.today(), symptoms="s", diagnosis="d1"))
            s.add(m.Consultation(code="C2", patient_code="P002", appointment_code="A2", physician_code="DR002", date=date.today(), symptoms="s", diagnosis="d2"))
            for u, act, ent in (("nina", "CREATE", "Charge"), ("nina", "LOGIN", "Session"), ("amada", "CREATE", "Consultation"),
                                ("caguioa", "UPDATE", "Consultation"), ("caguioa", "LOGIN", "Session"), ("adm", "UPDATE", "User")):
                s.add(m.AuditLog(username=u, action=act, entity=ent, detail=f"{u} {act} {ent}"))
            s.commit()
    from clinic_app.api import create_api_app
    return TestClient(create_api_app())


def codes(client, path, tok):
    r = client.get(path, headers=H(tok))
    assert r.status_code == 200, r.text
    return sorted(i["code"] for i in r.json()["items"]), r.json()["total"]


def test_doctor_only_gets_own_patients_over_the_api(client):
    assert codes(client, "/api/v1/patients", "tok-amada") == (["P001"], 1)
    assert codes(client, "/api/v1/patients", "tok-caguioa") == (["P002"], 1)
    assert codes(client, "/api/v1/patients", "tok-adm") == (["P001", "P002"], 2)


def test_doctor_cannot_fetch_a_strangers_record_by_code(client):
    assert client.get("/api/v1/patients/P001", headers=H("tok-amada")).status_code == 200
    assert client.get("/api/v1/patients/P002", headers=H("tok-amada")).status_code == 404  # no hint it exists
    assert client.get("/api/v1/patients/P002/balance", headers=H("tok-amada")).status_code == 404
    assert client.get("/api/v1/patients/P002/balance", headers=H("tok-caguioa")).json()["balance"] == "100.00"


def test_doctor_only_gets_own_consultations_and_clinical_rows(client):
    assert codes(client, "/api/v1/consultations", "tok-amada") == (["C1"], 1)
    assert codes(client, "/api/v1/vitals", "tok-amada") == (["VP001"], 1)
    assert codes(client, "/api/v1/charges", "tok-caguioa") == (["CHP002"], 1)
    assert codes(client, "/api/v1/appointments", "tok-caguioa") == (["A2"], 1)


def test_unlinked_doctor_gets_nothing(client):
    assert codes(client, "/api/v1/patients", "tok-orphan") == ([], 0)
    assert codes(client, "/api/v1/consultations", "tok-orphan") == ([], 0)


@pytest.mark.parametrize("tok,path,status", [
    ("tok-nina", "/api/v1/audit-log", 200),           # RBAC audit #6: nurse may check the trail (rows filtered, see test below)
    ("tok-nina", "/api/v1/charges", 200),             # nurse = nurse + front desk + billing
    ("tok-nina", "/api/v1/payments", 200),
    ("tok-nina", "/api/v1/vitals", 200),
    ("tok-nina", "/api/v1/patients", 200),
    ("tok-amada", "/api/v1/audit-log", 200),          # ... and so may the doctor (own actions only)
    ("tok-amada", "/api/v1/inventory", 200),
    ("tok-adm", "/api/v1/audit-log", 200),
])
def test_role_permissions_apply_to_the_api(client, tok, path, status):
    assert client.get(path, headers=H(tok)).status_code == status


def test_total_is_a_real_count_and_paging_works(client):
    r = client.get("/api/v1/patients?page=2&page_size=1", headers=H("tok-adm")).json()
    assert r["total"] == 2 and [i["code"] for i in r["items"]] == ["P002"]


def test_no_token_is_rejected(client):
    assert client.get("/api/v1/patients").status_code in (401, 403)


def test_audit_trail_is_row_filtered_by_role(client):
    def rows(tok):
        r = client.get("/api/v1/audit-log", headers=H(tok))
        assert r.status_code == 200
        return sorted((i["username"], i["action"], i["entity"]) for i in r.json()["items"]), r.json()["total"]
    assert rows("tok-adm")[1] == 6  # admin: everything
    doc, doc_total = rows("tok-amada")
    assert doc == [("amada", "CREATE", "Consultation")] and doc_total == 1  # doctor: only own actions, never another doctor's
    nurse, nurse_total = rows("tok-nina")
    assert nurse_total == len(nurse) == 2
    assert ("caguioa", "LOGIN", "Session") not in nurse and ("adm", "UPDATE", "User") not in nurse  # no other people's sign-ins / account admin
    assert not any(e == "Consultation" for _u, _a, e in nurse)  # the doctor's notes stay out of the nurse's view
    assert ("nina", "LOGIN", "Session") in nurse and ("nina", "CREATE", "Charge") in nurse  # own sign-in + billing work yes
    assert rows("tok-orphan")[1] == 0  # an unlinked doctor has no own actions: nothing


def test_audit_row_visible_matches_the_sql_clause():
    from clinic_app.scope import audit_row_visible
    assert audit_row_visible("admin", "x", "y", "User", "LOGIN")
    assert not audit_row_visible("nurse", "", "y", "Charge", "CREATE")  # unknown viewer: fail closed
    assert not audit_row_visible("receptionist", "me", "me", "Charge", "CREATE")  # unknown role: fail closed
