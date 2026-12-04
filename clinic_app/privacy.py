# Copyright (c) 2026 Frances Angelica V. Tomales. All rights reserved.
# This source code is for educational/portfolio use only.
# Commercial use is strictly prohibited without written permission.
"""Data-subject rights (GDPR art. 15/17/20, PH Data Privacy Act RA 10173 secs. 16): access/portability export and de-identification.

* `export_patient` -> one JSON-able dict with the patient's record and every linked row (appointments, consultations, vitals,
  allergies, orders, charges, payments) for the ACTIVE clinic only.
* `anonymize_patient` -> irreversibly removes the patient's identifiers (name, contact, address, insurance ids, free-text history,
  birth day/month) but KEEPS the clinical and billing rows, linked by the patient code. Medical and financial records normally must be
  retained for a legal period, which overrides outright deletion; keeping them de-identified is the usual compliant middle path.
  Decide with your DPO/lawyer which applies, and record the decision in `reason`.
Both write an audit entry. Callers must run inside `use_clinic(...)` (the scripts and the app do)."""
import json
from datetime import date, datetime, timezone
from decimal import Decimal

from sqlmodel import SQLModel, select

from .models import AuditLog, Patient
from .tenancy import TenantBase, current_clinic

# tables that hold a patient's data, in a readable order
LINKED = ("Appointment", "Consultation", "Vitals", "Allergy", "MedicationOrder", "Charge", "Payment")


def _plain(v):
    if isinstance(v, (datetime, date)):
        return v.isoformat()
    if isinstance(v, Decimal):
        return str(v)
    return v


def _row(obj) -> dict:
    return {k: _plain(v) for k, v in obj.model_dump().items() if k not in ("id", "clinic_id")}


def _linked_models():
    from . import models
    return [getattr(models, n) for n in LINKED if hasattr(models, n)]


def export_patient(s, code: str, actor: str) -> dict:
    p = s.exec(select(Patient).where(Patient.code == code)).first()
    if not p:
        raise LookupError(f"patient {code} not found in clinic {current_clinic()}")
    out = {"exported_at": datetime.now(timezone.utc).isoformat(), "clinic": current_clinic(), "patient": _row(p)}
    for model in _linked_models():
        rows = s.exec(select(model).where(model.patient_code == code)).all()
        out[model.__tablename__] = [_row(r) for r in rows]
    s.add(AuditLog(timestamp=datetime.now(timezone.utc), username=actor, action="EXPORT", entity="Patient", entity_code=code,
                   detail="Subject access export generated"))
    s.commit()
    return out


def export_json(s, code: str, actor: str) -> str:
    return json.dumps(export_patient(s, code, actor), indent=2, ensure_ascii=False)


def anonymize_patient(s, code: str, actor: str, reason: str) -> None:
    if not reason.strip():
        raise ValueError("a reason (e.g. 'erasure request 2026-11-30') is required")
    p = s.exec(select(Patient).where(Patient.code == code)).first()
    if not p:
        raise LookupError(f"patient {code} not found in clinic {current_clinic()}")
    if p.first_name == "Redacted":
        raise ValueError(f"patient {code} is already de-identified")
    p.first_name, p.middle_name, p.last_name = "Redacted", "", f"Patient {code}"
    p.phone, p.email, p.address, p.medical_history = "", "", "", ""
    p.dob = date(p.dob.year, 1, 1)  # keep only the birth year
    p.insurance_member_id = p.insurance2_member_id = ""
    p.coverage_check_result = ""
    for attr in ("emergency_contact", "emergency_phone"):
        if hasattr(p, attr):
            setattr(p, attr, "")
    s.add(p)
    s.add(AuditLog(timestamp=datetime.now(timezone.utc), username=actor, action="ERASE", entity="Patient", entity_code=code,
                   detail=f"Patient de-identified: {reason.strip()[:200]}"))
    s.commit()
