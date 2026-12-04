# Copyright (c) 2026 Frances Angelica V. Tomales. All rights reserved.
# This source code is for educational/portfolio use only.
# Commercial use is strictly prohibited without written permission.
"""Automated end-of-day status rollover (replaces the manual "Past visits still open" cleanup).

Clinic-local time (env CLINIC_TZ, default Asia/Manila). Idempotent. A background task started with the app checks once a minute:

  * TODAY: as soon as the LAST physician working today has closed (latest shift end among Active doctors scheduled that weekday,
    shortened by any time off that runs to the end of their shift), every Pending Arrival visit of today becomes No Show.
    If no doctor is scheduled today, nothing closes early and the 23:59 rule below applies.
  * PAST DAYS (server was off / nobody opened the app): every Pending Arrival visit dated before today becomes No Show.
  * 23:59 safety net: whatever is still Pending Arrival today becomes No Show.

  Pending Arrival  -> No Show               (never checked in; joins the 14-day no-show follow-up queue)

Checked-in visits (In Lobby / In Exam Room) are deliberately NOT touched: nothing is ever marked Completed / "auto-completed"
by the system, because only the clinician knows whether the patient was actually seen.
"""
import asyncio
import logging
import os
import time
from datetime import date, datetime, time as dtime, timedelta, timezone
from decimal import Decimal

import reflex as rx
from sqlmodel import select

from .models import Appointment, AuditLog, Charge, Payment, Physician
from .schedule import load_exceptions, mins, time_off

log = logging.getLogger("clinic.rollover")

PENDING = ("Pending Arrival",)
CHECKED_IN = ("In Lobby", "In Room", "In Exam Room")
OPEN_STATUSES = PENDING  # only never-arrived visits are rolled over
SYSTEM_USER = "system"


def _tz():
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(os.environ.get("CLINIC_TZ", "Asia/Manila"))
    except Exception:
        return None


def clinic_now() -> datetime:
    tz = _tz()
    return datetime.now(tz) if tz else datetime.now()


def _unpaid(s, a: Appointment) -> bool:
    billed = sum((Decimal(str(c.unit_price)) * c.quantity for c in s.exec(select(Charge).where(Charge.appointment_code == a.code, Charge.status == "Active")).all()), Decimal(0))
    paid = sum((Decimal(str(p.amount)) for p in s.exec(select(Payment).where(Payment.appointment_code == a.code, Payment.status == "Paid")).all()), Decimal(0))
    return billed > paid


def _mark_no_show(s, rows, why: str) -> int:
    for a in rows:
        old = a.status
        a.status = "No Show"
        s.add(a)
        s.add(AuditLog(timestamp=datetime.now(timezone.utc), username=SYSTEM_USER, action="UPDATE", entity="Appointment",
                       entity_code=a.code, detail=f"Status: {old} → {a.status} ({why})"))
    if rows:
        s.commit()
    return len(rows)


def rollover_open_visits(s, through: date) -> int:
    """Resolve every open visit dated <= `through`. Returns how many appointments changed."""
    rows = s.exec(select(Appointment).where(Appointment.date <= through, Appointment.status.in_(OPEN_STATUSES))).all()
    return _mark_no_show(s, rows, "automatic end-of-day rollover")


def closing_minute(s, d: date):
    """Minute of day (0-1439) at which the last physician working on date `d` has closed; None when nobody is scheduled that day."""
    docs = [p for p in s.exec(select(Physician)).all() if p.status == "Active" and d.strftime("%a") in (p.available_days or "").split(",")]
    excs = load_exceptions(s) if docs else []
    last = None
    for p in docs:
        start, end = mins(p.start_time), mins(p.end_time)
        if start is None or end is None:
            continue
        for s0, e0, _ in time_off(excs, p.code, d):  # time off that runs to the end of the shift ends their day early
            if e0 >= end:
                end = min(end, s0)
        if end <= start:  # off for the whole shift: not present today
            continue
        last = end if last is None else max(last, end)
    return last


def rollover_after_close(s, now: datetime) -> int:
    """Today's Pending Arrival visits -> No Show once the last present physician has closed. Checked-in visits are never touched."""
    today = now.date()
    close = closing_minute(s, today)
    if close is None or now.hour * 60 + now.minute < close:
        return 0
    rows = s.exec(select(Appointment).where(Appointment.date == today, Appointment.status.in_(OPEN_STATUSES))).all()
    return _mark_no_show(s, rows, "automatic: last physician closed for the day")


def _for_each_clinic(fn) -> int:
    """Run `fn(session)` once per active clinic, each inside that clinic's tenant scope."""
    from sqlmodel import select
    from .models import Clinic
    from .tenancy import use_clinic
    total = 0
    with rx.session() as s:
        codes = [c.code for c in s.exec(select(Clinic).where(Clinic.status == "Active")).all()]
    for code in codes:
        with use_clinic(code), rx.session() as s:
            total += fn(s) or 0
    return total


_last_check = [0.0]


def run_catch_up(force: bool = False) -> int:
    """Close past days and, once the last physician has closed, today. Safe to call often: page loads call it, and it only
    touches the database at most every 30 s (the background task re-checks every minute anyway)."""
    if not force and time.monotonic() - _last_check[0] < 30:
        return 0
    _last_check[0] = time.monotonic()
    now = clinic_now()
    return _for_each_clinic(lambda s: rollover_open_visits(s, now.date() - timedelta(days=1)) + rollover_after_close(s, now))


def _seconds_until_rollover(now: datetime) -> float:
    target = datetime.combine(now.date(), dtime(23, 59), tzinfo=now.tzinfo)
    if now >= target:
        target += timedelta(days=1)
    return max(1.0, (target - now).total_seconds())


async def rollover_loop():
    """Background task: catch up once, then every minute close today's never-arrived visits when the last physician is done
    (and, at 23:59, whatever is left)."""
    while True:
        try:
            def _go():
                now = clinic_now()
                late = now.hour * 60 + now.minute >= 23 * 60 + 59  # 23:59 safety net
                return _for_each_clinic(lambda s: rollover_open_visits(s, now.date() if late else now.date() - timedelta(days=1))
                                        + rollover_after_close(s, now))
            n = await asyncio.to_thread(_go)
            if n:
                log.info("automatic no-show rollover: %s visit(s) updated", n)
        except Exception:
            log.exception("no-show rollover failed")
        await asyncio.sleep(60)
