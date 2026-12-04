"""API integration: auth, request ids, readiness and tenant isolation through real HTTP calls."""
import os
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, SQLModel, create_engine

from clinic_app import models as m
from clinic_app.tenancy import use_clinic


@pytest.fixture()
def client(tmp_path, monkeypatch):
    eng = create_engine(f"sqlite:///{tmp_path/'api.db'}", connect_args={"check_same_thread": False})
    SQLModel.metadata.create_all(eng)
    import reflex.model as rm
    monkeypatch.setattr(rm, "get_engine", lambda *a, **k: eng)
    with Session(eng) as s:
        s.add(m.Role(name="admin", permissions="[]"))
        for c in ("a", "b"):
            s.add(m.Clinic(code=c, name=c.upper()))
        s.commit()
        for c in ("a", "b"):
            s.add(m.User(username=f"u{c}", role_id=1, clinic_id=c, password_hash="x", salt="y"))
        s.commit()
        for i, c in enumerate(("a", "b"), 1):
            s.add(m.AuthSession(token=f"tok-{c}", user_id=i, expires_at=datetime.now(timezone.utc) + timedelta(hours=1)))
            with use_clinic(c):
                from datetime import date
                s.add(m.Patient(code="P001", first_name=f"Pat-{c}", last_name="Z", dob=date(1990, 1, 1), gender="F", phone="1",
                                address="", emergency_contact="", emergency_phone=""))
                s.commit()
    from clinic_app.api import create_api_app
    return TestClient(create_api_app())


def test_request_id_and_readiness(client):
    r = client.get("/ready")
    assert r.status_code == 200 and r.json()["status"] == "ready" and len(r.headers["X-Request-ID"]) == 12


def test_requires_token(client):
    assert client.get("/api/v1/patients").status_code in (401, 403)


def test_each_token_sees_only_its_own_clinic(client):
    a = client.get("/api/v1/patients", headers={"Authorization": "Bearer tok-a"}).json()
    b = client.get("/api/v1/patients", headers={"Authorization": "Bearer tok-b"}).json()
    assert "Pat-a" in str(a) and "Pat-b" not in str(a)
    assert "Pat-b" in str(b) and "Pat-a" not in str(b)
