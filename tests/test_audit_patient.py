"""AuditLog.patient_code: filled centrally, used so a doctor sees what colleagues did to THEIR patients (and only those)."""
from datetime import date

import pytest
from sqlalchemy import text
from sqlmodel import select

from clinic_app.audit_integrity import backfill_patient_codes, verify_chain
from clinic_app.models import AuditLog
from clinic_app.scope import Scope, audit_doctor_context, audit_row_visible, audit_visible_clause, use_scope
from clinic_app.tenancy import use_clinic
from tests.test_scope import world  # noqa: F401  (fixture world: DR001 panel P001,P003 / DR002 panel P002,P004)

AMADA, CAGUIOA = Scope("DR001"), Scope("DR002")

ROWS = [  # (username, action, entity, entity_code)
    ("nina", "UPDATE", "Charge", "CH001"),            # P001  -> Amada yes
    ("nina", "UPDATE", "Charge", "CH002"),            # P002  -> Amada no
    ("nina", "UPDATE", "Medication Order", "M001"),   # P001  -> Amada yes (nurse moved HER order)
    ("nina", "UPDATE", "Medication Order", "M002"),   # P002  -> no
    ("nina", "UPDATE", "Appointment", "A001"),        # own appointment -> yes
    ("nina", "UPDATE", "Appointment", "A002"),        # DR002's appointment -> no
    ("caguioa", "UPDATE", "Consultation", "C001"),    # a doctor's note (P003 is Amada's patient!) -> never
    ("nina", "LOGIN", "Session", ""),                 # sign-in -> never
    ("nina", "CREATE", "User", "x"),                  # account admin -> never
    ("nina", "VIEW", "Patient", "P001"),              # patient record of her panel -> yes
    ("nina", "VIEW", "Patient", "P005"),              # nobody's patient -> no
    ("amada", "UPDATE", "Charge", "CH002"),           # her OWN action, even outside her panel -> yes
]


@pytest.fixture
def audited(world):  # noqa: F811
    for u, a, e, c in ROWS:
        world.add(AuditLog(username=u, action=a, entity=e, entity_code=c, detail="x"))
    world.commit()
    return world


def test_patient_code_is_filled_centrally(audited):
    got = {(r.entity, r.entity_code): r.patient_code for r in audited.exec(select(AuditLog)).all()}
    assert got[("Charge", "CH001")] == "P001" and got[("Charge", "CH002")] == "P002"
    assert got[("Medication Order", "M001")] == "P001"
    assert got[("Appointment", "A002")] == "P002" and got[("Consultation", "C001")] == "P003"
    assert got[("Patient", "P001")] == "P001"
    assert got[("Session", "")] == "" and got[("User", "x")] == ""


def test_fallback_to_patient_named_in_text_when_row_is_gone(world):
    world.add(AuditLog(username="u", action="DELETE", entity="Charge", entity_code="CH999", detail="Deleted charge for P003"))
    world.commit()
    assert world.exec(select(AuditLog.patient_code)).first() == "P003"


def test_hash_chain_still_verifies(audited):
    r = verify_chain(audited.connection(), "default")
    assert r["ok"] and r["checked"] == len(ROWS)


def _py_visible(s, role, me, scope):
    with use_scope(scope):
        panel, own = audit_doctor_context(s) if role == "doctor" else (frozenset(), frozenset())
    return {(r.entity, r.entity_code, r.username, r.action) for r in s.exec(select(AuditLog)).all()
            if audit_row_visible(role, me, r.username, r.entity, r.action, r.patient_code, r.entity_code, panel, own)}


def _sql_visible(s, role, me, scope):
    with use_scope(scope):
        w = audit_visible_clause(role, me)
        q = select(AuditLog) if w is None else select(AuditLog).where(w)
        return {(r.entity, r.entity_code, r.username, r.action) for r in s.exec(q).all()}


def test_doctor_sees_colleague_work_on_own_patients_only(audited):
    seen = _py_visible(audited, "doctor", "amada", AMADA)
    assert ("Charge", "CH001", "nina", "UPDATE") in seen
    assert ("Medication Order", "M001", "nina", "UPDATE") in seen
    assert ("Appointment", "A001", "nina", "UPDATE") in seen
    assert ("Patient", "P001", "nina", "VIEW") in seen
    assert ("Charge", "CH002", "amada", "UPDATE") in seen  # own action
    for hidden in (("Charge", "CH002", "nina", "UPDATE"), ("Medication Order", "M002", "nina", "UPDATE"),
                   ("Appointment", "A002", "nina", "UPDATE"), ("Consultation", "C001", "caguioa", "UPDATE"),
                   ("Session", "", "nina", "LOGIN"), ("User", "x", "nina", "CREATE"), ("Patient", "P005", "nina", "VIEW")):
        assert hidden not in seen, hidden


@pytest.mark.parametrize("role,me,scope", [("doctor", "amada", AMADA), ("doctor", "caguioa", CAGUIOA), ("nurse", "nina", None),
                                           ("nurse", "ghost", None), ("admin", "x", None), ("doctor", "unlinked", Scope("")),
                                           ("doctor", "", AMADA), ("receptionist", "nina", None)])
def test_python_filter_equals_sql_clause(audited, role, me, scope):
    assert _py_visible(audited, role, me, scope) == _sql_visible(audited, role, me, scope)


def test_unlinked_doctor_sees_only_own_actions(audited):
    assert _py_visible(audited, "doctor", "amada", Scope("")) == {("Charge", "CH002", "amada", "UPDATE")}


def test_second_doctor_gets_own_view(audited):
    seen = _py_visible(audited, "doctor", "caguioa", CAGUIOA)
    assert ("Charge", "CH002", "nina", "UPDATE") in seen and ("Charge", "CH001", "nina", "UPDATE") not in seen
    assert ("Consultation", "C001", "caguioa", "UPDATE") in seen  # own note


def test_backfill_fills_old_rows_and_is_idempotent(world):
    world.add(AuditLog(username="u", action="UPDATE", entity="Charge", entity_code="CH003", detail="old"))
    world.add(AuditLog(username="u", action="VIEW", entity="Patient", entity_code="P004", detail="old"))
    world.commit()
    eng = world.get_bind()
    world.execute(text("UPDATE auditlog SET patient_code = ''"))  # as if written before the column existed
    world.commit()
    assert backfill_patient_codes(eng) == 2
    assert sorted(world.exec(select(AuditLog.patient_code)).all()) == ["P003", "P004"]
    assert backfill_patient_codes(eng) == 0
    assert verify_chain(world.connection(), "default")["ok"]


def test_two_audit_rows_in_one_commit_do_not_fork_the_chain():
    """Latent bug found while testing: rows flushed together all chained to the same parent, so verify_chain cried 'tampering'."""
    from sqlmodel import Session, SQLModel, create_engine
    eng = create_engine("sqlite:///:memory:")
    SQLModel.metadata.create_all(eng)
    with use_clinic("default"), Session(eng) as s:
        for i in range(4):
            s.add(AuditLog(username="a", action="X", entity="User", detail=f"d{i}"))
        s.commit()
        s.add(AuditLog(username="a", action="X", entity="User", detail="later"))
        s.commit()
        assert verify_chain(s.connection(), "default") == {**verify_chain(s.connection(), "default"), "ok": True, "checked": 5}
        s.add(AuditLog(username="a", action="X", entity="User", detail="rolled back"))
        s.rollback()
        s.add(AuditLog(username="a", action="X", entity="User", detail="after rollback"))
        s.commit()
        assert verify_chain(s.connection(), "default")["ok"]
