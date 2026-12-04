"""Tests for authentication."""
from datetime import datetime, timedelta, timezone

import pytest

from clinic_app.models import User, Role, AuthSession
from clinic_app.utils import hash_password, verify_password
from clinic_app.states.auth import AuthState


class TestAuth:
    def test_password_hashing(self):
        h, salt = hash_password("testpass")
        assert verify_password("testpass", h, salt) is True
        assert verify_password("wrong", h, salt) is False

    def test_session_expiry(self, db_session, admin_user):
        from clinic_app.models import AuthSession
        expired = AuthSession(token="expired", user_id=admin_user.id,
                              expires_at=datetime.now(timezone.utc) - timedelta(hours=1))
        db_session.add(expired)
        db_session.commit()
        assert expired.expires_at < datetime.now(timezone.utc)

    def test_active_session(self, db_session, admin_user):
        active = AuthSession(token="active", user_id=admin_user.id,
                             expires_at=datetime.now(timezone.utc) + timedelta(hours=8))
        db_session.add(active)
        db_session.commit()
        assert active.expires_at > datetime.now(timezone.utc)
