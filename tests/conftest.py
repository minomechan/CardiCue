import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("REFLEX_TELEMETRY_ENABLED", "false")

"""Test configuration and fixtures."""
import os
import tempfile
from datetime import date, datetime
from decimal import Decimal

import pytest
from sqlmodel import SQLModel, Session, create_engine

from clinic_app.models import (Patient, Physician, Pharmacy, Appointment, Consultation,
                               Payment, MedicationOrder, InventoryItem, AuditLog, User, Role)
from clinic_app.utils import hash_password, validate_field, has_permission, to_decimal


@pytest.fixture(autouse=True)
def _active_clinic(request):
    """Tenant tables are scoped to the active clinic and fail closed without one (test_tenancy manages its own)."""
    from clinic_app.tenancy import use_clinic
    if request.module.__name__.endswith("test_tenancy"):
        yield
        return
    with use_clinic("default"):
        yield


@pytest.fixture(scope="function")
def db_session():
    """Create an in-memory SQLite database for each test."""
    from clinic_app.tenancy import use_clinic  # every tenant table is scoped to the active clinic (fail closed)
    engine = create_engine("sqlite:///:memory:")
    SQLModel.metadata.create_all(engine)
    with use_clinic("default"), Session(engine) as session:
        yield session


@pytest.fixture
def admin_role(db_session):
    role = Role(name="admin", description="Full access", permissions='["*"]')
    db_session.add(role)
    db_session.commit()
    return role


@pytest.fixture
def admin_user(db_session, admin_role):
    h, salt = hash_password("admin123")
    user = User(username="admin", full_name="Admin User", role_id=admin_role.id,
                password_hash=h, salt=salt, is_active=True)
    db_session.add(user)
    db_session.commit()
    return user


@pytest.fixture
def sample_patient(db_session):
    patient = Patient(code="P001", first_name="Maria", middle_name="Theresa",
                      last_name="Santos", dob=date(1990, 5, 12), gender="Female",
                      phone="09171234567", email="maria@example.com", address="123 Main St")
    db_session.add(patient)
    db_session.commit()
    return patient


@pytest.fixture
def sample_physician(db_session):
    physician = Physician(code="DR001", first_name="Ana", middle_name="",
                          last_name="Villanueva", specialization="General Medicine",
                          phone="09171110001", email="ana@clinic.ph",
                          available_days="Mon,Tue,Wed,Thu,Fri", start_time="08:00",
                          end_time="17:00", status="Active")
    db_session.add(physician)
    db_session.commit()
    return physician
