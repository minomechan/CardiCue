# Copyright (c) 2026 Frances Angelica V. Tomales. All rights reserved.
# This source code is for educational/portfolio use only.
# Commercial use is strictly prohibited without written permission.
"""Doctor schedule exceptions: per-date time off and walk-in cutoff overrides (pure helpers, no UI)."""
from datetime import date, timedelta

TIME_OFF = "Time off"
WALKIN_CUTOFF = "Walk-in cutoff"
KINDS = [TIME_OFF, WALKIN_CUTOFF]


def mins(t: str):
    """'HH:MM' -> minutes since midnight (None when blank / invalid)."""
    try:
        return int(t[:2]) * 60 + int(t[3:5])
    except (TypeError, ValueError):
        return None


def hhmm(m: int) -> str:
    m = max(0, min(m, 24 * 60))
    return f"{m // 60:02d}:{m % 60:02d}"


def load_exceptions(s, physician_code: str = "") -> list[dict[str, str]]:
    """All exceptions (optionally one doctor's) as plain dicts, ready for the helpers below."""
    from sqlmodel import select
    from .models import PhysicianException
    q = select(PhysicianException)
    if physician_code:
        q = q.where(PhysicianException.physician_code == physician_code)
    return [{"code": e.code, "physician_code": e.physician_code, "kind": e.kind, "date": str(e.date), "time": e.time,
             "duration": str(e.duration or 0), "days": str(e.days or 1), "note": e.note or ""} for e in s.exec(q).all()]


def applies(e: dict, d: date) -> bool:
    """Does this exception cover date d? (it starts on e['date'] and lasts e['days'] consecutive days)"""
    try:
        start = date.fromisoformat(e["date"])
        n = max(1, int(e.get("days") or 1))
    except (ValueError, TypeError):
        return False
    return start <= d < start + timedelta(days=n)


def time_off(excs: list[dict], code: str, d: date) -> list[tuple[int, int, str]]:
    """[(start_min, end_min, note)] of this doctor's time off on date d."""
    out = []
    for e in excs:
        if e["physician_code"] == code and e["kind"] == TIME_OFF and applies(e, d):
            s0 = mins(e["time"])
            if s0 is not None:
                out.append((s0, s0 + max(0, int(e.get("duration") or 0)), e.get("note", "")))
    return out


def blocks_hour(blocks: list[tuple[int, int, str]], hour: int) -> bool:
    """True when any time-off block touches the clock hour [hour:00, hour+1:00)."""
    return any(s0 < hour * 60 + 60 and e0 > hour * 60 for s0, e0, _ in blocks)


def cutoff(excs: list[dict], code: str, d: date, default: str = "") -> str:
    """Last walk-in time for that doctor on that date: the most recent matching exception wins, else their standing default ('' = shift end)."""
    best = None
    for e in excs:
        if e["physician_code"] == code and e["kind"] == WALKIN_CUTOFF and applies(e, d) and mins(e["time"]) is not None:
            if best is None or e["date"] >= best["date"]:
                best = e
    return best["time"] if best else (default or "")
