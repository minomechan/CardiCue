# Copyright (c) 2026 Frances Angelica V. Tomales. All rights reserved.
# This source code is for educational/portfolio use only.
# Commercial use is strictly prohibited without written permission.
"""Persistent patient context (audit 1.1): the patient the clinician is currently working with.

Lives in the session state, so it survives navigation between modules. Shown in the header chip and the
right-hand drawer; new-record forms default their Patient field to it.
"""
import reflex as rx
from sqlmodel import select

from ..lookups import active_allergies, patient_balance, physician_shorts
from datetime import date, datetime, timezone

from ..models import Allergy, Consultation, InsurancePlan, Patient, Physician, Vitals
from ..utils import age_from_dob, bmi, bmi_category, fmt_date, fmt_money, fmt_phone, full_name


def _plan_summary(plan, member: str, valid) -> tuple[str, str, str]:
    """(name, detail line, flag) for one insurance on the drawer; all blank = none on file."""
    if not plan:
        return "", "", ""
    bits = [f"Member ID {member or 'missing'}", f"covers {plan.coverage_pct}%"]
    if plan.copay and plan.copay > 0:
        bits.append(f"co-pay {fmt_money(plan.copay)}")
    if valid:
        bits.append(f"valid until {fmt_date(valid)}")
    flag = "Expired" if valid and valid < date.today() else "Inactive" if plan.status != "Active" else ""
    return f"{plan.name} · {plan.plan_type}", " · ".join(bits), flag


def check_eligibility(s, p) -> str:
    """Rule-based coverage check on the patient's insurance cards (no live insurer connection: it confirms the plan is active, the card
    is not expired and a member ID is on file). Returns one line, starting 'Eligible' or 'Not eligible'."""
    ok, bad = [], []
    for rank, code, member, valid in (("Primary", p.insurance_plan_code, p.insurance_member_id, p.insurance_valid_until),
                                      ("Secondary", p.insurance2_plan_code, p.insurance2_member_id, p.insurance2_valid_until)):
        if not code:
            continue
        plan = s.exec(select(InsurancePlan).where(InsurancePlan.code == code)).first()
        name = plan.name if plan else code
        if not plan or plan.status != "Active":
            bad.append(f"{rank} {name}: plan is not active")
        elif not (member or "").strip():
            bad.append(f"{rank} {name}: no member ID")
        elif valid and valid < date.today():
            bad.append(f"{rank} {name}: card expired {fmt_date(valid)}")
        else:
            ok.append(f"{rank} {name}" + (f" (valid until {fmt_date(valid)})" if valid else ""))
    if not ok and not bad:
        return "Not eligible: no insurance on file (self-pay)"
    if bad:
        return "Not eligible: " + "; ".join(bad) + (" · OK: " + "; ".join(ok) if ok else "")
    return "Eligible: " + "; ".join(ok)


class PatientContextState(rx.State):
    code: str = ""
    name: str = ""
    meta: str = ""  # "34 y · Female · DOB Jan 02, 1992"
    balance: str = ""
    allergies: list[dict[str, str]] = []  # {"text", "severity", "level": critical|other}
    has_critical_allergy: bool = False
    vitals_line: str = ""
    vitals_date: str = ""
    vitals_flag: str = ""
    medical_history: str = ""  # past conditions, surgeries, family history (Patient.medical_history)
    consults: list[dict[str, str]] = []  # consultation log, newest first: {"code","date","physician","diagnosis"} (last 8)
    consult_total: int = 0
    ins_name: str = ""  # insurance plan name + type; "" = self-pay
    ins_detail: str = ""  # "Member ID X · covers 80% · co-pay ₱200 · valid until ..."
    ins_flag: str = ""  # "" ok | "Expired" | "Inactive"
    ins2_name: str = ""  # secondary insurance (same shape as the primary)
    ins2_detail: str = ""
    ins2_flag: str = ""
    check_line: str = ""  # "Checked Nov 29, 2026: Eligible ..." (last Verify coverage run)
    check_ok: bool = True
    open: bool = False
    pinned: list[dict[str, str]] = []  # patients shown as chips in the top bar: {"code","name","alert","crit"} (max 5)

    @rx.var
    def has_patient(self) -> bool:
        return self.code != ""

    @rx.var
    def has_allergies(self) -> bool:
        return len(self.allergies) > 0

    @rx.var
    def new_links(self) -> list[dict[str, str]]:
        q = "?patient_code=" + self.code
        return [{"label": lb, "icon": ic, "href": route + q} for lb, ic, route in (
            ("Book appointment", "calendar-plus", "/appointments/new"), ("Record vitals", "activity", "/vitals/new"),
            ("New consultation", "notebook-pen", "/consultations/new"), ("Add allergy", "triangle-alert", "/allergies/new"),
            ("Medication order", "pill", "/medication-orders/new"), ("Add charge", "receipt", "/charges/new"),
            ("Record payment", "credit-card", "/payments/new"), ("File insurance claim", "file-check", "/claims/new"))]

    @rx.event
    def set_open(self, v: bool):
        self.open = v

    def _pin(self):
        entry = {"code": self.code, "name": self.name, "alert": "1" if self.allergies else "0",
                 "crit": "1" if self.has_critical_allergy else "0"}
        if any(p["code"] == self.code for p in self.pinned):
            self.pinned = [entry if p["code"] == self.code else p for p in self.pinned]
        else:
            self.pinned = [*self.pinned, entry][-5:]

    @rx.event
    def clear(self):
        """Done with the current patient: drop its chip and fall back to the most recently pinned other patient."""
        self.pinned = [p for p in self.pinned if p["code"] != self.code]
        self.open = False
        if self.pinned:
            self.refresh_patient(self.pinned[-1]["code"])
        else:
            self.code = ""

    @rx.event
    def unpin(self, code: str):
        """x on a chip: remove just that patient (the active one falls back to another pinned patient)."""
        if code == self.code:
            return PatientContextState.clear()
        self.pinned = [p for p in self.pinned if p["code"] != code]

    _viewed: dict[str, float] = {}  # backend-only: patient code -> when this session's view was last audited

    @rx.event
    async def open_patient(self, code: str):
        """Select `code` as the current patient and slide the drawer open. Opening a chart is a PHI access: audited (once per 10 min)."""
        if not code:
            return
        self.refresh_patient(code)
        self.open = bool(self.code)
        if not self.code:  # not found, or (doctors) not one of their own patients: the chart is simply not available to this user
            return rx.toast.error("That patient record is not available to you.")
        if self.code:
            import time
            if time.time() - self._viewed.get(code, 0) > 600:
                from ..models import AuditLog
                from .auth import AuthState
                auth = await self.get_state(AuthState)
                if auth.username:
                    with rx.session() as s:
                        s.add(AuditLog(timestamp=datetime.now(timezone.utc), username=auth.username, action="VIEW", entity="Patient",
                                       entity_code=code, detail="Opened patient chart"))
                        s.commit()
                    self._viewed = {**self._viewed, code: time.time()}

    @rx.event
    def refresh_patient(self, code: str = ""):
        from .clinical import _vitals_flag  # local import: clinical imports the CRUD engine
        code = code or self.code
        if not code:
            return
        with rx.session() as s:
            p = s.exec(select(Patient).where(Patient.code == code)).first()
            if not p:
                self.pinned = [x for x in self.pinned if x["code"] != code]
                self.code = ""
                return
            als = active_allergies(s, code)
            v = s.exec(select(Vitals).where(Vitals.patient_code == code).order_by(Vitals.date.desc(), Vitals.id.desc())).first()
            owed = patient_balance(s, code)
            cons = s.exec(select(Consultation).where(Consultation.patient_code == code)
                          .order_by(Consultation.date.desc(), Consultation.id.desc())).all()
            docs = physician_shorts(s)  # cached {code: "Dr. Lastname"}: no physician query on every chart open
            plan = s.exec(select(InsurancePlan).where(InsurancePlan.code == p.insurance_plan_code)).first() if p.insurance_plan_code else None
            plan2 = s.exec(select(InsurancePlan).where(InsurancePlan.code == p.insurance2_plan_code)).first() if p.insurance2_plan_code else None
        self.code, self.name = p.code, full_name(p.first_name, p.middle_name, p.last_name)
        self.meta = f"DOB {fmt_date(p.dob)} · {fmt_phone(p.phone) or 'No contact number'} · {age_from_dob(p.dob)} y · {p.gender}"
        self.balance = fmt_money(owed) if owed > 0 else ""
        self.medical_history = (p.medical_history or "").strip()
        self.ins_name, self.ins_detail, self.ins_flag = _plan_summary(plan, p.insurance_member_id, p.insurance_valid_until)
        self.ins2_name, self.ins2_detail, self.ins2_flag = _plan_summary(plan2, p.insurance2_member_id, p.insurance2_valid_until)
        self.check_line = (f"Checked {fmt_date(p.coverage_checked_on)}: {p.coverage_check_result}" if p.coverage_checked_on else "")
        self.check_ok = not p.coverage_check_result.startswith("Not eligible")
        self.consult_total = len(cons)
        self.consults = [{"code": c.code, "date": fmt_date(c.date), "diagnosis": (c.diagnosis or "").strip().split("\n")[0][:90] or "—",
                          "physician": docs.get(c.physician_code, c.physician_code)}
                         for c in cons[:8]]
        self.allergies = [{"text": f"{a.allergen}" + (f" - {a.reaction}" if a.reaction else ""), "severity": a.severity,
                           "level": "critical" if a.severity in ("Severe", "Life-threatening") else "other"} for a in als]
        self.has_critical_allergy = any(a["level"] == "critical" for a in self.allergies)
        if v:
            raw = v.model_dump()
            parts = []
            if v.systolic and v.diastolic:
                parts.append(f"BP {v.systolic}/{v.diastolic}")
            if v.pulse:
                parts.append(f"HR {v.pulse}")
            if v.temperature is not None:
                parts.append(f"{v.temperature} °C")
            if v.spo2:
                parts.append(f"SpO2 {v.spo2}%")
            b = bmi(v.weight_kg, v.height_cm)
            if b:
                parts.append(f"BMI {b} ({bmi_category(b)})")
            self.vitals_line, self.vitals_date = " · ".join(parts) or "No values", fmt_date(v.date)
            self.vitals_flag = _vitals_flag(raw)
        else:
            self.vitals_line, self.vitals_date, self.vitals_flag = "", "", ""
        self._pin()

    @rx.event
    async def verify_coverage(self):
        """Run the eligibility check, stamp it on the patient record and audit it."""
        from ..models import AuditLog
        from .auth import AuthState
        if not self.code:
            return
        who = (await self.get_state(AuthState)).full_name or "staff"
        with rx.session() as s:
            p = s.exec(select(Patient).where(Patient.code == self.code)).first()
            if not p:
                return
            result = check_eligibility(s, p)[:300]
            p.coverage_checked_on, p.coverage_check_result = date.today(), result
            s.add(p)
            s.add(AuditLog(timestamp=datetime.now(timezone.utc), username=who, action="VERIFY", entity="Patient", entity_code=self.code,
                           detail=f"Coverage check: {result}"[:1000]))
            s.commit()
        self.refresh_patient(self.code)
        return rx.toast.success("Coverage verified.") if result.startswith("Eligible") else rx.toast.warning(result)
