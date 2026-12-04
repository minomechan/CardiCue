# Copyright (c) 2026 Frances Angelica V. Tomales. All rights reserved.
# This source code is for educational/portfolio use only.
# Commercial use is strictly prohibited without written permission.
"""Authentication: PBKDF2-hashed passwords, server-side sessions, RBAC, login lockout."""
import asyncio
import secrets
import threading
import time
from datetime import datetime, timedelta, timezone

import reflex as rx
from sqlmodel import select

from ..models import AuthSession, Clinic, Role, User
from .. import ratelimit
from ..scope import DENY_ALL, resolve_physician_code, scope_for, set_scope
from ..tenancy import set_clinic
from ..utils import PERMISSIONS, hash_password, now_str, password_problem, verify_password

SESSION_HOURS = 8
# `_load_session` ran 4 queries (session, user, clinic, role) on EVERY page load / guard / assistant message. A valid session is now
# remembered in memory for a few seconds per token. Logout forgets it at once; deactivating a user / clinic or editing a role takes
# effect within _SESS_TTL seconds (it is re-read from the database after that). A different server process has its own cache.
_SESS_TTL = 15.0
_SESS_CACHE: dict[str, tuple] = {}  # token -> (checked at, expires_at, username, full_name, role name, clinic_id, role_id, physician_code)
MAX_ATTEMPTS = 5
LOCK_SECONDS = 300


def _logout_db(token: str, username: str, clinic_id: str) -> None:
    """Background half of logout: drop the session row + audit entry (never raises)."""
    try:
        set_clinic(clinic_id)
        with rx.session() as s:
            sess = s.exec(select(AuthSession).where(AuthSession.token == token)).first() if token else None
            if sess:
                s.delete(sess)
            from ..models import AuditLog
            s.add(AuditLog(timestamp=datetime.now(timezone.utc), username=username, action="LOGOUT", entity="Session", detail="Signed out"))
            s.commit()
    except Exception:
        pass
    finally:
        set_clinic(None)


class AuthState(rx.State):
    auth_token: str = rx.LocalStorage("", name="clinic_auth_token")
    is_authed: bool = False
    _last_active: float = 0.0  # backend-only: time of the last event (idle timeout)
    clinic_id: str = ""  # tenant of the signed-in user; the TenantMiddleware activates it for every event
    username: str = ""
    full_name: str = ""
    role: str = ""
    role_id: int = 0
    @rx.var
    def perms(self) -> list[str]:
        """Permission keys of the signed-in role (the UI hides buttons the role could not use anyway; the server still enforces)."""
        return list(PERMISSIONS.get(self.role, []))

    _physician_code: str = ""  # backend-only: the physician record of a doctor login (drives the record-level scope, see scope.py)

    # login form
    login_user: str = ""
    login_pass: str = ""
    login_error: str = ""
    show_password: bool = False
    logging_in: bool = False

    # profile / change-password dialog
    profile_open: bool = False
    old_pass: str = ""
    new_pass: str = ""
    confirm_pass: str = ""
    pass_error: str = ""

    @rx.event
    def set_login_user(self, v: str):
        self.login_user = v

    @rx.event
    def set_login_pass(self, v: str):
        self.login_pass = v

    @rx.event
    def toggle_password(self):
        self.show_password = not self.show_password

    @rx.event
    def set_profile_open(self, v: bool):
        self.profile_open = v
        self.old_pass = self.new_pass = self.confirm_pass = self.pass_error = ""

    @rx.event
    def set_old_pass(self, v: str):
        self.old_pass = v

    @rx.event
    def set_new_pass(self, v: str):
        self.new_pass = v

    @rx.event
    def set_confirm_pass(self, v: str):
        self.confirm_pass = v

    # ---- guards -----------------------------------------------------------------
    @rx.event
    def require_auth(self):
        """on_load guard for protected pages."""
        if self._load_session():
            return
        return rx.redirect("/login")

    @rx.event
    def redirect_if_authed(self):
        """on_load for the login page."""
        if self._load_session():
            return rx.redirect("/dashboard")

    def _apply_identity(self, username: str, full_name: str, role: str, clinic_id: str, role_id: int, physician_code: str = "") -> None:
        # assign only what changed: every assignment is a state delta sent to the browser
        for k, v in (("username", username), ("full_name", full_name), ("role", role), ("clinic_id", clinic_id), ("role_id", role_id)):
            if getattr(self, k) != v:
                setattr(self, k, v)
        if self._physician_code != physician_code:
            self._physician_code = physician_code
        set_clinic(clinic_id)
        set_scope(scope_for(role, physician_code))  # doctors: only their own patients from here on
        if not self.is_authed:
            self.is_authed = True

    def _load_session(self) -> bool:
        tok = self.auth_token
        if not tok:
            self.is_authed = False
            return False
        hit = _SESS_CACHE.get(tok)
        if hit is not None and time.monotonic() - hit[0] < _SESS_TTL:
            try:
                fresh = hit[1] > datetime.now(timezone.utc)
            except TypeError:
                fresh = False
            if fresh:
                self._apply_identity(*hit[2:])
                return True
        _SESS_CACHE.pop(tok, None)
        with rx.session() as s:
            sess = s.exec(select(AuthSession).where(AuthSession.token == tok)).first()
            if not sess or sess.expires_at < datetime.now(timezone.utc):
                if sess:
                    s.delete(sess)
                    s.commit()
                self.is_authed = False
                self.auth_token = ""
                return False
            user = s.get(User, sess.user_id)
            if not user or not user.is_active:
                self.is_authed = False
                return False
            clinic = s.exec(select(Clinic).where(Clinic.code == user.clinic_id)).first()
            if not clinic or clinic.status != "Active":
                self.is_authed = False
                return False
            role = s.get(Role, user.role_id) if user.role_id else None
            role_name = role.name if role else ""
            phys = ""
            if role_name == "doctor":
                set_clinic(user.clinic_id)  # the name fallback reads the clinic's physicians
                phys = resolve_physician_code(s, user)
            ident = (user.username, user.full_name, role_name, user.clinic_id, user.role_id or 0, phys)
            expires = sess.expires_at
        if len(_SESS_CACHE) > 500:
            _SESS_CACHE.clear()
        _SESS_CACHE[tok] = (time.monotonic(), expires, *ident)
        self._apply_identity(*ident)
        return True

    # ---- login / logout -----------------------------------------------------------
    @rx.event
    async def login(self):
        self.login_error = ""
        u = self.login_user.strip().lower()
        if not u or not self.login_pass:
            self.login_error = "Enter your username and password."
            return
        try:
            ip = self.router.session.client_ip
        except Exception:
            ip = "unknown"
        wait = ratelimit.login_ip.blocked(ip)
        if wait:
            self.login_error = f"Too many failed attempts from this device. Try again in {max(1, wait // 60)} minute(s)."
            return
        with rx.session() as s:
            user = s.exec(select(User).where(User.username == u)).first()
            if not user:
                ratelimit.login_ip.add(ip)
                self.login_error = "Invalid username or password."
                return
            # persistent lockout tracking via auth_session failures is not modeled;
            # use in-memory counter keyed by username, cleared on successful login
            recent = [t for t in _failed.get(u, []) if time.time() - t < LOCK_SECONDS]
            _failed[u] = recent
            if len(recent) >= MAX_ATTEMPTS:
                self.login_error = "Too many failed attempts. Try again in a few minutes."
                return
            # PBKDF2 (200k rounds) takes ~100 ms of pure CPU: run it in a worker thread so every other user's page / click keeps flowing
            if not await asyncio.to_thread(verify_password, self.login_pass, user.password_hash, user.salt):
                ratelimit.login_ip.add(ip)
                _failed.setdefault(u, []).append(time.time())
                left = MAX_ATTEMPTS - len(_failed[u])
                self.login_error = f"Invalid username or password. {max(left, 0)} attempt(s) left."
                self.login_pass = ""
                return
            clinic = s.exec(select(Clinic).where(Clinic.code == user.clinic_id)).first()
            if not clinic or clinic.status != "Active":
                self.login_error = "This clinic account is not active."
                return
            set_clinic(user.clinic_id)
            token = secrets.token_urlsafe(32)
            s.add(AuthSession(token=token, user_id=user.id,
                              expires_at=(datetime.now(timezone.utc) + timedelta(hours=SESSION_HOURS))))
            role = s.get(Role, user.role_id) if user.role_id else None
            from ..models import AuditLog
            s.add(AuditLog(timestamp=datetime.now(timezone.utc), username=user.username, action="LOGIN", entity="Session", detail="Signed in"))
            s.commit()
            # Capture user data before session closes (avoids DetachedInstanceError)
            username = user.username
            full_name = user.full_name
            role_name = role.name if role else ""
            role_id = user.role_id or 0
            clinic_id = user.clinic_id
            phys = resolve_physician_code(s, user) if role_name == "doctor" else ""
        _failed.pop(u, None)
        self._last_active = time.time()
        self.clinic_id = clinic_id
        self.auth_token = token
        self.login_pass = ""
        self.is_authed = True
        self.username = username
        self.full_name = full_name
        self.role = role_name
        self.role_id = role_id
        self._physician_code = phys
        set_scope(scope_for(role_name, phys))
        from .context import PatientContextState  # a previous user's open chart / pinned patients (e.g. after an idle sign-out) must not carry over
        (await self.get_state(PatientContextState)).reset()
        out = [rx.redirect("/dashboard"), rx.toast.success("Welcome back!")]
        if role_name == "doctor" and not phys:  # RBAC audit #2: say so at sign-in (not mid-rush-hour when every list comes up empty)
            out.append(rx.toast.warning("Your login is not linked to a physician record, so you will see no patients. "
                                        "Ask the admin to link it under Physicians before clinic starts.", duration=15000))
        return out

    @rx.event
    def touch(self):
        """Browser heartbeat (components/layout.py _HEARTBEAT_JS): sent once a minute while the person is really at the keyboard, so the
        idle timer (tenant_middleware.py) only ever counts real inactivity - a long note or a bill being keyed in never times out."""
        return

    @rx.event
    def logout(self):
        """Sign out instantly: state + cookie are cleared and the browser is redirected right away; deleting the server-side
        session row and writing the audit line happen in a worker thread (they used to block the redirect)."""
        tok, user, clinic = self.auth_token, self.username, self.clinic_id
        _SESS_CACHE.pop(tok, None)
        self.auth_token = ""
        self.is_authed = False
        self.username = self.full_name = self.role = ""
        self.role_id = 0
        self.clinic_id = ""
        self._physician_code = ""
        set_clinic(None)
        set_scope(DENY_ALL)
        threading.Thread(target=_logout_db, args=(tok, user, clinic), daemon=True).start()
        # Reflex keeps ALL server-side state (open patient drawer, pinned patients, list rows, chat ...) per browser tab, not per user.
        # Dropping the tab's Reflex token + a full navigation gives the next person who signs in on this tab a brand-new, empty state,
        # so nothing of the previous user (patients, notes, balances) can be seen by them. It is also faster than a client-side redirect.
        return rx.call_script("window.sessionStorage.removeItem('token'); window.location.replace('/login');")

    @rx.event
    def change_password(self):
        self.pass_error = ""
        problem = password_problem(self.new_pass, self.username)
        if problem:
            self.pass_error = problem
            return
        if self.new_pass != self.confirm_pass:
            self.pass_error = "New password and confirmation do not match."
            return
        with rx.session() as s:
            user = s.exec(select(User).where(User.username == self.username)).first()
            if not user or not verify_password(self.old_pass, user.password_hash, user.salt):
                self.pass_error = "Current password is incorrect."
                return
            user.password_hash, user.salt = hash_password(self.new_pass)
            s.add(user)
            from ..models import AuditLog
            s.add(AuditLog(timestamp=datetime.now(timezone.utc), username=self.username, action="UPDATE", entity="User",
                           entity_code=self.username, detail="Password changed"))
            s.commit()
        self.profile_open = False
        self.old_pass = self.new_pass = self.confirm_pass = ""
        return rx.toast.success("Password updated.")


_failed: dict[str, list[float]] = {}  # username -> timestamps of recent failures
