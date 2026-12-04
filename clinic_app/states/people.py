# Copyright (c) 2026 Frances Angelica V. Tomales. All rights reserved.
# This source code is for educational/portfolio use only.
# Commercial use is strictly prohibited without written permission.
"""Patients, Physicians, Pharmacies."""
import re
from datetime import date, datetime, timedelta, timezone
from typing import ClassVar

import reflex as rx
from sqlmodel import select

from decimal import Decimal

from ..documents import builder, gather_statement, render_statement
from ..lookups import active_allergies, label_to_code
from ..models import (Allergy, Appointment, AuditLog, Charge, Consultation, MedicationOrder, Patient, Payment, Pharmacy, Physician,
                      PhysicianException, Vitals)
from ..schedule import KINDS, TIME_OFF, WALKIN_CUTOFF, mins
from ..scope import booked_counts, current_scope
from ..spec import C, F, QA, ModuleCfg
from ..utils import (
    DAYS,
    fmt_date,
    age_from_dob,
    describe_vitals,
    fmt_money,
    fmt_time,
    full_name,
    has_permission,
    parse_date,
)
from .crud import CrudMixin

GENDERS = ["Female", "Male", "Other", "Prefer not to say"]


PAT_P = {"patient_code": "code"}
PATIENT_QA = [
    QA("Book appointment", "calendar-plus", "/appointments/new", PAT_P),
    QA("Record vitals", "activity", "/vitals/new", PAT_P),
    QA("Add allergy", "triangle-alert", "/allergies/new", PAT_P),
    QA("Record payment", "credit-card", "/payments/new", PAT_P),
]


class PatientState(CrudMixin, rx.State):
    CFG: ClassVar[ModuleCfg] = ModuleCfg(
        model=Patient, prefix="P", singular="Patient", plural="Patients", route="/patients", quick_actions=PATIENT_QA, icon="user",
        subtitle="View and manage all registered patients in the clinic system.", search_placeholder="Search by name, ID, phone...",
        filter_key="gender", filter_all="All Patients", filter_options=GENDERS[:2] + ["Other"],
        add_label="Add New Patient", helper_text="Please provide the patient's information below. The system will automatically generate a unique Patient ID.",
        id_hint="Patient ID will be generated automatically (e.g., P001, P002, ...).",
        search_keys=["code", "first_name", "middle_name", "last_name", "phone", "email"],
        fields=[F("first_name", "First Name", required=True, maxlen=50, title="name"),
                F("middle_name", "Middle Name", maxlen=50, title="name"),
                F("last_name", "Last Name", required=True, maxlen=50, full=True, title="name"),
                F("dob", "Date of Birth", "date", required=True),
                F("gender", "Gender", "select", required=True, options=GENDERS),
                F("phone", "Phone Number", "tel", required=True, placeholder="09XXXXXXXXX", maxlen=16),
                F("email", "Email", "email", maxlen=100),
                F("address", "Address", "textarea", required=True, full=True, placeholder="Enter complete address", title="address"),
                F("attending_physician_code", "Attending Physician", "ref", ref="physician", placeholder="Usual / primary physician (optional)"),
                F("insurance_plan_code", "Insurance Plan", "ref", ref="insurance", placeholder="Leave blank for self-pay"),
                F("insurance_member_id", "Insurance Member ID", maxlen=40, placeholder="Member / policy no. on the card"),
                F("insurance_valid_until", "Insurance Valid Until", "date"),
                F("insurance2_plan_code", "Secondary Insurance", "ref", ref="insurance", placeholder="Optional: billed after the primary"),
                F("insurance2_member_id", "Secondary Member ID", maxlen=40, placeholder="Member / policy no. on the card"),
                F("insurance2_valid_until", "Secondary Valid Until", "date"),
                F("medical_history", "Medical History", "textarea", full=True,
                  placeholder="Past conditions, surgeries, family history, current long-term medications")],
        cols=[C("code", "ID", "bold"), C("first_name", "First Name"), C("last_name", "Last Name"),
              C("gender", "Gender"), C("dob", "Date of Birth"), C("phone", "Phone Number", fmt="phone"),
              C("attending_physician_code_name", "Attending Physician", sort_key="attending_physician_code_name"),
              C("allergy_text", "Allergies", "allergy", sort_key="allergy_text"), C("balance_disp", "Balance", sort_key="balance_sort", align="right")])

    def _decorate(self, row, raw, ctx):
        items = ctx["allergies"].get(raw["code"], [])
        row["allergy_text"] = ", ".join(items) or "None recorded"
        # group by severity so the table can colour them differently (Severe = red, Moderate = amber, Mild = yellow)
        groups = {"severe": [], "moderate": [], "mild": []}
        for it in items:
            low = it.lower()
            groups["moderate" if "(moderate)" in low else "mild" if "(mild)" in low else "severe"].append(it)
        for k, v in groups.items():
            row["allergy_" + k] = ", ".join(v)
        owed = ctx["balance"].get(raw["code"], Decimal("0"))
        row["balance_disp"] = f"₱{owed:,.2f}" if owed > 0 else "—"
        row["balance_sort"] = f"{max(owed, Decimal('0')):012.2f}"
        dob_val = raw.get("dob")
        if isinstance(dob_val, str):
            dob_val = parse_date(dob_val)
        row["age"] = age_from_dob(dob_val)

    def _validate_extra(self, s, data, editing):
        errs = {}
        for k in ("first_name", "middle_name", "last_name"):
            if data[k] and not re.match(r"^[A-Za-zÀ-ÿ][A-Za-zÀ-ÿ .'\-]*$", data[k]):
                errs[k] = "Only letters, spaces, . ' - allowed"
        d = parse_date(data["dob"])
        if d and d > date.today():
            errs["dob"] = "Date of birth cannot be in the future"
        elif d and d.year < date.today().year - 130:
            errs["dob"] = "Date of birth is not realistic"
        if data.get("insurance_plan_code") and not data.get("insurance_member_id", "").strip():
            errs["insurance_member_id"] = "Enter the member ID shown on the insurance card"
        if data.get("insurance_member_id", "").strip() and not data.get("insurance_plan_code"):
            errs["insurance_plan_code"] = "Pick the insurance plan this member ID belongs to"
        if data.get("insurance2_plan_code") and not data.get("insurance2_member_id", "").strip():
            errs["insurance2_member_id"] = "Enter the member ID shown on the secondary insurance card"
        if data.get("insurance2_member_id", "").strip() and not data.get("insurance2_plan_code"):
            errs["insurance2_plan_code"] = "Pick the plan this member ID belongs to"
        if data.get("insurance2_plan_code") and not data.get("insurance_plan_code"):
            errs["insurance2_plan_code"] = "Add the primary insurance first"
        elif data.get("insurance2_plan_code") and data["insurance2_plan_code"] == data.get("insurance_plan_code"):
            errs["insurance2_plan_code"] = "Secondary must be a different plan from the primary"
        if not errs:
            dup = s.exec(select(Patient).where(Patient.first_name == data["first_name"], Patient.last_name == data["last_name"],
                                               Patient.dob == d)).first()
            if dup and dup.code != editing:
                errs["first_name"] = f"Possible duplicate: {dup.code} has the same name and birth date"
        return errs

    def _before_delete(self, s, obj):
        labels = {Appointment: "appointment", Consultation: "consultation", Payment: "payment", MedicationOrder: "medication order",
                  Charge: "charge", Vitals: "vitals record", Allergy: "allergy record"}
        n = [(lab, len(s.exec(select(m).where(m.patient_code == obj.code)).all())) for m, lab in labels.items()]
        used = [f"{c} {lab}(s)" for lab, c in n if c]
        return f"Cannot delete {obj.code}: patient still has " + ", ".join(used) + ". Remove those records first." if used else ""

    def _view_extra(self, s, code, ctx):
        owed = ctx["balance"].get(code, Decimal("0"))
        allergies = [f"{a.allergen} ({a.severity})" for a in active_allergies(s, code)]
        latest = s.exec(select(Vitals).where(Vitals.patient_code == code).order_by(Vitals.date.desc(), Vitals.id.desc())).first()
        return [{"label": "Active allergies", "value": ", ".join(allergies) or "None recorded"},
                {"label": "Outstanding balance", "value": f"₱{owed:,.2f}" if owed >= 0 else f"Credit ₱{-owed:,.2f}"},
                {"label": "Latest vitals" + (f" ({latest.date})" if latest else ""),
                 "value": describe_vitals(latest) if latest else "None recorded"}]

    @rx.event
    async def statement_pdf(self, code: str):
        return await self._deliver_pdf("payments.read", builder(gather_statement, render_statement), code,
                                       f"statement-{code}.pdf", "Statement of account")

    def _history(self, s, code, ctx):
        out = []
        for a in s.exec(select(Appointment).where(Appointment.patient_code == code)).all():
            out.append({"kind": "Appointment", "date": str(a.date), "text": f"{a.code} · {fmt_time(a.time)} · "
                        f"{ctx['short']['physician'].get(a.physician_code, '')} · {a.status}"})
        for c in s.exec(select(Consultation).where(Consultation.patient_code == code)).all():
            out.append({"kind": "Consultation", "date": str(c.date), "text": f"{c.code} · Dx: {c.diagnosis}"})
        for p in s.exec(select(Payment).where(Payment.patient_code == code)).all():
            out.append({"kind": "Payment", "date": str(p.date), "text": f"{p.code} · {fmt_money(p.amount)} · {p.method} · {p.status}"})
        for v in s.exec(select(Vitals).where(Vitals.patient_code == code)).all():
                out.append({"kind": "Vitals", "date": str(v.date), "text": f"{v.code} · {describe_vitals(v)}"})
        for c in s.exec(select(Charge).where(Charge.patient_code == code)).all():
            out.append({"kind": "Charge", "date": str(c.date), "text": f"{c.code} · {ctx['short']['service'].get(c.service_code, c.service_code)}"
                        f" ×{c.quantity} · ₱{Decimal(str(c.unit_price)) * c.quantity:,.2f}" + (" · VOIDED" if c.status == "Voided" else "")})
        for m in s.exec(select(MedicationOrder).where(MedicationOrder.patient_code == code)).all():
            out.append({"kind": "Medication", "date": str(m.date), "text": f"{m.code} · {m.medication} ×{m.quantity} · {m.status}"})
        out = sorted(out, key=lambda h: h["date"], reverse=True)[:25]
        return [{**h, "date": fmt_date(h["date"])} for h in out]


class PhysicianState(CrudMixin, rx.State):
    CFG: ClassVar[ModuleCfg] = ModuleCfg(
        model=Physician, prefix="DR", singular="Physician", plural="Physicians", route="/physicians", icon="stethoscope",
        cal_date="shift_date", cal_time="start_time", cal_time_disp="shift_hours", cal_label="name", cal_sub="specialization",
        cal_staff_key="code", cal_staff_label="name", cal_type_key="specialization", status_key="status", cal_clash=False,
        cal_book_route="/appointments/new", cal_date_param="date", cal_time_param="time", cal_staff_param="physician_code",
        cal_add_label="Add Appointment", cal_color_fixed=True, cal_type_label="Specialty",
        subtitle="Manage the physician directory, specializations and weekly availability.",
        search_placeholder="Search by name, specialization...", filter_key="status", filter_all="All Statuses",
        filter_options=["Active", "Inactive"], add_label="Register Physician",
        helper_text="Register a physician and set the days and hours they accept appointments. Scheduling is validated against this.",
        search_keys=["code", "first_name", "last_name", "specialization", "phone", "email"],
        fields=[F("first_name", "First Name", required=True, maxlen=50, title="name"), F("middle_name", "Middle Name", maxlen=50, title="name"),
                F("last_name", "Last Name", required=True, maxlen=50, title="name"),
                F("specialization", "Specialization", required=True, maxlen=60, placeholder="e.g. General Medicine"),
                F("phone", "Contact Number", "tel", required=True, placeholder="09XXXXXXXXX", maxlen=16),
                F("email", "Email", "email", maxlen=100),
                F("available_days", "Available Days", "days", required=True, full=True, default="Mon,Tue,Wed,Thu,Fri"),
                F("start_time", "Shift Start", "time", required=True, default="08:00"),
                F("end_time", "Shift End", "time", required=True, default="17:00"),
                F("walkin_cutoff", "Last Walk-in Time", "time", placeholder="Blank = until shift end"),
                F("status", "Status", "select", required=True, options=["Active", "Inactive"], default="Active")],
        cols=[C("code", "ID", "bold"), C("name", "Name", sort_key="last_name"), C("specialization", "Specialization"),
              C("phone", "Contact", fmt="phone"), C("schedule", "Schedule", sortable=False), C("walkin_disp", "Last walk-in", sortable=False),
              C("status", "Status", "badge")])

    def _decorate(self, row, raw, ctx):
        row["name"] = "Dr. " + full_name(raw["first_name"], raw["middle_name"], raw["last_name"])
        row["schedule"] = f"{raw['available_days'].replace(',', ', ')} · {fmt_time(raw['start_time'])}–{fmt_time(raw['end_time'])}"
        row["shift_hours"] = f"{fmt_time(raw['start_time'])}–{fmt_time(raw['end_time'])}"
        row["walkin_disp"] = fmt_time(raw["walkin_cutoff"]) if raw.get("walkin_cutoff") else "Shift end"

    def _validate_extra(self, s, data, editing):
        errs = {}
        if data["start_time"] and data["end_time"] and data["end_time"] <= data["start_time"]:
            errs["end_time"] = "Shift end must be after shift start"
        wc = data.get("walkin_cutoff", "")
        if wc and not errs and not (data["start_time"] < wc <= data["end_time"]):
            errs["walkin_cutoff"] = f"Must fall within the shift ({fmt_time(data['start_time'])}–{fmt_time(data['end_time'])})"
        return errs

    def _before_delete(self, s, obj):
        n = len(s.exec(select(Appointment).where(Appointment.physician_code == obj.code)).all())
        n2 = len(s.exec(select(Consultation).where(Consultation.physician_code == obj.code)).all())
        n3 = len(s.exec(select(Patient).where(Patient.attending_physician_code == obj.code)).all())
        return (f"Cannot delete {obj.code}: linked to {n} appointment(s), {n2} consultation(s) and {n3} patient(s) as attending. "
                "Set the physician to Inactive instead.") if n or n2 or n3 else ""

    # ---------------------------------------------------------------- patient log (view dialog)
    def _seen(self, s, code):
        appts = [a for a in s.exec(select(Appointment).where(Appointment.physician_code == code)).all() if a.status in ("Seen", "Completed")]
        cons = s.exec(select(Consultation).where(Consultation.physician_code == code)).all()
        return appts, cons

    def _view_extra(self, s, code, ctx):
        appts, cons = self._seen(s, code)
        seen = {a.patient_code for a in appts} | {c.patient_code for c in cons}
        today = date.today().isoformat()
        upcoming = [a for a in s.exec(select(Appointment).where(Appointment.physician_code == code)).all()
                    if str(a.date) >= today and a.status in ("Pending Arrival", "In Lobby")]
        attending = len(s.exec(select(Patient).where(Patient.attending_physician_code == code)).all())
        return [{"label": "Patients seen (all time)", "value": str(len(seen))},
                {"label": "Visits completed / consultations", "value": f"{len(appts)} / {len(cons)}"},
                {"label": "Upcoming appointments", "value": str(len(upcoming))},
                {"label": "Patients under their care (attending)", "value": str(attending)}]

    def _history(self, s, code, ctx):
        """Log of patients this physician has seen: completed visits and consultations, newest first."""
        appts, cons = self._seen(s, code)
        pn = ctx["short"]["patient"]
        out = [{"kind": "Visit", "date": str(a.date), "text": f"{a.code} · {pn.get(a.patient_code, a.patient_code)} ({a.patient_code}) · "
                f"{fmt_time(a.time)} · {a.status}"} for a in appts]
        out += [{"kind": "Consultation", "date": str(c.date), "text": f"{c.code} · {pn.get(c.patient_code, c.patient_code)} "
                 f"({c.patient_code}) · Dx: {c.diagnosis}"} for c in cons]
        out = sorted(out, key=lambda h: h["date"], reverse=True)[:40]
        return [{**h, "date": fmt_date(h["date"])} for h in out]

    # ---------------------------------------------------------------- weekly schedule grid
    sched_week: str = ""  # ISO date of the Monday being shown
    sched_title: str = ""
    sched_head: list[dict[str, str]] = []
    sched_rows: list[dict] = []

    def _build_cal_map(self, rows: list[dict]):
        """The Physicians calendar is the same component as Appointments; its entries are shifts (one block per working day)."""
        today = date.today()
        m: dict[str, list[dict[str, str]]] = {}
        for r in rows:
            if r.get("status") != "Active":
                continue
            days = set(r["available_days"].split(","))
            try:
                a = sum(int(x) * k for x, k in zip(r["start_time"].split(":")[:2], (60, 1)))
                b = sum(int(x) * k for x, k in zip(r["end_time"].split(":")[:2], (60, 1)))
            except ValueError:
                continue
            for i in range(-150, 300):
                d = today + timedelta(days=i)
                if d.strftime("%a") in days:
                    m.setdefault(d.isoformat(), []).append({
                        **r, "raw": r["start_time"], "dur": str(max(30, b - a)), "time": r["shift_hours"], "label": r["name"],
                        "sub": r["specialization"], "status": r["status"], "patient_code": ""})
        for items in m.values():
            items.sort(key=lambda i: (i["raw"], i["code"]))
        self._cal_map = {d: tuple(v) for d, v in m.items()}

    def _after_reload(self):
        pass

    def _build_sched(self):
        if not self.sched_week:
            t = date.today()
            self.sched_week = (t - timedelta(days=t.weekday())).isoformat()
        mon = date.fromisoformat(self.sched_week)
        days = [mon + timedelta(days=i) for i in range(7)]
        self.sched_title = f"{days[0].strftime('%b %d')} – {days[6].strftime('%b %d, %Y')}"
        self.sched_head = [{"label": d.strftime("%a"), "num": d.strftime("%b %d"), "iso": d.isoformat(), "today": "1" if d == date.today() else ""} for d in days]
        with rx.session() as s:
            booked = booked_counts(s, days[0], days[6])  # clinic-wide counts (a doctor's ORM scope would hide colleagues' bookings)
        me = current_scope()  # a doctor sees "Booked" / "Free" for colleagues (no counts, nobody's patients), exact counts for themselves
        rows = []
        for r in sorted(self._all, key=lambda r: r["code"]):
            on = set(r["available_days"].split(","))
            cells = []
            others = me is not None and r["code"] != me.physician_code
            for d in days:
                n = booked.get((r["code"], d.isoformat()), 0)
                works = d.strftime("%a") in on and r["status"] == "Active"
                cells.append({"off": "" if works else "1", "iso": d.isoformat(), "phys": r["code"], "works": "1" if works else "",
                              "hours": f"{fmt_time(r['start_time'])}–{fmt_time(r['end_time'])}" if works else ("Inactive" if r["status"] != "Active" else "Off"),
                              "booked": ((f"{n} booked" if n and not others else "Booked" if n else "Free") if works
                                         else (f"{n} booked (off day!)" if n and not others else "Booked" if n else "")),
                              "busy": "1" if n else "", "clash": "1" if (n and not works) else ""})
            rows.append({"code": r["code"], "name": r["name"], "spec": r["specialization"], "cells": cells})
        self.sched_rows = rows

    @rx.event
    def sched_step(self, weeks: int):
        self._build_sched()
        self.sched_week = (date.fromisoformat(self.sched_week) + timedelta(weeks=weeks)).isoformat()
        self._build_sched()

    @rx.event
    def sched_today(self):
        self.sched_week = ""
        self._build_sched()


def _my_physician(s, fullname: str) -> str:
    """Code of the doctor profile that belongs to this login (first AND last name appear in the user's full name), '' if none."""
    low = (fullname or "").lower()
    for d in s.exec(select(Physician)).all():
        if d.first_name.lower() in low and d.last_name.lower() in low:
            return d.code
    return ""


class ExceptionState(CrudMixin, rx.State):
    """Per-date overrides of a doctor's normal schedule: time off, and a different last-walk-in time.
    Doctors set their own; admins can set them for any doctor. The doctor's standing walk-in cutoff is set from the header button."""
    CFG: ClassVar[ModuleCfg] = ModuleCfg(
        model=PhysicianException, prefix="EX", singular="Schedule Exception", plural="Schedule Exceptions", route="/schedule-exceptions",
        icon="calendar-x", subtitle="Time off and walk-in cutoff changes for a specific date, on top of each doctor's normal schedule.",
        search_placeholder="Search by doctor, type, note...", filter_key="kind", filter_all="All Types", filter_options=KINDS,
        default_sort="date", default_desc=True, add_label="Add Exception",
        helper_text="Time off: pick the date, start time, duration (minutes) and how many days it repeats - those hours can't be booked. "
                    "Walk-in cutoff: pick the date and the last time walk-ins are taken that day (Duration is ignored). "
                    "Doctors can set their own; an admin can set them for any doctor.",
        search_keys=["code", "physician_code_name", "kind", "date", "note"],
        fields=[F("physician_code", "Doctor", "ref", required=True, ref="physician"),
                F("kind", "Type", "select", required=True, options=KINDS, default=TIME_OFF),
                F("date", "Start Date", "date", required=True),
                F("time", "Time", "time", required=True, placeholder="Time off: starts at / Cutoff: last walk-in"),
                F("duration", "Duration (minutes, time off only)", "number", dtype="int", min=0, max=1440, default="60"),
                F("days", "Number of Days", "number", required=True, dtype="int", min=1, max=60, default="1"),
                F("note", "Note", "textarea", full=True, maxlen=300, placeholder="Optional - e.g. conference, half-day leave")],
        cols=[C("code", "ID", "bold"), C("physician_code_name", "Doctor"), C("kind", "Type", "badge"), C("date", "Date"),
              C("when", "Time", sortable=False), C("days", "Days"), C("note", "Note", sortable=False)])

    def _decorate(self, row, raw, ctx):
        t = raw.get("time", "")
        if raw.get("kind") == WALKIN_CUTOFF:
            row["when"] = "Last walk-in " + fmt_time(t)
        else:
            a, dur = mins(t), int(raw.get("duration") or 0)
            row["when"] = (fmt_time(t) + "–" + fmt_time(f"{(a + dur) // 60 % 24:02d}:{(a + dur) % 60:02d}") + (" (+1 day)" if a is not None and a + dur >= 1440 else "")
                           if a is not None else fmt_time(t))

    def _owner_error(self, s, physician_code: str) -> str:
        """Doctors may only change their own schedule; admins (and other roles with write access) may change anyone's."""
        if self._actor_role != "doctor":
            return ""
        mine = _my_physician(s, self._actor_fullname)
        if not mine:
            return "Your login isn't matched to a doctor profile - ask an admin to set this for you."
        if physician_code != mine:
            return "You can only change your own schedule - ask an admin to set it for another doctor."
        return ""

    def _validate_extra(self, s, data, editing):
        errs = {}
        err = self._owner_error(s, data["physician_code"])
        if err:
            errs["physician_code"] = err
        if data["kind"] == TIME_OFF and int(data.get("duration") or 0) < 15:
            errs["duration"] = "Time off needs a duration of at least 15 minutes"
        return errs

    def _before_delete(self, s, obj):
        return self._owner_error(s, obj.physician_code)

    # ---- standing walk-in cutoff (Physician.walkin_cutoff) from a small dialog --------------------------------
    wc_open: bool = False
    wc_opts: list[str] = []
    wc_doc: str = ""
    wc_time: str = ""

    def _wc_load(self, label: str):
        code = label_to_code(label)
        with rx.session() as s:
            d = s.exec(select(Physician).where(Physician.code == code)).first()
        self.wc_time = (d.walkin_cutoff if d else "") or ""

    @rx.event
    async def open_wc(self):
        if not await self._actor() or not await self._check_permission("schedule_exceptions.write"):
            return rx.toast.error("You do not have permission to change walk-in cutoffs.")
        from ..lookups import build_ctx
        with rx.session() as s:
            labels = build_ctx(s)["labels"]["physician"]
            mine = _my_physician(s, self._actor_fullname) if self._actor_role == "doctor" else ""
        if self._actor_role == "doctor" and not mine:
            return rx.toast.error("Your login isn't matched to a doctor profile - ask an admin to set your cutoff.")
        self.wc_opts = [lb for c, lb in labels.items() if not mine or c == mine]
        self.wc_doc = self.wc_opts[0] if self.wc_opts else ""
        self._wc_load(self.wc_doc)
        self.wc_open = True

    @rx.event
    def set_wc_open(self, v: bool):
        self.wc_open = v

    @rx.event
    def set_wc_doc(self, v: str):
        self.wc_doc = v
        self._wc_load(v)

    @rx.event
    def set_wc_time(self, v: str):
        self.wc_time = v

    @rx.event
    async def save_wc(self):
        actor = await self._actor()
        if not actor or not await self._check_permission("schedule_exceptions.write"):
            return rx.toast.error("You do not have permission to change walk-in cutoffs.")
        code, t = label_to_code(self.wc_doc), (self.wc_time or "").strip()
        with rx.session() as s:
            err = self._owner_error(s, code)
            d = s.exec(select(Physician).where(Physician.code == code)).first()
            if err or not d:
                return rx.toast.error(err or "Pick a doctor.")
            if t and not (d.start_time < t <= d.end_time):
                return rx.toast.error(f"Cutoff must fall within the shift ({fmt_time(d.start_time)}–{fmt_time(d.end_time)}).")
            old, d.walkin_cutoff = d.walkin_cutoff or "", t
            s.add(d)
            s.add(AuditLog(timestamp=datetime.now(timezone.utc), username=actor, action="UPDATE", entity="Physician", entity_code=code,
                           detail=f"Last walk-in: {old or 'shift end'} → {t or 'shift end'}"))
            s.commit()
        self.wc_open = False
        return rx.toast.success(f"{code}: walk-ins accepted until {fmt_time(t) if t else 'the end of the shift'}.")


class PharmacyState(CrudMixin, rx.State):
    CFG: ClassVar[ModuleCfg] = ModuleCfg(
        model=Pharmacy, prefix="PHM", singular="Pharmacy", plural="Pharmacies", route="/pharmacies", quick_actions=[QA("Order from this pharmacy", "package-plus", "/medication-orders/new", {"pharmacy_code": "code"})], icon="briefcase-medical",
        subtitle="Manage partner pharmacies that fulfil medication orders.", search_placeholder="Search pharmacy or contact person...",
        add_label="Add Pharmacy", search_keys=["code", "name", "contact_person", "address", "phone"],
        fields=[F("name", "Pharmacy Name", required=True, maxlen=80, full=True),
                F("contact_person", "Contact Person", required=True, maxlen=80, title="name"),
                F("phone", "Phone Number", "tel", placeholder="09XXXXXXXXX", maxlen=16),
                F("address", "Address", "textarea", required=True, full=True, title="address")],
        cols=[C("code", "ID", "bold"), C("name", "Pharmacy Name"), C("contact_person", "Contact Person"),
              C("phone", "Phone", fmt="phone"), C("address", "Address")])

    def _validate_extra(self, s, data, editing):
        dup = s.exec(select(Pharmacy).where(Pharmacy.name == data["name"])).first()
        return {"name": f"A pharmacy named '{data['name']}' already exists ({dup.code})"} if dup and dup.code != editing else {}

    def _before_delete(self, s, obj):
        n = len(s.exec(select(MedicationOrder).where(MedicationOrder.pharmacy_code == obj.code)).all())
        return f"Cannot delete {obj.code}: {n} medication order(s) are assigned to this pharmacy." if n else ""
