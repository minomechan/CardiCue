# Copyright (c) 2026 Frances Angelica V. Tomales. All rights reserved.
# This source code is for educational/portfolio use only.
# Commercial use is strictly prohibited without written permission.
"""CardiCue Assistant engine: intent registry, RBAC gate, patient/physician resolution and live read-only queries.

Pure Python (no Reflex State) so it can be unit-tested. `components/chatbot.py` wraps it in `ChatbotState` and renders
the result. Nothing here mutates data: every "write" intent only produces a redirect to the (pre-filled) form, and the
form's own handlers re-check permissions.

Reply.actions entries are dicts of strings: {"label", "icon", "href", "do", "arg"}:
  * do == ""            -> navigate to `href` (rx.redirect)
  * do == "patient"     -> pin the patient `arg` in the Patient Context Drawer and open it (then navigate to href if given)
  * do == "pdf_statement" | "pdf_receipt" | "pdf_rx" -> download that PDF for patient `arg`
  * do == "theme"       -> arg = dark | light | toggle
  * do in ("password", "logout", "logout_confirm", "restock", "docs", "noop")
"""
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal
from urllib.parse import quote

from .utils import fmt_date, fmt_money, fmt_phone, fmt_time, full_name, has_permission, today_str

# --------------------------------------------------------------------------------------------- language

CREATE_VERBS = {"add", "new", "create", "register", "enroll", "make", "schedule", "book", "record", "bill", "prescribe", "receive",
                "request", "place", "start", "file", "submit"}
HARD_NAV = {"open", "go", "goto", "navigate", "take", "launch", "bring", "jump", "switch", "download", "print", "check", "checkin"} | CREATE_VERBS
QUESTION_STARTERS = {"how", "what", "whats", "who", "which", "when", "where", "why", "is", "are", "does", "do", "any", "can", "could",
                     "should", "tell", "many", "much"}
FORCE_NAV_PHRASES = (r"\btake me\b", r"\bgo to\b", r"\bopen\b", r"\bnavigate\b", r"\blaunch\b", r"\bgoto\b", r"\bbring me\b")

SYN = {
    "appt": "appointment", "booking": "appointment", "visit": "appointment",
    "doc": "physician", "doctor": "physician", "dr": "physician", "md": "physician", "provider": "physician",
    "pt": "patient", "client": "patient",
    "rev": "revenue", "income": "revenue", "sale": "revenue", "earning": "revenue", "collection": "revenue", "collected": "revenue",
    "med": "medication", "medicine": "medication", "drug": "medication", "rx": "medication",
    "inv": "inventory", "sku": "inventory", "supply": "supply", "item": "item",
    "vital": "vitals", "bp": "vitals", "pulse": "vitals", "spo2": "vitals", "consult": "consultation", "soap": "consultation",
    "allergi": "allergy", "dash": "dashboard", "homepage": "dashboard", "home": "dashboard", "overview": "dashboard",
    "invoices": "invoice", "bil": "bill", "billing": "bill", "paid": "payment", "pay": "payment", "receipt": "receipt",
    "pharmacie": "pharmacy", "dark": "dark", "night": "dark", "light": "light", "bright": "light",
    "signout": "logout", "bye": "logout", "signoff": "logout", "owe": "balance", "owes": "balance", "outstanding": "balance",
    "due": "balance", "unpaid": "balance", "debt": "balance", "arrear": "balance",
    "noshow": "noshow", "reschedule": "schedule", "hi": "hello", "hey": "hello", "hello": "hello",
    "calender": "calendar", "cal": "calendar", "rota": "schedule", "shift": "schedule", "roster": "schedule",
    "stat": "statement", "soa": "statement", "csv": "export", "showed": "show", "showing": "show", "collect": "revenue", "birth": "dob", "birthdate": "dob", "birthday": "dob",
    "phonenumber": "phone", "cellphone": "phone", "mobile": "phone", "tel": "phone", "telephone": "phone",
}


def canon(w: str) -> str:
    if w in SYN:
        return SYN[w]
    if len(w) > 4 and w.endswith("ies"):
        w = w[:-3] + "y"
    elif len(w) >= 3 and w.endswith("s") and not w.endswith(("ss", "us", "is")):
        w = w[:-1]
    return SYN.get(w, w)


def raw_words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", text.lower())


def norm_tokens(text: str) -> list[str]:
    return [canon(w) for w in raw_words(text)]


# --------------------------------------------------------------------------------------------- data classes

@dataclass
class Reply:
    text: str
    actions: list[dict] = field(default_factory=list)
    badge: str = ""
    route: str = ""  # immediate redirect (explicit navigation command)
    do: str = ""  # immediate special action: patient|theme|password|docs|restock|pdf_*
    arg: str = ""
    topic: str = ""
    patient: str = ""  # patient code to pin in the context drawer
    open_patient: bool = False  # slide the drawer open
    denied: bool = False
    fallback: bool = False  # alias of `escalate` (kept for older callers)
    escalate: bool = False  # the rules are unsure / it is an open question -> hand it to the local AI (llm.py) with grounding context
    facts: str = ""  # draft answer from the rules, given to the AI as ground truth
    suggestions: list = field(default_factory=list)  # clickable follow-up prompts
    pname: str = ""  # display name of the patient the answer is about
    method: str = ""  # live handler key, so a follow-up ("and yesterday?") can re-run it


def act(label: str, href: str = "", icon: str = "arrow-right", do: str = "", arg: str = "") -> dict:
    return {"label": label, "icon": icon, "href": href, "do": do, "arg": arg}


@dataclass
class Intent:
    key: str
    label: str
    icon: str
    route: str
    perm: str  # permission needed ("" = any signed-in user)
    kind: str  # view | create | action
    patterns: list[tuple]
    desc: str = ""
    group: str = ""
    params: dict = field(default_factory=dict)  # static query params
    patient_param: str = ""  # name of the form field/query param that carries the patient code
    physician_param: str = ""
    do: str = ""  # special action instead of / in addition to a route
    arg: str = ""
    dynamic: str = ""  # name of a param builder in _DYN


def _cv(nouns: tuple, verbs=("add", "new", "create", "register", "enroll", "make")) -> list[tuple]:
    return [(v, *nouns) for v in verbs]


def _I(*a, **k) -> Intent:
    return Intent(*a, **k)


# ---- INTENT_REGISTRY: every route / tab / filter / modal the assistant can reach -----------------------------------
INTENT_REGISTRY: list[Intent] = [
    # 1. Dashboard & global tools
    _I("dashboard", "Dashboard", "house", "/dashboard", "", "view", [("dashboard",), ("kpi",), ("main", "page")], "The Dashboard shows KPIs, quick actions, clinical safety, follow-ups, today's patients and revenue.", "dash"),
    _I("today_queue", "Today's Patients queue", "users", "/dashboard", "appointments.read", "view",
       [("today", "patient"), ("patient", "queue"), ("queue",), ("today", "queue"), ("lobby",), ("in", "clinic")], "Today's Patients lists every visit today with All / In Clinic / Pending / Completed filters.", "dash",
       dynamic="queue"),
    _I("walkin", "Check in a walk-in", "door-open", "/appointments/new", "appointments.write", "create",
       [("walk", "in"), ("walkin",), ("check", "in"), ("checkin",)], "Opens a new appointment for today with status In Lobby.", "dash",
       params={"date": "@today", "status": "In Lobby", "reason": "Walk-in"}, patient_param="patient_code"),
    _I("docs_today", "Physicians available today", "stethoscope", "/dashboard", "appointments.read", "action",
       [("physician", "available"), ("physician", "duty"), ("physician", "today"), ("who", "duty"), ("on", "duty"), ("physician", "on")], "Shows who is on duty today with the weekly shift table.", "dash",
       params={"docs": "1"}),
    _I("followups", "Front-desk follow-ups", "phone-call", "/dashboard", "appointments.read", "view",
       [("follow", "up"), ("followup",), ("noshow", "follow"), ("front", "desk")], "Follow-Ups lists no-shows from the last days that need a call or a reschedule.", "dash",
       params={"focus": "followups"}),
    _I("customize", "Customize dashboard layout", "layout-dashboard", "/dashboard", "", "action",
       [("customize",), ("layout",), ("rearrange",), ("dashboard", "edit"), ("customize", "dashboard"), ("dashboard", "layout"), ("edit", "dashboard"), ("customize", "layout")], "Turns on layout edit mode (drag, resize, hide, undo / redo, Save or Cancel).", "dash", params={"edit": "1"}),
    # 2. Patients
    _I("patients", "Patients directory", "user", "/patients", "patients.read", "view", [("patient",), ("directory",)], "Patients lists, adds and edits patient records.", "care"),
    _I("patient_new", "Add new patient", "user-plus", "/patients/new", "patients.write", "create", _cv(("patient",)) + [("new", "patient")], "Opens the Add New Patient form.", "care"),
    _I("patient_open", "Open patient profile", "id-card", "/patients", "patients.read", "action",
       [("patient", "profile"), ("patient", "chart"), ("patient", "record"), ("patient", "drawer"), ("patient", "context"), ("profile",), ("chart",)],
       "Pins the patient in the Patient Context Drawer.", "care", do="patient", dynamic="patient_q"),
    _I("statement", "Statement of account (PDF)", "file-down", "/patients", "patients.read", "action",
       [("statement",), ("statement", "account"), ("soa",), ("account", "statement")], "Downloads the patient's statement of account as a PDF.", "care", do="pdf_statement", dynamic="patient_q"),
    # 3. Appointments
    _I("appointments", "Appointments", "calendar-days", "/appointments", "appointments.read", "view", [("appointment",), ("appointment", "list")], "Appointments lists every visit; filter by status, physician or date.", "care"),
    _I("appt_calendar", "Appointments calendar", "calendar", "/appointments", "appointments.read", "view",
       [("appointment", "calendar"), ("calendar",), ("calendar", "view"), ("week", "calendar")], "Switches Appointments to the Day / Week / Month calendar.", "care", dynamic="calendar"),
    _I("appt_new", "Schedule an appointment", "calendar-plus", "/appointments/new", "appointments.write", "create",
       _cv(("appointment",), ("add", "new", "create", "schedule", "book", "make", "start")), "Opens the New Appointment form (patient, physician and date are pre-filled when mentioned).", "care",
       patient_param="patient_code", physician_param="physician_code", dynamic="appt_date"),
    _I("appt_today", "Today's appointments", "calendar-check", "/appointments", "appointments.read", "view",
       [("appointment", "today"), ("today", "appointment"), ("today", "schedule")], "Appointments with the Today filter on.", "care", params={"today": "1"}),
    _I("appt_noshow", "No-show appointments", "user-x", "/appointments", "appointments.read", "view",
       [("noshow",), ("no", "show"), ("missed", "appointment"), ("missed",)], "Appointments marked No Show.", "care", params={"filter": "No Show"}),
    # 4. Consultations
    _I("consultations", "Consultations", "notebook-pen", "/consultations", "consultations.read", "view", [("consultation",), ("soap", "note")], "Consultations holds the SOAP notes for each visit.", "care"),
    _I("consult_new", "New consultation (SOAP note)", "notebook-pen", "/consultations/new", "consultations.write", "create",
       _cv(("consultation",), ("add", "new", "create", "start", "write", "make")) + [("new", "soap"), ("write", "soap"), ("add", "soap")], "Opens the New Consultation form.", "care", patient_param="patient_code", physician_param="physician_code"),
    _I("eprescription", "E-prescription (PDF)", "file-down", "/consultations", "consultations.read", "action",
       [("e", "prescription"), ("eprescription",), ("prescription", "pdf"), ("prescription", "download"), ("download", "prescription"), ("print", "prescription")],
       "Downloads the e-prescription PDF of a consultation.", "care", do="pdf_rx", dynamic="patient_q"),
    # 5. Vitals
    _I("vitals", "Vitals log", "activity", "/vitals", "vitals.read", "view", [("vitals",), ("vitals", "log")], "Vitals records BP, pulse, temperature, SpO2 and weight; critical readings show in red.", "care"),
    _I("vitals_new", "Record new vitals", "activity", "/vitals/new", "vitals.write", "create",
       _cv(("vitals",), ("add", "new", "create", "record", "log", "take", "enter")), "Opens the Record Vitals form.", "care", patient_param="patient_code"),
    _I("vitals_critical", "Critical / abnormal vitals", "heart-pulse", "/vitals", "vitals.read", "view",
       [("critical", "vitals"), ("abnormal", "vitals"), ("critical", "reading"), ("high", "fever"), ("critical", "spo2"), ("critical", "vitals")], "Vitals filtered to critical readings.", "care", dynamic="vitals_flag"),
    # 6. Allergies
    _I("allergies", "Allergies directory", "triangle-alert", "/allergies", "allergies.read", "view", [("allergy",)], "Allergies lists known patient allergies; an alert icon shows on that patient everywhere.", "care"),
    _I("allergy_new", "Record new allergy", "triangle-alert", "/allergies/new", "allergies.write", "create",
       _cv(("allergy",), ("add", "new", "create", "record", "log", "register")), "Opens the Add Allergy form.", "care", patient_param="patient_code"),
    _I("allergy_severe", "Severe / life-threatening allergies", "shield-alert", "/allergies", "allergies.read", "view",
       [("severe", "allergy"), ("life", "threatening"), ("lifethreatening",), ("critical", "allergy")], "Allergies filtered to Severe and Life-threatening.", "care", params={"filter": "Severe,Life-threatening"}),
    # 7. Billing
    _I("charges", "Charges & Invoices", "receipt", "/charges", "charges.read", "view", [("charge",), ("invoice",)], "Charges are the invoice lines for a patient; Payments settle them.", "bill"),
    _I("charge_new", "Create a charge / bill a patient", "receipt", "/charges/new", "charges.write", "create",
       _cv(("charge",), ("add", "new", "create", "make")) + [("bill", "patient"), ("create", "invoice"), ("new", "invoice"), ("add", "invoice"), ("bill",)], "Opens the Add Charge form.", "bill", patient_param="patient_code"),
    _I("payments", "Payments", "credit-card", "/payments", "payments.read", "view", [("payment",), ("payment", "list"), ("payment", "log")], "Payments records what patients paid.", "bill"),
    _I("payment_new", "Record a payment", "credit-card", "/payments/new", "payments.write", "create",
       _cv(("payment",), ("add", "new", "create", "record", "make", "receive")) + [("collect", "payment"), ("take", "payment"), ("receive", "payment")], "Opens Record Payment (patient and balance due are pre-filled).", "bill",
       patient_param="patient_code", dynamic="pay_amount"),
    _I("receipt", "Payment receipt (PDF)", "file-down", "/payments", "payments.read", "action",
       [("receipt",), ("payment", "receipt")], "Downloads the receipt PDF of a Paid payment.", "bill", do="pdf_receipt", dynamic="patient_q"),
    _I("services", "Service Catalog", "tag", "/services", "services.read", "view", [("service",), ("catalog",), ("price", "list"), ("price",), ("prices",)], "Service Catalog is the clinic's price list used for charges.", "bill"),
    _I("service_new", "Add billable service", "tag", "/services/new", "services.write", "create", _cv(("service",), ("add", "new", "create", "register")), "Opens the Add Service form.", "bill"),
    _I("insurance_plans", "Insurance Plans", "shield-plus", "/insurance", "insurance_plans.read", "view",
       [("insurance",), ("hmo",), ("insurance", "plan"), ("philhealth",)], "Insurance Plans lists the HMOs/insurers the clinic accepts, with coverage % and co-pay.", "bill"),
    _I("claims", "Insurance Claims", "file-check", "/claims", "insurance_claims.read", "view",
       [("claim",), ("claims",), ("insurance", "claim")], "Insurance Claims tracks bills sent to insurers from Draft to Paid; Paid claims post an HMO payment.", "bill"),
    _I("claim_new", "File an insurance claim", "file-check", "/claims/new", "insurance_claims.write", "create",
       _cv(("claim",), ("add", "new", "create", "file", "submit")), "Opens New Claim (insurer and amounts fill in from the patient's coverage and the visit's charges).", "bill",
       patient_param="patient_code"),
    # 8. Pharmacy & inventory
    _I("orders", "Medication Orders", "package", "/medication-orders", "medication_orders.read", "view", [("medication", "order"), ("order",), ("medication",), ("prescription",)], "Medication Orders are per patient and sent to a pharmacy; dispensing deducts inventory.", "pharm"),
    _I("order_new", "New medication order", "pill", "/medication-orders/new", "medication_orders.write", "create",
       _cv(("medication",), ("add", "new", "create", "prescribe", "make", "place")) + [("new", "order"), ("create", "order"), ("place", "order"), ("prescribe",)], "Opens New Order; the allergy check runs as you pick the medication.", "pharm",
       patient_param="patient_code", physician_param="physician_code"),
    _I("orders_pending", "Pending medication orders", "clock", "/medication-orders", "medication_orders.read", "view",
       [("pending", "order"), ("pending", "medication"), ("order", "pending"), ("pending", "medication", "order")], "Medication Orders filtered to Pending.", "pharm", params={"filter": "Pending"}),
    _I("inventory", "Inventory", "boxes", "/inventory", "inventory.read", "view", [("inventory",), ("stock",), ("pharmacy", "stock")], "Inventory tracks medicines and supplies; out-of-stock and low-stock items come first.", "pharm"),
    _I("inventory_low", "Low / out-of-stock items", "package-x", "/inventory", "inventory.read", "view",
       [("low", "stock"), ("out", "stock"), ("low", "inventory"), ("reorder",), ("shortage",), ("running", "low"), ("stock", "alert")], "Inventory filtered to Low Stock and Out of Stock.", "pharm", params={"filter": "Low Stock,Out of Stock"}),
    _I("restock", "Request / receive stock", "package-plus", "/inventory", "inventory.write", "action",
       [("restock",), ("receive", "stock"), ("request", "stock"), ("stock", "delivery"), ("receive", "delivery")], "Opens the Receive Stock dialog (request a delivery or record one that arrived).", "pharm", do="restock"),
    _I("supply_log", "Supply Log (restock history)", "package-check", "/restock-log", "restock_log.read", "view",
       [("supply", "log"), ("restock", "log"), ("restock", "history"), ("supply", "history"), ("delivery", "log")], "Supply Log lists every stock request and delivery.", "pharm", dynamic="supply_status"),
    _I("dispensing", "Dispensing Log", "clipboard-list", "/dispensing-log", "medication_orders.read", "view",
       [("dispensing",), ("dispense",), ("dispensing", "log"), ("medication", "audit")], "Dispensing Log is the audit trail of medication orders.", "pharm"),
    # 9. Physicians, pharmacies, suppliers
    _I("physicians", "Physicians directory", "stethoscope", "/physicians", "physicians.read", "view", [("physician",), ("physician", "directory")], "Physicians manages doctors, availability days and hours.", "admin"),
    _I("phys_schedule", "Physicians schedule (calendar)", "calendar-range", "/physicians", "physicians.read", "view",
       [("physician", "schedule"), ("physician", "calendar"), ("schedule", "grid"), ("physician", "shift"), ("physician", "roster")], "Physicians in Calendar mode (shift blocks per day).", "admin", params={"view": "calendar", "mode": "Week"}, dynamic="calendar"),
    _I("physician_new", "Add new physician", "user-plus", "/physicians/new", "physicians.write", "create", _cv(("physician",), ("add", "new", "create", "register", "enroll")), "Opens the Register Physician form.", "admin"),
    _I("pharmacies", "Pharmacies directory", "briefcase-medical", "/pharmacies", "pharmacies.read", "view", [("pharmacy",), ("pharmacy", "directory")], "Pharmacies are where medication orders are sent.", "pharm"),
    _I("suppliers", "Suppliers directory", "truck", "/suppliers", "suppliers.read", "view", [("supplier",), ("vendor",)], "Suppliers provide stock; they share the Pharmacies & Suppliers directory.", "pharm"),
    # 10. Audit & account
    _I("audit", "System audit log", "scroll-text", "/audit-log", "audit_entries.read", "view", [("audit",), ("audit", "log"), ("activity", "log"), ("history", "log")], "The Audit Log records every create, update, delete, download and sign-in.", "admin", dynamic="audit_action"),
    _I("password", "Change password", "key-round", "", "", "action", [("change", "password"), ("password",), ("reset", "password"), ("new", "password")], "Opens the Change Password dialog.", "acct", do="password"),
    _I("theme", "Toggle light / dark theme", "moon", "", "", "action", [("dark", "mode"), ("light", "mode"), ("theme",), ("dark", "theme"), ("dark",), ("light", "theme")], "Switches between light and dark mode.", "acct", do="theme", dynamic="theme"),
    _I("logout", "Sign out", "log-out", "", "", "action", [("logout",), ("log", "out"), ("sign", "out")], "Signs you out of CardiCue.", "acct", do="logout_confirm"),
]
INTENT_BY_KEY = {i.key: i for i in INTENT_REGISTRY}

# ambiguous short words -> clarifying choices [(label, href, perm)]
DISAMBIGUATE = {
    "mi": ("'MI' could mean two things in CardiCue:", [
        ("Myocardial infarction (clinical records)", "/consultations?q=myocardial", "consultations.read"),
        ("Medication Inventory (stock)", "/inventory", "inventory.read")]),
}

GROUP_FALLBACK = {"care": ["patients", "appointments", "vitals"], "bill": ["services", "charges", "payments"],
                  "pharm": ["orders", "inventory", "dispensing"], "admin": ["physicians", "dashboard"], "dash": ["dashboard"], "acct": ["dashboard"]}


import contextvars
ACTOR: contextvars.ContextVar = contextvars.ContextVar("assistant_actor", default="")  # signed-in username, set by the chat before answering (row-level audit rule)

# --------------------------------------------------------------------------------------------- RBAC

PERM_FALLBACK = {  # read permissions that no role lists explicitly -> any of these also grants it
    "physicians.read": ("appointments.read",),
    "pharmacies.read": ("medication_orders.read", "medication_orders.write"),
    "suppliers.read": ("inventory.read",),
    "restock_log.read": ("inventory.read",),
}


def allowed(role: str, perm: str) -> bool:
    """True when `role` may use `perm`; '' means any signed-in user."""
    if not perm:
        return True
    if has_permission(role, perm):
        return True
    return any(has_permission(role, p) for p in PERM_FALLBACK.get(perm, ()))


def _need(perm: str) -> str:
    return perm.replace("_", " ").replace(".", " ")


def denied_reply(role: str, what: str, perm: str, group: str = "") -> Reply:
    """Explain a refusal and offer safe alternatives the role can open."""
    keys = GROUP_FALLBACK.get(group, ["dashboard"]) + ["dashboard"]
    alts, seen = [], set()
    for k in keys:
        it = INTENT_BY_KEY.get(k)
        if it and it.key not in seen and it.route and allowed(role, it.perm):
            seen.add(it.key)
            alts.append(act(f"Open {it.label}", it.route, it.icon))
        if len(alts) >= 3:
            break
    txt = (f"Sorry, your role ({role or 'unknown'}) doesn't have permission to {what}. "
           f"That needs '{perm}'. If you need it, ask an administrator to change your role.")
    if alts:
        txt += "\nHere is what you can open instead:"
    return Reply(txt, alts, badge=f"Role: {role}", denied=True, topic="denied")


# --------------------------------------------------------------------------------------------- resolution helpers

def _fmt_date_pretty(d: date) -> str:
    return d.strftime("%b %d, %Y")


def resolve_day(text: str, toks: list[str]):
    """-> (date, label) for today / yesterday / tomorrow / N days ago / weekdays / ISO dates, or None."""
    t, today = text.lower(), date.today()
    m = re.search(r"\b(\d{4})-(\d{2})-(\d{2})\b", t)
    if m:
        try:
            d = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            return d, d.isoformat()
        except ValueError:
            pass
    if "day before yesterday" in t:
        return today - timedelta(days=2), "the day before yesterday"
    m = re.search(r"\b(\d{1,3}) days? ago\b", t)
    if m:
        return today - timedelta(days=int(m.group(1))), f"{m.group(1)} day(s) ago"
    if "yesterday" in toks:
        return today - timedelta(days=1), "yesterday"
    if "tomorrow" in toks:
        return today + timedelta(days=1), "tomorrow"
    if "today" in toks or "tonight" in toks:
        return today, "today"
    days = {"monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3, "friday": 4, "saturday": 5, "sunday": 6}
    for name, idx in days.items():
        if re.search(rf"\blast\s+{name}\b", t):
            diff = (today.weekday() - idx) % 7 or 7
            return today - timedelta(days=diff), f"last {name.capitalize()}"
        if re.search(rf"\b(next|this|on)?\s*{name}\b", t) and name in t:
            diff = (idx - today.weekday()) % 7
            return today + timedelta(days=diff), "today" if diff == 0 else name.capitalize()
    return None


def resolve_period(text: str, toks: list[str]):
    """-> (start, end, label, explicit)."""
    t, today = text.lower(), date.today()
    if "last month" in t:
        end = today.replace(day=1) - timedelta(days=1)
        return end.replace(day=1), end, "last month", True
    if "this month" in t:
        first = today.replace(day=1)
        nxt = (first + timedelta(days=32)).replace(day=1)
        return first, nxt - timedelta(days=1), "this month", True
    if "last week" in t:
        s = today - timedelta(days=today.weekday() + 7)
        return s, s + timedelta(days=6), "last week", True
    if "this week" in t:
        s = today - timedelta(days=today.weekday())
        return s, s + timedelta(days=6), "this week", True
    d = resolve_day(text, toks)
    if d:
        return d[0], d[0], d[1], True
    return today, today, "today", False


def find_patient(s, text: str):
    """Patient mentioned in `text` by code (P001, p1) or by name -> (code, display name) or None."""
    from sqlmodel import select
    from .models import Patient
    m = re.search(r"\bp\s?-?(\d{1,6})\b", text.lower())
    if m:
        for c in ("P" + m.group(1).zfill(3), "P" + m.group(1)):
            p = s.exec(select(Patient).where(Patient.code == c)).first()
            if p:
                return p.code, f"{p.first_name} {p.last_name}".strip()
        return "?" + m.group(0).upper().replace(" ", ""), ""
    words = set(raw_words(text))
    best = None
    for p in s.exec(select(Patient)).all():
        first, last = p.first_name.lower().split(), p.last_name.lower().split()
        f_hit = any(w in words for w in first if len(w) > 2)
        l_hit = any(w in words for w in last if len(w) > 2)
        if f_hit and l_hit:
            return p.code, f"{p.first_name} {p.last_name}".strip()
        if l_hit and len(p.last_name) > 3 and best is None:
            best = (p.code, f"{p.first_name} {p.last_name}".strip())
    return best


def find_physician(s, text: str):
    from sqlmodel import select
    from .models import Physician
    m = re.search(r"\bdr\s?-?(\d{1,6})\b", text.lower())
    words = set(raw_words(text)) - {"dr"}
    for p in s.exec(select(Physician)).all():
        if m and p.code in ("DR" + m.group(1).zfill(3), "DR" + m.group(1)):
            return p.code, f"Dr. {p.first_name} {p.last_name}".strip()
        if p.last_name.lower() in words and len(p.last_name) > 2 or (p.first_name.lower() in words and len(p.first_name) > 3 and "dr" in raw_words(text)):
            return p.code, f"Dr. {p.first_name} {p.last_name}".strip()
    return None


def _q(v: str) -> str:
    return quote(str(v), safe=",")


def build_href(route: str, params: dict) -> str:
    clean = {k: v for k, v in params.items() if v not in ("", None)}
    if not clean:
        return route
    return route + "?" + "&".join(f"{k}={_q(v)}" for k, v in clean.items())


# --------------------------------------------------------------------------------------------- intent matching

def score_intents(toks: list[str]) -> list[tuple[int, Intent]]:
    ts = set(toks)
    out = []
    for i, it in enumerate(INTENT_REGISTRY):
        best = 0
        for pat in it.patterns:
            if set(pat) <= ts:
                best = max(best, len(pat) * 2 + (1 if it.kind == "create" else 0))
        if best:
            out.append((best * 100 - i, it))
    out.sort(key=lambda x: -x[0])
    return out


def _dyn_params(it: Intent, toks: list[str], text: str, ctx: dict) -> dict:
    """Extra query params derived from the wording (status, calendar mode, date, ...)."""
    ts, p = set(toks), {}
    d = it.dynamic
    if d == "queue":
        p["today_filter"] = ("Pending" if "pending" in ts else "Completed" if ts & {"completed", "complete", "done", "seen"} else
                             "In Clinic" if ({"clinic", "lobby", "waiting", "exam"} & ts) else "All")
        p["focus"] = "today"
    elif d == "calendar":
        mode = "Day" if "day" in ts else "Month" if "month" in ts else "Week"
        p.update({"view": "calendar", "mode": mode})
    elif d == "appt_date":
        dd = resolve_day(text, toks)
        if dd:
            p["date"] = dd[0].isoformat()
    elif d == "vitals_flag":
        p["filter"] = ("Critical BP" if {"bp", "pressure", "blood"} & set(raw_words(text)) else "Critical SpO2" if ({"spo2", "oxygen", "saturation"} & set(raw_words(text)))
                       else "High Fever" if ({"fever", "temperature", "temp"} & set(raw_words(text))) else "Critical BP,Critical SpO2,High Fever")
    elif d == "supply_status":
        st = "Pending Delivery" if ({"pending", "incoming", "awaiting", "delivery"} & ts) else "Received" if "received" in ts else "Cancelled" if ({"cancelled", "canceled", "cancel"} & ts) else ""
        if st:
            p["filter"] = st
    elif d == "audit_action":
        for stem, a in (("creat", "CREATE"), ("updat", "UPDATE"), ("edit", "UPDATE"), ("delet", "DELETE"), ("remov", "DELETE"), ("login", "LOGIN"), ("sign", "LOGIN"),
                        ("logout", "LOGOUT"), ("download", "DOWNLOAD")):
            if any(w.startswith(stem) for w in raw_words(text)) and not ({"change", "password"} <= ts):
                p["filter"] = a
                break
    elif d == "pay_amount":
        pc = ctx.get("patient")
        if pc and ctx.get("balance"):
            p["amount"] = str(ctx["balance"])
    return p


# --------------------------------------------------------------------------------------------- live queries

def _money(v) -> str:
    return fmt_money(Decimal(str(v or 0)))


def _day_range_rows(model_date_col, rows, start: date, end: date):
    return [r for r in rows if start.isoformat() <= str(getattr(r, "date"))[:10] <= end.isoformat()]


def pt_line(p) -> str:
    """Patient identity as shown to staff: name, date of birth, contact number (never just the patient number)."""
    phone = fmt_phone(p.phone) if getattr(p, "phone", "") else "no contact number on file"
    nm = full_name(p.first_name, getattr(p, "middle_name", ""), p.last_name) or "(name removed)"
    dob = fmt_date(p.dob) if getattr(p, "dob", None) else "DOB not on file"
    return f"{nm} · DOB {dob} · {phone}" if getattr(p, "dob", None) else f"{nm} · {dob} · {phone}"


def pt_name(p) -> str:
    return full_name(p.first_name, getattr(p, "middle_name", ""), p.last_name) or "(name removed)"


SEEN = ("Seen", "Completed", "Auto-Completed")
STATUS_WORDS: dict[str, tuple] = {  # canonical token -> appointment statuses it means
    "seen": SEEN, "served": SEEN, "treated": SEEN, "attended": SEEN, "finished": SEEN, "done": SEEN, "complete": ("Completed", "Auto-Completed"),
    "completed": ("Completed", "Auto-Completed"), "noshow": ("No Show",), "missed": ("No Show",), "cancelled": ("Cancelled",), "canceled": ("Cancelled",),
    "cancel": ("Cancelled",), "pending": ("Pending Arrival",), "expected": ("Pending Arrival",), "lobby": ("In Lobby",), "waiting": ("In Lobby",),
    "arrived": ("In Lobby",), "checked": ("In Lobby",), "exam": ("In Room",), "room": ("In Room",),
}


class Live:
    """Read-only queries. Each returns Reply or None; `role` has already been checked for the module."""

    def __init__(self, s, role: str, toks: list[str], text: str, patient: str, patient_name: str):
        self.s, self.role, self.toks, self.text = s, role, toks, text
        self.ts = set(toks)
        self.rw = set(raw_words(text))
        self.patient, self.pname = patient, patient_name
        self._pm: dict | None = None

    # -- helpers
    @property
    def pm(self) -> dict:
        """code -> Patient (one query per message)."""
        if self._pm is None:
            from sqlmodel import select
            from .models import Patient
            self._pm = {p.code: p for p in self.s.exec(select(Patient)).all()}
        return self._pm

    def who(self, code: str) -> str:
        p = self.pm.get(code)
        return pt_line(p) if p else f"Unknown patient ({code})"

    def _deny(self, what: str, perm: str, group: str = "") -> Reply:
        return denied_reply(self.role, what, perm, group)

    def _has(self, *words) -> bool:
        return any(w in self.ts or w in self.rw for w in words)

    def _badge(self) -> str:
        p = self.pm.get(self.patient) if self.patient else None
        return f"Patient: {pt_name(p)}" if p else f"Live data · {self.role}"

    def _live(self, extra: str = "") -> str:
        return f"Live data · {datetime.now().strftime('%I:%M %p').lstrip('0')}" + (f" · {extra}" if extra else "")

    # -- patients
    def patients_count(self):
        if not allowed(self.role, "patients.read"):
            return self._deny("view patient records", "patients.read", "care")
        n = len(self.pm)
        return Reply(f"There are {n} active patient record(s).", [act("Open Patients", "/patients", "user")], badge=self._live(), topic="patients_count")

    def patient_summary(self, focus: str = ""):
        from sqlmodel import select
        from .lookups import active_allergies, patient_balance
        from .models import Appointment, MedicationOrder, Patient, Vitals
        from .utils import age_from_dob
        if not allowed(self.role, "patients.read"):
            return self._deny("view patient records", "patients.read", "care")
        p = self.pm.get(self.patient)
        if not p:
            return Reply(f"I couldn't find patient {self.patient}.", [act("Open Patients", "/patients", "user")], topic="patient")
        lines = [f"{pt_line(p)} · {age_from_dob(p.dob)} y, {p.gender}"]
        acts = [act("Open profile", "/patients?q=" + p.code, "id-card", do="patient", arg=p.code)]
        want = lambda *w: (not focus) or focus in w  # noqa: E731
        if focus == "contact":
            lines = [pt_line(p), f"Address: {p.address or 'not on file'}", f"Email: {p.email or 'not on file'}"]
        if want("balance", "summary"):
            if allowed(self.role, "charges.read") or allowed(self.role, "payments.read"):
                bal = patient_balance(self.s, p.code)
                lines.append(f"Outstanding balance: {_money(bal) if bal > 0 else 'none (fully paid)'}")
                if bal > 0 and allowed(self.role, "payments.write"):
                    acts.append(act("Record payment", build_href("/payments/new", {"patient_code": p.code, "amount": str(bal)}), "credit-card"))
                if allowed(self.role, "charges.read"):
                    acts.append(act("View charges", "/charges?q=" + p.code, "receipt"))
            elif focus == "balance":
                return self._deny("see patient balances", "charges.read", "care")
        if want("allergy", "summary"):
            if allowed(self.role, "allergies.read"):
                als = active_allergies(self.s, p.code)
                lines.append("Active allergies: " + (", ".join(f"{a.allergen} ({a.severity})" for a in als) if als else "none recorded"))
                acts.append(act("View allergies", "/allergies?q=" + p.code, "triangle-alert"))
            elif focus == "allergy":
                return self._deny("see allergies", "allergies.read", "care")
        if want("vitals", "summary"):
            if allowed(self.role, "vitals.read"):
                from .states.clinical import _vitals_flag
                v = self.s.exec(select(Vitals).where(Vitals.patient_code == p.code).order_by(Vitals.date.desc(), Vitals.id.desc())).first()
                if v:
                    bits = []
                    if v.systolic and v.diastolic:
                        bits.append(f"BP {v.systolic}/{v.diastolic}")
                    if v.pulse:
                        bits.append(f"HR {v.pulse}")
                    if v.spo2:
                        bits.append(f"SpO2 {v.spo2}%")
                    if v.temperature is not None:
                        bits.append(f"{v.temperature} C")
                    flag = _vitals_flag(v.model_dump())
                    lines.append(f"Latest vitals ({fmt_date(v.date)}): {' · '.join(bits) or 'no values'} - flag: {flag}")
                else:
                    lines.append("Latest vitals: none recorded")
                acts.append(act("View vitals", "/vitals?q=" + p.code, "activity"))
            elif focus == "vitals":
                return self._deny("see vitals", "vitals.read", "care")
        if focus == "appointment" and allowed(self.role, "appointments.read"):
            rows = sorted(self.s.exec(select(Appointment).where(Appointment.patient_code == p.code)).all(), key=lambda a: (str(a.date), a.time), reverse=True)[:5]
            lines.append("Latest appointments: " + ("; ".join(f"{fmt_date(a.date)} {fmt_time(a.time)} ({a.status})" for a in rows) if rows else "none"))
            acts.append(act("View appointments", "/appointments?q=" + p.code, "calendar-days"))
            if allowed(self.role, "appointments.write"):
                acts.append(act("Schedule appointment", build_href("/appointments/new", {"patient_code": p.code}), "calendar-plus"))
        if focus == "consultation":
            if not allowed(self.role, "consultations.read"):
                return self._deny("see consultation history", "consultations.read", "care")
            from .models import Consultation
            rows = sorted(self.s.exec(select(Consultation).where(Consultation.patient_code == p.code)).all(), key=lambda c: str(c.date), reverse=True)[:5]
            lines.append("Consultation history: " + ("; ".join(f"{fmt_date(c.date)} - {c.diagnosis[:50]}" for c in rows) if rows else "none"))
            acts.append(act("View consultations", "/consultations?q=" + p.code, "notebook-pen"))
        if focus == "orders":
            if not allowed(self.role, "medication_orders.read"):
                return self._deny("see medication orders", "medication_orders.read", "pharm")
            rows = sorted(self.s.exec(select(MedicationOrder).where(MedicationOrder.patient_code == p.code)).all(), key=lambda o: str(o.date), reverse=True)[:6]
            lines.append("Medication orders: " + ("; ".join(f"{o.medication} {o.dosage} ({o.status}, {fmt_date(o.date)})" for o in rows) if rows else "none"))
            acts.append(act("View medication orders", "/medication-orders?q=" + p.code, "package"))
        return Reply("\n".join(lines), acts[:5], badge=self._live(pt_name(p)), topic="patient:" + (focus or "summary"), patient=p.code)

    # -- appointments
    def appointments(self):
        from sqlmodel import select
        from .lookups import physician_name
        from .models import Appointment, Physician
        if not allowed(self.role, "appointments.read"):
            return self._deny("view appointments", "appointments.read", "care")
        start, end, label, explicit = resolve_period(self.text, self.toks)
        phys = {p.code: physician_name(p) for p in self.s.exec(select(Physician)).all()}
        pc = self.patient
        pd = find_physician(self.s, self.text)
        statuses: tuple = ()
        status_word = ""
        for w in self.toks:
            if w in STATUS_WORDS and not (w == "pending" and "order" in self.ts):
                statuses, status_word = STATUS_WORDS[w], w
                break
        if "lobby" in self.rw or "waiting" in self.rw:
            explicit = explicit or True
        acts = [act("Open Appointments", build_href("/appointments", {"today": "1"} if label == "today" else {"start": start.isoformat(), "end": end.isoformat()}), "calendar-days")]
        if allowed(self.role, "appointments.write"):
            acts.append(act("Schedule appointment", build_href("/appointments/new", {"patient_code": pc} if pc else {}), "calendar-plus"))
        if self._has("upcoming", "next", "coming") and not explicit:
            now = datetime.now().strftime("%H:%M")
            rows = [a for a in self.s.exec(select(Appointment).where(Appointment.date >= date.today())).all()
                    if (str(a.date)[:10] > today_str() or a.time >= now) and a.status in ("Pending Arrival", "In Lobby")
                    and (not pc or a.patient_code == pc) and (not pd or a.physician_code == pd[0])]
            rows.sort(key=lambda a: (str(a.date), a.time))
            rows = rows[:6]
            body = "\n".join(f"- {fmt_date(a.date)} {fmt_time(a.time)} · {self.who(a.patient_code)} · {phys.get(a.physician_code, '')} ({a.status})" for a in rows)
            return Reply(f"Next upcoming appointments:\n{body}" if rows else "No upcoming appointments.", acts, badge=self._live(), topic="appt_upcoming", patient=pc)
        if pc and not explicit and not statuses:
            rows = sorted(self.s.exec(select(Appointment).where(Appointment.patient_code == pc)).all(), key=lambda a: (str(a.date), a.time), reverse=True)[:8]
            when = "latest"
        else:
            rows = self.s.exec(select(Appointment).where(Appointment.date >= start, Appointment.date <= end)).all()
            rows = sorted(rows, key=lambda a: (str(a.date), a.time))
            when = f"{label} ({start.isoformat()})" if start == end else f"{label} ({start.isoformat()} to {end.isoformat()})"
            if pc:
                rows = [a for a in rows if a.patient_code == pc]
        if pd:
            rows = [a for a in rows if a.physician_code == pd[0]]
        by: dict[str, int] = {}
        for a in rows:
            by[a.status] = by.get(a.status, 0) + 1
        if statuses:
            rows = [a for a in rows if a.status in statuses]
        subj = (f" for {pt_name(self.pm[pc])}" if pc and pc in self.pm else "") + (f" with {pd[1]}" if pd else "")
        ident = (self.who(pc) + "\n") if pc and pc in self.pm else ""
        if not rows:
            what = {"seen": "seen", "served": "seen", "treated": "seen", "attended": "seen", "finished": "seen", "done": "seen"}.get(status_word, status_word)
            if statuses:
                return Reply(ident + (f"No patients were {what or 'found'}{subj} {when}." if what in ("seen", "waiting", "arrived") else f"No {what or ''} appointments{subj} {when}.".replace("  ", " ")), acts, badge=self._live(), topic="appt_count", patient=pc)
            verb = "are scheduled" if end >= date.today() else "were scheduled"
            if pc and when == "latest":
                return Reply(ident + "No appointments on record yet.", acts, badge=self._live(), topic="appt_count", patient=pc)
            return Reply(ident + f"No appointments {verb}{subj} {when}.", acts, badge=self._live(), topic="appt_count", patient=pc)
        pts = {a.patient_code for a in rows}
        if statuses:
            noun = {"seen": "seen", "served": "seen", "treated": "seen", "attended": "seen", "finished": "seen", "done": "seen", "lobby": "in the lobby", "waiting": "waiting in the lobby",
                    "arrived": "in the lobby", "checked": "checked in"}.get(status_word, "with status " + "/".join(statuses))
            head = f"{len(pts)} patient(s) {noun}{subj} {when}"
            if status_word in ("completed", "complete"):
                head = f"{len(pts)} patient(s) with completed visits{subj} {when}"
            if status_word in ("noshow", "missed"):
                head = f"{len(pts)} patient(s) marked No Show{subj} {when}"
        else:
            head = f"{len(rows)} appointment(s){subj} {when}"
            if len(by) > 1 or self._has("status", "breakdown", "many", "count", "how"):
                head += ": " + ", ".join(f"{n} {st}" for st, n in sorted(by.items(), key=lambda x: -x[1]))
        body = "\n".join(f"- {fmt_time(a.time)} · {self.who(a.patient_code)} · {a.status}" for a in rows[:8])
        more = f"\n… and {len(rows) - 8} more (open Appointments for the full list)." if len(rows) > 8 else ""
        return Reply(f"{ident}{head}\n{body}{more}", acts, badge=self._live(), topic="appt_count", patient=pc if len(pts) == 1 else "")

    def noshows(self):
        from sqlmodel import select
        from .models import Appointment
        if not allowed(self.role, "appointments.read"):
            return self._deny("view follow-ups", "appointments.read", "care")
        since = date.today() - timedelta(days=14)
        rows = sorted(self.s.exec(select(Appointment).where(Appointment.status == "No Show", Appointment.date >= since)).all(), key=lambda a: str(a.date), reverse=True)
        body = "\n".join(f"- {fmt_date(a.date)} {fmt_time(a.time)} · {self.who(a.patient_code)}" for a in rows[:8])
        txt = f"Active 14-day no-show follow-ups: {len(rows)}." + (f"\n{body}" if body else "")
        acts = [act("Front-desk follow-ups", "/dashboard?focus=followups", "phone-call"), act("No-show appointments", "/appointments?filter=No%20Show", "user-x")]
        return Reply(txt, acts, badge=self._live(), topic="followups")

    # -- vitals
    def critical_vitals(self):
        from sqlmodel import select
        from .models import Vitals
        from .states.clinical import _vitals_flag
        if not allowed(self.role, "vitals.read"):
            return self._deny("view vitals", "vitals.read", "care")
        since = date.today() - timedelta(days=7)
        out = []
        for v in self.s.exec(select(Vitals).where(Vitals.date >= since).order_by(Vitals.date.desc())).all():
            f = _vitals_flag(v.model_dump())
            if f in ("Critical BP", "Critical SpO2", "High Fever"):
                out.append((v, f))
        acts = [act("Critical vitals", "/vitals?filter=Critical%20BP,Critical%20SpO2,High%20Fever", "heart-pulse")]
        if not out:
            return Reply("No critical vitals in the last 7 days.", acts, badge=self._live(), topic="vitals_crit")
        body = "\n".join(f"- {fmt_date(v.date)} · {self.who(v.patient_code)} · {f}" for v, f in out[:8])
        return Reply(f"{len(out)} critical vitals reading(s) in the last 7 days:\n{body}", acts, badge=self._live(), topic="vitals_crit")

    # -- billing
    def revenue(self):
        from sqlmodel import select
        from .models import Payment
        if not allowed(self.role, "payments.read"):
            return self._deny("view revenue and payments", "payments.read", "bill")
        start, end, label, explicit = resolve_period(self.text, self.toks)
        pays = self.s.exec(select(Payment).where(Payment.status == "Paid")).all()
        if self._has("all", "total", "ever", "overall", "lifetime") and not explicit:
            tot = sum((Decimal(str(p.amount)) for p in pays), Decimal(0))
            txt = f"Collected all-time: {_money(tot)} across {len(pays)} paid payment(s)."
            start = end = date.today()
            label = "today"
        else:
            sel = [p for p in pays if start.isoformat() <= str(p.date)[:10] <= end.isoformat()]
            tot = sum((Decimal(str(p.amount)) for p in sel), Decimal(0))
            when = f"{label} ({start.isoformat()})" if start == end else f"{label} ({start.isoformat()} to {end.isoformat()})"
            txt = f"Revenue collected {when}: {_money(tot)} from {len(sel)} payment(s)."
        acts = [act("Open Payments", build_href("/payments", {"today": "1"} if label == "today" else {"start": start.isoformat(), "end": end.isoformat()}), "credit-card")]
        return Reply(txt, acts, badge=self._live(), topic="revenue")

    def pending_balances(self):
        from .lookups import compute_balances
        if not (allowed(self.role, "charges.read") or allowed(self.role, "payments.read")):
            return self._deny("view balances", "charges.read", "bill")
        bal = compute_balances(self.s)
        owing = {k: v for k, v in bal.items() if v > 0}
        tot = sum(owing.values(), Decimal(0))
        top = sorted(owing.items(), key=lambda kv: -kv[1])[:6]
        body = "\n".join(f"- {self.who(k)} · {_money(v)}" for k, v in top)
        txt = f"Total pending balances: {_money(tot)} across {len(owing)} patient(s)." + (f"\nLargest:\n{body}" if body else "")
        return Reply(txt, [act("Open Charges", "/charges", "receipt"), act("Open Payments", "/payments", "credit-card")], badge=self._live(), topic="balances")

    def unpaid_for_patient(self):
        return self.patient_summary("balance")

    def claims(self):
        from sqlmodel import select
        from .models import InsuranceClaim
        if not allowed(self.role, "insurance_claims.read"):
            return self._deny("view insurance claims", "insurance_claims.read", "bill")
        rows = self.s.exec(select(InsuranceClaim)).all()
        by: dict[str, int] = {}
        for c in rows:
            by[c.status] = by.get(c.status, 0) + 1
        if self.pname == "" and self.patient == "":
            pass
        txt = f"{len(rows)} insurance claim(s)" + (": " + ", ".join(f"{n} {st}" for st, n in sorted(by.items(), key=lambda x: -x[1])) if by else ".")
        acts = [act("Open Insurance Claims", "/claims", "file-check")]
        if allowed(self.role, "insurance_claims.write"):
            acts.append(act("File a claim", "/claims/new", "file-check"))
        return Reply(txt, acts, badge=self._live(), topic="claims")

    # -- pharmacy
    def stock(self):
        from sqlmodel import select
        from .models import InventoryItem
        if not allowed(self.role, "inventory.read"):
            return self._deny("view inventory", "inventory.read", "pharm")
        items = self.s.exec(select(InventoryItem)).all()
        out_ = [i for i in items if i.quantity <= 0]
        low = [i for i in items if 0 < i.quantity <= i.reorder_level]
        acts = [act("Low / out-of-stock items", "/inventory?filter=Low%20Stock,Out%20of%20Stock", "package-x")]
        if allowed(self.role, "inventory.write"):
            acts.append(act("Receive stock", "/inventory", "package-plus", do="restock"))
        if not out_ and not low:
            return Reply("Everything is above its reorder level.", acts, badge=self._live(), topic="stock")
        lines = []
        if self._has("out", "empty", "zero") and not self._has("low"):
            lines.append(f"{len(out_)} item(s) out of stock:\n" + "\n".join(f"- {i.name}" for i in out_[:8]))
        elif self._has("low") and not self._has("out"):
            lines.append(f"{len(low)} item(s) low (at/below reorder level):\n" + "\n".join(f"- {i.name}: {i.quantity} left (reorder at {i.reorder_level})" for i in low[:8]))
        else:
            lines.append(f"{len(out_)} out of stock, {len(low)} low stock.")
            lines += [f"- {i.name}: {i.quantity} left (reorder at {i.reorder_level})" for i in (out_ + low)[:8]]
        return Reply("\n".join(lines), acts, badge=self._live(), topic="stock")

    def pending_orders(self):
        from sqlmodel import select
        from .models import MedicationOrder
        if not allowed(self.role, "medication_orders.read"):
            return self._deny("view medication orders", "medication_orders.read", "pharm")
        rows = self.s.exec(select(MedicationOrder).where(MedicationOrder.status == "Pending")).all()
        body = "\n".join(f"- {o.medication} {o.dosage} · {self.who(o.patient_code)}" for o in rows[:6])
        txt = f"{len(rows)} pending medication order(s)." + (f"\n{body}" if body else "")
        return Reply(txt, [act("Pending orders", "/medication-orders?filter=Pending", "clock")], badge=self._live(), topic="orders_pending")

    def pending_restock(self):
        from sqlmodel import select
        from .models import RestockLog
        if not allowed(self.role, "restock_log.read"):
            return self._deny("view the Supply Log", "restock_log.read", "pharm")
        rows = self.s.exec(select(RestockLog).where(RestockLog.status == "Pending Delivery")).all()
        body = "\n".join(f"- {r.item_name}: {r.quantity} requested ({fmt_date(r.date)})" for r in rows[:8])
        return Reply((f"{len(rows)} pending restock delivery(ies):\n{body}" if rows else "No pending restock deliveries."),
                     [act("Pending deliveries", "/restock-log?filter=Pending%20Delivery", "package-check")], badge=self._live(), topic="restock_pending")

    # -- physicians
    def physicians_today(self):
        from sqlmodel import select
        from .lookups import physician_name
        from .models import Physician
        if not allowed(self.role, "physicians.read"):
            return self._deny("view physician availability", "physicians.read", "admin")
        pd = find_physician(self.s, self.text)
        names = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
        today_n = names[date.today().weekday()]
        docs = [p for p in self.s.exec(select(Physician)).all() if p.status == "Active"]
        if pd:
            p = next((x for x in docs if x.code == pd[0]), None)
            if p:
                return Reply(f"{pd[1]} ({p.specialization}) works {p.available_days.replace(',', ', ')} from {fmt_time(p.start_time)} to {fmt_time(p.end_time)}.",
                             [act("Physicians calendar", "/physicians?view=calendar&mode=Week", "calendar-range")], badge=self._live(), topic="phys_week")
        on = [p for p in docs if today_n in [d.strip() for d in p.available_days.split(",")]]
        body = "\n".join(f"- {physician_name(p)} ({p.specialization}) {fmt_time(p.start_time)}-{fmt_time(p.end_time)}" for p in on)
        txt = f"{len(on)} physician(s) on duty today ({today_n}):\n{body}" if on else f"No physicians are scheduled on {today_n}."
        return Reply(txt, [act("Physicians available today", "/dashboard?docs=1", "stethoscope"), act("Physicians calendar", "/physicians?view=calendar&mode=Week", "calendar-range")],
                     badge=self._live(), topic="phys_today")

    # -- audit
    def audit(self):
        from sqlalchemy import func
        from sqlmodel import select
        from .models import AuditLog
        if not allowed(self.role, "audit_entries.read"):
            return self._deny("view the audit log", "audit_entries.read", "admin")
        from .scope import audit_visible_clause
        me = ACTOR.get()
        where = audit_visible_clause(self.role, me)  # same rule as the Audit Log page and /api/v1/audit-log (nurse / doctor: filtered)
        q, cnt = select(AuditLog), select(func.count()).select_from(AuditLog)
        if where is not None:
            q, cnt = q.where(where), cnt.where(where)
        rows = self.s.exec(q.order_by(AuditLog.timestamp.desc()).limit(5)).all()
        total = self.s.exec(cnt).one()
        body = "\n".join(f"- {r.action} {r.entity} {r.entity_code} by {r.username}" for r in rows)
        return Reply(f"{total} audit entries. Latest:\n{body}", [act("Open Audit Log", "/audit-log", "scroll-text")], badge=self._live(), topic="audit")


# (key, patterns, method, needs_patient)
LIVE_REGISTRY: list[tuple] = [
    ("patients_count", [("how", "many", "patient"), ("many", "patient"), ("total", "patient"), ("patient", "count"), ("count", "patient"), ("active", "patient"), ("number", "patient")], "patients_count", False),
    ("pending_balances", [("pending", "balance"), ("total", "balance"), ("balance", "pending"), ("all", "balance"), ("collectible",), ("receivable",), ("unpaid", "total"), ("patient", "balance"), ("who", "balance"), ("who", "owe")], "pending_balances", False),
    ("pt_balance", [("balance",)], "unpaid_for_patient", True),
    ("pt_contact", [("phone",), ("contact",), ("dob",), ("birthday",), ("born",), ("address",), ("email",), ("mobile",), ("cellphone",)], "contact", True),
    ("pt_allergy", [("allergy",)], "allergy", True),
    ("pt_vitals", [("vitals",), ("latest", "vitals")], "vitals", True),
    ("pt_consult", [("consultation",), ("diagnosis",), ("history",)], "consultation", True),
    ("pt_orders", [("medication",), ("prescription",), ("order",), ("medicine",)], "orders", True),
    ("pt_appt", [("appointment",)], "appointment", True),
    ("noshow", [("noshow",), ("no", "show"), ("follow", "up"), ("followup",)], "noshows", False),
    ("crit_vitals", [("critical", "vitals"), ("abnormal", "vitals"), ("critical", "bp"), ("high", "fever"), ("critical", "reading"), ("vitals", "alert"), ("critical", "spo2")], "critical_vitals", False),
    ("revenue", [("revenue",), ("payment", "today"), ("payment", "yesterday"), ("how", "much", "collected"), ("collected",)], "revenue", False),
    ("orders_pending", [("pending", "order"), ("pending", "medication"), ("order", "pending")], "pending_orders", False),
    ("restock_pending", [("pending", "restock"), ("pending", "delivery"), ("restock", "pending"), ("incoming", "stock"), ("pending", "supply")], "pending_restock", False),
    ("stock", [("low", "stock"), ("out", "stock"), ("low", "inventory"), ("inventory", "low"), ("reorder",), ("stock", "alert"), ("out", "inventory"), ("inventory", "level"), ("shortage",)], "stock", False),
    ("phys_today", [("physician", "duty"), ("physician", "today"), ("physician", "available"), ("on", "duty"), ("physician", "schedule"), ("physician", "shift")], "physicians_today", False),
    ("appt", [("appointment", "today"), ("appointment", "tomorrow"), ("appointment", "yesterday"), ("how", "many", "appointment"), ("many", "appointment"), ("upcoming", "appointment"),
              ("next", "appointment"), ("appointment", "week"), ("appointment", "month"), ("appointment", "status"), ("today", "schedule"),
              ("seen",), ("served",), ("treated",), ("attended",), ("waiting",), ("lobby",), ("arrived",), ("noshow", "week"), ("noshow", "yesterday")], "appointments", False),
    ("claims", [("claim",), ("hmo",), ("insurance", "claim")], "claims", False),
    ("audit", [("audit", "latest"), ("recent", "audit"), ("audit", "count"), ("how", "many", "audit")], "audit", False),
]

_PT_METHODS = {"unpaid_for_patient": "balance", "contact": "contact", "allergy": "allergy", "vitals": "vitals", "consultation": "consultation", "orders": "orders", "appointment": "appointment"}


def _dispatch(s, role, method, toks, text, pt, pname):
    lv = Live(s, role, toks, text, pt, pname)
    if method == "noshows" and (pt or resolve_period(text, toks)[3]):
        method = "appointments"  # "no shows last week" / "did Maria no-show" -> status-aware appointment query
    if method == "appointment":
        method = "appointments"
    if method in _PT_METHODS and method != "appointments":
        r = lv.patient_summary(_PT_METHODS[method])
    else:
        r = getattr(lv, method)()
    r.method = method if method not in _PT_METHODS else "pt:" + _PT_METHODS[method]
    return r


def run_live(s, role: str, text: str, toks: list[str], patient: str, pname: str, last_patient: str = ""):
    """Best-matching live query -> Reply or None."""
    ts = set(toks)
    explicit_period = resolve_period(text, toks)[3]
    best, best_sc = None, 0
    for key, pats, method, needs_pt in LIVE_REGISTRY:
        sc = max((len(p) for p in pats if set(p) <= ts), default=0)
        if not sc:
            continue
        if patient and method in ("pending_balances", "patients_count"):
            continue
        if method == "patients_count" and (ts & set(STATUS_WORDS) or explicit_period):
            continue  # "how many patients were seen last monday" is NOT the total
        pt = patient or (last_patient if needs_pt and not patient and not (ts & {"all", "total", "pending", "everyone"}) else "")
        if needs_pt and not pt:
            continue
        if method == "orders" and ("medication" in ts or "order" in ts) and "pending" in ts and not patient:
            continue
        sc = sc * 10 + (5 if needs_pt and patient else 0)
        if sc > best_sc:
            best, best_sc = (method, needs_pt, pt), sc
    if not best:
        return None
    method, needs_pt, pt = best
    return _dispatch(s, role, method, toks, text, pt, pname if pt == patient else "")


def rerun_live(s, role: str, key: str, text: str, toks: list[str], patient: str, pname: str, last_patient: str = ""):
    """Follow-up ("and yesterday?", "what about Juan?"): repeat the previous live question with the new qualifier."""
    if key.startswith("pt:"):
        pt = patient or last_patient
        if not pt:
            return None
        return Live(s, role, toks, text, pt, pname).patient_summary(key[3:]) if key[3:] != "appointment" else _dispatch(s, role, "appointments", toks, text, pt, pname)
    if key in ("revenue", "appointments", "critical_vitals", "noshows", "stock", "pending_orders", "physicians_today", "claims"):
        return _dispatch(s, role, key, toks, text, patient, pname)
    return None


# --------------------------------------------------------------------------------------------- main entry

HELP_TEXT = ("I can answer live questions (RBAC-aware) and take you anywhere in CardiCue. Try:\n"
             "- 'appointments today', 'next appointments', 'appointments for P001'\n"
             "- 'revenue today', 'pending balances', 'balance of P002'\n"
             "- 'low stock', 'pending orders', 'physicians on duty today'\n"
             "- 'open payments', 'add patient', 'schedule appointment for P001', 'record vitals for Maria'\n"
             "- 'week calendar', 'critical vitals', 'switch to dark mode', 'change password'")


def starter_chips(role: str, limit: int = 6) -> list[str]:
    cands = [("Appointments today", "appointments.read"), ("How many patients?", "patients.read"), ("Revenue today", "payments.read"),
             ("Low stock", "inventory.read"), ("Physicians on duty today", "appointments.read"), ("Add new patient", "patients.write"),
             ("Schedule appointment", "appointments.write"), ("Record payment", "payments.write"), ("Critical vitals", "vitals.read"),
             ("Open audit log", "audit_entries.read"), ("Switch to dark mode", "")]
    return [t for t, p in cands if allowed(role, p)][:limit]


# ---------------------------------------------------------------------------------------- rules-vs-AI routing
FILLER = """a an the of for to in on at by with from about as into onto over under between and or but if then than so i me my mine we us our you your
he she they them his her their it its this that these those there here is are was were be been being am do does did done have has had having will would shall
should can could may might must please kindly just also still yet ever again already really very quite maybe perhaps show tell give get see view list display
find check look search pull bring want need like know what whats which who whom whose when where why how many much number count total all any some every each
today yesterday tomorrow tonight now currently current latest recent recently last next week month year day ago hello hi hey thanks thank ok okay yes no not
clinic cardicue system app assistant mine own list lists open go take launch status record records data info information detail details summary money cash date of number""".split()
_KNOWN: set[str] = set()


def known_words() -> set[str]:
    """Every word the rule engine genuinely understands; anything else in a question makes the rules unsure."""
    if not _KNOWN:
        _KNOWN.update(canon(w) for w in FILLER)
        for it in INTENT_REGISTRY:
            for pat in it.patterns:
                _KNOWN.update(pat)
        for _k, pats, _m, _n in LIVE_REGISTRY:
            for pat in pats:
                _KNOWN.update(pat)
        _KNOWN.update(SYN.keys())
        _KNOWN.update(SYN.values())
        _KNOWN.update(STATUS_WORDS.keys())
        _KNOWN.update(canon(w) for w in ("monday tuesday wednesday thursday friday saturday sunday january february march april may june july august september "
                                         "october november december ago morning afternoon evening").split())
        _KNOWN.update(canon(w) for w in CREATE_VERBS | HARD_NAV | QUESTION_STARTERS)
    return _KNOWN


def leftover_words(toks: list[str], skip: set[str]) -> list[str]:
    kn = known_words()
    out = []
    for t in toks:
        if t in kn or t.isdigit() or t in skip or re.fullmatch(r"(p|dr|a|c|mo|inv|chg|pay|vs|al|svc|rs|sup|phm)\d+", t) or len(t) <= 1:
            continue
        out.append(t)
    return out


OPEN_QUESTION = re.compile(r"\b(explain|why|summari[sz]e|draft|write|compose|compare|recommend|suggest|interpret|meaning|means|difference|advice|tips|"
                           r"help me understand|what is|what's|what are|what does|how does|how should|best way|pros and cons|analy[sz]e|trend|insight|reason|"
                           r"improve|plan|prioriti[sz]e|walk me through|step by step|tell me about|describe|rewrite|translate|template|script|email|message)\b", re.I)


CONCEPT = re.compile(r"\b(mean|meaning|means|explain|difference|why|how does|how do i handle|handle|advice|tips?|should i|what should|what do i do|recommend|draft|write|summari[sz]e|"
                     r"compare|interpret|translate|plan my|describe|rewrite|pros and cons|best practice|is it safe|can she take|can he take|can i give|safe to)\b", re.I)


def _pnames(s, patient: str, text: str) -> set[str]:
    out: set[str] = set()
    try:
        from sqlmodel import select
        from .models import Patient, Physician
        for p in s.exec(select(Patient)).all():
            for w in (p.first_name + " " + p.middle_name + " " + p.last_name).lower().split():
                out.add(canon(w))
        for p in s.exec(select(Physician)).all():
            for w in (p.first_name + " " + p.last_name).lower().split():
                out.add(canon(w))
    except Exception:
        pass
    return out


def find_patients(s, text: str) -> list[tuple[str, str]]:
    """All patients the text could mean: exact code, full-name match, or an unambiguous / ambiguous partial name."""
    from sqlmodel import select
    from .models import Patient
    m = re.search(r"\bp\s?-?(\d{1,6})\b", text.lower())
    if m:
        for c in ("P" + m.group(1).zfill(3), "P" + m.group(1)):
            p = s.exec(select(Patient).where(Patient.code == c)).first()
            if p:
                return [(p.code, pt_name(p))]
        return [("?" + m.group(0).upper().replace(" ", ""), "")]
    words = set(raw_words(text))
    kn = known_words()
    full, last_only, first_only = [], [], []
    for p in s.exec(select(Patient)).all():
        first = [w for w in p.first_name.lower().split() if len(w) > 2]
        last = [w for w in p.last_name.lower().split() if len(w) > 2]
        fh, lh = any(w in words for w in first), any(w in words for w in last)
        if fh and lh:
            full.append((p.code, pt_name(p)))
        elif lh and not all(canon(w) in kn for w in last if w in words):
            last_only.append((p.code, pt_name(p)))
        elif fh and not all(canon(w) in kn for w in first if w in words):
            first_only.append((p.code, pt_name(p)))
    return full or last_only or first_only


def ambiguity_reply(s, role: str, text: str, cands: list[tuple[str, str]]) -> Reply:
    """Several patients match: show name · DOB · contact so staff can pick the right person."""
    from sqlmodel import select
    from .models import Patient
    acts = []
    for code, name in cands[:6]:
        p = s.exec(select(Patient).where(Patient.code == code)).first()
        if p:
            fixed = re.sub(r"\b" + "|".join(re.escape(w) for w in set(name.lower().split()) if len(w) > 2) + r"\b", code, text, flags=re.I, count=1)
            acts.append(act(pt_line(p), "", "user", do="say", arg=fixed))
    return Reply(f"I found {len(cands)} patients that could match. Which one do you mean?", acts, badge=f"Role: {role}", topic="ambiguous")


FOLLOW_UPS: dict[str, list[tuple[str, str]]] = {
    "revenue": [("Pending balances", "charges.read"), ("Revenue this month", "payments.read"), ("Open payments", "payments.read")],
    "balances": [("Revenue today", "payments.read"), ("Open payments", "payments.read"), ("Insurance claims", "insurance_claims.read")],
    "patients_count": [("Appointments today", "appointments.read"), ("Add new patient", "patients.write")],
    "appt_count": [("Patients waiting in the lobby", "appointments.read"), ("Next appointments", "appointments.read"), ("Schedule appointment", "appointments.write")],
    "appt_upcoming": [("Appointments today", "appointments.read"), ("Schedule appointment", "appointments.write")],
    "stock": [("Pending restock deliveries", "restock_log.read"), ("Pending medication orders", "medication_orders.read"), ("Receive stock", "inventory.write")],
    "vitals_crit": [("Severe allergies", "allergies.read"), ("Appointments today", "appointments.read")],
    "phys_today": [("Appointments today", "appointments.read"), ("Physicians calendar", "physicians.read")],
    "followups": [("No show appointments", "appointments.read"), ("Appointments tomorrow", "appointments.read")],
    "orders_pending": [("Low stock", "inventory.read"), ("Dispensing log", "medication_orders.read")],
    "restock_pending": [("Low stock", "inventory.read"), ("Receive stock", "inventory.write")],
    "claims": [("Pending balances", "charges.read"), ("Open claims", "insurance_claims.read")],
    "audit": [("Open audit log deletes", "audit_entries.read")],
    "hello": [("Appointments today", "appointments.read"), ("How many patients?", "patients.read"), ("Low stock", "inventory.read"), ("Revenue today", "payments.read")],
    "ai": [("Appointments today", "appointments.read"), ("Revenue today", "payments.read"), ("Low stock", "inventory.read")],
}


def follow_ups(s, reply: "Reply", role: str, limit: int = 3) -> list[str]:
    """Clickable next questions for the last answer (NN/g: keep offering relevant follow-ups as buttons)."""
    if reply.denied or reply.topic in ("", "denied", "ambiguous"):
        return []
    out: list[str] = []
    topic = reply.topic.split(":")[0] if reply.topic.startswith("patient") else reply.topic
    if topic == "patient" and reply.pname:
        n = reply.pname
        cands = [(f"Appointments for {n}", "appointments.read"), (f"Allergies of {n}", "allergies.read"), (f"Latest vitals of {n}", "vitals.read"),
                 (f"Balance of {n}", "charges.read"), (f"Medication orders for {n}", "medication_orders.read"), (f"Consultation history of {n}", "consultations.read")]
        asked = reply.topic.split(":")[-1]
        skip = {"appointment": 0, "allergy": 1, "vitals": 2, "balance": 3, "orders": 4, "consultation": 5}.get(asked, -1)
        cands = [c for i, c in enumerate(cands) if i != skip]
    else:
        cands = FOLLOW_UPS.get(topic, [])
    for text, perm in cands:
        if allowed(role, perm) and text not in out:
            out.append(text)
    return out[:limit]


def related_actions(s, role: str, text: str, patient: str = "") -> list[dict]:
    """Rule-derived buttons for an AI answer: the pages / forms the question is about (RBAC-filtered)."""
    toks = norm_tokens(text)
    acts = []
    for _sc, it in score_intents(toks)[:3]:
        if it.kind == "view" and it.route and allowed(role, it.perm):
            href = _build_route(s, it, toks, text, patient, "")[0]
            acts.append(act(f"Open {it.label}", href, it.icon))
        if len(acts) >= 2:
            break
    return acts


def update_mem(mem: dict, reply: "Reply") -> dict:
    """Conversation memory carried between turns (same logic for the chat state and the tests)."""
    mem = dict(mem or {})
    if reply.topic:
        mem["last_topic"] = reply.topic
    if reply.patient:
        mem["last_patient"] = reply.patient
    nav = reply.route or next((a["href"] for a in reply.actions if a["href"] and not a["do"]), "")
    if nav:
        mem["last_route"] = nav
    if reply.method:
        mem["last_method"] = reply.method
    return mem


def page_label(path: str) -> str:
    path = (path or "").split("?")[0].rstrip("/") or "/"
    for r, _p in _ROUTE_PERMS:
        if path == r or path.startswith(r + "/"):
            it = next((i for i in INTENT_REGISTRY if i.route == r), None)
            if it:
                return it.label
    return ""


PAGE_CHIPS: dict[str, list[tuple[str, str]]] = {
    "/dashboard": [("Appointments today", "appointments.read"), ("Patients waiting in the lobby", "appointments.read"), ("Revenue today", "payments.read"), ("Low stock", "inventory.read"), ("Critical vitals", "vitals.read")],
    "/patients": [("How many patients?", "patients.read"), ("Add new patient", "patients.write"), ("Pending balances", "charges.read"), ("Severe allergies", "allergies.read")],
    "/appointments": [("Appointments today", "appointments.read"), ("Next appointments", "appointments.read"), ("No show follow ups", "appointments.read"), ("Schedule appointment", "appointments.write")],
    "/consultations": [("Critical vitals", "vitals.read"), ("New consultation", "consultations.write"), ("Appointments today", "appointments.read")],
    "/vitals": [("Critical vitals", "vitals.read"), ("Record vitals", "vitals.write"), ("Patients waiting in the lobby", "appointments.read")],
    "/allergies": [("Severe allergies", "allergies.read"), ("Record new allergy", "allergies.write")],
    "/charges": [("Pending balances", "charges.read"), ("Create a charge", "charges.write"), ("Insurance claims", "insurance_claims.read")],
    "/payments": [("Revenue today", "payments.read"), ("Revenue this month", "payments.read"), ("Pending balances", "charges.read"), ("Record payment", "payments.write")],
    "/services": [("Add new service", "services.write"), ("Open charges", "charges.read")],
    "/medication-orders": [("Pending medication orders", "medication_orders.read"), ("Low stock", "inventory.read"), ("New medication order", "medication_orders.write")],
    "/inventory": [("Low stock", "inventory.read"), ("Receive stock", "inventory.write"), ("Pending restock deliveries", "restock_log.read")],
    "/restock-log": [("Pending restock deliveries", "restock_log.read"), ("Receive stock", "inventory.write")],
    "/physicians": [("Physicians on duty today", "appointments.read"), ("Physicians schedule", "physicians.read")],
    "/audit-log": [("Open audit log deletes", "audit_entries.read"), ("Open audit log logins", "audit_entries.read")],
    "/claims": [("Insurance claims", "insurance_claims.read"), ("File a claim", "insurance_claims.write"), ("Pending balances", "charges.read")],
}


def page_chips(path: str, role: str, limit: int = 4) -> list[str]:
    """Starter prompts tailored to the page the user is on and their role (NN/g: signal that the bot knows what you are looking at)."""
    p = (path or "").split("?")[0].rstrip("/") or "/dashboard"
    base = next((v for k, v in PAGE_CHIPS.items() if p == k or p.startswith(k + "/")), PAGE_CHIPS["/dashboard"])
    out = [t for t, perm in base if allowed(role, perm)]
    for t in starter_chips(role, 12):
        if len(out) >= limit:
            break
        if t not in out:
            out.append(t)
    return out[:limit]


def capabilities_text(role: str) -> str:
    """One line per area the signed-in role can use (given to the AI so it only suggests what the user may do)."""
    items = []
    for it in INTENT_REGISTRY:
        if it.route and it.kind in ("view", "create") and allowed(role, it.perm):
            items.append(it.label)
    return "Pages/forms available to this role: " + ", ".join(dict.fromkeys(items)) + ". Commands the app understands: 'open <page>', 'add patient', 'schedule appointment for <patient>', " \
        "'record vitals for <patient>', 'balance of <patient>', 'appointments last monday', 'patients seen yesterday', 'revenue this month', 'low stock', 'switch to dark mode'."


def answer(s, text: str, role: str, mem: dict | None = None) -> Reply:
    """Resolve one user message -> Reply. Decides RULES (navigation, forms, exact live data) vs AI (`reply.escalate`)."""
    r = _answer_core(s, text, role, mem or {})
    if r.escalate:
        r.fallback = True
    if not r.badge:
        r.badge = f"Role: {role}"
    if r.patient and not r.pname:
        try:
            from sqlmodel import select
            from .models import Patient
            p = s.exec(select(Patient).where(Patient.code == r.patient)).first()
            r.pname = pt_name(p) if p else ""
        except Exception:
            pass
    r.suggestions = follow_ups(s, r, role)
    return r


def _answer_core(s, text: str, role: str, mem: dict) -> Reply:
    text = (text or "").strip()
    toks = norm_tokens(text)
    if re.search(r"\b(take|bring|send) me\b", text.lower()):
        toks = [t for t in toks if t not in ("take", "bring", "send")]  # "take me to payments" is navigation, not "take a payment"
    rw = raw_words(text)
    if not toks:
        return Reply("Please type a question.")
    ts = set(toks)
    # greetings / help
    if all(t in ("hello", "there", "good", "morning", "afternoon", "evening", "cardicue", "claude", "assistant") for t in toks):
        return Reply("Hello! Ask me about patients, appointments, payments or stock, or tell me where to go (e.g. 'open payments').", badge=f"Role: {role}", topic="hello")
    if ts & {"help", "command", "what"} and ("help" in ts or "command" in ts or toks[:2] == ["what", "can"]):
        return Reply(HELP_TEXT, badge=f"Role: {role}", topic="help")
    if len(toks) <= 2 and toks[-1] in DISAMBIGUATE:
        head, choices = DISAMBIGUATE[toks[-1]]
        acts = [act(lb, hr, "arrow-right") for lb, hr, pm in choices if allowed(role, pm)]
        return Reply(head, acts or [act("Open Dashboard", "/dashboard", "house")], badge=f"Role: {role}", topic="disambiguate")

    cands = find_patients(s, text)
    patient, pname = "", ""
    if cands:
        if cands[0][0].startswith("?"):
            return Reply(f"I couldn't find patient {cands[0][0][1:]}. Check the ID or open Patients to search by name or phone number.", [act("Open Patients", "/patients", "user")],
                         topic="patient", badge=f"Role: {role}")
        if len(cands) > 1:
            if not allowed(role, "patients.read"):
                return denied_reply(role, "view patient records", "patients.read", "care")
            return ambiguity_reply(s, role, text, cands)
        patient, pname = cands[0]
    asks_question = bool(set(rw[:3]) & QUESTION_STARTERS) or text.rstrip().endswith("?")
    forced_nav = any(re.search(p, text.lower()) for p in FORCE_NAV_PHRASES)
    hard = bool(HARD_NAV & set(rw)) and (forced_nav or not asks_question)

    only_pronoun = bool(set(rw) & {"it", "that", "there", "this"}) and len(rw) <= 4
    if only_pronoun and hard and mem.get("last_route"):
        return Reply("Opening it for you.", [act("Open again", mem["last_route"], "arrow-right")], route=mem["last_route"], badge=f"Role: {role}", topic=mem.get("last_topic", ""))

    scored = score_intents(toks)
    top = scored[0][1] if scored else None
    if re.search(r"\border\b\s+(a |some |new |the )?(med|meds|medication|medicine|medicines|rx|prescription)", text.lower()) and not re.search(r"\borders\b", text.lower()):
        top = INTENT_BY_KEY["order_new"]
        hard = hard or not asks_question

    if patient and not scored and not (ts & {"balance", "allergy", "vitals", "appointment", "consultation", "phone", "contact", "dob", "birthday", "born", "address", "email", "medication", "prescription", "order"}):
        if not allowed(role, "patients.read"):
            return denied_reply(role, "view patient records", "patients.read", "care")
        left = leftover_words(toks, _pnames(s, patient, text))
        r = Live(s, role, toks, text, patient, pname).patient_summary("")
        r.open_patient = hard
        if left and asks_question:  # "is Maria diabetic?" -> the AI answers with the patient's record as context
            r.escalate, r.facts = True, r.text
        return r

    if top and hard:
        return _navigate(s, role, top, toks, text, patient, pname, auto=True, mem=mem)

    live = None
    try:
        live = run_live(s, role, text, toks, patient, pname, mem.get("last_patient", ""))
    except Exception:
        live = None
    if live:
        if top and not live.denied and top.route and live.topic != "denied" and allowed(role, top.perm):
            href = _build_route(s, top, toks, text, patient, pname)[0]
            if not any(a["href"] == href for a in live.actions):
                live.actions = [*live.actions, act(f"Open {top.label}", href, top.icon)][:5]
        left = leftover_words(toks, _pnames(s, patient, text))
        if left and not live.denied:  # part of the question is not understood -> let the AI answer, with the rule result as a draft
            live.escalate, live.facts = True, live.text
        return live

    if CONCEPT.search(text) and not hard:
        # conceptual / advisory question: the AI answers (grounded on role-filtered live data), the rules only add buttons
        return Reply("That's an open question, so it needs the AI model, which isn't available right now. I can still answer live questions or open pages - say 'help' for examples.",
                     related_actions(s, role, text, patient)[:2], badge=f"Role: {role}", topic="ai", escalate=True, patient=patient)

    if top:
        left = leftover_words(toks, _pnames(s, patient, text))
        soft = bool(set(rw) & {"show", "view", "see", "list", "display", "check", "find"}) or len(rw) <= 3
        r = _navigate(s, role, top, toks, text, patient, pname, auto=(top.kind in ("view", "action") and soft) and not asks_question and not left, mem=mem)
        if (left or OPEN_QUESTION.search(text)) and not r.denied and not r.route:
            r.escalate, r.facts = True, ""  # analytic question that merely mentions a page: the AI answers, the page button stays
            r.text = "That's an open question, so it needs the AI model, which isn't available right now. You can open the page and filter it yourself:"
        return r

    # follow-up phrasing: "and yesterday?", "what about Juan?" re-runs the previous live question with the new qualifier
    if mem.get("last_method") and len(toks) <= 7 and (patient or resolve_period(text, toks)[3] or ts & set(STATUS_WORDS)):
        key = mem["last_method"]
        try:
            rr = rerun_live(s, role, key, text, toks, patient, pname, mem.get("last_patient", ""))
        except Exception:
            rr = None
        if rr:
            return rr
    if mem.get("last_route") and ts <= {"how", "where", "see", "view", "find", "do", "i", "it", "that", "this", "can", "show", "there", "more", "and", "what", "about", "open", "go"}:
        return Reply("You can open it here:", [act("Open", mem["last_route"], "arrow-right")], badge=f"Role: {role}", topic=mem.get("last_topic", ""))
    return Reply("I'm not sure about that. " + HELP_TEXT.split("\n")[0] + "\nSay 'help' for examples, or name a module (patients, payments, inventory, audit log...).",
                 badge=f"Role: {role}", topic="", escalate=True)


def _build_route(s, it: Intent, toks: list[str], text: str, patient: str, pname: str):
    """-> (href, ctx). Adds patient / physician / date pre-fill and wording-derived params."""
    ctx: dict = {"patient": patient}
    params = {}
    for k, v in it.params.items():
        params[k] = today_str() if v == "@today" else v
    if patient and it.patient_param:
        params[it.patient_param] = patient
    if it.physician_param and it.kind == "create":
        pd = find_physician(s, text)
        if pd:
            params[it.physician_param] = pd[0]
    if it.dynamic == "pay_amount" and patient:
        from .lookups import patient_balance
        bal = patient_balance(s, patient)
        if bal > 0:
            ctx["balance"] = bal
    if it.dynamic == "patient_q":
        if patient:
            params["q"] = patient
    else:
        params.update(_dyn_params(it, toks, text, ctx))
    if patient and it.kind == "view" and it.route in ("/appointments", "/consultations", "/vitals", "/allergies", "/charges", "/payments", "/medication-orders"):
        params["q"] = patient
    return build_href(it.route, params), ctx


def _card(s, code: str) -> str:
    """Name · DOB · contact number of a patient (identity line used everywhere in chat)."""
    try:
        from sqlmodel import select
        from .models import Patient
        p = s.exec(select(Patient).where(Patient.code == code)).first()
        return pt_line(p) if p else ""
    except Exception:
        return ""


def _navigate(s, role: str, it: Intent, toks: list[str], text: str, patient: str, pname: str, auto: bool, mem: dict) -> Reply:
    if not allowed(role, it.perm):
        return denied_reply(role, f"{'open' if it.kind != 'create' else 'use'} {it.label}", it.perm, it.group)
    href, ctx = _build_route(s, it, toks, text, patient, pname)
    badge = f"Patient {patient}" if patient else f"Role: {role}"
    acts = []
    do, arg = it.do, patient
    card = _card(s, patient) if patient else ""
    pre = f" for {pname or patient}" if (it.kind == "create" and patient) else ""
    msg_open = f"{'Opening' if auto else 'You can open'} {it.label}{pre}."
    text_out = msg_open + (f"\nPatient: {card}" if card else "") + ("\n" + it.desc if it.desc else "")
    if it.key == "payment_new" and ctx.get("balance"):
        text_out += f"\nBalance due: {_money(ctx['balance'])} (pre-filled)."
    if it.key == "order_new":
        text_out += "\nThe allergy check runs automatically when you choose the medication."
    # buttons
    if it.do in ("pdf_statement", "pdf_receipt", "pdf_rx"):
        if not patient:
            return Reply(f"{it.desc}\nTell me which patient (e.g. 'statement for P001').", [act("Open Patients", "/patients", "user")], badge=badge, topic=it.key)
        acts.append(act(it.label, href, it.icon, do=it.do, arg=patient))
        if it.do == "pdf_statement" and not allowed(role, "patients.read"):
            return denied_reply(role, "download statements", "patients.read", "care")
    elif it.do == "patient":
        if not patient:
            return Reply(f"{it.desc}\nTell me which patient (e.g. 'open patient P001').", [act("Open Patients", "/patients", "user")], badge=badge, topic=it.key)
        acts.append(act(f"Open {pname or patient}", href, it.icon, do="patient", arg=patient))
    elif it.do == "theme":
        want = "dark" if "dark" in toks else "light" if "light" in toks else "toggle"
        acts.append(act({"dark": "Switch to dark mode", "light": "Switch to light mode"}.get(want, "Toggle theme"), "", it.icon, do="theme", arg=want))
        return Reply(("Switching theme." if auto else it.desc), acts, route="", do="theme" if auto else "", arg=want, badge=badge, topic=it.key)
    elif it.do == "logout_confirm":
        return Reply("Do you want to sign out of CardiCue?", [act("Yes, sign out", "", "log-out", do="logout"), act("Cancel", "", "x", do="noop")], badge=badge, topic="logout")
    elif it.do in ("password", "restock", "docs"):
        acts.append(act(it.label, href, it.icon, do=it.do))
        return Reply(("Opening: " if auto else "") + it.desc, acts, route="", do=it.do if auto else "", badge=badge, topic=it.key)
    else:
        acts.append(act(it.label if not pre else f"{it.label}{pre}", href, it.icon))
    if it.key == "docs_today":
        acts = [act(it.label, href, it.icon)]
    # related buttons
    if patient and it.kind != "action":
        acts.append(act(f"Open {pname or patient} context", "", "id-card", do="patient", arg=patient))
    if it.key in ("charges",) and allowed(role, "payments.read"):
        acts.append(act("Payments", "/payments", "credit-card"))
    reply = Reply(text_out, acts[:4], badge=badge, route=href if auto and href else "", topic=it.key, patient=patient)
    if auto and it.do in ("pdf_statement", "pdf_receipt", "pdf_rx"):
        reply.do, reply.arg = it.do, patient
    if auto and it.do == "patient":
        reply.do, reply.arg, reply.open_patient = "patient", patient, True
    return reply


# --------------------------------------------------------------------------------------------- route permission lookup

_ROUTE_PERMS = sorted(((i.route, i.perm) for i in INTENT_REGISTRY if i.route), key=lambda x: -len(x[0]))
_EXTRA_ROUTE_PERMS = {"/restock-log": "restock_log.read", "/dispensing-log": "medication_orders.read", "/invoices": "charges.read",
                      "/pharmacies": "pharmacies.read", "/suppliers": "suppliers.read"}


def route_perm(href: str) -> str:
    """Permission an href needs (longest matching registry route; '' when unknown or public)."""
    path = (href or "").split("?")[0].rstrip("/") or "/"
    if path == "/dashboard" or path == "/":
        return ""
    for r, perm in _ROUTE_PERMS:
        if path == r:
            return perm
    for r, perm in _EXTRA_ROUTE_PERMS.items():
        if path == r:
            return perm
    for r, perm in _ROUTE_PERMS:  # /patients/new etc. -> already registered; /patients/edit/x -> write
        if path.startswith(r + "/edit"):
            return perm.replace(".read", ".write")
    return ""


DO_PERMS = {"patient": "patients.read", "pdf_statement": "patients.read", "pdf_receipt": "payments.read", "pdf_rx": "consultations.read",
            "restock": "inventory.write", "docs": "appointments.read"}


# --------------------------------------------------------------------------------------------- AI grounding context

def _kw_hits(s, role: str, words: list[str]) -> list[str]:
    """Search the clinical text the role may read for the question's unknown words ('diabetic' -> diabet*). Gives the AI real numbers to quote."""
    from sqlmodel import select
    from .models import Allergy, Consultation, InventoryItem, MedicationOrder, Patient, Service
    pm = {p.code: p for p in s.exec(select(Patient)).all()}
    out: list[str] = []
    for w in words[:4]:
        stem = w[:max(4, len(w) - 3)] if len(w) > 5 else w
        if allowed(role, "consultations.read"):
            hits = [c for c in s.exec(select(Consultation)).all() if stem in (c.diagnosis + " " + c.symptoms).lower()]
            if hits:
                who = {c.patient_code for c in hits if c.patient_code in pm}
                out.append(f"Consultations mentioning '{w}': {len(hits)} record(s), {len(who)} patient(s): " + "; ".join(f"{pt_line(pm[c])} - {next(h.diagnosis for h in hits if h.patient_code == c)}" for c in sorted(who)[:6]))
        if allowed(role, "allergies.read"):
            hits = [a for a in s.exec(select(Allergy)).all() if stem in (a.allergen + " " + a.reaction).lower()]
            if hits:
                out.append(f"Allergies mentioning '{w}': " + "; ".join(f"{pt_name(pm[a.patient_code])} ({a.allergen}, {a.severity})" for a in hits[:6] if a.patient_code in pm))
        if allowed(role, "medication_orders.read"):
            hits = [o for o in s.exec(select(MedicationOrder)).all() if stem in o.medication.lower()]
            if hits:
                out.append(f"Medication orders for '{w}': {len(hits)} order(s)")
        if allowed(role, "inventory.read"):
            hits = [i for i in s.exec(select(InventoryItem)).all() if stem in i.name.lower()]
            if hits:
                out.append("Inventory: " + "; ".join(f"{i.name} qty {i.quantity} (reorder at {i.reorder_level})" for i in hits[:4]))
        if allowed(role, "services.read"):
            hits = [x for x in s.exec(select(Service)).all() if stem in x.name.lower()]
            if hits:
                out.append("Services: " + "; ".join(f"{x.name} {_money(x.price)}" for x in hits[:4]))
    return out


def ai_context(s, role: str, text: str, mem: dict | None = None, draft: str = "") -> str:
    """LIVE DATA block handed to the local model. Everything is filtered by the user's role, so the AI can never reveal what the user may not open."""
    from sqlalchemy import func  # noqa: F401
    from sqlmodel import select
    from .lookups import compute_balances, physician_name
    from .models import Appointment, InventoryItem, MedicationOrder, Patient, Payment, Physician, Vitals
    mem = mem or {}
    toks = norm_tokens(text)
    now = datetime.now()
    lines = [f"TODAY: {now.strftime('%A, %B %d, %Y')} ({now.strftime('%I:%M %p').lstrip('0')}). ROLE: {role}."]
    if draft:
        lines.append("DRAFT FROM THE LIVE ENGINE (verified, answers part of the question): " + draft.replace("\n", " | ")[:900])
    pm: dict = {}
    if allowed(role, "patients.read"):
        pm = {p.code: p for p in s.exec(select(Patient)).all()}
        g: dict[str, int] = {}
        ages = {"0-17": 0, "18-39": 0, "40-59": 0, "60+": 0}
        for p in pm.values():
            g[p.gender] = g.get(p.gender, 0) + 1
            a = (date.today() - p.dob).days // 365 if p.dob else 0
            ages["0-17" if a < 18 else "18-39" if a < 40 else "40-59" if a < 60 else "60+"] += 1
        lines.append(f"PATIENTS: {len(pm)} total; " + ", ".join(f"{n} {k}" for k, n in g.items()) + "; ages " + ", ".join(f"{k}: {n}" for k, n in ages.items()) + ".")
    # a specific patient mentioned (or the one we were just talking about)
    cands = find_patients(s, text) if pm else []
    code = cands[0][0] if len(cands) == 1 and not cands[0][0].startswith("?") else (mem.get("last_patient", "") if pm else "")
    if len(cands) > 1:
        lines.append("AMBIGUOUS PATIENT NAME - ask which one: " + "; ".join(pt_line(pm[c]) for c, _n in cands[:5] if c in pm))
    if code and code in pm:
        lv = Live(s, role, toks, text, code, "")
        card = lv.patient_summary("")
        lines.append("PATIENT CARD: " + card.text.replace("\n", " | "))
        for focus in ("appointment", "consultation", "orders"):
            if focus == "appointment" and not allowed(role, "appointments.read") or focus == "consultation" and not allowed(role, "consultations.read") or focus == "orders" and not allowed(role, "medication_orders.read"):
                continue
            r = lv.patient_summary(focus)
            extra = [ln for ln in r.text.split("\n") if ln.lower().startswith(("latest appointments", "consultation history", "medication orders"))]
            lines += extra
    # appointments in the asked period (default: today + this week)
    if allowed(role, "appointments.read"):
        start, end, label, explicit = resolve_period(text, toks)
        rows = s.exec(select(Appointment).where(Appointment.date >= start, Appointment.date <= end)).all()
        by: dict[str, int] = {}
        for a in rows:
            by[a.status] = by.get(a.status, 0) + 1
        lines.append(f"APPOINTMENTS {label} ({start.isoformat()}{'' if start == end else ' to ' + end.isoformat()}): {len(rows)} total" + ("; " + ", ".join(f"{n} {k}" for k, n in by.items()) if by else "") + ".")
        for a in sorted(rows, key=lambda x: (str(x.date), x.time))[:10]:
            if a.patient_code in pm:
                lines.append(f"  - {fmt_date(a.date)} {fmt_time(a.time)} {pt_line(pm[a.patient_code])} [{a.status}]")
        if not explicit:
            wk = s.exec(select(Appointment).where(Appointment.date >= date.today() - timedelta(days=date.today().weekday()), Appointment.date <= date.today() + timedelta(days=6 - date.today().weekday()))).all()
            lines.append(f"APPOINTMENTS this week: {len(wk)}.")
    if allowed(role, "payments.read"):
        pays = [p for p in s.exec(select(Payment).where(Payment.status == "Paid")).all()]
        t0 = date.today()
        tot = lambda a, b: sum((Decimal(str(p.amount)) for p in pays if a <= str(p.date)[:10] <= b), Decimal(0))  # noqa: E731
        lines.append(f"REVENUE collected: today {_money(tot(t0.isoformat(), t0.isoformat()))}; this month {_money(tot(t0.replace(day=1).isoformat(), t0.isoformat()))}; all-time {_money(tot('0000', '9999'))}.")
    if allowed(role, "charges.read") or allowed(role, "payments.read"):
        bal = {k: v for k, v in compute_balances(s).items() if v > 0}
        lines.append(f"PENDING BALANCES: {_money(sum(bal.values(), Decimal(0)))} across {len(bal)} patient(s)." + ("".join(f"\n  - {pt_line(pm[k]) if k in pm else k}: {_money(v)}" for k, v in sorted(bal.items(), key=lambda kv: -kv[1])[:5])))
    if allowed(role, "inventory.read"):
        items = s.exec(select(InventoryItem)).all()
        lines.append("STOCK: out of stock: " + (", ".join(i.name for i in items if i.quantity <= 0) or "none") + "; low: " + (", ".join(f"{i.name} ({i.quantity})" for i in items if 0 < i.quantity <= i.reorder_level) or "none") + ".")
    if allowed(role, "medication_orders.read"):
        n = len([o for o in s.exec(select(MedicationOrder)).all() if o.status == "Pending"])
        lines.append(f"PENDING MEDICATION ORDERS: {n}.")
    if allowed(role, "physicians.read"):
        d = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"][date.today().weekday()]
        on = [physician_name(p) + f" ({p.specialization})" for p in s.exec(select(Physician)).all() if p.status == "Active" and d in [x.strip() for x in p.available_days.split(",")]]
        lines.append("PHYSICIANS ON DUTY TODAY: " + (", ".join(on) or "none") + ".")
    if allowed(role, "vitals.read"):
        from .states.clinical import _vitals_flag
        crit = [(v, _vitals_flag(v.model_dump())) for v in s.exec(select(Vitals).where(Vitals.date >= date.today() - timedelta(days=7))).all()]
        crit = [(v, f) for v, f in crit if f in ("Critical BP", "Critical SpO2", "High Fever")]
        lines.append(f"CRITICAL VITALS last 7 days: {len(crit)}" + ("".join(f"\n  - {pt_line(pm[v.patient_code]) if v.patient_code in pm else ''} {f}" for v, f in crit[:4])) + ".")
    unknown = leftover_words(toks, _pnames(s, code, text))
    hits = _kw_hits(s, role, unknown) if unknown else []
    if hits:
        lines.append("DATA MATCHING THE QUESTION'S KEYWORDS:\n  " + "\n  ".join(hits))
    return "\n".join(lines)[:5500]


def humanize_codes(s, text: str) -> str:
    """AI output safety net: staff must never see a bare patient number - swap any code for name · DOB · contact number."""
    codes = set(re.findall(r"\bP\d{3,6}\b", text))
    if not codes:
        return text
    from sqlmodel import select
    from .models import Patient
    for c in codes:
        p = s.exec(select(Patient).where(Patient.code == c)).first()
        text = re.sub(rf"\b{c}\b", pt_line(p) if p else "a patient", text)
    return text
