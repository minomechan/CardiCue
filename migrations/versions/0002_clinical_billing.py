"""Service catalog, charges, vitals, allergies; SOAP + medical-history columns

Revision ID: 0002_clinical_billing
Revises: 0001_initial
Create Date: 2026-11-27 00:00:00.000000

"""
from alembic import op
import sqlalchemy as sa

revision = "0002_clinical_billing"
down_revision = "0001_initial"
branch_labels = None
depends_on = None


def _common(*cols):
    return [sa.Column("id", sa.Integer(), nullable=False), sa.Column("code", sa.String(length=20), nullable=False), *cols,
            sa.Column("created_at", sa.DateTime(), nullable=False), sa.PrimaryKeyConstraint("id")]


def upgrade() -> None:
    op.add_column("patient", sa.Column("medical_history", sa.String(length=1000), nullable=False, server_default=""))
    op.add_column("consultation", sa.Column("template", sa.String(length=50), nullable=False, server_default="Free text"))
    op.add_column("consultation", sa.Column("objective", sa.String(length=1000), nullable=False, server_default=""))

    op.create_table("service", *_common(
        sa.Column("name", sa.String(length=200), nullable=False), sa.Column("category", sa.String(length=50), nullable=False),
        sa.Column("price", sa.Numeric(precision=12, scale=2), nullable=False), sa.Column("status", sa.String(length=20), nullable=False)))
    op.create_index(op.f("ix_service_code"), "service", ["code"], unique=True)

    op.create_table("charge", *_common(
        sa.Column("patient_code", sa.String(length=20), nullable=False), sa.Column("appointment_code", sa.String(length=20), nullable=False),
        sa.Column("service_code", sa.String(length=20), nullable=False), sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("unit_price", sa.Numeric(precision=12, scale=2), nullable=False), sa.Column("date", sa.Date(), nullable=False)))
    op.create_index(op.f("ix_charge_code"), "charge", ["code"], unique=True)
    for col in ("patient_code", "appointment_code", "service_code"):
        op.create_index(op.f(f"ix_charge_{col}"), "charge", [col])

    op.create_table("vitals", *_common(
        sa.Column("patient_code", sa.String(length=20), nullable=False), sa.Column("appointment_code", sa.String(length=20), nullable=False),
        sa.Column("date", sa.Date(), nullable=False), sa.Column("systolic", sa.Integer(), nullable=True),
        sa.Column("diastolic", sa.Integer(), nullable=True), sa.Column("pulse", sa.Integer(), nullable=True),
        sa.Column("resp_rate", sa.Integer(), nullable=True), sa.Column("spo2", sa.Integer(), nullable=True),
        sa.Column("temperature", sa.Numeric(precision=4, scale=1), nullable=True),
        sa.Column("weight_kg", sa.Numeric(precision=5, scale=1), nullable=True),
        sa.Column("height_cm", sa.Numeric(precision=5, scale=1), nullable=True), sa.Column("notes", sa.String(length=500), nullable=False)))
    op.create_index(op.f("ix_vitals_code"), "vitals", ["code"], unique=True)
    for col in ("patient_code", "appointment_code"):
        op.create_index(op.f(f"ix_vitals_{col}"), "vitals", [col])

    op.create_table("allergy", *_common(
        sa.Column("patient_code", sa.String(length=20), nullable=False), sa.Column("allergen", sa.String(length=200), nullable=False),
        sa.Column("category", sa.String(length=30), nullable=False), sa.Column("reaction", sa.String(length=300), nullable=False),
        sa.Column("severity", sa.String(length=30), nullable=False), sa.Column("status", sa.String(length=20), nullable=False)))
    op.create_index(op.f("ix_allergy_code"), "allergy", ["code"], unique=True)
    op.create_index(op.f("ix_allergy_patient_code"), "allergy", ["patient_code"])


def downgrade() -> None:
    op.drop_table("allergy")
    op.drop_table("vitals")
    op.drop_table("charge")
    op.drop_table("service")
    with op.batch_alter_table("consultation") as b:
        b.drop_column("objective")
        b.drop_column("template")
    with op.batch_alter_table("patient") as b:
        b.drop_column("medical_history")
