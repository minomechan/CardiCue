# Copyright (c) 2026 Frances Angelica V. Tomales. All rights reserved.
# This source code is for educational/portfolio use only.
# Commercial use is strictly prohibited without written permission.
"""Forgot password: the admin makes a one-time reset code (Staff -> Accounts); the person enters it here with their username and a new password.
The code works once, lasts 24 h, and only its hash is stored. Wrong guesses are rate-limited like invite codes."""
import time
from datetime import datetime, timezone

import reflex as rx
from sqlalchemy import update as sa_update
from sqlmodel import select

from ..invites import ResetCode, as_utc, hash_code
from ..models import AuditLog, AuthSession, User
from ..tenancy import use_clinic
from ..utils import hash_password, password_problem
from .auth import _SESS_CACHE

MAX_BAD, LOCK_SECONDS = 8, 300
_bad: list[float] = []


def _throttled() -> bool:
    now = time.time()
    _bad[:] = [t for t in _bad if now - t < LOCK_SECONDS]
    return len(_bad) >= MAX_BAD


class ResetState(rx.State):
    username: str = ""
    code: str = ""
    password: str = ""
    confirm: str = ""
    show_password: bool = False
    error: str = ""

    @rx.event
    def set_username(self, v: str):
        self.username = v

    @rx.event
    def set_code(self, v: str):
        self.code = v

    @rx.event
    def set_password(self, v: str):
        self.password = v

    @rx.event
    def set_confirm(self, v: str):
        self.confirm = v

    @rx.event
    def toggle_show(self):
        self.show_password = not self.show_password

    @rx.event
    def submit(self):
        self.error = ""
        u = self.username.strip().lower()
        if not u or not self.code.strip():
            self.error = "Enter your username and the reset code from your administrator."
            return
        if password_problem(self.password, u):
            self.error = password_problem(self.password, u)
            return
        if self.password != self.confirm:
            self.error = "Password and confirmation do not match."
            return
        if _throttled():
            self.error = "Too many wrong codes. Try again in a few minutes."
            return
        bad = "That username or reset code is not valid (or it has expired). Ask your administrator for a new code."
        with rx.session() as s:
            rc = s.exec(select(ResetCode).where(ResetCode.code_hash == hash_code(self.code))).first()
            user = s.exec(select(User).where(User.username == u)).first()
            if (rc is None or user is None or rc.username != u or rc.used_at is not None or as_utc(rc.expires_at) < datetime.now(timezone.utc)
                    or not user.is_active):
                _bad.append(time.time())
                self.error = bad
                return
            res = s.execute(sa_update(ResetCode).where(ResetCode.id == rc.id, ResetCode.used_at.is_(None)).values(used_at=datetime.now(timezone.utc)))
            if res.rowcount != 1:  # someone else used it a moment ago
                s.rollback()
                self.error = bad
                return
            user.password_hash, user.salt = hash_password(self.password)
            s.add(user)
            for sess in s.exec(select(AuthSession).where(AuthSession.user_id == user.id)).all():
                s.delete(sess)  # every old sign-in is ended
            clinic = user.clinic_id
            with use_clinic(clinic):
                s.add(AuditLog(timestamp=datetime.now(timezone.utc), username=u, action="UPDATE", entity="User", entity_code=u,
                               detail="Password reset with a one-time code"))
                s.commit()
        _SESS_CACHE.clear()
        self.password = self.confirm = self.code = ""
        return [rx.redirect("/login"), rx.toast.success("Password changed. You can sign in now.")]
