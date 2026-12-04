# Copyright (c) 2026 Frances Angelica V. Tomales. All rights reserved.
# This source code is for educational/portfolio use only.
# Commercial use is strictly prohibited without written permission.
"""Payments."""
from datetime import date
from decimal import Decimal
from typing import ClassVar

import reflex as rx
from sqlmodel import select

from ..documents import builder, gather_receipt, render_receipt
from ..lookups import claim_estimate, coverage_for, coverage_split_lines, label_to_code, line_pct
from datetime import datetime, timezone

from ..models import Appointment, Charge, InsuranceClaim, InsurancePlan, InsuranceRule, Patient, Payment, Service
from ..spec import C, F, ModuleCfg, QA
from ..utils import fmt_date, fmt_money, has_permission, parse_date, to_decimal, today_str
from .clinical import _decorate_appt
from .crud import CrudMixin, next_code

METHODS = ["Cash", "GCash", "Maya", "Credit Card", "Debit Card", "Bank Transfer", "HMO"]
PAY_STATUSES = ["Paid", "Pending", "Refunded"]
CHARGE_STATUSES = ["Active", "Voided"]
# Appointment visit type -> catalog service that supplies the base price of the charge.
VISIT_TYPE_SERVICE = {"Consultation": "General Consultation", "Follow-up": "Follow-up Visit",
                      "Physical Examination": "General Check-up", "Walk-in": "General Consultation", "Procedure": "Minor Dermatologic Procedure"}
SERVICE_CATEGORIES = ["Consultation", "Procedure", "Cardiac Test", "Laboratory", "Imaging", "Medication", "Other"]


class ServiceState(CrudMixin, rx.State):
    CFG: ClassVar[ModuleCfg] = ModuleCfg(
        model=Service, prefix="SVC", singular="Service", plural="Services", route="/services", icon="tag", page_title="Service Catalog",
        subtitle="The clinic's price catalog - every billable consultation, test and procedure with its standard fee.",
        search_placeholder="Search service name or category...", filter_key="category", filter_all="All Categories",
        filter_options=SERVICE_CATEGORIES, default_sort="code", add_label="Add Service", noun="services", noun_one="service",
        helper_text="Charges pick their amount from this catalog. Changing a price here does not alter charges already billed.",
        search_keys=["code", "name", "category", "status"],
        fields=[F("name", "Service Name", required=True, maxlen=80, full=True, placeholder="e.g. 12-lead ECG"),
                F("category", "Category", "select", required=True, options=SERVICE_CATEGORIES, default="Consultation"),
                F("price", "Standard Price (₱)", "number", required=True, dtype="decimal", min=0, max=1_000_000, placeholder="0.00"),
                F("status", "Status", "select", required=True, options=["Active", "Inactive"], default="Active")],
        cols=[C("code", "ID", "bold"), C("name", "Service"), C("category", "Category"),
              C("price_disp", "Price", sort_key="price_sort", align="right"), C("status", "Status", "badge")])

    def _decorate(self, row, raw, ctx):
        row["price_disp"] = fmt_money(raw["price"])
        row["price_sort"] = f"{Decimal(str(raw['price'])):012.2f}"

    def _validate_extra(self, s, data, editing):
        dup = s.exec(select(Service).where(Service.name == data["name"])).first()
        return {"name": f"'{data['name']}' is already in the catalog ({dup.code})"} if dup and dup.code != editing else {}

    def _before_delete(self, s, obj):
        n = len(s.exec(select(Charge).where(Charge.service_code == obj.code)).all())
        return (f"Cannot delete {obj.code}: {n} charge(s) were billed with it. Set the service to Inactive instead.") if n else ""


PLAN_TYPES = ["HMO", "PhilHealth", "Private Insurance", "Corporate / Employer"]


class InsuranceState(CrudMixin, rx.State):
    CFG: ClassVar[ModuleCfg] = ModuleCfg(
        model=InsurancePlan, prefix="INS", singular="Insurance Plan", plural="Insurance Plans", route="/insurance", icon="shield-plus",
        page_title="Insurance Plans",
        subtitle="HMOs and insurers the clinic accepts: the share they cover and the fixed co-pay the patient still pays.",
        search_placeholder="Search insurer or plan type...", filter_key="plan_type", filter_all="All Types", filter_options=PLAN_TYPES,
        add_label="Add Insurance Plan", status_key="status", noun="plans", noun_one="plan",
        helper_text="Click a plan to see its coverage rules and claims. Link a patient to a plan on their record (plan, member ID, valid until): "
                    "charges then show what the insurer covers and what the patient pays (co-pay first, then the coverage % of the rest).",
        view_actions=[QA("Add coverage rule", "list-plus", "/coverage-rules/new", {"plan_code": "code"}),
                      QA("Manage rules", "list-checks", "/coverage-rules", {"q": "code"}, page=True)],
        history_title="Coverage rules & claims",
        search_keys=["code", "name", "plan_type"],
        fields=[F("name", "Insurer / Plan Name", required=True, maxlen=80, full=True, placeholder="e.g. Maxicare Prime"),
                F("plan_type", "Type", "select", required=True, options=PLAN_TYPES, default="HMO"),
                F("coverage_pct", "Coverage (%)", "number", required=True, dtype="int", min=0, max=100, default="80"),
                F("copay", "Co-pay per charge (₱)", "number", required=True, dtype="decimal", min=0, max=100_000, default="0"),
                F("status", "Status", "select", required=True, options=["Active", "Inactive"], default="Active")],
        cols=[C("code", "ID", "bold"), C("name", "Insurer / Plan"), C("plan_type", "Type"), C("coverage_disp", "Coverage", sort_key="coverage_pct", align="right"),
              C("copay_disp", "Co-pay", sort_key="copay_sort", align="right"), C("members", "Patients", align="right"), C("status", "Status", "badge")])

    def _decorate(self, row, raw, ctx):
        row["coverage_disp"] = f"{int(raw['coverage_pct'])}%"
        row["copay_disp"] = fmt_money(raw["copay"]) if Decimal(str(raw["copay"])) > 0 else "—"
        row["copay_sort"] = f"{Decimal(str(raw['copay'])):012.2f}"
        row["members"] = str(sum(1 for v in ctx["info"]["patient_ins"].values() if v["plan"] == raw["code"]))

    def _view_extra(self, s, code, ctx):
        claims = s.exec(select(InsuranceClaim).where(InsuranceClaim.plan_code == code)).all()
        open_ = [c for c in claims if c.status in ("Draft", "Submitted", "Approved")]
        n_rules = len(ctx["info"]["rules"].get(code, {}))
        return [{"label": "Enrolled patients", "value": str(sum(1 for v in ctx["info"]["patient_ins"].values() if code in (v["plan"], v["plan2"])))},
                {"label": "Coverage rules", "value": f"{n_rules} special rule(s)" if n_rules else "None: the default coverage applies to every service"},
                {"label": "Open claims", "value": f"{len(open_)} · expected {fmt_money(sum((Decimal(str(c.expected_amount)) for c in open_), Decimal('0')))}"}]

    def _history(self, s, code, ctx):
        """The plan's coverage rules and latest claims, shown in the detail popup so the plan reads as one record."""
        out = []
        for r in s.exec(select(InsuranceRule).where(InsuranceRule.plan_code == code)).all():
            cov = "Not covered" if int(r.coverage_pct) == 0 else f"{int(r.coverage_pct)}% covered"
            out.append({"kind": "Coverage rule", "date": r.created_at.date().isoformat(), "text": f"{r.code} · {r.category} · {cov}" + (f" · {r.notes}" if r.notes else "")})
        for c in s.exec(select(InsuranceClaim).where(InsuranceClaim.plan_code == code)).all():
            out.append({"kind": "Claim", "date": str(c.claim_date), "text": f"{c.code} · {ctx['short']['patient'].get(c.patient_code, c.patient_code)} · "
                        f"{c.status} · billed {fmt_money(c.billed_amount)} · expected {fmt_money(c.expected_amount)}"})
        rules = sorted((h for h in out if h["kind"] == "Coverage rule"), key=lambda h: h["text"])
        claims = sorted((h for h in out if h["kind"] == "Claim"), key=lambda h: h["date"], reverse=True)[:15]
        return [{**h, "date": fmt_date(h["date"])} for h in rules + claims]

    def _validate_extra(self, s, data, editing):
        dup = s.exec(select(InsurancePlan).where(InsurancePlan.name == data["name"])).first()
        return {"name": f"'{data['name']}' is already listed ({dup.code})"} if dup and dup.code != editing else {}

    def _before_delete(self, s, obj):
        n = len(s.exec(select(Patient).where(Patient.insurance_plan_code == obj.code)).all())
        return f"Cannot delete {obj.code}: {n} patient(s) are enrolled in it. Set the plan to Inactive instead." if n else ""


SERVICE_CATS = SERVICE_CATEGORIES


class CoverageRuleState(CrudMixin, rx.State):
    CFG: ClassVar[ModuleCfg] = ModuleCfg(
        model=InsuranceRule, prefix="CR", singular="Coverage Rule", plural="Coverage Rules", route="/coverage-rules", icon="list-checks",
        page_title="Coverage Rules",
        subtitle="Per-service exceptions to a plan's default coverage: e.g. Laboratory 100%, Imaging 60%, Medication not covered (0%).",
        search_placeholder="Search plan or category...", filter_key="category", filter_all="All Categories", filter_options=SERVICE_CATS,
        add_label="Add Coverage Rule", noun="rules", noun_one="rule", default_sort="plan_code",
        helper_text="A rule replaces the plan's default coverage % for one service category. Categories without a rule use the plan default. "
                    "Use 0% for services the plan does not cover.",
        search_keys=["code", "plan_code_name", "category", "notes"],
        fields=[F("plan_code", "Insurance Plan", "ref", required=True, ref="insurance"),
                F("category", "Service Category", "select", required=True, options=SERVICE_CATS),
                F("coverage_pct", "Coverage (%)", "number", required=True, dtype="int", min=0, max=100),
                F("notes", "Notes", "textarea", full=True, maxlen=300, placeholder="e.g. needs doctor's request, annual limit")],
        cols=[C("code", "ID", "bold"), C("plan_code_name", "Insurance Plan"), C("category", "Service Category"),
              C("coverage_disp", "Coverage", sort_key="coverage_pct", align="right"), C("notes", "Notes")])

    def _decorate(self, row, raw, ctx):
        row["coverage_disp"] = "Not covered" if int(raw["coverage_pct"]) == 0 else f"{int(raw['coverage_pct'])}%"

    def _validate_extra(self, s, data, editing):
        dup = s.exec(select(InsuranceRule).where(InsuranceRule.plan_code == data["plan_code"], InsuranceRule.category == data["category"])).first()
        return {"category": f"{data['category']} already has a rule for this plan ({dup.code}). Edit that one."} if dup and dup.code != editing else {}


CLAIM_STATUSES = ["Draft", "Submitted", "Approved", "Denied", "Paid"]
CLAIM_RANKS = ["Primary", "Secondary"]


def _dec(v) -> Decimal | None:
    try:
        return Decimal(str(v)) if str(v or "").strip() != "" else None
    except Exception:
        return None


class ClaimState(CrudMixin, rx.State):
    CFG: ClassVar[ModuleCfg] = ModuleCfg(
        model=InsuranceClaim, prefix="CLM", singular="Insurance Claim", plural="Insurance Claims", route="/claims", icon="file-check",
        page_title="Insurance Claims",
        subtitle="Bill the insurer for a visit and track it from Draft to Paid. A Paid claim posts an HMO payment, so the patient's balance drops.",
        search_placeholder="Search by patient, insurer, ID...", filter_key="status", filter_all="All Statuses", filter_options=CLAIM_STATUSES,
        default_sort="claim_date", default_desc=True, add_label="New Claim",  # no status_key: a one-click status change would skip the Paid / payment-posting rules
        noun="claims", noun_one="claim",
        status_severity={"Denied": "red", "Submitted": "amber", "Approved": "green", "Paid": "green"},
        helper_text="Pick the patient, then the visit. The insurer and the billed / expected amounts fill in from the patient's coverage and the "
                    "charges on that visit (plan rules and co-pay applied). File the Primary claim first; a Secondary claim covers part of what is left. "
                    "Approved needs the approved amount, Paid needs the amount received, Denied needs a reason in the notes.",
        search_keys=["code", "patient_code_name", "plan_code_name", "appointment_code", "status", "payer_rank"],
        fields=[F("patient_code", "Patient", "ref", required=True, ref="patient", bulk=False),
                F("appointment_code", "Visit (Appointment)", "ref", required=True, ref="appointment", depends="patient_code", bulk=False),
                F("payer_rank", "Payer", "select", required=True, options=CLAIM_RANKS, default="Primary", bulk=False),
                F("plan_code", "Insurer / Plan", "ref", required=True, ref="insurance", bulk=False),
                F("claim_date", "Claim Date", "date", required=True, bulk=False, default="@today"),
                F("status", "Status", "select", required=True, options=CLAIM_STATUSES, default="Draft", bulk=False),
                F("billed_amount", "Billed Amount (₱)", "number", required=True, dtype="decimal", min=0.01, max=10_000_000, placeholder="Total of the visit's charges", bulk=False),
                F("expected_amount", "Expected from Insurer (₱)", "number", required=True, dtype="decimal", min=0, max=10_000_000, bulk=False),
                F("approved_amount", "Approved Amount (₱)", "number", dtype="decimal", nullable=True, min=0, max=10_000_000, bulk=False),
                F("paid_amount", "Amount Received (₱)", "number", dtype="decimal", nullable=True, min=0, max=10_000_000, bulk=False),
                F("notes", "Notes / Denial Reason", "textarea", full=True, maxlen=300, bulk=False)],
        cols=[C("code", "ID", "bold"), C("patient_code_name", "Patient"), C("plan_code_name", "Insurer"), C("payer_rank", "Payer"),
              C("claim_date", "Date"), C("billed_disp", "Billed", sort_key="billed_sort", align="right"),
              C("expected_disp", "Expected", sort_key="expected_sort", align="right"), C("paid_disp", "Received", sort_key="paid_sort", align="right"),
              C("status", "Status", "badge")])

    def _decorate(self, row, raw, ctx):
        for k, src in (("billed", "billed_amount"), ("expected", "expected_amount"), ("paid", "paid_amount")):
            v = _dec(raw.get(src))
            row[k + "_disp"] = fmt_money(v) if v is not None and v > 0 else "—"
            row[k + "_sort"] = f"{(v or Decimal('0')):012.2f}"

    # ---- auto-fill: insurer from the patient's coverage, amounts from the visit's charges ----
    def _on_form_loaded(self):
        if not self.editing_code:
            if not self.form.get("claim_date"):
                self.form["claim_date"] = today_str()
            if self.form.get("patient_code") and not self.form.get("plan_code"):
                self._pick_plan()
            if self.form.get("appointment_code"):
                self._recompute()

    def _pick_plan(self):
        pc = label_to_code(self.form.get("patient_code", ""))
        cov = coverage_for(self._ctx, pc, rank=self.form.get("payer_rank") or "Primary") if pc else None
        self.form["plan_code"] = self._ctx["labels"]["insurance"].get(cov["code"], "") if cov else ""
        self.errors.pop("plan_code", None)

    def _recompute(self):
        pc, ac = label_to_code(self.form.get("patient_code", "")), label_to_code(self.form.get("appointment_code", ""))
        plan = label_to_code(self.form.get("plan_code", ""))
        if not (pc and ac and plan):
            return
        with rx.session() as s:
            billed, expected = claim_estimate(s, self._ctx, pc, ac, plan, self.form.get("payer_rank") or "Primary")
        self.form["billed_amount"], self.form["expected_amount"] = str(billed), str(expected)
        self.errors.pop("billed_amount", None)
        self.errors.pop("expected_amount", None)

    def _on_field_change(self, key, value):
        if self.editing_code and key not in ("appointment_code", "payer_rank", "plan_code"):
            return
        if key in ("patient_code", "payer_rank"):
            self._pick_plan()
        if key in ("patient_code", "appointment_code", "payer_rank", "plan_code"):
            self._recompute()

    def _validate_extra(self, s, data, editing):
        errs = {}
        ctx, rank, status = self._ctx, data["payer_rank"], data["status"]
        appt = s.exec(select(Appointment).where(Appointment.code == data["appointment_code"])).first()
        if appt and appt.patient_code != data["patient_code"]:
            errs["appointment_code"] = "This appointment belongs to a different patient"
        cov = coverage_for(ctx, data["patient_code"], appt.date if appt else None, rank)
        if not cov or cov["code"] != data["plan_code"]:
            errs["plan_code"] = f"This is not the patient's {rank.lower()} insurance. Update it on the patient record first."
        elif cov["expired"] and status != "Draft":
            errs["plan_code"] = f"Coverage expired {cov['valid']}, before this visit. Keep it as Draft or fix the card date on the patient record."
        elif not cov["member"] and status != "Draft":
            errs["plan_code"] = "The patient has no member ID for this insurance"
        others = s.exec(select(InsuranceClaim).where(InsuranceClaim.appointment_code == data["appointment_code"])).all()
        if any(c.code != editing and c.payer_rank == rank and c.status != "Denied" for c in others):
            errs["appointment_code"] = f"A {rank.lower()} claim already exists for this visit. Edit it, or deny it first to file again."
        if rank == "Secondary" and not any(c.payer_rank == "Primary" and c.status != "Denied" for c in others):
            errs["payer_rank"] = "File the primary claim for this visit first"
        billed, exp = _dec(data["billed_amount"]) or Decimal("0"), _dec(data["expected_amount"]) or Decimal("0")
        appr, paid = _dec(data["approved_amount"]), _dec(data["paid_amount"])
        if exp > billed:
            errs["expected_amount"] = "Expected amount cannot exceed the billed amount"
        if appr is not None and appr > billed:
            errs["approved_amount"] = "Approved amount cannot exceed the billed amount"
        if status in ("Approved", "Paid") and (appr is None or appr <= 0):
            errs["approved_amount"] = "Enter the amount the insurer approved"
        if status == "Paid":
            if paid is None or paid <= 0:
                errs["paid_amount"] = "Enter the amount received from the insurer"
            elif appr is not None and paid > appr:
                errs["paid_amount"] = "Amount received cannot exceed the approved amount"
        elif paid:
            errs["paid_amount"] = "Only a Paid claim can have an amount received"
        if status == "Denied" and not data["notes"].strip():
            errs["notes"] = "Write the denial reason"
        if editing:
            cur = s.exec(select(InsuranceClaim).where(InsuranceClaim.code == editing)).first()
            if cur and cur.payment_code and (status != "Paid" or paid != (Decimal(str(cur.paid_amount)) if cur.paid_amount is not None else None)):
                errs["status"] = f"Already posted as payment {cur.payment_code}. Reverse that payment first (set it to Refunded), then edit."
        return errs

    def _after_save(self, s, obj, old):
        """Marking a claim Paid posts the insurer's money as an HMO payment (once), so the patient's balance drops."""
        if obj.status != "Paid" or obj.payment_code or not obj.paid_amount or Decimal(str(obj.paid_amount)) <= 0:
            return
        code = next_code(s, Payment, "PAY", 3)
        s.add(Payment(code=code, patient_code=obj.patient_code, appointment_code=obj.appointment_code, amount=Decimal(str(obj.paid_amount)),
                      date=date.today(), method="HMO", status="Paid", created_at=datetime.now(timezone.utc)))
        obj.payment_code = code
        s.flush()
        self._audit(s, self._actor_name, "CREATE", code, f"Created payment from insurance claim {obj.code}")

    def _before_delete(self, s, obj):
        return f"Cannot delete {obj.code}: it was posted as payment {obj.payment_code}. Reverse the payment instead." if obj.payment_code else ""


class ChargeState(CrudMixin, rx.State):
    CFG: ClassVar[ModuleCfg] = ModuleCfg(
        model=Charge, prefix="CHG", singular="Charge", plural="Charges", route="/charges", icon="receipt",
        subtitle="Charges are the invoices: bill services to patients here. Charges minus Paid payments gives each patient's outstanding balance.",
        search_placeholder="Search by patient, service, ID...", default_sort="date", default_desc=True, add_label="Add Charge",
        status_key="status", filter_key="status", filter_all="All Statuses", filter_options=CHARGE_STATUSES,
        helper_text="Pick a patient, then an appointment - the base price comes from that visit's type (Consultation, Follow-up, ...). "
                    "Then tick any extra services (X-ray, lab tests, medical certificate) to bill them on the same visit.",
        search_keys=["code", "patient_code_name", "service_name", "date", "appointment_code"],
        fields=[F("patient_code", "Patient", "ref", required=True, ref="patient"),
                F("appointment_code", "Appointment", "ref", ref="appointment", depends="patient_code"),
                F("service_code", "Service", "ref", required=True, ref="service"),
                F("quantity", "Quantity", "number", required=True, dtype="int", min=1, max=100, default="1"),
                F("unit_price", "Unit Price (₱)", "number", required=True, dtype="decimal", min=0, max=1_000_000, placeholder="0.00"),
                F("date", "Charge Date", "date", required=True, default="@today"),
                F("status", "Status", "select", required=True, options=CHARGE_STATUSES, default="Active")],
        cols=[C("code", "ID", "bold"), C("patient_code_name", "Patient"), C("service_name", "Service"),
              C("quantity", "Qty", align="right"), C("price_disp", "Unit Price", sort_key="price_sort", align="right"),
              C("total_disp", "Total", sort_key="total_sort", align="right"), C("date", "Date"), C("status", "Status", "badge"),
              C("appointment_code", "Visit", "appt", sort_key="appointment_code")])

    def _decorate(self, row, raw, ctx):
        qty, price = int(raw["quantity"]), Decimal(str(raw["unit_price"]))
        row["service_name"] = ctx["short"]["service"].get(raw["service_code"], raw["service_code"])
        row["price_disp"] = fmt_money(price)
        row["total_disp"] = fmt_money(price * qty)
        row["total_sort"] = f"{price * qty:012.2f}"
        row["price_sort"] = f"{price:012.2f}"
        _decorate_appt(row, raw, ctx)

    addons: list[str] = []  # codes of extra services ticked on the add form (each becomes its own charge line)
    addon_options: list[dict[str, str]] = []
    base_hint: str = ""

    @rx.var
    def addon_choices(self) -> list[dict[str, str]]:
        """Active services offered as add-ons (the base service is left out), flagged `on` when ticked."""
        base = label_to_code(self.form.get("service_code", ""))
        return [{**o, "on": "1" if o["code"] in self.addons else ""} for o in self.addon_options if o["code"] != base]

    def _invoice_lines(self) -> list[tuple[str, Decimal]]:
        """[(service category, amount)] of the invoice being built: the base service plus every ticked extra."""
        ctx = getattr(self, "_ctx", None) or {}
        base = label_to_code(self.form.get("service_code", ""))
        try:
            amt = Decimal(self.form.get("unit_price") or 0) * int(self.form.get("quantity") or 1)
        except Exception:
            amt = Decimal("0")
        lines = [(ctx.get("info", {}).get("service", {}).get(base, {}).get("category", "Other"), amt)]
        for o in self.addon_options:
            if o["code"] in self.addons and o["code"] != base:
                lines.append((o.get("category", "Other"), Decimal(o["price"])))
        return lines

    def _invoice_amount(self) -> Decimal:
        return sum((a for _, a in self._invoice_lines()), Decimal("0"))

    @rx.var
    def invoice_total(self) -> str:
        return fmt_money(self._invoice_amount())

    @rx.var
    def coverage_hint(self) -> str:
        """Insurance estimate under the invoice total: who pays what (plan rules per service category, co-pay, then the secondary insurer).
        Informational; the charge itself is always the full amount."""
        pc = label_to_code(self.form.get("patient_code", ""))
        ctx = getattr(self, "_ctx", None)
        prim = coverage_for(ctx, pc) if pc and ctx else None
        if not prim:
            return ""
        who = f"{prim['name']} ({prim['type']})"
        if prim["expired"]:
            return f"{who} card expired {prim['valid']}: bill as self-pay or update the patient's insurance."
        if not prim["active"]:
            return f"{who} is inactive: bill as self-pay."
        lines = self._invoice_lines()
        ins, pat = coverage_split_lines([(a, line_pct(prim, cat)) for cat, a in lines], Decimal(prim["copay"]))
        txt = f"{who} · member {prim['member'] or 'ID missing'}: insurer ≈ {fmt_money(ins)}, patient ≈ {fmt_money(pat)}"
        if any(line_pct(prim, cat) != prim["pct"] for cat, _ in lines):
            txt += " (some services follow special coverage rules)"
        sec = coverage_for(ctx, pc, rank="Secondary")
        if sec and sec["usable"] and pat > 0:
            txt += f". Secondary {sec['name']} may cover ≈ {fmt_money((pat * Decimal(sec['pct']) / Decimal(100)).quantize(Decimal('0.01')))} of the rest"
        return txt + "."

    @rx.var
    def addon_count(self) -> int:
        base = label_to_code(self.form.get("service_code", ""))
        return len([c for c in self.addons if c != base])

    def _on_form_loaded(self):
        self.addons, self.base_hint = [], ""
        self.addon_options = [
            {"code": c, "name": self._ctx["short"]["service"].get(c, c), "price": i["price"], "price_disp": fmt_money(i["price"]),
             "category": i.get("category", "Other")}
            for c, i in self._ctx["info"]["service"].items() if i["active"]]
        if not self.editing_code and self.form.get("appointment_code") and not self.form.get("service_code"):
            self._apply_visit_base(self.form["appointment_code"])  # arrived via a quick action with the visit pre-filled

    def _apply_visit_base(self, appt_label: str):
        """Selecting an appointment sets the base service + price from the visit type."""
        info = self._ctx["info"]["appointment"].get(label_to_code(appt_label))
        vt = info.get("visit_type", "") if info else ""
        name = VISIT_TYPE_SERVICE.get(vt, "")
        code = self._ctx.get("svc_by_name", {}).get(name, "")
        if not code:
            self.base_hint = ""
            return
        self.form["service_code"] = self._ctx["labels"]["service"][code]
        self.form["unit_price"] = self._ctx["info"]["service"][code]["price"]
        self.errors.pop("service_code", None)
        self.errors.pop("unit_price", None)
        self.addons = [a for a in self.addons if a != code]
        self.base_hint = f"Base price taken from this {vt} visit: {name}."

    @rx.event
    def toggle_addon(self, code: str):
        self.addons = [a for a in self.addons if a != code] if code in self.addons else [*self.addons, code]

    def _on_field_change(self, key, value):
        if key == "appointment_code" and value and not self.editing_code:
            self._apply_visit_base(value)
        if key == "service_code" and value:
            self.base_hint = ""
            info = self._ctx["info"]["service"].get(label_to_code(value))
            if info:
                self.form["unit_price"] = info["price"]
                self.errors.pop("unit_price", None)
            self.addons = [a for a in self.addons if a != label_to_code(value)]

    def _after_save(self, s, obj, old):
        """New charge only: bill every ticked add-on service as its own line on the same patient / visit / date."""
        if old is not None or not self.addons:
            return
        from .crud import next_code
        base = obj.service_code
        for svc in self.addons:
            if svc == base or svc not in self._ctx["info"]["service"]:
                continue
            code = next_code(s, Charge, self.CFG.prefix, self.CFG.width)
            s.add(Charge(code=code, patient_code=obj.patient_code, appointment_code=obj.appointment_code, service_code=svc,
                         quantity=1, unit_price=Decimal(self._ctx["info"]["service"][svc]["price"]), date=obj.date,
                         created_at=datetime.now(timezone.utc)))
            s.flush()
            self._audit(s, self._actor_name, "CREATE", code, f"Created charge (add-on to {obj.code})")

    def _validate_extra(self, s, data, editing):
        errs = {}
        if data["appointment_code"]:
            a = s.exec(select(Appointment).where(Appointment.code == data["appointment_code"])).first()
            if a and a.patient_code != data["patient_code"]:
                errs["appointment_code"] = "This appointment belongs to a different patient"
        status = data.get("status") or "Active"
        cur = s.exec(select(Charge).where(Charge.code == editing)).first() if editing else None
        if cur is None and status != "Active":
            errs["status"] = "A new charge starts as Active. Void it later from the row menu if it was a mistake."
        if cur is not None and cur.status == "Voided" and status == "Voided":
            errs["status"] = f"{cur.code} is voided and locked. Set it back to Active first if it needs changes."
        if data["appointment_code"] and data["service_code"] and status == "Active":  # the same service can't be billed twice on one visit (voided lines don't count)
            dup = s.exec(select(Charge).where(Charge.appointment_code == data["appointment_code"], Charge.status == "Active",
                                              Charge.service_code == data["service_code"])).all()
            hit = next((c for c in dup if c.code != editing), None)
            if hit:
                errs["service_code"] = f"Already billed on {data['appointment_code']} ({hit.code}). Edit that charge instead."
            for svc in self.addons:  # ticked add-ons get the same check
                clash = next((c for c in s.exec(select(Charge).where(Charge.appointment_code == data["appointment_code"], Charge.status == "Active",
                                                                     Charge.service_code == svc)).all() if c.code != editing), None)
                if clash and not editing:
                    errs["service_code"] = (f"{self._ctx['short']['service'].get(svc, svc)} is already billed on "
                                            f"{data['appointment_code']} ({clash.code}). Untick it in the extras.")
        if data["service_code"] and not editing:  # a retired service cannot be newly billed (an existing line on it may still be edited)
            sv = s.exec(select(Service).where(Service.code == data["service_code"])).first()
            if sv and sv.status == "Inactive":
                errs["service_code"] = f"{sv.name} is Inactive and can no longer be billed. Pick an active service."
        d = parse_date(data["date"])
        if d and d > date.today():
            errs["date"] = "Charge date cannot be in the future"
        return errs


class PaymentState(CrudMixin, rx.State):
    CFG: ClassVar[ModuleCfg] = ModuleCfg(
        model=Payment, prefix="PAY", singular="Payment", plural="Payments", route="/payments", status_key="status", icon="credit-card",
        subtitle="Record payments, track outstanding balances and print receipts.", search_placeholder="Search by patient, ID, method...",
        filter_key="status", filter_all="All Statuses", filter_options=PAY_STATUSES, default_sort="date", default_desc=True,
        add_label="Record Payment",
        helper_text="Select the patient first to narrow the appointment list. Amounts are in Philippine Peso (₱).",
        search_keys=["code", "patient_code_name", "method", "date", "appointment_code"],
        fields=[F("patient_code", "Patient", "ref", required=True, ref="patient"),
                F("appointment_code", "Appointment", "ref", ref="appointment", depends="patient_code"),
                F("amount", "Amount (₱)", "number", required=True, dtype="decimal", min=0.01, max=1_000_000, placeholder="0.00"),
                F("date", "Payment Date", "date", required=True, default="@today"),
                F("method", "Payment Method", "select", required=True, options=METHODS, default="Cash"),
                F("status", "Payment Status", "select", required=True, options=PAY_STATUSES, default="Paid")],
        cols=[C("code", "ID", "bold"), C("patient_code_name", "Patient"), C("appointment_code", "Visit", "appt", sort_key="appointment_code"),
              C("amount_disp", "Amount", sort_key="amount", align="right"), C("date", "Date"), C("method", "Method"), C("status", "Status", "badge")])

    def _on_field_change(self, key, value):
        # Front-desk convenience: picking a patient pre-fills the amount with what they owe.
        if key == "patient_code" and value and not self.form.get("amount") and not self.editing_code:
            owed = self._ctx.get("balance", {}).get(label_to_code(value), Decimal("0"))
            if owed > 0:
                self.form["amount"] = str(owed)
                self.errors.pop("amount", None)

    @rx.event
    async def receipt_pdf(self, code: str):
        return await self._deliver_pdf("payments.read", builder(gather_receipt, render_receipt), code,
                                       f"receipt-{code}.pdf", "Receipt")

    stats: dict[str, str] = {"paid": "₱0.00", "pending": "₱0.00", "today": "₱0.00", "count": "0"}

    def _decorate(self, row, raw, ctx):
        amt = raw["amount"]
        if isinstance(amt, str):
            amt = Decimal(amt)
        row["amount_disp"] = fmt_money(amt)
        row["amount"] = f"{amt:012.2f}"  # zero-padded so text sort is numeric
        _decorate_appt(row, raw, ctx)

    def _after_reload(self):
        with rx.session() as s:
            pays = s.exec(select(Payment)).all()
        paid_sum = sum((p.amount if isinstance(p.amount, Decimal) else Decimal(str(p.amount))) for p in pays if p.status == "Paid")
        pending_sum = sum((p.amount if isinstance(p.amount, Decimal) else Decimal(str(p.amount))) for p in pays if p.status == "Pending")
        today_sum = sum((p.amount if isinstance(p.amount, Decimal) else Decimal(str(p.amount))) for p in pays
                        if p.status == "Paid" and p.date == date.today())
        self.stats = {
            "paid": fmt_money(paid_sum),
            "pending": fmt_money(pending_sum),
            "today": fmt_money(today_sum),
            "count": str(len(pays))}

    def _validate_extra(self, s, data, editing):
        errs = {}
        if data["appointment_code"]:
            a = s.exec(select(Appointment).where(Appointment.code == data["appointment_code"])).first()
            if a and a.patient_code != data["patient_code"]:
                errs["appointment_code"] = "This appointment belongs to a different patient"
        d = parse_date(data["date"])
        if d and d > date.today():
            errs["date"] = "Payment date cannot be in the future"
        return errs