# Copyright (c) 2026 Frances Angelica V. Tomales. All rights reserved.
# This source code is for educational/portfolio use only.
# Commercial use is strictly prohibited without written permission.
"""Database models (SQLModel). Proper relational foreign keys, typed columns, RBAC."""
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Optional

from sqlalchemy import ForeignKey, String
from sqlmodel import Field, SQLModel

from .tenancy import DEFAULT_CLINIC, TenantBase, tenant_args


class Role(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    name: str = Field(index=True, unique=True, max_length=50)  # admin, doctor, nurse (nurse = nurse + front desk + billing)
    description: str = ""
    permissions: str = "[]"  # JSON list of permission strings


class User(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    clinic_id: str = Field(default=DEFAULT_CLINIC, index=True, max_length=40)  # which clinic this login belongs to
    username: str = Field(index=True, unique=True, max_length=100)
    full_name: str = ""
    role_id: Optional[int] = Field(default=None, foreign_key="role.id")
    password_hash: str = ""
    salt: str = ""
    is_active: bool = True
    physician_code: str = Field(default="", max_length=20)  # doctors: the Physician record this login belongs to
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class AuthSession(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    token: str = Field(index=True, unique=True)
    user_id: int = Field(foreign_key="user.id")
    expires_at: datetime
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class Patient(TenantBase, table=True):
    __table_args__ = tenant_args()
    id: Optional[int] = Field(default=None, primary_key=True)
    code: str = Field(index=True, max_length=20)
    first_name: str = Field(max_length=100)
    middle_name: str = Field(default="", max_length=100)
    last_name: str = Field(max_length=100)
    dob: date
    gender: str = Field(max_length=30)
    phone: str = Field(max_length=30)
    email: str = Field(default="", max_length=200)
    address: str = Field(default="", max_length=500)
    medical_history: str = Field(default="", max_length=1000)  # past conditions, surgeries, family history
    attending_physician_code: str = Field(default="", index=True, max_length=20)  # usual / primary physician (optional)
    insurance_plan_code: str = Field(default="", index=True, max_length=20)  # InsurancePlan.code; blank = self-pay
    insurance_member_id: str = Field(default="", max_length=40)  # member / policy number printed on the card
    insurance_valid_until: Optional[date] = Field(default=None)  # card / policy expiry (blank = no expiry on file)
    insurance2_plan_code: str = Field(default="", index=True, max_length=20)  # secondary insurer (billed after the primary)
    insurance2_member_id: str = Field(default="", max_length=40)
    insurance2_valid_until: Optional[date] = Field(default=None)
    coverage_checked_on: Optional[date] = Field(default=None)  # last "Verify coverage" run from the patient drawer
    coverage_check_result: str = Field(default="", max_length=300)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class Physician(TenantBase, table=True):
    __table_args__ = tenant_args()
    id: Optional[int] = Field(default=None, primary_key=True)
    code: str = Field(index=True, max_length=20)
    first_name: str = Field(max_length=100)
    middle_name: str = Field(default="", max_length=100)
    last_name: str = Field(max_length=100)
    specialization: str = Field(max_length=100)
    phone: str = Field(max_length=30)
    email: str = Field(default="", max_length=200)
    available_days: str = Field(default="Mon,Tue,Wed,Thu,Fri", max_length=100)
    start_time: str = Field(default="08:00", max_length=10)
    end_time: str = Field(default="17:00", max_length=10)
    walkin_cutoff: str = Field(default="", max_length=10)  # last time of day this doctor takes walk-ins ("" = until shift end)
    status: str = Field(default="Active", max_length=20)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class PhysicianException(TenantBase, table=True):
    """A doctor's one-off change to their normal schedule: time off, or a different walk-in cutoff, for a date (and N days)."""
    __table_args__ = tenant_args()
    id: Optional[int] = Field(default=None, primary_key=True)
    code: str = Field(index=True, max_length=20)
    physician_code: str = Field(index=True, max_length=20)
    kind: str = Field(default="Time off", max_length=30)  # "Time off" | "Walk-in cutoff"
    date: date  # first day
    time: str = Field(default="", max_length=10)  # time off: start time; walk-in cutoff: the last walk-in time
    duration: int = Field(default=0)  # time off: minutes
    days: int = Field(default=1)  # how many consecutive days it covers
    note: str = Field(default="", max_length=300)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class Pharmacy(TenantBase, table=True):
    __table_args__ = tenant_args()
    id: Optional[int] = Field(default=None, primary_key=True)
    code: str = Field(index=True, max_length=20)
    name: str = Field(max_length=200)
    contact_person: str = Field(max_length=100)
    phone: str = Field(max_length=30)
    address: str = Field(default="", max_length=500)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class Appointment(TenantBase, table=True):
    __table_args__ = tenant_args()
    id: Optional[int] = Field(default=None, primary_key=True)
    code: str = Field(index=True, max_length=20)
    patient_code: str = Field(index=True, max_length=20)
    physician_code: str = Field(index=True, max_length=20)
    date: date
    time: str = Field(max_length=10)
    visit_type: str = Field(default="Consultation", max_length=50)
    reason: str = Field(default="", max_length=500)
    status: str = Field(default="Pending Arrival", max_length=30)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class Consultation(TenantBase, table=True):
    __table_args__ = tenant_args()
    id: Optional[int] = Field(default=None, primary_key=True)
    code: str = Field(index=True, max_length=20)
    patient_code: str = Field(index=True, max_length=20)
    appointment_code: str = Field(index=True, max_length=20)
    physician_code: str = Field(index=True, max_length=20)
    date: date
    time: str = Field(default="", max_length=10)  # HH:MM the consultation was recorded (defaults to now in the form)
    # SOAP note: symptoms = Subjective, objective = Objective, diagnosis = Assessment, treatment_notes = Plan
    template: str = Field(default="Free text", max_length=50)
    symptoms: str = Field(max_length=1000)
    objective: str = Field(default="", max_length=1000)
    diagnosis: str = Field(max_length=1000)
    treatment_notes: str = Field(default="", max_length=2000)
    # "Draft" = blank note auto-opened when the visit reaches "In Room"; "Completed" once the doctor saves the note
    status: str = Field(default="Completed", max_length=20)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class Payment(TenantBase, table=True):
    __table_args__ = tenant_args()
    id: Optional[int] = Field(default=None, primary_key=True)
    code: str = Field(index=True, max_length=20)
    patient_code: str = Field(index=True, max_length=20)
    appointment_code: str = Field(index=True, max_length=20)
    amount: Decimal = Field(default=Decimal("0.00"), max_digits=12, decimal_places=2)
    date: date
    method: str = Field(default="Cash", max_length=50)
    status: str = Field(default="Paid", max_length=30)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class MedicationOrder(TenantBase, table=True):
    __table_args__ = tenant_args()
    id: Optional[int] = Field(default=None, primary_key=True)
    code: str = Field(index=True, max_length=20)
    patient_code: str = Field(index=True, max_length=20)
    physician_code: str = Field(index=True, max_length=20)
    consultation_code: str = Field(index=True, max_length=20)
    medication: str = Field(max_length=200)
    dosage: str = Field(max_length=200)
    quantity: int = Field(default=1)
    instructions: str = Field(default="", max_length=1000)
    date: date
    status: str = Field(default="Pending", max_length=30)
    pharmacy_code: str = Field(default="", max_length=20)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class InventoryItem(TenantBase, table=True):
    __table_args__ = tenant_args()
    id: Optional[int] = Field(default=None, primary_key=True)
    code: str = Field(index=True, max_length=20)
    name: str = Field(max_length=200)
    category: str = Field(default="Medicine", max_length=50)
    unit: str = Field(default="pcs", max_length=20)
    quantity: int = Field(default=0)
    reorder_level: int = Field(default=10)
    unit_price: Decimal = Field(default=Decimal("0.00"), max_digits=12, decimal_places=2)
    supplier_code: str = Field(default="", index=True, max_length=20)  # preferred supplier (optional)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class Supplier(TenantBase, table=True):
    __table_args__ = tenant_args()
    """Who provides stock: pharmaceutical distributors / medical-supply vendors."""
    id: Optional[int] = Field(default=None, primary_key=True)
    code: str = Field(index=True, max_length=20)
    name: str = Field(max_length=200)
    contact_person: str = Field(default="", max_length=100)
    phone: str = Field(default="", max_length=30)
    email: str = Field(default="", max_length=200)
    address: str = Field(default="", max_length=500)
    status: str = Field(default="Active", max_length=20)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class RestockLog(TenantBase, table=True):
    __table_args__ = tenant_args()
    """Append-only record of every stock receipt (who supplied it, how many, at what cost, who received it)."""
    id: Optional[int] = Field(default=None, primary_key=True)
    code: str = Field(index=True, max_length=20)
    item_code: str = Field(index=True, max_length=20)
    item_name: str = Field(max_length=200)
    supplier_code: str = Field(default="", index=True, max_length=20)
    quantity: int = Field(default=0)
    unit_cost: Decimal = Field(default=Decimal("0.00"), max_digits=12, decimal_places=2)  # legacy: clinic staff no longer record supplier prices
    status: str = Field(default="Received", max_length=20)  # Pending Delivery (requested) | Received | Cancelled ('' on old rows = Received)
    date: date
    received_by: str = Field(default="", max_length=100)  # set only when stock is actually received
    notes: str = Field(default="", max_length=500)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class Service(TenantBase, table=True):
    __table_args__ = tenant_args()
    """Service / price catalog: the single source of truth for billable amounts."""
    id: Optional[int] = Field(default=None, primary_key=True)
    code: str = Field(index=True, max_length=20)
    name: str = Field(max_length=200)
    category: str = Field(default="Consultation", max_length=50)
    price: Decimal = Field(default=Decimal("0.00"), max_digits=12, decimal_places=2)
    status: str = Field(default="Active", max_length=20)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class InsurancePlan(TenantBase, table=True):
    """Insurance / HMO catalog: who pays, what share they cover and the fixed co-pay the patient always pays."""
    __table_args__ = tenant_args()
    id: Optional[int] = Field(default=None, primary_key=True)
    code: str = Field(index=True, max_length=20)
    name: str = Field(max_length=120)
    plan_type: str = Field(default="HMO", max_length=40)
    coverage_pct: int = Field(default=80)  # % of the bill (after co-pay) the insurer pays
    copay: Decimal = Field(default=Decimal("0.00"), max_digits=12, decimal_places=2)  # fixed patient share per charge
    status: str = Field(default="Active", max_length=20)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class InsuranceRule(TenantBase, table=True):
    """Per-service coverage rule: overrides the plan's default coverage % for one service category (0 = not covered)."""
    __table_args__ = tenant_args()
    id: Optional[int] = Field(default=None, primary_key=True)
    code: str = Field(index=True, max_length=20)
    plan_code: str = Field(index=True, max_length=20)
    category: str = Field(max_length=50)  # a Service.category
    coverage_pct: int = Field(default=0)
    notes: str = Field(default="", max_length=300)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class InsuranceClaim(TenantBase, table=True):
    """A claim for one visit (appointment) to one payer. Paying it posts an HMO payment so the patient's balance drops."""
    __table_args__ = tenant_args()
    id: Optional[int] = Field(default=None, primary_key=True)
    code: str = Field(index=True, max_length=20)
    patient_code: str = Field(index=True, max_length=20)
    appointment_code: str = Field(index=True, max_length=20)
    plan_code: str = Field(index=True, max_length=20)
    payer_rank: str = Field(default="Primary", max_length=20)  # Primary | Secondary
    claim_date: date
    billed_amount: Decimal = Field(default=Decimal("0.00"), max_digits=12, decimal_places=2)  # all charges on the visit
    expected_amount: Decimal = Field(default=Decimal("0.00"), max_digits=12, decimal_places=2)  # insurer's share by the plan rules
    approved_amount: Optional[Decimal] = Field(default=None, max_digits=12, decimal_places=2)
    paid_amount: Optional[Decimal] = Field(default=None, max_digits=12, decimal_places=2)
    status: str = Field(default="Draft", max_length=30)
    notes: str = Field(default="", max_length=300)
    payment_code: str = Field(default="", max_length=20)  # Payment posted when the claim was marked Paid
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class Charge(TenantBase, table=True):
    __table_args__ = tenant_args()
    """A billable line item for a patient. Balance = sum(charges) - sum(Paid payments)."""
    id: Optional[int] = Field(default=None, primary_key=True)
    code: str = Field(index=True, max_length=20)
    patient_code: str = Field(index=True, max_length=20)
    appointment_code: str = Field(default="", index=True, max_length=20)
    service_code: str = Field(index=True, max_length=20)
    quantity: int = Field(default=1)
    unit_price: Decimal = Field(default=Decimal("0.00"), max_digits=12, decimal_places=2)
    date: date
    # "Voided" = billed by mistake / duplicate: kept for the record (and audited) but counts nowhere (balance, statement, receipt, claims).
    status: str = Field(default="Active", max_length=20)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class Vitals(TenantBase, table=True):
    __table_args__ = tenant_args()
    id: Optional[int] = Field(default=None, primary_key=True)
    code: str = Field(index=True, max_length=20)
    patient_code: str = Field(index=True, max_length=20)
    appointment_code: str = Field(default="", index=True, max_length=20)
    date: date
    systolic: Optional[int] = None       # mmHg
    diastolic: Optional[int] = None      # mmHg
    pulse: Optional[int] = None          # bpm
    resp_rate: Optional[int] = None      # breaths/min
    spo2: Optional[int] = None           # %
    temperature: Optional[Decimal] = Field(default=None, max_digits=4, decimal_places=1)  # deg C
    weight_kg: Optional[Decimal] = Field(default=None, max_digits=5, decimal_places=1)
    height_cm: Optional[Decimal] = Field(default=None, max_digits=5, decimal_places=1)
    notes: str = Field(default="", max_length=500)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class Allergy(TenantBase, table=True):
    __table_args__ = tenant_args()
    id: Optional[int] = Field(default=None, primary_key=True)
    code: str = Field(index=True, max_length=20)
    patient_code: str = Field(index=True, max_length=20)
    allergen: str = Field(max_length=200)
    category: str = Field(default="Drug", max_length=30)
    reaction: str = Field(default="", max_length=300)
    severity: str = Field(default="Moderate", max_length=30)
    status: str = Field(default="Active", max_length=20)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class AuditLog(TenantBase, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    code: str = Field(default="", index=True, max_length=50)
    timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    username: str = Field(max_length=100)
    action: str = Field(max_length=50)
    entity: str = Field(max_length=100)
    entity_code: str = Field(default="", max_length=100)
    detail: str = Field(max_length=1000)
    # Patient this entry is about ("" = none). Filled centrally by audit_integrity (before_insert) from the entity's own row, so a doctor
    # can be shown what colleagues did to THEIR patients. Deliberately NOT part of the hash chain (so rows written before this column
    # existed still verify); it is a visibility index, not evidence.
    patient_code: str = Field(default="", index=True, max_length=20)
    prev_hash: str = Field(default="", max_length=64)   # hash chain (audit_integrity.py): tamper-evident log
    entry_hash: str = Field(default="", max_length=64)


class Clinic(SQLModel, table=True):
    """A tenant. `code` is the clinic_id stamped on every tenant row."""
    id: Optional[int] = Field(default=None, primary_key=True)
    code: str = Field(index=True, unique=True, max_length=40)
    name: str = Field(default="", max_length=200)
    status: str = Field(default="Active", max_length=20)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
