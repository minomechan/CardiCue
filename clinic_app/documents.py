# Copyright (c) 2026 Frances Angelica V. Tomales. All rights reserved.
# This source code is for educational/portfolio use only.
# Commercial use is strictly prohibited without written permission.
"""Printable PDF documents: payment receipts, patient statements of account and e-prescriptions.

Each document has two halves so it can be tested without a database or a browser:
  gather_*(session, code) -> dict | str   reads the DB; returns a plain dict, or an error message string
  render_*(data)          -> bytes        pure function: dict in, PDF bytes out
"""
import io
import os
from datetime import date, timedelta
from decimal import Decimal

from reportlab.lib import colors
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import HRFlowable, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
from sqlmodel import select
from xml.sax.saxutils import escape

from .lookups import active_allergies, patient_balance
from .models import (Appointment, Charge, Consultation, MedicationOrder, Patient, Payment, Physician, Service, Vitals)
from .utils import CLINIC, age_from_dob, describe_vitals, full_name

NAVY = colors.HexColor("#14284B")
BLUE = colors.HexColor("#1F6FEB")
GREY = colors.HexColor("#6B7A99")
LIGHT = colors.HexColor("#EAF2FD")

# --------------------------------------------------------------------------- fonts -------------
_FONT_CANDIDATES = [
    ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
    ("C:/Windows/Fonts/arial.ttf", "C:/Windows/Fonts/arialbd.ttf"),
    ("C:/Windows/Fonts/segoeui.ttf", "C:/Windows/Fonts/segoeuib.ttf"),
    ("/Library/Fonts/Arial Unicode.ttf", "/Library/Fonts/Arial Unicode.ttf"),
    ("/System/Library/Fonts/Supplemental/Arial.ttf", "/System/Library/Fonts/Supplemental/Arial Bold.ttf"),
]
_fonts: tuple[str, str, str] | None = None


def _setup_fonts() -> tuple[str, str, str]:
    """Return (regular, bold, peso_symbol). Uses a TTF that has the peso glyph, else Helvetica and 'PHP '."""
    global _fonts
    if _fonts:
        return _fonts
    for reg, bold in _FONT_CANDIDATES:
        if os.path.exists(reg) and os.path.exists(bold):
            try:
                f = TTFont("CC-Regular", reg)
                if ord("₱") not in f.face.charToGlyph:
                    continue
                pdfmetrics.registerFont(f)
                pdfmetrics.registerFont(TTFont("CC-Bold", bold))
                _fonts = ("CC-Regular", "CC-Bold", "₱")
                return _fonts
            except Exception:  # unreadable font file: try the next candidate
                continue
    _fonts = ("Helvetica", "Helvetica-Bold", "PHP ")
    return _fonts


def money(v) -> str:
    peso = _setup_fonts()[2]
    d = Decimal(str(v or 0))
    return f"-{peso}{abs(d):,.2f}" if d < 0 else f"{peso}{d:,.2f}"


def _styles():
    reg, bold, _ = _setup_fonts()
    return {
        "body": ParagraphStyle("body", fontName=reg, fontSize=9.5, leading=13, textColor=NAVY),
        "small": ParagraphStyle("small", fontName=reg, fontSize=8, leading=10.5, textColor=GREY),
        "right": ParagraphStyle("right", fontName=reg, fontSize=9.5, leading=13, textColor=NAVY, alignment=TA_RIGHT),
        "bold": ParagraphStyle("bold", fontName=bold, fontSize=9.5, leading=13, textColor=NAVY),
        "h1": ParagraphStyle("h1", fontName=bold, fontSize=18, leading=22, textColor=NAVY),
        "h2": ParagraphStyle("h2", fontName=bold, fontSize=11, leading=14, textColor=BLUE, spaceBefore=10, spaceAfter=4),
        "alert": ParagraphStyle("alert", fontName=bold, fontSize=9.5, leading=13, textColor=colors.HexColor("#B42318")),
        "stamp": ParagraphStyle("stamp", fontName=bold, fontSize=10, leading=13, textColor=colors.HexColor("#B42318")),
    }


def P(text, style):
    return Paragraph(escape(str(text if text is not None else "")).replace("\n", "<br/>"), style)


def builder(gather, render):
    """Combine a gather_* and render_* pair into build(session, code) -> bytes | error message."""
    def build(s, code: str):
        d = gather(s, code)
        return d if isinstance(d, str) else render(d)
    return build


# --------------------------------------------------------------------------- shared layout -----
def _header(story, st, title: str, doc_no: str, doc_date: str):
    left = [P(CLINIC["name"], st["h1"]), P(CLINIC["address"], st["small"]),
            P(f"{CLINIC['phone']}  ·  {CLINIC['email']}", st["small"])]
    right = [P(title.upper(), ParagraphStyle("t", parent=st["bold"], fontSize=13, leading=18, alignment=TA_RIGHT, textColor=BLUE)),
             P(f"No. {doc_no}", st["right"]), P(f"Date: {doc_date}", st["right"])]
    t = Table([[left, right]], colWidths=[105 * mm, 75 * mm])
    t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0),
                           ("RIGHTPADDING", (0, 0), (-1, -1), 0)]))
    story += [t, Spacer(1, 4), HRFlowable(width="100%", thickness=1.2, color=BLUE), Spacer(1, 6)]


def _kv_block(story, st, rows: list[tuple[str, str]]):
    t = Table([[P(k, st["small"]), P(v, st["body"])] for k, v in rows], colWidths=[32 * mm, 148 * mm])
    t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0),
                           ("TOPPADDING", (0, 0), (-1, -1), 1.5), ("BOTTOMPADDING", (0, 0), (-1, -1), 1.5)]))
    story.append(t)


def _grid(story, st, header: list[str], rows: list[list], widths: list[float], right_cols=(), total_rows=0):
    reg, bold, _ = _setup_fonts()
    data = [[P(h, ParagraphStyle("h", parent=st["bold"], textColor=colors.white,
                                 alignment=TA_RIGHT if i in right_cols else 0)) for i, h in enumerate(header)]]
    for r in rows:
        data.append([P(c, st["right"] if i in right_cols else st["body"]) for i, c in enumerate(r)])
    t = Table(data, colWidths=[w * mm for w in widths], repeatRows=1)
    style = [("BACKGROUND", (0, 0), (-1, 0), NAVY), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
             ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F6F9FE")]),
             ("LINEBELOW", (0, 0), (-1, -1), 0.25, colors.HexColor("#D5DEEE")),
             ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4)]
    if total_rows:
        style.append(("BACKGROUND", (0, len(data) - total_rows), (-1, -1), LIGHT))
    t.setStyle(TableStyle(style))
    story.append(t)


def _footer(canvas, doc):
    canvas.saveState()
    canvas.setFont(_setup_fonts()[0], 7.5)
    canvas.setFillColor(GREY)
    canvas.drawString(15 * mm, 10 * mm, f"{CLINIC['name']} · Generated {date.today().isoformat()} · Confidential patient information")
    canvas.drawRightString(195 * mm, 10 * mm, f"Page {doc.page}")
    canvas.restoreState()


def _build(story, title: str) -> bytes:
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=15 * mm, rightMargin=15 * mm, topMargin=14 * mm,
                            bottomMargin=18 * mm, title=title, author=CLINIC["name"])
    doc.build(story, onFirstPage=_footer, onLaterPages=_footer)
    return buf.getvalue()


def _patient_dict(p: Patient) -> dict:
    return {"code": p.code, "name": full_name(p.first_name, p.middle_name, p.last_name), "age": age_from_dob(p.dob),
            "gender": p.gender, "phone": p.phone, "address": p.address, "dob": str(p.dob)}


# --------------------------------------------------------------------------- receipt -----------
def gather_receipt(s, code: str):
    pay = s.exec(select(Payment).where(Payment.code == code)).first()
    if not pay:
        return f"Payment {code} not found."
    if pay.status != "Paid":
        return f"A receipt can only be issued for a Paid payment ({code} is {pay.status})."
    pat = s.exec(select(Patient).where(Patient.code == pay.patient_code)).first()
    if not pat:
        return f"Patient {pay.patient_code} not found."
    lines = []
    if pay.appointment_code:
        svc = {x.code: x.name for x in s.exec(select(Service)).all()}
        for c in s.exec(select(Charge).where(Charge.appointment_code == pay.appointment_code, Charge.status == "Active")).all():
            lines.append({"description": svc.get(c.service_code, c.service_code), "qty": c.quantity,
                          "unit_price": str(c.unit_price), "total": str(Decimal(str(c.unit_price)) * c.quantity)})
    return {"number": pay.code, "date": str(pay.date), "patient": _patient_dict(pat), "appointment": pay.appointment_code,
            "amount": str(pay.amount), "method": pay.method, "lines": lines,
            "balance": str(patient_balance(s, pay.patient_code))}


def render_receipt(d: dict) -> bytes:
    st = _styles()
    story: list = []
    _header(story, st, "Official Receipt", d["number"], d["date"])
    p = d["patient"]
    _kv_block(story, st, [("Received from", f"{p['name']} ({p['code']})"), ("Address", p["address"] or "—"),
                          ("Appointment", d["appointment"] or "—"), ("Payment method", d["method"])])
    story.append(P("Details", st["h2"]))
    if d["lines"]:
        rows = [[ln["description"], ln["qty"], money(ln["unit_price"]), money(ln["total"])] for ln in d["lines"]]
        _grid(story, st, ["Service", "Qty", "Unit price", "Amount"], rows, [90, 15, 37, 38], right_cols=(1, 2, 3))
        story.append(Spacer(1, 6))
    summary = [["Amount received", money(d["amount"])], ["Remaining balance on account", money(d["balance"])]]
    t = Table([[P(a, st["bold"]), P(b, ParagraphStyle("r", parent=st["bold"], alignment=TA_RIGHT))] for a, b in summary],
              colWidths=[120 * mm, 60 * mm])
    t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), LIGHT), ("TOPPADDING", (0, 0), (-1, -1), 5),
                           ("BOTTOMPADDING", (0, 0), (-1, -1), 5)]))
    story += [t, Spacer(1, 26), HRFlowable(width=60 * mm, thickness=0.6, color=NAVY, hAlign="RIGHT"),
              P("Authorized signature / cashier", st["small"]), Spacer(1, 8),
              P("This receipt acknowledges payment received. Please keep it for your records.", st["small"])]
    return _build(story, f"Receipt {d['number']}")


# --------------------------------------------------------------------------- statement ---------
def gather_statement(s, code: str):
    pat = s.exec(select(Patient).where(Patient.code == code)).first()
    if not pat:
        return f"Patient {code} not found."
    svc = {x.code: x.name for x in s.exec(select(Service)).all()}
    entries = []
    for c in s.exec(select(Charge).where(Charge.patient_code == code, Charge.status == "Active")).all():
        amt = Decimal(str(c.unit_price)) * c.quantity
        entries.append({"date": str(c.date), "ref": c.code, "text": f"{svc.get(c.service_code, c.service_code)} × {c.quantity}",
                        "charge": str(amt), "payment": ""})
    for pay in s.exec(select(Payment).where(Payment.patient_code == code)).all():
        if pay.status == "Paid":
            entries.append({"date": str(pay.date), "ref": pay.code, "text": f"Payment ({pay.method})", "charge": "",
                            "payment": str(pay.amount)})
    entries.sort(key=lambda e: (e["date"], e["ref"]))
    return {"patient": _patient_dict(pat), "entries": entries, "date": date.today().isoformat(),
            "balance": str(patient_balance(s, code)),
            "pending": str(sum((Decimal(str(x.amount)) for x in s.exec(
                select(Payment).where(Payment.patient_code == code, Payment.status == "Pending")).all()), Decimal("0.00")))}


def render_statement(d: dict) -> bytes:
    st = _styles()
    story: list = []
    p = d["patient"]
    _header(story, st, "Statement of Account", p["code"], d["date"])
    _kv_block(story, st, [("Patient", f"{p['name']} ({p['code']})"), ("Address", p["address"] or "—"), ("Phone", p["phone"])])
    story.append(P("Charges and payments", st["h2"]))
    run = Decimal("0.00")
    rows = []
    for e in d["entries"]:
        run += Decimal(e["charge"] or 0) - Decimal(e["payment"] or 0)
        rows.append([e["date"], e["ref"], e["text"], money(e["charge"]) if e["charge"] else "",
                     money(e["payment"]) if e["payment"] else "", money(run)])
    if not rows:
        story.append(P("No charges or payments recorded.", st["body"]))
    else:
        _grid(story, st, ["Date", "Ref", "Description", "Charge", "Payment", "Balance"], rows, [26, 20, 50, 28, 28, 28],
              right_cols=(3, 4, 5))
    bal = Decimal(d["balance"])
    story += [Spacer(1, 10)]
    t = Table([[P("Outstanding balance" if bal > 0 else "Account credit" if bal < 0 else "Balance", st["bold"]),
                P(money(abs(bal)), ParagraphStyle("r", parent=st["bold"], alignment=TA_RIGHT, fontSize=12))]],
              colWidths=[120 * mm, 60 * mm])
    t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), LIGHT), ("TOPPADDING", (0, 0), (-1, -1), 6),
                           ("BOTTOMPADDING", (0, 0), (-1, -1), 6)]))
    story.append(t)
    if Decimal(d["pending"]) > 0:
        story += [Spacer(1, 4), P(f"Payments recorded as Pending ({money(d['pending'])}) are not deducted until marked Paid.", st["small"])]
    return _build(story, f"Statement {p['code']}")


# --------------------------------------------------------------------------- prescription ------
def gather_prescription(s, code: str):
    con = s.exec(select(Consultation).where(Consultation.code == code)).first()
    if not con:
        return f"Consultation {code} not found."
    orders = [o for o in s.exec(select(MedicationOrder).where(MedicationOrder.consultation_code == code)).all()
              if o.status != "Cancelled"]
    if not orders:
        return f"{code} has no active medication orders to put on a prescription."
    pat = s.exec(select(Patient).where(Patient.code == con.patient_code)).first()
    doc = s.exec(select(Physician).where(Physician.code == con.physician_code)).first()
    vit = s.exec(select(Vitals).where(Vitals.appointment_code == con.appointment_code)).first() if con.appointment_code else None
    return {"number": f"RX-{con.code}", "date": str(con.date), "patient": _patient_dict(pat),
            "physician": {"name": f"Dr. {full_name(doc.first_name, doc.middle_name, doc.last_name)}" if doc else con.physician_code,
                          "specialization": doc.specialization if doc else "", "phone": doc.phone if doc else ""},
            "diagnosis": con.diagnosis, "vitals": describe_vitals(vit) if vit else "",
            "allergies": [f"{a.allergen} ({a.severity})" for a in active_allergies(s, con.patient_code)],
            "items": [{"code": o.code, "medication": o.medication, "dosage": o.dosage, "quantity": o.quantity,
                       "instructions": o.instructions} for o in orders]}


def render_prescription(d: dict) -> bytes:
    st = _styles()
    story: list = []
    p = d["patient"]
    _header(story, st, "Prescription", d["number"], d["date"])
    _kv_block(story, st, [("Patient", f"{p['name']} ({p['code']})"), ("Age / Sex", f"{p['age']} / {p['gender']}"),
                          ("Address", p["address"] or "—"), ("Diagnosis", d["diagnosis"] or "—")]
              + ([("Vitals", d["vitals"])] if d["vitals"] else []))
    story.append(Spacer(1, 4))
    if d["allergies"]:
        story.append(P("ALLERGIES: " + "; ".join(d["allergies"]), st["alert"]))
    else:
        story.append(P("Allergies: none recorded", st["small"]))
    story.append(P("Rx", ParagraphStyle("rx", parent=st["h1"], fontSize=24, leading=28, textColor=BLUE, spaceBefore=8, spaceAfter=4)))
    rows = [[str(i), it["medication"], it["dosage"], str(it["quantity"]), it["instructions"] or "—"]
            for i, it in enumerate(d["items"], 1)]
    _grid(story, st, ["#", "Medication", "Dosage", "Qty", "Instructions"], rows, [8, 50, 42, 14, 66], right_cols=(3,))
    ph = d["physician"]
    story += [Spacer(1, 40), HRFlowable(width=70 * mm, thickness=0.6, color=NAVY, hAlign="RIGHT"),
              P(ph["name"], ParagraphStyle("pn", parent=st["bold"], alignment=TA_RIGHT)),
              P(ph["specialization"], ParagraphStyle("ps", parent=st["small"], alignment=TA_RIGHT)),
              P("PRC License No.: ____________________", ParagraphStyle("pl", parent=st["small"], alignment=TA_RIGHT)),
              Spacer(1, 10),
              P("Valid only with the physician's signature. Do not substitute without consulting the prescriber.", st["small"])]
    return _build(story, f"Prescription {d['number']}")


# --------------------------------------------------------------------------- medical certificate ---
def gather_medcert(s, code: str, opts: dict | None = None):
    """Medical certificate for a consultation. opts: purpose (str), rest_days (int), remarks (str)."""
    opts = opts or {}
    con = s.exec(select(Consultation).where(Consultation.code == code)).first()
    if not con:
        return f"Consultation {code} not found."
    pat = s.exec(select(Patient).where(Patient.code == con.patient_code)).first()
    if not pat:
        return f"Patient {con.patient_code} not found."
    doc = s.exec(select(Physician).where(Physician.code == con.physician_code)).first()
    appt = s.exec(select(Appointment).where(Appointment.code == con.appointment_code)).first() if con.appointment_code else None
    return {"number": f"MC-{con.code}", "date": date.today().isoformat(), "seen_on": str(con.date), "patient": _patient_dict(pat),
            "physician": {"name": f"Dr. {full_name(doc.first_name, doc.middle_name, doc.last_name)}" if doc else con.physician_code,
                          "specialization": doc.specialization if doc else ""},
            "reason": appt.reason if appt else "", "diagnosis": con.diagnosis, "purpose": (opts.get("purpose") or "").strip(),
            "rest_days": max(0, int(opts.get("rest_days") or 0)), "remarks": (opts.get("remarks") or "").strip()}


def render_medcert(d: dict) -> bytes:
    st = _styles()
    story: list = []
    p = d["patient"]
    _header(story, st, "Medical Certificate", d["number"], d["date"])
    body = ParagraphStyle("mcbody", parent=st["body"], fontSize=11, leading=18)
    story += [Spacer(1, 14), P("TO WHOM IT MAY CONCERN:", st["bold"]), Spacer(1, 10)]
    sex = f", {p['gender'].lower()}" if p.get("gender") else ""
    age = f", {p['age']} years old" if p.get("age") not in (None, "") else ""
    story.append(P(f"This is to certify that {p['name']}{age}{sex}, of {p['address'] or 'address on file'}, was seen and examined "
                   f"at {CLINIC['name']} on {d['seen_on']}.", body))
    story += [Spacer(1, 8), P("Diagnosis / clinical impression:", st["bold"]), P(d["diagnosis"] or "—", body)]
    if d["rest_days"]:
        end = date.fromisoformat(d["seen_on"]) + timedelta(days=d["rest_days"] - 1)
        story += [Spacer(1, 8), P(f"The patient is advised {d['rest_days']} day(s) of rest, from {d['seen_on']} to {end.isoformat()}.", body)]
    if d["remarks"]:
        story += [Spacer(1, 8), P("Remarks:", st["bold"]), P(d["remarks"], body)]
    story += [Spacer(1, 8), P("This certificate is issued upon the patient's request" + (f" for {d['purpose']}" if d["purpose"] else "")
                              + " and is not valid for medico-legal purposes.", body)]
    ph = d["physician"]
    story += [Spacer(1, 50), HRFlowable(width=70 * mm, thickness=0.6, color=NAVY, hAlign="RIGHT"),
              P(ph["name"], ParagraphStyle("mpn", parent=st["bold"], alignment=TA_RIGHT)),
              P(ph["specialization"], ParagraphStyle("mps", parent=st["small"], alignment=TA_RIGHT)),
              P("PRC License No.: ____________________", ParagraphStyle("mpl", parent=st["small"], alignment=TA_RIGHT)),
              Spacer(1, 10), P("Valid only with the physician's signature and the clinic's dry seal.", st["small"])]
    return _build(story, f"Medical Certificate {d['number']}")
