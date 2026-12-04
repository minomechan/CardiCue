# Copyright (c) 2026 Frances Angelica V. Tomales. All rights reserved.
# This source code is for educational/portfolio use only.
# Commercial use is strictly prohibited without written permission.
import reflex as rx

from ..components.layout import quick_actions_card, shell
from ..components.ui import (BLUE, BORDER, DANGER, DANGER_BG, DANGER_BORDER, DANGER_TITLE, ICON_MUTED, MUTED, NAVY, SUCCESS,
                             SUCCESS_BG, SUCCESS_BORDER, SURFACE, TINT, TINT_BORDER, WARN, card, status_badge)
from ..states.clinical import APPT_STATUSES
from ..components.dock import dock_init_script
from ..states.dash_layout import DEFAULT_TREE, SECTIONS, DashLayoutState as L
from ..states.dashboard import TODAY_FILTERS, DashboardState as D, GlobalSearchState as GS
from ..states.pharmacy import RestockState
from ..states.context import PatientContextState as PC


_PESO_FMT = "(v) => '\u20b1' + Number(v).toLocaleString('en-PH')"  # JS arrow fn: 1500 -> ₱1,500


def _delta_view(key: str) -> rx.Component:
    """Up = green arrow, down = red arrow, flat = neutral grey dash (a 0% change must not look like growth)."""
    up = D.kpi[key + "_up"]
    return rx.cond(
        up == "-",
        rx.hstack(rx.icon("minus", size=14), rx.text("No change", size="2", weight="medium"), color=MUTED, spacing="1", align="center"),
        rx.cond(up == "1",
                rx.hstack(rx.icon("arrow-up", size=14), rx.text(D.kpi[key + "_d"], size="2", weight="medium"),
                          color=SUCCESS, spacing="0", align="center"),
                rx.hstack(rx.icon("arrow-down", size=14), rx.text(D.kpi[key + "_d"], size="2", weight="medium"),
                          color=DANGER, spacing="0", align="center")))


def _kpi(icon: str, title: str, key: str, trend: bool = True, action=None) -> rx.Component:
    return card(
        rx.hstack(rx.center(rx.icon(icon, size=22, color=BLUE), width="44px", height="44px", border_radius="12px", background=TINT),
                  rx.spacer(), action if action is not None else rx.fragment(), align="center"),
        rx.text(title, size="3", weight="bold", color=NAVY, margin_top="10px"),
        rx.hstack(rx.heading(D.kpi[key], size="8", color=NAVY), *([_delta_view(key)] if trend else []), align="end", spacing="3"),
        rx.text("vs previous period", size="1", color=MUTED) if trend else rx.text("on duty today", size="1", color=MUTED))


def _alerts() -> rx.Component:
    return rx.cond(
        D.alerts.length() > 0,
        rx.flex(
            rx.hstack(rx.icon("triangle-alert", size=34, color=DANGER), rx.heading("Inventory Alerts", size="5", color=DANGER_TITLE),
                      align="center", spacing="3", min_width="230px"),
            rx.flex(rx.foreach(D.alerts, lambda a: rx.hstack(
                rx.icon("circle-alert", size=24, color=DANGER),
                rx.vstack(rx.text(a["name"], weight="bold", color=NAVY, size="2"), rx.text(a["msg"], size="1", color=MUTED),
                          spacing="0", align="start"),
                rx.button(rx.icon("package-plus", size=13), "Restock", size="1", variant="soft", color_scheme="red", cursor="pointer",
                          on_click=RestockState.open_for(a["code"])), align="center", spacing="2",
                padding="4px 18px", border_left=f"1px solid {DANGER_BORDER}")), wrap="wrap", gap="8px", flex="1"),
            rx.button(rx.icon("boxes", size=13),"Open inventory", variant="soft", color_scheme="red", cursor="pointer", on_click=rx.redirect("/inventory")),
            align="center", wrap="wrap", gap="12px", padding="16px 20px", background=DANGER_BG, border=f"1px solid {DANGER_BORDER}",
            border_radius="14px"),
        rx.hstack(rx.icon("circle-check", color=SUCCESS), rx.text("All inventory levels are healthy.", color=SUCCESS, weight="medium"),
                  padding="14px 20px", background=SUCCESS_BG, border=f"1px solid {SUCCESS_BORDER}", border_radius="14px"))


def _safety_item(icon, title_color, r, text, badge=None):
    """Clinical row: the action is always 'View Chart' (opens the patient context drawer)."""
    return rx.hstack(
        rx.icon(icon, size=18, color=title_color),
        rx.vstack(rx.text(r["name"], size="2", weight="bold", color=NAVY), rx.text(text, size="1", color=MUTED), spacing="0", align="start"),
        rx.spacer(), *([badge] if badge is not None else []),
        rx.tooltip(rx.icon_button(rx.icon("file-heart", size=13), size="1", variant="ghost", color_scheme="gray", cursor="pointer",
                aria_label="View chart for " + r["name"], on_click=PC.open_patient(r["code"])), content="View Chart"),
                align="center", spacing="2", padding="8px 4px", border_top=f"1px solid {BORDER}", width="100%")


def _safety_section(title, count, items, empty):
    return rx.vstack(
        rx.hstack(rx.text(title, size="2", weight="bold", color=NAVY), rx.badge(count, color_scheme=rx.cond(count > 0, "red", "green"), size="1"),
                  align="center", spacing="2"),
        rx.cond(count > 0, rx.vstack(items, spacing="0", width="100%"), rx.text(empty, size="2", color=MUTED)),
        spacing="1", align="start", width="100%", min_width="0")


def _clinical_safety() -> rx.Component:
    """Medical risk ONLY (severe allergies, critical vitals) for the patients booked TODAY. Administrative follow-ups live in Front-Desk Follow-Ups."""
    return card(
        rx.hstack(rx.icon("shield-alert", size=22, color=DANGER), rx.heading("Clinical Safety", size="5", color=NAVY), rx.badge("Today's patients", variant="soft", size="1"), rx.spacer(),
                  rx.button("Allergies", size="1", variant="soft", cursor="pointer", on_click=rx.redirect("/allergies")),
                  rx.button("Vitals", size="1", variant="soft", cursor="pointer", on_click=rx.redirect("/vitals")),
                  align="center", margin_bottom="10px", wrap="wrap", gap="8px"),
        rx.box(
            _safety_section("Severe / life-threatening allergies", D.safety_allergy_count,
                            rx.foreach(D.safety_allergy_patients, lambda r: _safety_item("triangle-alert", DANGER, r, r["text"])),
                            "No severe allergies among today's patients."),
            _safety_section("Critical vitals (last 7 days)", D.safety_vitals.length(),
                            rx.foreach(D.safety_vitals, lambda r: _safety_item("activity", DANGER, r, r["date"], status_badge(r["flag"], size="1"))),
                            "No critical readings for today's patients."),
            grid_template_columns="repeat(auto-fit, minmax(230px, 1fr))", gap="16px", width="100%", display="grid"))


def _status_menu(r, code_key: str = "code") -> rx.Component:
    """Status pill that opens a menu: staff advance a visit's status right where they see it."""
    return rx.menu.root(
        rx.menu.trigger(rx.box(status_badge(r["status"]), rx.icon("chevron-down", size=12, color=MUTED), class_name="st-pill",
                               title="Click to change status", role="button", tab_index=0, aria_label="Change status for " + r[code_key])),
        rx.menu.content(*[rx.menu.item(st, cursor="pointer", on_click=D.set_status(r[code_key], st)) for st in APPT_STATUSES]))


def _followup_noshow(r) -> rx.Component:
    # data-age (days ago) is read by dock.js `fit`, which decides how many of these rows fit beside Today's Patients
    return rx.hstack(
        rx.icon("calendar-x", size=18, color=DANGER),
        rx.vstack(rx.hstack(rx.text(r["name"], size="2", weight="bold", color=NAVY),
                            rx.cond(r["count"] != "1", rx.badge(r["count"] + " missed", color_scheme="red", variant="soft", size="1")),
                            spacing="2", align="center", wrap="wrap"),
                  rx.text(r["text"], size="1", color=MUTED), spacing="0", align="start", min_width="0"),
        rx.spacer(),
        rx.tooltip(rx.icon_button(rx.icon("calendar-plus", size=13), size="1", variant="ghost", color_scheme="gray", cursor="pointer",
                                  aria_label="Reschedule " + r["name"], on_click=rx.redirect("/appointments/new?patient_code=" + r["code"])),
                   content="Reschedule Appointment"),
        rx.tooltip(rx.icon_button(rx.icon("file-heart", size=13), size="1", variant="ghost", color_scheme="gray", cursor="pointer",
                                  aria_label="View chart for " + r["name"], on_click=PC.open_patient(r["code"])), content="View Chart"),
        align="center", spacing="2", padding="8px 4px", border_top=f"1px solid {BORDER}", width="100%",
        custom_attrs={"data-age": r["age"]})


def _followups() -> rx.Component:
    """Administrative / retention work for the front desk, kept apart from clinical risk."""
    return card(
        rx.hstack(rx.icon("phone-call", size=22, color=BLUE), rx.heading("Front-Desk Follow-Ups", size="5", color=NAVY), rx.spacer(),
                  rx.button("Appointments", size="1", variant="soft", cursor="pointer", on_click=rx.redirect("/appointments")),
                  align="center", margin_bottom="10px", wrap="wrap", gap="8px"),
        rx.vstack(
            rx.vstack(
                rx.hstack(rx.text("No-shows to follow up (", rx.el.span("7", id="cc-fu-days"), " days)", size="2", weight="bold", color=NAVY),
                          rx.badge(D.safety_noshow.length(), color_scheme=rx.cond(D.safety_noshow.length() > 0, "amber", "green"), size="1", id="cc-fu-count"),
                          align="center", spacing="2"),
                rx.cond(D.safety_noshow.length() > 0, rx.vstack(rx.foreach(D.safety_noshow, _followup_noshow), spacing="0", width="100%", id="cc-fu-list"),
                        rx.text("No missed appointments.", size="2", color=MUTED)),
                spacing="1", align="start", width="100%"),
            spacing="4", width="100%"),)


def _empty_today(filtered) -> rx.Component:
    """One empty state for the whole widget: primary = schedule, secondary = walk-in."""
    return rx.center(
        rx.vstack(
            rx.icon("calendar-x", size=30, color=ICON_MUTED),
            rx.text(rx.cond(filtered, "No patients in this group.", "No patients scheduled today."), color=MUTED, size="2"),
            rx.cond(filtered, rx.fragment(), rx.hstack(
                rx.button(rx.icon("calendar-plus", size=14), "Schedule Appointment", size="2", cursor="pointer", on_click=rx.redirect("/appointments/new")),
                rx.button(rx.icon("user-plus", size=14), "Check In Walk-In", size="2", variant="outline", color_scheme="gray", cursor="pointer",
                          on_click=D.check_in_walkin), spacing="2", wrap="wrap", justify="center")),
            align="center", spacing="3"
        ),
        padding="28px",
        flex="1",
        width="100%",
        min_height="0",
    )


def _today_row(r) -> rx.Component:
    return rx.flex(
        rx.text(r["time"], weight="medium", color=NAVY, min_width="74px", size="2", white_space="nowrap"),
        rx.vstack(rx.text(r["pid"] + " - " + r["patient"], size="2", color=NAVY, weight="medium", overflow="hidden", text_overflow="ellipsis",
                          white_space="nowrap", max_width="100%"),
                  rx.text(r["doctor"] + " · " + r["type"], size="1", color=MUTED, white_space="nowrap"),
                  spacing="0", align="start", flex="1", min_width="0"),
        _status_menu(r),
        padding="10px 4px", border_top=f"1px solid {BORDER}", align="center", gap="10px", width="100%")


def _today_pill(f: str) -> rx.Component:
    on = D.today_filter == f
    return rx.el.button(f, rx.el.span("(" + D.today_counts[f].to_string() + ")", class_name="n"), type="button",
                        class_name=rx.cond(on, "tp-pill on", "tp-pill"), on_click=D.set_today_filter(f), aria_pressed=on)


def _today_patients() -> rx.Component:
    """ONE live queue replacing 'Today's Schedule' + 'Patient Flow Feed': chronological, filterable, status editable inline."""
    return card(
        rx.hstack(
            rx.heading("Today's Patients", size="5", color=NAVY),
            rx.spacer(),
            rx.button("View All", size="2", cursor="pointer", on_click=rx.redirect("/appointments")),
            margin_bottom="10px",
            width="100%",
        ),
        rx.flex(*[_today_pill(f) for f in TODAY_FILTERS], gap="8px", wrap="wrap", margin_bottom="6px", width="100%"),
        rx.cond(
            D.today_filtered.length() > 0,
            rx.vstack(rx.foreach(D.today_filtered, _today_row), spacing="0", width="100%"),
            _empty_today(D.today_rows.length() > 0),
        ),
        display="flex",
        flex_direction="column",
        height="100%",
        width="100%",
        flex="1",
        min_width="0",
    )


def _recent_table() -> rx.Component:
    heads = ["Appointment ID", "Patient ID", "Patient Name", "Date", "Time", "Physician", "Type", "Status"]
    widths = [140, 100, 200, 124, 96, 210, 124, 150]  # fixed grid: columns / rows stay put when paging (long text wraps, never cut)
    return card(
        rx.heading("Recent Appointments Log", size="5", color=NAVY, margin_bottom="12px"),
        rx.box(rx.table.root(
            rx.table.header(rx.table.row(*[rx.table.column_header_cell(h, white_space="nowrap", width=f"{w}px") for h, w in zip(heads, widths)])),
            rx.table.body(rx.foreach(D.recent, lambda r: rx.table.row(
                rx.table.cell(r["code"], white_space="nowrap", weight="bold"), rx.table.cell(r["pid"]), rx.table.cell(r["patient"], white_space="nowrap"),
                rx.table.cell(rx.hstack(rx.text(r["date"]), spacing="1", align="center"), white_space="nowrap"),
                rx.table.cell(r["time"], white_space="nowrap"), rx.table.cell(r["doctor"]), rx.table.cell(r["type"], white_space="nowrap"),
                rx.table.cell(_status_menu(r)), class_name="row-hover"))),
            variant="ghost", size="2", width="100%"), overflow_x="auto", class_name="cc-list cc-fixed cc-tall5",
                style={"--cc-cols": f"{sum(widths)}px", "--cc-extra": "0px"}),
        rx.flex(rx.text("Newest first · click a status to update it", size="2", color=MUTED), rx.spacer(),
                rx.hstack(
                    rx.icon_button(rx.icon("chevron-left", size=16), variant="outline", color_scheme="gray", disabled=D.recent_page <= 1,
                                   on_click=D.recent_prev, cursor="pointer", aria_label="Previous", size="1"),
                    rx.foreach(D.recent_page_numbers, lambda p: rx.button(
                        p, size="1", cursor="pointer", variant=rx.cond(p == D.recent_page, "solid", "outline"),
                        color_scheme=rx.cond(p == D.recent_page, "blue", "gray"), on_click=D.set_recent_page(p))),
                    rx.icon_button(rx.icon("chevron-right", size=16), variant="outline", color_scheme="gray",
                                   disabled=D.recent_page >= D.recent_pages, on_click=D.recent_next, cursor="pointer",
                                   aria_label="Next", size="1"), spacing="2"), margin_top="14px", wrap="wrap", gap="8px"))


def _week_cell(r, i: int) -> rx.Component:
    """One shift block, drawn like an event on the Appointments calendar (tinted fill + coloured left edge)."""
    return rx.box(
        rx.cond(r[f"h{i}"] != "",
                rx.box(rx.text(r[f"s{i}"], size="1", weight="bold", color=NAVY, white_space="nowrap", line_height="1.2"),
                       rx.text(r[f"e{i}"], size="1", color=NAVY, white_space="nowrap", line_height="1.2"),
                       class_name="wk-shift", background=r["bg"], border_left="4px solid " + r["bar"].to(str),
                       title=r["name"] + " " + r[f"h{i}"]),
                rx.text("Off", size="1", color=MUTED, class_name="wk-off")),
        class_name=rx.cond(D.week_days[i]["today"] == "1", "wk-cell today", "wk-cell"))


def _week_row(r) -> rx.Component:
    return rx.box(
        rx.box(rx.text(r["name"], weight="bold", size="2", color=NAVY), rx.text(r["spec"], size="1", color=MUTED),
               class_name="wk-who"),
        *[_week_cell(r, i) for i in range(7)], class_name="wk-row")


def _week_grid() -> rx.Component:
    head = rx.box(
        rx.box(class_name="wk-who"),
        rx.foreach(D.week_days, lambda d: rx.box(
            rx.text(d["d"], size="1", weight="bold", color=rx.cond(d["today"] == "1", BLUE, MUTED), letter_spacing="0.04em",
                    text_transform="uppercase"),
            rx.center(d["num"], class_name="wk-num",
                      background=rx.cond(d["today"] == "1", "var(--cc-accent-solid)", "transparent"),
                      color=rx.cond(d["today"] == "1", "white", NAVY)),
            class_name=rx.cond(d["today"] == "1", "wk-head today", "wk-head"))),
        class_name="wk-row wk-hrow")
    return rx.box(rx.box(head, rx.foreach(D.week_sched, _week_row), class_name="wk-inner"), class_name="wk-grid")


def _docs_dialog() -> rx.Component:
    """Who is on duty today, plus the full weekly schedule underneath (always shown, so an empty day still tells you who is in next)."""
    return rx.dialog.root(rx.dialog.content(
        rx.dialog.title("Physicians Available Today"),
        rx.dialog.description(D.today_label),
        rx.cond(D.docs_today.length() > 0,
                rx.vstack(rx.foreach(D.docs_today, lambda d: rx.hstack(
                    rx.icon("user-round", color=BLUE), rx.vstack(rx.text(d["name"], weight="bold"), rx.text(d["spec"], size="1", color=MUTED),
                                                                 spacing="0", align="start"),
                    rx.spacer(), rx.badge(d["hours"], variant="soft"), align="center", width="100%", padding="8px 0",
                    border_bottom=f"1px solid {BORDER}")), width="100%", margin_top="10px"),
                rx.callout("No physicians are scheduled today. The weekly schedule below shows who is in next.", icon="info", size="1",
                           margin_top="10px")),
        rx.heading("Weekly schedule", size="3", color=NAVY, margin_top="18px", margin_bottom="6px"),
        rx.cond(D.week_sched.length() > 0, _week_grid(),
                rx.text("No active physicians yet.", color=MUTED, size="2")),
        rx.flex(rx.button("Manage physicians", variant="soft", cursor="pointer", on_click=rx.redirect("/physicians")),
                rx.dialog.close(rx.button("Close", cursor="pointer")), gap="12px", justify="end", margin_top="16px"), max_width="860px"),
        open=D.docs_open, on_open_change=D.set_docs_open)


def _search_box() -> rx.Component:
    """Global search to the left of 'Customize layout': type 2+ characters, pick a result."""
    res = rx.box(
        rx.foreach(GS.results, lambda r: rx.el.button(
            rx.el.span(r["kind"], class_name="gs-kind"),
            rx.el.span(rx.el.strong(r["label"]), rx.el.small(r["sub"]), class_name="gs-main"),
            type="button", class_name="cb-opt gs-row",
            on_click=[rx.cond(r["kind"] == "Patient", PC.open_patient(r["code"]), rx.redirect(r["route"])), GS.clear]
        )),
        rx.cond(GS.results.length() == 0, rx.text("No matches", size="2", color=MUTED, padding="8px 12px")),
        class_name="cb-list gs-list", role="listbox")
    return rx.box(
        rx.el.div(
            rx.icon("search", size=16, color=MUTED, class_name="gs-ic"),
            rx.el.input(value=GS.q, on_change=GS.set_q, placeholder="Search patients, appointments, or invoices...", auto_complete="off",
                        aria_label="Search patients, appointments, or invoices", class_name="ss-input gs-input",
                        on_key_down=lambda k: rx.cond(k == "Escape", GS.clear, rx.noop())),
            rx.cond(GS.q != "", rx.el.button(rx.icon("x", size=13), type="button", class_name="ss-x gs-x", aria_label="Clear search", on_click=GS.clear)),
            class_name="ss-wrap block gs-wrap"),
        rx.cond(GS.q.length() >= 2, res), class_name="gs-box", position="relative")


def dashboard_page() -> rx.Component:
    kpis = rx.box(
        _kpi("users", "New Patients (This Week)", "new"),
        _kpi("calendar-check", "Today's Appointments", "appt"),
        _kpi("philippine-peso", "Revenue (Today)", "rev"),
        _kpi("stethoscope", "Physicians Available Today", "docs", trend=False,
             action=rx.button("View", size="2", cursor="pointer", on_click=D.set_docs_open(True))),
        grid_template_columns="repeat(auto-fit, minmax(190px, 1fr))", gap="16px", width="100%", display="grid", class_name="cc-kpis")
    quick = card(quick_actions_card())
    chart = card(
        rx.flex(rx.vstack(rx.heading("Revenue — ", D.chart_title, size="5", color=NAVY),
                          rx.text("Total ", D.chart_total, size="2", color=MUTED), spacing="0", align="start"), rx.spacer(),
                rx.segmented_control.root(
                    rx.segmented_control.item("Week", value="Week"), rx.segmented_control.item("Month", value="Month"),
                    rx.segmented_control.item("Year", value="Year"),
                    value=D.rev_range, on_change=D.set_rev_range, size="2", aria_label="Revenue range"),
                rx.button("View All Payments", variant="soft", size="2", cursor="pointer", on_click=rx.redirect("/payments")),
                align="center", wrap="wrap", gap="8px 12px", width="100%"),
        # Straight segments + dots: each point is a discrete day/month total, a smoothed spline would imply a gradual trend.
        rx.recharts.line_chart(
            rx.recharts.cartesian_grid(stroke_dasharray="3 3", vertical=False, stroke=BORDER),
            rx.recharts.line(data_key="revenue", name="Revenue", type_="linear", stroke=BLUE, stroke_width=3,
                             dot={"r": 4, "fill": BLUE}, active_dot={"r": 6}, is_animation_active=False),
            rx.recharts.x_axis(data_key="day", tick_line=False, stroke=BORDER, tick={"fill": MUTED, "fontSize": 12},
                               interval="preserveStartEnd", min_tick_gap=18),
            rx.recharts.y_axis(width=78, stroke=BORDER, tick={"fill": MUTED, "fontSize": 12}, domain=[0, D.chart_max], tick_count=4,
                               allow_decimals=False, tick_formatter=_PESO_FMT),
            rx.recharts.graphing_tooltip(
                content_style={"background": SURFACE, "border": f"1px solid {BORDER}", "borderRadius": "8px", "color": NAVY},
                item_style={"color": NAVY}, label_style={"color": NAVY, "fontWeight": 600}, formatter=_PESO_FMT),
            data=D.chart, width="100%", height=250, margin={"top": 14, "left": 0, "right": 12}),
        rx.cond(D.chart_total == "₱0", rx.text("No revenue recorded in this period.", size="2", color=MUTED, text_align="center", margin_top="4px")))
    recent = _recent_table()
    blocks = {"kpis": kpis, "quick": quick, "alerts": _alerts(), "safety": _clinical_safety(), "followups": _followups(),
              "today": _today_patients(), "chart": chart, "recent": recent}

    # Each section is a "panel". dock.js re-parents these panels into a split tree the user can rearrange by dragging.
    panels = [rx.box(rx.box(blocks[k], class_name="cc-body"), id=f"cc-panel-{k}", class_name="cc-panel") for k in SECTIONS]
    dock = rx.box(*panels, id="cc-dock", class_name="cc-dock", width="100%",
                  on_mount=[L.set_editing(False), rx.call_script(dock_init_script(SECTIONS, DEFAULT_TREE))])

    customize = rx.hstack(
        rx.cond(L.editing,
                rx.hstack(rx.button(rx.icon("rotate-ccw", size=15), "Reset layout", variant="soft", color_scheme="gray", cursor="pointer",
                                    on_click=rx.call_script("window.CCDock && CCDock.reset()")),
                          rx.hstack(
                              rx.icon_button(rx.icon("undo-2", size=16), id="cc-undo", variant="soft", color_scheme="gray", cursor="pointer",
                                             disabled=True, title="Undo (Ctrl+Z)", aria_label="Undo layout change",
                                             on_click=rx.call_script("window.CCDock && CCDock.undo()")),
                              rx.icon_button(rx.icon("redo-2", size=16), id="cc-redo", variant="soft", color_scheme="gray", cursor="pointer",
                                             disabled=True, title="Redo (Ctrl+Shift+Z)", aria_label="Redo layout change",
                                             on_click=rx.call_script("window.CCDock && CCDock.redo()")), spacing="1"),
                          rx.button("Cancel", variant="outline", color_scheme="gray", cursor="pointer",
                                    title="Discard changes and go back to the saved layout",
                                    on_click=[L.set_editing(False), rx.call_script("window.CCDock && CCDock.cancel()")]),
                          rx.button(rx.icon("save", size=15), "Save", cursor="pointer", title="Save this layout",
                                    on_click=[L.set_editing(False), rx.call_script("window.CCDock && CCDock.commit()")]),
                          align="center", spacing="3"),
                rx.button(rx.icon("layout-dashboard", size=15), "Customize layout", variant="soft", cursor="pointer",
                          on_click=[L.set_editing(True), rx.call_script("window.CCDock && CCDock.edit(true)")])),
        align="center", margin_left="12px", flex_shrink="0")
    body = rx.vstack(
        rx.flex(rx.vstack(rx.heading("Dashboard", size="6", color=NAVY), rx.text(D.today_label, size="2", color=MUTED), spacing="0",
                          align="start"), rx.spacer(), _search_box(), customize, align="center", wrap="wrap", gap="12px", width="100%"),
        dock,
        _docs_dialog(), spacing="4", width="100%", align="stretch")
    return shell(body)
