"""Tests for utility functions."""
from decimal import Decimal, InvalidOperation

import pytest

from clinic_app.utils import (
    validate_field, parse_date, valid_time, fmt_money, to_decimal,
    hash_password, verify_password, has_permission, EMAIL_RE, PHONE_RE,
    NAME_RE, pct_change
)
from clinic_app.spec import F


class TestValidateField:
    def test_required_field_empty(self):
        f = F(key="name", label="Name", required=True)
        assert validate_field(f, "") == "Name is required"

    def test_required_field_filled(self):
        f = F(key="name", label="Name", required=True)
        assert validate_field(f, "John") == ""

    def test_email_valid(self):
        f = F(key="email", label="Email", kind="email")
        assert validate_field(f, "test@example.com") == ""

    def test_email_invalid(self):
        f = F(key="email", label="Email", kind="email")
        assert validate_field(f, "not-an-email") == "Enter a valid email address (name@example.com)"

    def test_phone_valid(self):
        f = F(key="phone", label="Phone", kind="tel")
        assert validate_field(f, "09171234567") == ""

    def test_phone_invalid(self):
        f = F(key="phone", label="Phone", kind="tel")
        assert validate_field(f, "123") == "Use a PH mobile number: 09XXXXXXXXX or +639XXXXXXXXX"

    def test_date_valid(self):
        f = F(key="dob", label="DOB", kind="date")
        assert validate_field(f, "1990-05-12") == ""

    def test_date_invalid(self):
        f = F(key="dob", label="DOB", kind="date")
        assert validate_field(f, "not-a-date") == "Enter a valid date"

    def test_decimal_valid(self):
        f = F(key="amount", label="Amount", kind="number", dtype="decimal")
        assert validate_field(f, "100.50") == ""

    def test_decimal_invalid(self):
        f = F(key="amount", label="Amount", kind="number", dtype="decimal")
        assert validate_field(f, "abc") == "Amount must be a valid number"

    def test_number_range(self):
        f = F(key="qty", label="Quantity", kind="number", dtype="int", min=1, max=100)
        assert validate_field(f, "50") == ""
        assert validate_field(f, "0") == "Quantity must be at least 1"
        assert validate_field(f, "200") == "Quantity must be at most 100"


class TestHashPassword:
    def test_verify_correct(self):
        h, salt = hash_password("secret123")
        assert verify_password("secret123", h, salt) is True

    def test_verify_wrong(self):
        h, salt = hash_password("secret123")
        assert verify_password("wrong", h, salt) is False


class TestHasPermission:
    def test_admin_all(self):
        assert has_permission("admin", "anything") is True

    def test_doctor_appointments_write(self):
        assert has_permission("doctor", "appointments.write") is True

    def test_nurse_appointments_write(self):
        assert has_permission("nurse", "appointments.write") is True  # nurse = nurse + front desk + billing

    def test_unknown_role(self):
        assert has_permission("unknown", "anything") is False


class TestToDecimal:
    def test_valid(self):
        assert to_decimal("100.50") == Decimal("100.50")
        assert to_decimal("0") == Decimal("0")

    def test_invalid(self):
        assert to_decimal("abc") == Decimal("0.00")


class TestPctChange:
    def test_positive(self):
        assert pct_change(110, 100) == 10

    def test_negative(self):
        assert pct_change(90, 100) == -10

    def test_zero_prev(self):
        assert pct_change(10, 0) == 100


def test_fmt_stamp_iso_with_offset_converts_to_local():
    from clinic_app.utils import fmt_stamp
    assert fmt_stamp("2026-11-29T01:28:09.798396+00:00") == "Nov 29, 2026 · 9:28 AM"  # Asia/Manila = UTC+8


def test_fmt_stamp_naive_utc_and_plain():
    from clinic_app.utils import fmt_stamp
    assert fmt_stamp("2026-11-29 01:28:09", assume_utc=True) == "Nov 29, 2026 · 9:28 AM"
    assert fmt_stamp("2026-11-29 15:05:00") == "Nov 29, 2026 · 3:05 PM"
    assert fmt_stamp("") == "" and fmt_stamp("not a date") == "not a date"
