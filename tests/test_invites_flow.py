"""Staff invites -> signup -> accounts -> forgot password, driven through the real event handlers on an in-memory DB
(the handlers' plain functions are called with a stand-in `self`, so no Reflex server is needed)."""
import asyncio
import contextlib
from types import SimpleNamespace

import pytest
from sqlmodel import SQLModel, Session, create_engine, select
from sqlalchemy.pool import StaticPool

import reflex as rx
from clinic_app.models import AuthSession, Physician, Role, User
from clinic_app.invites import InviteCode, ResetCode
from clinic_app.states import invite_admin as IA, reset_pw as RP, signup as SU
from clinic_app.states.invite_admin import InviteState, NEW_DOCTOR
from clinic_app.utils import hash_password, verify_password

PW = "Sup3rSecret-pass"


def _run(coro):
    return asyncio.run(coro)


@pytest.fixture
def world(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    SQLModel.metadata.create_all(engine)

    @contextlib.contextmanager
    def fake_session():
        with Session(engine, expire_on_commit=False) as s:
            yield s
    monkeypatch.setattr(rx, "session", fake_session)
    with Session(engine) as s:
        roles = {n: Role(name=n, description=n, permissions="[]") for n in ("admin", "doctor", "nurse")}
        s.add_all(roles.values())
        s.commit()
        h, salt = hash_password("admin123456")
        s.add(User(username="admin", full_name="Admin", role_id=roles["admin"].id, password_hash=h, salt=salt, clinic_id="default"))
        s.add(Physician(code="DR001", first_name="Ana", last_name="Cruz", specialization="Cardiology", phone="09171234567"))
        s.add(Physician(code="DR002", first_name="Ben", last_name="Lim", specialization="Cardiology", phone="09171234568"))
        s.commit()
    return engine


def _admin_self():
    me = SimpleNamespace(show=False, role="doctor", label="", expiry="7 days", new_code="", error="", rows=[], tab="invites", doctor_opts=[NEW_DOCTOR],
                         doctor_pick=NEW_DOCTOR, accounts=[], reset_code="", reset_user="")
    auth = SimpleNamespace(clinic_id="default", username="admin", role="admin")

    async def _admin():
        return auth
    me._admin = _admin
    me._reload = lambda cid: InviteState._reload(me, cid)
    me._reload_people = lambda cid: InviteState._reload_people(me, cid)
    me._managed = lambda s, a, u: InviteState._managed(me, s, a, u)
    return me


def _signup_self(code, name="Ana Cruz", user="dr.ana"):
    me = SimpleNamespace(full_name=name, username=user, password=PW, confirm=PW, invite=code, specialization="", phone="", show_password=False,
                         error="", invite_role="", invite_note="", invite_linked=False)
    me._validate_basic = lambda: SU.SignupState._validate_basic(me)
    return me


def test_doctor_picker_lists_unlinked_doctors_only(world):
    me = _admin_self()
    InviteState._reload_people(me, "default")
    assert me.doctor_opts == [NEW_DOCTOR, "DR001 - Dr. Ana Cruz", "DR002 - Dr. Ben Lim"]
    me.doctor_pick = "DR001 - Dr. Ana Cruz"
    _run(InviteState.generate.fn(me))
    assert me.new_code and not me.error
    assert "DR001 - Dr. Ana Cruz" not in me.doctor_opts and "DR002 - Dr. Ben Lim" in me.doctor_opts  # a pending invite reserves the doctor
    assert me.doctor_pick == NEW_DOCTOR


def test_invite_for_existing_doctor_links_login_and_no_duplicate_physician(world):
    me = _admin_self()
    me.doctor_pick = "DR001 - Dr. Ana Cruz"
    _run(InviteState.generate.fn(me))
    su = _signup_self(me.new_code)
    SU.SignupState.submit.fn(su)
    assert su.error == ""
    with Session(world) as s:
        u = s.exec(select(User).where(User.username == "dr.ana")).one()
        assert u.physician_code == "DR001"
        assert len(s.exec(select(Physician)).all()) == 2  # no third doctor was created
    InviteState._reload_people(me, "default")
    assert "DR001 - Dr. Ana Cruz" not in me.doctor_opts  # has an account now
    assert any(a["username"] == "dr.ana" and a["linked"].startswith("DR001") for a in me.accounts)


def test_new_doctor_invite_needs_details_and_creates_physician(world):
    me = _admin_self()
    _run(InviteState.generate.fn(me))  # NEW_DOCTOR
    su = _signup_self(me.new_code, name="Cora Diaz", user="dr.cora")
    SU.SignupState.submit.fn(su)
    assert "specialization" in su.error.lower()
    su.specialization, su.phone = "Cardiology", "09171234569"
    SU.SignupState.submit.fn(su)
    assert su.error == ""
    with Session(world) as s:
        u = s.exec(select(User).where(User.username == "dr.cora")).one()
        assert u.physician_code == "DR003"
        assert s.exec(select(Physician).where(Physician.code == "DR003")).one().specialization == "Cardiology"


def test_non_doctor_invite_needs_a_name(world):
    me = _admin_self()
    me.role = "nurse"
    _run(InviteState.generate.fn(me))
    assert me.error and not me.new_code
    me.label = "Nina Cole"
    _run(InviteState.generate.fn(me))
    assert me.new_code and not me.error


def test_reset_code_flow(world):
    me = _admin_self()
    me.role = "nurse"
    me.label = "Nina Cole"
    _run(InviteState.generate.fn(me))
    su = _signup_self(me.new_code, name="Nina Cole", user="nina.cole")
    SU.SignupState.submit.fn(su)
    assert su.error == ""
    with Session(world) as s:  # she is signed in somewhere
        uid = s.exec(select(User).where(User.username == "nina.cole")).one().id
        from datetime import datetime, timedelta, timezone
        s.add(AuthSession(token="t1", user_id=uid, expires_at=datetime.now(timezone.utc) + timedelta(hours=1)))
        s.commit()
    _run(InviteState.reset_password.fn(me, "nina.cole"))
    assert me.reset_code and me.reset_user == "nina.cole"
    rs = SimpleNamespace(username="nina.cole", code=me.reset_code, password="Brand-new-pass9", confirm="Brand-new-pass9", error="", show_password=False)
    RP.ResetState.submit.fn(rs)
    assert rs.error == ""
    with Session(world) as s:
        u = s.exec(select(User).where(User.username == "nina.cole")).one()
        assert verify_password("Brand-new-pass9", u.password_hash, u.salt)
        assert s.exec(select(AuthSession).where(AuthSession.user_id == u.id)).all() == []  # old sign-ins ended
    rs.password = rs.confirm = "Another-pass-77"
    RP.ResetState.submit.fn(rs)
    assert rs.error  # the code works once
    # wrong user for a valid code
    _run(InviteState.reset_password.fn(me, "nina.cole"))
    rs2 = SimpleNamespace(username="admin", code=me.reset_code, password="Brand-new-pass9", confirm="Brand-new-pass9", error="", show_password=False)
    RP.ResetState.submit.fn(rs2)
    assert rs2.error


def test_admin_cannot_be_reset_or_disabled_and_disable_works(world):
    me = _admin_self()
    _run(InviteState.reset_password.fn(me, "admin"))
    assert me.error and not me.reset_code
    me.role = "nurse"
    me.label = "Nina Cole"
    _run(InviteState.generate.fn(me))
    SU.SignupState.submit.fn(_signup_self(me.new_code, name="Nina Cole", user="nina.cole"))
    me.error = ""
    _run(InviteState.toggle_active.fn(me, "nina.cole"))
    with Session(world) as s:
        assert s.exec(select(User).where(User.username == "nina.cole")).one().is_active is False
