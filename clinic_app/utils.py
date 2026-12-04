# Copyright (c) 2026 Frances Angelica V. Tomales. All rights reserved.
# This source code is for educational/portfolio use only.
# Commercial use is strictly prohibited without written permission.
"""Validation, formatting and security helpers."""
from functools import lru_cache
import hashlib
import hmac
import json
import os
import re
import secrets
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]{2,}$")
PHONE_RE = re.compile(r"^(09\d{9}|\+639\d{9})$")
NAME_RE = re.compile(r"^[A-Za-zÀ-ÿ][A-Za-zÀ-ÿ .'\-]*$")
DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]

ROLES = ["admin", "doctor", "nurse"]
# Permission keys are "<module plural, lowercased, spaces -> underscores>.read|write"
PERMISSIONS = {
    "admin": ["*"],
    "doctor": ["patients.read", "appointments.read", "appointments.write", "consultations.read", "consultations.write",
               "medication_orders.read", "medication_orders.write", "vitals.read", "vitals.write",
               "allergies.read", "allergies.write", "services.read", "charges.read", "payments.read", "inventory.read", "insurance_plans.read", "insurance_claims.read",
               "physicians.read", "schedule_exceptions.read", "schedule_exceptions.write",
               "charges.write", "appointments.status", "appointments.delete",
               "payments.write",  # RBAC audit #4: the doctor can complete checkout when the nurse is tied up with a patient
               "audit_entries.read"],  # RBAC audit #6: see the trail for the records they can reach (row-filtered, see states/audit.py)
    # doctors bill procedures at the point of care (panel-scoped); set their own cutoff / time off (admin can for them)
    # nurse = nurse + front desk + billing in ONE role: in a small clinic the nurse also books, checks in and takes the payment
    "nurse": ["patients.read", "patients.write",
              "appointments.read", "appointments.write", "appointments.status", "appointments.delete",
              "consultations.read", "medication_orders.read",
              # RBAC audit #5: the doctor prescribes; the nurse only moves an order along (send / dispense / cancel) - no creating or editing orders
              "medication_orders.status",
              "vitals.read", "vitals.write", "allergies.read", "allergies.write",
              "inventory.read", "inventory.write", "suppliers.read", "restock_log.read",  # nurses receive and log stock
              "services.read", "services.write", "charges.read", "charges.write", "payments.read", "payments.write",
              "insurance_plans.read", "insurance_plans.write", "coverage_rules.read", "coverage_rules.write",
              "insurance_claims.read", "insurance_claims.write", "schedule_exceptions.read",
              # RBAC rush-hour fix: the front desk books by who is on duty / free; it already read Schedule Exceptions but not the Physicians page it belongs to
              "physicians.read",
              "audit_entries.read"],  # RBAC audit #6: check who changed a bill / order themselves during rush hour (own-activity view, states/audit.py)
}

# Clinic profile used on printed documents (override with environment variables).
CLINIC = {
    "name": os.environ.get("CLINIC_NAME", "CardiCue Clinic"),
    "address": os.environ.get("CLINIC_ADDRESS", "Unit 1, Medical Arcade, Quezon City, Philippines"),
    "phone": os.environ.get("CLINIC_PHONE", "(02) 8123 4567"),
    "email": os.environ.get("CLINIC_EMAIL", "hello@cardicue.example"),
}


def now_time_str() -> str:
    """Current local time as HH:MM (the format Appointment.time / Consultation.time are stored in)."""
    return datetime.now().strftime("%H:%M")


def today_str() -> str:
    return date.today().isoformat()


def now_str() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def parse_date(s: str):
    try:
        return datetime.strptime(s, "%Y-%m-%d").date()
    except (ValueError, TypeError):
        return None


def parse_datetime(s: str):
    try:
        return datetime.strptime(s, "%Y-%m-%d %H:%M:%S")
    except (ValueError, TypeError):
        return None


@lru_cache(maxsize=4096)
def valid_time(s: str) -> bool:
    try:
        datetime.strptime(s, "%H:%M")
        return True
    except (ValueError, TypeError):
        return False


@lru_cache(maxsize=4096)  # pure + a few hundred distinct values: lookups used to call strptime once per appointment row (60k calls = 0.8 s)
def fmt_time(t: str) -> str:
    try:
        return datetime.strptime(t, "%H:%M").strftime("%I:%M %p")
    except (ValueError, TypeError):
        return t or ""


@lru_cache(maxsize=8192)  # pure (str / date / None are all hashable)
def fmt_date(d) -> str:
    """Clinical display date, e.g. 'Nov 28, 2026' (the raw ISO value stays in the data for sorting)."""
    p = parse_date(d) if isinstance(d, str) else d
    return p.strftime("%b %d, %Y") if p else (d or "")


def _local_tz():
    """Clinic display timezone (env CLINIC_TZ, default Asia/Manila). Falls back to the server's local zone."""
    import os
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(os.environ.get("CLINIC_TZ", "Asia/Manila"))
    except Exception:
        return None


def fmt_stamp(v, assume_utc: bool = False) -> str:
    """Human-readable LOCAL timestamp, e.g. 'Nov 29, 2026 · 9:28 AM'.

    Accepts datetimes and ISO strings, including '2026-11-29T01:28:09.798396+00:00'. Timezone-aware values are converted to the
    clinic's local zone; naive values are treated as UTC when `assume_utc` is set (audit-style logs store UTC) else shown as-is."""
    d = v if isinstance(v, datetime) else None
    if d is None:
        txt = str(v or "").strip()
        if not txt:
            return ""
        try:
            d = datetime.fromisoformat(txt.replace("Z", "+00:00"))
        except ValueError:
            return txt
    if d.tzinfo is None and assume_utc:
        d = d.replace(tzinfo=timezone.utc)
    if d.tzinfo is not None:
        tz = _local_tz()
        d = d.astimezone(tz) if tz else d.astimezone()
        d = d.replace(tzinfo=None)
    return d.strftime("%b %d, %Y · ") + d.strftime("%I:%M %p").lstrip("0")


def fmt_phone(v) -> str:
    """'09171234567' / '+639171234567' -> '0917 123 4567' (unchanged when it does not look like a PH mobile number)."""
    raw = str(v or "").replace(" ", "").replace("-", "")
    if raw.startswith("+63") and len(raw) == 13:
        raw = "0" + raw[3:]
    if len(raw) == 11 and raw.isdigit():
        return f"{raw[:4]} {raw[4:7]} {raw[7:]}"
    return str(v or "")


def bmi_category(value: str) -> str:
    """WHO adult BMI band for a BMI string ('' when unavailable). Adult cut-offs only."""
    try:
        b = float(value)
    except (TypeError, ValueError):
        return ""
    return "Underweight" if b < 18.5 else "Normal" if b < 25 else "Overweight" if b < 30 else "Obese"


def fmt_money(v) -> str:
    try:
        return f"₱{Decimal(str(v)):,.2f}"
    except (ValueError, TypeError, InvalidOperation):
        return "₱0.00"


def to_decimal(v) -> Decimal:
    try:
        return Decimal(str(v))
    except (ValueError, TypeError, InvalidOperation):
        return Decimal("0.00")


def natkey(s: str):
    return [int(p) if p.isdigit() else p.lower() for p in re.split(r"(\d+)", str(s))]


def full_name(first: str, middle: str, last: str) -> str:
    return " ".join(p for p in (first, middle, last) if p).strip()


def age_from_dob(dob) -> str:
    if isinstance(dob, str):
        d = parse_date(dob)
    else:
        d = dob
    if not d:
        return ""
    t = date.today()
    return str(t.year - d.year - ((t.month, t.day) < (d.month, d.day)))


def bmi(weight_kg, height_cm) -> str:
    """Body-mass index as a string with one decimal, or '' when inputs are missing/invalid."""
    try:
        w, h = Decimal(str(weight_kg)), Decimal(str(height_cm)) / 100
        return f"{w / (h * h):.1f}" if w > 0 and h > 0 else ""
    except (InvalidOperation, ValueError, TypeError, ZeroDivisionError):
        return ""


def describe_vitals(v) -> str:
    """One-line summary of a Vitals row (object or dict) for notes and documents."""
    g = (lambda k: v.get(k)) if isinstance(v, dict) else (lambda k: getattr(v, k, None))
    parts = []
    if g("systolic") and g("diastolic"):
        parts.append(f"BP {g('systolic')}/{g('diastolic')} mmHg")
    if g("pulse"):
        parts.append(f"HR {g('pulse')} bpm")
    if g("resp_rate"):
        parts.append(f"RR {g('resp_rate')}/min")
    if g("temperature") not in (None, ""):
        parts.append(f"Temp {g('temperature')} °C")
    if g("spo2"):
        parts.append(f"SpO2 {g('spo2')}%")
    if g("weight_kg") not in (None, ""):
        parts.append(f"Wt {g('weight_kg')} kg")
    if g("height_cm") not in (None, ""):
        parts.append(f"Ht {g('height_cm')} cm")
    b = bmi(g("weight_kg"), g("height_cm")) if g("weight_kg") and g("height_cm") else ""
    if b:
        parts.append(f"BMI {b}")
    return ", ".join(parts)


def pct_change(cur: float, prev: float) -> int:
    if prev == 0:
        return 100 if cur > 0 else 0
    return round((cur - prev) / prev * 100)


_COMMON = {"password", "password1", "password123", "admin123", "admin1234", "qwerty123", "letmein123", "welcome123", "iloveyou1",
           "12345678", "123456789", "1234567890", "clinic123", "cardicue1"}


def password_problem(pw: str, username: str = "") -> str:
    """'' if the password is acceptable, else a one-line reason (length first, then obvious weak choices)."""
    if len(pw) < 8:
        return "Password must be at least 8 characters."
    if pw.lower() in _COMMON or len(set(pw)) < 5:
        return "That password is too easy to guess. Choose something less common."
    if username and username.lower() in pw.lower():
        return "Password must not contain your username."
    if not (any(c.isalpha() for c in pw) and any(c.isdigit() for c in pw)):
        return "Use both letters and numbers (a passphrase of several words is even better)."
    return ""


def hash_password(password: str, salt: str | None = None) -> tuple[str, str]:
    salt = salt or secrets.token_hex(16)
    h = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 200_000).hex()
    return h, salt


def verify_password(password: str, hashed: str, salt: str) -> bool:
    return hmac.compare_digest(hash_password(password, salt)[0], hashed)


def validate_field(f, value: str) -> str:
    """Return an error message for a single field value ('' when valid)."""
    v = (value or "").strip()
    if not v:
        return f"{f.label} is required" if f.required else ""
    if len(v) > (f.maxlen if f.kind != "textarea" else 1000):
        return f"{f.label} is too long (max {f.maxlen})"
    k = f.kind
    if k == "email" and not EMAIL_RE.match(v):
        return "Enter a valid email address (name@example.com)"
    if k == "tel" and not PHONE_RE.match(v.replace(" ", "").replace("-", "")):
        return "Use a PH mobile number: 09XXXXXXXXX or +639XXXXXXXXX"
    if k == "date" and not parse_date(v):
        return "Enter a valid date"
    if k == "time" and not valid_time(v):
        return "Enter a valid time"
    if k == "number":
        if f.dtype == "decimal":
            try:
                Decimal(v)
            except (ValueError, InvalidOperation):
                return f"{f.label} must be a valid number"
            if f.min is not None and Decimal(v) < f.min:
                return f"{f.label} must be at least {f.min:g}"
            if f.max is not None and Decimal(v) > f.max:
                return f"{f.label} must be at most {f.max:g}"
        else:
            try:
                n = float(v)
            except ValueError:
                return f"{f.label} must be a number"
            if f.dtype == "int" and n != int(n):
                return f"{f.label} must be a whole number"
            if f.min is not None and n < f.min:
                return f"{f.label} must be at least {f.min:g}"
            if f.max is not None and n > f.max:
                return f"{f.label} must be at most {f.max:g}"
    if k in ("select",) and f.options and v not in f.options:
        return f"Select a valid {f.label.lower()}"
    if f.key.endswith("_name") and not NAME_RE.match(v):
        return "Only letters, spaces, . ' - allowed"
    return ""


def has_permission(role_name: str, permission: str) -> bool:
    if role_name not in PERMISSIONS:
        return False
    perms = PERMISSIONS[role_name]
    return "*" in perms or permission in perms


def serialize_value(v) -> str:
    """Serialize a model field value to string for display."""
    if v is None:
        return ""
    if isinstance(v, Decimal):
        return str(v)
    if isinstance(v, (date, datetime)):
        return v.isoformat() if isinstance(v, date) and not isinstance(v, datetime) else v.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(v, bool):
        return "1" if v else "0"
    if isinstance(v, (list, dict)):
        return json.dumps(v)
    return str(v)


# ------------------------------------------------------------------------------------------------ automatic Title Case --
_ROMAN = {"ii", "iii", "iv", "vi", "vii", "viii", "ix"}                      # name suffixes: "iii" -> "III"
_ACRONYMS = {"ncr", "ph", "po", "gpo", "usa", "uk", "uae", "bgc", "ppa", "qc", "bf", "cdo"}     # kept in capitals inside addresses
_STREETWORDS = {"st", "ave", "rd", "dr", "blvd", "brgy", "bldg", "fl", "hwy", "cor", "sto", "sta", "ext", "lt", "blk", "lot", "unit", "apt", "rm", "flr", "rd", "ave"}  # abbreviations: never "deliberate caps"
_SMALL = {"of", "the", "and", "at", "in", "near", "on", "along", "beside", "cor", "corner"}  # stay lowercase inside an address (not first)
_L = r"[^\W\d_]"  # any letter (Unicode: Piñas, Muñoz, José)
_RUN = re.compile(rf"(?<![^\W_]){_L}+(?:['’]{_L}+)*")


def _cap_run(m) -> str:
    word = m.group(0)
    sep = "’" if "’" in word else "'"
    parts = word.split(sep)
    out = parts[0].capitalize()
    for p in parts[1:]:  # O'Brien, D'Angelo, L'Oreal (one-letter prefix) but Mary's / Don't stay lower
        out += sep + (p.capitalize() if len(parts[0]) == 1 else p)
    return out


def smart_title(text: str, mode: str = "name") -> str:
    """Title Case for names ("juan dela cruz" -> "Juan Dela Cruz") and addresses ("blk 5 lot 12a, brgy san jose" -> "Blk 5 Lot 12A, Brgy San Jose").
    Handles O'Brien, hyphens, Jr. / III, ordinals (3rd), unit numbers (12A), known acronyms (NCR) in addresses. A word that is already mixed case
    (McDonald, DeLeon) is left exactly as typed; ALL-CAPS and all-lowercase words are converted. Idempotent."""
    if not text:
        return text or ""
    lines = []
    for line in str(text).replace("\r", "").split("\n"):
        line = re.sub(r"\s*,\s*", ", ", re.sub(r"[ \t]+", " ", line)).strip() if mode == "address" else re.sub(r"[ \t]+", " ", line).strip()
        out = []
        deliberate = mode == "address" and not line.isupper()  # short ALL-CAPS words (QC, BF) inside normal text are intentional; a fully capitalised line is not
        for i, tok in enumerate(line.split(" ")):
            low = tok.lower()
            core = low.strip(".,;:()")
            if any(c.isupper() for c in tok[1:]) and any(c.islower() for c in tok):  # McDonald, DeLeon: respect what was typed
                out.append(tok)
            elif "-" in tok and tok[0].isupper() and not tok.isupper():  # Daga-as, Santos-reyes: already capitalised by the person, leave it
                out.append(tok)
            elif deliberate and 1 < len(core) <= 3 and tok.isupper() and core not in _STREETWORDS:
                out.append(tok)
            elif mode == "address" and core in _ACRONYMS:
                out.append(low.replace(core, core.upper()))
            elif core in _ROMAN:
                out.append(low.replace(core, core.upper()))
            elif mode == "address" and i > 0 and core in _SMALL:
                out.append(low)
            else:
                t = _RUN.sub(_cap_run, low)
                out.append(re.sub(r"^(\d+)([a-z])([.,;:)]*)$", lambda m: m.group(1) + m.group(2).upper() + m.group(3), t))  # 12a -> 12A, 3rd stays 3rd
        lines.append(" ".join(out))
    return "\n".join(lines)


def live_title(text: str, mode: str = "name") -> str:
    """Title Case WHILE TYPING. Never changes the length or the spacing (so the cursor does not jump): finished words get the full smart_title
    treatment (Dela Cruz, NCR, of / the), the word still being typed only gets its first letter capitalised. Blur and save still run smart_title."""
    if not text:
        return text or ""
    m = re.search(r"\S*$", text)
    start = m.start()
    head, last = text[:start], text[start:]
    def first_up(t: str) -> str:  # capitalise the first letter of every token (after a space; NOT after a hyphen, so Daga-as survives); leave the rest as typed
        return re.sub(r"(?:(?<=^)|(?<=[\s(/]))([^\W\d_])", lambda k: k.group(1).upper(), t)
    if head.strip():
        done = smart_title(head, mode) if "\n" not in head else None
        cand = None
        if done is not None:
            tail_ws = head[len(head.rstrip()):]
            cand = done + tail_ws if done else None
            if cand is not None and len(cand) != len(head):
                cand = None  # smart_title changed spacing / commas: do not shift the cursor, fall back
        head = cand if cand is not None else first_up(head)
    low = last.lower()
    if mode == "address" and low.strip(".,;:()") in _SMALL and head.strip():
        return head + last
    return head + first_up(last)

