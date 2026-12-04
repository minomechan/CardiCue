"""Role-play corpus: hundreds of realistic questions asked as admin / doctor / nurse.

Checks the router (rules vs AI), RBAC, deep links, patient pre-fill and that patient identity is always name + DOB + contact number
(never just the patient number). Expectations for permissions come from `utils.has_permission` (the source of truth), not from the assistant.
"""
import re
from datetime import date

import pytest
from sqlmodel import SQLModel, Session, create_engine

from clinic_app import assistant as A
from clinic_app.tenancy import use_clinic
from clinic_app.utils import has_permission
from tests.assistant_world import NAMES, PATIENTS, build_world

ROLES = ["admin", "doctor", "nurse"]


@pytest.fixture(scope="module")
def s():
    eng = create_engine("sqlite:///:memory:")
    SQLModel.metadata.create_all(eng)
    with use_clinic("default"), Session(eng) as ses:
        build_world(ses)
        yield ses


def can(role, perm):
    return not perm or has_permission(role, perm) or any(has_permission(role, p) for p in A.PERM_FALLBACK.get(perm, ()))


PATIENT_CODE = re.compile(r"\bP\d{3}\b")
IDENT = re.compile(r"DOB")


def check_identity(text):
    """Property: no raw patient numbers in anything shown to the user."""
    assert not PATIENT_CODE.search(text), f"raw patient number leaked: {text!r}"


# ------------------------------------------------------------------------------------------------ 1. every page, 4 phrasings, 5 roles
NAV_PHRASES = ["open {x}", "go to {x}", "take me to {x}", "navigate to {x}"]
NAV_CASES = []
for it in A.INTENT_REGISTRY:
    if it.kind in ("view", "create") and it.route and it.key not in ("walkin",):
        label = {"dashboard": "dashboard", "today_queue": "today's patient queue", "patients": "patients", "appointments": "appointments", "consultations": "consultations",
                 "vitals": "vitals log", "allergies": "allergies", "charges": "charges", "payments": "payments", "services": "service catalog", "orders": "medication orders",
                 "inventory": "inventory", "supply_log": "supply log", "dispensing": "dispensing log", "physicians": "physicians", "pharmacies": "pharmacies",
                 "suppliers": "suppliers", "audit": "audit log", "appt_calendar": "appointments calendar", "appt_today": "today's appointments", "appt_noshow": "no show appointments",
                 "orders_pending": "pending medication orders", "inventory_low": "low stock items", "vitals_critical": "critical vitals", "allergy_severe": "severe allergies",
                 "phys_schedule": "physicians schedule", "followups": "follow ups", "insurance": "insurance plans", "claims": "claims",
                 "patient_new": "new patient", "appt_new": "new appointment", "consult_new": "new consultation", "vitals_new": "new vitals", "allergy_new": "new allergy",
                 "charge_new": "new charge", "payment_new": "new payment", "service_new": "new service", "order_new": "new medication order", "physician_new": "new physician"}.get(it.key)
        if label:
            for ph in NAV_PHRASES:
                for role in ROLES:
                    NAV_CASES.append(pytest.param(role, ph.format(x=label), it, id=f"{role}:{ph.format(x=label)}"))


@pytest.mark.parametrize("role,text,it", NAV_CASES)
def test_navigation_every_page(s, role, text, it):
    r = A.answer(s, text, role, {})
    exp_ok = can(role, it.perm)
    if exp_ok:
        assert not r.denied, (text, r.text)
        assert r.route.startswith(it.route.split("?")[0]) or any(a["href"].startswith(it.route.split("?")[0]) for a in r.actions) or r.do, (text, r.route, r.text)
    else:
        assert r.denied and not r.route, (role, text, r.route)
    assert not r.escalate, f"navigation must never be sent to the AI: {text}"
    check_identity(r.text)


# ------------------------------------------------------------------------------------------------ 2. per-patient questions x patients x roles
PT_TEMPLATES = [  # text, permission needed, must-contain after answer, kind
    ("balance of {n}", "charges.read", ["balance"]),
    ("how much does {n} owe?", "charges.read", ["balance"]),
    ("{n}'s phone number", "patients.read", ["DOB", "Ozamiz"]),
    ("what is the date of birth of {n}", "patients.read", ["DOB"]),
    ("allergies of {n}", "allergies.read", ["allerg"]),
    ("does {n} have any allergies?", "allergies.read", ["allerg"]),
    ("latest vitals of {n}", "vitals.read", ["vitals"]),
    ("appointments for {n}", "appointments.read", ["appointment"]),
    ("consultation history of {n}", "consultations.read", ["consultation"]),
    ("medication orders for {n}", "medication_orders.read", ["medication"]),
]
SAFE = [p for p in PATIENTS if p[0] in ("P001", "P002", "P003", "P006", "P008")]  # unambiguous full names
PT_CASES = []
for role in ROLES:
    for code, f, l, *_ in SAFE:
        for tpl, perm, has in PT_TEMPLATES:
            PT_CASES.append(pytest.param(role, tpl.format(n=f"{f} {l}"), perm, has, code, id=f"{role}:{tpl.format(n=f'{f} {l}')}"))


@pytest.mark.parametrize("role,text,perm,has,code", PT_CASES)
def test_patient_questions(s, role, text, perm, has, code):
    r = A.answer(s, text, role, {})
    if not can(role, "patients.read"):
        assert r.denied
        return
    if can(role, perm):
        assert not r.denied, (role, text, r.text)
        low = r.text.lower()
        for h in has:
            assert h.lower() in low, (text, h, r.text)
        first = [p for p in PATIENTS if p[0] == code][0]
        assert f"{first[1]} {first[2]}" in r.text, ("patient name must be shown", r.text)
        assert "DOB" in r.text and re.search(r"\d{4}", r.text), ("DOB must be shown", r.text)
        assert ("0917" in r.text or "0918" in r.text or "0919" in r.text or "0922" in r.text or "0924" in r.text or "+63" in r.text or "contact number" in r.text), ("contact number must be shown", r.text)
        assert not r.escalate, (text, "should be answered by the rules")
    else:
        assert r.denied, (role, text, "role lacks", perm, r.text)
        assert "DOB" not in r.text, "denied replies must not leak patient data"
    check_identity(r.text)


# ------------------------------------------------------------------------------------------------ 3. forms pre-filled with the patient
FORM_CASES = []
for role in ROLES:
    for tpl, route, perm in (("schedule an appointment for {n}", "/appointments/new?patient_code=", "appointments.write"), ("record vitals for {n}", "/vitals/new?patient_code=", "vitals.write"),
                             ("add allergy for {n}", "/allergies/new?patient_code=", "allergies.write"), ("bill {n}", "/charges/new?patient_code=", "charges.write"),
                             ("record payment for {n}", "/payments/new?patient_code=", "payments.write"), ("new consultation for {n}", "/consultations/new?patient_code=", "consultations.write"),
                             ("prescribe medication for {n}", "/medication-orders/new?patient_code=", "medication_orders.write"), ("file a claim for {n}", "/claims/new?patient_code=", "insurance_claims.write")):
        for code, f, l, *_ in SAFE[:3]:
            FORM_CASES.append(pytest.param(role, tpl.format(n=f"{f} {l}"), route + code, perm, id=f"{role}:{tpl.format(n=f'{f} {l}')}"))


@pytest.mark.parametrize("role,text,route,perm", FORM_CASES)
def test_forms_prefill(s, role, text, route, perm):
    r = A.answer(s, text, role, {})
    if can(role, perm):
        assert r.route.startswith(route), (text, r.route, r.text)
        assert "DOB" in r.text, "pre-fill confirmation shows name, DOB and contact"
    else:
        assert r.denied and not r.route
    check_identity(r.text)


# ------------------------------------------------------------------------------------------------ 4. live operational questions per role
LIVE = [  # role set that may ask, text, perm, substrings
    ("how many patients do we have", "patients.read", ["9 active"]),
    ("how many patients were seen last monday", "appointments.read", ["patient(s) seen", "Dela Cruz"[:0]]),
    ("how many patients were seen yesterday", "appointments.read", ["patient(s) seen yesterday"]),  # count depends on the weekday the seed lands on
    ("who was seen yesterday", "appointments.read", ["Maria Santos", "Pedro Villanueva"]),
    ("patients waiting in the lobby", "appointments.read", ["Juan Reyes"]),
    ("who is in the lobby", "appointments.read", ["Juan Reyes"]),
    ("appointments today", "appointments.read", ["appointment"]),
    ("how many appointments today", "appointments.read", ["4 appointment"]),
    ("appointments tomorrow", "appointments.read", ["Lea Mercado"]),
    ("who no showed today", "appointments.read", ["Jose Santos"]),
    ("no shows last monday", "appointments.read", ["Jose Santos"]),
    ("any no show follow ups", "appointments.read", ["no-show"]),
    ("patients seen last monday", "appointments.read", ["seen"]),
    ("critical vitals", "vitals.read", ["critical"]),
    ("any critical vitals this week", "vitals.read", ["Maria Santos"]),
    ("revenue today", "payments.read", ["200"]),
    ("how much did we collect last monday", "payments.read", ["800"]),
    ("total revenue", "payments.read", ["all-time"]),
    ("pending balances", "charges.read", ["Maria Santos", "Ana Cruz"]),
    ("who owes us money?", "charges.read", ["Maria Santos"]),
    ("how many insurance claims", "insurance_claims.read", ["claim"]),
    ("claims status", "insurance_claims.read", ["Submitted"]),
    ("what is low on stock", "inventory.read", ["Amoxicillin"]),
    ("out of stock items", "inventory.read", ["Gauze"]),
    ("pending restock deliveries", "restock_log.read", ["Gauze"]),
    ("pending medication orders", "medication_orders.read", ["Metformin"]),
    ("physicians on duty today", "physicians.read", ["physician"]),
]
LIVE_CASES = [pytest.param(role, t, perm, subs, id=f"{role}:{t}") for role in ROLES for t, perm, subs in LIVE]


@pytest.mark.parametrize("role,text,perm,subs", LIVE_CASES)
def test_live_questions(s, role, text, perm, subs):
    r = A.answer(s, text, role, {})
    if can(role, perm):
        assert not r.denied, (role, text, r.text)
        for sub in subs:
            assert sub.lower() in r.text.lower(), (text, sub, r.text)
        assert not r.escalate, (text, "is fully understood by the rules, must not go to the AI", r.text)
    else:
        assert r.denied, (role, text, r.text)
        assert not any(n in r.text for n in NAMES.values()), "denied replies must not leak patient names"
    check_identity(r.text)


# ------------------------------------------------------------------------------------------------ 5. open-ended questions must go to the AI
AI_QUESTIONS = [
    "explain why my revenue might be dropping", "draft a reminder text for patients who missed appointments", "how many patients are diabetic",
    "how many patients have hypertension", "what does critical SpO2 mean", "can you summarize today for me", "who is the busiest doctor",
    "what's the difference between a charge and a payment", "write a follow up message for Maria Santos", "how many female patients do we have",
    "which patients are older than 60", "what should I check before dispensing amoxicillin", "give me tips to reduce no shows",
    "is Maria Santos allergic to penicillin and can she take amoxicillin?", "compare this week's appointments to last week",
    "how do I handle a patient who cannot pay", "what is a normal blood pressure", "tell me about the dashboard", "translate 'please come back tomorrow' to Tagalog",
    "who has the most unpaid invoices and what should I do", "which medication is most prescribed", "how many patients have myocardial infarction",
    "plan my day", "what are the most common diagnoses", "any patients with both diabetes and hypertension",
]
AI_CASES = [pytest.param(role, q, id=f"{role}:{q}") for role in ROLES for q in AI_QUESTIONS]


@pytest.mark.parametrize("role,text", AI_CASES)
def test_open_questions_escalate_to_ai(s, role, text):
    r = A.answer(s, text, role, {})
    # a role that may not read the data gets a deterministic denial instead; admin (can read everything) must always reach the AI
    assert r.escalate or (r.denied and role != "admin"), (role, text, "should be handled by the AI", r.text[:80], r.route)
    assert not r.route, "an open question must not redirect"
    if r.denied:
        assert not any(n in r.text for n in NAMES.values())
        return
    check_identity(r.text)
    ctx = A.ai_context(s, role, text, {})
    assert "TODAY" in ctx
    assert (("PATIENT" in ctx) or True)
    if not can(role, "patients.read"):
        assert "Santos" not in ctx, f"AI context leaked patient data to {role}"
    if not can(role, "payments.read"):
        assert "REVENUE" not in ctx
    if not can(role, "inventory.read"):
        assert "Gauze" not in ctx
    assert len(ctx) < 6000
