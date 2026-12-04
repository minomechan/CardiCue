# Copyright (c) 2026 Frances Angelica V. Tomales. All rights reserved.
# This source code is for educational/portfolio use only.
# Commercial use is strictly prohibited without written permission.
"""Application shell: top bar, sidebar (desktop) / drawer (mobile), profile dialog, auth gate."""
import json

import reflex as rx

from ..states.auth import AuthState
from ..states.context import PatientContextState as PC
from functools import reduce

from .ui import BG, BLUE, BORDER, DANGER, ICON_MUTED, MUTED, NAVY, SURFACE, SURFACE_ALT, TINT, theme_toggle, INPUT_DEFAULT, status_badge
from .chatbot import ChatbotState, chatbot_toggle, chatbot_panel
from .restock import restock_dialog
from .invites_ui import invites_dialog, invites_menu_item

# Sidebar structure: one standalone link + collapsible categories.
NAV_TOP = ("Dashboard", "house", "/dashboard")
NAV_GROUPS = [
    ("Patient Care", "heart-pulse", [
        ("Patients", "user", "/patients"),
        ("Appointments", "calendar-days", "/appointments"),
        ("Consultations", "notebook-pen", "/consultations"),
        ("Vitals", "activity", "/vitals"),
        ("Allergies", "triangle-alert", "/allergies"),
    ]),
    ("Billing", "wallet", [
        ("Service Catalog", "tag", "/services"),
        ("Charges & Invoices", "receipt", "/charges", "/invoices"),
        ("Payments", "credit-card", "/payments"),
        ("Insurance", "shield-plus", "/insurance", "/coverage-rules", "/claims"),
    ]),
    ("Pharmacy", "pill", [
        ("Medication Orders", "package", "/medication-orders", "/dispensing-log"),
        ("Inventory", "boxes", "/inventory", "/restock-log"),
        ("Pharmacies & Suppliers", "briefcase-medical", "/pharmacies", "/suppliers"),
    ]),
    ("Administration", "shield-check", [
        ("Physicians", "stethoscope", "/physicians", "/schedule-exceptions"),
        ("Audit Log", "scroll-text", "/audit-log"),
    ]),
]
def _prefixes(item) -> list:
    """Route prefixes that make a nav item 'active' (the item's own route plus any aliases, e.g. /suppliers)."""
    return [item[2], *item[3:]]


_GROUP_ROUTES = {name: [r for it in items for r in _prefixes(it)] for name, _, items in NAV_GROUPS}


def _any_active(path, items):
    return reduce(lambda x, y: x | y, [path.startswith(r) for it in items for r in _prefixes(it)])


# Dashboard "Quick Actions" tiles: (label, icon, route). Each opens as a modal popup (see _QUICK_JS). Users choose which are shown.
QUICK_ACTIONS = [
    ("New Patient", "user-plus", "/patients/new"),
    ("Schedule Appointment", "calendar-plus", "/appointments/new"),
    ("Log Vitals", "activity", "/vitals/new"),
    ("Add Allergy", "triangle-alert", "/allergies/new"),
    ("Create Med Order", "clipboard-plus", "/medication-orders/new"),
    ("Record Payment", "credit-card", "/payments/new"),
    ("Add Charge", "receipt", "/charges/new"),
    ("Manage Inventory", "boxes", "/inventory"),
    ("New Consultation", "notebook-pen", "/consultations/new"),
    ("Add Inventory Item", "package-plus", "/inventory/new"),
    ("View Payment Logs", "scroll-text", "/payments"),
]
# The 5 most-used actions are pinned by default (New Patient, Schedule Appointment, Log Vitals, Add Allergy, Create Med Order).
QUICK_DEFAULT_COUNT = 5
QUICK_DEFAULT = ",".join(r for _, _, r in QUICK_ACTIONS[:QUICK_DEFAULT_COUNT])


# route -> event that reloads that page's data in place (filled by clinic_app.register_crud / the dashboard). After a record is saved in
# a quick-action popup the page used to do a full browser reload (JS + websocket + sign-in + everything again); now only this runs.
REFRESH_HANDLERS: dict = {}


class LayoutState(rx.State):
    menu_open: bool = False
    open_groups: list[str] = []
    # quick-action toolbar: which actions are pinned (remembered in this browser)
    pinned_csv: str = rx.LocalStorage(QUICK_DEFAULT, name="cc_quick_pins3")  # SAVED layout; "-" = nothing pinned
    # Edit Actions works on an in-memory DRAFT: nothing reaches `pinned_csv` (localStorage) until Save is clicked.
    qa_open: bool = False  # Edit Actions popover is open (= a draft exists)
    draft_csv: str = ""

    @rx.event
    def refresh_list(self):
        """Clicked (by the popup script) after a record was saved in a quick-action popup: reload ONLY the data of the page underneath
        (filters, sort and page are kept). Pages without a registered refresh fall back to a full reload."""
        try:
            path = (self.router.page.path or "").rstrip("/") or "/"
        except Exception:
            path = ""
        h = REFRESH_HANDLERS.get(path)
        if h is None:
            return rx.call_script("location.reload()")
        return [h(), rx.toast.success("Saved.")]

    @rx.event
    def set_menu_open(self, v: bool):
        self.menu_open = v

    @rx.event
    def close_menu(self):
        self.menu_open = False

    @rx.event
    def toggle_group(self, name: str):
        if name in self.open_groups:
            self.open_groups = [g for g in self.open_groups if g != name]
        else:
            self.open_groups = [*self.open_groups, name]

    @rx.var
    def embed(self) -> bool:
        """True inside the quick-action popup (its iframe URL carries ?embed=1): the page then skips the header, sidebar, drawers, chat and
        dialogs it would only hide with CSS. Each popup used to boot a COMPLETE second copy of the app."""
        try:
            return (self.router.url.query_parameters or {}).get("embed") == "1"
        except Exception:
            return False

    @rx.event
    def sync_nav(self):
        """The current section's pages are listed once, in the tab strip above the page, so the sidebar keeps that
        category collapsed (it is still highlighted) instead of repeating the same links."""
        return

    @rx.var
    def pinned_list(self) -> list[str]:
        """Exact list of pinned routes (a substring test would wrongly treat '/payments' as pinned while '/payments/new' is)."""
        return [p for p in self.pinned_csv.split(",") if p and p != "-"]

    @rx.var
    def draft_list(self) -> list[str]:
        """Routes ticked in the Edit Actions popover (the draft while it is open)."""
        return [p for p in self.draft_csv.split(",") if p and p != "-"]

    @rx.event
    def set_qa_open(self, v: bool):
        """Opening starts a fresh draft from the saved layout; closing any other way (click outside, Esc) DISCARDS it."""
        self.qa_open = v
        self.draft_csv = self.pinned_csv if v else ""
        return rx.call_script("window.__ccQaDirty=0")

    @rx.event
    def toggle_pin(self, route: str):
        pins = self.draft_list
        pins = [p for p in pins if p != route] if route in pins else [*pins, route]
        self.draft_csv = ",".join(pins) or "-"
        return rx.call_script("window.__ccQaDirty=1")

    @rx.event
    def clear_pins(self):
        self.draft_csv = "-"
        return rx.call_script("window.__ccQaDirty=1")

    @rx.event
    def pin_all(self):
        self.draft_csv = ",".join(r for _, _, r in QUICK_ACTIONS)
        return rx.call_script("window.__ccQaDirty=1")

    @rx.event
    def reset_pins(self):
        self.draft_csv = QUICK_DEFAULT
        return rx.call_script("window.__ccQaDirty=1")

    @rx.event
    def save_pins(self):
        """Explicit Save: the draft becomes the saved layout (localStorage) and the popover closes."""
        self.pinned_csv = self.draft_csv or self.pinned_csv
        self.qa_open, self.draft_csv = False, ""
        return [rx.call_script("window.__ccQaDirty=0"), rx.toast.success("Quick actions saved.")]

    @rx.event
    def cancel_pins(self):
        """Cancel / leaving the page: throw the draft away, the saved layout is untouched."""
        self.qa_open, self.draft_csv = False, ""
        return rx.call_script("window.__ccQaDirty=0")


def _nav_link(label: str, icon: str, route: str, *extra: str, sub: bool = False) -> rx.Component:
    active = _any_active(rx.State.router.url.path, [(label, icon, route, *extra)])
    base = "nav-link" if sub else "nav-link nav-top"
    return rx.link(
        rx.icon(icon, size=18 if sub else 20), rx.el.span(label),
        href=route, underline="none", on_click=LayoutState.close_menu,
        class_name=rx.cond(active, base + " is-active", base))


def _nav_group(name: str, icon: str, items: list) -> rx.Component:
    path = rx.State.router.url.path
    has_active = _any_active(path, items)
    is_open = LayoutState.open_groups.contains(name)
    return rx.box(
        rx.el.button(
            rx.icon(icon, size=20), rx.el.span(name),
            rx.el.span(rx.icon("chevron-down", size=16), class_name=rx.cond(is_open, "chev open", "chev")),
            type="button", on_click=LayoutState.toggle_group(name),
            class_name=rx.cond(has_active, "nav-group-btn has-active", "nav-group-btn")),
        rx.cond(is_open, rx.box(*[_nav_link(*i, sub=True) for i in items], class_name="nav-sub")),
        width="100%")


def _nav_body() -> rx.Component:
    return rx.vstack(
        _nav_link(*NAV_TOP),
        *[_nav_group(*g) for g in NAV_GROUPS],
        spacing="1", align="start", width="100%")  # (no on_mount event: it was an empty server round trip on every page)


# "+ New" menu: create anything from anywhere (no need to open a different part of the sidebar first)
NEW_MENU = [
    ("Patient Care", [("New patient", "user-plus", "/patients/new"), ("Schedule appointment", "calendar-plus", "/appointments/new"),
                      ("New consultation", "notebook-pen", "/consultations/new"), ("Record vitals", "activity", "/vitals/new"),
                      ("Add allergy", "triangle-alert", "/allergies/new")]),
    ("Pharmacy", [("New medication order", "pill", "/medication-orders/new"), ("Add inventory item", "boxes", "/inventory/new")]),
    ("Billing", [("Add charge", "receipt", "/charges/new"), ("Record payment", "credit-card", "/payments/new")]),
]


# Quick actions that need a patient: the form opens with the current patient pre-filled.
_PATIENT_ROUTES = ["/appointments/new", "/consultations/new", "/vitals/new", "/allergies/new", "/medication-orders/new",
                   "/charges/new", "/payments/new"]
_ALL_ACTIONS = [("View payment logs", "credit-card", "/payments")] + [(lb, ic, route) for _, items in NEW_MENU for lb, ic, route in items]
_SHORT = {"New patient": "Patient", "Schedule appointment": "Appointment", "New consultation": "Consultation",
          "Record vitals": "Vitals", "Add allergy": "Allergy", "New medication order": "Med order",
          "Add inventory item": "Item", "Add charge": "Charge", "Record payment": "Payment", "View payment logs": "Payments"}


_NEW_TITLES = {route: lb for lb, _, route in QUICK_ACTIONS if route.endswith("/new")}
_NEW_TITLES.update({route: lb for _, items in NEW_MENU for lb, _, route in items if route.endswith("/new")})


def _quick_open(label: str, route: str):
    """Quick actions open as a modal popup over the current page (see _QUICK_JS) instead of redirecting."""
    return rx.call_script(f"window.ccQuick({json.dumps(route)},{json.dumps(label)})")


def _new_menu() -> rx.Component:
    content = []
    for i, (title, items) in enumerate(NEW_MENU):
        if i:
            content.append(rx.menu.separator())
        content.append(rx.text(title, size="1", weight="bold", color=MUTED, padding="4px 12px", text_transform="uppercase"))
        content += [rx.menu.item(rx.icon(ic, size=15), lb, cursor="pointer", on_click=_quick_open(lb, route)) for lb, ic, route in items]
    return rx.menu.root(
        rx.menu.trigger(rx.button(rx.icon("plus", size=18), rx.text("New", display=["none", "none", "block", "block"]),
                                  size="2", cursor="pointer", title="Create new...")),
        rx.menu.content(*content, align="start"))


# Leaving / reloading the page while Edit Actions has unsaved ticks asks for confirmation (in-app navigation discards the draft).
# RBAC audit #1: tell the server "still here" once a minute while there was real input (mouse / keys / touch / scroll) in that minute.
# The idle logoff then measures actual inactivity, not "no server event" - typing a long note or keying a bill sends no event until Save.
_HEARTBEAT_JS = """(function(){if(window.__ccHb)return;window.__ccHb=1;var last=0,sent=0;
['mousemove','keydown','click','touchstart','scroll'].forEach(function(e){window.addEventListener(e,function(){last=Date.now();},{passive:true,capture:true});});
setInterval(function(){var b=document.getElementById('cc-heartbeat');if(b&&last>sent&&Date.now()-last<60000){sent=Date.now();b.click();}},30000);})();"""

_QA_GUARD_JS = """
(function(){if(window.__ccQaGuard)return;window.__ccQaGuard=1;
window.addEventListener('beforeunload',function(e){if(window.__ccQaDirty){e.preventDefault();e.returnValue='';}});})();
"""


# Edit Actions dialog groups (route lists; labels come from QUICK_ACTIONS so the two can never drift apart).
QA_GROUPS = [
    ("Patients & Visits", ["/patients/new", "/appointments/new", "/consultations/new", "/vitals/new", "/allergies/new"]),
    ("Pharmacy & Inventory", ["/medication-orders/new", "/inventory", "/inventory/new"]),
    ("Billing", ["/charges/new", "/payments/new", "/payments"]),
]
_QA_LABEL = {r: lb for lb, _, r in QUICK_ACTIONS}


def _customize_actions() -> rx.Component:
    """'Edit Actions' dialog: actions grouped by area in a 3-column checkbox grid, "N / 11 selected", Clear all / Select all / Reset,
    and an explicit Cancel / Save footer. Ticks are a draft (LayoutState.draft_csv) until Save."""
    def group(title, routes):
        return rx.vstack(
            rx.text(title, size="1", weight="bold", color=MUTED, letter_spacing="0.06em", text_transform="uppercase"),
            rx.box(*[rx.box(rx.checkbox(_QA_LABEL[r], checked=LayoutState.draft_list.contains(r),
                                        on_change=lambda _, r=r: LayoutState.toggle_pin(r), size="3"), padding="7px 8px")
                     for r in routes],
                   display="grid", grid_template_columns="repeat(auto-fit, minmax(200px, 1fr))", gap="2px 12px", width="100%"),
            spacing="1", align="start", width="100%")
    return rx.dialog.root(
        rx.dialog.trigger(rx.button(rx.icon("sliders-horizontal", size=15), "Edit Actions", variant="soft", color_scheme="gray", size="2",
                                    cursor="pointer", aria_label="Edit quick actions", title="Choose which shortcuts appear here")),
        rx.dialog.content(
            rx.hstack(rx.dialog.title("Choose your quick actions", margin="0", size="6"), rx.spacer(),
                      rx.text(LayoutState.draft_list.length(), " / ", len(QUICK_ACTIONS), " selected", size="2", color=MUTED),
                      align="center", width="100%", margin_bottom="14px"),
            rx.vstack(*[group(t, rs) for t, rs in QA_GROUPS], spacing="4", align="start", width="100%"),
            rx.divider(margin_y="16px"),
            rx.hstack(rx.button("Clear all", variant="soft", color_scheme="red", size="2", cursor="pointer", on_click=LayoutState.clear_pins),
                      rx.button("Select all", variant="soft", size="2", cursor="pointer", on_click=LayoutState.pin_all),
                      rx.button("Reset", variant="outline", color_scheme="gray", size="2", cursor="pointer", on_click=LayoutState.reset_pins),
                      spacing="2", wrap="wrap"),
            rx.divider(margin_y="16px"),
            rx.flex(rx.text("Changes apply only after you click Save.", size="2", color=MUTED), rx.spacer(),
                    rx.button("Cancel", variant="outline", color_scheme="gray", size="3", cursor="pointer", on_click=LayoutState.cancel_pins),
                    rx.button("Save", size="3", cursor="pointer", on_click=LayoutState.save_pins),
                    align="center", gap="12px", wrap="wrap", width="100%"),
            max_width="min(760px, 96vw)"),
        open=LayoutState.qa_open, on_open_change=LayoutState.set_qa_open)


def quick_actions_card() -> rx.Component:
    """Dashboard 'Quick Actions' panel: a responsive grid of tiles (auto-fit columns), each opening its form in a modal."""
    tiles = [rx.cond(LayoutState.pinned_list.contains(route),
                     rx.el.button(rx.center(rx.icon(ic, size=18, color=BLUE), class_name="qa-ic"), rx.el.span(lb, class_name="qa-lb"),
                                  type="button", class_name="qa-tile", title=lb, aria_label=lb, on_click=_quick_open(lb, route)))
             for lb, ic, route in QUICK_ACTIONS]
    return rx.box(
        rx.script(_QA_GUARD_JS),
        rx.hstack(rx.heading("Quick Actions", size="5", color=NAVY), rx.spacer(), _customize_actions(), align="center", margin_bottom="12px"),
        rx.cond(LayoutState.pinned_list.length() > 0,
                rx.box(*tiles, class_name="qa-grid"),
                rx.hstack(rx.icon("info", size=16, color=MUTED),
                          rx.text("No quick actions selected. Use Edit Actions to add some.", size="2", color=MUTED), spacing="2", align="center",
                          padding="10px 0")),
        width="100%", on_mount=LayoutState.cancel_pins, on_unmount=LayoutState.cancel_pins)


def _chip_item(p) -> rx.Component:
    """One pinned patient: click to open its context drawer; the x sits inside the chip's right edge."""
    cls = rx.cond(p["crit"] == "1", rx.cond(p["code"] == PC.code, "pt-chip crit active", "pt-chip crit"),
                  rx.cond(p["code"] == PC.code, "pt-chip active", "pt-chip"))
    return rx.box(
        rx.el.button(
            rx.cond(p["alert"] == "1", rx.icon("triangle-alert", size=14, color=DANGER)),
            rx.icon("user-round", size=14),
            rx.el.span(p["code"], " · ", p["name"], class_name="pt-chip-text"),
            type="button", class_name="pt-chip-main", on_click=PC.open_patient(p["code"]),
            title="View chart", aria_label=rx.cond(p["alert"] == "1", "View chart (allergy alert)", "View chart")),
        rx.el.button(rx.icon("x", size=13), type="button", class_name="pt-chip-x", on_click=PC.unpin(p["code"]),
                     title="Remove this patient from the top bar", aria_label="Remove patient from top bar"),
        class_name=cls)


def _overflow_item(p) -> rx.Component:
    """One overflowed patient inside the +N popover: switch to them (main button) or unpin (x)."""
    return rx.hstack(
        rx.el.button(rx.cond(p["alert"] == "1", rx.icon("triangle-alert", size=14, color=DANGER), rx.icon("user-round", size=14)),
                     rx.el.span(p["code"], " · ", p["name"], class_name="pt-chip-text"), type="button", class_name="pt-ov-main",
                     on_click=PC.open_patient(p["code"]), title="Switch to this patient", aria_label="Switch to patient " + p["code"]),
        rx.el.button(rx.icon("x", size=13), type="button", class_name="pt-chip-x", on_click=PC.unpin(p["code"]),
                     title="Unpin this patient", aria_label="Unpin patient " + p["code"]),
        spacing="1", align="center", width="100%", min_width="240px")


def _patient_chips() -> rx.Component:
    """Header chips: the 3 newest pinned patients stay visible; older ones live behind a clickable '+N' popover."""
    return rx.cond(PC.pinned.length() > 0, rx.hstack(
        rx.cond(PC.pinned.length() > 3, rx.popover.root(
            rx.popover.trigger(rx.el.button(rx.el.span("+", PC.pinned.length() - 3), type="button", class_name="pt-chip pt-chip-more",
                                            title="Show more pinned patients", aria_label="Show more pinned patients")),
            rx.popover.content(
                rx.text("More pinned patients", size="1", weight="bold", color=MUTED, margin_bottom="6px"),
                rx.vstack(rx.foreach(PC.pinned[:-3], _overflow_item), spacing="1", align="start"), padding="10px"))),
        rx.foreach(PC.pinned[-3:], _chip_item), spacing="2", align="center", wrap="nowrap", max_width="46vw",
        display=["none", "none", "flex", "flex"], class_name="cc-hdr-chips"))


def _patient_drawer() -> rx.Component:
    """Left slide-over (keeps the right side - row actions, tables, assistant - uncovered) with the current patient's safety info and one-click actions that keep the patient."""
    body = rx.vstack(
        rx.hstack(rx.center(rx.icon("user-round", size=22, color=BLUE), width="44px", height="44px", border_radius="50%", background=TINT),
                  rx.vstack(rx.heading(PC.name, size="4", color=NAVY), rx.text(PC.code, " · ", PC.meta, size="1", color=MUTED),
                            spacing="0", align="start"), rx.spacer(),
                  rx.dialog.close(rx.icon_button(rx.icon("x", size=16), variant="ghost", color_scheme="gray", cursor="pointer",
                                                 aria_label="Close patient panel", on_click=PC.set_open(False))),
                  align="center", width="100%"),
        rx.cond(PC.has_allergies,
                rx.box(rx.icon("triangle-alert", size=20), rx.vstack(
                    rx.text("ACTIVE ALLERGIES", size="1", weight="bold", letter_spacing="0.06em"),
                    rx.foreach(PC.allergies, lambda a: rx.hstack(
                        rx.badge(a["severity"], color_scheme="red", variant=rx.cond(a["level"] == "critical", "solid", "soft"), size="1"),
                        rx.text(a["text"], size="2"), spacing="2", align="center", wrap="wrap")),
                    spacing="1", align="start"), class_name="cc-alert", role="alert", width="100%"),
                rx.hstack(rx.icon("circle-check", size=16, color=ICON_MUTED), rx.text("No active allergies recorded", size="2", color=MUTED),
                          spacing="2", align="center")),
        rx.box(rx.text("LATEST VITALS", size="1", weight="bold", color=MUTED, letter_spacing="0.06em"),
               rx.cond(PC.vitals_line != "",
                       rx.vstack(rx.hstack(rx.text(PC.vitals_line, size="2", color=NAVY), status_badge(PC.vitals_flag),
                                           spacing="2", align="center", wrap="wrap"),
                                 rx.text("Measured ", PC.vitals_date, size="1", color=MUTED), spacing="1", align="start"),
                       rx.text("No vitals recorded yet", size="2", color=MUTED)),
               padding="12px", border=f"1px solid {BORDER}", border_radius="12px", background=SURFACE_ALT, width="100%"),
        rx.box(rx.hstack(rx.text("INSURANCE", size="1", weight="bold", color=MUTED, letter_spacing="0.06em"), rx.spacer(),
                         rx.cond(PC.ins_name != "", rx.button(rx.icon("shield-check", size=13), "Verify coverage", size="1", variant="soft", cursor="pointer",
                                                              on_click=PC.verify_coverage, title="Check the plan is active, the card is not expired and a member ID is on file")),
                         width="100%", align="center"),
               rx.cond(PC.ins_name != "",
                       rx.vstack(
                           rx.hstack(rx.text("Primary", size="1", color=MUTED), rx.text(PC.ins_name, size="2", weight="bold", color=NAVY),
                                     rx.cond(PC.ins_flag != "", status_badge(PC.ins_flag)), spacing="2", align="center", wrap="wrap"),
                           rx.text(PC.ins_detail, size="1", color=MUTED),
                           rx.cond(PC.ins2_name != "", rx.vstack(
                               rx.hstack(rx.text("Secondary", size="1", color=MUTED), rx.text(PC.ins2_name, size="2", weight="bold", color=NAVY),
                                         rx.cond(PC.ins2_flag != "", status_badge(PC.ins2_flag)), spacing="2", align="center", wrap="wrap"),
                                rx.text(PC.ins2_detail, size="1", color=MUTED), spacing="1", align="start")),
                           rx.cond(PC.check_line != "", rx.text(PC.check_line, size="1", color=rx.cond(PC.check_ok, MUTED, DANGER))),
                           spacing="1", align="start", margin_top="6px"),
                       rx.text("Self-pay (no insurance on file)", size="2", color=MUTED, margin_top="6px")),
               padding="12px", border=f"1px solid {BORDER}", border_radius="12px", background=SURFACE_ALT, width="100%"),
        rx.box(rx.text("MEDICAL HISTORY", size="1", weight="bold", color=MUTED, letter_spacing="0.06em"),
               rx.cond(PC.medical_history != "", rx.text(PC.medical_history, size="2", color=NAVY, white_space="pre-wrap"),
                       rx.text("No medical history recorded", size="2", color=MUTED)),
               padding="12px", border=f"1px solid {BORDER}", border_radius="12px", background=SURFACE_ALT, width="100%"),
        rx.box(rx.hstack(rx.text("CONSULTATION LOG", size="1", weight="bold", color=MUTED, letter_spacing="0.06em"),
                         rx.spacer(), rx.cond(PC.consult_total > 0, rx.text(PC.consult_total.to_string(), " total", size="1", color=MUTED)),
                         width="100%", align="center"),
               rx.cond(PC.consult_total > 0,
                       rx.vstack(rx.foreach(PC.consults, lambda c: rx.link(
                           rx.vstack(rx.hstack(rx.text(c["date"], size="1", weight="bold", color=NAVY), rx.text(c["physician"], size="1", color=MUTED),
                                               rx.spacer(), rx.text(c["code"], size="1", color=MUTED), width="100%", align="center"),
                                     rx.text(c["diagnosis"], size="2", color=NAVY), spacing="0", align="start", width="100%"),
                           href="/consultations?open=" + c["code"], underline="none", on_click=PC.set_open(False), width="100%",
                           class_name="nav-link", title="Open consultation " + c["code"])), spacing="1", width="100%", margin_top="6px"),
                       rx.text("No consultations yet", size="2", color=MUTED)),
               padding="12px", border=f"1px solid {BORDER}", border_radius="12px", background=SURFACE_ALT, width="100%"),
        rx.cond(PC.balance != "", rx.hstack(rx.icon("wallet", size=16, color=DANGER), rx.text("Outstanding balance:", size="2", color=MUTED),
                                            rx.text(PC.balance, size="2", weight="bold", color=NAVY), spacing="2", align="center")),
        rx.text("QUICK ACTIONS (for this patient)", size="1", weight="bold", color=MUTED, letter_spacing="0.06em", margin_top="6px"),
        rx.grid(rx.foreach(PC.new_links, lambda l: rx.link(
            rx.hstack(rx.icon(l["icon"], size=16), rx.text(l["label"], size="2"), spacing="2", align="center"),
            href=l["href"], underline="none", on_click=PC.set_open(False), class_name="nav-link")),
            columns="2", gap="6px", width="100%"),
        rx.hstack(rx.button("Refresh", variant="soft", size="2", cursor="pointer", on_click=PC.refresh_patient("")),
                  rx.button("Done with patient", variant="outline", color_scheme="gray", size="2", cursor="pointer", on_click=PC.clear),
                  spacing="2", margin_top="8px"),
        spacing="3", align="start", width="100%")
    return rx.drawer.root(
        rx.drawer.portal(rx.drawer.overlay(z_index="5", background="rgba(8,16,32,.45)"),
                         rx.drawer.content(rx.box(body, padding="18px", background=SURFACE, height="100%", overflow_y="auto",
                                                  width="min(380px, 100vw)", role="dialog", aria_label="Current patient"),
                                           top="0", left="0", right="auto", height="100%", width="min(380px, 100vw)")),
        open=PC.open, on_open_change=PC.set_open, direction="left")


def _sidebar() -> rx.Component:
    return rx.box(_nav_body(), width="250px", min_width="250px", padding="16px 12px", background=SURFACE,
                  border_right=f"1px solid {BORDER}", height="calc(100vh - 64px)", position="sticky", top="64px",
                  overflow_y="auto", display=["none", "none", "none", "block"], class_name="no-print cc-side")


def _drawer() -> rx.Component:
    return rx.drawer.root(
        rx.drawer.portal(rx.drawer.content(
            rx.box(rx.hstack(rx.icon("cross", color=BLUE, size=22), rx.text("CardiCue", weight="bold", color=NAVY),
                             margin_bottom="12px"), _nav_body(), padding="18px", background=SURFACE, height="100%",
                   width="270px"), top="0", left="0", height="100%", width="270px")),
        open=LayoutState.menu_open, on_open_change=LayoutState.set_menu_open, direction="left")


def _header() -> rx.Component:
    return rx.flex(
        rx.icon_button(rx.icon("menu", size=22), variant="ghost", on_click=LayoutState.set_menu_open(True),
                       display=["flex", "flex", "flex", "none"], color=NAVY, cursor="pointer"),
        rx.link(rx.hstack(rx.icon("cross", size=30, color=BLUE, stroke_width=3.5),
                          rx.heading("CardiCue", size="5", color=NAVY, weight="bold",
                                     display=["none", "block", "block", "block"]),
                          rx.heading("CMS", size="5", color=NAVY, display=["block", "none", "none", "none"]),
                          spacing="2", align="center"), href="/dashboard", underline="none"),
        rx.spacer(),
        _patient_chips(),
        rx.menu.root(
            rx.menu.trigger(rx.hstack(
                rx.center(rx.icon("user", size=18, color=NAVY), width="38px", height="38px", border_radius="50%", background=TINT),
                rx.text(AuthState.full_name, weight="medium", color=NAVY, display=["none", "none", "block", "block"], size="2"),
                rx.icon("chevron-down", size=16, color=NAVY), align="center", spacing="2", cursor="pointer")),
            rx.menu.content(
                rx.box(rx.vstack(rx.text(AuthState.full_name, weight="bold"), rx.text(AuthState.role, size="1", color=MUTED),
                                        spacing="0", align="start"), padding="6px 12px"),
                rx.menu.separator(),
                rx.menu.item(rx.icon("key-round", size=15), "Change password", on_click=AuthState.set_profile_open(True)),
                invites_menu_item(),
                rx.menu.item(rx.icon("scroll-text", size=15), "Audit log", on_click=rx.redirect("/audit-log")),
                rx.menu.separator(),
                rx.menu.item(rx.icon("log-out", size=15), "Logout", color="red", on_click=AuthState.logout))),
        rx.box(width="1px", height="28px", background=BORDER, margin_x="6px"),
        theme_toggle(),
        rx.button(rx.icon("log-out", size=18), rx.text("Logout", display=["none", "none", "block", "block"]), variant="ghost",
                  color=NAVY, size="3", cursor="pointer", on_click=AuthState.logout),
        align="center", gap="12px", padding="0 24px", height="64px", background=SURFACE, border_bottom=f"1px solid {BORDER}",
        position="sticky", top="0", z_index="20", class_name="no-print cc-hdr")


def _field(label, value, on_change, **kw):
    return rx.vstack(rx.text(label, size="2", weight="medium", color=NAVY),
                     rx.input(value=value, on_change=on_change, type="password", size="3", width="100%", **INPUT_DEFAULT,
                              **kw), spacing="1", width="100%", align="start")


def _profile_dialog() -> rx.Component:
    return rx.dialog.root(rx.dialog.content(
        rx.dialog.title("My Account"),
        rx.dialog.description(rx.hstack(rx.text("Signed in as"), rx.text(AuthState.username, weight="bold"),
                                        rx.badge(AuthState.role, color_scheme="blue"), spacing="2"), margin_bottom="12px"),
        rx.vstack(
            _field("Current password", AuthState.old_pass, AuthState.set_old_pass),
            _field("New password (min 8 characters)", AuthState.new_pass, AuthState.set_new_pass),
            _field("Confirm new password", AuthState.confirm_pass, AuthState.set_confirm_pass),
            rx.cond(AuthState.pass_error != "", rx.callout(AuthState.pass_error, icon="triangle-alert", color_scheme="red", size="1")),
            spacing="3"),
        rx.flex(rx.dialog.close(rx.button("Cancel", variant="soft", color_scheme="gray", cursor="pointer")),
                rx.button("Update password", on_click=AuthState.change_password, cursor="pointer"),
                gap="12px", justify="end", margin_top="18px"),
        max_width="420px"), open=AuthState.profile_open, on_open_change=AuthState.set_profile_open)


# Keyboard support for the calendar grid (audit 4.2): arrows move between slots, Enter / Space books the focused slot.
_CAL_KEYS_JS = """
(function(){if(window.__ccCalKeys)return;window.__ccCalKeys=1;
document.addEventListener('keydown',function(e){var t=e.target;if(!t||!t.classList||!t.classList.contains('cal-slot'))return;
var col=t.parentElement,i=Array.prototype.indexOf.call(col.children,t),n=null,k=e.key;
if(k==='ArrowDown')n=t.nextElementSibling;else if(k==='ArrowUp')n=t.previousElementSibling;
else if(k==='ArrowRight'||k==='ArrowLeft'){var d=col.parentElement,o=k==='ArrowRight'?d.nextElementSibling:d.previousElementSibling;
var c=o&&o.firstElementChild;n=c&&c.children[i];}
else if(k==='Enter'||k===' '){e.preventDefault();t.click();return;}
if(n&&n.focus){e.preventDefault();n.focus();}});})();
"""


def _tab(item) -> rx.Component:
    label, icon, route = item[0], item[1], item[2]
    active = _any_active(rx.State.router.url.path, [item])
    return rx.link(rx.icon(icon, size=14), rx.el.span(label), href=route, underline="none",
                   class_name=rx.cond(active, "sec-tab is-active", "sec-tab"), aria_current=rx.cond(active, "page", "false"))


def _section_tabs() -> rx.Component:
    """Top sub-navigation: the pages of the current sidebar category, on EVERY page of that category (lists, forms,
    logs), so module navigation is consistent. Pharmacies & Suppliers get a second 'Directory' switch."""
    path = rx.State.router.url.path
    blocks = []  # category pills (Patient Care: Patients, Appointments...) duplicated the sidebar - removed
    def switch(label, prefixes, tabs, aria):
        cond = prefixes[0]
        for pf in prefixes[1:]:
            cond = cond | pf
        return rx.cond(cond, rx.box(rx.el.span(label, class_name="sec-label"), *[_tab(t) for t in tabs],
                                    class_name="sec-tabs cc-sec no-print", role="navigation", aria_label=aria))
    sw = lambda *pf: [path.startswith(x) for x in pf]
    partners = rx.fragment(
        switch("Directory", sw("/pharmacies", "/suppliers"),
               [("Pharmacies (fulfil orders)", "briefcase-medical", "/pharmacies"), ("Suppliers (provide stock)", "truck", "/suppliers")],
               "Partner directory"),
        switch("Orders", sw("/medication-orders", "/dispensing-log"),
               [("Orders", "package", "/medication-orders"), ("Dispensing Log", "clipboard-list", "/dispensing-log")],
               "Medication order views"),
        switch("Insurance", sw("/insurance", "/coverage-rules", "/claims"),
               [("Plans", "shield-plus", "/insurance"), ("Claims", "file-check", "/claims"), ("Coverage Rules", "list-checks", "/coverage-rules")],
               "Insurance views"),
        switch("Physicians", sw("/physicians", "/schedule-exceptions"),
               [("Physician Records", "stethoscope", "/physicians"), ("Schedule Exceptions", "calendar-x", "/schedule-exceptions")],
               "Physician views"),
        switch("Stock", sw("/inventory", "/restock-log"),
               [("Stock Items", "boxes", "/inventory"), ("Supply Log", "package-check", "/restock-log")],
               "Inventory views"))
    return rx.fragment(*blocks, partners)


# Quick-action popup: opens a form page inside an overlay iframe (the page hides its own chrome when embedded),
# closes + refreshes the list once the record is saved. Plain DOM so it works from any page without a server round trip.
# SPEED: the iframe is a complete page load (JS, websocket, sign-in check, form data), which is what made every popup slow. So:
#   * the likely forms (the current module's "New" form + the first pinned quick action) are PRE-LOADED in a hidden, already-booted
#     overlay a couple of seconds after each page opens; clicking then just reveals it (no loading), the popup URL carries ?embed=1 so
#     the page skips its header / sidebar / drawers / chat (LayoutState.embed);
#   * a pre-loaded form is thrown away after 60 s (its dropdown data would age) and a fresh one is loaded in the background after use;
#   * nothing is pre-loaded on slow / data-saver connections or in a background tab.
_QUICK_JS = """
(function(){
var EMBED=window.top!==window.self;
if(EMBED){document.documentElement.classList.add('cc-embed');var p0=location.pathname;
setInterval(function(){var p=location.pathname;if(p!==p0&&p.indexOf('/new')<0&&p.indexOf('/edit')<0){p0=p;
try{window.parent.postMessage({ccDone:window.__ccCancel?0:1},location.origin);}catch(e){}}},250);
/* a dialog opened INSIDE the popup (e.g. Register new patient) only dims the iframe: tell the parent so its title bar is dimmed too */
var dimOn=false,dimQ=0;function dimCheck(){dimQ=0;var ov=document.querySelector('.rt-BaseDialogOverlay,.rt-DialogOverlay,[data-radix-dialog-overlay]');
var on=!!ov&&ov.getAttribute('data-state')!=='closed',col='';
if(on){try{col=getComputedStyle(ov,'::before').backgroundColor;if(!col||col==='rgba(0, 0, 0, 0)')col=getComputedStyle(ov).backgroundColor;}catch(e){}
if(!col||col==='rgba(0, 0, 0, 0)')col='rgba(0, 0, 0, 0.4)';}
if(on===dimOn)return;dimOn=on;try{window.parent.postMessage({ccDim:on?1:0,ccDimColor:col},location.origin);}catch(e){}}
new MutationObserver(function(){if(!dimQ)dimQ=requestAnimationFrame(dimCheck);}).observe(document.documentElement,{childList:true,subtree:true,attributes:true,attributeFilter:['data-state']});
return;}
if(window.ccQuick)return;
var PAT=%s, TITLES=%s, WARM={}, WARM_TTL=60000, cur=null, lastAct=Date.now(), lastPath='';
function full(u){return u+(u.indexOf('?')<0?'?':'&')+'embed=1';}
function purl(route){var pc=document.getElementById('cc-active-patient');var code=pc?pc.textContent.trim():'';
return (code&&PAT.indexOf(route)>-1)?route+'?patient_code='+encodeURIComponent(code):route;}
function make(route,title,url){
var o=document.createElement('div');o.className='cc-quick';o.setAttribute('role','dialog');o.setAttribute('aria-modal','true');
o.setAttribute('aria-label',title);o.setAttribute('aria-hidden','true');o.style.cssText='visibility:hidden;pointer-events:none;opacity:0';
var box=document.createElement('div');box.className='cc-quick-box';
var head=document.createElement('div');head.className='cc-quick-head';
var h=document.createElement('strong');h.textContent=title;
var x=document.createElement('button');x.type='button';x.className='cc-quick-x';x.setAttribute('aria-label','Close');x.textContent='×';
x.onclick=function(){close(false);};head.appendChild(h);head.appendChild(x);
var f=document.createElement('iframe');f.src=url;f.title=title;
box.appendChild(head);box.appendChild(f);o.appendChild(box);
o.addEventListener('mousedown',function(e){if(e.target===o)close(false);});
document.body.appendChild(o);
return {o:o,f:f,h:h,x:x,t:Date.now(),url:url,route:route,title:title};}
function drop(w){if(!w)return;try{w.o.remove();}catch(e){}if(WARM[w.url]===w)delete WARM[w.url];}
function warm(route,title){
if(document.visibilityState!=='visible'||(navigator.connection&&navigator.connection.saveData))return;
var u=full(purl(route));if(WARM[u]&&Date.now()-WARM[u].t<WARM_TTL)return;
drop(WARM[u]);var ks=Object.keys(WARM);if(ks.length>=2)drop(WARM[ks.sort(function(a,b){return WARM[a].t-WARM[b].t;})[0]]);
var w=make(route,title,u);WARM[u]=w;
setTimeout(function(){if(WARM[u]===w){drop(w);if(Date.now()-lastAct<300000)warm(route,title);}},WARM_TTL+500);}
function show(w,title){cur=w;if(title){w.h.textContent=title;w.o.setAttribute('aria-label',title);}
w.o.style.cssText='';w.o.removeAttribute('aria-hidden');w.o.id='cc-quick';document.body.style.overflow='hidden';w.x.focus();}
function close(refresh){var w=cur;cur=null;if(w){delete WARM[w.url];try{w.o.remove();}catch(e){}}
var o=document.getElementById('cc-quick');if(o)o.remove();document.body.style.overflow='';
if(refresh){Object.keys(WARM).forEach(function(k){drop(WARM[k]);});lastPath='';
var rb=document.getElementById('cc-refresh');if(rb)rb.click();else location.reload();
setTimeout(plan,1500);}else if(w)setTimeout(function(){warm(w.route,w.title);},1200);}
window.ccQuickClose=close;
window.ccQuick=function(route,title){close(false);var u=full(purl(route));var w=WARM[u];
if(w&&Date.now()-w.t<WARM_TTL){delete WARM[u];show(w,title);}else{drop(w);show(make(route,title,u),title);}};
function targets(){var p=location.pathname;if(/\\/(new|edit)(\\/|$)/.test(p)||p==='/login'||p==='/signup')return [];
var t=[],seg='/'+(p.split('/')[1]||'')+'/new';if(TITLES[seg])t.push(seg);
var pins='';try{pins=(localStorage.getItem('cc_quick_pins3')||'').replace(/"/g,'');}catch(e){}
if(!pins)pins=%s;pins.split(',').forEach(function(r){if(TITLES[r]&&t.indexOf(r)<0&&t.length<2)t.push(r);});
return t.slice(0,2);}
function plan(){var p=location.pathname;if(p===lastPath)return;lastPath=p;
setTimeout(function(){if(location.pathname!==p||cur)return;targets().forEach(function(r){warm(r,TITLES[r]);});},2500);}
['mousemove','keydown','pointerdown','touchstart'].forEach(function(ev){document.addEventListener(ev,function(){lastAct=Date.now();},{passive:true,capture:true});});
setInterval(plan,1500);plan();
document.addEventListener('keydown',function(e){if(e.key==='Escape'&&document.getElementById('cc-quick'))close(false);});
window.addEventListener('message',function(e){if(e.origin!==location.origin||!e.data)return;
if(e.data.ccDim!==undefined){var fr=document.querySelectorAll('.cc-quick iframe');for(var i=0;i<fr.length;i++){if(fr[i].contentWindow===e.source){
var q=fr[i].closest('.cc-quick');q.classList.toggle('cc-dim',e.data.ccDim===1);q.style.setProperty('--cc-dim',e.data.ccDimColor||'rgba(0,0,0,.4)');}}return;}
if(e.data.ccDone===undefined)return;
if(!cur||e.source!==cur.f.contentWindow)return;close(e.data.ccDone===1);});
})();
""" % (json.dumps(_PATIENT_ROUTES), json.dumps(_NEW_TITLES), json.dumps(QUICK_DEFAULT))


def shell(content: rx.Component, center: bool = True) -> rx.Component:
    """Wrap a page body in the application chrome. Content is hidden until the session is verified.
    center (default on every page): once the window is wider than the content's max-width, the spare space is split evenly, so the gap to the
    sidebar equals the gap to the right edge of the page (otherwise the content hugs the sidebar and all the slack lands on the right)."""
    full_only = lambda c: rx.cond(~LayoutState.embed, c)  # popup (?embed=1): these were only hidden with CSS, but still fully built
    return rx.cond(
        AuthState.is_authed,
        rx.box(rx.script(_CAL_KEYS_JS), rx.script(_QUICK_JS), rx.script(_HEARTBEAT_JS), rx.el.span(PC.code, id="cc-active-patient", hidden=True),
               rx.el.button("keep alive", id="cc-heartbeat", type="button", on_click=AuthState.touch, tab_index=-1, aria_hidden="true", style={"display": "none"}),
               full_only(rx.el.button("refresh", id="cc-refresh", type="button", on_click=LayoutState.refresh_list, tab_index=-1, aria_hidden="true", style={"display": "none"})),
               full_only(rx.el.a("Skip to main content", href="#main-content", class_name="cc-skip")), full_only(_header()), full_only(_drawer()),
               full_only(_patient_drawer()), full_only(_profile_dialog()), full_only(invites_dialog()), full_only(restock_dialog()),
               full_only(chatbot_toggle()), full_only(chatbot_panel()),
               rx.flex(full_only(_sidebar()),
                       rx.el.main(_section_tabs(), content, id="main-content", class_name=rx.cond(ChatbotState.open, "chat-open", ""), flex="1", min_width="0", padding=["14px", "16px", "18px", "18px"], max_width="1500px",
                                 margin_x="auto" if center else "0"),
                       align="start"),
               background=BG, min_height="100vh"),
        rx.center(rx.spinner(size="3"), height="100vh", background=BG))
