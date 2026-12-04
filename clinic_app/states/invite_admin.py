# Copyright (c) 2026 Frances Angelica V. Tomales. All rights reserved.
# This source code is for educational/portfolio use only.
# Commercial use is strictly prohibited without written permission.
"""Admin-only: create / revoke one-time staff invite codes (top-bar menu -> Staff invites)."""
from datetime import datetime, timedelta, timezone

import reflex as rx
from sqlmodel import select

from ..invites import EXPIRY_CHOICES, INVITE_ROLES, InviteCode, ResetCode, as_utc, hash_code, new_code, status_of
from ..models import AuditLog, AuthSession, Physician, Role, User
from ..tenancy import use_clinic
from ..utils import full_name
from .auth import _SESS_CACHE, AuthState

MAX_ACTIVE = 50
RESET_HOURS = 24
NEW_DOCTOR = "+ Add a new doctor"  # first choice of the doctor picker: no existing physician record, the doctor fills in their own details at signup


def _fmt(dt) -> str:
    return as_utc(dt).strftime("%d %b %Y") if dt else ""


class InviteState(rx.State):
    show: bool = False
    role: str = "doctor"
    label: str = ""
    expiry: str = "7 days"
    new_code: str = ""  # plain code, shown ONCE right after creating it (only its hash is stored)
    error: str = ""
    rows: list[dict[str, str]] = []
    tab: str = "invites"
    doctor_opts: list[str] = [NEW_DOCTOR]  # "DR001 - Dr. Ana Cruz": doctors with no login and no pending invite (rebuilt when the dialog opens / an invite changes)
    doctor_pick: str = NEW_DOCTOR
    accounts: list[dict[str, str]] = []
    reset_code: str = ""  # plain reset code, shown ONCE (only its hash is stored)
    reset_user: str = ""

    async def _admin(self):
        """Every event re-checks the session AND the admin role on the server."""
        auth = await self.get_state(AuthState)
        if auth.auth_token and auth._load_session() and auth.role == "admin":
            return auth
        return None

    def _reload(self, clinic_id: str):
        out = []
        with rx.session() as s:
            items = s.exec(select(InviteCode).where(InviteCode.clinic_id == clinic_id).order_by(InviteCode.id.desc()).limit(30)).all()
            for i in items:
                st = status_of(i)
                out.append({"id": str(i.id), "label": i.label or "-", "role": i.role.capitalize(), "status": st,
                            "created": _fmt(i.created_at), "expires": _fmt(i.expires_at), "used_by": i.used_by,
                            "can_revoke": "1" if st == "Active" else "0"})
        self.rows = out
        self._reload_people(clinic_id)

    def _reload_people(self, clinic_id: str):
        """Doctor picker + Accounts tab. Runs only while the dialog is open / after a change in it, never on a normal page render."""
        with rx.session() as s:
            taken = {c for c in s.exec(select(User.physician_code).where(User.clinic_id == clinic_id)).all() if c}
            taken |= {c for c in s.exec(select(InviteCode.physician_code).where(InviteCode.clinic_id == clinic_id, InviteCode.revoked.is_(False),
                                                                               InviteCode.used_at.is_(None))).all() if c}
            docs = {d.code: f"{d.code} - Dr. {full_name(d.first_name, d.middle_name, d.last_name)}"
                    for d in s.exec(select(Physician).where(Physician.status == "Active").order_by(Physician.code)).all()}
            roles = {r.id: r.name for r in s.exec(select(Role)).all()}
            users = s.exec(select(User).where(User.clinic_id == clinic_id).order_by(User.username)).all()
            accts = [{"name": u.full_name or u.username, "username": u.username, "role": (roles.get(u.role_id) or "unassigned").capitalize(),
                      "linked": docs.get(u.physician_code, "") if u.physician_code else "",
                      "active": "Active" if u.is_active else "Disabled",
                      "can_manage": "1" if (roles.get(u.role_id) != "admin") else "0"} for u in users]
        self.doctor_opts = [NEW_DOCTOR] + [lab for code, lab in docs.items() if code not in taken]
        if self.doctor_pick not in self.doctor_opts:
            self.doctor_pick = NEW_DOCTOR
        self.accounts = accts

    @rx.event
    async def open_dialog(self):
        auth = await self._admin()
        if not auth:
            return rx.toast.error("Only the clinic administrator can manage invites.")
        self.show, self.new_code, self.error, self.reset_code, self.reset_user = True, "", "", "", ""
        self._reload(auth.clinic_id)

    @rx.event
    def set_show(self, v: bool):
        self.show = v
        if not v:
            self.new_code = self.error = self.reset_code = self.reset_user = ""  # plain codes are never kept after closing

    @rx.event
    def set_role(self, v: str):
        self.role = v if v in INVITE_ROLES else "doctor"

    @rx.event
    def set_tab(self, v: str):
        self.tab = v if v in ("invites", "accounts") else "invites"

    @rx.event
    def set_doctor_pick(self, v: str):
        self.doctor_pick = v if v in self.doctor_opts else NEW_DOCTOR

    @rx.event
    def set_label(self, v: str):
        self.label = v[:60]

    @rx.event
    def set_expiry(self, v: str):
        self.expiry = v if v in EXPIRY_CHOICES else "7 days"

    @rx.event
    async def generate(self):
        auth = await self._admin()
        if not auth:
            return rx.toast.error("Only the clinic administrator can create invites.")
        self.error = self.new_code = ""
        if sum(1 for r in self.rows if r["status"] == "Active") >= MAX_ACTIVE:
            self.error = f"You already have {MAX_ACTIVE} unused invites. Revoke some first."
            return
        code = new_code()
        note, phys = " ".join(self.label.split())[:60], ""
        if self.role == "doctor":
            if self.doctor_pick != NEW_DOCTOR:
                phys, note = self.doctor_pick.split(" - ", 1)[0], self.doctor_pick.split(" - ", 1)[-1]
            else:
                note = "New doctor"
        elif not note:
            self.error = "Enter the staff member's name."
            return
        with rx.session() as s:
            s.add(InviteCode(clinic_id=auth.clinic_id, code_hash=hash_code(code), label=note, role=self.role, created_by=auth.username, physician_code=phys,
                             expires_at=datetime.now(timezone.utc) + timedelta(days=EXPIRY_CHOICES.get(self.expiry, 7))))
            with use_clinic(auth.clinic_id):
                s.add(AuditLog(timestamp=datetime.now(timezone.utc), username=auth.username, action="CREATE", entity="Invite",
                               entity_code=self.role, detail=f"One-time {self.role} invite created" + (f" for {note}" if note else "")))
                s.commit()
        self.new_code, self.label = code, ""
        self._reload(auth.clinic_id)

    @rx.event
    async def revoke(self, invite_id: str):
        auth = await self._admin()
        if not auth:
            return rx.toast.error("Only the clinic administrator can revoke invites.")
        with rx.session() as s:
            inv = s.get(InviteCode, int(invite_id)) if str(invite_id).isdigit() else None
            if inv is None or inv.clinic_id != auth.clinic_id or status_of(inv) != "Active":
                return rx.toast.info("That invite is no longer active.")
            inv.revoked = True
            s.add(inv)
            with use_clinic(auth.clinic_id):
                s.add(AuditLog(timestamp=datetime.now(timezone.utc), username=auth.username, action="UPDATE", entity="Invite",
                               entity_code=inv.role, detail="One-time invite revoked"))
                s.commit()
        self._reload(auth.clinic_id)
        return rx.toast.success("Invite revoked.")

    @rx.event
    def copy_code(self):
        if self.new_code:
            return [rx.set_clipboard(self.new_code), rx.toast.success("Code copied.")]

    @rx.event
    def copy_link(self):
        if self.new_code:
            return [rx.call_script(f"navigator.clipboard.writeText(window.location.origin+'/signup?code={self.new_code}')"),
                    rx.toast.success("Invite link copied.")]

    # ---- accounts tab ---------------------------------------------------------------
    def _managed(self, s, auth, username: str):
        """The account to act on, or None: must be in the admin's own clinic and never an admin."""
        u = s.exec(select(User).where(User.username == (username or "").strip().lower(), User.clinic_id == auth.clinic_id)).first()
        if u is None or u.username == auth.username:
            return None
        role = s.get(Role, u.role_id) if u.role_id else None
        return None if role is not None and role.name == "admin" else u

    @rx.event
    async def reset_password(self, username: str):
        auth = await self._admin()
        if not auth:
            return rx.toast.error("Only the clinic administrator can reset passwords.")
        self.error = self.reset_code = self.reset_user = ""
        code = new_code()
        with rx.session() as s:
            u = self._managed(s, auth, username)
            if u is None:
                self.error = "That account can't be reset from here."
                return
            for old in s.exec(select(ResetCode).where(ResetCode.username == u.username, ResetCode.used_at.is_(None))).all():
                old.used_at = datetime.now(timezone.utc)  # a newer code replaces any earlier unused one
                s.add(old)
            s.add(ResetCode(clinic_id=auth.clinic_id, username=u.username, code_hash=hash_code(code), created_by=auth.username,
                            expires_at=datetime.now(timezone.utc) + timedelta(hours=RESET_HOURS)))
            uname = u.username
            with use_clinic(auth.clinic_id):
                s.add(AuditLog(timestamp=datetime.now(timezone.utc), username=auth.username, action="UPDATE", entity="User", entity_code=uname,
                               detail="One-time password reset code created"))
                s.commit()
        self.reset_code, self.reset_user = code, uname

    @rx.event
    async def toggle_active(self, username: str):
        auth = await self._admin()
        if not auth:
            return rx.toast.error("Only the clinic administrator can manage accounts.")
        self.error = ""
        with rx.session() as s:
            u = self._managed(s, auth, username)
            if u is None:
                self.error = "That account can't be changed from here."
                return
            u.is_active = not u.is_active
            s.add(u)
            if not u.is_active:  # a disabled person is signed out everywhere
                for sess in s.exec(select(AuthSession).where(AuthSession.user_id == u.id)).all():
                    s.delete(sess)
            now_active, uname = u.is_active, u.username
            with use_clinic(auth.clinic_id):
                s.add(AuditLog(timestamp=datetime.now(timezone.utc), username=auth.username, action="UPDATE", entity="User", entity_code=uname,
                               detail="Account enabled" if now_active else "Account disabled"))
                s.commit()
        _SESS_CACHE.clear()
        self._reload_people(auth.clinic_id)
        return rx.toast.success(f"{uname} {'enabled' if now_active else 'disabled'}.")

    @rx.event
    def copy_reset(self):
        if self.reset_code:
            return [rx.set_clipboard(self.reset_code), rx.toast.success("Code copied.")]
