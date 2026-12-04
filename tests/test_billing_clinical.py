"""Tests for the service catalog, charges/balances, vitals, allergies, SOAP templates and e-prescriptions."""
from datetime import date, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import text
from sqlmodel import SQLModel, Session, create_engine, select

from clinic_app.documents import (gather_prescription, gather_receipt, gather_statement, render_prescription, render_receipt,
                                  render_statement)
from clinic_app.lookups import active_allergies, allergy_conflict, build_ctx, compute_balances
from clinic_app.models import Allergy, Appointment, Charge, Consultation, MedicationOrder, Payment, Service, Vitals
from clinic_app.seed import seed, seed_clinical_billing, upgrade_schema
from clinic_app.spec import F
from clinic_app.states.billing import ChargeState, ServiceState
from clinic_app.states.clinical import (AllergyState, ConsultationState, SOAP_TEMPLATES, VitalsState, _is_untouched_scaffold,
                                        _vitals_flag)
from clinic_app.states.crud import coerce, perm_key
from clinic_app.states.pharmacy import OrderState
from clinic_app.utils import bmi, describe_vitals, has_permission, validate_field

import types
_CS = types.SimpleNamespace(addons=[])  # stand-in for the state instance (the method reads self.addons)
TODAY = date.today()


@pytest.fixture
def seeded(db_session):
    seed(db_session)
    seed_clinical_billing(db_session)
    return db_session


def _svc(s, code="SVC100", price="500.00", status="Active", name="Test Service"):
    sv = Service(code=code, name=name, category="Consultation", price=Decimal(price), status=status)
    s.add(sv)
    s.commit()
    return sv


# ------------------------------------------------------------------ balances ---------------------
class TestBalances:
    def test_balance_is_charges_minus_paid_payments(self, db_session, sample_patient):
        _svc(db_session)
        db_session.add(Charge(code="CHG1", patient_code="P001", service_code="SVC100", quantity=2, unit_price=Decimal("500"), date=TODAY))
        db_session.add(Payment(code="PAY1", patient_code="P001", appointment_code="", amount=Decimal("300"), date=TODAY, status="Paid"))
        db_session.add(Payment(code="PAY2", patient_code="P001", appointment_code="", amount=Decimal("200"), date=TODAY, status="Pending"))
        db_session.add(Payment(code="PAY3", patient_code="P001", appointment_code="", amount=Decimal("100"), date=TODAY, status="Refunded"))
        db_session.commit()
        assert compute_balances(db_session)["P001"] == Decimal("700.00")  # 1000 - 300; Pending/Refunded not deducted

    def test_overpayment_gives_credit(self, db_session, sample_patient):
        db_session.add(Payment(code="PAY1", patient_code="P001", appointment_code="", amount=Decimal("250"), date=TODAY, status="Paid"))
        db_session.commit()
        assert compute_balances(db_session)["P001"] == Decimal("-250.00")

    def test_no_activity_means_no_entry(self, db_session, sample_patient):
        assert "P001" not in compute_balances(db_session)

    def test_balance_exposed_in_ctx(self, seeded):
        ctx = build_ctx(seeded)
        assert any(v > 0 for v in ctx["balance"].values()), "seed has Pending payments, so someone owes money"
        assert ctx["allergies"]["P001"] == ["Penicillin (Severe)"]


# ------------------------------------------------------------------ catalog + charge rules -------
class TestCatalogAndCharges:
    def test_duplicate_service_name_rejected(self, db_session):
        _svc(db_session, name="ECG")
        errs = ServiceState._validate_extra(None, db_session, {"name": "ECG"}, "")
        assert "name" in errs

    def test_service_can_keep_its_own_name_when_editing(self, db_session):
        _svc(db_session, name="ECG")
        assert ServiceState._validate_extra(None, db_session, {"name": "ECG"}, "SVC100") == {}

    def test_cannot_delete_service_used_by_charge(self, db_session, sample_patient):
        sv = _svc(db_session)
        db_session.add(Charge(code="CHG1", patient_code="P001", service_code="SVC100", quantity=1, unit_price=Decimal("500"), date=TODAY))
        db_session.commit()
        assert "Inactive" in ServiceState._before_delete(None, db_session, sv)

    def test_inactive_service_cannot_be_newly_billed(self, db_session, sample_patient):
        _svc(db_session, status="Inactive")
        data = {"appointment_code": "", "service_code": "SVC100", "patient_code": "P001", "date": str(TODAY)}
        assert "service_code" in ChargeState._validate_extra(_CS, db_session, data, "")

    def test_existing_charge_on_now_inactive_service_can_still_be_edited(self, db_session, sample_patient):
        _svc(db_session, status="Inactive")
        db_session.add(Charge(code="CHG1", patient_code="P001", service_code="SVC100", quantity=1, unit_price=Decimal("500"), date=TODAY))
        db_session.commit()
        data = {"appointment_code": "", "service_code": "SVC100", "patient_code": "P001", "date": str(TODAY)}
        assert ChargeState._validate_extra(_CS, db_session, data, "CHG1") == {}

    def test_future_charge_date_rejected(self, db_session, sample_patient):
        _svc(db_session)
        data = {"appointment_code": "", "service_code": "SVC100", "patient_code": "P001", "date": str(TODAY + timedelta(days=2))}
        assert "date" in ChargeState._validate_extra(_CS, db_session, data, "")

    def test_charge_appointment_must_belong_to_patient(self, seeded):
        a = seeded.exec(select(Appointment).where(Appointment.patient_code == "P002")).first()
        data = {"appointment_code": a.code, "service_code": "SVC001", "patient_code": "P001", "date": str(TODAY)}
        assert "appointment_code" in ChargeState._validate_extra(_CS, seeded, data, "")


# ------------------------------------------------------------------ vitals -----------------------
def _vdata(**kw):
    base = {k: "" for k in ("systolic", "diastolic", "pulse", "resp_rate", "spo2", "temperature", "weight_kg", "height_cm",
                            "appointment_code")}
    base.update({"patient_code": "P001", "date": str(TODAY)}, **kw)
    return base


class TestVitals:
    def test_requires_at_least_one_measurement(self, db_session):
        assert "systolic" in VitalsState._validate_extra(None, db_session, _vdata(), "")

    def test_bp_needs_both_values(self, db_session):
        assert "diastolic" in VitalsState._validate_extra(None, db_session, _vdata(systolic="120"), "")
        assert "systolic" in VitalsState._validate_extra(None, db_session, _vdata(diastolic="80"), "")

    def test_systolic_must_exceed_diastolic(self, db_session):
        assert "systolic" in VitalsState._validate_extra(None, db_session, _vdata(systolic="80", diastolic="90"), "")

    def test_valid_bp_passes(self, db_session):
        assert VitalsState._validate_extra(None, db_session, _vdata(systolic="120", diastolic="80"), "") == {}

    def test_pulse_only_is_enough(self, db_session):
        assert VitalsState._validate_extra(None, db_session, _vdata(pulse="72"), "") == {}

    def test_future_date_rejected(self, db_session):
        assert "date" in VitalsState._validate_extra(None, db_session, _vdata(pulse="72", date=str(TODAY + timedelta(days=1))), "")

    @pytest.mark.parametrize("key,val,ok", [("systolic", "300", True), ("systolic", "301", False), ("temperature", "45.1", False),
                                            ("temperature", "36.6", True), ("spo2", "101", False), ("pulse", "19", False)])
    def test_field_ranges(self, key, val, ok):
        f = next(f for f in VitalsState.CFG.fields if f.key == key)
        assert (validate_field(f, val) == "") is ok

    def test_blank_optional_measurement_is_null(self):
        f = next(f for f in VitalsState.CFG.fields if f.key == "pulse")
        assert coerce(f, "") is None and coerce(f, "72") == 72

    @pytest.mark.parametrize("raw,flag", [
        ({"systolic": 150, "diastolic": 95}, "High BP"), ({"systolic": 85, "diastolic": 55}, "Low BP"),
        ({"systolic": 120, "diastolic": 80, "temperature": Decimal("38.4")}, "Fever"),
        ({"systolic": 120, "diastolic": 80, "spo2": 90}, "Low SpO2"), ({"systolic": 120, "diastolic": 80}, "Normal"), ({}, "—")])
    def test_flags(self, raw, flag):
        assert _vitals_flag(raw) == flag

    def test_bmi_and_summary(self):
        assert bmi("70", "170") == "24.2" and bmi("", "170") == "" and bmi("70", "0") == ""
        assert describe_vitals({"systolic": 120, "diastolic": 80, "pulse": 70}) == "BP 120/80 mmHg, HR 70 bpm"


# ------------------------------------------------------------------ allergies --------------------
class TestAllergies:
    def _order_data(self, med):
        return {"consultation_code": "", "patient_code": "P001", "status": "Pending", "pharmacy_code": "", "medication": med,
                "date": str(TODAY), "quantity": "1"}

    def test_direct_match_blocks_order(self, seeded):
        errs = OrderState._validate_extra(None, seeded, self._order_data("Amoxicillin 500mg"), "")
        assert "medication" in errs and "ALLERGY ALERT" in errs["medication"]  # P001 allergic to Penicillin (class match)

    def test_unrelated_drug_is_fine(self, seeded):
        assert "medication" not in OrderState._validate_extra(None, seeded, self._order_data("Losartan 50mg"), "")

    def test_class_allergy_flags_members(self, seeded):
        d = self._order_data("Paracetamol 500mg") | {"patient_code": "P002"}  # P002: Ibuprofen allergy
        assert "medication" not in OrderState._validate_extra(None, seeded, d, "")
        d["medication"] = "Ibuprofen 400mg"
        assert "medication" in OrderState._validate_extra(None, seeded, d, "")

    def test_resolved_allergy_does_not_block(self, seeded):
        for a in seeded.exec(select(Allergy).where(Allergy.patient_code == "P001")).all():
            a.status = "Resolved"
            seeded.add(a)
        seeded.commit()
        assert "medication" not in OrderState._validate_extra(None, seeded, self._order_data("Amoxicillin 500mg"), "")

    def test_cancelled_order_is_not_checked(self, seeded):
        d = self._order_data("Amoxicillin 500mg") | {"status": "Cancelled"}
        assert "medication" not in OrderState._validate_extra(None, seeded, d, "")

    def test_matching_helper(self):
        a = [Allergy(code="AL1", patient_code="P1", allergen="NSAIDs")]
        assert allergy_conflict(a, "Naproxen 500mg") is a[0]
        assert allergy_conflict(a, "Paracetamol") is None and allergy_conflict(a, "") is None

    def test_duplicate_allergy_rejected(self, seeded):
        errs = AllergyState._validate_extra(None, seeded, {"patient_code": "P001", "allergen": "Penicillin"}, "")
        assert "allergen" in errs
        assert AllergyState._validate_extra(None, seeded, {"patient_code": "P001", "allergen": "Penicillin"}, "AL001") == {}

    def test_active_allergies_query(self, seeded):
        assert [a.allergen for a in active_allergies(seeded, "P001")] == ["Penicillin"]


# ------------------------------------------------------------------ SOAP -------------------------
class TestSoap:
    def test_every_template_covers_all_sections(self):
        for name, sections in SOAP_TEMPLATES.items():
            assert name == "Free text" or set(sections) == {"symptoms", "objective", "diagnosis", "treatment_notes"}

    def test_untouched_scaffold_detected(self):
        t = SOAP_TEMPLATES["General visit"]["symptoms"]
        assert _is_untouched_scaffold("General visit", "symptoms", t.strip())
        assert not _is_untouched_scaffold("General visit", "symptoms", "Chief complaint: cough\nOnset / duration: 3 days")
        assert not _is_untouched_scaffold("Free text", "symptoms", "anything")

    def test_unfinished_template_cannot_be_saved(self, seeded):
        c = seeded.exec(select(Consultation)).first()
        a = seeded.exec(select(Appointment).where(Appointment.code == c.appointment_code)).first()
        data = {"appointment_code": "A_NEW", "patient_code": "P001", "date": str(TODAY), "template": "General visit",
                "symptoms": SOAP_TEMPLATES["General visit"]["symptoms"].strip(), "diagnosis": "Real diagnosis"}
        errs = ConsultationState._validate_extra(None, seeded, data, "")
        assert "symptoms" in errs and "diagnosis" not in errs

    def test_seed_marks_consultations_with_objective(self, seeded):
        cons = seeded.exec(select(Consultation)).all()
        assert cons and all(c.template == "General visit" for c in cons)
        assert any(c.objective.startswith("Vitals:") for c in cons)


# ------------------------------------------------------------------ documents --------------------
class TestDocuments:
    def test_receipt_pdf_for_paid_payment(self, seeded):
        pay = seeded.exec(select(Payment).where(Payment.status == "Paid")).first()
        data = gather_receipt(seeded, pay.code)
        assert isinstance(data, dict) and data["lines"], "receipt lists the charges for that visit"
        pdf = render_receipt(data)
        assert pdf.startswith(b"%PDF") and len(pdf) > 1500

    def test_receipt_refused_unless_paid(self, seeded):
        pay = seeded.exec(select(Payment).where(Payment.status == "Pending")).first()
        assert "Paid" in gather_receipt(seeded, pay.code)
        assert "not found" in gather_receipt(seeded, "PAY999")

    def test_statement_running_balance_matches(self, seeded):
        owing = max(compute_balances(seeded).items(), key=lambda kv: kv[1])
        data = gather_statement(seeded, owing[0])
        assert Decimal(data["balance"]) == owing[1]
        net = sum(Decimal(e["charge"] or 0) - Decimal(e["payment"] or 0) for e in data["entries"])
        assert net == owing[1]
        assert render_statement(data).startswith(b"%PDF")

    def test_statement_for_patient_without_activity(self, seeded):
        seeded.add(__import__("clinic_app.models", fromlist=["Patient"]).Patient(
            code="P900", first_name="No", last_name="Activity", dob=date(1990, 1, 1), gender="Male", phone="09170000000"))
        seeded.commit()
        assert render_statement(gather_statement(seeded, "P900")).startswith(b"%PDF")
        assert "not found" in gather_statement(seeded, "P404")

    def test_prescription_includes_orders_and_allergy_alert(self, seeded):
        order = seeded.exec(select(MedicationOrder)).first()
        data = gather_prescription(seeded, order.consultation_code)
        assert data["items"] and all(i["medication"] for i in data["items"])
        assert render_prescription(data).startswith(b"%PDF")

    def test_prescription_needs_active_orders(self, seeded):
        c = seeded.exec(select(Consultation)).all()
        ordered = {o.consultation_code for o in seeded.exec(select(MedicationOrder)).all()}
        bare = next(x for x in c if x.code not in ordered)
        assert "no active medication orders" in gather_prescription(seeded, bare.code)
        assert "not found" in gather_prescription(seeded, "C999")

    def test_cancelled_orders_excluded_from_prescription(self, seeded):
        order = seeded.exec(select(MedicationOrder)).first()
        order.status = "Cancelled"
        seeded.add(order)
        seeded.commit()
        data = gather_prescription(seeded, order.consultation_code)
        assert isinstance(data, str) or order.code not in [i["code"] for i in data["items"]]


# ------------------------------------------------------------------ schema upgrade ---------------
class TestSchemaUpgrade:
    def test_adds_missing_columns_to_old_tables_and_keeps_rows(self):
        eng = create_engine("sqlite:///:memory:")
        with eng.begin() as c:  # a "version 1" database: patient/consultation lack the new columns
            c.execute(text("CREATE TABLE patient (id INTEGER PRIMARY KEY, code VARCHAR(20) NOT NULL, first_name VARCHAR(100) NOT NULL,"
                           " middle_name VARCHAR(100) NOT NULL, last_name VARCHAR(100) NOT NULL, dob DATE NOT NULL,"
                           " gender VARCHAR(30) NOT NULL, phone VARCHAR(30) NOT NULL, email VARCHAR(200) NOT NULL,"
                           " address VARCHAR(500) NOT NULL, created_at DATETIME NOT NULL)"))
            c.execute(text("INSERT INTO patient VALUES (1,'P001','A','','B','1990-01-01','Male','0917','','x','2026-01-01')"))
        SQLModel.metadata.create_all(eng)
        added = upgrade_schema(eng)
        assert "patient.medical_history" in added
        with Session(eng) as s:
            assert s.exec(text("SELECT medical_history FROM patient")).one()[0] == ""
        assert upgrade_schema(eng) == [], "second run is a no-op"


# ------------------------------------------------------------------ permissions ------------------
class TestPermissions:
    def test_permission_keys_match_module_names(self):
        # the engine checks "<plural, snake_case>.write"; every module must be reachable by the roles meant to use it
        assert perm_key(OrderState.CFG) == "medication_orders"
        assert has_permission("nurse", f"{perm_key(OrderState.CFG)}.status")  # nurse moves orders along (send / dispense / cancel); the doctor writes them
        assert has_permission("nurse", f"{perm_key(VitalsState.CFG)}.write")
        assert has_permission("nurse", f"{perm_key(ChargeState.CFG)}.write")  # nurse = nurse + front desk + billing

    def test_least_privilege(self):
        assert has_permission("doctor", "payments.write")  # RBAC audit #4: checkout continues when the nurse is occupied
        assert not has_permission("doctor", "services.write")  # the price list stays with nurse / admin
        assert not has_permission("nurse", "audit_entries.write")
        assert has_permission("admin", "anything.at.all")
