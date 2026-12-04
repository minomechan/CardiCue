import pytest
from sqlalchemy import text
from sqlmodel import Session, SQLModel, create_engine, select

from clinic_app import audit_integrity as ai
from clinic_app import models as m
from clinic_app import seed  # noqa: F401
from clinic_app.tenancy import use_clinic


@pytest.fixture()
def db(tmp_path):
    eng = create_engine(f"sqlite:///{tmp_path/'a.db'}")
    SQLModel.metadata.create_all(eng)
    with Session(eng) as s:
        yield s


def _log(s, clinic, n):
    with use_clinic(clinic):
        for i in range(n):
            s.add(m.AuditLog(username="u", action="UPDATE", entity="Patient", entity_code=f"P00{i}", detail=f"change {i}"))
            s.commit()


def test_chain_verifies_and_is_per_clinic(db):
    _log(db, "a", 4); _log(db, "b", 2)
    ra, rb = ai.verify_chain(db.connection(), "a"), ai.verify_chain(db.connection(), "b")
    assert ra["ok"] and ra["checked"] == 4 and rb["ok"] and rb["checked"] == 2 and ra["head"] != rb["head"]


def test_edit_in_place_is_detected(db):
    _log(db, "a", 4)
    db.exec(text("UPDATE auditlog SET detail='nothing to see' WHERE entity_code='P001'")); db.commit()
    r = ai.verify_chain(db.connection(), "a")
    assert not r["ok"] and "does not match" in r["reason"]


def test_deleted_middle_row_is_detected(db):
    _log(db, "a", 5)
    db.exec(text("DELETE FROM auditlog WHERE entity_code='P002'")); db.commit()
    r = ai.verify_chain(db.connection(), "a")
    assert not r["ok"] and "link broken" in r["reason"]


def test_app_cannot_update_or_delete_audit_rows(db):
    _log(db, "a", 2)
    with use_clinic("a"):
        row = db.exec(select(m.AuditLog)).first()
        row.detail = "edited"
        db.add(row)
        with pytest.raises(PermissionError):
            db.commit()
        db.rollback()
        db.delete(db.exec(select(m.AuditLog)).first())
        with pytest.raises(PermissionError):
            db.commit()
        db.rollback()
