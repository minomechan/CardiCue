# Copyright (c) 2026 Frances Angelica V. Tomales. All rights reserved.
# This source code is for educational/portfolio use only.
# Commercial use is strictly prohibited without written permission.
"""Dashboard data: KPIs, alerts, today's schedule, patient flow, recent log, revenue chart."""
import math
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

import reflex as rx
from sqlalchemy import func, or_
from sqlmodel import select

from ..lookups import patient_sx, short_ctx, sx_match  # names only: see lookups.short_ctx
from ..rollover import run_catch_up
from ..models import Allergy, Appointment, AuditLog, InventoryItem, Patient, Payment, Physician, Vitals
from ..utils import fmt_date, fmt_money, fmt_time, full_name, now_str, pct_change, today_str
from .auth import AuthState
from .dash_layout import DashLayoutState
from .clinical import APPT_STATUSES, sync_consultation_pipeline

RECENT_SIZE = 5


def _to_date(v) -> date:
    if isinstance(v, date):
        return v
    if isinstance(v, datetime):
        return v.date()
    return date.fromisoformat(str(v)[:10])


def _to_decimal(v) -> Decimal:
    if isinstance(v, Decimal):
        return v
    return Decimal(str(v))


def _delta(cur: float, prev: float) -> tuple[str, str]:
    """('12%', '1') up, ('12%', '0') down, ('No change', '-') flat. A 0% change must not wear a green up-arrow."""
    d = pct_change(cur, prev)
    if d == 0:
        return "No change", "-"
    return f"{abs(d)}%", "1" if d > 0 else "0"


# Today's Patients filter pills -> the appointment statuses each one shows
IN_CLINIC = ("In Lobby", "In Room", "In Exam Room")
PENDING = ("Pending Arrival",)
DONE = ("Seen", "Completed", "No Show", "Cancelled", "Auto-Completed", "Needs Billing Review")
TODAY_FILTERS = ["All", "In Clinic", "Pending", "Completed"]


def _pnames(s) -> dict[str, str]:
    """patient code -> full name, without loading balances / every other table (build_ctx does that)."""
    return {c: full_name(f, m, l) for c, f, m, l in s.exec(select(Patient.code, Patient.first_name, Patient.middle_name, Patient.last_name))}


NOSHOW_DAYS, NOSHOW_MAX_ROWS = 30, 20  # how far back / how many follow-up rows are loaded (the page only SHOWS what fits)


class DashboardState(rx.State):
    kpi: dict[str, str] = {}
    alerts: list[dict[str, str]] = []
    safety_allergy_count: int = 0
    safety_allergy_patients: list[dict[str, str]] = []  # patients with active severe / life-threatening allergies
    safety_vitals: list[dict[str, str]] = []  # critical vitals in the last 7 days
    safety_noshow: list[dict[str, str]] = []  # no-shows in the last NOSHOW_DAYS days, one row per patient+day (front-desk follow-up); the page shows what fits
    today_rows: list[dict[str, str]] = []  # every appointment today, chronological (Today's Patients widget)
    today_filter: str = "All"
    recent: list[dict[str, str]] = []
    recent_page: int = 1
    recent_total: int = 0
    chart: list[dict[str, Any]] = []
    chart_max: int = 1500  # y-axis ceiling: a "nice" round number so an all-zero week still shows PHP-labelled gridlines
    chart_total: str = ""
    rev_range: str = "Week"  # Week | Month | Year toggle on the Revenue card
    chart_title: str = "Last 7 Days"
    docs_today: list[dict[str, str]] = []
    week_days: list[dict[str, str]] = []   # Mon..Sun headers: {"d": "Mon", "today": "1"|""}
    week_sched: list[dict[str, str]] = []  # per active physician: name, spec, h0..h6 (hours or "") for Mon..Sun
    docs_open: bool = False
    today_label: str = ""

    # ---- derived (computed in the browser-facing state, cheap: one pass over today's rows) ----
    @rx.var
    def recent_pages(self) -> int:
        return max(1, math.ceil(self.recent_total / RECENT_SIZE))

    @rx.var
    def recent_page_numbers(self) -> list[int]:
        last = max(1, math.ceil(self.recent_total / RECENT_SIZE))
        lo = max(1, min(self.recent_page - 2, last - 4))
        return list(range(lo, min(last, lo + 4) + 1))

    @rx.var
    def today_counts(self) -> dict[str, int]:
        r = self.today_rows
        return {"All": len(r), "In Clinic": sum(1 for x in r if x["status"] in IN_CLINIC),
                "Pending": sum(1 for x in r if x["status"] in PENDING), "Completed": sum(1 for x in r if x["status"] in DONE)}

    @rx.var
    def today_filtered(self) -> list[dict[str, str]]:
        f = self.today_filter
        if f == "In Clinic":
            return [x for x in self.today_rows if x["status"] in IN_CLINIC]
        if f == "Pending":
            return [x for x in self.today_rows if x["status"] in PENDING]
        if f == "Completed":
            return [x for x in self.today_rows if x["status"] in DONE]
        return self.today_rows

    @rx.var
    def followup_count(self) -> int:
        return len(self.safety_noshow)

    @rx.event
    def set_today_filter(self, f: str):
        self.today_filter = f

    @rx.event
    def load(self):
        today = date.today()
        t = today.isoformat()
        y = (today - timedelta(days=1)).isoformat()
        wk0 = today - timedelta(days=6)
        wk1 = today - timedelta(days=13)
        # SQL does the filtering / counting: the dashboard no longer loads every patient, appointment and payment on each visit.
        run_catch_up()  # past days are closed automatically (Pending Arrival -> No Show only); idempotent
        with rx.session() as s:
            ctx = short_ctx(s)
            pn = ctx["short"]["patient"]
            docs = s.exec(select(Physician)).all()
            low = s.exec(select(InventoryItem).where(InventoryItem.quantity <= InventoryItem.reorder_level)
                         .order_by(InventoryItem.quantity)).all()
            n = lambda stmt: s.exec(stmt).one()
            new_cur = n(select(func.count()).select_from(Patient).where(func.date(Patient.created_at) >= wk0.isoformat()))
            new_prev = n(select(func.count()).select_from(Patient).where(func.date(Patient.created_at) >= wk1.isoformat(),
                                                                         func.date(Patient.created_at) < wk0.isoformat()))
            ap_cur = n(select(func.count()).select_from(Appointment).where(Appointment.date == today))
            ap_prev = n(select(func.count()).select_from(Appointment).where(Appointment.date == today - timedelta(days=1)))
            pays = s.exec(select(Payment.date, Payment.amount).where(Payment.status == "Paid", Payment.date >= today - timedelta(days=6))).all()
            todays = s.exec(select(Appointment).where(Appointment.date == today).order_by(Appointment.time)).all()
            # Clinical Safety is about the people in the building TODAY: only patients with a (not cancelled) visit today.
            today_pts = sorted({a.patient_code for a in todays if a.status != "Cancelled"})
            als = s.exec(select(Allergy).where(Allergy.status == "Active", Allergy.severity.in_(("Severe", "Life-threatening")),
                                               Allergy.patient_code.in_(today_pts))).all() if today_pts else []
            vit = s.exec(select(Vitals).where(Vitals.date >= today - timedelta(days=7), Vitals.patient_code.in_(today_pts))).all() if today_pts else []
            ns = s.exec(select(Appointment).where(Appointment.status == "No Show", Appointment.date >= today - timedelta(days=NOSHOW_DAYS))
                        .order_by(Appointment.date.desc(), Appointment.time)).all()
            self._load_recent(s, ctx)

        by_day: dict[str, Decimal] = {}
        for d_, amt in pays:
            by_day[_to_date(d_).isoformat()] = by_day.get(_to_date(d_).isoformat(), Decimal(0)) + _to_decimal(amt)
        rev = lambda d: by_day.get(d, Decimal(0))
        # revenue "previous period" needs yesterday, which may be outside the 7-day window only on day 0 -> already inside.
        avail = [d for d in docs if d.status == "Active" and today.strftime("%a") in d.available_days.split(",")]
        k = {"new": str(new_cur), "appt": str(ap_cur), "rev": fmt_money(rev(t)).replace(".00", ""), "docs": str(len(avail))}
        for key, cur, prev in (("new", new_cur, new_prev), ("appt", ap_cur, ap_prev), ("rev", float(rev(t)), float(rev(y)))):
            k[key + "_d"], k[key + "_up"] = _delta(cur, prev)
        self.kpi = k
        self.today_label = today.strftime("%A, %B %d, %Y")
        names = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
        mon = today - timedelta(days=today.weekday())
        self.week_days = [{"d": nm, "num": str((mon + timedelta(days=i)).day), "today": "1" if i == today.weekday() else ""}
                          for i, nm in enumerate(names)]
        act = [d for d in docs if d.status == "Active"]
        self.week_sched = [{"name": f"Dr. {d.first_name} {d.last_name}", "spec": d.specialization,
                            "bg": f"var(--cc-ev{k % 8 + 1}-bg)", "bar": f"var(--cc-ev{k % 8 + 1}-bar)",
                            **{f"h{i}": (f"{fmt_time(d.start_time)} – {fmt_time(d.end_time)}" if nm in d.available_days.split(",") else "")
                               for i, nm in enumerate(names)},
                            **{f"s{i}": (fmt_time(d.start_time) if nm in d.available_days.split(",") else "") for i, nm in enumerate(names)},
                            **{f"e{i}": (fmt_time(d.end_time) if nm in d.available_days.split(",") else "") for i, nm in enumerate(names)}}
                           for k, d in enumerate(act)]
        self.docs_today = [{"name": f"Dr. {d.first_name} {d.last_name}", "spec": d.specialization,
                            "hours": f"{fmt_time(d.start_time)} – {fmt_time(d.end_time)}"} for d in avail]

        self.alerts = [{"code": i.code, "name": i.name,
                        "msg": "Out of stock" if i.quantity <= 0 else f"Low stock ({i.quantity} remaining)"} for i in low]

        from .clinical import _vitals_flag  # local import avoids a circular import at module load
        sev = {}
        for al in als:
            sev.setdefault(al.patient_code, []).append(f"{al.allergen} ({al.severity})")
        self.safety_allergy_count = len(sev)
        self.safety_allergy_patients = [{"code": c, "name": pn.get(c, c), "text": ", ".join(v)} for c, v in sorted(sev.items())][:6]
        crit = []
        for v in sorted(vit, key=lambda x: (str(x.date), x.id or 0), reverse=True):
            flag = _vitals_flag(v.model_dump())
            if flag in ("Critical BP", "Critical SpO2", "High Fever"):
                crit.append({"code": v.patient_code, "name": pn.get(v.patient_code, v.patient_code),
                             "flag": flag, "date": _to_date(v.date).strftime("%b %d"), "vcode": v.code})
        self.safety_vitals = crit[:6]

        # No-shows: ONE row per patient per day. Two missed visits on the same day used to look like a duplicate bug.
        groups: dict[tuple[str, str], list] = {}
        for a in ns:
            groups.setdefault((a.patient_code, _to_date(a.date).isoformat()), []).append(a)
        rows = []
        for (pc, d_), lst in groups.items():
            lst.sort(key=lambda a: a.time)
            when = _to_date(d_).strftime("%b %d")
            times = ", ".join(fmt_time(a.time) for a in lst)
            rows.append({"code": pc, "name": pn.get(pc, pc), "date": when, "iso": d_, "count": str(len(lst)), "age": str(max(0, (today - _to_date(d_)).days)),
                         "appt": lst[0].code, "ids": ", ".join(a.code for a in lst),
                         "text": (f"{len(lst)} missed visits · {when} ({times})" if len(lst) > 1 else f"{when} · {times} · {lst[0].code}")})
        rows.sort(key=lambda r: r["iso"], reverse=True)
        # Up to NOSHOW_DAYS of history, newest first. The dashboard (dock.js `fit` for #cc-fu-list) shows only as many rows as fit next to
        # Today's Patients and widens the "(N days)" label to the oldest row it shows.
        self.safety_noshow = rows[:NOSHOW_MAX_ROWS]

        self.today_rows = [{"code": a.code, "time": fmt_time(a.time), "pid": a.patient_code, "patient": pn.get(a.patient_code, ""),
                            "doctor": ctx["short"]["physician"].get(a.physician_code, ""), "type": a.visit_type, "status": a.status}
                           for a in todays]

        self._build_chart()

    def _build_chart(self):
        """Revenue line chart for the selected range: Week = last 7 days, Month = last 30 days (daily), Year = last 12 months (monthly)."""
        today = date.today()
        rng = self.rev_range
        if rng == "Year":
            months = []
            y, m = today.year, today.month
            for _ in range(12):
                months.append((y, m))
                m -= 1
                if m == 0:
                    y, m = y - 1, 12
            months.reverse()
            start = date(months[0][0], months[0][1], 1)
            buckets = {f"{y}-{m:02d}": Decimal(0) for y, m in months}
            labels = {f"{y}-{m:02d}": date(y, m, 1).strftime("%b %Y") for y, m in months}
            keyf = lambda d: f"{d.year}-{d.month:02d}"
        else:
            n_days = 30 if rng == "Month" else 7
            days = [today - timedelta(days=i) for i in range(n_days - 1, -1, -1)]
            start = days[0]
            buckets = {d.isoformat(): Decimal(0) for d in days}
            labels = {d.isoformat(): (d.strftime("%b %d") if n_days > 7 else d.strftime("%a %d")) for d in days}
            keyf = lambda d: d.isoformat()
        with rx.session() as s:
            pays = s.exec(select(Payment.date, Payment.amount).where(Payment.status == "Paid", Payment.date >= start)).all()
        for d_, amt in pays:
            k = keyf(_to_date(d_))
            if k in buckets:
                buckets[k] += _to_decimal(amt)
        self.chart = [{"day": labels[k], "revenue": float(v)} for k, v in buckets.items()]
        peak = max([c["revenue"] for c in self.chart] + [0])
        step = next((x for x in (500, 1000, 2000, 2500, 5000, 10000, 20000, 25000, 50000, 100000, 250000, 500000, 1000000) if peak <= x * 3), 1000000)
        self.chart_max = int(step * 3)
        self.chart_total = fmt_money(sum(c["revenue"] for c in self.chart)).replace(".00", "")
        self.chart_title = {"Week": "Last 7 Days", "Month": "Last 30 Days", "Year": "Last 12 Months"}.get(rng, "Last 7 Days")

    @rx.event
    def set_rev_range(self, v):
        v = v[0] if isinstance(v, (list, tuple)) and v else v
        if v in ("Week", "Month", "Year") and v != self.rev_range:
            self.rev_range = v
            self._build_chart()

    def _load_recent(self, s, ctx):
        """One page of the Recent Appointments Log, straight from SQL (newest first)."""
        self.recent_total = s.exec(select(func.count()).select_from(Appointment)).one()
        self.recent_page = max(1, min(self.recent_page, self.recent_pages))
        rows = s.exec(select(Appointment).order_by(Appointment.date.desc(), Appointment.time.desc())
                      .offset((self.recent_page - 1) * RECENT_SIZE).limit(RECENT_SIZE)).all()
        today = date.today()
        self.recent = [{"code": a.code, "time": fmt_time(a.time), "pid": a.patient_code,
                        "patient": ctx["short"]["patient"].get(a.patient_code, ""),
                        "doctor": ctx["short"]["physician"].get(a.physician_code, ""), "type": a.visit_type, "status": a.status,
                        "date": _to_date(a.date).isoformat()} for a in rows]

    def _reload_recent(self):
        with rx.session() as s:
            self._load_recent(s, short_ctx(s))

    @rx.event
    def set_recent_page(self, p: int):
        self.recent_page = p
        self._reload_recent()

    @rx.event
    def recent_next(self):
        self.recent_page = min(self.recent_page + 1, self.recent_pages)
        self._reload_recent()

    @rx.event
    def recent_prev(self):
        self.recent_page = max(self.recent_page - 1, 1)
        self._reload_recent()

    @rx.event
    def check_in_walkin(self):
        """Walk-in: open the appointment form for today, already marked as in the lobby."""
        return rx.redirect(f"/appointments/new?date={date.today().isoformat()}&visit_type=Walk-in&status=In Lobby&reason=Walk-in")

    @rx.event
    def deep_link(self):
        """Assistant deep links: /dashboard?today_filter=Pending &docs=1 &edit=1 &focus=followups."""
        q = self.router.url.query_parameters or {}
        out = []
        f = str(q.get("today_filter", ""))
        if f in ("All", "In Clinic", "Pending", "Completed"):
            self.today_filter = f
            out.append(rx.call_script("setTimeout(function(){var e=document.getElementById('cc-panel-today');if(e)e.scrollIntoView({behavior:'smooth',block:'center'});},500)"))
        if q.get("docs") == "1":
            self.docs_open = True
        if q.get("focus") in ("followups", "today", "safety", "alerts", "chart", "recent", "kpis"):
            out.append(rx.call_script("setTimeout(function(){var e=document.getElementById('cc-panel-%s');if(e){e.scrollIntoView({behavior:'smooth',block:'center'});e.style.outline='2px solid #3b82f6';setTimeout(function(){e.style.outline=''},2500);}},600)" % q.get("focus")))
        if q.get("edit") == "1":
            out.append(rx.call_script("setTimeout(function(){window.CCDock && CCDock.edit(true);},700)"))
            out.append(DashLayoutState.set_editing(True))
        return out or None

    @rx.event
    def set_docs_open(self, v: bool):
        self.docs_open = v

    @rx.event
    async def set_status(self, code: str, status: str):
        auth = await self.get_state(AuthState)
        if not auth.is_authed:
            return rx.redirect("/login")
        with rx.session() as s:
            a = s.exec(select(Appointment).where(Appointment.code == code)).first()
            if not a or a.status == status:
                return
            old, a.status = a.status, status
            s.add(a)
            s.add(AuditLog(timestamp=datetime.now(timezone.utc), username=auth.username, action="UPDATE", entity="Appointment",
                           entity_code=code, detail=f"Status: {old} → {status}"))
            sync_consultation_pipeline(s, a, auth.username)
            s.commit()
        self.load()
        return rx.toast.success(f"{code} marked {status}")


class GlobalSearchState(rx.State):
    """Dashboard search box: patients, appointments, physicians and payments by ID / name / phone (SQL LIKE, capped, debounced in the UI)."""
    q: str = ""
    results: list[dict[str, str]] = []

    @rx.event
    def set_q(self, v: str):
        self.q = v
        t = v.strip().lower()
        if len(t) < 2:
            self.results = []
            return
        like = f"%{t}%"
        out: list[dict[str, str]] = []
        with rx.session() as s:
            lc = lambda *cols: or_(*[func.lower(c).like(like) for c in cols])
            # patients: match name / contact number / ANY common DOB notation via the shared lookup data
            pat_rows = s.exec(select(Patient).limit(200)).all()
            for p in pat_rows:
                sx = patient_sx(full_name(p.first_name, p.middle_name, p.last_name), p.dob, p.phone)
                if sx_match(t, sx["txt"], sx):
                    out.append({"kind": "Patient", "code": p.code, "label": f"{p.first_name} {p.last_name} · {fmt_date(p.dob)}", "sub": p.phone or "No contact number",
                                "route": "/patients"})
                    if len(out) >= 6:
                        break
            for d in s.exec(select(Physician).where(lc(Physician.code, Physician.first_name, Physician.last_name, Physician.specialization)).limit(4)).all():
                out.append({"kind": "Physician", "code": d.code, "label": f"{d.code} · Dr. {d.first_name} {d.last_name}", "sub": d.specialization,
                            "route": f"/physicians/edit/{d.code}"})
            pname = _pnames(s)
            # appointments / payments also match on the patient's NAME, so look up matching patient codes first
            pcodes = [c for c, nm in pname.items() if t in nm.lower()][:50]
            ap = s.exec(select(Appointment).where(or_(lc(Appointment.code, Appointment.patient_code, Appointment.reason),
                                                      Appointment.patient_code.in_(pcodes))).order_by(Appointment.date.desc()).limit(4)).all()
            for a in ap:
                nm = pname.get(a.patient_code, a.patient_code)
                out.append({"kind": "Appointment", "code": a.code, "label": f"{a.code} · {nm}", "sub": f"{a.date} {a.time} · {a.status}",
                            "route": f"/appointments/edit/{a.code}"})
            pay = s.exec(select(Payment).where(or_(lc(Payment.code, Payment.patient_code), Payment.patient_code.in_(pcodes)))
                         .order_by(Payment.date.desc()).limit(4)).all()
            for p in pay:
                nm = pname.get(p.patient_code, p.patient_code)
                out.append({"kind": "Payment", "code": p.code, "label": f"{p.code} · {nm}", "sub": f"{fmt_money(p.amount)} · {p.status}",
                            "route": f"/payments/edit/{p.code}"})
        self.results = out[:14]

    @rx.event
    def clear(self):
        self.q = ""
        self.results = []
