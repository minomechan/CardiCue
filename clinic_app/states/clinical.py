# Copyright (c) 2026 Frances Angelica V. Tomales. All rights reserved.
# This source code is for educational/portfolio use only.
# Commercial use is strictly prohibited without written permission.
"""Appointments and Consultations."""
import dataclasses
from datetime import date, timedelta
from typing import ClassVar

import reflex as rx
from sqlmodel import select

from decimal import Decimal

from ..documents import builder, gather_medcert, gather_prescription, render_medcert, render_prescription
from ..scope import patient_booked_at
from ..lookups import label_to_code
from ..models import (Allergy, Appointment, AuditLog, Charge, Consultation, MedicationOrder, Patient, Payment,
                      Physician, Service, Vitals)
from ..schedule import blocks_hour, cutoff as walkin_cutoff, hhmm, load_exceptions, mins, time_off
from ..spec import C, F, QA, ModuleCfg
from ..utils import bmi, bmi_category, describe_vitals, fmt_money, fmt_time, has_permission, now_time_str, parse_date, today_str
from datetime import datetime, timezone

from .crud import CrudMixin, next_code

APPT_STATUSES = ["Pending Arrival", "In Lobby", "In Room", "Seen", "No Show", "Cancelled"]
VISIT_TYPES = ["Consultation", "Follow-up", "Walk-in", "Physical Examination", "Procedure"]
ACTIVE = ("Cancelled", "No Show")
ALLERGY_CATEGORIES = ["Drug", "Food", "Environmental", "Latex", "Other"]
ALLERGY_SEVERITIES = ["Mild", "Moderate", "Severe", "Life-threatening"]


def sync_consultation_pipeline(s, appt, actor: str = "system") -> None:
    """Appointment -> consultation pipeline (call after an appointment's status changed; caller commits).

    * In Room            -> open a blank *Draft* consultation for the visit (if none exists), vitals pre-filled, ready for the doctor.
    * Cancelled / No Show -> discard that visit's Draft if the doctor never wrote anything in it.
    The other direction (consultation saved -> appointment Seen) lives in ConsultationState._after_save."""
    cons = s.exec(select(Consultation).where(Consultation.appointment_code == appt.code)).first()
    if appt.status == "In Room" and cons is None:
        cfg = ConsultationState.CFG
        v = s.exec(select(Vitals).where(Vitals.appointment_code == appt.code)).first()
        code = next_code(s, Consultation, cfg.prefix, cfg.width)
        s.add(Consultation(code=code, patient_code=appt.patient_code, appointment_code=appt.code, physician_code=appt.physician_code,
                           date=min(appt.date, date.today()), time=now_time_str(), template="Free text", symptoms="", diagnosis="", treatment_notes="",
                           objective=("Vitals: " + describe_vitals(v)) if v else "", status="Draft",
                           created_at=datetime.now(timezone.utc)))
        s.add(AuditLog(timestamp=datetime.now(timezone.utc), username=actor, action="CREATE", entity="Consultation", entity_code=code,
                       detail=f"Draft opened automatically: {appt.code} is In Room"))
    elif appt.status in ACTIVE and cons is not None and cons.status == "Draft" \
            and not any((getattr(cons, k) or "").strip() for k in ("symptoms", "diagnosis", "treatment_notes")):
        s.add(AuditLog(timestamp=datetime.now(timezone.utc), username=actor, action="DELETE", entity="Consultation", entity_code=cons.code,
                       detail=f"Empty draft discarded: {appt.code} is {appt.status}"))
        s.delete(cons)


FORM_ROW_PX = 60  # height of one hour row on the form's Day / Week board


@dataclasses.dataclass
class FormChip:
    code: str = ""
    name: str = ""
    bar: str = ""
    left: int = 0  # places still open in that hour


@dataclasses.dataclass
class FormCell:
    iso: str = ""
    hhmm: str = ""
    off: bool = True  # none of the visible doctors works this hour
    past: bool = False
    mine: bool = False  # the form's current date + hour
    open: int = 0  # places still open in that hour, all visible doctors together
    docs: int = 0  # how many visible doctors still have a place
    tip: str = ""  # hover text: who is free
    chips: list[FormChip] = dataclasses.field(default_factory=list)


@dataclasses.dataclass
class ColCell:
    """One doctor's hour on the Day board (one column per doctor)."""
    iso: str = ""
    hhmm: str = ""
    left: int = 0
    off: bool = True  # doctor is not on shift this hour
    past: bool = False
    mine: bool = False  # this doctor + hour is what the form currently holds
    tag: str = ""  # why the doctor is unavailable inside their shift ("Time off")


@dataclasses.dataclass
class DocCol:
    code: str = ""
    name: str = ""
    spec: str = ""
    bar: str = ""
    cutoff: str = ""  # "Walk-ins until 3:00 PM" for the shown day
    cells: list[ColCell] = dataclasses.field(default_factory=list)


@dataclasses.dataclass
class FormDay:
    iso: str = ""
    dow: str = ""
    num: str = ""
    today: bool = False
    now_top: str = ""
    cells: list[FormCell] = dataclasses.field(default_factory=list)


APPT_QA = [
    QA("Start consultation", "notebook-pen", "/consultations/new",
       {"patient_code": "patient_code", "appointment_code": "code", "physician_code": "physician_code"}),
    QA("Record vitals", "activity", "/vitals/new", {"patient_code": "patient_code", "appointment_code": "code"}),
]  # billing / claims belong to the consultation (the care actually given), not the booking

CONSULT_QA = [
    QA("Order medication", "pill", "/medication-orders/new",
       {"patient_code": "patient_code", "physician_code": "physician_code", "consultation_code": "code"}),
    QA("Add charge", "receipt", "/charges/new", {"patient_code": "patient_code", "appointment_code": "appointment_code"}),
    QA("Record payment", "credit-card", "/payments/new", {"patient_code": "patient_code", "appointment_code": "appointment_code"}),
    QA("File insurance claim", "file-check", "/claims/new", {"patient_code": "patient_code", "appointment_code": "appointment_code"}),
]


def _decorate_appt(row, raw, ctx):
    """Visit type + tooltip for the clickable 'Visit' column that links a record back to its appointment."""
    info = ctx["info"]["appointment"].get(raw.get("appointment_code") or "")
    code = raw.get("appointment_code") or ""
    row["appt_label"] = (info["visit_type"] if info else "") or code or "—"
    row["appt_tip"] = (f"{code} · {info['date']} {info.get('time', '')}".strip() if info else code) or "No appointment linked"


class AppointmentState(CrudMixin, rx.State):
    CFG: ClassVar[ModuleCfg] = ModuleCfg(
        model=Appointment, prefix="A", singular="Appointment", plural="Appointments", route="/appointments", icon="calendar-days", quick_actions=APPT_QA, status_key="status",
        cal_date="date", cal_time="time", cal_time_disp="time_disp", cal_label="patient_code_name", cal_sub="physician_short",
        cal_wave=4, cal_meta_key="patient_dob_line", cal_hour_px=120, cal_duration=30, cal_staff_key="physician_code", cal_staff_label="physician_short", cal_type_key="visit_type", cal_color_fixed=True, cal_desc_key="visit_type", cal_type_label="Visit type",
        subtitle="Schedule visits, assign physicians and track appointment status.",
        search_placeholder="Search by patient, physician, ID...", filter_key="status", filter_all="All Statuses",
        filter_options=APPT_STATUSES, default_sort="date", default_desc=True, add_label="Schedule Appointment",
        helper_text="Pick a patient and physician, then a date and time. Each physician takes up to 4 patients per hour (wave scheduling); the system blocks full hours and times outside the physician's shift. Flow: Pending Arrival > In Lobby > In Room (a blank draft consultation opens automatically) > Seen (once the consultation is saved).",
        search_keys=["code", "patient_code_name", "physician_short", "reason", "date", "status"],
        fields=[F("patient_code", "Patient", "ref", required=True, ref="patient"),
                F("physician_code", "Physician", "ref", required=True, ref="physician"),
                F("date", "Appointment Date", "date", required=True),
                F("time", "Appointment Time", "time", required=True),
                F("visit_type", "Visit Type", "select", required=True, options=VISIT_TYPES, default="Consultation"),
                F("status", "Status", "select", required=True, options=APPT_STATUSES, default="Pending Arrival"),
                F("reason", "Reason for Visit", "textarea", required=False, full=True, maxlen=300)],
        cols=[C("code", "ID", "bold"), C("patient_code_name", "Patient"), C("date", "Date"),
              C("time_disp", "Time", sort_key="time"), C("physician_short", "Physician"), C("visit_type", "Type"),
              C("status", "Status", "badge"), C("balance_disp", "Balance Due", sort_key="balance_sort", align="right")])

    def _decorate(self, row, raw, ctx):
        row["physician_short"] = ctx["short"]["physician"].get(raw["physician_code"], raw["physician_code"])
        pi = ctx["info"]["patient"].get(raw["patient_code"], {})
        row["patient_dob_line"] = ("DOB " + pi["dob"]) if pi.get("dob") else "DOB n/a"
        try:  # quick "when" filter next to the search box
            age = (date.today() - date.fromisoformat(row.get("date", ""))).days
            row["period"] = "Today" if age <= 0 else "Last 7 days" if age <= 7 else "Last 30 days" if age <= 30 else "Older"
        except ValueError:
            row["period"] = "Older"
        owed = ctx["balance"].get(raw["patient_code"], Decimal("0"))  # shown at check-in so the front desk can collect
        row["balance_disp"] = fmt_money(owed) if owed > 0 else "—"
        row["balance_sort"] = f"{max(owed, Decimal('0')):012.2f}"

    # ------------------------------------------------------------------ booking calendar (appointment form) --
    # The form embeds a Day / Week / Month calendar. Wave scheduling: every doctor takes up to CFG.cal_wave patients in the SAME hour
    # (all booked at the top of the hour), so the Day / Week board shows each doctor's remaining places per hour, not 30-minute slots.
    cal_form: bool = False  # True while the appointment form is open (reset when the list loads)
    cal_exc: list[dict[str, str]] = []  # doctors' time off / walk-in cutoff exceptions (see schedule.py)
    cal_msg: str = ""  # inline feedback for the last click on the board
    cal_msg_bad: bool = False
    _cal_inactive: list[str] = []  # inactive physicians: never offered, their bookings stay hidden

    def _after_reload(self) -> None:
        self.cal_form = False

    def _on_form_loaded(self) -> None:
        self.cal_form = True
        self.cal_msg, self.cal_msg_bad = "", False
        with rx.session() as s:
            docs = s.exec(select(Physician).order_by(Physician.code)).all()
            rows = self._load_rows(s, self._ctx)  # unfiltered AND cached (per clinic/day, dropped on any write): was ~1 s per open with 7k bookings
            self.cal_exc = load_exceptions(s)
        self._build_cal_map(rows)
        booked = {r.get("physician_code", "") for r in rows}
        order = sorted((d for d in docs if d.status == "Active"), key=lambda d: (d.code not in booked, d.code))
        shorts = self._ctx["short"]["physician"]
        self.cal_shifts = {d.code: {"days": d.available_days, "start": d.start_time, "end": d.end_time,
                                    "spec": d.specialization, "cutoff": d.walkin_cutoff or "",
                                    "active": "1" if d.status == "Active" else "0"} for d in docs}
        self.cal_staff_all = [{"code": d.code, "name": shorts.get(d.code, f"Dr. {d.first_name} {d.last_name}"),
                               "spec": d.specialization, "bar": f"var(--cc-ev{i % 8 + 1}-bar)"} for i, d in enumerate(order)]
        # colours follow the Appointments calendar: doctors with bookings first (by code), the rest after
        self._cal_inactive = [d.code for d in docs if d.status != "Active"]
        self.cal_types_all = []
        self.cal_color_by = "Staff"
        d0 = parse_date(self.form.get("date", ""))
        t = d0 or date.today()
        self.cal_year, self.cal_month, self.cal_day = t.year, t.month, t.isoformat()
        self._sync_cal_staff()

    def _sync_cal_staff(self) -> None:
        """Show only the form's physician on the calendar (or everyone when none is chosen)."""
        code = label_to_code(self.form.get("physician_code", ""))
        known = {p["code"] for p in self.cal_staff_all}
        keep = {code} if code in known else known  # an unknown / inactive code must never blank the whole calendar
        self.cal_hide_staff = [p["code"] for p in self.cal_staff_all if p["code"] not in keep] + list(self._cal_inactive)

    def _on_field_change(self, key: str, value: str) -> None:
        if not self.cal_form:
            return
        if key == "physician_code":
            self._sync_cal_staff()
        elif key == "patient_code":  # picking a patient can default the physician: make sure that doctor is visible
            code = label_to_code(self.form.get("physician_code", ""))
            if code and code in self.cal_hide_staff:
                self._sync_cal_staff()
        elif key == "date":
            d = parse_date(value)
            if d:
                self.cal_day, self.cal_year, self.cal_month = d.isoformat(), d.year, d.month

    def _visible_docs(self) -> list[dict[str, str]]:
        return [p for p in self.cal_staff_all if p["code"] not in self.cal_hide_staff]

    def _doc_hours(self, code: str, d: date, raw: bool = False) -> dict[str, str]:
        """{hour 'HH': start time 'HH:MM'} for every hour a physician works on that date (empty when off / inactive).
        Hours touched by the doctor's time off are left out (raw=True keeps them, to tell 'time off' from 'not on shift')."""
        sh = self.cal_shifts.get(code)
        if not sh or sh.get("active") != "1" or d.strftime("%a") not in sh["days"].split(","):
            return {}
        try:
            a = int(sh["start"][:2]) * 60 + int(sh["start"][3:5])
            b = int(sh["end"][:2]) * 60 + int(sh["end"][3:5])
        except ValueError:
            return {}
        blocks = [] if raw else time_off(self.cal_exc, code, d)
        out, h = {}, a // 60
        while h * 60 < b:
            m = max(a, h * 60)
            if not blocks_hour(blocks, h):
                out[f"{h:02d}"] = f"{m // 60:02d}:{m % 60:02d}"
            h += 1
        return out

    def _in_hour(self, code: str, iso: str, hour: str) -> int:
        """Patients already booked with this physician in that hour (cancelled / no-show don't count; the record being edited doesn't count)."""
        return sum(1 for a in self._cal_map.get(iso, ()) if a.get("physician_code") == code and a.get("raw", "")[:2] == hour
                   and a.get("status") not in ACTIVE and a.get("code") != self.editing_code)

    def _left(self, code: str, iso: str, hour: str) -> int:
        return max(0, self.CFG.cal_wave - self._in_hour(code, iso, hour))

    def _free_docs(self, d: date, hour: str) -> list[str]:
        """Visible physicians who work that hour and still have a place in it."""
        iso = d.isoformat()
        return [p["code"] for p in self._visible_docs() if hour in self._doc_hours(p["code"], d) and self._left(p["code"], iso, hour) > 0]

    def _cell_free(self, d: date) -> int:
        """Month grid badge: open places on that day across the visible doctors (-1 = nobody works / past day)."""
        if not self.cal_form or d < date.today():
            return -1
        iso, now = d.isoformat(), datetime.now()
        works, free = False, 0
        for p in self._visible_docs():
            hours = self._doc_hours(p["code"], d)
            if not hours:
                continue
            works = True
            free += sum(self._left(p["code"], iso, h) for h in hours if not (d == now.date() and int(h) < now.hour))
        return free if works else -1

    @rx.var
    def form_cols(self) -> list[DocCol]:
        """Day board: one column per visible doctor, one cell per hour (like a multi-provider day view)."""
        if not self.cal_form or not self.cal_day or self.cal_view != "Day":
            return []
        cfg = self.CFG
        d = date.fromisoformat(self.cal_day)
        iso, now = d.isoformat(), datetime.now()
        sel_d, sel_t = parse_date(self.form.get("date", "")), (self.form.get("time", "") or "")[:2]
        cur = label_to_code(self.form.get("physician_code", ""))
        out = []
        for p in self._visible_docs():
            hours, shift = self._doc_hours(p["code"], d), self._doc_hours(p["code"], d, raw=True)
            cells = []
            for h in range(cfg.cal_start_hour, cfg.cal_end_hour):
                hh = f"{h:02d}"
                on = hh in hours
                past = d < now.date() or (d == now.date() and h < now.hour)
                cells.append(ColCell(iso=iso, hhmm=f"{hh}:00", left=self._left(p["code"], iso, hh) if on else 0, off=not on, past=past,
                                     mine=on and sel_d == d and sel_t == hh and cur == p["code"], tag="Time off" if (hh in shift and not on) else ""))
            co = walkin_cutoff(self.cal_exc, p["code"], d, self.cal_shifts.get(p["code"], {}).get("cutoff", "")) if shift else ""
            out.append(DocCol(code=p["code"], name=p["name"], spec=p.get("spec", ""), bar=p["bar"],
                              cutoff=("Walk-ins until " + fmt_time(co)) if co else "", cells=cells))
        return out

    @rx.var
    def form_days(self) -> list[FormDay]:
        """Day / Week board for the form: one cell per hour, listing each visible doctor's remaining places in it."""
        if not self.cal_form or not self.cal_day:
            return []
        cfg = self.CFG
        d0 = date.fromisoformat(self.cal_day)
        days = [d0] if self.cal_view == "Day" else [d0 - timedelta(days=(d0.weekday() + 1) % 7) + timedelta(days=i) for i in range(7)]
        docs = self._visible_docs()
        sel_d, sel_t = parse_date(self.form.get("date", "")), (self.form.get("time", "") or "")[:2]
        now, out = datetime.now(), []
        for d in days:
            iso, cells = d.isoformat(), []
            hours = {p["code"]: self._doc_hours(p["code"], d) for p in docs}
            for h in range(cfg.cal_start_hour, cfg.cal_end_hour):
                hh = f"{h:02d}"
                chips = [FormChip(code=p["code"], name=p["name"].replace("Dr. ", ""), bar=p["bar"], left=self._left(p["code"], iso, hh))
                         for p in docs if hh in hours[p["code"]]]
                past = d < now.date() or (d == now.date() and h < now.hour)
                free = [c for c in chips if c.left > 0]
                cells.append(FormCell(iso=iso, hhmm=f"{hh}:00", off=not chips, past=past, mine=sel_d == d and sel_t == hh, chips=chips,
                                      open=sum(c.left for c in chips), docs=len(free),
                                      tip=(", ".join(f"Dr. {c.name} ({c.left} left)" for c in free) or "Everyone is full") if chips else "Nobody on shift"))
            mins = now.hour * 60 + now.minute
            lo, hi = cfg.cal_start_hour * 60, cfg.cal_end_hour * 60
            out.append(FormDay(iso=iso, dow=d.strftime("%a").upper(), num=str(d.day), today=d == now.date(), cells=cells,
                               now_top=f"{(mins - lo) / 60 * FORM_ROW_PX:.1f}px" if d == now.date() and lo <= mins <= hi else ""))
        return out

    @rx.var
    def cal_specs(self) -> list[dict[str, str]]:
        """Types of practitioner (specialization) for the filter: ticked while any doctor of that kind is visible."""
        out: dict[str, bool] = {}
        for p in self.cal_staff_all:
            out[p.get("spec", "")] = out.get(p.get("spec", ""), False) or p["code"] not in self.cal_hide_staff
        return [{"name": n, "on": "1" if on else "0"} for n, on in sorted(out.items()) if n]

    @rx.var
    def cal_all_shown(self) -> bool:
        return not any(p["code"] in self.cal_hide_staff for p in self.cal_staff_all)

    @rx.var
    def sel_summary(self) -> str:
        d, t = parse_date(self.form.get("date", "")), self.form.get("time", "")
        doc = (self.form.get("physician_code") or "").split(" - ", 1)[-1].strip()
        if not d and not t:
            return "Nothing picked yet - click a doctor's open hour on the calendar."
        bits = [d.strftime("%a, %b %d") if d else "pick a date", fmt_time(t) if t else "pick a time"]
        return "Selected: " + " · ".join(bits + ([doc] if doc else []))

    @rx.event
    def cal_toggle_spec(self, name: str):
        """Show / hide every doctor of one specialization."""
        codes = [p["code"] for p in self.cal_staff_all if p.get("spec", "") == name]
        if all(c in self.cal_hide_staff for c in codes):
            self.cal_hide_staff = [c for c in self.cal_hide_staff if c not in codes]
        else:
            self.cal_hide_staff = list({*self.cal_hide_staff, *codes})

    @rx.event
    def cal_show_all(self):
        self.cal_hide_staff = list(self._cal_inactive)

    def _say(self, text: str, bad: bool = False) -> None:
        self.cal_msg, self.cal_msg_bad = text, bad

    @rx.event
    def cal_slot(self, iso: str, hhmm: str, code: str = ""):
        """Click on an hour of the board. A doctor's chip picks that doctor; the empty part of the cell picks any free visible doctor."""
        d = parse_date(iso)
        if not d:
            return
        hour, cap = hhmm[:2], self.CFG.cal_wave
        when = f"{fmt_time(hhmm)} on {d.strftime('%a, %b %d')}"
        if d < date.today():
            return self._say("That day has already passed - pick today or a later date.", True)
        free = self._free_docs(d, hour)
        if not self._visible_docs():
            return self._say("Tick at least one doctor above first.", True)
        if not free:
            return self._say(f"Everyone shown is full or off shift at {when} (each doctor takes {cap} patients per hour).", True)
        cur = label_to_code(self.form.get("physician_code", ""))
        if code:
            if code not in free:
                name = next((p["name"] for p in self.cal_staff_all if p["code"] == code), code)
                return self._say(f"{name} is full or off shift at {when}. Pick another doctor or hour.", True)
            pick = code
        else:
            pick = cur if cur in free else free[0]
        lab = self._ctx["labels"]["physician"].get(pick, "")
        t = self._doc_hours(pick, d).get(hour, hhmm)
        self.form["date"], self.form["time"] = iso, t
        for k in ("date", "time"):
            self.errors.pop(k, None)
        if lab:
            self.form["physician_code"] = lab
            self.errors.pop("physician_code", None)
        n = len(free)
        self._say(f"{n} doctors are free at {when} - assigned {lab.split(' - ', 1)[-1]}. Click a doctor's own name in that hour to book someone else." if (n > 1 and not code and pick != cur) else "")

    @rx.event
    def cal_week_pick(self, iso: str, hhmm: str):
        """Week board cell: with one doctor shown it books them; with several it opens that day so a doctor's column can be chosen."""
        if len(self._visible_docs()) > 1 and not label_to_code(self.form.get("physician_code", "")):
            d = parse_date(iso)
            if d and d >= date.today():
                self.cal_day, self.cal_year, self.cal_month, self.cal_view = iso, d.year, d.month, "Day"
                self._say(f"Pick a doctor's {fmt_time(hhmm)} slot on {d.strftime('%a, %b %d')}.")
                return
        return self.cal_slot(iso, hhmm, "")

    @rx.event
    def cal_form_pick(self, iso: str):
        """Month view: click a day -> select it and use it as the appointment date (never a past day)."""
        d = parse_date(iso)
        if not d:
            return
        self.cal_day, self.cal_year, self.cal_month = iso, d.year, d.month
        if d >= date.today():
            self.form["date"] = iso
            self.errors.pop("date", None)

    def _validate_extra(self, s, data, editing):
        errs = {}
        d = parse_date(data["date"])
        if d and not editing and d < date.today():
            errs["date"] = "Cannot schedule a new appointment in the past"
        if editing:  # scheduling rules only matter when the slot itself moves, not when just the status/type changes
            cur = s.exec(select(Appointment).where(Appointment.code == editing)).first()
            if cur and cur.date == d and cur.time == data["time"] and cur.physician_code == data["physician_code"]:
                return errs
        doc = s.exec(select(Physician).where(Physician.code == data["physician_code"])).first()
        if doc and d and data["time"]:
            if doc.status != "Active":
                errs["physician_code"] = "This physician is inactive"
            elif d.strftime("%a") not in doc.available_days.split(","):
                errs["date"] = f"{doc.last_name} is not available on {d.strftime('%A')}s ({doc.available_days.replace(',', ', ')})"
            elif not (doc.start_time <= data["time"] < doc.end_time):
                errs["time"] = f"Outside shift hours ({fmt_time(doc.start_time)}–{fmt_time(doc.end_time)})"
            elif data["status"] not in ACTIVE:  # the doctor's own exceptions: time off blocks the hour; walk-ins stop at their cutoff
                excs = load_exceptions(s, doc.code)
                t = mins(data["time"])
                for s0, e0, note in time_off(excs, doc.code, d):
                    if t is not None and s0 < (t // 60) * 60 + 60 and e0 > (t // 60) * 60:
                        errs["time"] = (f"Dr. {doc.last_name} is on time off {fmt_time(hhmm(s0))}–{fmt_time(hhmm(e0))} that day"
                                        + (f" ({note})" if note else "") + " - pick another hour or doctor")
                        break
                if "time" not in errs and data["visit_type"] == "Walk-in":
                    co = walkin_cutoff(excs, doc.code, d, doc.walkin_cutoff)
                    if co and data["time"] > co:
                        errs["time"] = f"Dr. {doc.last_name} takes walk-ins until {fmt_time(co)} that day"
        if not errs and data["status"] not in ACTIVE:
            cap, hour = self.CFG.cal_wave, data["time"][:2]  # wave scheduling: up to `cap` patients per physician in the same hour
            same_day = s.exec(select(Appointment).where(Appointment.physician_code == data["physician_code"], Appointment.date == d)).all()
            n = sum(1 for a in same_day if a.code != editing and a.status not in ACTIVE and a.time[:2] == hour)
            if n >= cap:
                errs["time"] = f"This hour is full: {n} of {cap} places with this physician are already booked"
            # clinic-wide on purpose (scope.patient_booked_at): a doctor's scoped view only holds their own rows, so a patient already
            # booked with a colleague at that time used to pass. Boolean only - the message does not say with whom.
            if patient_booked_at(s, data["patient_code"], d, data["time"], editing or ""):
                errs["patient_code"] = "Patient already has an appointment at that time"
        return errs

    def _after_save(self, s, obj, old):
        sync_consultation_pipeline(s, obj, getattr(self, "_actor_name", "") or "system")

    def _before_delete(self, s, obj):
        c = len(s.exec(select(Consultation).where(Consultation.appointment_code == obj.code)).all())
        p = len(s.exec(select(Payment).where(Payment.appointment_code == obj.code)).all())
        return (f"Cannot delete {obj.code}: it has {c} consultation(s) and {p} payment(s). "
                "Set the status to Cancelled instead.") if c or p else ""


# SOAP note templates: scaffolds that pre-fill *blank* sections only, so nothing a clinician typed is ever overwritten.
SOAP_TEMPLATES = {
    "Free text": {},
    "General visit": {
        "symptoms": "Chief complaint: \nOnset / duration: \nAssociated symptoms: ",
        "objective": "General appearance: \nFocused exam: ",
        "diagnosis": "Primary diagnosis: ",
        "treatment_notes": "Medications: \nAdvice: \nFollow-up: "},
    "Cardiology follow-up": {
        "symptoms": "Chest pain / palpitations / dyspnea / syncope: \nExercise tolerance: \nMedication adherence: ",
        "objective": "Heart sounds / murmurs: \nJVP / edema: \nECG: ",
        "diagnosis": "Cardiac assessment: \nRisk factors: ",
        "treatment_notes": "Medication changes: \nTests ordered (ECG / Echo / lipids): \nLifestyle advice: \nReturn in: "},
    "Hypertension review": {
        "symptoms": "Headache / dizziness / visual changes: \nHome BP readings: \nSalt intake / adherence: ",
        "objective": "BP (both arms): \nFundoscopy / edema: ",
        "diagnosis": "BP control (controlled / uncontrolled): \nTarget-organ involvement: ",
        "treatment_notes": "Antihypertensive plan: \nLabs (creatinine, K+): \nFollow-up BP check: "},
    "Pediatric check-up": {
        "symptoms": "Parent's concerns: \nFeeding / sleep: \nImmunization status: ",
        "objective": "Growth percentiles: \nDevelopmental milestones: \nExam: ",
        "diagnosis": "Growth & development: ",
        "treatment_notes": "Vaccines due: \nAnticipatory guidance: \nNext visit: "},
    "Skin complaint": {
        "symptoms": "Location / onset: \nItch / pain: \nTriggers / new products: ",
        "objective": "Lesion type, size, distribution: ",
        "diagnosis": "Dermatologic diagnosis: ",
        "treatment_notes": "Topicals / oral therapy: \nAvoidance advice: \nReview in: "},
}
SOAP_SECTIONS = ("symptoms", "objective", "diagnosis", "treatment_notes")


def _is_untouched_scaffold(template: str, key: str, value: str) -> bool:
    """True when a SOAP section still holds only the template's blank prompts (nothing real was written)."""
    scaffold = SOAP_TEMPLATES.get(template, {}).get(key, "")
    if not scaffold or not value.strip():
        return False
    return value.strip() == scaffold.strip() or all(line.rstrip().endswith(":") for line in value.strip().splitlines() if line.strip())


class ConsultationState(CrudMixin, rx.State):
    CFG: ClassVar[ModuleCfg] = ModuleCfg(
        model=Consultation, prefix="C", singular="Consultation", plural="Consultations", route="/consultations", quick_actions=CONSULT_QA,
        icon="notebook-pen", subtitle="Structured visit notes: symptoms, exam findings, diagnosis and treatment plan for each visit.",
        search_placeholder="Search by patient, diagnosis...", default_sort="date", default_desc=True,
        # date filtering = From / To / Today only (the old "Any Date" dropdown duplicated it)
        add_label="New Consultation",
        helper_text="Select the patient first - only that patient's appointments are listed. Picking the appointment loads that visit's "
                    "vitals into Exam findings; pick a SOAP template to pre-fill blank sections. A blank Draft opens automatically when the patient is In Room - "
                    "open it, fill it in and save; saving marks the appointment Seen.",
        search_keys=["code", "patient_code_name", "diagnosis", "symptoms", "objective", "treatment_notes", "physician_short", "status"],
        fields=[F("patient_code", "Patient", "ref", required=True, ref="patient"),
                F("appointment_code", "Appointment", "ref", required=True, ref="appointment", depends="patient_code"),
                F("physician_code", "Physician", "ref", required=True, ref="physician"),
                F("date", "Consultation Date", "date", required=True),
                F("time", "Consultation Time", "time", required=True),
                F("template", "SOAP Template", "select", options=list(SOAP_TEMPLATES), default="Free text", bulk=False),
                F("symptoms", "Symptoms & History", "textarea", required=True, full=True, placeholder="Chief complaint, onset, duration, what the patient reports"),
                F("objective", "Exam Findings & Vitals", "textarea", full=True, placeholder="Vitals, physical exam, test results"),
                F("diagnosis", "Diagnosis", "textarea", required=True, full=True, placeholder="Primary diagnosis and any other conditions"),
                F("treatment_notes", "Treatment & Follow-up", "textarea", full=True, placeholder="Medications, advice, tests ordered, when to return")],
        cols=[C("code", "ID", "bold"), C("patient_code_name", "Patient"), C("date", "Date"), C("time_disp", "Time", sort_key="time"),
              C("physician_short", "Physician"), C("diagnosis", "Diagnosis"), C("status", "Status", "badge"),
              C("appointment_code", "Visit", "appt", sort_key="appointment_code")])

    def _decorate(self, row, raw, ctx):
        row["physician_short"] = ctx["short"]["physician"].get(raw["physician_code"], raw["physician_code"])
        row["template"] = raw.get("template") or "Free text"
        row["status"] = raw.get("status") or "Completed"
        row["diagnosis"] = raw.get("diagnosis") or ("—" if row["status"] != "Draft" else "(to be filled in)")
        _decorate_appt(row, raw, ctx)

    def _on_form_loaded(self):
        if not self.form.get("date") and not self.editing_code:  # a new consultation is recorded now: date and time default to the current moment
            self.form["date"] = today_str()
        if not self.form.get("time"):
            self.form["time"] = now_time_str()

    def _fill_blank(self, key: str, text: str):
        if text and not (self.form.get(key) or "").strip():
            self.form[key] = text
            self.errors.pop(key, None)

    def _on_field_change(self, key, value):
        if key == "appointment_code" and value:
            code = label_to_code(value)
            info = self._ctx["info"]["appointment"].get(code)
            if info:
                self.form["physician_code"] = self._ctx["labels"]["physician"].get(info["physician"], "")
                self.errors.pop("physician_code", None)  # date / time stay "now": the note is written when the consult happens
            with rx.session() as s:
                v = s.exec(select(Vitals).where(Vitals.appointment_code == code)).first()
            if v:
                self._fill_blank("objective", "Vitals: " + describe_vitals(v))
        elif key == "template":
            for sec, text in SOAP_TEMPLATES.get(value, {}).items():
                self._fill_blank(sec, text)

    def _validate_extra(self, s, data, editing):
        errs = {}
        a = s.exec(select(Appointment).where(Appointment.code == data["appointment_code"])).first()
        if a and a.patient_code != data["patient_code"]:
            errs["appointment_code"] = "This appointment belongs to a different patient"
        if a and a.status == "Cancelled":
            errs["appointment_code"] = "Cannot document a cancelled appointment"
        dup = s.exec(select(Consultation).where(Consultation.appointment_code == data["appointment_code"])).first()
        if dup and dup.code != editing:
            errs["appointment_code"] = f"Appointment already has consultation {dup.code}"
        d = parse_date(data["date"])
        if d and d > date.today():
            errs["date"] = "Consultation date cannot be in the future"
        for sec in ("symptoms", "diagnosis"):  # required sections must hold real content, not just template prompts
            if sec not in errs and _is_untouched_scaffold(data["template"], sec, data[sec]):
                errs[sec] = "Complete this section - it still only contains the template prompts"
        return errs

    def _after_save(self, s, obj, old):
        # a note with real content = finished (Draft -> Completed); a finished/new consultation moves its appointment to Seen
        was_draft = old is None or (old.get("status") or "Completed") == "Draft"
        if (obj.symptoms or "").strip() and (obj.diagnosis or "").strip() and obj.status != "Completed":
            obj.status = "Completed"
            s.add(obj)
        a = s.exec(select(Appointment).where(Appointment.code == obj.appointment_code)).first()
        if a and was_draft and obj.status == "Completed" and a.status not in ("Seen", "Cancelled", "No Show"):
            s.add(AuditLog(timestamp=datetime.now(timezone.utc), username=getattr(self, "_actor_name", "") or "system", action="UPDATE",
                           entity="Appointment", entity_code=a.code, detail=f"Status: {a.status} → Seen (consultation {obj.code} saved)"))
            a.status = "Seen"
            s.add(a)

    def _before_delete(self, s, obj):
        n = len(s.exec(select(MedicationOrder).where(MedicationOrder.consultation_code == obj.code)).all())
        return f"Cannot delete {obj.code}: {n} medication order(s) reference this consultation." if n else ""

    @rx.event
    async def prescription_pdf(self, code: str):
        return await self._deliver_pdf("consultations.read", builder(gather_prescription, render_prescription), code,
                                       f"prescription-{code}.pdf", "Prescription")

    # ---- medical certificate (dialog collects purpose / rest days, then generates the PDF; can bill the catalog fee) ----
    cert_open: bool = False
    cert_code: str = ""
    cert_purpose: str = ""
    cert_days: str = "0"
    cert_remarks: str = ""
    cert_bill: bool = True

    @rx.event
    def open_cert(self, code: str):
        self.cert_code, self.cert_purpose, self.cert_days, self.cert_remarks, self.cert_bill = code, "", "0", "", True
        self.cert_open = True

    @rx.event
    def set_cert_open(self, v: bool):
        self.cert_open = v

    @rx.event
    def set_cert_purpose(self, v: str):
        self.cert_purpose = v

    @rx.event
    def set_cert_days(self, v: str):
        self.cert_days = v

    @rx.event
    def set_cert_remarks(self, v: str):
        self.cert_remarks = v

    @rx.event
    def set_cert_bill(self, v: bool):
        self.cert_bill = v

    @rx.event
    async def medcert_pdf(self):
        code = self.cert_code
        try:
            days = int(self.cert_days or 0)
        except ValueError:
            return rx.toast.error("Rest days must be a whole number (0 if none).")
        if not 0 <= days <= 60:
            return rx.toast.error("Rest days must be between 0 and 60.")
        opts = {"purpose": self.cert_purpose[:120], "rest_days": days, "remarks": self.cert_remarks[:400]}

        def build(s, c):
            d = gather_medcert(s, c, opts)
            return d if isinstance(d, str) else render_medcert(d)

        out = await self._deliver_pdf("consultations.read", build, code, f"medical-certificate-{code}.pdf", "Medical certificate")
        if isinstance(out, list):  # generated: close the dialog and (optionally) bill the catalog fee
            self.cert_open = False
            if self.cert_bill:
                out.append(await self._bill_certificate(code))
        return out

    async def _bill_certificate(self, code: str):
        actor = await self._actor()
        if not await self._check_permission("charges.write"):
            return rx.toast.info("Certificate not billed: your role cannot add charges.")
        with rx.session() as s:
            con = s.exec(select(Consultation).where(Consultation.code == code)).first()
            svc = s.exec(select(Service).where(Service.name == "Medical Certificate", Service.status == "Active")).first()
            if not con or not svc:
                return rx.toast.info("Certificate not billed: 'Medical Certificate' is not an active service in the catalog.")
            dup = s.exec(select(Charge).where(Charge.appointment_code == con.appointment_code, Charge.service_code == svc.code, Charge.status == "Active")).first()
            if dup:
                return rx.toast.info(f"Certificate fee already billed on this visit ({dup.code}).")
            ccode = next_code(s, Charge, "CHG", 3)
            s.add(Charge(code=ccode, patient_code=con.patient_code, appointment_code=con.appointment_code, service_code=svc.code,
                         quantity=1, unit_price=svc.price, date=date.today(), created_at=datetime.now(timezone.utc)))
            s.add(AuditLog(timestamp=datetime.now(timezone.utc), username=actor, action="CREATE", entity="Charge", entity_code=ccode,
                           detail=f"Medical certificate fee for {code}"))
            s.commit()
        return rx.toast.success(f"Certificate fee billed as {ccode}.")


def _vitals_flag(raw: dict) -> str:
    sys_, dia, temp, spo2 = raw.get("systolic"), raw.get("diastolic"), raw.get("temperature"), raw.get("spo2")
    # Critical tier first: these must be impossible to miss (rendered as solid red alert badges).
    if sys_ and dia and (sys_ >= 180 or dia >= 120):
        return "Critical BP"
    if spo2 is not None and spo2 < 90:
        return "Critical SpO2"
    if temp is not None and Decimal(str(temp)) >= Decimal("39.5"):
        return "High Fever"
    if sys_ and dia:
        if sys_ >= 140 or dia >= 90:
            return "High BP"
        if sys_ < 90 or dia < 60:
            return "Low BP"
    if temp is not None and Decimal(str(temp)) >= Decimal("38.0"):
        return "Fever"
    if spo2 is not None and spo2 < 94:
        return "Low SpO2"
    return "Normal" if any(raw.get(k) not in (None, "") for k in ("systolic", "pulse", "temperature", "spo2")) else "—"


class VitalsState(CrudMixin, rx.State):
    CFG: ClassVar[ModuleCfg] = ModuleCfg(
        model=Vitals, prefix="VS", singular="Vitals", plural="Vitals", route="/vitals", icon="activity",
        subtitle="Record blood pressure, pulse, temperature, SpO2, weight and height before each consultation.",
        form_switch=[("Allergies", "triangle-alert", "/allergies", ["patient_code"])],
        search_placeholder="Search by patient, ID, date...", default_sort="date", default_desc=True, add_label="Record Vitals",
        filter_key="flag", filter_all="All Readings", phys_derived="physician_code",
        filter_options=["Critical BP", "Critical SpO2", "High Fever", "High BP", "Low BP", "Fever", "Low SpO2", "Normal"],
        helper_text="Fill in whatever was measured - at least one value is needed. Linking an appointment makes the values "
                    "appear automatically in that visit's SOAP Objective section.",
        search_keys=["code", "patient_code_name", "date", "appointment_code", "notes"],
        fields=[F("patient_code", "Patient", "ref", required=True, ref="patient"),
                F("appointment_code", "Appointment", "ref", ref="appointment", depends="patient_code"),
                F("date", "Date Measured", "date", required=True, default="@today"),
                F("systolic", "Systolic BP (mmHg)", "number", dtype="int", nullable=True, min=40, max=300),
                F("diastolic", "Diastolic BP (mmHg)", "number", dtype="int", nullable=True, min=20, max=200),
                F("pulse", "Pulse (bpm)", "number", dtype="int", nullable=True, min=20, max=250),
                F("resp_rate", "Respiratory Rate (/min)", "number", dtype="int", nullable=True, min=4, max=80),
                F("spo2", "SpO2 (%)", "number", dtype="int", nullable=True, min=50, max=100),
                F("temperature", "Temperature (°C)", "number", dtype="decimal", nullable=True, min=30, max=45),
                F("weight_kg", "Weight (kg)", "number", dtype="decimal", nullable=True, min=0.5, max=500),
                F("height_cm", "Height (cm)", "number", dtype="decimal", nullable=True, min=20, max=260, note_var="height_note"),
                F("notes", "Notes", "textarea", full=True, maxlen=500)],
        cols=[C("code", "ID", "bold"), C("patient_code_name", "Patient"), C("date", "Date"),
              C("bp_disp", "BP", sort_key="sys_sort", align="right"), C("pulse_disp", "Pulse", sort_key="pulse_sort", align="right"),
              C("temp_disp", "Temp", sort_key="temp_sort", align="right"), C("spo2_disp", "SpO2", sort_key="spo2_sort", align="right"),
              C("bmi", "BMI"), C("flag", "Flag", "badge")])

    critical_count: int = 0  # readings needing clinician review (drives the red banner above the table)
    _height_auto: str = ""   # height last auto-filled from a previous patient; switching patient blanks it
    height_note: str = ""    # inline note under the height field (minors: still growing, renew yearly)

    def _after_reload(self):
        self.critical_count = sum(1 for r in self._all if r.get("flag") in ("Critical BP", "Critical SpO2", "High Fever"))

    def _decorate(self, row, raw, ctx):
        s_, d_ = raw.get("systolic"), raw.get("diastolic")
        row["bp_disp"] = f"{s_}/{d_}" if s_ and d_ else "—"
        row["pulse_disp"] = f"{raw['pulse']} bpm" if raw.get("pulse") else "—"
        row["temp_disp"] = f"{raw['temperature']} °C" if raw.get("temperature") is not None else "—"
        row["spo2_disp"] = f"{raw['spo2']}%" if raw.get("spo2") else "—"
        b_ = bmi(raw.get("weight_kg"), raw.get("height_cm"))
        row["bmi"] = f"{b_} kg/m² · {bmi_category(b_)}" if b_ else "—"
        row["flag"] = _vitals_flag(raw)
        pc = ctx["info"]["appointment"].get(raw.get("appointment_code", ""), {}).get("physician", "")
        row["physician_code"] = pc
        row["physician_code_disp"] = ctx["labels"]["physician"].get(pc, pc)
        for src, dst in (("systolic", "sys_sort"), ("pulse", "pulse_sort"), ("spo2", "spo2_sort")):  # zero-padded for text sort
            row[dst] = f"{int(raw[src]):04d}" if raw.get(src) is not None else ""
        row["temp_sort"] = f"{Decimal(str(raw['temperature'])):06.1f}" if raw.get("temperature") is not None else ""

    def _validate_extra(self, s, data, editing):
        errs = {}
        measured = [k for k in ("systolic", "diastolic", "pulse", "resp_rate", "spo2", "temperature", "weight_kg", "height_cm")
                    if data[k]]
        if not measured:
            errs["systolic"] = "Enter at least one measurement"
        if bool(data["systolic"]) != bool(data["diastolic"]):
            errs["diastolic" if data["systolic"] else "systolic"] = "Enter both systolic and diastolic pressure"
        elif data["systolic"] and int(float(data["systolic"])) <= int(float(data["diastolic"])):
            errs["systolic"] = "Systolic must be higher than diastolic"
        d = parse_date(data["date"])
        if d and d > date.today():
            errs["date"] = "Measurement date cannot be in the future"
        if data["appointment_code"]:
            a = s.exec(select(Appointment).where(Appointment.code == data["appointment_code"])).first()
            if a and a.patient_code != data["patient_code"]:
                errs["appointment_code"] = "This appointment belongs to a different patient"
        return errs

    def _prefill_height(self):
        """Auto-fill height from the patient's latest vitals: adults silently, minors with a 'still growing' note."""
        if getattr(self, "editing_code", ""):
            return
        pc = label_to_code((self.form or {}).get("patient_code", ""))
        if not pc:
            return
        own = ((self.form or {}).get("height_cm") or "").strip()
        auto = (getattr(self, "_height_auto", "") or "").strip()
        if own and own != auto:
            # the user typed their own value: never overwrite it
            self.height_note = ""
            return
        with rx.session() as s:
            p = s.exec(select(Patient).where(Patient.code == pc)).first()
            row = s.exec(
                select(Vitals).where(Vitals.patient_code == pc, Vitals.height_cm.is_not(None))
                .order_by(Vitals.date.desc(), Vitals.code.desc())
            ).first()
        latest = row.height_cm if row else None
        if latest is None:
            self.form["height_cm"] = ""
            self._height_auto = ""
            self.height_note = ""
            return
        self.form["height_cm"] = str(latest)
        self._height_auto = str(latest)
        dob = p.dob if p else None
        if dob is None:
            self.height_note = ""
            return
        today = date.today()
        age = today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day))
        if age < 18:
            self.height_note = "Patient is still growing. Renew height yearly if applicable."
        else:
            self.height_note = ""

    def _on_field_change(self, key: str, value: str) -> None:
        if key == "patient_code":
            self._prefill_height()

    def _on_form_loaded(self) -> None:
        if not self.editing_code:
            self._prefill_height()


class AllergyState(CrudMixin, rx.State):
    CFG: ClassVar[ModuleCfg] = ModuleCfg(
        model=Allergy, prefix="AL", singular="Allergy", plural="Allergies", route="/allergies", icon="triangle-alert",
        subtitle="Track each patient's allergies. Active drug allergies block conflicting medication orders.",
        form_switch=[("Vitals", "activity", "/vitals", ["patient_code"])],
        search_placeholder="Search by patient or allergen...", filter_key="severity", filter_all="All Severities",
        filter_options=["Mild", "Moderate", "Severe", "Life-threatening"], default_sort="code", add_label="Record Allergy",
        helper_text="Use the generic drug name where possible (e.g. Amoxicillin). Class allergies such as Penicillin or NSAIDs "
                    "also flag related drugs. Mark an allergy Resolved instead of deleting it to keep the history.",
        search_keys=["code", "patient_code_name", "allergen", "category", "reaction", "status"],
        fields=[F("patient_code", "Patient", "ref", required=True, ref="patient"),
                F("allergen", "Allergen", required=True, maxlen=80, placeholder="e.g. Penicillin, Peanuts, Latex"),
                F("category", "Category", "select", required=True, options=ALLERGY_CATEGORIES, default="Drug"),
                F("severity", "Severity", "select", required=True, options=ALLERGY_SEVERITIES, default="Moderate"),
                F("reaction", "Reaction", "textarea", full=True, maxlen=300, placeholder="e.g. hives, swelling, anaphylaxis"),
                F("status", "Status", "select", required=True, options=["Active", "Resolved"], default="Active")],
        cols=[C("code", "ID", "bold"), C("patient_code_name", "Patient"), C("allergen", "Allergen"),
              C("category", "Category"), C("severity", "Severity", "badge"), C("reaction", "Reaction"),
              C("status", "Status", "badge")])

    def _validate_extra(self, s, data, editing):
        dup = s.exec(select(Allergy).where(Allergy.patient_code == data["patient_code"],
                                           Allergy.allergen == data["allergen"])).first()
        if dup and dup.code != editing:
            return {"allergen": f"This patient already has '{data['allergen']}' recorded ({dup.code})"}
        return {}
