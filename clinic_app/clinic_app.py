# Copyright (c) 2026 Frances Angelica V. Tomales. All rights reserved.
# This source code is for educational/portfolio use only.
# Commercial use is strictly prohibited without written permission.
"""CardiCue – app entry point & routing."""
import reflex as rx

from .components.chatbot import CHAT_CSS, CHAT_KEY_JS
from .components.ui import MUTED, NAVY, SUCCESS, THEME_CSS, WARN, card, primary_btn
from .components.crud_views import form_page, list_page
from .components.layout import REFRESH_HANDLERS
from .pages.auth_pages import forgot_page, login_page
from .states.reset_pw import ResetState
from .pages.signup_page import signup_page
from .states.signup import SignupState
from .pages.dashboard import dashboard_page
from .states.dashboard import DashboardState
from .tenant_middleware import TenantMiddleware
from .observability import capture, init_sentry, setup_logging
from reflex.event import EventSpec

setup_logging()
init_sentry()


def _backend_error(exception: Exception) -> EventSpec:
    """Any exception inside an event handler: log it (PHI-scrubbed), report it, and tell the user something friendly."""
    import logging
    from .scope import ScopeViolation
    if isinstance(exception, ScopeViolation):  # a doctor tried to touch a record that is not theirs (scope.py): not an error of the app
        logging.getLogger("access").warning("blocked: %s", exception)
        return rx.toast.error(str(exception), duration=6000)
    logging.getLogger("events").error("event handler failed: %s", type(exception).__name__, exc_info=exception)
    capture(exception)
    return rx.toast.error("Something went wrong on our side. The error was logged - please try again.", duration=6000)

from .seed import init_db
from .states.auth import AuthState
from .states.audit import AuditState
from .states.billing import ChargeState, ClaimState, CoverageRuleState, InsuranceState, PaymentState, ServiceState
from .states.clinical import AllergyState, AppointmentState, ConsultationState, VitalsState
from .states.people import ExceptionState, PatientState, PharmacyState, PhysicianState
from .states.pharmacy import DispensingLogState, InventoryState, OrderState, RestockLogState, RestockState, SupplierState

init_db()

# Sticky Actions column: show the divider only when a table overflows horizontally AND is not scrolled fully to the right.
SCROLL_WATCH_JS = """
(function(){
  function scroller(box){
    var els=[box].concat([].slice.call(box.querySelectorAll('*')));
    for(var i=0;i<els.length;i++){var e=els[i];if(e.scrollWidth>e.clientWidth+1){var o=getComputedStyle(e).overflowX;if(o==='auto'||o==='scroll')return e;}}
    return null;
  }
  function update(){
    document.querySelectorAll('.cc-list').forEach(function(box){
      var sc=scroller(box);
      var on=!!sc && (sc.scrollLeft+sc.clientWidth<sc.scrollWidth-1);
      box.classList.toggle('cc-overflow',on);
    });
  }
  var t=null;function soon(){if(t)return;t=setTimeout(function(){t=null;update();},60);}
  window.addEventListener('resize',soon);
  document.addEventListener('scroll',soon,true);
  new MutationObserver(soon).observe(document.documentElement,{childList:true,subtree:true});
  soon();
})();
"""

app = rx.App(
    backend_exception_handler=_backend_error,
    stylesheets=["/print.css"],
    head_components=[
        rx.el.link(rel="icon", href="/favicon.svg", type="image/svg+xml"),
        rx.el.style(THEME_CSS),  # light/dark colour tokens + sidebar styles
        rx.el.style(CHAT_CSS),
        rx.script(CHAT_KEY_JS),
        rx.script(SCROLL_WATCH_JS),  # adds .cc-overflow to a list table only while it really scrolls sideways
    ],
)
app.add_middleware(TenantMiddleware())

try:  # 23:59 clinic-local job: Pending Arrival -> No Show only; nothing is auto-completed (see rollover.py)
    from .rollover import rollover_loop
    app.register_lifespan_task(rollover_loop)
except Exception:  # older Reflex without lifespan tasks: the dashboard load still performs the catch-up
    pass

app.add_page(lambda: rx.fragment(), route="/", on_load=rx.redirect("/dashboard"), title="CardiCue")
# "Invoices" is what staff search for: it is the Charges list (each charge is an invoice line; Payments settle them)
app.add_page(lambda: rx.fragment(), route="/invoices", on_load=rx.redirect("/charges"), title="Invoices · CardiCue")
app.add_page(login_page, route="/login", title="Sign in · CardiCue",
             on_load=AuthState.redirect_if_authed)
app.add_page(forgot_page, route="/forgot-password", title="Forgot password · CardiCue", on_load=AuthState.redirect_if_authed)
app.add_page(signup_page, route="/signup", title="Create account · CardiCue",
             on_load=[AuthState.redirect_if_authed, SignupState.prefill])


def register_crud(S, perm_read: str = "", perm_write: str = "", **kw):
    r = S.CFG.route
    t = S.CFG.plural
    REFRESH_HANDLERS[r] = S.load_list  # popup saved -> reload just this list (see LayoutState.refresh_list)
    app.add_page(lambda: list_page(S, **kw), route=r, title=f"{t} · CardiCue",
                 on_load=[AuthState.require_auth, S.load_list])
    app.add_page(lambda: form_page(S), route=r + "/new", title=f"Add {S.CFG.singular} · CardiCue",
                 on_load=[AuthState.require_auth, S.load_form])
    app.add_page(lambda: form_page(S), route=r + "/edit/[code]", title=f"Edit {S.CFG.singular} · CardiCue",
                 on_load=[AuthState.require_auth, S.load_form])


def _pay_stats():
    S = PaymentState

    def tile(label, key, color):
        return card(rx.text(label, size="2", color=MUTED), rx.heading(S.stats[key], size="6", color=color),
                    padding="14px 18px")
    return rx.grid(tile("Collected (all time)", "paid", SUCCESS), tile("Collected today", "today", NAVY),
                   tile("Pending balance", "pending", WARN), tile("Transactions", "count", NAVY),
                   columns=rx.breakpoints(initial="2", md="4"), spacing="3", margin_bottom="14px", width="100%")


def _pdf_button(handler, title: str, field: str = "code"):
    """Row action that downloads a PDF generated by `handler(row[field])`."""
    return lambda r: rx.tooltip(rx.icon_button(rx.icon("file-down", size=15), variant="soft", color_scheme="blue", size="1",
                                               cursor="pointer", aria_label=title + " for " + r[field], on_click=handler(r[field])),
                                content=title)


def _wc_dialog():
    """Standing 'last walk-in' time of one doctor (doctors: their own; admins: anyone's)."""
    S = ExceptionState
    return rx.dialog.root(rx.dialog.content(
        rx.dialog.title("Last walk-in time"),
        rx.dialog.description(rx.text("After this time of day the doctor takes no more walk-ins. Use Add Exception to change it for a specific date.",
                                      size="2", color=MUTED)),
        rx.vstack(
            rx.vstack(rx.text("Doctor", size="2", weight="bold", color=NAVY),
                      rx.select(S.wc_opts, value=S.wc_doc, on_change=S.set_wc_doc, width="100%"), spacing="1", align="start", width="100%"),
            rx.vstack(rx.text("Last walk-in (empty = until the end of the shift)", size="2", weight="bold", color=NAVY),
                      rx.input(type="time", value=S.wc_time, on_change=S.set_wc_time, width="100%"), spacing="1", align="start", width="100%"),
            spacing="3", margin_top="12px", width="100%"),
        rx.flex(rx.dialog.close(rx.button("Cancel", variant="soft", color_scheme="gray", cursor="pointer")),
                rx.button(rx.icon("save", size=15), "Save", cursor="pointer", on_click=S.save_wc), spacing="3", justify="end", margin_top="18px"),
        max_width="440px"), open=S.wc_open, on_open_change=S.set_wc_open)


register_crud(ExceptionState, header_extra=_wc_dialog(), toolbar_extra=rx.button(
    rx.icon("clock", size=15), "Last walk-in time", variant="soft", cursor="pointer", on_click=ExceptionState.open_wc))
for st in (AppointmentState, PhysicianState, PharmacyState, VitalsState, AllergyState, ServiceState, InsuranceState, CoverageRuleState, ClaimState, ChargeState, SupplierState):
    register_crud(st)
register_crud(InventoryState, extra_actions=lambda r: rx.button(
    rx.icon("package-plus", size=13), "Restock", size="1", variant="soft", cursor="pointer", title="Request or receive stock for this item",
    on_click=RestockState.open_for(r["code"])))


def _supply_actions(r):
    """Supply Log row actions: receive a pending delivery, or cancel the request."""
    return rx.cond(r["status"] == "Pending Delivery", rx.hstack(
        rx.button(rx.icon("package-check", size=13), "Receive", size="1", variant="soft", cursor="pointer", title="Stock arrived: receive it",
                  on_click=RestockState.open_receive_log(r["code"])),
        rx.icon_button(rx.icon("ban", size=14), size="1", variant="soft", color_scheme="gray", cursor="pointer", title="Cancel this request",
                       aria_label="Cancel stock request", on_click=RestockLogState.cancel_request(r["code"])),
        spacing="1"), rx.fragment())


app.add_page(lambda: list_page(RestockLogState, extra_actions=_supply_actions, toolbar_extra=primary_btn(
    "Receive Stock", "package-plus", on_click=RestockState.open_receive_new, title="Record a delivery and update stock")),
             route="/restock-log", title="Supply Log · CardiCue", on_load=[AuthState.require_auth, RestockLogState.load_list])
REFRESH_HANDLERS["/restock-log"] = RestockLogState.load_list
app.add_page(lambda: list_page(DispensingLogState), route="/dispensing-log", title="Dispensing Log · CardiCue",
             on_load=[AuthState.require_auth, DispensingLogState.load_list])
REFRESH_HANDLERS["/dispensing-log"] = DispensingLogState.load_list
register_crud(PatientState, extra_actions=_pdf_button(PatientState.statement_pdf, "Statement of account (PDF)"))
def _cert_dialog():
    """Medical certificate options (purpose, rest days, remarks) shown from a Consultations row action."""
    S = ConsultationState
    lab = lambda t: rx.text(t, size="2", weight="bold", color=NAVY)  # noqa: E731
    return rx.dialog.root(rx.dialog.content(
        rx.dialog.title("Medical certificate"),
        rx.dialog.description(rx.text("For consultation ", S.cert_code, ". The diagnosis is taken from the visit note.", size="2", color=MUTED)),
        rx.vstack(
            rx.vstack(lab("Issued for (optional)"), rx.input(value=S.cert_purpose, on_change=S.set_cert_purpose, max_length=120, width="100%",
                                                           placeholder="e.g. work, school, travel"), spacing="1", align="start", width="100%"),
            rx.vstack(lab("Days of rest (0 = none)"), rx.input(value=S.cert_days, on_change=S.set_cert_days, type="number", min=0, max=60,
                                                              width="100%"), spacing="1", align="start", width="100%"),
            rx.vstack(lab("Remarks (optional)"), rx.text_area(value=S.cert_remarks, on_change=S.set_cert_remarks, max_length=400, width="100%",
                                                             rows="3"), spacing="1", align="start", width="100%"),
            rx.checkbox("Also bill the Medical Certificate fee to this visit", checked=S.cert_bill, on_change=S.set_cert_bill, size="2"),
            spacing="3", margin_top="12px", width="100%"),
        rx.flex(rx.dialog.close(rx.button("Cancel", variant="soft", color_scheme="gray", cursor="pointer")),
                rx.button(rx.icon("file-down", size=15), "Generate PDF", cursor="pointer", on_click=S.medcert_pdf),
                spacing="3", justify="end", margin_top="18px"), max_width="460px"),
        open=S.cert_open, on_open_change=S.set_cert_open)


register_crud(ConsultationState, header_extra=_cert_dialog(), extra_actions=lambda r: rx.hstack(
    _pdf_button(ConsultationState.prescription_pdf, "E-prescription (PDF)")(r),
    rx.tooltip(rx.icon_button(rx.icon("file-badge", size=15), variant="soft", color_scheme="green", size="1", cursor="pointer",
                              aria_label="Medical certificate for " + r["code"], on_click=ConsultationState.open_cert(r["code"])),
               content="Medical certificate (PDF)"), spacing="1"))
register_crud(OrderState, extra_actions=_pdf_button(OrderState.prescription_pdf, "E-prescription (PDF)"))
register_crud(PaymentState, header_extra=_pay_stats(),
              extra_actions=lambda r: rx.cond(r["status"] == "Paid", _pdf_button(PaymentState.receipt_pdf, "Download receipt (PDF)")(r),
                                              rx.el.span(rx.icon_button(rx.icon("file", size=15), variant="soft", color_scheme="gray", size="1",
                                                                        disabled=True, aria_label="Receipt not available until paid"),
                                                         title="Receipt is available once the payment is Paid")))

app.add_page(lambda: list_page(AuditState), route="/audit-log", title="Audit Log · CardiCue",
             on_load=[AuthState.require_auth, AuditState.load_list])

app.add_page(dashboard_page, route="/dashboard", title="Dashboard · CardiCue",
             on_load=[AuthState.require_auth, DashboardState.load, DashboardState.deep_link])
REFRESH_HANDLERS["/dashboard"] = DashboardState.load

# REST API (/api/v1/*, /health, /ready). Reflex 0.11 has no `app.mount`: the API is attached through `api_transformer`.
# (The old `app.mount(...)` inside try/except silently did nothing, so the API was never served.)
from .api import create_api_app

app.api_transformer = create_api_app()
