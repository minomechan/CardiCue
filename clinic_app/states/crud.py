# Copyright (c) 2026 Frances Angelica V. Tomales. All rights reserved.
# This source code is for educational/portfolio use only.
# Commercial use is strictly prohibited without written permission.
"""Generic CRUD engine shared by every module.

A module state subclasses `CrudMixin`, sets `CFG` and overrides the small `_hooks` for business rules.
Handles: list (search / filter / sort / paginate), add & edit forms (validation + feedback), delete
(confirmation + referential-integrity guard), read-only detail view, CSV export, and audit logging.
"""
import calendar
import csv
import dataclasses
import io
import json
import math
import re
import time
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, ClassVar

import reflex as rx
from sqlmodel import select

from ..lookups import build_ctx, data_version, label_to_code, model_to_dict, ref_options, sx_match, table_version
from ..models import Appointment, AuditLog
from ..scope import current_scope, scope_key
from ..spec import ModuleCfg
from ..tenancy import current_clinic
from ..utils import fmt_date, fmt_phone, fmt_time, full_name, live_title, smart_title
from ..utils import (
    has_permission,
    natkey,
    now_str,
    parse_date,
    parse_datetime,
    today_str,
    to_decimal,
    validate_field,
)
from .auth import AuthState
from .context import PatientContextState
from .prefs import PrefsState

_OWN_NAME_MODELS = ("Appointment", "Consultation", "MedicationOrder")  # a doctor may only record these under their OWN physician code (scope.py)
_ROWS_CACHE: dict[tuple, tuple] = {}  # (clinic, module state, day) -> (data version, monotonic time, rows); see CrudMixin._load_rows
_ROWS_TTL = 15.0  # seconds: bounds staleness for writes made by OTHER processes (this process invalidates on every commit)

REF_LIMIT = 10  # max options sent to a searchable ref combobox
PAGE_SIZE = 10
MONTHS_CHIPS = 3  # appointments shown inside a calendar day cell before "+N more"


@dataclasses.dataclass
class CalChip:
    code: str = ""
    time: str = ""
    label: str = ""
    status: str = ""


HOUR_PX = 64  # height of one hour on the day/week time grid


@dataclasses.dataclass
class CalEvent:
    code: str = ""
    label: str = ""
    sub: str = ""
    time: str = ""
    meta: str = ""  # optional middle line (e.g. date of birth)
    desc: str = ""  # plain-text description shown on the block (visit type / specialty) - never a colour
    start: str = ""  # "HH:MM" start of the entry (used to pre-fill a booking opened from a shift block)
    top: str = "0px"
    height: str = "26px"
    left: str = "0%"
    width: str = "100%"
    bg: str = ""
    edge: str = ""
    opacity: str = "1"
    deco: str = "none"
    outline: str = "none"  # red outline = double-booked (same staff, overlapping time)
    conflict: bool = False


@dataclasses.dataclass
class CalDay:
    iso: str = ""
    dow: str = ""
    num: str = ""
    today: bool = False
    now_top: str = ""
    events: list[CalEvent] = dataclasses.field(default_factory=list)
    shade: list[dict[str, str]] = dataclasses.field(default_factory=list)  # off-shift blocks {"top","height"}


@dataclasses.dataclass
class CalCell:
    iso: str = ""
    day: str = ""
    in_month: bool = True
    today: bool = False
    selected: bool = False
    in_week: bool = False
    count: int = 0
    more: int = 0
    free: int = -1  # appointment form only: open 30-min slots that day across the visible doctors (-1 = not applicable)
    chips: list[CalChip] = dataclasses.field(default_factory=list)


def perm_key(cfg) -> str:
    return cfg.plural.lower().replace(" ", "_")


def next_code(s, model, prefix: str, width: int) -> str:
    top = 0
    for c in s.exec(select(model.code)).all():
        m = re.search(r"(\d+)$", c or "")
        if m:
            top = max(top, int(m.group(1)))
    return f"{prefix}{top + 1:0{width}d}"


def coerce(f, v: str, current=None):
    """Convert a validated form string to the Python type the model column expects."""
    if f.dtype in ("int", "float", "decimal"):
        if not v:
            if f.nullable:
                return None
            return {"int": 0, "float": 0.0}.get(f.dtype, Decimal("0.00"))
        if f.dtype == "int":
            return int(float(v))
        return float(v) if f.dtype == "float" else to_decimal(v)
    if f.kind == "date":
        return parse_date(v) if v else current
    if f.kind == "time":
        return v if valid_time_check(v) else (current if current is not None else "")
    return v


def valid_time_check(s: str) -> bool:
    try:
        datetime.strptime(s, "%H:%M")
        return True
    except (ValueError, TypeError):
        return False


def _field_display_value(f, raw_val) -> str:
    """Convert a raw model value to a string for the form input."""
    if raw_val is None:
        return ""
    if isinstance(raw_val, Decimal):
        return str(raw_val)
    if isinstance(raw_val, date):
        return raw_val.isoformat()
    if isinstance(raw_val, datetime):
        return raw_val.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(raw_val, bool):
        return "1" if raw_val else "0"
    return str(raw_val)


GRID_KINDS = ("select", "date", "time", "number", "text", "email", "tel")


def date_key_for(cfg) -> str:
    """Row key a date-range filter applies to ('' when the module has no visit/record date)."""
    keys = {f.key for f in cfg.fields if f.kind == "date"}
    if cfg.cal_date in keys:
        return cfg.cal_date
    if "date" in keys:
        return "date"
    if any(c.key == "timestamp" for c in cfg.cols):
        return "timestamp"  # audit-style logs: filter by day
    return "created_at" if hasattr(cfg.model, "created_at") else ""  # directory-style modules (Patients, Allergies, Services...): by date added


def time_key_for(cfg) -> str:
    """Row key a time-of-day filter applies to: a module with both a date and a 'time' field (Appointments, Consultations)."""
    return "time" if date_key_for(cfg) and any(f.key == "time" and f.kind == "time" for f in cfg.fields) else ""


def phys_key_for(cfg) -> str:
    if getattr(cfg, "phys_derived", ""):  # row key filled by the state's _decorate (e.g. Vitals -> physician of the linked appointment)
        return cfg.phys_derived
    for k in ("physician_code", "attending_physician_code"):
        if any(f.key == k and f.kind == "ref" for f in cfg.fields):
            return k
    return ""


def grid_fields(cfg) -> list:
    """Fields that can be edited per-row in the 'Individually' grid (anything that fits in one table cell)."""
    return [f for f in cfg.fields if f.kind in GRID_KINDS]


def _check_value(f, value: str) -> str:
    msg = validate_field(f, value)
    if not msg and not value and f.required:
        msg = f"{f.label} is required"
    return msg


def _visible(items, hide_staff, hide_types, cfg):
    return [i for i in items if i.get(cfg.cal_staff_key, "") not in hide_staff and i.get(cfg.cal_type_key, "") not in hide_types]


def _t12(mins: int):
    h = (mins // 60) % 24
    return (h % 12 or 12), mins % 60, ("AM" if h < 12 else "PM")


def _range_label(a: int, b: int) -> str:
    """'9:00–9:30 AM' (or '11:45 AM–12:15 PM' when it crosses noon) - short enough to fit a narrow event block."""
    ha, ma, pa = _t12(a)
    hb, mb, pb = _t12(b)
    return f"{ha}:{ma:02d}{'' if pa == pb else ' ' + pa}–{hb}:{mb:02d} {pb}"


def _now_top(now: datetime, cfg) -> str:
    mins = now.hour * 60 + now.minute
    if cfg.cal_start_hour * 60 <= mins <= cfg.cal_end_hour * 60:
        return f"{(mins - cfg.cal_start_hour * 60) / 60 * cfg.cal_hour_px:.1f}px"
    return ""


def _layout_events(items, cfg, color_by, sidx, tidx) -> list[CalEvent]:
    """Position a day's entries on the grid; entries that overlap in time share the width side by side."""
    lo, hi = cfg.cal_start_hour * 60, cfg.cal_end_hour * 60
    evs = []
    for it in sorted(items, key=lambda i: i["raw"]):
        try:
            h, m = (int(x) for x in it["raw"].split(":")[:2])
        except ValueError:
            continue
        start, end = h * 60 + m, h * 60 + m + int(it.get("dur") or cfg.cal_duration)
        if end <= lo or start >= hi:
            continue
        evs.append((start, end, it))
    # double-booking: same staff member, overlapping time, neither cancelled / no-show
    clash = set()
    live = [e for e in evs if cfg.cal_clash and e[2].get("status", "") not in ("Cancelled", "No Show") and e[2].get(cfg.cal_staff_key, "")]
    if cfg.cal_wave > 1:  # wave scheduling: sharing an hour is normal - only more than cal_wave patients in one hour is a clash
        waves: dict[tuple, list] = {}
        for s1, _, a in live:
            waves.setdefault((a.get(cfg.cal_staff_key), s1 // 60), []).append(a["code"])
        for codes in waves.values():
            if len(codes) > cfg.cal_wave:
                clash.update(codes)
    else:
        for i, (s1, e1, a) in enumerate(live):
            for s2, e2, b in live[i + 1:]:
                if a.get(cfg.cal_staff_key) == b.get(cfg.cal_staff_key) and s1 < e2 and s2 < e1:
                    clash.update((a["code"], b["code"]))
    # greedy lane assignment inside each overlapping cluster
    result = []
    group, lane_ends, gend = [], [], -1
    def close_group():
        n = max(1, len(lane_ends))
        for ev, lane in group:
            result.append((ev, lane, n))
    for ev in evs:
        start, end, _ = ev
        if group and start >= gend:
            close_group()
            group, lane_ends, gend = [], [], -1
        lane = next((i for i, le in enumerate(lane_ends) if le <= start), None)
        if lane is None:
            lane_ends.append(end)
            lane = len(lane_ends) - 1
        else:
            lane_ends[lane] = end
        group.append((ev, lane))
        gend = max(gend, end)
    if group:
        close_group()
    out = []
    for (start, end, it), lane, n in result:
        cs, ce = max(start, lo), min(end, hi)
        status = it.get("status", "")
        if cfg.cal_color_fixed:  # physicians: colour = the person; specialty is plain text under the name
            ci = sidx.get(it.get(cfg.cal_staff_key, ""), 0) % 8 + 1
        elif color_by == "Type":
            ci = tidx.get(it.get(cfg.cal_type_key, ""), 0) % 8 + 1
        elif color_by == "Status":
            ci = {"Completed": 6, "Seen": 6, "Cancelled": 8, "No Show": 7, "In Lobby": 5, "In Room": 5}.get(status, 3)
        else:
            ci = sidx.get(it.get(cfg.cal_staff_key, ""), 0) % 8 + 1
        gone = status in ("Cancelled", "No Show")
        out.append(CalEvent(
            code=it["code"], label=("⚠ " if it["code"] in clash else "") + ("✓ " if status in ("Completed", "Seen") else "") + it["label"],
            sub=it["sub"] + (" · DOUBLE-BOOKED" if it["code"] in clash else ""),
            outline="2px solid var(--cc-danger)" if it["code"] in clash else "none", conflict=it["code"] in clash,
            desc=it.get("desc", "") or it["sub"], time=_range_label(start, end), start=f"{start // 60:02d}:{start % 60:02d}",
            top=f"{(cs - lo) / 60 * cfg.cal_hour_px:.1f}px", height=f"{max(20.0, (ce - cs) / 60 * cfg.cal_hour_px - 2):.1f}px",
            meta=it.get("meta", ""),
            left=f"{lane * 100 / n:.2f}%", width=f"calc({100 / n:.2f}% - 3px)", bg=f"var(--cc-ev{ci}-bg)",
            edge=f"4px solid var(--cc-ev{ci}-bar)", opacity="0.55" if gone else "1", deco="line-through" if gone else "none"))
    return out


_TIME_RE = re.compile(r"^\d{1,2}:\d{2}")


def _shape_history(hist: list[dict]) -> list[dict]:
    """Split each feed entry ('A001 · Gio Tinan (P001) · 08:30 AM · Completed') into structured parts so the dialog can lay
    them out on separate lines: ref (record ID), title (who / what), detail (time, status...), dx (diagnosis on its own line)."""
    out = []
    for h in hist:
        parts = [p.strip() for p in h.get("text", "").split(" · ") if p.strip()]
        ref = parts[0] if parts else ""
        dx = next((p for p in parts[1:] if p.startswith("Dx:")), "")
        rest = [p for p in parts[1:] if not p.startswith("Dx:")]
        title = next((p for p in rest if not _TIME_RE.match(p)), ref)
        detail = " · ".join(p for p in rest if p != title)
        out.append({**h, "ref": ref, "title": title, "detail": detail, "dx": dx})
    return out


def column_widths(cfg, rows) -> tuple[dict[str, str], str]:
    """Stable column widths for a list table. Sized from the longest value of EVERY row of the module (and the header), so the
    columns are identical on every page / sort / filter and the table can use `table-layout: fixed` without ever cutting text.
    Very long values wrap inside their cell (see `.cc-fixed` CSS) instead of widening the column."""
    px, bold_px = 7.9, 8.6  # generous average glyph width at 13px (wide capitals / digits included)
    out: dict[str, str] = {}
    total = 0
    date_keys = {f.key for f in cfg.fields if f.kind == "date"}
    for c in cfg.cols:
        if c.kind == "text" and c.key in date_keys:
            dk = c.key + "_disp"
        elif c.fmt in ("stamp", "phone", "money"):
            dk = c.key + "_fmt"
        else:
            dk = c.key
        longest = 0
        for r in rows:
            v = r.get(dk, "")
            n = len(str(v)) if v not in (None, "") else 1
            if n > longest:
                longest = n
        head = len(c.label) * bold_px + 12 + (26 if c.sortable else 0)
        if c.kind == "badge":
            body = longest * 7.6 + 34
        elif c.kind == "allergy":
            body = min(longest * 7.6 + 34, 260)
        elif c.kind == "wrap":
            body = min(longest * 7.0 + 14, 420)
        elif c.kind == "bold":
            body = longest * bold_px + 14
        elif c.key.endswith("_code_name"):
            body = min(longest * px + 14, 170)
        elif c.key == "patient_code_name":
            body = min(longest * px + 38, 300)
        else:
            body = min(longest * px + 14, 320)
        if c.key == "balance_disp":
            body += 18
        w = int(max(head, body, 72)) + 2
        out[c.key] = f"{w}px"
        total += w
    return out, f"{total}px"


class CrudMixin(rx.State, mixin=True):
    CFG: ClassVar[ModuleCfg]

    # list view
    rows: list[dict[str, str]] = []
    col_w: dict[str, str] = {}  # fixed pixel width per column, sized from the LONGEST value in the whole module (not the visible page)
    tbl_w: str = "0px"  # sum of col_w; the table never gets narrower than this, so nothing is cut and nothing moves between pages
    search: str = ""
    facets: dict[str, list[str]] = {}  # selected values per filter facet: "filter" (status-like), "filter2", "phys"
    facet_open: str = ""  # which facet list is expanded in the Filters popover
    facet_q: str = ""  # type-to-search text inside the expanded facet list
    date_from: str = ""  # compound filters (audit 2.3)
    date_to: str = ""
    time_from: str = ""  # time-of-day range (HH:MM) for modules whose records have a time
    time_to: str = ""
    page: int = 1
    total: int = 0
    sort_key: str = ""
    sort_desc: bool = False
    loaded: bool = False
    # TUPLES on purpose: Reflex wraps every list / dict it hands out in a change-tracking MutableProxy, which made each pass over
    # thousands of rows (search, computed vars, reload) allocate one proxy per row. Tuples are never wrapped, so reads are plain-speed.
    # Never mutate in place: always assign a new tuple.
    _all: tuple[dict[str, str], ...] = ()
    _filtered: tuple[dict[str, str], ...] = ()
    # BACKEND-ONLY caches that make search / filter / sort / page clicks cheap (reset in _reload):
    _sorted_all: tuple = ()  # _all in the current sort order (sorting 7k rows with natkey on EVERY click was the main list cost)
    _sorted_hay: tuple = ()  # lower-cased search text per row of _sorted_all (built once, not per keystroke)
    _sorted_sig: tuple = ()  # (sort key, desc) that _sorted_all was built for
    _apply_sig: tuple = ()  # filter inputs that _filtered was built for: a page change only re-slices
    _by_code: dict = {}  # code -> row, so opening a record's modal is O(1) instead of scanning every row
    _psx: dict = {}  # patient code -> the same search data, for pickers that list patients rather than records
    _sx: dict = {}  # record code -> the patient's name / DOB / phone search data (kept off the rows sent to the browser)

    # form view
    form: dict[str, str] = {}
    errors: dict[str, str] = {}
    ref_opts: dict[str, list[dict[str, str]]] = {}  # per ref/select field: [{"label", "title", "sub"}] (sub = 2nd line, e.g. a phone number)
    qp_open: bool = False  # inline "new patient" dialog inside a form
    qp_field: str = ""  # the patient field that opened it
    qp: dict[str, str] = {}
    qp_err: dict[str, str] = {}
    qp_code: str = ""  # the Patient ID the new patient will most likely get (shown in the dialog header)
    ref_q: dict[str, str] = {}  # combobox search text per ref field
    ref_open: str = ""  # key of the combobox whose list is open
    ref_more: dict[str, bool] = {}  # True when a list was truncated to the top matches
    view_patient_code: str = ""  # patient behind the record being viewed (for "Open patient context")
    view_alert: str = ""  # red allergy banner text for the view dialog
    editing_code: str = ""
    next_form: str = ""  # "route|key1,key2" set by "Save & add <sibling>": after a successful save, open that form for the same patient
    code_preview: str = ""
    saving: bool = False
    _ctx: dict = {}
    _actor_name: str = ""
    _actor_role: str = ""
    _actor_fullname: str = ""

    # delete + view dialogs
    delete_open: bool = False
    delete_code: str = ""
    delete_label: str = ""
    view_open: bool = False
    view_code: str = ""
    view_title: str = ""
    view_items: list[dict[str, str]] = []
    view_history: list[dict[str, str]] = []

    # bulk selection / bulk edit / bulk delete
    selected: list[str] = []
    bulk_open: bool = False
    bulk_mode: str = "Same value"  # "Same value" | "Individually"
    bulk_on: list[str] = []  # field keys ticked in "Same value" mode
    bulk_vals: dict[str, str] = {}
    bulk_error: str = ""
    grid_rows: list[dict[str, str]] = []  # "Individually" mode: one editable row per selected record
    grid_orig: dict[str, dict[str, str]] = {}
    bulk_delete_open: bool = False

    # print modal
    print_open: bool = False
    print_scope: str = "view"  # selected | patient | page | view | everything
    print_patient: str = ""  # committed choice, "Gio Tinan · Jun 17, 1971 · 0918 399 8698"
    print_q: str = ""  # text typed in the patient box (may not be committed yet)
    print_list_open: bool = False
    hist_kind: str = "All"  # visit & activity history quick filter (type)
    hist_q: str = ""  # ... and free-text filter (patient / diagnosis / date)

    # list | calendar
    view_mode: str = "list"
    cal_year: int = 0
    cal_month: int = 0
    cal_year_bump: int = 0  # bumped to force the year box to re-render after bad input
    cal_day: str = ""
    # BACKEND-ONLY (underscore): public vars are pushed to the browser on every change, and this one holds every record by day (6+ MB for a
    # busy clinic). Only the computed cal_days / cal_cells / ... below are rendered. Tuple values: never wrapped in a change-tracking proxy.
    _cal_map: dict[str, tuple[dict[str, str], ...]] = {}
    cal_view: str = "Week"  # Day | Week | Month
    cal_color_by: str = "Staff"  # Staff | Type | Status
    cal_hide_staff: list[str] = []
    cal_hide_types: list[str] = []
    cal_staff_all: list[dict[str, str]] = []
    cal_shifts: dict[str, dict[str, str]] = {}  # physician code -> {"days": "Mon,Tue", "start": "08:00", "end": "17:00"}
    cal_types_all: list[str] = []

    # ------------------------------------------------------------------ hooks (override) --
    def _decorate(self, row: dict, raw: dict, ctx: dict) -> None:
        """Add display / computed keys to a table row."""

    def _validate_extra(self, s, data: dict, editing: str) -> dict:
        """Cross-field / DB-level business rules. Return {field_key: message}."""
        return {}

    def _base_query(self):
        """Which rows this module lists (override to show a filtered view of a table, e.g. the dispensing log)."""
        return select(self.CFG.model)

    def _after_save(self, s, obj, old: dict | None) -> None:
        """Side effects inside the same transaction (stock deduction, status updates...)."""

    def _before_delete(self, s, obj) -> str:
        """Return a message to block deletion (referential integrity), or ''."""
        return ""

    def _after_delete(self, s, obj) -> None:
        """Side effects when a record is deleted."""

    def _on_form_loaded(self) -> None:
        """Hook: runs at the end of load_form (form, ctx and ref options are ready)."""

    def _on_field_change(self, key: str, value: str) -> None:
        """React to a form change (auto-fill dependent fields)."""

    def _history(self, s, code: str, ctx: dict) -> list[dict]:
        return []

    def _view_extra(self, s, code: str, ctx: dict) -> list[dict]:
        """Extra {label, value} items appended to the read-only detail view."""
        return []

    def _after_reload(self) -> None:
        """Called after the list is (re)loaded - e.g. to compute summary stats."""

    # ------------------------------------------------------------------ computed vars --
    @rx.var
    def total_pages(self) -> int:
        return max(1, math.ceil(self.total / PAGE_SIZE))

    @rx.var
    def page_numbers(self) -> list[int]:
        last = max(1, math.ceil(self.total / PAGE_SIZE))
        lo = max(1, min(self.page - 2, last - 4))
        return list(range(lo, min(last, lo + 4) + 1))

    @rx.var
    def showing_text(self) -> str:
        if self.total == 0:
            return "No records found"
        a = (self.page - 1) * PAGE_SIZE + 1
        b = min(self.page * PAGE_SIZE, self.total)
        cfg = self.CFG
        noun = (cfg.noun if self.total != 1 else (cfg.noun_one or cfg.noun)) or cfg.plural.lower()
        if self.total == 1:
            return f"Showing 1 of 1 {noun}"
        return f"Showing {a}–{b} of {self.total} {noun}"

    @rx.var
    def form_title(self) -> str:
        return f"Edit {self.CFG.singular}" if self.editing_code else f"Add New {self.CFG.singular}"

    @rx.var
    def today_active(self) -> bool:
        t = today_str()
        return self.date_from == t and self.date_to == t

    @rx.var
    def has_filter_value(self) -> bool:
        return bool(self.search or self.date_from or self.date_to or self.time_from or self.time_to or any(self.facets.values()))

    @rx.var
    def facet_count(self) -> int:
        """Number shown on the Filters button: selected facet values + date range (search has its own box)."""
        return sum(len(v) for v in self.facets.values()) + (1 if (self.date_from or self.date_to) else 0) + (1 if (self.time_from or self.time_to) else 0)

    @rx.var
    def filter_chips(self) -> list[dict[str, str]]:
        """Active filters as removable chips (shown above the table and inside the Filters popover)."""
        chips = []
        if self.search:
            chips.append({"key": "search", "label": f"Search: {self.search}"})
        for fk in ("filter", "filter2", "phys"):
            for v in self.facets.get(fk, []):
                chips.append({"key": f"facet:{fk}:{v}", "label": self._facet_label(fk, v)})
        if self.date_from:
            chips.append({"key": "date_from", "label": f"From {self.date_from}"})
        if self.date_to:
            chips.append({"key": "date_to", "label": f"To {self.date_to}"})
        if self.time_from:
            chips.append({"key": "time_from", "label": f"From {fmt_time(self.time_from)}"})
        if self.time_to:
            chips.append({"key": "time_to", "label": f"To {fmt_time(self.time_to)}"})
        return chips

    @staticmethod
    def _facet_label(fk: str, v: str) -> str:
        return v.split(" - ", 1)[-1].split(" (")[0] if fk == "phys" else v

    def _facet_defs(self, filter2_opts: list, phys_opts: list) -> list[tuple[str, str, list[str]]]:
        """(key, label, all options) for every dropdown filter this module has."""
        cfg = self.CFG

        def nice(all_label: str) -> str:
            w = all_label.removeprefix("All ").removeprefix("Any ").strip() or "Filter"
            w = w[:-2] if w.endswith("ses") else w[:-1] if w.endswith("s") and not w.endswith("ss") else w
            return w[:1].upper() + w[1:]
        out = []
        if cfg.filter_key:
            out.append(("filter", nice(cfg.filter_all), list(cfg.filter_options)))
        if cfg.filter2_key:
            out.append(("filter2", nice(cfg.filter2_all), [o for o in filter2_opts if o != cfg.filter2_all]))
        if phys_key_for(cfg):
            out.append(("phys", "Physician", [o for o in phys_opts if o != "Any physician"]))
        return out

    @rx.var
    def facet_pills(self) -> list[dict[str, str]]:
        """One pill per dropdown filter: label, how many values are selected, and whether its list is expanded."""
        return [{"key": k, "label": lb, "count": str(len(self.facets.get(k, []))), "open": "1" if self.facet_open == k else ""}
                for k, lb, _o in self._facet_defs(self.filter2_options, self.phys_options)]

    @rx.var
    def facet_opts(self) -> list[dict[str, str]]:
        """Options of the expanded facet (filtered by the search box), each flagged on/off."""
        q = self.facet_q.strip().lower()
        for k, _lb, opts in self._facet_defs(self.filter2_options, self.phys_options):
            if k == self.facet_open:
                sel = set(self.facets.get(k, []))
                return [{"v": o, "show": self._facet_label(k, o), "on": "1" if o in sel else ""}
                        for o in opts if not q or q in o.lower()]
        return []

    @rx.var
    def filter2_options(self) -> list[str]:
        k = self.CFG.filter2_key
        if not k:
            return []
        return [self.CFG.filter2_all] + sorted({str(r.get(k, "")) for r in self._all if r.get(k, "")})

    @rx.var
    def phys_options(self) -> list[str]:
        pk = phys_key_for(self.CFG)
        if not pk:
            return []
        return ["Any physician"] + sorted({r.get(pk + "_disp", "") for r in self._all if r.get(pk, "")})

    @rx.var
    def sel_count(self) -> int:
        return len(self.selected)

    @rx.var
    def page_all_selected(self) -> bool:
        return bool(self.rows) and all(r["code"] in self.selected for r in self.rows)

    @rx.var
    def can_select_more(self) -> bool:
        """True when the whole page is ticked but more matching records exist on other pages."""
        return self.page_all_selected and self.total > len(self.selected)

    @rx.var
    def cal_title(self) -> str:
        if not self.cal_day:
            return ""
        d = date.fromisoformat(self.cal_day)
        return d.strftime("%A, %B %d, %Y") if self.cal_view == "Day" else d.strftime("%B %Y")

    @rx.var
    def cal_month_name(self) -> str:
        return calendar.month_name[self.cal_month] if 1 <= self.cal_month <= 12 else ""

    @rx.var
    def cal_year_txt(self) -> str:
        return f"{self.cal_year}" if self.cal_year else ""

    @rx.var
    def cal_year_key(self) -> str:
        return f"{self.cal_year}-{self.cal_year_bump}"

    @rx.var
    def cal_day_label(self) -> str:
        return date.fromisoformat(self.cal_day).strftime("%A, %B %d, %Y") if self.cal_day else "Select a day"

    @rx.var
    def mini_title(self) -> str:
        return date(self.cal_year, self.cal_month, 1).strftime("%B %Y") if self.cal_year else ""

    @rx.var
    def cal_agenda(self) -> list[dict[str, str]]:
        return _visible(self._cal_map.get(self.cal_day, ()), self.cal_hide_staff, self.cal_hide_types, self.CFG)

    @rx.var
    def cal_staff(self) -> list[dict[str, str]]:
        return [{**p, "on": "0" if p["code"] in self.cal_hide_staff else "1"} for p in self.cal_staff_all]

    @rx.var
    def cal_types(self) -> list[dict[str, str]]:
        return [{"name": t, "bar": f"var(--cc-ev{i % 8 + 1}-bar)", "on": "0" if t in self.cal_hide_types else "1"}
                for i, t in enumerate(self.cal_types_all)]

    @rx.var
    def cal_new_extra(self) -> str:
        """If exactly one staff member is left visible, new entries made from the grid are pre-assigned to them."""
        on = [p["code"] for p in self.cal_staff_all if p["code"] not in self.cal_hide_staff]
        key = self.CFG.cal_staff_param or self.CFG.cal_staff_key
        return f"&{key}={on[0]}" if len(on) == 1 and key else ""

    @rx.var
    def cal_cells(self) -> list[CalCell]:
        """Month grid, used for the mini calendar and the Month view."""
        if not self.cal_year:
            return []
        today = date.today().isoformat()
        sel = date.fromisoformat(self.cal_day) if self.cal_day else date.today()
        wk0 = sel - timedelta(days=(sel.weekday() + 1) % 7)
        cells = []
        for week in calendar.Calendar(firstweekday=6).monthdatescalendar(self.cal_year, self.cal_month):
            for d in week:
                iso = d.isoformat()
                items = _visible(self._cal_map.get(iso, ()), self.cal_hide_staff, self.cal_hide_types, self.CFG)
                if self.cal_view == "Day":
                    in_week = d == sel
                elif self.cal_view == "Week":
                    in_week = wk0 <= d < wk0 + timedelta(days=7)
                else:
                    in_week = False
                cells.append(CalCell(
                    iso=iso, day=str(d.day), in_month=d.month == self.cal_month, today=iso == today, selected=iso == self.cal_day,
                    in_week=in_week, count=len(items), more=max(0, len(items) - MONTHS_CHIPS), free=self._cell_free(d),
                    chips=[CalChip(code=i["code"], time=i["time"], label=i["label"], status=i["status"]) for i in items[:MONTHS_CHIPS]]))
        return cells

    @rx.var
    def cal_days(self) -> list[CalDay]:
        """Day / Week time-grid columns, each with its entries positioned (and split into lanes when they overlap)."""
        cfg = self.CFG
        if not self.cal_day or not cfg.cal_date:
            return []
        d0 = date.fromisoformat(self.cal_day)
        days = [d0] if self.cal_view == "Day" else [d0 - timedelta(days=(d0.weekday() + 1) % 7) + timedelta(days=i) for i in range(7)]
        sidx = {p["code"]: i for i, p in enumerate(self.cal_staff_all)}
        tidx = {t: i for i, t in enumerate(self.cal_types_all)}
        out = []
        now = datetime.now()
        for d in days:
            iso = d.isoformat()
            items = _visible(self._cal_map.get(iso, ()), self.cal_hide_staff, self.cal_hide_types, cfg)
            out.append(CalDay(iso=iso, dow=d.strftime("%a").upper(), num=str(d.day), today=d == now.date(),
                              now_top=_now_top(now, cfg) if d == now.date() else "",
                              events=_layout_events(items, cfg, self.cal_color_by, sidx, tidx), shade=self._shade_for(d)))
        return out

    # ------------------------------------------------------------------ helpers --
    def _bulk_fields(self) -> list:
        return [f for f in self.CFG.fields
                if (f.bulk if f.bulk is not None else f.kind in ("select", "date", "time"))]

    def _load_shifts(self) -> dict:
        from ..models import Physician
        with rx.session() as s:
            return {d.code: {"days": d.available_days, "start": d.start_time, "end": d.end_time,
                             "spec": d.specialization, "active": "1" if d.status == "Active" else "0"}
                    for d in s.exec(select(Physician)).all()}

    def _shade_for(self, d: date) -> list[dict[str, str]]:
        """Grey blocks for hours outside the shift - only when exactly one staff member is shown (shifts differ per person)."""
        cfg = self.CFG
        on = [p["code"] for p in self.cal_staff_all if p["code"] not in self.cal_hide_staff]
        sh = self.cal_shifts.get(on[0]) if len(on) == 1 else None
        if not sh:
            return []
        lo, hi = cfg.cal_start_hour * 60, cfg.cal_end_hour * 60
        px = lambda a, b: {"top": f"{(a - lo) / 60 * cfg.cal_hour_px:.1f}px", "height": f"{(b - a) / 60 * cfg.cal_hour_px:.1f}px"}  # noqa: E731
        if d.strftime("%a") not in sh["days"].split(","):
            return [px(lo, hi)]
        try:
            s_, e_ = (int(x) * 60 + int(y) for x, y in (sh["start"].split(":")[:2], sh["end"].split(":")[:2]))
        except ValueError:
            return []
        out = []
        if s_ > lo:
            out.append(px(lo, min(s_, hi)))
        if e_ < hi:
            out.append(px(max(e_, lo), hi))
        return out

    def _cell_free(self, d: date) -> int:
        """Hook: open slots on a month-grid day (only the appointment form shows this); -1 hides the badge."""
        return -1

    def _cal_init(self):
        if not self.cal_year:
            t = date.today()
            self.cal_year, self.cal_month, self.cal_day = t.year, t.month, t.isoformat()

    def _build_cal_map(self, rows: list[dict]):
        cfg = self.CFG
        m: dict[str, list[dict[str, str]]] = {}
        for r in rows:
            d = r.get(cfg.cal_date, "")
            if d:
                m.setdefault(d, []).append({
                    **r, "raw": r.get(cfg.cal_time, ""), "time": r.get(cfg.cal_time_disp, "") or r.get(cfg.cal_time, ""),
                    "label": r.get(cfg.cal_label, ""), "sub": r.get(cfg.cal_sub, ""), "status": r.get(cfg.status_key, ""),
                    "meta": r.get(cfg.cal_meta_key, "") if cfg.cal_meta_key else "",
                    "desc": r.get(cfg.cal_desc_key, "") if cfg.cal_desc_key else r.get(cfg.cal_sub, "")})
        for items in m.values():
            items.sort(key=lambda i: i["raw"])
        self._cal_map = {d: tuple(v) for d, v in m.items()}

    def _apply_record(self, s, actor: str, code: str, changes: dict[str, str], note: str = "") -> str:
        """Apply {field: value} to one record, running its own business rules. Returns an error message, or "" on success."""
        cfg = self.CFG
        obj = s.exec(select(cfg.model).where(cfg.model.code == code)).first()
        if not obj:
            return "Record no longer exists"
        fmap = {x.key: x for x in cfg.fields}
        old = model_to_dict(obj)
        data = {x.key: _field_display_value(x, getattr(obj, x.key, None)) for x in cfg.fields}
        changes = {k: (smart_title(v, fmap[k].title) if fmap[k].title and v else v) for k, v in changes.items()}
        for k, v in changes.items():
            msg = _check_value(fmap[k], v)
            if msg:
                return msg if msg.lower().startswith(fmap[k].label.lower()) else f"{fmap[k].label}: {msg}"
            data[k] = v
        errs = self._validate_extra(s, data, code)
        if errs:
            return next(iter(errs.values()))
        for k, v in changes.items():
            setattr(obj, k, coerce(fmap[k], v, getattr(obj, k, None)))
        s.add(obj)
        s.flush()
        self._after_save(s, obj, old)
        detail = "; ".join(f"{fmap[k].label}: {old.get(k, '')} → {getattr(obj, k, '')}" for k in changes)
        self._audit(s, actor, "UPDATE", code, detail + note)
        return ""

    def _apply_change(self, s, actor: str, codes: list[str], f, value: str):
        """One field, one value, many records. -> (ok_count, ["CODE: reason", ...])"""
        ok, failed = 0, []
        for code in codes:
            err = self._apply_record(s, actor, code, {f.key: value})
            if err == "Record no longer exists":
                continue
            if err:
                failed.append(f"{code}: {err}")
            else:
                ok += 1
        return ok, failed

    def _row(self, raw: dict, ctx: dict) -> dict:
        row = {}
        for k, v in raw.items():
            if isinstance(v, Decimal):
                row[k] = str(v)
            elif isinstance(v, date):
                row[k] = v.isoformat()
            elif isinstance(v, datetime):
                row[k] = v.strftime("%Y-%m-%d %H:%M:%S")
            elif v is None:
                row[k] = ""
            else:
                row[k] = str(v)
        for f in self.CFG.fields:
            if f.kind == "ref":
                lab = ctx["labels"][f.ref].get(raw.get(f.key, ""), "")
                row[f.key + "_disp"] = lab or row.get(f.key, "")
                row[f.key + "_name"] = (ctx["short"]["patient"].get(raw.get(f.key, ""), "") if f.ref == "patient" else "") or (
                    lab.split(" - ", 1)[-1] if lab else row.get(f.key, ""))
            elif f.kind == "date":
                from ..utils import fmt_date
                row[f.key + "_disp"] = fmt_date(raw.get(f.key))
            elif f.kind == "time":
                from ..utils import fmt_time
                row[f.key + "_disp"] = fmt_time(raw.get(f.key, ""))
        from ..utils import fmt_money, fmt_phone, fmt_stamp
        for c in self.CFG.cols:  # pre-formatted display values for money / timestamp / phone columns
            if c.fmt:
                v = row.get(c.key, "")
                row[c.key + "_fmt"] = (fmt_stamp(v, assume_utc=c.key == "timestamp") if c.fmt == "stamp" else fmt_phone(v) if c.fmt == "phone"
                                       else (fmt_money(v) if v not in ("", None) else "—"))
        row["has_allergy"] = "1" if raw.get("patient_code") and ctx["allergies"].get(raw["patient_code"]) else ""
        self._decorate(row, raw, ctx)
        return row

    def _apply(self):
        cfg = self.CFG
        key = self.sort_key or cfg.default_sort
        desc = self.sort_desc if self.sort_key else cfg.default_desc
        q = self.search.strip().lower()
        fac = tuple((k, tuple(v)) for k, v in sorted(self.facets.items()))
        sig = (q, fac, self.date_from, self.date_to, self.time_from, self.time_to, key, desc)
        if sig != self.get_value("_apply_sig") or not self.get_value("_filtered") and self._all:
            # 1) sort ONCE per (sort key, direction); filtering below keeps that order, so no re-sort per click
            if self.get_value("_sorted_sig") != (key, desc):
                srt = sorted(self._all, key=lambda r: natkey(r.get(key, "")), reverse=desc)
                self._sorted_all, self._sorted_hay, self._sorted_sig = tuple(srt), (), (key, desc)
            rows = self._sorted_all
            if q:  # name, date of birth (08/21/1999, Aug 21 1999, ...) and contact number work on every list, through the row's patient
                keys = cfg.search_keys
                hay = self.get_value("_sorted_hay")
                if not hay:
                    hay = tuple(" ".join((r.get(k, "") for k in keys) if keys else r.values()).lower() for r in rows)
                    self._sorted_hay = hay
                sx = self.get_value("_sx")  # raw dict: .get() on the tracked proxy cost an allocation per row
                rows = [r for r, h in zip(rows, hay) if sx_match(q, h, sx.get(r.get("code", "")))]
            sel = self.facets.get("filter", [])
            if cfg.filter_key and sel:
                rows = [r for r in rows if r.get(cfg.filter_key, "") in sel]
            dk = date_key_for(cfg)
            if dk and self.date_from:
                rows = [r for r in rows if str(r.get(dk, ""))[:10] >= self.date_from]
            if dk and self.date_to:
                rows = [r for r in rows if str(r.get(dk, ""))[:10] and str(r.get(dk, ""))[:10] <= self.date_to]
            tk = time_key_for(cfg)
            if tk and self.time_from:
                rows = [r for r in rows if str(r.get(tk, ""))[:5] >= self.time_from]
            if tk and self.time_to:
                rows = [r for r in rows if str(r.get(tk, ""))[:5] and str(r.get(tk, ""))[:5] <= self.time_to]
            sel2 = self.facets.get("filter2", [])
            if cfg.filter2_key and sel2:
                rows = [r for r in rows if str(r.get(cfg.filter2_key, "")) in sel2]
            pk = phys_key_for(cfg)
            selp = {label_to_code(x) for x in self.facets.get("phys", [])}
            if pk and selp:
                rows = [r for r in rows if r.get(pk, "") in selp]
            self._filtered = tuple(rows)
            self._apply_sig = sig
            if cfg.cal_date:
                self._build_cal_map(rows)
        rows = self._filtered
        self.total = len(rows)
        pages = max(1, math.ceil(self.total / PAGE_SIZE))
        self.page = min(max(self.page, 1), pages)
        self.rows = list(rows[(self.page - 1) * PAGE_SIZE: self.page * PAGE_SIZE])

    def _load_rows(self, s, ctx) -> list[dict[str, str]]:
        """Every row of this module as display dicts. Switching pages used to re-read and re-build thousands of rows each time; the
        result is now cached per clinic + module + day and dropped on ANY committed write (same rule as build_ctx), with a short TTL
        for writes made by other processes. Each caller gets its own shallow copies, so nothing can mutate the cache."""
        key = (current_clinic() or "", scope_key(), f"{type(self).__module__}.{type(self).__qualname__}", date.today().isoformat())  # per scope: a doctor's rows are never served to anyone else
        ver, now = data_version() + table_version(self.CFG.model.__tablename__), time.monotonic()  # audit/session writes do not drop other modules' rows
        hit = _ROWS_CACHE.get(key)
        if hit and hit[0] == ver and now - hit[1] < _ROWS_TTL:
            return [dict(r) for r in hit[2]]
        rows = [self._row(o.model_dump(), ctx) for o in s.exec(self._base_query()).all()]  # plain local list: no proxy overhead
        _ROWS_CACHE[key] = (ver, now, tuple(dict(r) for r in rows))  # `ver` was read BEFORE the query: a write during it invalidates the entry
        return rows

    def _reload(self):
        with rx.session() as s:
            ctx = build_ctx(s)
            all_rows = self._load_rows(s, ctx)
        self._all = tuple(all_rows)
        self.col_w, self.tbl_w = column_widths(self.CFG, all_rows)
        self._sorted_sig, self._sorted_all, self._sorted_hay, self._apply_sig = (), (), (), ()  # new data: drop the sort / search / filter caches
        self._by_code = {r["code"]: r for r in all_rows}
        pat_module = self.CFG.model.__name__ == "Patient"
        psx = ctx["psx"]
        self._sx = {r["code"]: psx.get(r["code"] if pat_module else r.get("patient_code", "")) for r in all_rows}
        self._psx = psx
        self.loaded = True
        cfg = self.CFG
        if cfg.cal_date:
            people = {r.get(cfg.cal_staff_key, ""): r.get(cfg.cal_staff_label, "") for r in all_rows if r.get(cfg.cal_staff_key, "")}
            self.cal_shifts = self._load_shifts() if cfg.cal_staff_key in ("physician_code", "code") else {}
            self.cal_staff_all = [{"code": c, "name": n, "spec": self.cal_shifts.get(c, {}).get("spec", ""), "bar": f"var(--cc-ev{i % 8 + 1}-bar)"}
                                  for i, (c, n) in enumerate(sorted(people.items()))]
            self.cal_types_all = sorted({r.get(cfg.cal_type_key, "") for r in all_rows if r.get(cfg.cal_type_key, "")})
        known = {r["code"] for r in all_rows}
        self.selected = [c for c in self.selected if c in known]
        self._apply()
        self._after_reload()

    def _compute_opts(self):
        opts: dict[str, list[dict[str, str]]] = {}
        more: dict[str, bool] = {}
        pdisp = self._ctx.get("pdisp", {})
        for f in self.CFG.fields:
            if f.kind == "select":  # static option lists get the same type-to-search combobox
                q = (self.ref_q.get(f.key, "") or "").strip().lower()
                hits = [o for o in f.options if q in o.lower()] if q else list(f.options)
                opts[f.key] = [{"label": o, "title": o, "sub": ""} for o in hits[:50]]
                more[f.key] = False
            elif f.kind == "ref":
                pcode = label_to_code(self.form.get(f.depends, "")) if f.depends else ""
                allopts = ref_options(self._ctx, f.ref, pcode)
                sc = current_scope()
                if sc is not None and f.key == "physician_code" and self.CFG.model.__name__ in _OWN_NAME_MODELS:
                    allopts = [o for o in allopts if label_to_code(o) == sc.physician_code]  # doctors only ever pick themselves here
                q = (self.ref_q.get(f.key, "") or "").strip().lower()
                if q and f.ref == "patient":  # patients are found by name, date of birth or contact number
                    psx = self._ctx.get("psx", {})
                    hits = [o for o in allopts if sx_match(q, o.lower(), psx.get(label_to_code(o)))]
                else:
                    hits = [o for o in allopts if q in o.lower()] if q else allopts
                top = hits[:REF_LIMIT]  # only the top matches ever reach the browser
                opts[f.key] = [{"label": o, "title": pdisp[label_to_code(o)]["title"], "sub": pdisp[label_to_code(o)]["sub"]}
                               if f.ref == "patient" and label_to_code(o) in pdisp else {"label": o, "title": o, "sub": ""} for o in top]
                more[f.key] = len(hits) > REF_LIMIT
        self.ref_opts = opts
        self.ref_more = more

    @rx.var
    def ref_shown(self) -> dict[str, str]:
        """What each picked reference shows in its box: a patient reads 'Name · Aug 21, 1999' instead of 'P001 - Name'."""
        disp = (getattr(self, "_ctx", None) or {}).get("disp", {})
        return {f.key: disp.get(self.form.get(f.key, ""), self.form.get(f.key, "")) for f in self.CFG.fields if f.kind == "ref"}

    # ---- quick-add patient: a small dialog inside any form with a Patient field, so a walk-in can be registered and picked in one go
    @rx.event
    def qp_show(self, key: str):
        from .people import PatientState
        from ..models import Patient
        self.qp_open, self.qp_field, self.ref_open = True, key, ""
        self.qp, self.qp_err = {k: "" for k in ("first_name", "middle_name", "last_name", "dob", "gender", "phone", "email", "address")}, {}
        try:
            with rx.session() as s:
                self.qp_code = next_code(s, Patient, PatientState.CFG.prefix, PatientState.CFG.width)
        except Exception:
            self.qp_code = ""

    @rx.event
    def qp_set(self, k: str, v: str):
        mode = {"first_name": "name", "middle_name": "name", "last_name": "name", "address": "address"}.get(k)
        if mode and v:
            v = live_title(v, mode)  # Title Case as the person types
        self.qp[k] = v
        self.qp_err.pop(k, None)

    @rx.event
    def qp_norm(self, k: str):
        """On blur in the quick-add dialog: Title Case names and address."""
        mode = {"first_name": "name", "middle_name": "name", "last_name": "name", "address": "address"}.get(k)
        cur = self.qp.get(k, "")
        if mode and cur:
            new = smart_title(cur, mode)
            if new != cur:
                self.qp[k] = new

    @rx.event
    def qp_cancel(self):
        self.qp_open = False

    @rx.event
    def set_qp_open(self, v: bool):
        self.qp_open = v

    @rx.event
    async def qp_save(self):
        from .people import PatientState
        from ..models import Patient
        actor = await self._actor()
        if not actor or not await self._check_permission("patients.write"):
            return rx.toast.error("You do not have permission to register patients.")
        pf = {f.key: f for f in PatientState.CFG.fields}
        data = {f.key: "" for f in PatientState.CFG.fields}
        data.update({k: (v or "").strip() for k, v in self.qp.items()})
        for k, mode in (("first_name", "name"), ("middle_name", "name"), ("last_name", "name"), ("address", "address")):
            if data.get(k):
                data[k] = smart_title(data[k], mode)
        errs = {}
        for k in ("first_name", "last_name", "dob", "gender", "phone", "address", "email"):
            if k == "email" and not data[k]:
                continue  # optional
            if k not in pf:  # field not defined in this build's Patient spec: only enforce the required address
                if k == "address" and not data[k]:
                    errs[k] = "Address is required."
                continue
            msg = validate_field(pf[k], data[k])
            if msg:
                errs[k] = msg
        with rx.session() as s:
            if not errs:
                errs.update({k: v for k, v in PatientState._validate_extra(None, s, data, "").items() if k in self.qp})
            if errs:
                self.qp_err = errs
                return rx.toast.error("Please fix the highlighted fields.")
            code = next_code(s, Patient, PatientState.CFG.prefix, PatientState.CFG.width)
            s.add(Patient(code=code, first_name=data["first_name"], middle_name=data["middle_name"], last_name=data["last_name"],
                          dob=coerce(pf["dob"], data["dob"]), gender=data["gender"], phone=data["phone"], email=data["email"], address=data["address"],
                          created_at=datetime.now(timezone.utc)))
            s.add(AuditLog(timestamp=datetime.now(timezone.utc), username=actor, action="CREATE", entity="Patient", entity_code=code,
                           detail="Registered from a form (quick-add dialog)"))
            s.commit()
            self._ctx = build_ctx(s)
        self.qp_open = False
        self.set_field(self.qp_field, self._ctx["labels"]["patient"][code])
        return rx.toast.success(f"Patient {code} registered and selected.")

    @rx.event
    def ref_focus(self, key: str):
        self.ref_open = key
        self._compute_opts()

    @rx.event
    def ref_search(self, key: str, q: str):
        self.ref_q[key] = q
        self.ref_open = key
        self._compute_opts()

    @rx.event
    def ref_close(self):
        self.ref_open = ""

    @rx.event
    def ref_pick(self, key: str, opt: str):
        self.ref_q[key] = ""
        self.ref_open = ""
        self.set_field(key, opt)
        self._compute_opts()

    @rx.event
    def ref_clear(self, key: str):
        self.ref_q[key] = ""
        self.set_field(key, "")
        self._compute_opts()

    async def _actor(self) -> str:
        auth = await self.get_state(AuthState)
        if auth.is_authed:  # remembered for module rules that depend on WHO is acting (e.g. a doctor may only edit their own schedule)
            self._actor_name, self._actor_role, self._actor_fullname = auth.username, auth.role, auth.full_name
        return auth.username if auth.is_authed else ""

    async def _check_permission(self, permission: str) -> bool:
        auth = await self.get_state(AuthState)
        if not auth.is_authed:
            return False
        return has_permission(auth.role, permission)

    def _audit(self, s, actor: str, action: str, code: str, detail: str):
        s.add(AuditLog(timestamp=datetime.now(timezone.utc), username=actor, action=action, entity=self.CFG.singular,
                       entity_code=code, detail=detail[:480]))

    async def _deliver_pdf(self, perm: str, build, code: str, filename: str, label: str, entity: str = ""):
        """Permission-check, build a PDF with build(session, code) -> bytes | error str, audit the disclosure, download."""
        actor = await self._actor()
        if not actor:
            return rx.redirect("/login")
        if not await self._check_permission(perm):
            return rx.toast.error("You do not have permission to generate this document.")
        with rx.session() as s:
            result = build(s, code)
            if isinstance(result, str):
                return rx.toast.error(result, duration=6000)
            s.add(AuditLog(timestamp=datetime.now(timezone.utc), username=actor, action="DOWNLOAD", entity=entity or self.CFG.singular,
                           entity_code=code, detail=f"Generated {label} PDF"))
            s.commit()
        return [rx.download(data=result, filename=filename), rx.toast.success(f"{label} generated for {code}.")]

    # ------------------------------------------------------------------ list handlers --
    @rx.event
    async def load_list(self):
        cfg = self.CFG
        if cfg.model is Appointment:  # a visit nobody arrived for is a No Show from the next day on, even if the dashboard was not opened
            import asyncio
            from ..rollover import run_catch_up
            asyncio.get_running_loop().run_in_executor(None, run_catch_up)  # off the page-load path: the page never waits on it (the 1-min background loop covers the rest)
        self.search, self.page = "", 1
        self.facets, self.facet_open, self.facet_q = {}, "", ""
        self.date_from = self.date_to = self.time_from = self.time_to = ""
        self.selected = []
        await self._restore_prefs()
        q = self.router.url.query_parameters or {}
        q_start = (q.get("start") or q.get("date") or "")[:10]
        q_end = (q.get("end") or q.get("date") or "")[:10]
        if q_start or q_end:
            self.date_from, self.date_to = q_start, q_end
        if q.get("paid") == "1" and cfg.filter_key and "Paid" in cfg.filter_options:
            self.facets = {**self.facets, "filter": ["Paid"]}
        if cfg.cal_date:
            self._cal_init()
        self._apply_deep_link(q)
        self._reload()
        open_code = str(q.get("open", "")).strip()[:20]  # e.g. /appointments?open=A001 from a Visit link on another page
        if open_code and open_code in self.get_value("_by_code"):
            return self.view_row(open_code)

    def _apply_deep_link(self, q: dict):
        """Assistant / external deep links: ?q=text &filter=Pending &filter2=.. &phys=DR001 &view=calendar &mode=Week &today=1.

        Applied after the saved prefs so a link always wins; unknown values are ignored (never raises)."""
        cfg = self.CFG
        try:
            text = q.get("q") or q.get("patient") or ""
            if text:
                self.search = str(text)[:80]
            fv = [x.strip() for x in str(q.get("filter", "")).split(",") if x.strip()]
            fv = [x for x in fv if x in cfg.filter_options]
            if cfg.filter_key and fv:
                self.facets = {**self.facets, "filter": fv}
            f2 = [x.strip() for x in str(q.get("filter2", "")).split(",") if x.strip()]
            if f2:
                self.facets = {**self.facets, "filter2": f2}
            ph = [x.strip() for x in str(q.get("phys", "")).split(",") if x.strip()]
            if ph:
                self.facets = {**self.facets, "phys": ph}
            if q.get("today") == "1" and date_key_for(cfg):
                self.date_from = self.date_to = today_str()
            view = str(q.get("view", "")).lower()
            if view in ("calendar", "list") and (view == "list" or cfg.cal_date):
                self.view_mode = view
                if view == "calendar":
                    self._cal_init()
                    mode = str(q.get("mode", "")).capitalize()
                    if mode in ("Day", "Week", "Month"):
                        self.cal_view = mode
                    t = date.today()
                    self.cal_year, self.cal_month, self.cal_day = t.year, t.month, t.isoformat()
        except Exception:
            pass

    async def _restore_prefs(self):
        """Re-apply this module's last sort / filters from the browser (localStorage)."""
        cfg = self.CFG
        await self._actor()  # who is looking: modules whose rows depend on the viewer (states/audit.py) read _actor_name / _actor_role
        try:
            saved = json.loads((await self.get_state(PrefsState)).prefs or "{}").get(cfg.prefix, {})
        except (ValueError, AttributeError):
            saved = {}
        # Sorting is intentionally NOT restored: every visit starts from the module's default order
        # (sequential by ID, or newest first for dated records) so lists never open grouped by an old click.
        self.sort_key, self.sort_desc = "", False
        sv = saved.get("filter")  # list (new) or a single string (older saved prefs)
        sv = [sv] if isinstance(sv, str) and sv else sv if isinstance(sv, list) else []
        sv = [x for x in sv if x in cfg.filter_options]
        if cfg.filter_key and sv:
            self.facets = {**self.facets, "filter": sv}
        if date_key_for(cfg):
            self.date_from, self.date_to = str(saved.get("date_from", ""))[:10], str(saved.get("date_to", ""))[:10]
        if time_key_for(cfg):
            self.time_from, self.time_to = str(saved.get("time_from", ""))[:5], str(saved.get("time_to", ""))[:5]

    async def _save_prefs(self):
        pr = await self.get_state(PrefsState)
        try:
            d = json.loads(pr.prefs or "{}")
        except ValueError:
            d = {}
        d[self.CFG.prefix] = {"sort_key": self.sort_key, "sort_desc": self.sort_desc, "date_from": self.date_from,
                              "date_to": self.date_to, "time_from": self.time_from, "time_to": self.time_to,
                              "filter": self.facets.get("filter", [])}
        pr.prefs = json.dumps(d)

    @rx.event
    def set_search(self, v: str):
        self.search = v
        self.page = 1
        self._apply()

    @rx.event
    async def toggle_facet(self, key: str, value: str):
        """Tick / untick one value of a dropdown filter (multi-select)."""
        cur = list(self.facets.get(key, []))
        cur = [x for x in cur if x != value] if value in cur else [*cur, value]
        self.facets = {**self.facets, key: cur}
        self.page = 1
        self._apply()
        await self._save_prefs()

    @rx.event
    async def clear_facet(self, key: str):
        self.facets = {**self.facets, key: []}
        self.page = 1
        self._apply()
        await self._save_prefs()

    @rx.event
    def open_facet(self, key: str):
        self.facet_open = "" if self.facet_open == key else key
        self.facet_q = ""

    @rx.event
    def set_facet_q(self, v: str):
        self.facet_q = v

    @rx.event
    async def set_date_from(self, v: str):
        self.date_from, self.page = v, 1
        self._apply()
        await self._save_prefs()

    @rx.event
    async def set_time_from(self, v: str):
        self.time_from, self.page = v, 1
        self._apply()

    @rx.event
    async def set_time_to(self, v: str):
        self.time_to, self.page = v, 1
        self._apply()

    @rx.event
    async def set_date_to(self, v: str):
        self.date_to, self.page = v, 1
        self._apply()
        await self._save_prefs()

    @rx.event
    async def remove_chip(self, key: str):
        if key == "search":
            self.search = ""
        elif key.startswith("facet:"):
            _, fk, val = key.split(":", 2)
            self.facets = {**self.facets, fk: [x for x in self.facets.get(fk, []) if x != val]}
        elif key == "date_from":
            self.date_from = ""
        elif key == "date_to":
            self.date_to = ""
        elif key == "time_from":
            self.time_from = ""
        elif key == "time_to":
            self.time_to = ""
        self.page = 1
        self._apply()
        await self._save_prefs()

    @rx.event
    async def clear_filters(self):
        self.search, self.page = "", 1
        self.facets, self.facet_open, self.facet_q = {}, "", ""
        self.date_from = self.date_to = self.time_from = self.time_to = ""
        self._apply()
        await self._save_prefs()

    @rx.event
    def set_page(self, p: int):
        self.page = p
        self._apply()

    @rx.event
    def next_page(self):
        self.page += 1
        self._apply()

    @rx.event
    def prev_page(self):
        self.page -= 1
        self._apply()

    @rx.event
    async def sort_by(self, key: str):
        if self.sort_key == key:
            self.sort_desc = not self.sort_desc
        else:
            self.sort_key, self.sort_desc = key, False
        self._apply()
        await self._save_prefs()

    # ---- selection
    @rx.event
    def toggle_select(self, code: str):
        self.selected = [c for c in self.selected if c != code] if code in self.selected else [*self.selected, code]

    @rx.event
    def toggle_page(self, checked: bool):
        page = [r["code"] for r in self.rows]
        if checked:
            self.selected = list(dict.fromkeys([*self.selected, *page]))
        else:
            self.selected = [c for c in self.selected if c not in page]

    @rx.event
    def select_all_filtered(self):
        self.selected = [r["code"] for r in self._filtered]

    @rx.event
    def clear_selection(self):
        self.selected = []

    # ---- bulk edit (same value for all) + multi-edit (separate values per row)
    def _grid_label(self, rowdict: dict) -> str:
        cols = [c for c in self.CFG.cols if c.kind != "badge"][:2]
        return " · ".join(str(rowdict.get(c.key, "")) for c in cols)

    @rx.event
    def open_bulk(self):
        cfg = self.CFG
        gf = grid_fields(cfg)
        by_code = self.get_value("_by_code")
        rows, orig = [], {}
        with rx.session() as s:
            for code in list(self.selected)[:100]:
                obj = s.exec(select(cfg.model).where(cfg.model.code == code)).first()
                if not obj:
                    continue
                vals = {f.key: _field_display_value(f, getattr(obj, f.key, None)) for f in gf}
                rows.append({"code": code, "_label": self._grid_label(by_code.get(code, {})), "_msg": "", **vals})
                orig[code] = vals
        self.grid_rows, self.grid_orig = rows, orig
        self.bulk_mode, self.bulk_on, self.bulk_error, self.bulk_open = "Same value", [], "", True
        self.bulk_vals = {f.key: "" for f in self._bulk_fields()}

    @rx.event
    def set_bulk_open(self, v: bool):
        self.bulk_open = v

    @rx.event
    def set_bulk_mode(self, v: str | list[str]):
        self.bulk_mode = v if isinstance(v, str) else (v[0] if v else "Same value")
        self.bulk_error = ""

    @rx.event
    def set_bulk_val(self, key: str, v: str):
        self.bulk_vals = {**self.bulk_vals, key: v}
        if key not in self.bulk_on:
            self.bulk_on = [*self.bulk_on, key]
        self.bulk_error = ""

    @rx.event
    def toggle_bulk_on(self, key: str):
        self.bulk_on = [k for k in self.bulk_on if k != key] if key in self.bulk_on else [*self.bulk_on, key]
        self.bulk_error = ""

    @rx.event
    def set_grid_cell(self, code: str, key: str, v: str):
        self.grid_rows = [{**r, key: v, "_msg": ""} if r["code"] == code else r for r in self.grid_rows]

    @rx.event
    async def apply_bulk(self):
        cfg = self.CFG
        actor = await self._actor()
        if not actor:
            return rx.redirect("/login")
        if not await self._check_permission(f"{perm_key(cfg)}.write"):
            return rx.toast.error("You do not have permission to edit records.")
        fmap = {x.key: x for x in cfg.fields}
        if self.bulk_mode == "Individually":
            return self._apply_grid(actor, fmap)
        keys = [k for k in self.bulk_on if k in fmap]
        if not keys:
            self.bulk_error = "Tick at least one field and give it a value."
            return
        changes = {k: self.bulk_vals.get(k, "").strip() for k in keys}
        for k, v in changes.items():
            msg = _check_value(fmap[k], v)
            if msg:
                self.bulk_error = msg if k == keys[0] and len(keys) == 1 else f"{fmap[k].label}: {msg}"
                return
        ok, failed = 0, []
        with rx.session() as s:
            for code in list(self.selected):
                err = self._apply_record(s, actor, code, changes, " (bulk)")
                if err == "Record no longer exists":
                    continue
                if err:
                    failed.append(f"{code}: {err}")
                else:
                    ok += 1
            s.commit()
        self._reload()
        if failed:
            self.selected = [x.split(":", 1)[0] for x in failed]  # skipped ones stay selected so they can be reviewed
            self.bulk_error = f"{len(failed)} record(s) skipped - " + " | ".join(failed[:3]) + (" ..." if len(failed) > 3 else "")
            return rx.toast.warning(f"Updated {ok}, skipped {len(failed)}. See the dialog for why.", duration=6000)
        self.selected, self.bulk_open = [], False
        return rx.toast.success(f"Updated {ok} record(s).")

    def _apply_grid(self, actor: str, fmap: dict):
        """'Individually' mode: save every row whose values differ from what was loaded; report a result per row."""
        rows, ok, bad, unchanged = [], 0, 0, 0
        with rx.session() as s:
            for r in self.grid_rows:
                orig = self.grid_orig.get(r["code"], {})
                changes = {k: r.get(k, "").strip() for k in orig if r.get(k, "").strip() != str(orig.get(k, "")).strip()}
                if not changes:
                    unchanged += 1
                    rows.append({**r, "_msg": ""})
                    continue
                err = self._apply_record(s, actor, r["code"], changes, " (multi-edit)")
                if err:
                    bad += 1
                    rows.append({**r, "_msg": err})
                else:
                    ok += 1
                    self.grid_orig[r["code"]] = {k: r.get(k, "").strip() if k in changes else v for k, v in orig.items()}
                    rows.append({**r, "_msg": "✓ Saved"})
            s.commit()
        self.grid_rows = rows
        self._reload()
        if not ok and not bad:
            self.bulk_error = "Nothing to save - no values were changed."
            return
        if bad:
            self.bulk_error = f"{bad} row(s) could not be saved - fix the highlighted rows and press Save again."
            return rx.toast.warning(f"Saved {ok}, {bad} need attention.", duration=6000)
        self.selected, self.bulk_open = [], False
        return rx.toast.success(f"Saved changes to {ok} record(s).")

    @rx.event
    async def quick_set(self, code: str, key: str, value: str):
        """Change one field on one record straight from a list row / calendar agenda (e.g. Set status)."""
        cfg = self.CFG
        actor = await self._actor()
        if not actor:
            return rx.redirect("/login")
        # a status change (check-in, room, seen, cancel) is its own permission: nurses / front desk move patients through the visit
        # without being allowed to edit the booking itself
        pk = perm_key(cfg)
        if not (await self._check_permission(f"{pk}.write")
                or (key == cfg.status_key and await self._check_permission(f"{pk}.status"))):
            return rx.toast.error("You do not have permission to edit records.")
        f = next((x for x in cfg.fields if x.key == key), None)
        if f is None:
            return
        with rx.session() as s:
            ok, failed = self._apply_change(s, actor, [code], f, value)
            s.commit()
        self._reload()
        if failed:
            return rx.toast.error(failed[0], duration=6000)
        return rx.toast.success(f"{code}: {f.label.lower()} set to {value}.")

    # ---- bulk delete
    @rx.event
    def set_bulk_delete_open(self, v: bool):
        self.bulk_delete_open = v

    @rx.event
    async def confirm_bulk_delete(self):
        cfg = self.CFG
        actor = await self._actor()
        if not actor:
            return rx.redirect("/login")
        if not await self._check_permission(f"{perm_key(cfg)}.delete"):
            return rx.toast.error("You do not have permission to delete records.")
        self.bulk_delete_open = False
        done, blocked = 0, []
        with rx.session() as s:
            for code in list(self.selected):
                obj = s.exec(select(cfg.model).where(cfg.model.code == code)).first()
                if not obj:
                    continue
                block = self._before_delete(s, obj)
                if block:
                    blocked.append(code)
                    continue
                self._after_delete(s, obj)
                s.delete(obj)
                self._audit(s, actor, "DELETE", code, "Deleted " + cfg.singular.lower() + " (bulk)")
                done += 1
            s.commit()
        self.selected = blocked
        self._reload()
        if blocked:
            return rx.toast.warning(f"Deleted {done}. {len(blocked)} could not be deleted because other records depend on them "
                                    f"({', '.join(blocked[:4])}{'...' if len(blocked) > 4 else ''}).", duration=7000)
        return rx.toast.success(f"Deleted {done} record(s).")

    # ---- calendar
    @rx.event
    def set_view_mode(self, mode: str | list[str]):
        self.view_mode = mode if isinstance(mode, str) else (mode[0] if mode else "list")
        self._cal_init()

    def _shift_month(self, delta: int):
        idx = self.cal_year * 12 + (self.cal_month - 1) + delta
        self.cal_year, self.cal_month = idx // 12, idx % 12 + 1
        today = date.today()
        self.cal_day = today.isoformat() if (today.year, today.month) == (self.cal_year, self.cal_month) \
            else date(self.cal_year, self.cal_month, 1).isoformat()

    def _jump_to(self, year: int, month: int):
        """Typed/selected month or year: keep the day-of-month where possible (clamped to the month's length)."""
        year = max(1900, min(2100, year))
        cur = date.fromisoformat(self.cal_day) if self.cal_day else date.today()
        day = min(cur.day, calendar.monthrange(year, month)[1])
        self.cal_year, self.cal_month, self.cal_day = year, month, date(year, month, day).isoformat()

    @rx.event
    def cal_set_month(self, name: str):
        """Month dropdown in the calendar header (pick by mouse or type its first letters)."""
        names = list(calendar.month_name)
        if name in names and name:
            self._jump_to(self.cal_year or date.today().year, names.index(name))

    @rx.event
    def cal_set_year(self, v: str):
        """Year box in the calendar header: type a 4-digit year, then Enter / click away. Bad input restores the current year."""
        v = (v or "").strip()
        if v.isdigit() and 1900 <= int(v) <= 2100:
            self._jump_to(int(v), self.cal_month or date.today().month)
        else:
            self.cal_year_bump += 1  # force the box to re-render with the real year
            return rx.toast.warning("Enter a year between 1900 and 2100.", duration=3000)

    @rx.event
    def cal_prev(self):
        self._shift_month(-1)

    @rx.event
    def cal_next(self):
        self._shift_month(1)

    @rx.event
    def set_cal_view(self, v: str | list[str]):
        self.cal_view = v if isinstance(v, str) else (v[0] if v else "Week")

    @rx.event
    def set_cal_color_by(self, v: str | list[str]):
        self.cal_color_by = v if isinstance(v, str) else (v[0] if v else "Staff")

    @rx.event
    def cal_toggle_staff(self, code: str):
        self.cal_hide_staff = [c for c in self.cal_hide_staff if c != code] if code in self.cal_hide_staff else [*self.cal_hide_staff, code]

    @rx.event
    def cal_toggle_type(self, name: str):
        self.cal_hide_types = [c for c in self.cal_hide_types if c != name] if name in self.cal_hide_types else [*self.cal_hide_types, name]

    @rx.event
    def cal_step(self, delta: int):
        """Main < > arrows: move by a day, a week or a month depending on the view."""
        d = date.fromisoformat(self.cal_day) if self.cal_day else date.today()
        if self.cal_view == "Month":
            self._shift_month(delta)
            return
        d += timedelta(days=delta * (1 if self.cal_view == "Day" else 7))
        self.cal_day, self.cal_year, self.cal_month = d.isoformat(), d.year, d.month

    @rx.event
    def cal_open_day(self, iso: str):
        d = date.fromisoformat(iso)
        self.cal_day, self.cal_year, self.cal_month, self.cal_view = iso, d.year, d.month, "Day"

    @rx.event
    def cal_today(self):
        t = date.today()
        self.cal_year, self.cal_month, self.cal_day = t.year, t.month, t.isoformat()

    @rx.event
    def schedule_today(self):
        """Physician toolbar 'Today': jump to the weekly schedule on today's date (toggle back to the list when already there)."""
        mode = "calendar" if self.CFG.cal_date else "schedule"
        if self.view_mode == mode and self.cal_day == today_str():
            self.view_mode = "list"
            return
        self.view_mode = mode
        self._cal_init()
        t = date.today()
        self.cal_year, self.cal_month, self.cal_day = t.year, t.month, t.isoformat()

    @rx.var
    def schedule_today_active(self) -> bool:
        return self.view_mode == ("calendar" if self.CFG.cal_date else "schedule") and self.cal_day == today_str()

    @rx.event
    def cal_pick(self, iso: str):
        d = date.fromisoformat(iso)
        self.cal_day, self.cal_year, self.cal_month = iso, d.year, d.month

    def _export_value(self, r: dict, c) -> str:
        """Human-readable cell value for CSV / print (formatted date and time, ISO kept in the data)."""
        return self._display_value(r, c)

    def _display_value(self, r: dict, c) -> str:
        from ..utils import fmt_money, fmt_stamp
        v = r.get(c.key, "")
        if r.get(c.key + "_disp") and c.kind != "badge":
            v = r[c.key + "_disp"]
        if c.fmt == "money" and v != "":
            return fmt_money(v)
        if c.fmt == "stamp":
            return fmt_stamp(v, assume_utc=c.key == "timestamp")
        return v

    # ---- print modal (page-level): selected rows / one patient / current view / everything
    @rx.var
    def has_patient_col(self) -> bool:
        return bool(self._patient_row_key())

    def _patient_row_key(self) -> str:
        cfg = self.CFG
        if cfg.singular == "Patient":
            return "code"
        return "patient_code" if any(f.key == "patient_code" for f in cfg.fields) else ""

    def _print_map(self) -> dict[str, str]:
        """{'Gio Tinan · Jun 17, 1971 · 0918 399 8698': 'P001'} for the patients present in this module."""
        pk = self._patient_row_key()
        out = {}
        for r in self._all if pk else []:
            code = r.get(pk, "")
            if not code:
                continue
            if pk == "code":
                bits = [full_name(r.get("first_name", ""), r.get("middle_name", ""), r.get("last_name", "")), fmt_date(r.get("dob", "")), fmt_phone(r.get("phone", ""))]
                lab = " · ".join(b for b in bits if b)
            else:
                body = (r.get(pk + "_disp") or "").split(" - ", 1)[-1].replace(" · DOB ", " · ")
                lab = body if body and body != code else code
            out[lab] = code
        return out

    @rx.var
    def print_matches(self) -> list[str]:
        """Typing narrows the list by name, ID, date of birth (08/21/1999, Aug 21 1999...) or contact number.
        Speed: empty while the Print dialog is closed (it used to rebuild + sort every patient on every list load), and the full
        patient list is never a public var (it was 140-183 KB pushed to the browser on every page visit)."""
        if not self.print_open:
            return []
        q = self.print_q.strip().lower()
        m = self._print_map()
        return [lab for lab in sorted(m, key=natkey) if not q or sx_match(q, f"{m[lab]} {lab}".lower(), self._psx.get(m[lab]))][:8]

    @rx.var
    def print_hint(self) -> str:
        """Shown while text is typed but no patient has been picked from the list yet."""
        if self.print_q.strip() and self.print_q != self.print_patient:
            return "Select a patient from the list"
        return ""

    @rx.var
    def print_count(self) -> int:
        if not self.print_open:  # only the open Print dialog shows this number
            return 0
        return len(self._print_rows())

    def _print_rows(self) -> list[dict]:
        pk = self._patient_row_key()
        if self.print_scope == "selected":
            return [r for r in self._filtered if r["code"] in self.selected]
        if self.print_scope == "patient" and pk:
            code = self._print_map().get(self.print_patient, "") if self.print_patient else ""
            return [r for r in self._all if code and r.get(pk, "") == code]
        if self.print_scope == "page":
            return list(self.rows)
        if self.print_scope == "everything":
            return list(self._all)
        return list(self._filtered)  # "view": everything matching the current search / filters

    @rx.event
    def open_print(self):
        # rows ticked behind the modal -> "Selected rows (X)" is the pre-selected choice
        self.print_scope = "selected" if self.selected else "view"
        self.print_patient, self.print_q, self.print_list_open = "", "", False
        self.print_open = True

    @rx.event
    def set_print_open(self, v: bool):
        self.print_open = v

    @rx.event
    def set_print_scope(self, v: str):
        self.print_scope = v

    @rx.event
    def pick_print_patient(self, v: str):
        if v == "" or v in self._print_map():
            self.print_patient = v
            self.print_q = v

    @rx.event
    def print_focus(self):
        self.print_list_open = True

    @rx.event
    def print_search(self, q: str):
        """Typing narrows the list; the choice is only committed when an option is picked."""
        self.print_q, self.print_list_open = q, True
        if q != self.print_patient:
            self.print_patient = ""

    @rx.event
    def print_pick(self, label: str):
        self.print_patient, self.print_q, self.print_list_open = label, label, False

    @rx.event
    def print_clear(self):
        self.print_patient, self.print_q, self.print_list_open = "", "", False

    @rx.event
    def print_close_list(self):
        self.print_list_open = False

    @rx.event
    def run_print(self):
        import html as _h
        cfg = self.CFG
        rows = self._print_rows()
        if not rows:
            return rx.toast.warning("Nothing to print for that choice.")
        head = "".join(f"<th{' class=r' if c.align == 'right' else ''}>{_h.escape(c.label)}</th>" for c in cfg.cols)
        body = "".join("<tr>" + "".join(
            f"<td{' class=r' if c.align == 'right' else ''}>{_h.escape(self._display_value(r, c))}</td>" for c in cfg.cols) + "</tr>"
            for r in rows)
        title = _h.escape(cfg.plural)
        doc = ("<!doctype html><html><head><meta charset='utf-8'><title>" + title + "</title><style>"
               "body{font:12px system-ui,sans-serif;color:#111;margin:24px}h1{font-size:18px;margin:0 0 4px}"
               "p{color:#555;margin:0 0 12px}table{border-collapse:collapse;width:100%}"
               "th,td{border:1px solid #bbb;padding:5px 7px;text-align:left;vertical-align:top}"
               "th{background:#eef2f8}.r{text-align:right}</style></head><body>"
               f"<h1>CardiCue - {title}</h1><p>{len(rows)} record(s) · printed {now_str()} UTC</p>"
               f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"
               "<script>window.onload=function(){window.print()}</script></body></html>")
        self.print_open = False
        return rx.call_script(f"var w=window.open('','_blank');if(w){{w.document.write({json.dumps(doc)});w.document.close();}}")

    # ---- generic searchable-select dispatcher (type-to-search filters and dialog selects)
    @rx.event
    async def combo_pick(self, target: str, v: str):
        """Accepts only complete, valid option values (typing a partial word must not change anything)."""
        cfg = self.CFG
        v = v or ""
        if target.startswith("bulk:"):
            key = target[5:]
            f = next((x for x in cfg.fields if x.key == key), None)
            if f is not None and (v == "" or v in f.options):
                self.bulk_vals[key] = v
                if v and key not in self.bulk_on:
                    self.bulk_on = [*self.bulk_on, key]
        elif target.startswith("grid:"):
            _, code, key = target.split(":", 2)
            f = next((x for x in cfg.fields if x.key == key), None)
            if f is not None and v in f.options:
                self.set_grid_cell(code, key, v)

    @rx.event
    def quick_today(self):
        """One-click 'Today' on modules that have a date column."""
        t = today_str()
        if self.date_from == t and self.date_to == t:  # toggle off
            self.date_from = self.date_to = ""
        else:
            self.date_from = self.date_to = t
        self.page = 1
        self._apply()

    def _csv_events(self, rows: list[dict], suffix: str = ""):
        cfg = self.CFG
        buf = io.StringIO()
        buf.write("\ufeff")  # UTF-8 BOM so Excel shows ₱ and — correctly instead of â‚± / â€”
        w = csv.writer(buf)
        w.writerow([c.label for c in cfg.cols])
        for r in rows:
            w.writerow([self._export_value(r, c) for c in cfg.cols])
        return [rx.download(data=buf.getvalue().encode("utf-8"), filename=f"{cfg.plural.lower().replace(' ', '-')}{suffix}.csv"),
                rx.toast.success(f"Exported {len(rows)} record(s) to CSV")]

    @rx.event
    def export_csv(self):
        return self._csv_events(self._filtered)

    @rx.event
    def export_selected(self):
        rows = [r for r in self._all if r["code"] in self.selected]
        if not rows:
            return rx.toast.warning("Tick at least one row to export.")
        return self._csv_events(rows, "-selected")

    # ------------------------------------------------------------------ form handlers --
    @rx.event
    async def load_form(self):
        cfg = self.CFG
        # /x/edit/[code] is a dynamic *path* segment (not part of the query string) -> read it from the path as well
        code = self.router.url.query_parameters.get("code", "")
        if not code and "/edit/" in (self.router.url.path or ""):
            from urllib.parse import unquote
            code = unquote(self.router.url.path.rstrip("/").rsplit("/edit/", 1)[-1]).split("/")[0]
        self.errors, self.saving = {}, False
        with rx.session() as s:
            self._ctx = build_ctx(s)
            if code:
                obj = s.exec(select(cfg.model).where(cfg.model.code == code)).first()
                if not obj:
                    self.editing_code = ""
                    return [rx.toast.error(f"{cfg.singular} {code} not found"), rx.redirect(cfg.route)]
                raw = obj.model_dump()
                form = {}
                for f in cfg.fields:
                    v = _field_display_value(f, raw.get(f.key))
                    if f.kind == "ref":
                        v = self._ctx["labels"][f.ref].get(v, "")
                    form[f.key] = v
                self.form, self.editing_code, self.code_preview = form, code, code
            else:
                self.form = {f.key: (today_str() if f.default == "@today" else str(f.default)) if f.default is not None else "" for f in cfg.fields}
                self.editing_code = ""
                self.code_preview = next_code(s, cfg.model, cfg.prefix, cfg.width)
                # Deep links from other pages (e.g. /medication-orders/new?pharmacy_code=PHM001) pre-fill the form
                query = self.router.url.query_parameters
                for f in cfg.fields:
                    v = query.get(f.key, "")
                    if v:
                        self.form[f.key] = self._ctx["labels"][f.ref].get(v, "") if f.kind == "ref" else v
        if not self.editing_code:  # default the Patient field to the persistent patient context
            pc = (await self.get_state(PatientContextState)).code
            if pc:
                for f in cfg.fields:
                    if f.kind == "ref" and f.ref == "patient" and not self.form.get(f.key):
                        self.form[f.key] = self._ctx["labels"]["patient"].get(pc, "")
        if not self.editing_code:
            self._default_physician()  # patient may have been pre-filled by a quick action / the patient context
        self.ref_q, self.ref_open = {f.key: "" for f in cfg.fields if f.kind == "ref"}, ""
        self._compute_opts()
        self._on_form_loaded()

    @rx.event
    def normalize_field(self, key: str):
        """On blur: show a name / address in Title Case right away (the same rule is applied again on save)."""
        f = next((x for x in self.CFG.fields if x.key == key), None)
        cur = self.form.get(key, "")
        if f is not None and f.title and cur:
            new = smart_title(cur, f.title)
            if new != cur:
                self.form[key] = new

    @rx.event
    def set_field(self, key: str, value: str):
        f = next((x for x in self.CFG.fields if x.key == key), None)
        if f is not None and f.title and value:
            value = live_title(value, f.title)  # Title Case as the person types
        self.form[key] = value
        if key in self.errors:
            self.errors.pop(key)
        if key == "patient_code":
            self._default_physician()
        self._on_field_change(key, value)
        if any(f.depends == key for f in self.CFG.fields):
            for f in self.CFG.fields:
                if f.depends == key and self.form.get(f.key) and self.form[f.key] not in ref_options(
                        self._ctx, f.ref, label_to_code(value)):
                    self.form[f.key] = ""
            self._compute_opts()

    def _default_physician(self):
        """Pick the patient's attending (usual) physician when the form has a blank Physician field."""
        if not any(f.key == "physician_code" and f.kind == "ref" for f in self.CFG.fields) or self.form.get("physician_code"):
            return
        sc = current_scope()
        if sc is not None and self.CFG.model.__name__ in _OWN_NAME_MODELS:  # a doctor records visits / notes / orders under their own name only
            lab = self._ctx["labels"]["physician"].get(sc.physician_code, "")
            if lab:
                self.form["physician_code"] = lab
                self.errors.pop("physician_code", None)
            return
        from ..models import Patient
        pc = label_to_code(self.form.get("patient_code", ""))
        if not pc:
            return
        with rx.session() as s:
            p = s.exec(select(Patient).where(Patient.code == pc)).first()
        if p and p.attending_physician_code:
            lab = self._ctx["labels"]["physician"].get(p.attending_physician_code, "")
            if lab:
                self.form["physician_code"] = lab
                self.errors.pop("physician_code", None)

    @rx.event
    def toggle_day(self, key: str, day: str):
        cur = [d for d in self.form.get(key, "").split(",") if d]
        cur = [d for d in cur if d != day] if day in cur else cur + [day]
        order = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
        self.form[key] = ",".join(sorted(cur, key=order.index))
        self.errors.pop(key, None)

    @staticmethod
    def _sibling_url(route: str, keys: list[str], form: dict) -> str:
        from urllib.parse import urlencode
        q = {k: label_to_code(form.get(k, "")) for k in keys if form.get(k)}
        return route + "/new" + (("?" + urlencode(q)) if q else "")

    @rx.event
    def switch_form(self, i: int):
        """Jump to the sibling form (cfg.form_switch[i]) carrying the patient, without saving."""
        _, _, route, keys = self.CFG.form_switch[i]
        return rx.redirect(self._sibling_url(route, keys, self.form))

    @rx.event
    def save_then(self, i: int):
        """Save this record, then open the sibling form for the same patient (a practitioner notes vitals and allergies together)."""
        _, _, route, keys = self.CFG.form_switch[i]
        self.next_form = route + "|" + ",".join(keys)
        return type(self).save

    @rx.event
    async def save(self):
        cfg = self.CFG
        nxt, self.next_form = self.next_form, ""
        actor = await self._actor()
        if not actor:
            return rx.redirect("/login")
        # permission check
        perm = f"{perm_key(cfg)}.write"
        if not await self._check_permission(perm):
            return rx.toast.error("You do not have permission to perform this action.")
        data = {f.key: (self.form.get(f.key, "") or "").strip() for f in cfg.fields}
        for f in cfg.fields:  # names / addresses are stored in Title Case (before validation: duplicate checks compare the stored form)
            if f.title and data[f.key]:
                data[f.key] = smart_title(data[f.key], f.title)
                self.form[f.key] = data[f.key]
        errors: dict[str, str] = {}
        for f in cfg.fields:
            if f.kind == "ref":
                if f.required and not data[f.key]:
                    errors[f.key] = f"{f.label} is required"
                elif data[f.key]:
                    code = label_to_code(data[f.key])
                    if code not in self._ctx["labels"][f.ref]:
                        errors[f.key] = f"Select a valid {f.label.lower()}"
                    data[f.key] = code
            elif f.kind == "days":
                if f.required and not data[f.key]:
                    errors[f.key] = "Select at least one day"
            else:
                msg = validate_field(f, data[f.key])
                if msg:
                    errors[f.key] = msg
        with rx.session() as s:
            if not errors:
                errors.update(self._validate_extra(s, data, self.editing_code))
            if errors:
                self.errors = errors
                return rx.toast.error(f"Please fix {len(errors)} field(s) before saving.")
            editing = self.editing_code
            if editing:
                obj = s.exec(select(cfg.model).where(cfg.model.code == editing)).first()
                if not obj:
                    return rx.toast.error("Record no longer exists.")
                old = model_to_dict(obj)
                for f in cfg.fields:
                    setattr(obj, f.key, coerce(f, data[f.key], getattr(obj, f.key, None)))
                code = editing
            else:
                old = None
                code = next_code(s, cfg.model, cfg.prefix, cfg.width)
                kwargs = {f.key: coerce(f, data[f.key]) for f in cfg.fields}
                obj = cfg.model(code=code, created_at=datetime.now(timezone.utc), **kwargs)
            s.add(obj)
            s.flush()
            self._actor_name = actor
            self._after_save(s, obj, old)
            if old is None:
                self._audit(s, actor, "CREATE", code, "Created " + cfg.singular.lower())
            else:
                new_vals = model_to_dict(obj)
                diff = [f"{f.label}: {old.get(f.key, '')} → {new_vals.get(f.key, '')}" for f in cfg.fields
                        if str(old.get(f.key, '')) != str(new_vals.get(f.key, ''))]
                self._audit(s, actor, "UPDATE", code, "; ".join(diff) or "No field changes")
            s.commit()
        self.errors = {}
        verb = "updated" if editing else "added"
        if nxt and not editing:
            route, keys = nxt.split("|", 1)
            return [rx.toast.success(f"{cfg.singular} {code} added. Now add the next record for the same patient."),
                    rx.redirect(self._sibling_url(route, [k for k in keys.split(",") if k], self.form))]
        return [rx.toast.success(f"{cfg.singular} {code} {verb} successfully."), rx.redirect(cfg.route)]

    # ------------------------------------------------------------------ delete --
    @rx.event
    def ask_delete(self, code: str):
        row = self.get_value("_by_code").get(code, {})
        self.delete_code = code
        self.delete_label = f"{code} — {row.get(self.CFG.search_keys[0] if self.CFG.search_keys else 'code', '')}"
        self.delete_open = True

    @rx.event
    def set_delete_open(self, v: bool):
        self.delete_open = v

    @rx.event
    async def confirm_delete(self):
        cfg = self.CFG
        actor = await self._actor()
        if not actor:
            return rx.redirect("/login")
        if not await self._check_permission(f"{perm_key(cfg)}.delete"):
            return rx.toast.error("You do not have permission to delete records.")
        code = self.delete_code
        self.delete_open = False
        with rx.session() as s:
            obj = s.exec(select(cfg.model).where(cfg.model.code == code)).first()
            if not obj:
                self._reload()
                return rx.toast.error("Record no longer exists.")
            block = self._before_delete(s, obj)
            if block:
                return rx.toast.error(block, duration=6000)
            self._after_delete(s, obj)
            s.delete(obj)
            self._audit(s, actor, "DELETE", code, "Deleted " + cfg.singular.lower())
            s.commit()
        self._reload()
        return rx.toast.success(f"{cfg.singular} {code} deleted.")

    # ------------------------------------------------------------------ view --
    @rx.event
    def view_row(self, code: str):
        row = self.get_value("_by_code").get(code)
        if not row:
            return
        items = [{"label": "ID", "value": code}]
        for f in self.CFG.fields:
            if f.hide_in_view:
                continue
            key = f.key + "_disp" if f.kind in ("ref", "time") else f.key
            items.append({"label": f.label, "value": row.get(key, "") or "—"})
        with rx.session() as s:
            vctx = build_ctx(s)
            pi = vctx["info"]["patient"].get(row.get("patient_code", "")) if self.CFG.singular != "Patient" else None
            if pi:  # who the record is about: name, date of birth, contact number
                items = [i for i in items if i["label"] != "Patient"]  # (replaces the one-line patient field)
                items[1:1] = [{"label": "Patient", "value": pi["name"]}, {"label": "Date of birth", "value": pi["dob"] or "—"},
                              {"label": "Contact number", "value": pi["phone"] or "—"}]
            items += self._view_extra(s, code, vctx)
            hist = _shape_history(self._history(s, code, vctx))
        pcode = row.get("code") if self.CFG.singular == "Patient" else row.get("patient_code", "")
        al = vctx["allergies"].get(pcode, []) if pcode else []
        self.view_patient_code = pcode or ""
        self.view_alert = ("ALLERGY ALERT - " + "; ".join(al)) if al else ""
        self.view_code, self.view_title = code, f"{self.CFG.singular} Details"
        self.view_items, self.view_history, self.view_open = items, hist, True
        self.hist_kind, self.hist_q = "All", ""

    @rx.event
    def open_edit(self, code: str):
        """Row Edit button: open the edit form as a modal popup over the list (same popup the quick actions use)."""
        cfg = self.CFG
        return rx.call_script(f"window.ccQuick({json.dumps(cfg.route + '/edit/' + code)},{json.dumps('Edit ' + cfg.singular + ' ' + code)})")

    @rx.event
    def open_related(self, i: int, code: str):
        """Row '...' menu related action: open the related form as a popup (or navigate when the action is a page)."""
        from urllib.parse import urlencode
        qa = self.CFG.quick_actions[i]
        row = self.get_value("_by_code").get(code)
        if not row:
            return
        url = f"{qa.route}?{urlencode({k: row.get(v, '') for k, v in qa.params.items()})}"
        if qa.route == "/consultations/new":  # the visit may already have its auto-created Draft: open that instead of a duplicate
            from ..models import Consultation
            with rx.session() as s:
                ex = s.exec(select(Consultation).where(Consultation.appointment_code == code)).first()
            if ex:
                return rx.call_script(f"window.ccQuick({json.dumps('/consultations/edit/' + ex.code)},{json.dumps('Consultation ' + ex.code)})")
        if qa.page:
            return rx.redirect(url)
        return rx.call_script(f"window.ccQuick({json.dumps(url)},{json.dumps(qa.label)})")

    @rx.event
    def view_action(self, i: int):
        """A button in the detail popup (cfg.view_actions[i]): open a related form as a popup, or jump to a related page."""
        from urllib.parse import urlencode
        qa = self.CFG.view_actions[i]
        row = self.get_value("_by_code").get(self.view_code)
        if not row:
            return
        url = f"{qa.route}?{urlencode({k: row.get(v, '') for k, v in qa.params.items()})}"
        self.view_open = False
        if qa.page:
            return rx.redirect(url)
        return rx.call_script(f"window.ccQuick({json.dumps(url)},{json.dumps(qa.label)})")

    @rx.var
    def hist_kinds(self) -> list[str]:
        """Quick-filter chips for the activity feed (only when more than one event type is present)."""
        kinds: list[str] = []
        for h in self.view_history:
            if h["kind"] not in kinds:
                kinds.append(h["kind"])
        return ["All", *kinds] if len(kinds) > 1 else []

    @rx.var
    def hist_shown(self) -> list[dict[str, str]]:
        """Filtered feed; `day` is set only on the first entry of each date so same-day entries read as one group."""
        q, out, last = self.hist_q.strip().lower(), [], None
        for h in self.view_history:
            if self.hist_kind not in ("All", "") and h["kind"] != self.hist_kind:
                continue
            if q and q not in " ".join([h["kind"], h["date"], h.get("text", "")]).lower():
                continue
            out.append({**h, "day": h["date"] if h["date"] != last else ""})
            last = h["date"]
        return out

    @rx.event
    def set_hist_kind(self, v: str | list[str]):
        self.hist_kind = v if isinstance(v, str) else (v[0] if v else "All")

    @rx.event
    def set_hist_q(self, v: str):
        self.hist_q = v

    @rx.event
    def set_view_open(self, v: bool):
        self.view_open = v
