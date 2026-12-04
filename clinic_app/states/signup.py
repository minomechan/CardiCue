# Copyright (c) 2026 Frances Angelica V. Tomales. All rights reserved.
# This source code is for educational/portfolio use only.
# Commercial use is strictly prohibited without written permission.
"""Staff self-signup with ONE-TIME invite codes (made by the admin in the top-bar menu: Staff invites).

A code works for exactly one account, expires, and fixes the role (doctor / nurse - never admin).
Consumed atomically in the same transaction that creates the user, so two people can't use one code, and a taken username
doesn't burn the code. Wrong codes are rate-limited.
"""
import re
import time
from datetime import datetime, timezone

import reflex as rx
from sqlalchemy import update as sa_update
from sqlmodel import select

from ..invites import InviteCode, INVITE_ROLES, hash_code, status_of
from ..models import AuditLog, Physician, Role, User
from ..tenancy import use_clinic
from ..utils import NAME_RE, PHONE_RE, hash_password, password_problem, smart_title
from .crud import next_code

SIGNUP_ROLES = INVITE_ROLES  # kept for old imports
USERNAME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{2,29}$")
MAX_BAD_CODES, LOCK_SECONDS = 8, 300
_bad_codes: list[float] = []


def invite_code() -> str:
    """Legacy no-op: the old global invite code no longer exists (one-time codes are made by the admin)."""
    return ""


def _throttled() -> bool:
    now = time.time()
    _bad_codes[:] = [t for t in _bad_codes if now - t < LOCK_SECONDS]
    return len(_bad_codes) >= MAX_BAD_CODES


def _lookup(s, code: str):
    """-> (InviteCode | None, error message)"""
    inv = s.exec(select(InviteCode).where(InviteCode.code_hash == hash_code(code))).first() if code.strip() else None
    if inv is None:
        return None, "Invalid invite code. Ask your clinic administrator for a new one."
    st = status_of(inv)
    if st == "Used":
        return None, "This invite code was already used. Ask your administrator for a new one."
    if st == "Expired":
        return None, "This invite code has expired. Ask your administrator for a new one."
    if st == "Revoked":
        return None, "This invite code was cancelled. Ask your administrator for a new one."
    return inv, ""


class SignupState(rx.State):
    full_name: str = ""
    username: str = ""
    password: str = ""
    confirm: str = ""
    invite: str = ""
    specialization: str = ""
    phone: str = ""
    show_password: bool = False
    error: str = ""
    invite_role: str = ""  # role fixed by a valid invite code ("" until a valid code was entered)
    invite_note: str = ""
    invite_linked: bool = False  # the invite is for an EXISTING doctor record: no specialization / phone to enter

    @rx.var
    def is_doctor(self) -> bool:
        return self.invite_role == "doctor" and not self.invite_linked

    @rx.event
    def set_full_name(self, v: str):
        self.full_name = v

    @rx.event
    def set_username(self, v: str):
        self.username = v

    @rx.event
    def set_password(self, v: str):
        self.password = v

    @rx.event
    def set_confirm(self, v: str):
        self.confirm = v

    @rx.event
    def set_invite(self, v: str):
        self.invite = v
        self.invite_role = self.invite_note = ""  # must be re-checked after any edit
        self.invite_linked = False

    @rx.event
    def set_specialization(self, v: str):
        self.specialization = v

    @rx.event
    def set_phone(self, v: str):
        self.phone = v

    @rx.event
    def toggle_show(self):
        self.show_password = not self.show_password

    @rx.event
    def prefill(self):
        """on_load of /signup: an invite link (/signup?code=XXXXX-XXXXX) fills and checks the code."""
        code = str((self.router.url.query_parameters or {}).get("code", ""))[:20]
        if code:
            self.invite = code
            return SignupState.check_invite

    @rx.event
    def check_invite(self):
        """Validate the code (on blur / after the link prefill) and lock the role it was made for."""
        self.error = ""
        code = self.invite.strip()
        if not code:
            self.invite_role = self.invite_note = ""
            return
        if _throttled():
            self.error = "Too many wrong invite codes. Try again in a few minutes."
            return
        with rx.session() as s:
            inv, err = _lookup(s, code)
            role = inv.role if inv else ""
            self.invite_linked = bool(inv and inv.physician_code)
        if err:
            _bad_codes.append(time.time())
            self.invite_role = self.invite_note = ""
            self.error = err
            return
        self.invite_role, self.invite_note = role, f"Valid invite - {role.capitalize()} account"

    def _validate_basic(self) -> str:
        name, u = self.full_name.strip(), self.username.strip().lower()
        if not self.invite.strip():
            return "Enter your one-time invite code."
        if not name or not NAME_RE.match(name) or len(name) > 100:
            return "Enter your full name (letters, spaces, . ' - only)."
        if not USERNAME_RE.match(u):
            return "Username: 3-30 characters, lowercase letters, numbers, . _ - (start with a letter or number)."
        if password_problem(self.password, u):
            return password_problem(self.password, u)
        if len(self.password) < 8:
            return "Password must be at least 8 characters."
        if self.password != self.confirm:
            return "Password and confirmation do not match."
        return ""

    @rx.event
    def submit(self):
        self.error = ""
        err = self._validate_basic()
        if err:
            self.error = err
            return
        if _throttled():
            self.error = "Too many wrong invite codes. Try again in a few minutes."
            return
        u, name = self.username.strip().lower(), smart_title(self.full_name.strip(), "name")
        with rx.session() as s:
            inv, err = _lookup(s, self.invite)
            if err:
                _bad_codes.append(time.time())
                self.error = err
                return
            inv_id, role_name, clinic, link = inv.id, inv.role, inv.clinic_id, inv.physician_code
            self.invite_role = role_name
            if role_name == "doctor" and not link:  # a new doctor describes themselves; a linked one already has a physician record
                if not self.specialization.strip():
                    self.error = "Doctors must enter a specialization (e.g. Cardiology)."
                    return
                if not PHONE_RE.match(self.phone.strip()):
                    self.error = "Enter a valid mobile number (09XXXXXXXXX or +639XXXXXXXXX)."
                    return
            if s.exec(select(User).where(User.username == u)).first():
                self.error = "That username is already taken."
                return
            role = s.exec(select(Role).where(Role.name == role_name)).first()
            if role is None:
                self.error = "That role is not set up yet. Contact the administrator."
                return
            # consume the code atomically: only one request can flip used_at from NULL
            res = s.execute(sa_update(InviteCode).where(InviteCode.id == inv_id, InviteCode.used_at.is_(None), InviteCode.revoked.is_(False))
                            .values(used_at=datetime.now(timezone.utc), used_by=u))
            if res.rowcount != 1:
                s.rollback()
                self.error = "This invite code was already used. Ask your administrator for a new one."
                return
            pw_hash, salt = hash_password(self.password)
            phys_code = ""
            with use_clinic(clinic):
                if role_name == "doctor" and link:  # the admin picked an existing doctor: this login belongs to that record
                    if s.exec(select(Physician).where(Physician.code == link)).first() is None or s.exec(select(User).where(User.physician_code == link)).first():
                        s.rollback()
                        self.error = "That doctor record is no longer available. Ask your administrator for a new invite."
                        return
                    phys_code = link
                elif role_name == "doctor":  # a doctor also becomes a Physician so appointments can be booked with them
                    phys_code = next_code(s, Physician, "DR", 3)
                    parts = name.replace("Dr.", "").replace("Dr ", "").split()
                    first, last = (parts[0], " ".join(parts[1:])) if len(parts) > 1 else (parts[0] if parts else name, "-")
                    s.add(Physician(code=phys_code, first_name=first, last_name=last,
                                    specialization=self.specialization.strip()[:100], phone=self.phone.strip(), status="Active"))
                s.add(User(username=u, full_name=name, role_id=role.id, password_hash=pw_hash, salt=salt, is_active=True, clinic_id=clinic, physician_code=phys_code))
                s.add(AuditLog(timestamp=datetime.now(timezone.utc), username=u, action="CREATE", entity="User", entity_code=u,
                               detail=f"Signed up as {role_name} with a one-time invite"))
                s.commit()
        self.password = self.confirm = self.invite = ""
        self.invite_role = self.invite_note = ""
        return [rx.redirect("/login"), rx.toast.success("Account created. You can sign in now.")]
