# Copyright (c) 2026 Frances Angelica V. Tomales. All rights reserved.
# This source code is for educational/portfolio use only.
# Commercial use is strictly prohibited without written permission.
"""Lookup maps used by dropdowns (code -> label) and row decoration."""
import json
import re
import time
from datetime import date, datetime, timezone
from decimal import Decimal

from sqlalchemy import event
from sqlalchemy.orm import Session as _SASession
from sqlmodel import select

from .models import (AuditLog, AuthSession, Allergy, Appointment, Charge, Consultation, InsuranceClaim, InsurancePlan, InsuranceRule, InventoryItem, Patient, Payment, Pharmacy, Physician, Role, Supplier,
                     Service, User)
from .scope import current_scope, scope_key
from .tenancy import current_clinic
from .utils import fmt_date, fmt_phone, fmt_time, full_name, natkey, serialize_value


# ---------------------------------------------------------------- patient search (name / date of birth / contact number) --
_MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december"]


def _nsn(digits: str) -> str:
    """National significant number of a PH phone: '0917...', '+63917...' and '917...' all become '917...'."""
    d = re.sub(r"\D", "", digits or "")
    if d.startswith("63") and len(d) > 10:
        d = d[2:]
    return d[1:] if d.startswith("0") else d


def patient_sx(name: str, dob, phone: str) -> dict:
    """Search data for one patient: text blob (name + every common way to write the birth date + phone), ISO birth date, phone number."""
    bits = [name.lower(), (phone or "").lower(), re.sub(r"\D", "", phone or "")]
    iso = ""
    if dob:
        iso = dob.isoformat()
        m, d, y, mn = dob.month, dob.day, dob.year, _MONTHS[dob.month - 1]
        for dd, mm in ((f"{d:02d}", f"{m:02d}"), (str(d), str(m))):
            bits += [f"{mm}/{dd}/{y}", f"{dd}/{mm}/{y}", f"{mm}-{dd}-{y}", f"{mm}.{dd}.{y}"]
        for mname in (mn, mn[:3]):
            for dd in (f"{d:02d}", str(d)):
                bits += [f"{mname} {dd}, {y}", f"{mname} {dd} {y}", f"{dd} {mname} {y}"]
        bits.append(iso)
    return {"txt": " | ".join(bits), "iso": iso, "ph": _nsn(phone or "")}


def _q_dates(q: str) -> tuple[set, set]:
    """A numerically typed date -> (full ISO dates it could mean, 'MM-DD' suffixes). 08/21/1999 reads month-first; day-first only if it is possible too."""
    full, md = set(), set()
    m = re.fullmatch(r"(\d{4})[/\-.](\d{1,2})[/\-.](\d{1,2})", q)
    if m:
        full.add(f"{int(m[1]):04d}-{int(m[2]):02d}-{int(m[3]):02d}")
    m = re.fullmatch(r"(\d{1,2})[/\-.](\d{1,2})[/\-.](\d{2}|\d{4})", q)
    if m:
        a, b, y = int(m[1]), int(m[2]), m[3]
        years = [int(y)] if len(y) == 4 else [1900 + int(y), 2000 + int(y)]
        for yy in years:
            for mo, dy in ((a, b), (b, a)):
                if 1 <= mo <= 12 and 1 <= dy <= 31:
                    full.add(f"{yy:04d}-{mo:02d}-{dy:02d}")
    m = re.fullmatch(r"(\d{1,2})[/\-.](\d{1,2})", q)
    if m:
        a, b = int(m[1]), int(m[2])
        for mo, dy in ((a, b), (b, a)):
            if 1 <= mo <= 12 and 1 <= dy <= 31:
                md.add(f"{mo:02d}-{dy:02d}")
    return full, md


def dob_candidates(q: str) -> list[date]:
    """All valid birth-date interpretations a typed query could mean, as date objects.

    Numeric ("08/21/1999" -> [1999-08-21]; "8/21/99" -> [1999-08-21, 2099-08-21]) and written
    month notations ("august 21, 1999", "21 august 1999", "21st aug 1999"). Non-dates -> [].
    """
    found: set[date] = set()
    full, _md = _q_dates(q)
    for iso in sorted(full):
        try:
            found.add(date.fromisoformat(iso))
        except ValueError:
            pass
    mon_of = {name: i + 1 for i, name in enumerate(_MONTHS)}
    mon_of.update({name[:3]: i + 1 for i, name in enumerate(_MONTHS)})
    names = "|".join(mon_of.keys())
    # month name first: "august 21, 1999", "aug 21 1999"
    m = re.search(rf"\b({names})\b\D*(\d{{1,2}})(?:st|nd|rd|th)?\D*(\d{{2}}|\d{{4}})\b", q, re.IGNORECASE)
    if m:
        _dob_add(found, mon_of[m.group(1).lower()], int(m.group(2)), m.group(3))
    # day first: "21 august 1999", "21st aug 1999"
    m = re.search(rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\D*\b({names})\b\D*(\d{{2}}|\d{{4}})\b", q, re.IGNORECASE)
    if m:
        _dob_add(found, mon_of[m.group(2).lower()], int(m.group(1)), m.group(3))
    return sorted(found)


def _dob_add(found: set[date], month: int, day: int, year: str) -> None:
    yy = int(year)
    years = [yy] if len(year) == 4 else [1900 + yy, 2000 + yy]
    for y in years:
        try:
            found.add(date(y, month, day))
        except ValueError:
            pass


def sx_match(q: str, hay: str, sx: dict | None) -> bool:
    """Does the search text hit this row? `hay` = its own searchable text; `sx` = the patient's name/DOB/phone data (or None)."""
    q = (q or "").strip().lower()
    if not q or q in hay:
        return True
    if not sx:
        return False
    if q in sx["txt"]:
        return True
    full, md = _q_dates(q)
    if sx["iso"] and (sx["iso"] in full or sx["iso"][5:] in md):
        return True
    if re.fullmatch(r"[\d\s+()\-]+", q):
        n = _nsn(q)
        return len(n) >= 3 and n in sx["ph"]
    return False


def physician_name(p) -> str:
    return f"Dr. {p.first_name} {p.last_name}".strip()


ZERO = Decimal("0.00")


def compute_balances(s) -> dict[str, Decimal]:
    """Outstanding balance per patient = sum(charge qty x unit price) - sum(Paid payments). Positive = patient owes.
    Reads only the three columns it needs (no ORM entity per row: ~5x faster on a big clinic), same exact Decimal arithmetic."""
    bal: dict[str, Decimal] = {}
    for code, price, qty in s.exec(select(Charge.patient_code, Charge.unit_price, Charge.quantity).where(Charge.status == "Active")).all():
        bal[code] = bal.get(code, ZERO) + Decimal(str(price)) * int(qty)
    for code, amount in s.exec(select(Payment.patient_code, Payment.amount).where(Payment.status == "Paid")).all():
        bal[code] = bal.get(code, ZERO) - Decimal(str(amount))
    return {k: v.quantize(Decimal("0.01")) for k, v in bal.items()}


def patient_balance(s, code: str) -> Decimal:
    """One patient's outstanding balance. Reads ONLY that patient's charges / payments (it used to scan every charge and payment
    in the clinic each time a patient chart or the assistant opened); same arithmetic as compute_balances."""
    total = ZERO
    for c in s.exec(select(Charge).where(Charge.patient_code == code, Charge.status == "Active")).all():
        total += Decimal(str(c.unit_price)) * int(c.quantity)
    for p in s.exec(select(Payment).where(Payment.patient_code == code, Payment.status == "Paid")).all():
        total -= Decimal(str(p.amount))
    return total.quantize(Decimal("0.01"))


def active_allergies(s, patient_code: str) -> list:
    return s.exec(select(Allergy).where(Allergy.patient_code == patient_code, Allergy.status == "Active")).all()


# Small, non-exhaustive drug-class map so a class allergy (e.g. "Penicillin", "NSAIDs") also flags its members.
# This is a safety net, not a substitute for a drug database or clinical judgement.
DRUG_CLASSES = {
    "penicillin": ("penicillin", "amoxicillin", "ampicillin", "co-amoxiclav", "cloxacillin", "dicloxacillin"),
    "sulfa": ("sulfa", "sulfamethoxazole", "cotrimoxazole", "co-trimoxazole", "sulfadiazine"),
    "nsaid": ("nsaid", "ibuprofen", "naproxen", "diclofenac", "mefenamic", "ketorolac", "aspirin", "celecoxib"),
    "cephalosporin": ("cephalosporin", "cefalexin", "cephalexin", "cefuroxime", "ceftriaxone", "cefixime"),
    "macrolide": ("macrolide", "azithromycin", "clarithromycin", "erythromycin"),
}


def allergy_conflict(allergies, medication: str):
    """Return the first active allergy that matches the medication, or None.

    Matches case-insensitively when the allergen is contained in the medication name or vice versa
    ('Amoxicillin' vs 'Amoxicillin 500mg'), or when both belong to the same class in DRUG_CLASSES."""
    med = (medication or "").strip().lower()
    if not med:
        return None
    for a in allergies:
        al = (a.allergen or "").strip().lower()
        if not al:
            continue
        if al in med or med in al:
            return a
        for members in DRUG_CLASSES.values():
            if any(m in al for m in members) and any(m in med for m in members):
                return a
    return None


# ---- build_ctx cache ------------------------------------------------------------------------------------------------
# build_ctx() reads ~10 whole tables (+ every charge and payment for balances). It used to be thrown away on EVERY committed write
# of ANY table (even an audit-log line), so during a busy clinic day (check-ins, vitals, payments all day) nearly every page load
# rebuilt everything: that was the "slow between pages" at rush hour. Now:
#   1. versions are tracked PER TABLE (SQLAlchemy after_flush / after_commit); audit-log and session rows never invalidate anything;
#   2. the lookup is built in SECTIONS (patients, physicians, appointments, consultations, balances, allergies, ...), each cached with
#      the versions of only the tables it reads - e.g. a new appointment status rebuilds just the appointment section;
#   3. bulk statements (insert/update/delete executed directly) and any unknown write invalidate everything (safe default);
#   4. 60 s safety TTL for writes made by other processes. One cache per clinic: tenants never see each other's lookups.
# Callers treat the returned dict as read-only.
_NOISE_TABLES = {AuditLog.__tablename__, AuthSession.__tablename__}  # written constantly, read by no lookup
_ANY_VER = [0]  # bumped by writes we cannot attribute to a table -> everything is invalid
_TBL_VER: dict[str, int] = {}
_CTX_VER = [0]  # total commits (kept for compatibility)
_CTX_TTL = 60.0


@event.listens_for(_SASession, "after_flush")
def _track_flush(session, _ctx) -> None:
    t = session.info.setdefault("_cc_tbls", set())
    for coll in (session.new, session.dirty, session.deleted):
        for o in coll:
            n = getattr(o, "__tablename__", None)
            if n:
                t.add(n)
            else:
                session.info["_cc_any"] = True


@event.listens_for(_SASession, "do_orm_execute")
def _track_bulk(state) -> None:
    if state.is_insert or state.is_update or state.is_delete:  # bulk statement: we do not know which rows -> be safe
        state.session.info["_cc_any"] = True


@event.listens_for(_SASession, "after_rollback")
def _forget_flush(session) -> None:
    session.info.pop("_cc_tbls", None)
    session.info.pop("_cc_any", None)


@event.listens_for(_SASession, "after_commit")
def _bump_ctx_version(session) -> None:
    tbls = session.info.pop("_cc_tbls", None) or set()
    if session.info.pop("_cc_any", False):
        _ANY_VER[0] += 1
    for n in tbls:
        _TBL_VER[n] = _TBL_VER.get(n, 0) + 1
    _CTX_VER[0] += 1


def table_version(*tables: str) -> int:
    """Changes whenever one of these tables (or anything unattributable) is written. Monotonic."""
    return _ANY_VER[0] + sum(_TBL_VER.get(t, 0) for t in tables)


def data_version() -> int:
    """Changes on every committed write that can affect what lists / lookups show (audit-log + session rows do not count).
    Other caches (e.g. the list rows) use the same rule; a module whose OWN table is a noise table adds table_version(its table)."""
    return _ANY_VER[0] + sum(v for t, v in _TBL_VER.items() if t not in _NOISE_TABLES)


_SEC: dict[tuple, tuple] = {}  # (clinic, scope, section) -> (version, built at, value)
_ASM: dict[tuple, tuple] = {}  # (clinic, scope) -> (ids of the sections used, sections, assembled ctx)
# Sections that hold PATIENT data are built through the ORM under the caller's record-level scope (scope.py), so a doctor's lookup only
# knows that doctor's own patients. They are cached per (clinic, scope) and also depend on the tables that define the doctor's panel.
_SCOPED_SECTIONS = frozenset({"patient", "appt", "consult", "balance", "allergy"})


def _section(s, name: str, tables: tuple, build, cached: bool = True):
    if not cached:
        return build(s)
    scoped = current_scope() is not None and name in _SCOPED_SECTIONS
    if scoped:  # a new appointment / consultation / attending physician changes WHO is in the panel, so it invalidates these too
        tables = tables + (_T[Appointment], _T[Consultation], _T[Patient])
    key = (current_clinic() or "", scope_key() if scoped else "", name)
    ver = table_version(*tables)  # read BEFORE the query: a write during it makes the entry stale immediately
    hit = _SEC.get(key)
    if hit is not None and hit[0] == ver and time.monotonic() - hit[1] < _CTX_TTL:
        return hit[2]
    val = build(s)
    _SEC[key] = (ver, time.monotonic(), val)
    return val


_T = {m: m.__tablename__ for m in (Patient, Physician, Pharmacy, Supplier, InsurancePlan, InsuranceRule, Appointment, Consultation, InventoryItem,
                                   Service, Allergy, Charge, Payment)}


def _sec_patient(s) -> dict:
    labels: dict[str, str] = {}
    short: dict[str, str] = {}
    info: dict[str, dict] = {}
    pins: dict[str, dict] = {}
    pnames: dict[str, str] = {}
    psx: dict[str, dict] = {}  # patient code -> search data (name / DOB formats / phone)
    pdisp: dict[str, dict[str, str]] = {}  # patient code -> {"title": "Name · Aug 21, 1999", "sub": "0917 123 4567"} for pickers
    for p in s.exec(select(Patient.code, Patient.first_name, Patient.middle_name, Patient.last_name, Patient.dob, Patient.phone,
                          Patient.insurance_plan_code, Patient.insurance2_plan_code, Patient.insurance_member_id, Patient.insurance_valid_until,
                          Patient.insurance2_member_id, Patient.insurance2_valid_until)).all():
        n = full_name(p.first_name, p.middle_name, p.last_name)
        pnames[p.code] = n
        psx[p.code] = patient_sx(n, p.dob, p.phone)
        pdisp[p.code] = {"title": f"{n} · {fmt_date(p.dob)}" if p.dob else n, "sub": fmt_phone(p.phone) or "No contact number"}
        # picker label = name, date of birth, contact number (the three details that identify a patient at the desk)
        labels[p.code] = f"{p.code} - {n} · DOB {fmt_date(p.dob) or 'n/a'} · {fmt_phone(p.phone) or 'no contact no.'}"
        info[p.code] = {"name": n, "dob": fmt_date(p.dob) or "", "phone": fmt_phone(p.phone) or ""}
        short[p.code] = n
        if p.insurance_plan_code or p.insurance2_plan_code:  # coverage lookups (charge hint, claims, drawer) never need a second query
            pins[p.code] = {"plan": p.insurance_plan_code, "member": p.insurance_member_id or "",
                            "valid": str(p.insurance_valid_until or ""),
                            "plan2": p.insurance2_plan_code, "member2": p.insurance2_member_id or "",
                            "valid2": str(p.insurance2_valid_until or "")}
    labels = dict(sorted(labels.items(), key=lambda kv: natkey(kv[0])))
    return {"pnames": pnames, "psx": psx, "pdisp": pdisp, "labels": labels, "info": info, "short": short, "ins": pins,
            "disp": {labels[c]: d["title"] for c, d in pdisp.items()}}  # patient label -> how a picked patient is shown


def _sec_phys(s) -> dict:
    labels, short = {}, {}
    for d in s.exec(select(Physician)).all():
        labels[d.code] = f"{d.code} - {physician_name(d)} ({d.specialization})"
        short[d.code] = f"Dr. {d.last_name}"
    return {"labels": dict(sorted(labels.items(), key=lambda kv: natkey(kv[0]))), "short": short}


def _sec_ref(s) -> dict:
    """Pharmacies, suppliers, insurance plans + rules, services: small, rarely edited."""
    lab: dict[str, dict] = {"pharmacy": {}, "supplier": {}, "insurance": {}, "service": {}}
    short_svc: dict[str, str] = {}
    info: dict[str, dict] = {"service": {}, "insurance": {}, "rules": {}}
    svc_by_name: dict[str, str] = {}
    for ph in s.exec(select(Pharmacy)).all():
        lab["pharmacy"][ph.code] = f"{ph.code} - {ph.name}"
    for sp in s.exec(select(Supplier)).all():
        lab["supplier"][sp.code] = f"{sp.code} - {sp.name}" + ("" if sp.status == "Active" else " [Inactive]")
    for ip in s.exec(select(InsurancePlan)).all():
        lab["insurance"][ip.code] = f"{ip.code} - {ip.name} · {ip.plan_type}" + ("" if ip.status == "Active" else " [Inactive]")
        info["insurance"][ip.code] = {"name": ip.name, "type": ip.plan_type, "pct": int(ip.coverage_pct or 0), "copay": str(ip.copay or 0),
                                      "active": ip.status == "Active"}
    for ru in s.exec(select(InsuranceRule)).all():
        info["rules"].setdefault(ru.plan_code, {})[ru.category] = int(ru.coverage_pct or 0)
    for sv in s.exec(select(Service)).all():
        tag = "" if sv.status == "Active" else " [Inactive]"
        lab["service"][sv.code] = f"{sv.code} - {sv.name} (₱{Decimal(str(sv.price)):,.2f}){tag}"
        short_svc[sv.code] = sv.name
        if sv.status == "Active":
            svc_by_name.setdefault(sv.name, sv.code)
        info["service"][sv.code] = {"price": str(sv.price), "active": sv.status == "Active", "category": sv.category}
    for k in lab:
        lab[k] = dict(sorted(lab[k].items(), key=lambda kv: natkey(kv[0])))
    return {"labels": lab, "short_svc": short_svc, "info": info, "svc_by_name": svc_by_name}


def _sec_meds(s) -> dict:
    return {i.name: i.name for i in s.exec(select(InventoryItem).where(InventoryItem.category == "Medicine")).all()}


def _sec_appt(s, pnames: dict) -> dict:
    labels, owner, info = {}, {}, {}
    for code, pcode, pdate, ptime, physician, vtype in s.exec(
            select(Appointment.code, Appointment.patient_code, Appointment.date, Appointment.time,
                   Appointment.physician_code, Appointment.visit_type)).all():
        labels[code] = f"{code} - {pdate} {fmt_time(ptime)} · {pnames.get(pcode, '?')}"
        owner[code] = pcode
        info[code] = {"physician": physician, "date": str(pdate), "visit_type": vtype, "time": fmt_time(ptime)}
    return {"labels": dict(sorted(labels.items(), key=lambda kv: natkey(kv[0]))), "owner": owner, "info": info}


def _sec_consult(s, pnames: dict) -> dict:
    labels, owner = {}, {}
    for code, pcode, cdate in s.exec(select(Consultation.code, Consultation.patient_code, Consultation.date)).all():
        labels[code] = f"{code} - {pnames.get(pcode, '?')} · {cdate}"
        owner[code] = pcode
    return {"labels": dict(sorted(labels.items(), key=lambda kv: natkey(kv[0]))), "owner": owner}


def _sec_allergy(s) -> dict:
    out: dict[str, list[str]] = {}
    for pcode, allergen, severity in s.exec(select(Allergy.patient_code, Allergy.allergen, Allergy.severity).where(Allergy.status == "Active")).all():
        out.setdefault(pcode, []).append(f"{allergen} ({severity})")
    return out


def _assemble(s, cached: bool) -> dict:
    pat = _section(s, "patient", (_T[Patient],), _sec_patient, cached)
    phy = _section(s, "phys", (_T[Physician],), _sec_phys, cached)
    ref = _section(s, "ref", (_T[Pharmacy], _T[Supplier], _T[InsurancePlan], _T[InsuranceRule], _T[Service]), _sec_ref, cached)
    med = _section(s, "meds", (_T[InventoryItem],), _sec_meds, cached)
    apt = _section(s, "appt", (_T[Appointment], _T[Patient]), lambda ss: _sec_appt(ss, pat["pnames"]), cached)
    con = _section(s, "consult", (_T[Consultation], _T[Patient]), lambda ss: _sec_consult(ss, pat["pnames"]), cached)
    bal = _section(s, "balance", (_T[Charge], _T[Payment]), compute_balances, cached)
    alg = _section(s, "allergy", (_T[Allergy],), _sec_allergy, cached)
    parts = (pat, phy, ref, med, apt, con, bal, alg)
    key = (current_clinic() or "", scope_key())
    sig = tuple(id(x) for x in parts)
    if cached:
        hit = _ASM.get(key)
        if hit is not None and hit[0] == sig:
            return hit[2]  # nothing changed: the very same dict as last time
    labels = {"patient": pat["labels"], "physician": phy["labels"], "appointment": apt["labels"], "consultation": con["labels"],
              "pharmacy": ref["labels"]["pharmacy"], "medication": med, "service": ref["labels"]["service"],
              "supplier": ref["labels"]["supplier"], "insurance": ref["labels"]["insurance"]}
    ctx = {"labels": labels, "owner": {"appointment": apt["owner"], "consultation": con["owner"]},
           "short": {"physician": phy["short"], "patient": pat["short"], "service": ref["short_svc"]},
           "info": {"patient": pat["info"], "appointment": apt["info"], "service": ref["info"]["service"], "insurance": ref["info"]["insurance"],
                    "patient_ins": pat["ins"], "rules": ref["info"]["rules"]},
           "svc_by_name": ref["svc_by_name"], "balance": bal, "allergies": alg, "psx": pat["psx"], "pdisp": pat["pdisp"], "disp": pat["disp"]}
    if cached:
        _ASM[key] = (sig, parts, ctx)  # holds `parts`, so their ids cannot be reused while this entry lives
    return ctx


def build_ctx(s) -> dict:
    """Cached, sectioned lookup (see the comment above). Returns {'labels', 'owner', 'short', 'info', ...}; treat as read-only."""
    return _assemble(s, True)


def _build_ctx(s) -> dict:
    """Uncached build (tests / one-off scripts)."""
    return _assemble(s, False)


def short_ctx(s) -> dict:
    """Just {"short": {"patient": {code: name}, "physician": {code: "Dr. Last"}}}: for pages that only need names (dashboard). It reads the
    patient + physician sections only, so a new appointment / charge / payment does NOT make them rebuild the big appointment lookup."""
    return {"short": {"patient": _section(s, "patient", (_T[Patient],), _sec_patient)["short"],
                      "physician": _section(s, "phys", (_T[Physician],), _sec_phys)["short"]}}


def physician_shorts(s) -> dict[str, str]:
    """{physician code: 'Dr. Lastname'} from the cached physician section (one tiny query only when physicians changed)."""
    return _section(s, "phys", (_T[Physician],), _sec_phys)["short"]


def coverage_for(ctx: dict, patient_code: str, on: date | None = None, rank: str = "Primary") -> dict | None:
    """The patient's primary / secondary insurance, or None when none on file. `expired` flags a lapsed card; `usable` = active and not expired."""
    pi = ctx["info"]["patient_ins"].get(patient_code)
    sfx = "2" if rank == "Secondary" else ""
    code = pi.get("plan" + sfx) if pi else ""
    plan = ctx["info"]["insurance"].get(code) if code else None
    if not plan:
        return None
    valid = pi.get("valid" + sfx, "")
    on = on or date.today()
    expired = bool(valid) and valid < on.isoformat()
    return {**plan, "code": code, "member": pi.get("member" + sfx, ""), "valid": valid, "expired": expired,
            "usable": plan["active"] and not expired, "rank": rank, "rules": ctx["info"]["rules"].get(code, {})}


def line_pct(cov: dict, category: str) -> int:
    """Coverage % for one service category: the plan's rule for that category, else the plan default."""
    return int(cov.get("rules", {}).get(category, cov["pct"]))


def coverage_split_lines(lines: list[tuple[Decimal, int]], copay: Decimal) -> tuple[Decimal, Decimal]:
    """(insurer pays, patient pays) for [(line amount, coverage %)]: the co-pay comes off the total first, the rest is covered line by line.

    With a single line this equals the old rule: insurer = (total - copay) x pct."""
    total = sum((Decimal(a) for a, _ in lines), Decimal("0"))
    if total <= 0:
        return Decimal("0.00"), Decimal("0.00")
    co = min(Decimal(copay), total)
    gross = sum((Decimal(a) * Decimal(p) / Decimal(100) for a, p in lines), Decimal("0"))
    insurer = (gross * (total - co) / total).quantize(Decimal("0.01"))
    return insurer, total - insurer


def coverage_split(total: Decimal, pct: int, copay: Decimal) -> tuple[Decimal, Decimal]:
    return coverage_split_lines([(Decimal(total), pct)], copay)


def visit_lines(s, ctx: dict, appointment_code: str) -> list[tuple[str, Decimal]]:
    """[(service category, line total)] of every charge on a visit."""
    out = []
    for c in s.exec(select(Charge).where(Charge.appointment_code == appointment_code, Charge.status == "Active")).all():
        cat = ctx["info"]["service"].get(c.service_code, {}).get("category", "Other")
        out.append((cat, Decimal(str(c.unit_price)) * int(c.quantity)))
    return out


def claim_estimate(s, ctx: dict, patient_code: str, appointment_code: str, plan_code: str, rank: str) -> tuple[Decimal, Decimal]:
    """(billed, expected from this insurer) for one visit. Primary: per-category rules + co-pay. Secondary: plan % of what the primary leaves."""
    lines = visit_lines(s, ctx, appointment_code)
    billed = sum((a for _, a in lines), Decimal("0.00"))
    plan = ctx["info"]["insurance"].get(plan_code)
    if not plan or billed <= 0:
        return billed, Decimal("0.00")
    if rank == "Secondary":
        prim = s.exec(select(InsuranceClaim).where(InsuranceClaim.appointment_code == appointment_code,
                                                   InsuranceClaim.payer_rank == "Primary", InsuranceClaim.status != "Denied")).first()
        got = Decimal(str(prim.paid_amount if prim and prim.paid_amount is not None else prim.approved_amount if prim and prim.approved_amount is not None
                          else prim.expected_amount)) if prim else Decimal("0")
        left = max(billed - got, Decimal("0"))
        return billed, (left * Decimal(plan["pct"]) / Decimal(100)).quantize(Decimal("0.01"))
    cov = {"pct": plan["pct"], "rules": ctx["info"]["rules"].get(plan_code, {})}
    ins, _ = coverage_split_lines([(a, line_pct(cov, cat)) for cat, a in lines], Decimal(plan["copay"]))
    return billed, ins


def ref_options(ctx: dict, kind: str, patient_code: str = "") -> list[str]:
    labs = ctx["labels"][kind]
    if patient_code and kind in ctx["owner"]:
        own = ctx["owner"][kind]
        return [lab for c, lab in labs.items() if own.get(c) == patient_code]
    return list(labs.values())


def label_to_code(label: str) -> str:
    return label.split(" - ", 1)[0].strip() if label else ""


def model_to_dict(obj) -> dict:
    """Convert a SQLModel instance to a JSON-serializable dict."""
    data = {}
    for column in obj.__table__.columns:
        v = getattr(obj, column.name)
        data[column.name] = serialize_value(v)
    return data


def get_user_roles(s) -> dict:
    """Return {username: role_name} map."""
    roles = {r.id: r.name for r in s.exec(select(Role)).all()}
    user_roles = {}
    for u in s.exec(select(User)).all():
        user_roles[u.username] = roles.get(u.role_id, "")
    return user_roles
