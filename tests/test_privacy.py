from datetime import date

import pytest
from sqlmodel import Session, SQLModel, create_engine, select

from clinic_app import audit_integrity as ai
from clinic_app import models as m
from clinic_app import privacy
from clinic_app.tenancy import use_clinic


@pytest.fixture()
def db(tmp_path):
    eng = create_engine(f"sqlite:///{tmp_path/'p.db'}")
    SQLModel.metadata.create_all(eng)
    with Session(eng) as s:
        for c in ("a", "b"):
            with use_clinic(c):
                s.add(m.Patient(code="P001", first_name=f"Ann-{c}", last_name="Reyes", dob=date(1988, 5, 17), gender="F", phone="0917123",
                                email=f"{c}@x.io", address="12 Rizal St", medical_history="hypertension"))
                s.add(m.Allergy(code="AL001", patient_code="P001", allergen="penicillin", reaction="rash", severity="Severe"))
                s.commit()
        yield s


def test_export_contains_only_that_patient_and_clinic(db):
    with use_clinic("a"):
        d = privacy.export_patient(db, "P001", "admin")
    assert d["patient"]["first_name"] == "Ann-a" and d["clinic"] == "a"
    assert len(d["allergy"]) == 1 and "Ann-b" not in str(d)
    with use_clinic("a"):
        assert db.exec(select(m.AuditLog).where(m.AuditLog.action == "EXPORT")).one().username == "admin"


def test_anonymize_removes_identifiers_keeps_clinical_rows_and_other_clinic_untouched(db):
    with use_clinic("a"):
        privacy.anonymize_patient(db, "P001", "admin", "erasure request")
        p = db.exec(select(m.Patient)).one()
        assert (p.first_name, p.phone, p.email, p.address, p.medical_history) == ("Redacted", "", "", "", "")
        assert p.dob == date(1988, 1, 1) and p.last_name == "Patient P001"
        assert len(db.exec(select(m.Allergy)).all()) == 1            # clinical row kept, still linked
        assert db.exec(select(m.AuditLog).where(m.AuditLog.action == "ERASE")).one().detail.startswith("Patient de-identified")
        with pytest.raises(ValueError):
            privacy.anonymize_patient(db, "P001", "admin", "again")
    with use_clinic("b"):
        assert db.exec(select(m.Patient)).one().first_name == "Ann-b"
    assert ai.verify_chain(db.connection(), "a")["ok"]


def test_anonymize_requires_reason(db):
    with use_clinic("a"), pytest.raises(ValueError):
        privacy.anonymize_patient(db, "P001", "admin", "  ")
