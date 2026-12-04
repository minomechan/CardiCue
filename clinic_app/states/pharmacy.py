# Copyright (c) 2026 Frances Angelica V. Tomales. All rights reserved.
# This source code is for educational/portfolio use only.
# Commercial use is strictly prohibited without written permission.
"""Medication orders and inventory."""
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import ClassVar

import reflex as rx
from sqlmodel import select

from ..documents import builder, gather_prescription, render_prescription
from ..lookups import active_allergies, allergy_conflict, label_to_code
from ..models import AuditLog, Consultation, InventoryItem, MedicationOrder, RestockLog, Supplier
from ..spec import C, F, QA, ModuleCfg
from ..utils import fmt_date, fmt_money, has_permission, parse_date
from .auth import AuthState
from .crud import CrudMixin, next_code

ORDER_STATUSES = ["Pending", "Sent to Pharmacy", "Dispensed", "Cancelled"]


def _log_status(r) -> str:
    """Rows written before the request/receive split have no status: they were all receipts."""
    return getattr(r, "status", "") or "Received"


def stock_status(qty: int, reorder: int) -> str:
    return "Out of Stock" if qty <= 0 else "Low Stock" if qty <= reorder else "In Stock"


class OrderState(CrudMixin, rx.State):
    CFG: ClassVar[ModuleCfg] = ModuleCfg(
        model=MedicationOrder, prefix="MO", singular="Medication Order", plural="Medication Orders", route="/medication-orders", status_key="status",
        icon="package", subtitle="Create prescription orders and assign them to partner pharmacies.",
        search_placeholder="Search by patient, medication...", filter_key="status", filter_all="All Statuses",
        filter_options=ORDER_STATUSES, default_sort="date", default_desc=True, add_label="New Medication Order",
        helper_text="Choose the patient first to list their consultations. Marking an order Dispensed deducts stock from inventory.",
        search_keys=["code", "patient_code_name", "medication", "pharmacy_code_name", "status"],
        fields=[F("patient_code", "Patient", "ref", required=True, ref="patient"),
                F("physician_code", "Physician", "ref", required=True, ref="physician"),
                F("consultation_code", "Consultation", "ref", required=True, ref="consultation", depends="patient_code"),
                F("medication", "Medication", "ref", required=True, ref="medication"),
                F("dosage", "Dosage", required=True, placeholder="e.g. 500mg every 8 hours", maxlen=80),
                F("quantity", "Quantity", "number", required=True, dtype="int", min=1, max=1000, default="1"),
                F("date", "Order Date", "date", required=True, default="@today"),
                F("status", "Status", "select", required=True, options=ORDER_STATUSES, default="Pending"),
                F("pharmacy_code", "Pharmacy", "ref", ref="pharmacy"),
                F("instructions", "Instructions", "textarea", full=True)],
        status_severity={"Pending": "red"},
        cols=[C("code", "ID", "bold"), C("patient_code_name", "Patient"), C("medication", "Medication"), C("dosage", "Dosage"),
              C("quantity", "Qty", align="right"), C("date", "Date"), C("pharmacy_code_name", "Pharmacy"), C("status", "Status", "badge")])

    def _on_field_change(self, key, value):
        """Real-time allergy check: warn as soon as patient + drug are both chosen, before the form is completed."""
        if key not in ("patient_code", "medication"):
            return
        pc, med = label_to_code(self.form.get("patient_code", "")), self.form.get("medication", "")
        self.errors.pop("medication", None)
        if not (pc and med) or self.form.get("status") == "Cancelled":
            return
        with rx.session() as s:
            hit = allergy_conflict(active_allergies(s, pc), med)
        if hit:
            self.errors["medication"] = (f"ALLERGY ALERT: patient has an active {hit.severity.lower()} allergy to {hit.allergen}"
                                         f"{' (' + hit.reaction + ')' if hit.reaction else ''}. Choose another drug.")

    def _validate_extra(self, s, data, editing):
        errs = {}
        c = s.exec(select(Consultation).where(Consultation.code == data["consultation_code"])).first()
        if c and c.patient_code != data["patient_code"]:
            errs["consultation_code"] = "This consultation belongs to a different patient"
        if data["status"] != "Cancelled":  # patient-safety check: never order a drug the patient is allergic to
            hit = allergy_conflict(active_allergies(s, data["patient_code"]), data["medication"])
            if hit:
                errs["medication"] = (f"ALLERGY ALERT: patient has an active {hit.severity.lower()} allergy to {hit.allergen}"
                                      f"{' (' + hit.reaction + ')' if hit.reaction else ''}. Choose another drug, or mark the "
                                      f"allergy Resolved if it was recorded in error.")
        if editing:  # state machine: Pending -> Sent to Pharmacy -> Dispensed, Cancelled from anywhere, nothing leaves Cancelled
            old_st = (s.exec(select(MedicationOrder.status).where(MedicationOrder.code == editing)).first() or "")
            new_st = data["status"]
            if old_st == "Cancelled" and new_st != "Cancelled":
                errs["status"] = "A cancelled order cannot be reopened. Create a new medication order instead."
            elif old_st == "Dispensed" and new_st in ("Pending", "Sent to Pharmacy"):
                errs["status"] = "A dispensed order cannot go back to " + new_st + ". Cancel it if it was recorded in error (stock is returned)."
        if data["status"] in ("Sent to Pharmacy", "Dispensed") and not data["pharmacy_code"]:
            errs["pharmacy_code"] = "Assign a pharmacy before sending or dispensing"
        if data["status"] == "Dispensed":
            item = s.exec(select(InventoryItem).where(InventoryItem.name == data["medication"])).first()
            prev = s.exec(select(MedicationOrder).where(MedicationOrder.code == editing)).first() if editing else None
            give_back = prev.quantity if prev and prev.status == "Dispensed" and prev.medication == data["medication"] else 0
            available = item.quantity + give_back if item else 0
            if item and available < int(float(data["quantity"] or 0)):
                errs["quantity"] = f"Insufficient stock: only {available} {item.unit} available"
        d = parse_date(data["date"])
        if not d:
            errs["date"] = "Enter a valid date"
        return errs

    @rx.event
    async def prescription_pdf(self, code: str):
        """Prescription for the consultation that this medication order belongs to."""
        with rx.session() as s:
            o = s.exec(select(MedicationOrder).where(MedicationOrder.code == code)).first()
            cons = o.consultation_code if o else ""
        return await self._deliver_pdf("medication_orders.read", builder(gather_prescription, render_prescription), cons or code,
                                       f"prescription-{cons or code}.pdf", "Prescription", entity="Consultation")

    def _adjust(self, s, name: str, delta: int):
        item = s.exec(select(InventoryItem).where(InventoryItem.name == name)).first()
        if item:
            item.quantity = max(0, item.quantity + delta)
            s.add(item)

    def _after_save(self, s, obj, old):
        if old and old.get("status") == "Dispensed":
            self._adjust(s, old.get("medication", ""), old.get("quantity", 0))
        if obj.status == "Dispensed":
            self._adjust(s, obj.medication, -obj.quantity)

    def _after_delete(self, s, obj):
        if obj.status == "Dispensed":
            self._adjust(s, obj.medication, obj.quantity)

    def _on_field_change(self, key, value):
        if key == "consultation_code" and value:
            code = value.split(" - ", 1)[0]
            with rx.session() as s:
                c = s.exec(select(Consultation).where(Consultation.code == code)).first()
                if c:
                    self.form["physician_code"] = self._ctx["labels"]["physician"].get(c.physician_code, "")
                    self.errors.pop("physician_code", None)


class InventoryState(CrudMixin, rx.State):
    CFG: ClassVar[ModuleCfg] = ModuleCfg(
        model=InventoryItem, prefix="INV", singular="Inventory Item", plural="Inventory", route="/inventory", icon="boxes",
        subtitle="Track medicines and supplies. Out-of-stock and low-stock items (at or below the reorder level) are listed first and raise dashboard alerts.",
        search_placeholder="Search item name...", filter_key="stock_status", filter_all="All Stock Levels",
        filter_options=["In Stock", "Low Stock", "Out of Stock"], add_label="Add Item", default_sort="stock_rank", noun="items", noun_one="item",
        helper_text="Set a reorder level - when stock reaches it, a red alert appears on the dashboard.",
        search_keys=["code", "name", "category"],
        fields=[F("name", "Item Name", required=True, maxlen=80),
                F("category", "Category", "select", required=True, options=["Medicine", "Supply"], default="Medicine"),
                F("unit", "Unit", required=True, placeholder="e.g. tabs, pcs, btl", maxlen=20, default="pcs"),
                F("unit_price", "Unit Price (₱)", "number", dtype="decimal", min=0, max=1_000_000, default="0", bulk=True),
                F("quantity", "Quantity on Hand", "number", required=True, dtype="int", min=0, max=1_000_000),
                F("reorder_level", "Reorder Level", "number", required=True, dtype="int", min=0, max=1_000_000, default="10", bulk=True),
                F("supplier_code", "Preferred Supplier", "ref", ref="supplier", placeholder="Who usually supplies this item", bulk=False)],
        cols=[C("code", "ID", "bold"), C("name", "Item"), C("category", "Category"), C("quantity", "On Hand", align="right"),
              C("unit", "Unit"), C("reorder_level", "Reorder At", align="right"), C("price_disp", "Unit Price", sort_key="unit_price", align="right"),
              C("supplier_code_name", "Supplier", sort_key="supplier_code_name"), C("stock_status", "Stock", "badge")])

    def _decorate(self, row, raw, ctx):
        qty = int(raw["quantity"])
        reorder = int(raw["reorder_level"])
        row["stock_status"] = stock_status(qty, reorder)
        row["stock_rank"] = f"{0 if qty <= 0 else 1 if qty <= reorder else 2}{raw['code']}"  # urgent restocks first, then by code
        price = raw["unit_price"]
        if isinstance(price, str):
            price = Decimal(price)
        row["price_disp"] = fmt_money(price)
        row["quantity"] = f"{qty}"

    def _validate_extra(self, s, data, editing):
        errs = {}
        dup = s.exec(select(InventoryItem).where(InventoryItem.name == data["name"])).first()
        if dup and dup.code != editing:
            errs["name"] = f"'{data['name']}' already exists ({dup.code})"
        if editing and not errs:
            cur = s.exec(select(InventoryItem).where(InventoryItem.code == editing)).first()
            if cur and cur.name != data["name"] and s.exec(select(MedicationOrder).where(MedicationOrder.medication == cur.name)).first():
                errs["name"] = "Cannot rename: medication orders reference this item"
        return errs

    def _before_delete(self, s, obj):
        n = len(s.exec(select(MedicationOrder).where(MedicationOrder.medication == obj.name)).all())
        return f"Cannot delete {obj.name}: used by {n} medication order(s)." if n else ""

    def _view_extra(self, s, code, ctx):
        last = s.exec(select(RestockLog).where(RestockLog.item_code == code).order_by(RestockLog.date.desc(), RestockLog.id.desc())).first()
        sup = ctx["labels"]["supplier"].get(last.supplier_code, last.supplier_code) if last else ""
        return [{"label": "Last restocked", "value": f"{fmt_date(last.date)} · +{last.quantity} · {sup or 'supplier not recorded'}" if last else "Never restocked"}]

    def _history(self, s, code, ctx):
        """Supply history for this item: requests and receipts - when, how many, from whom, received by whom."""
        logs = s.exec(select(RestockLog).where(RestockLog.item_code == code).order_by(RestockLog.date.desc(), RestockLog.id.desc())).all()
        return [{"kind": "Restock" if _log_status(r) == "Received" else _log_status(r), "date": fmt_date(r.date),
                 "text": f"{r.code} · +{r.quantity} from {ctx['labels']['supplier'].get(r.supplier_code, 'unknown supplier').split(' - ', 1)[-1]}"
                         f" · {('received by ' + r.received_by) if _log_status(r) == 'Received' else _log_status(r).lower()}"}
                for r in logs[:25]]


class SupplierState(CrudMixin, rx.State):
    CFG: ClassVar[ModuleCfg] = ModuleCfg(
        model=Supplier, prefix="SUP", singular="Supplier", plural="Suppliers", route="/suppliers", icon="truck",
        quick_actions=[QA("View items from this supplier", "boxes", "/inventory", {})],
        subtitle="Distributors and vendors that provide medicines and supplies. Part of the Pharmacies & Suppliers directory.",
        search_placeholder="Search supplier or contact person...", filter_key="status", filter_all="All Statuses",
        filter_options=["Active", "Inactive"], add_label="Add Supplier", status_key="status",
        helper_text="Register who provides your stock. Requests and receipts are logged against the supplier you choose.",
        search_keys=["code", "name", "contact_person", "phone", "email"],
        fields=[F("name", "Supplier Name", required=True, maxlen=80, full=True),
                F("contact_person", "Contact Person", maxlen=80, title="name"),
                F("phone", "Phone Number", "tel", placeholder="09XXXXXXXXX", maxlen=16),
                F("email", "Email", "email", maxlen=100),
                F("status", "Status", "select", required=True, options=["Active", "Inactive"], default="Active"),
                F("address", "Address", "textarea", full=True, maxlen=500, title="address")],
        cols=[C("code", "ID", "bold"), C("name", "Supplier"), C("contact_person", "Contact"), C("phone", "Phone", fmt="phone"),
              C("email", "Email"), C("status", "Status", "badge")])

    def _validate_extra(self, s, data, editing):
        dup = s.exec(select(Supplier).where(Supplier.name == data["name"])).first()
        return {"name": f"A supplier named '{data['name']}' already exists ({dup.code})"} if dup and dup.code != editing else {}

    def _before_delete(self, s, obj):
        n = len(s.exec(select(RestockLog).where(RestockLog.supplier_code == obj.code)).all())
        m = len(s.exec(select(InventoryItem).where(InventoryItem.supplier_code == obj.code)).all())
        return (f"Cannot delete {obj.code}: {n} restock record(s) and {m} item(s) reference it. Set it to Inactive instead.") if n or m else ""

    def _history(self, s, code, ctx):
        logs = s.exec(select(RestockLog).where(RestockLog.supplier_code == code).order_by(RestockLog.date.desc(), RestockLog.id.desc())).all()
        return [{"kind": "Restock" if _log_status(r) == "Received" else _log_status(r), "date": fmt_date(r.date),
                 "text": f"{r.code} · {r.item_name} +{r.quantity} · {_log_status(r).lower()}"} for r in logs[:25]]


class RestockLogState(CrudMixin, rx.State):
    """Supply Log: restock REQUESTS (Pending Delivery) and RECEIPTS (Received). Receiving is the only thing that changes stock
    and stamps 'Received By' - a request never does."""
    CFG: ClassVar[ModuleCfg] = ModuleCfg(
        model=RestockLog, prefix="RS", singular="Supply", plural="Supply Log", route="/restock-log", icon="package-check",
        page_title="Supply Log", noun="entries", noun_one="entry",
        subtitle="Stock requests and deliveries: what was ordered, from which supplier, what has arrived and who received it.",
        search_placeholder="Search item, supplier, receiver...", default_sort="date", default_desc=True, readonly=True, fields=[],
        filter_key="status", filter_all="All Statuses", filter_options=["Pending Delivery", "Received", "Cancelled"],
        filter2_key="supplier_name", filter2_all="All Suppliers",
        search_keys=["code", "item_name", "supplier_name", "received_by", "status"],
        cols=[C("code", "ID", "bold"), C("date", "Date"), C("item_name", "Item"), C("quantity", "Qty", align="right"),
              C("supplier_name", "Supplier"), C("status", "Status", "badge"), C("received_disp", "Received By", sort_key="received_by"),
              C("notes", "Notes", "wrap", sortable=False)])

    def _decorate(self, row, raw, ctx):
        sup = ctx["labels"]["supplier"].get(raw.get("supplier_code", ""), "")
        row["supplier_name"] = sup.split(" - ", 1)[-1] if sup else "— not recorded —"
        row["status"] = raw.get("status") or "Received"
        row["received_disp"] = raw.get("received_by") or ("— awaiting delivery —" if row["status"] == "Pending Delivery" else "—")

    @rx.event
    async def cancel_request(self, code: str):
        auth = await self.get_state(AuthState)
        if not auth.is_authed:
            return rx.redirect("/login")
        if not has_permission(auth.role, "inventory.write"):
            return rx.toast.error("You do not have permission to change stock requests.")
        with rx.session() as s:
            r = s.exec(select(RestockLog).where(RestockLog.code == code)).first()
            if not r or (r.status or "Received") != "Pending Delivery":
                return rx.toast.warning("Only requests that are still Pending Delivery can be cancelled.")
            r.status = "Cancelled"
            s.add(r)
            s.add(AuditLog(timestamp=datetime.now(timezone.utc), username=auth.username, action="UPDATE", entity="Supply",
                           entity_code=code, detail=f"Cancelled stock request for {r.item_name} (+{r.quantity})"))
            s.commit()
        self._reload()
        return rx.toast.success(f"Request {code} cancelled.")


class DispensingLogState(CrudMixin, rx.State):
    """Activity log for Medication Orders: created / sent to pharmacy / dispensed / cancelled / edited, with who and when.
    A filtered view of the audit trail (entity = Medication Order), so it can never drift from what really happened."""
    CFG: ClassVar[ModuleCfg] = ModuleCfg(
        model=AuditLog, prefix="", singular="Dispensing Entry", plural="Dispensing Log", route="/dispensing-log", icon="clipboard-list",
        page_title="Dispensing Log", noun="entries", noun_one="entry",
        subtitle="Who created, sent, dispensed or cancelled each medication order, and when. Dispensing also deducts inventory.",
        search_placeholder="Search order, user, details...", filter_key="event", filter_all="All Events",
        filter_options=["Created", "Sent to Pharmacy", "Dispensed", "Cancelled", "Edited", "Deleted"],
        default_sort="timestamp", default_desc=True, readonly=True, fields=[], search_keys=["entity_code", "username", "detail", "event"],
        cols=[C("timestamp", "When", fmt="stamp"), C("entity_code", "Order", "bold"), C("event", "Event", "badge"),
              C("username", "By"), C("detail", "Details", "wrap", sortable=False)])

    def _base_query(self):
        return select(AuditLog).where(AuditLog.entity == "Medication Order")

    def _load_rows(self, s, ctx):
        rows = super()._load_rows(s, ctx)
        from ..scope import current_scope
        if current_scope() is None:  # admin / nurse: clinic-wide roles
            return rows
        mine = set(s.exec(select(MedicationOrder.code)).all())  # the ORM scope hook already limits this to the doctor's panel
        return [r for r in rows if r.get("entity_code") in mine]

    def _decorate(self, row, raw, ctx):
        row["code"] = str(raw["id"])
        d, a = raw.get("detail", ""), raw.get("action", "")
        row["event"] = ("Deleted" if a == "DELETE" else "Created" if a == "CREATE" else "Dispensed" if "→ Dispensed" in d
                        else "Sent to Pharmacy" if "→ Sent to Pharmacy" in d else "Cancelled" if "→ Cancelled" in d else "Edited")


class RestockState(rx.State):
    """One dialog, two intents. REQUEST stock = log a Pending Delivery entry (stock and 'Received By' untouched).
    RECEIVE stock = stock actually arrived: updates inventory and records who received it (typed, never auto-stamped)."""
    open: bool = False
    mode: str = "request"  # request | receive
    fixed_mode: bool = False  # True when opened from the Supply Log (intent already known: no request/receive switch)
    code: str = ""  # inventory item code
    name: str = ""
    unit: str = ""
    on_hand: int = 0
    reorder: int = 0
    qty: str = ""
    supplier: str = ""  # label "SUP001 - Name"
    supplier_opts: list[str] = []
    item: str = ""  # label "INV001 - Name" (only chosen when receiving from the Supply Log without an item)
    item_opts: list[str] = []
    log_code: str = ""  # existing Pending Delivery request being received
    received_by: str = ""
    notes: str = ""
    error: str = ""

    @rx.var
    def new_total(self) -> str:
        try:
            f = float(self.qty)
        except ValueError:
            return "-"
        return str(self.on_hand + int(f)) if f == int(f) and f > 0 else "-"

    @rx.var
    def needs_item(self) -> bool:
        return self.code == ""

    @rx.var
    def is_receive(self) -> bool:
        return self.mode == "receive"

    def _suppliers(self, pref_code: str = ""):
        with rx.session() as s:
            sups = [x for x in s.exec(select(Supplier)).all() if x.status == "Active"]
        self.supplier_opts = [f"{x.code} - {x.name}" for x in sorted(sups, key=lambda x: x.code)]
        pref = next((o for o in self.supplier_opts if o.split(" - ", 1)[0] == pref_code), "")
        self.supplier = pref or (self.supplier_opts[0] if len(self.supplier_opts) == 1 else "")

    def _load_item(self, i: InventoryItem):
        self.code, self.name, self.unit = i.code, i.name, i.unit
        self.on_hand, self.reorder = i.quantity, i.reorder_level
        self._suppliers(i.supplier_code)

    @rx.event
    def open_for(self, code: str):
        """From Inventory / dashboard alerts: starts as a request (the usual first step)."""
        with rx.session() as s:
            i = s.exec(select(InventoryItem).where(InventoryItem.code == code)).first()
        if not i:
            return rx.toast.error("Item not found.")
        self._load_item(i)
        self.mode, self.fixed_mode, self.log_code, self.item, self.received_by, self.notes, self.error = "request", False, "", "", "", "", ""
        self.qty = str(max(i.reorder_level * 2 - i.quantity, i.reorder_level, 1))  # suggestion: back up to 2x reorder level
        self.open = True

    @rx.event
    async def open_receive_new(self):
        """'+ Receive Stock' on the Supply Log: a delivery arrived that nobody requested here - pick the item."""
        auth = await self.get_state(AuthState)
        with rx.session() as s:
            items = s.exec(select(InventoryItem)).all()
        self.item_opts = [f"{i.code} - {i.name}" for i in sorted(items, key=lambda x: x.code)]
        self._suppliers()
        self.mode, self.fixed_mode = "receive", True
        self.code, self.name, self.unit, self.on_hand, self.reorder = "", "", "", 0, 0
        self.item, self.log_code, self.qty, self.notes, self.error = "", "", "", "", ""
        self.received_by = auth.full_name or auth.username
        self.open = True

    @rx.event
    async def open_receive_log(self, log_code: str):
        """'Receive stock' on a Pending Delivery row."""
        auth = await self.get_state(AuthState)
        with rx.session() as s:
            r = s.exec(select(RestockLog).where(RestockLog.code == log_code)).first()
            i = s.exec(select(InventoryItem).where(InventoryItem.code == r.item_code)).first() if r else None
        if not r or not i or (r.status or "Received") != "Pending Delivery":
            return rx.toast.warning("That request is no longer waiting for delivery.")
        self._load_item(i)
        pref = next((o for o in self.supplier_opts if o.split(" - ", 1)[0] == r.supplier_code), "")
        self.supplier = pref or self.supplier
        self.mode, self.fixed_mode, self.log_code, self.item = "receive", True, log_code, ""
        self.qty, self.notes, self.error = str(r.quantity), r.notes or "", ""
        self.received_by = auth.full_name or auth.username
        self.open = True

    @rx.event
    def set_mode(self, v: str | list[str]):
        self.mode = v if isinstance(v, str) else (v[0] if v else "request")
        self.error = ""

    @rx.event
    def set_item(self, label: str):
        code = label_to_code(label)
        with rx.session() as s:
            i = s.exec(select(InventoryItem).where(InventoryItem.code == code)).first()
        if i:
            self.item = label
            self._load_item(i)
            self.error = ""

    @rx.event
    def set_supplier(self, v: str):
        self.supplier, self.error = v, ""

    @rx.event
    def set_received_by(self, v: str):
        self.received_by, self.error = v, ""

    @rx.event
    def set_notes(self, v: str):
        self.notes = v

    @rx.event
    def set_open(self, v: bool):
        self.open = v

    @rx.event
    def set_qty(self, v: str):
        self.qty, self.error = v, ""

    @rx.event
    async def confirm(self):
        auth = await self.get_state(AuthState)
        if not auth.is_authed:
            return rx.redirect("/login")
        if not has_permission(auth.role, "inventory.write"):
            self.error = "You do not have permission to restock inventory."
            return
        if not self.code:
            self.error = "Choose which item was delivered."
            return
        try:
            n = int(float(self.qty))
            if n != float(self.qty) or n < 1 or n > 1_000_000:
                raise ValueError
        except ValueError:
            self.error = "Enter a whole number between 1 and 1,000,000."
            return
        if not self.supplier:
            self.error = "Choose who supplies this stock (add a supplier first if none is listed)."
            return
        receiving = self.mode == "receive"
        who = self.received_by.strip()[:100]
        if receiving and not who:
            self.error = "Enter who received the delivery."
            return
        sup_code = label_to_code(self.supplier)
        with rx.session() as s:
            item = s.exec(select(InventoryItem).where(InventoryItem.code == self.code)).first()
            if not item:
                self.error = "This item no longer exists."
                return
            if not receiving:  # REQUEST: log it, touch nothing else (no stock change, no 'Received By')
                rc = next_code(s, RestockLog, "RS", 3)
                s.add(RestockLog(code=rc, item_code=item.code, item_name=item.name, supplier_code=sup_code, quantity=n,
                                 status="Pending Delivery", date=date.today(), received_by="", notes=self.notes.strip()[:500]))
                s.add(AuditLog(timestamp=datetime.now(timezone.utc), username=auth.username, action="CREATE", entity="Supply",
                               entity_code=rc, detail=f"Requested +{n} {item.unit} of {item.name} from {self.supplier}"))
                s.commit()
                msg = f"Requested +{n} {item.unit} of {item.name} ({rc}) - waiting for delivery"
            else:  # RECEIVE: stock arrived
                before = item.quantity
                item.quantity = before + n
                if not item.supplier_code:
                    item.supplier_code = sup_code
                s.add(item)
                log = s.exec(select(RestockLog).where(RestockLog.code == self.log_code)).first() if self.log_code else None
                if log and (log.status or "Received") == "Pending Delivery":
                    log.status, log.quantity, log.received_by, log.date = "Received", n, who, date.today()
                    log.supplier_code = sup_code
                    if self.notes.strip():
                        log.notes = self.notes.strip()[:500]
                    s.add(log)
                    rc = log.code
                else:
                    rc = next_code(s, RestockLog, "RS", 3)
                    s.add(RestockLog(code=rc, item_code=item.code, item_name=item.name, supplier_code=sup_code, quantity=n,
                                     status="Received", date=date.today(), received_by=who, notes=self.notes.strip()[:500]))
                s.add(AuditLog(timestamp=datetime.now(timezone.utc), username=auth.username, action="UPDATE", entity="Inventory Item",
                               entity_code=item.code, detail=f"Received +{n} {item.unit} from {self.supplier} (by {who}): "
                                                             f"{before} → {item.quantity} ({rc})"))
                s.commit()
                msg = f"Received +{n} {item.unit} of {item.name} (now {item.quantity})"
        self.open = False
        # refresh whichever pages are showing stock levels
        inv = await self.get_state(InventoryState)
        if inv.loaded:
            inv._reload()
        log_state = await self.get_state(RestockLogState)
        if log_state.loaded:
            log_state._reload()
        from .dashboard import DashboardState
        dash = await self.get_state(DashboardState)
        if dash.kpi:
            dash.load()
        return rx.toast.success(msg)
