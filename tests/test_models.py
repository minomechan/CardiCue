"""Tests for database models."""
from datetime import date, datetime, timezone
from decimal import Decimal

import pytest

from clinic_app.models import Patient, Physician, Pharmacy, Payment, InventoryItem, User, Role


class TestPatientModel:
    def test_create_patient(self, db_session, sample_patient):
        assert sample_patient.code == "P001"
        assert sample_patient.first_name == "Maria"
        assert sample_patient.dob == date(1990, 5, 12)
        assert isinstance(sample_patient.created_at, datetime)

    def test_patient_code_unique(self, db_session, sample_patient):
        dup = Patient(code="P001", first_name="X", middle_name="", last_name="Y",
                      dob=date(1990, 1, 1), gender="Male", phone="123", email="x@y.com", address="addr")
        db_session.add(dup)
        with pytest.raises(Exception):
            db_session.commit()


class TestPhysicianModel:
    def test_create_physician(self, db_session, sample_physician):
        assert sample_physician.code == "DR001"
        assert sample_physician.specialization == "General Medicine"
        assert sample_physician.status == "Active"


class TestPaymentModel:
    def test_payment_amount_decimal(self, db_session, sample_patient):
        payment = Payment(code="PAY001", patient_code="P001", appointment_code="A001",
                          amount=Decimal("1500.00"), date=date.today(), method="Cash", status="Paid")
        db_session.add(payment)
        db_session.commit()
        assert isinstance(payment.amount, Decimal)
        assert payment.amount == Decimal("1500.00")


class TestInventoryModel:
    def test_inventory_unit_price_decimal(self, db_session):
        item = InventoryItem(code="INV001", name="Paracetamol", category="Medicine",
                             unit="tabs", quantity=50, reorder_level=10,
                             unit_price=Decimal("3.50"), created_at=datetime.now(timezone.utc))
        db_session.add(item)
        db_session.commit()
        assert isinstance(item.unit_price, Decimal)
        assert item.unit_price == Decimal("3.50")


class TestRoleModel:
    def test_create_role(self, db_session, admin_role):
        assert admin_role.name == "admin"
        assert admin_role.permissions == '["*"]'


class TestUserModel:
    def test_create_user_with_role(self, db_session, admin_role, admin_user):
        assert admin_user.username == "admin"
        assert admin_user.role_id == admin_role.id
        assert admin_user.is_active is True
