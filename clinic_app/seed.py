# Copyright (c) 2026 Frances Angelica V. Tomales. All rights reserved.
# This source code is for educational/portfolio use only.
# Commercial use is strictly prohibited without written permission.
"""Database bootstrap + demo data (dates are generated relative to today so the dashboard is always alive)."""
import json
import random
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from sqlmodel import SQLModel, select

import reflex as rx

from sqlalchemy import inspect, text

from .models import (Allergy, Appointment, AuditLog, Charge, Consultation, InventoryItem, MedicationOrder, Patient,
                     Clinic, InsurancePlan, InsuranceRule, Payment, Pharmacy, Physician, RestockLog, Role, Service, Supplier, User, Vitals)
from . import audit_integrity  # noqa: F401  (registers the audit hash-chain hooks)
from .tenancy import DEFAULT_CLINIC, use_clinic
from .utils import PERMISSIONS, describe_vitals, hash_password, now_str


def upgrade_schema(engine) -> list[str]:
    """Lightweight, additive upgrade for databases created before a column existed (create_all only creates whole tables).

    Adds any model column missing from an existing table. Returns the 'table.column' names it added. Alembic migration
    0002 does the same thing for managed deployments; this keeps a dev SQLite file working without manual steps."""
    added: list[str] = []
    insp = inspect(engine)
    with engine.begin() as conn:
        for table in SQLModel.metadata.sorted_tables:
            if not insp.has_table(table.name):
                continue
            have = {c["name"] for c in insp.get_columns(table.name)}
            for col in table.columns:
                if col.name in have:
                    continue
                ddl = f'ALTER TABLE "{table.name}" ADD COLUMN "{col.name}" {col.type.compile(dialect=engine.dialect)}'
                if not col.nullable:
                    numeric = col.type.python_type in (int, float) or "Numeric" in type(col.type).__name__
                    dflt = getattr(col.default, "arg", None)  # keep the model's own default for existing rows
                    if numeric:
                        ddl += " DEFAULT 0"
                    elif isinstance(dflt, str):
                        ddl += " DEFAULT '" + dflt.replace("'", "''") + "'"
                    else:
                        ddl += " DEFAULT ''"
                conn.execute(text(ddl))
                added.append(f"{table.name}.{col.name}")
        # Multi-tenancy upgrade: rows that predate clinic_id belong to the original ("default") clinic.
        for table in SQLModel.metadata.sorted_tables:
            if insp.has_table(table.name) and "clinic_id" in table.columns:
                conn.execute(text(f'UPDATE "{table.name}" SET clinic_id = :c WHERE clinic_id IS NULL OR clinic_id = \'\''), {"c": DEFAULT_CLINIC})
    return added


def merge_staff_roles_into_nurse(engine) -> None:
    """'receptionist' and 'biller' were merged into 'nurse' (nurse + front desk + billing). Idempotent: moves existing users and unused
    invite codes to nurse, drops the old role rows and refreshes the nurse role's stored permissions."""
    with engine.begin() as conn:
        nid = conn.execute(text("SELECT id FROM role WHERE name = 'nurse'")).scalar()
        for old in ("receptionist", "biller"):
            oid = conn.execute(text("SELECT id FROM role WHERE name = :n"), {"n": old}).scalar()
            if oid is None:
                continue
            if nid is None:  # no nurse role yet: the old row simply becomes it
                conn.execute(text("UPDATE role SET name = 'nurse' WHERE id = :o"), {"o": oid})
                nid = oid
                continue
            conn.execute(text('UPDATE "user" SET role_id = :n WHERE role_id = :o'), {"n": nid, "o": oid})
            conn.execute(text("DELETE FROM role WHERE id = :o"), {"o": oid})
        try:
            conn.execute(text("UPDATE invitecode SET role = 'nurse' WHERE role IN ('receptionist', 'biller')"))
        except Exception:  # table not created yet on a brand-new database
            pass
        conn.execute(text("UPDATE role SET permissions = :p, description = 'Nurse, front desk and billing' WHERE name = 'nurse'"),
                     {"p": json.dumps(PERMISSIONS["nurse"])})


def init_db() -> None:
    from reflex.model import get_engine
    engine = get_engine()
    SQLModel.metadata.create_all(engine)
    upgrade_schema(engine)
    with engine.begin() as conn:  # visit types were reduced to Consultation / Follow-up / Walk-in / Physical Examination / Procedure
        conn.execute(text("UPDATE appointment SET visit_type = 'Physical Examination' WHERE visit_type IN ('Check-up', 'Annual Physical Examination')"))
        conn.execute(text("UPDATE appointment SET status = 'Seen' WHERE status = 'Completed'"))  # "Completed" was removed as an appointment status: Seen = finished visit
    merge_staff_roles_into_nurse(engine)
    from .audit_integrity import backfill_patient_codes
    backfill_patient_codes(engine)  # audit rows written before AuditLog.patient_code existed
    with rx.session() as s:
        if s.exec(select(Clinic).where(Clinic.code == DEFAULT_CLINIC)).first() is None:
            s.add(Clinic(code=DEFAULT_CLINIC, name="Default Clinic"))
            s.commit()
        first_run = s.exec(select(User)).first() is None
        with use_clinic(DEFAULT_CLINIC):
            if first_run:
                seed(s)
            if s.exec(select(Service)).first() is None:
                seed_clinical_billing(s)
            ensure_catalog(s)
            if s.exec(select(Supplier)).first() is None:
                seed_suppliers(s)
            backfill_attending(s)
            backfill_consult_times(s)
            if s.exec(select(InsurancePlan)).first() is None:
                seed_insurance(s)
            if s.exec(select(InsuranceRule)).first() is None:
                seed_coverage_rules(s)


def seed_insurance(s) -> None:
    """Demo insurance catalog; enrols the first few patients so the feature is visible on a pre-existing database (idempotent via the caller)."""
    ts = datetime.now(timezone.utc)
    plans = [("Maxicare Prime", "HMO", 80, "200.00"), ("Intellicare Asteria", "HMO", 70, "150.00"), ("Medicard Classic", "HMO", 75, "100.00"),
             ("PhilHealth", "PhilHealth", 50, "0.00"), ("Sun Life Executive Care", "Private Insurance", 90, "300.00")]
    for i, (n, t, pct, co) in enumerate(plans, 1):
        s.add(InsurancePlan(code=f"INS{i:03d}", name=n, plan_type=t, coverage_pct=pct, copay=Decimal(co), status="Active", created_at=ts))
    s.flush()
    for k, pt in enumerate(s.exec(select(Patient).order_by(Patient.id)).all()[:3]):
        if not pt.insurance_plan_code:
            pt.insurance_plan_code, pt.insurance_member_id = f"INS{k + 1:03d}", f"DEMO-{1000 + k * 37}"
            s.add(pt)
    s.commit()


def backfill_consult_times(s) -> None:
    """Consultations gained a time: older rows take the time of the visit they document (idempotent)."""
    blank = s.exec(select(Consultation).where(Consultation.time == "")).all()
    if not blank:
        return
    appt_time = {a.code: a.time for a in s.exec(select(Appointment)).all()}
    for c in blank:
        c.time = appt_time.get(c.appointment_code) or "09:00"
        s.add(c)
    s.commit()


def seed_coverage_rules(s) -> None:
    """Demo per-service rules + a secondary insurer on the first patient (idempotent via the caller; also upgrades checkpoint-3 databases)."""
    ts = datetime.now(timezone.utc)
    have = {x.code for x in s.exec(select(InsurancePlan)).all()}
    rules = [("INS001", "Laboratory", 100, "Lab tests fully covered"), ("INS001", "Imaging", 60, ""), ("INS001", "Medication", 0, "Medicines not covered"),
             ("INS002", "Cardiac Test", 50, "Needs doctor's request"), ("INS002", "Medication", 0, "Medicines not covered")]
    n = 0
    for plan, cat, pct, note in rules:
        if plan in have:
            n += 1
            s.add(InsuranceRule(code=f"CR{n:03d}", plan_code=plan, category=cat, coverage_pct=pct, notes=note, created_at=ts))
    first = s.exec(select(Patient).order_by(Patient.id)).first()
    if first and first.insurance_plan_code and not first.insurance2_plan_code and "INS004" in have and first.insurance_plan_code != "INS004":
        first.insurance2_plan_code, first.insurance2_member_id = "INS004", "PH-DEMO-2200"
        s.add(first)
    s.commit()


def seed_suppliers(s) -> None:
    """Demo suppliers, a preferred supplier per item, and a few past stock receipts (also runs on pre-existing databases)."""
    ts = datetime.now(timezone.utc)
    sups = [("MedSource Philippines Inc.", "Rico Dela Cruz", "09171234501", "orders@medsource.example", "Pasig City"),
            ("Luzon Pharma Distributors", "Teresa Ong", "09181234502", "sales@luzonpharma.example", "Makati City"),
            ("CareSupply Trading", "Joel Navarro", "09191234503", "joel@caresupply.example", "Quezon City")]
    for i, (n, c, ph, em, ad) in enumerate(sups, 1):
        s.add(Supplier(code=f"SUP{i:03d}", name=n, contact_person=c, phone=ph, email=em, address=ad, status="Active", created_at=ts))
    items = s.exec(select(InventoryItem)).all()
    today = date.today()
    n = 0
    for k, it in enumerate(sorted(items, key=lambda x: x.code)):
        sc = f"SUP{(0 if it.category == 'Medicine' else 2) + (k % 2 if it.category == 'Medicine' else 0) + 1:03d}"
        it.supplier_code = sc
        s.add(it)
        if k % 2 == 0 and n < 8:
            n += 1
            s.add(RestockLog(code=f"RS{n:03d}", item_code=it.code, item_name=it.name, supplier_code=sc, quantity=50 + 10 * (k % 5),
                             date=today - timedelta(days=9 * n), received_by="admin", notes="Delivery receipt on file", created_at=ts))
    s.commit()


def backfill_attending(s) -> None:
    """Give patients without an attending physician the physician of their most recent appointment."""
    changed = False
    for p in s.exec(select(Patient).where(Patient.attending_physician_code == "")).all():
        last = s.exec(select(Appointment).where(Appointment.patient_code == p.code).order_by(Appointment.date.desc())).first()
        if last:
            p.attending_physician_code = last.physician_code
            s.add(p)
            changed = True
    if changed:
        s.commit()


def seed(s) -> None:
    random.seed(7)
    today = date.today()
    iso = lambda d: d.isoformat()  # noqa: E731
    ts = datetime.now(timezone.utc)

    # Seed roles
    roles = [
        ("admin", "Full system access", json.dumps(PERMISSIONS["admin"])),
        ("doctor", "Clinical provider", json.dumps(PERMISSIONS["doctor"])),
        ("nurse", "Nurse, front desk and billing", json.dumps(PERMISSIONS["nurse"])),
    ]
    role_objs = {}
    for name, desc, perms in roles:
        r = Role(name=name, description=desc, permissions=perms)
        s.add(r)
        role_objs[name] = r
    s.flush()

    h, salt = hash_password("admin123")
    admin_role = role_objs["admin"]
    s.add(User(username="admin", full_name="Frances Angelica Tomales", role_id=admin_role.id,
               password_hash=h, salt=salt, is_active=True, created_at=ts))

    pats = [
        ('Ambo', 'Francisco', 'Mathet', '1971-06-17', 'Male', '09183998698', 'ambo.mathet@example.com', '189 Narra St., Marikina'),
        ('Arianne', '', 'Katë', '2002-10-15', 'Female', '09050911417', 'arianne.kate@example.com', '4 Mahogany Dr., Marikina'),
        ('Crislan', '', 'Diputado', '2000-06-07', 'Male', '09264556815', 'crislan.diputado@example.com', '24 Ayala Ave., Caloocan'),
        ('Cyrus', 'Ivan', 'Rebusa', '1984-05-15', 'Male', '09279405576', 'cyrus.rebusa@example.com', '25 Taft Ave., Las Piñas'),
        ('Dan Vincent', '', 'Dela Cruz', '1997-08-28', 'Male', '09186897684', 'dan.delacruz@example.com', '109 Commonwealth Ave., Marikina'),
        ('Deiz', '', 'Chloe', '1997-09-26', 'Female', '09179320819', 'deiz.chloe@example.com', '111 Shaw Blvd., Makati'),
        ('Dexter', '', 'Mapili', '1994-04-28', 'Male', '09187784864', 'dexter.mapili@example.com', '142 Narra St., Caloocan'),
        ('Ivanjames', '', 'Ramirez', '2001-08-26', 'Male', '09266344002', 'ivanjames.ramirez@example.com', '169 Acacia Lane, Las Piñas'),
        ('Jannah', '', 'Louise', '1994-09-16', 'Female', '09153477876', 'jannah.louise@example.com', '144 Quezon Ave., Quezon City'),
        ('Jasphir', '', 'TigTig', '2003-05-11', 'Male', '09361784726', 'jasphir.tigtig@example.com', '188 Shaw Blvd., Manila'),
        ('Jerah Mae', 'Quillano', 'Daga-as', '2000-05-16', 'Female', '09151362701', 'jerah.dagaas@example.com', '2 Shaw Blvd., Las Piñas'),
        ('Jhn Alwn', '', 'Ortga', '1997-02-20', 'Male', '09053190845', 'jhn.ortga@example.com', '41 Rizal St., Pasay'),
        ('Jie', '', 'Rald', '2000-10-19', 'Male', '09362837929', 'jie.rald@example.com', '179 Ayala Ave., Mandaluyong'),
        ('Jo', '', 'Galera', '1971-07-22', 'Male', '09272948662', 'jo.galera@example.com', '135 Narra St., Pasig'),
        ('Joeriemae', '', 'Braquel', '1991-01-04', 'Female', '09261055008', 'joeriemae.braquel@example.com', '123 Katipunan Ave., Mandaluyong'),
        ('Joshua', '', 'Roda', '1994-06-04', 'Male', '09367992298', 'joshua.roda@example.com', '54 Taft Ave., Las Piñas'),
        ('Kae Charise', '', 'Ragay', '1988-08-20', 'Female', '09051860320', 'kae.ragay@example.com', '167 Ayala Ave., Quezon City'),
        ('Mae', 'B.', 'Tukib', '1994-11-07', 'Female', '09360283822', 'mae.tukib@example.com', '171 Mahogany Dr., Makati'),
        ('Nathaniel', 'B.', 'Dales', '1991-05-14', 'Male', '09261642524', 'nathaniel.dales@example.com', '120 Shaw Blvd., Taguig'),
        ('Nowitzki', 'M.', 'Aragones', '1984-08-06', 'Male', '09158771884', 'nowitzki.aragones@example.com', '26 Mahogany Dr., Pasig'),
        ('Oig', '', 'Nani', '1980-01-03', 'Male', '09365682052', 'oig.nani@example.com', '92 Ayala Ave., Las Piñas'),
        ('Remart', 'Mallosa', 'Batomalaque', '2002-09-07', 'Male', '09189489394', 'remart.batomalaque@example.com', '146 Aguinaldo Hwy, Caloocan'),
        ('Rialyn', 'Rendon', 'Baro', '1975-02-26', 'Female', '09981621052', 'rialyn.baro@example.com', '167 Quezon Ave., Manila'),
        ('Rosevyl', 'Rapada', 'Martir', '1997-06-09', 'Female', '09184524410', 'rosevyl.martir@example.com', '107 Mahogany Dr., Mandaluyong'),
        ('Rovigen', '', 'Gutib', '1991-01-02', 'Male', '09183041189', 'rovigen.gutib@example.com', '91 Katipunan Ave., Marikina'),
        ('Sharmaine', 'A.', 'Belando', '1999-11-21', 'Female', '09176593976', 'sharmaine.belando@example.com', '175 Acacia Lane, Manila'),
        ('VictorJr', '', 'Valido', '2000-06-28', 'Male', '09986450604', 'victorjr.valido@example.com', '179 Katipunan Ave., Mandaluyong'),
        ('Gio', '', 'Tinan', '2001-02-10', 'Male', '09265908538', 'gio.tinan@example.com', '16 Sampaguita St., Manila'),
        ('Princess Nicole', '', 'Patino', '1975-10-04', 'Female', '09180285940', 'princess.patino@example.com', '110 Commonwealth Ave., Makati'),
    ]
    for i, p in enumerate(pats, 1):  # registered over the last ~2 months, newest last
        s.add(Patient(code=f"P{i:03d}", first_name=p[0], middle_name=p[1], last_name=p[2],
                      dob=date.fromisoformat(p[3]), gender=p[4], phone=p[5], email=p[6], address=p[7],
                      created_at=ts - timedelta(days=max(1, round(60 * (len(pats) - i) / len(pats))))))

    docs = [  # first, middle, last, specialization, phone, email, available days, shift start, shift end
        ("Zefrelle Dale", "", "Amada", "Cardiology", "09171110001", "z.amada@clinic.ph", "Tue,Thu,Sat", "10:00", "18:00"),
        ("Lawrence Euniel", "", "Caguioa", "Internal Medicine", "09171110002", "l.caguioa@clinic.ph", "Mon,Tue,Wed,Thu,Fri", "09:00", "17:00"),
        ("Danny Gen", "", "Menardo", "Dermatology", "09171110003", "d.menardo@clinic.ph", "Mon,Tue,Thu", "09:00", "15:00"),
        ("Ponciano", "", "Tubil", "General Medicine", "09171110004", "p.tubil@clinic.ph", "Mon,Tue,Wed,Thu,Fri", "08:00", "17:00"),
        ("Cris Anjoreycho", "E.", "Dagpin", "Cardiology", "09171110005", "c.dagpin@clinic.ph", "Mon,Wed,Fri", "08:00", "14:00"),
        ("Rona Joanne", "", "Sulayman", "Pediatrics", "09171110006", "r.sulayman@clinic.ph", "Mon,Wed,Fri,Sat", "09:00", "16:00"),
    ]
    for i, d in enumerate(docs, 1):
        s.add(Physician(code=f"DR{i:03d}", first_name=d[0], middle_name=d[1], last_name=d[2], specialization=d[3],
                        phone=d[4], email=d[5], available_days=d[6], start_time=d[7], end_time=d[8], status="Active",
                        created_at=ts))

    for i, ph in enumerate([("MedPlus Pharmacy", "Carla Mendoza", "09175550001", "Ground Fl., Medical Arcade, QC"),
                            ("HealthFirst Drugstore", "Paolo Ramos", "09175550002", "21 Timog Ave., Quezon City"),
                            ("CareWell Pharmacy", "Lea Navarro", "09175550003", "Unit 3, Ayala Mall, Makati")], 1):
        s.add(Pharmacy(code=f"PHM{i:03d}", name=ph[0], contact_person=ph[1], phone=ph[2], address=ph[3], created_at=ts))

    inv = [("Paracetamol 500mg", "Medicine", "tabs", 5, 20, "3.50"), ("Amoxicillin 500mg", "Medicine", "caps", 120, 30, "12.00"),
           ("Ibuprofen 400mg", "Medicine", "tabs", 90, 25, "6.00"), ("Cetirizine 10mg", "Medicine", "tabs", 75, 20, "5.00"),
           ("Omeprazole 20mg", "Medicine", "caps", 60, 20, "9.00"), ("Losartan 50mg", "Medicine", "tabs", 150, 40, "8.00"),
           ("Face Masks", "Supply", "pcs", 12, 50, "8.00"), ("Disposable Gloves", "Supply", "pairs", 300, 100, "6.00"),
           ("Alcohol 70% (500ml)", "Supply", "btl", 40, 15, "85.00"), ("Syringe 3ml", "Supply", "pcs", 200, 60, "10.00")]
    for i, it in enumerate(inv, 1):
        s.add(InventoryItem(code=f"INV{i:03d}", name=it[0], category=it[1], unit=it[2], quantity=it[3],
                            reorder_level=it[4], unit_price=it[5], created_at=ts))

    # Appointments: today's first, then history over the last 3 weeks
    reasons = ["Fever and cough", "Routine check-up", "Follow-up visit", "Skin rash", "Chest pain evaluation", "Headache", "Stomach pain",
               "Palpitations", "High blood pressure follow-up", "Dizziness", "Shortness of breath on exertion"]
    types = ["Consultation", "Follow-up", "Physical Examination"]
    wd = lambda d: d.strftime("%a")  # noqa: E731  ("Mon", ...) matches Physician.available_days
    npat = len(pats)

    def doctors_on(d, fallback=False):
        out = [(i, x) for i, x in enumerate(docs, 1) if wd(d) in x[6].split(",")]
        return out or (list(enumerate(docs, 1)) if fallback else [])  # nobody works that day (Sunday): no bookings, except today so the dashboard is never empty

    def slot_for(doc, rnd_hours):
        """A bookable time inside the doctor's shift (last start 30 min before the end)."""
        lo, hi = int(doc[7][:2]) * 60, int(doc[8][:2]) * 60 - 30
        m = rnd_hours.randrange(lo, hi + 1, 15)
        return f"{m // 60:02d}:{m % 60:02d}"

    n = 0
    appts = []
    today_status = ["Seen", "Seen", "No Show", "In Lobby", "Pending Arrival", "Pending Arrival", "Pending Arrival", "Pending Arrival"]
    avail = doctors_on(today, fallback=True)
    for k, st in enumerate(today_status):  # today: a few visits per available doctor, spread over their shift
        di, doc = avail[k % len(avail)]
        lo = int(doc[7][:2]) * 60 + 15 * (k // len(avail)) * 2
        n += 1
        appts.append((f"A{n:03d}", f"P{k + 1:03d}", f"DR{di:03d}", iso(today), f"{lo // 60:02d}:{lo % 60:02d}",
                      random.choice(["Consultation", "Follow-up", "Physical Examination"]), random.choice(reasons), st))
    for back in range(1, 22):
        day = today - timedelta(days=back)
        if not doctors_on(day):
            continue
        for _ in range(random.randint(2, 5)):
            n += 1
            di, doc = random.choice(doctors_on(day))
            appts.append((f"A{n:03d}", f"P{random.randint(1, npat):03d}", f"DR{di:03d}", iso(day), slot_for(doc, random),
                          random.choice(types), random.choice(reasons), random.choices(["Seen", "No Show", "Cancelled"], [8, 1, 1])[0]))
    seen_slots = set()
    uniq = []
    for a in appts:
        key = (a[2], a[3], a[4])
        if key in seen_slots:
            continue  # one doctor, one time slot
        seen_slots.add(key)
        uniq.append(a)
        s.add(Appointment(code=a[0], patient_code=a[1], physician_code=a[2], date=date.fromisoformat(a[3]),
                          time=a[4], visit_type=a[5], reason=a[6], status=a[7], created_at=ts))
    appts = uniq  # consultations / payments below must only reference appointments that really exist
    s.flush()

    # Consultations + payments + medication orders for completed / seen visits
    diag = [("Fever, cough, sore throat", "Acute upper respiratory infection", "Rest, fluids, antipyretic."),
            ("Headache, dizziness", "Tension headache", "Hydration, analgesic as needed."),
            ("Abdominal pain, nausea", "Gastritis", "Dietary changes, PPI for 2 weeks."),
            ("Itchy skin rash", "Allergic dermatitis", "Antihistamine, avoid trigger."),
            ("Routine visit", "No abnormality detected", "Continue healthy lifestyle."),
            ("Palpitations, lightheadedness", "Benign palpitations", "Reduce caffeine, sleep hygiene, ECG reviewed, re-check in 4 weeks."),
            ("Elevated home BP readings", "Elevated blood pressure", "Low-salt diet, daily home BP log, review in 2 weeks.")]
    cn = pn = on = 0
    meds = [("Paracetamol 500mg", "500mg every 6 hrs", 12), ("Amoxicillin 500mg", "500mg every 8 hrs", 21),
            ("Cetirizine 10mg", "10mg once daily", 7), ("Omeprazole 20mg", "20mg before breakfast", 14)]
    kept = [a for a in appts if a[7] in ("Completed", "Seen")]
    for a in kept:
        cn += 1
        sy, dg, tx = random.choice(diag)
        s.add(Consultation(code=f"C{cn:03d}", patient_code=a[1], appointment_code=a[0], physician_code=a[2],
                           date=date.fromisoformat(a[3]), symptoms=sy, diagnosis=dg, treatment_notes=tx, created_at=ts))
        pn += 1
        amt = random.choice([500, 750, 1000, 1500, 2500])
        s.add(Payment(code=f"PAY{pn:03d}", patient_code=a[1], appointment_code=a[0], amount=str(amt),
                      date=date.fromisoformat(a[3]), method=random.choice(["Cash", "GCash", "Credit Card", "Maya"]),
                      status="Pending" if pn % 6 == 0 else "Paid", created_at=ts))
        if random.random() < 0.6:
            on += 1
            m = random.choice(meds)
            s.add(MedicationOrder(code=f"MO{on:03d}", patient_code=a[1], physician_code=a[2],
                                  consultation_code=f"C{cn:03d}", medication=m[0], dosage=m[1], quantity=m[2],
                                  instructions="Take with water after meals.", date=date.fromisoformat(a[3]),
                                  status=random.choice(["Pending", "Sent to Pharmacy", "Dispensed"]),
                                  pharmacy_code=f"PHM{random.randint(1, 3):03d}", created_at=ts))
    s.add(AuditLog(timestamp=ts, username="system", action="SEED", entity="System", entity_code="", detail="Demo data loaded"))
    s.commit()


CATALOG = [  # (name, category, price) - prices match the demo payments so seeded balances are meaningful
    ("General Consultation", "Consultation", "500.00"), ("Specialist Consultation", "Consultation", "1000.00"),
    ("Follow-up Visit", "Consultation", "300.00"), ("12-lead ECG", "Cardiac Test", "750.00"),
    ("2D Echocardiogram", "Cardiac Test", "2500.00"), ("Lipid Profile", "Laboratory", "1500.00"),
    ("Complete Blood Count", "Laboratory", "350.00"), ("Minor Dermatologic Procedure", "Procedure", "1200.00"),
    ("Chest X-ray", "Imaging", "600.00"),
    ("Urinalysis", "Laboratory", "250.00"), ("Medical Certificate", "Other", "300.00"),
    ("General Check-up", "Consultation", "800.00"),
]


def ensure_catalog(s) -> None:
    """Add any CATALOG service missing by name (existing databases predate Urinalysis / Medical Certificate / Check-up)."""
    have = {x.name for x in s.exec(select(Service)).all()}
    n = len(have)
    ts = datetime.now(timezone.utc)
    codes = {x.code for x in s.exec(select(Service)).all()}
    added = False
    for name, cat, price in CATALOG:
        if name in have:
            continue
        n += 1
        while f"SVC{n:03d}" in codes:
            n += 1
        codes.add(f"SVC{n:03d}")
        s.add(Service(code=f"SVC{n:03d}", name=name, category=cat, price=Decimal(price), status="Active", created_at=ts))
        added = True
    if added:
        s.commit()


def seed_clinical_billing(s) -> None:
    """Service catalog, charges (one per demo payment), vitals, allergies and SOAP data. Idempotent: only runs when the catalog
    is empty, so it also upgrades databases that predate these modules."""
    ts = datetime.now(timezone.utc)
    by_price = {}
    for i, (name, cat, price) in enumerate(CATALOG, 1):
        s.add(Service(code=f"SVC{i:03d}", name=name, category=cat, price=price, status="Active", created_at=ts))
        by_price.setdefault(price.split(".")[0], f"SVC{i:03d}")
    s.flush()

    pats = {p.code for p in s.exec(select(Patient)).all()}
    n = 0
    for pay in s.exec(select(Payment)).all():
        svc = by_price.get(str(int(Decimal(str(pay.amount)))), "SVC001")
        price = next(price for i, (_, _, price) in enumerate(CATALOG, 1) if f"SVC{i:03d}" == svc)
        n += 1
        s.add(Charge(code=f"CHG{n:03d}", patient_code=pay.patient_code, appointment_code=pay.appointment_code, service_code=svc,
                     quantity=1, unit_price=Decimal(price) if Decimal(str(pay.amount)) == Decimal(price) else pay.amount,
                     date=pay.date, created_at=ts))

    allergies = [("P001", "Penicillin", "Drug", "Severe", "Hives and facial swelling"),
                 ("P002", "Ibuprofen", "Drug", "Moderate", "Stomach bleeding / rash"),
                 ("P004", "Shellfish", "Food", "Moderate", "Itching, swelling of lips"),
                 ("P007", "Latex", "Latex", "Mild", "Contact dermatitis")]
    for i, (p, al, cat, sev, rx_) in enumerate(allergies, 1):
        if p in pats:
            s.add(Allergy(code=f"AL{i:03d}", patient_code=p, allergen=al, category=cat, severity=sev, reaction=rx_,
                          status="Active", created_at=ts))

    random.seed(11)
    vn = 0
    for a in s.exec(select(Appointment).where(Appointment.status.in_(("Completed", "Seen")))).all():
        vn += 1
        high = vn % 5 == 0
        s.add(Vitals(code=f"VS{vn:03d}", patient_code=a.patient_code, appointment_code=a.code, date=a.date,
                     systolic=random.randint(142, 158) if high else random.randint(108, 128),
                     diastolic=random.randint(92, 98) if high else random.randint(68, 82),
                     pulse=random.randint(62, 96), resp_rate=random.randint(14, 20), spo2=random.randint(96, 99),
                     temperature=Decimal(str(round(random.uniform(36.2, 37.4), 1))),
                     weight_kg=Decimal(str(round(random.uniform(52, 88), 1))), height_cm=Decimal(str(round(random.uniform(155, 182), 1))),
                     created_at=ts))
    for c in s.exec(select(Consultation)).all():  # present the demo notes as structured SOAP
        if c.template in ("", "Free text") and not c.objective:
            c.template = "General visit"
            v = s.exec(select(Vitals).where(Vitals.appointment_code == c.appointment_code)).first()
            c.objective = ("Vitals: " + describe_vitals(v)) if v else ""
            s.add(c)
    s.add(AuditLog(timestamp=ts, username="system", action="SEED", entity="System", entity_code="",
                   detail="Service catalog, charges, vitals and allergies loaded"))
    s.commit()


def provision_clinic(s, code: str, name: str, admin_username: str, admin_password: str, admin_name: str = "Clinic Admin") -> None:
    """Onboard a new tenant: Clinic row + its own admin login + the standard service catalog (no demo data)."""
    import re
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{1,38}", code):
        raise ValueError("clinic code: 2-39 chars of a-z, 0-9 and '-'")
    if s.exec(select(Clinic).where(Clinic.code == code)).first():
        raise ValueError(f"clinic '{code}' already exists")
    if s.exec(select(User).where(User.username == admin_username.lower())).first():
        raise ValueError(f"username '{admin_username}' is already taken (usernames are unique across clinics)")
    admin = s.exec(select(Role).where(Role.name == "admin")).first()
    if admin is None:
        raise ValueError("no 'admin' role found: start the app once so the default roles are created")
    pw_hash, salt = hash_password(admin_password)
    s.add(Clinic(code=code, name=name))
    s.add(User(username=admin_username.lower(), full_name=admin_name, role_id=admin.id, password_hash=pw_hash, salt=salt,
               is_active=True, clinic_id=code))
    s.flush()
    with use_clinic(code):
        ensure_catalog(s)
        s.add(AuditLog(timestamp=datetime.now(timezone.utc), username="system", action="CREATE", entity="Clinic", entity_code=code,
                       detail=f"Clinic {name} provisioned"))
        s.commit()
