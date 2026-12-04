from datetime import date

import pytest
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, SQLModel, create_engine, select

from clinic_app import models as m
from clinic_app.lookups import build_ctx
from clinic_app.seed import provision_clinic
from clinic_app.tenancy import use_clinic


@pytest.fixture()
def db(tmp_path):
    import os
    url = os.environ.get("TEST_DATABASE_URL") or f"sqlite:///{tmp_path/'t.db'}"  # set TEST_DATABASE_URL to run against PostgreSQL
    eng = create_engine(url)
    SQLModel.metadata.drop_all(eng)
    SQLModel.metadata.create_all(eng)
    with Session(eng) as s:
        s.add(m.Role(name="admin", description="", permissions="[]"))
        s.add(m.Clinic(code="default", name="A"))
        s.commit()
        yield s


def _patient(code, first="Ann"):
    return m.Patient(code=code, first_name=first, last_name="X", dob=date(1990, 1, 1), gender="Female", phone="0917",
                     address="", emergency_contact="", emergency_phone="")


def test_same_code_allowed_in_two_clinics_and_isolated(db):
    with use_clinic("a"):
        db.add(_patient("P001", "Alice")); db.commit()
    with use_clinic("b"):
        db.add(_patient("P001", "Bob")); db.commit()
    with use_clinic("a"):
        assert [p.first_name for p in db.exec(select(m.Patient)).all()] == ["Alice"]
        assert db.exec(select(m.Patient.code)).all() == ["P001"]
    with use_clinic("b"):
        assert [p.first_name for p in db.exec(select(m.Patient)).all()] == ["Bob"]


def test_duplicate_code_within_clinic_rejected(db):
    with use_clinic("a"):
        db.add(_patient("P001")); db.commit()
        db.add(_patient("P001")); 
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()


def test_no_active_clinic_fails_closed(db):
    with use_clinic("a"):
        db.add(_patient("P001")); db.commit()
    assert db.exec(select(m.Patient)).all() == []
    db.add(_patient("P002"))
    with pytest.raises(PermissionError):
        db.commit()
    db.rollback()


def test_cross_clinic_write_blocked(db):
    with use_clinic("a"):
        p = _patient("P001"); p.clinic_id = "b"
        db.add(p)
        with pytest.raises(PermissionError):
            db.commit()
        db.rollback()


def test_bulk_delete_and_update_scoped(db):
    from sqlalchemy import delete
    for c in ("a", "b"):
        with use_clinic(c):
            db.add(_patient("P001", c)); db.commit()
    with use_clinic("a"):
        db.exec(delete(m.Patient)); db.commit()
    with use_clinic("b"):
        assert len(db.exec(select(m.Patient)).all()) == 1


def test_lookup_cache_is_per_clinic(db):
    for c in ("a", "b"):
        with use_clinic(c):
            db.add(_patient("P001", f"Name{c}")); db.commit()
    with use_clinic("a"):
        la = build_ctx(db)["labels"]["patient"]["P001"]
    with use_clinic("b"):
        lb = build_ctx(db)["labels"]["patient"]["P001"]
    assert "Namea" in la and "Nameb" in lb


def test_provision_clinic_creates_admin_and_catalog(db):
    provision_clinic(db, "northside", "Northside Clinic", "ns_admin", "S3cret!pass")
    u = db.exec(select(m.User).where(m.User.username == "ns_admin")).one()
    assert u.clinic_id == "northside"
    with use_clinic("northside"):
        assert len(db.exec(select(m.Service)).all()) >= 10
    with use_clinic("default"):
        assert db.exec(select(m.Service)).all() == []
    with pytest.raises(ValueError):
        provision_clinic(db, "northside", "dup", "other", "x")
