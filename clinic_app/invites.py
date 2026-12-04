# Copyright (c) 2026 Frances Angelica V. Tomales. All rights reserved.
# This source code is for educational/portfolio use only.
# Commercial use is strictly prohibited without written permission.
"""One-time staff invite codes. Pure data + helpers (no Reflex), so it can be imported anywhere.

* The admin generates a code per new account (role is locked into the code, it expires, it works ONCE).
* Only a SHA-256 hash is stored, so the code can't be read back from the database. The admin sees the plain code once,
  at creation time.
* Table `invitecode` is created automatically by init_db() (create_all) the first time the app starts - no migration.
"""
import hashlib
import secrets
from datetime import datetime, timezone
from typing import Optional

from sqlmodel import Field, SQLModel

ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no 0/O/1/I so codes are easy to read out loud
INVITE_ROLES = ["doctor", "nurse"]  # never "admin"
EXPIRY_CHOICES = {"1 day": 1, "3 days": 3, "7 days": 7, "30 days": 30}


class InviteCode(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    clinic_id: str = Field(index=True, max_length=40)
    code_hash: str = Field(index=True, unique=True, max_length=64)
    label: str = Field(default="", max_length=80)  # who it is for (free note)
    role: str = Field(max_length=30)
    created_by: str = Field(default="", max_length=100)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    expires_at: datetime
    used_at: Optional[datetime] = None
    used_by: str = Field(default="", max_length=100)
    revoked: bool = False
    physician_code: str = Field(default="", max_length=20)  # doctor invites: the EXISTING physician record this account will be linked to ("" = new doctor)


class ResetCode(SQLModel, table=True):
    """One-time password-reset code made by the admin (Staff -> Accounts). Only its hash is stored; valid 24 h; works once."""
    id: Optional[int] = Field(default=None, primary_key=True)
    clinic_id: str = Field(index=True, max_length=40)
    username: str = Field(index=True, max_length=100)
    code_hash: str = Field(index=True, unique=True, max_length=64)
    created_by: str = Field(default="", max_length=100)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    expires_at: datetime
    used_at: Optional[datetime] = None


def normalize(code: str) -> str:
    return "".join(ch for ch in (code or "").upper() if ch.isalnum())


def hash_code(code: str) -> str:
    return hashlib.sha256(normalize(code).encode()).hexdigest()


def new_code() -> str:
    raw = "".join(secrets.choice(ALPHABET) for _ in range(10))
    return f"{raw[:5]}-{raw[5:]}"


def as_utc(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)  # SQLite hands back naive datetimes


def status_of(inv: InviteCode, now: Optional[datetime] = None) -> str:
    now = now or datetime.now(timezone.utc)
    if inv.revoked:
        return "Revoked"
    if inv.used_at is not None:
        return "Used"
    if as_utc(inv.expires_at) < now:
        return "Expired"
    return "Active"
