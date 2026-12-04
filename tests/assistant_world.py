"""A small but realistic clinic used by the assistant role-play tests (in-memory, deterministic relative to today)."""
from datetime import date, timedelta
from decimal import Decimal

from clinic_app.models import (Allergy, Appointment, Charge, Consultation, InsuranceClaim, InsurancePlan, InventoryItem, MedicationOrder, Patient, Payment,
                               Physician, RestockLog, Service, Vitals)

TODAY = date.today()
YESTERDAY = TODAY - timedelta(days=1)
TOMORROW = TODAY + timedelta(days=1)
LAST_MONDAY = TODAY - timedelta(days=(TODAY.weekday() % 7) or 7)

PATIENTS = [  # code, first, last, dob, gender, phone
    ("P001", "Maria", "Santos", date(1990, 1, 2), "Female", "09171234567"),
    ("P002", "Juan", "Reyes", date(1985, 5, 5), "Male", "09181234567"),
    ("P003", "Ana", "Cruz", date(1978, 3, 9), "Female", "09191234567"),
    ("P004", "Jose", "Santos", date(1972, 11, 20), "Male", "09201234567"),
    ("P005", "Maria", "Reyes", date(2001, 7, 14), "Female", "09211234567"),
    ("P006", "Pedro", "Villanueva", date(1965, 9, 30), "Male", "09221234567"),
    ("P007", "Lea", "Mercado", date(1995, 12, 25), "Female", "09231234567"),
    ("P008", "Carlo", "Dela Cruz", date(1950, 4, 18), "Male", "09241234567"),
    ("P009", "Anonymized", "Patient", date(1900, 1, 1), "Female", ""),
]
NAMES = {c: f"{f} {l}" for c, f, l, *_ in PATIENTS}


def build_world(s):
    for c, f, l, dob, g, ph in PATIENTS:
        s.add(Patient(code=c, first_name=f, last_name=l, dob=dob, gender=g, phone=ph, address="Ozamiz City", email=f"{f.lower()}@mail.test"))
    for c, f, l, spec, days in (("DR001", "Ana", "Lopez", "Cardiology", "Mon,Tue,Wed,Thu,Fri,Sat,Sun"), ("DR002", "Ben", "Lim", "Internal Medicine", "Mon,Tue,Wed,Thu,Fri,Sat,Sun"),
                                ("DR003", "Carla", "Dizon", "Pediatrics", "Mon,Wed,Fri")):
        s.add(Physician(code=c, first_name=f, last_name=l, specialization=spec, phone="0900", available_days=days, start_time="08:00", end_time="17:00", status="Active"))
    ap = [("A001", "P001", "DR001", TODAY, "09:00", "Pending Arrival"), ("A002", "P002", "DR001", TODAY, "09:30", "In Lobby"), ("A003", "P003", "DR002", TODAY, "08:00", "Completed"),
          ("A004", "P004", "DR002", TODAY, "08:30", "No Show"), ("A005", "P001", "DR001", YESTERDAY, "10:00", "Completed"), ("A006", "P006", "DR002", YESTERDAY, "11:00", "Seen"),
          ("A007", "P007", "DR003", TOMORROW, "09:00", "Pending Arrival"), ("A008", "P002", "DR001", LAST_MONDAY, "09:00", "Completed"),
          ("A009", "P003", "DR002", LAST_MONDAY, "10:00", "Seen"), ("A010", "P004", "DR002", LAST_MONDAY, "11:00", "No Show"), ("A011", "P005", "DR001", LAST_MONDAY, "13:00", "Completed")]
    for c, p, d, dt, t, st in ap:
        s.add(Appointment(code=c, patient_code=p, physician_code=d, date=dt, time=t, status=st, reason="Check-up"))
    s.add(Service(code="SVC001", name="Consultation Fee", category="Consultation", price=Decimal("500")))
    s.add(Service(code="SVC002", name="ECG", category="Diagnostics", price=Decimal("800")))
    s.add(Charge(code="CHG001", patient_code="P001", service_code="SVC001", quantity=1, unit_price=Decimal("500"), date=TODAY))
    s.add(Charge(code="CHG002", patient_code="P002", service_code="SVC002", quantity=1, unit_price=Decimal("800"), date=LAST_MONDAY))
    s.add(Charge(code="CHG003", patient_code="P003", service_code="SVC002", quantity=1, unit_price=Decimal("1200"), date=TODAY))
    s.add(Payment(code="PAY001", patient_code="P002", appointment_code="A008", amount=Decimal("800"), date=LAST_MONDAY, status="Paid", method="Cash"))
    s.add(Payment(code="PAY002", patient_code="P003", appointment_code="A003", amount=Decimal("200"), date=TODAY, status="Paid", method="GCash"))
    s.add(Vitals(code="V001", patient_code="P001", date=TODAY, systolic=190, diastolic=110, pulse=98, spo2=97, temperature=Decimal("36.8")))
    s.add(Vitals(code="V002", patient_code="P003", date=TODAY, systolic=120, diastolic=80, pulse=70, spo2=99, temperature=Decimal("36.5")))
    s.add(Vitals(code="V003", patient_code="P004", date=TODAY - timedelta(days=3), systolic=130, diastolic=85, pulse=88, spo2=85, temperature=Decimal("37.0")))
    s.add(Vitals(code="V004", patient_code="P006", date=YESTERDAY, systolic=125, diastolic=80, pulse=80, spo2=98, temperature=Decimal("39.5")))
    s.add(Allergy(code="AL001", patient_code="P001", allergen="Penicillin", severity="Severe", status="Active"))
    s.add(Allergy(code="AL002", patient_code="P002", allergen="Peanuts", severity="Mild", status="Active"))
    s.add(Allergy(code="AL003", patient_code="P004", allergen="Latex", severity="Life-threatening", status="Active"))
    for c, p, a, d, dx in (("C001", "P001", "A005", YESTERDAY, "Type 2 diabetes mellitus"), ("C002", "P003", "A003", TODAY, "Essential hypertension"),
                           ("C003", "P004", "A010", LAST_MONDAY, "Acute myocardial infarction"), ("C004", "P006", "A006", YESTERDAY, "Essential hypertension")):
        s.add(Consultation(code=c, patient_code=p, appointment_code=a, physician_code="DR001", date=d, symptoms="chest discomfort", diagnosis=dx))
    s.add(MedicationOrder(code="MO001", patient_code="P001", physician_code="DR001", consultation_code="C001", medication="Metformin", dosage="500mg", date=YESTERDAY, status="Pending"))
    s.add(MedicationOrder(code="MO002", patient_code="P003", physician_code="DR002", consultation_code="C002", medication="Amlodipine", dosage="5mg", date=TODAY, status="Pending"))
    s.add(MedicationOrder(code="MO003", patient_code="P006", physician_code="DR002", consultation_code="C004", medication="Losartan", dosage="50mg", date=YESTERDAY, status="Dispensed"))
    s.add(InventoryItem(code="INV001", name="Gauze", quantity=0, reorder_level=10))
    s.add(InventoryItem(code="INV002", name="Amoxicillin 500mg", quantity=5, reorder_level=20))
    s.add(InventoryItem(code="INV003", name="Paracetamol 500mg", quantity=200, reorder_level=30))
    s.add(RestockLog(code="RS001", item_code="INV001", item_name="Gauze", date=TODAY, quantity=50, status="Pending Delivery"))
    s.add(InsurancePlan(code="PLN001", name="PhilHealth", coverage_pct=80))
    s.add(InsuranceClaim(code="CL001", patient_code="P001", appointment_code="A005", plan_code="PLN001", claim_date=YESTERDAY, billed_amount=Decimal("500"), status="Submitted"))
    s.add(InsuranceClaim(code="CL002", patient_code="P002", appointment_code="A008", plan_code="PLN001", claim_date=LAST_MONDAY, billed_amount=Decimal("800"), status="Denied"))
    s.commit()
