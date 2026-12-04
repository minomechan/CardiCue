# Copyright (c) 2026 Frances Angelica V. Tomales. All rights reserved.
# This source code is for educational/portfolio use only.
# Commercial use is strictly prohibited without written permission.
"""Generic list page and form page built from a module state + its ModuleCfg."""
import reflex as rx

from ..spec import C, F
from .layout import _quick_open, shell
from ..states.context import PatientContextState as PC
from ..states.clinical import FORM_ROW_PX
from ..states.auth import AuthState
from ..states.crud import date_key_for, grid_fields, perm_key, phys_key_for, time_key_for
from .ui import (ACCENT_SOLID, allergy_badge, allergy_cell_badges, BLUE, BORDER, DANGER, ICON_MUTED, MUTED, NAVY, SUCCESS, SURFACE, SURFACE_ALT, TINT, TINT_BORDER,
                 TINT_SOFT, WARN, card, page_header, primary_btn, search_select, status_badge)


# ------------------------------------------------------------------ list page ------------------
def _sort_icon(S, c: C):
    return rx.cond(S.sort_key == (c.sort_key or c.key),
                   rx.cond(S.sort_desc, rx.icon("arrow-down", size=13), rx.icon("arrow-up", size=13)),
                   rx.icon("arrow-up-down", size=12, color=ICON_MUTED))


def _head(S, c: C):
    if not c.sortable:
        return rx.table.column_header_cell(c.label, white_space="nowrap", text_align="right" if c.align == "right" else "left",
                                           width=S.col_w[c.key], class_name="num" if c.align == "right" else "")
    return rx.table.column_header_cell(
        rx.hstack(c.label, _sort_icon(S, c), spacing="1", align="center", cursor="pointer", tab_index=0, role="button",
                  aria_label="Sort by " + c.label, justify="end" if c.align == "right" else "start",
                  on_click=S.sort_by(c.sort_key or c.key)), white_space="nowrap", width=S.col_w[c.key],
        class_name=("num cell-balance" if c.key == "balance_disp" else "num") if c.align == "right" else "")


_RIGHT = dict(text_align="right", class_name="num")


def _cell(c: C, r, cfg=None, S=None):
    sev = getattr(cfg, "status_severity", None) or None
    al = dict(_RIGHT) if c.align == "right" else {}
    if c.key == "balance_disp":  # breathing room between currency figures and the sticky Actions column
        al["class_name"] = "num cell-balance"
    if cfg is not None and c.kind == "text" and c.key in [f.key for f in cfg.fields if f.kind == "date"]:
        return rx.table.cell(r[c.key + "_disp"], white_space="nowrap", title=r[c.key], **al)  # "Nov 28, 2026"; ISO in tooltip
    if c.fmt in ("stamp", "phone", "money"):  # pre-formatted by the state into <key>_fmt
        return rx.table.cell(r[c.key + "_fmt"], white_space="nowrap", title=r[c.key], **al)
    if c.kind == "allergy":
        return rx.table.cell(allergy_cell_badges(r) if c.key == "allergy_text" else allergy_badge(r[c.key]))
    if c.key == "patient_code_name":  # allergy indicator next to the patient wherever the patient is shown
        return rx.table.cell(rx.hstack(
            rx.cond(r["has_allergy"] == "1", rx.icon("triangle-alert", size=14, color=DANGER, title="Patient has active allergies",
                                                     aria_label="Patient has active allergies")),
            rx.text(r[c.key]), spacing="1", align="center"), white_space="nowrap")
    if c.kind == "badge":
        return rx.table.cell(status_badge(r[c.key], overrides=sev))
    if c.kind == "wrap":
        return rx.table.cell(rx.text(r[c.key], size="1"), max_width="460px")
    if c.kind == "appt":  # visit type as plain text (the whole row is already clickable); appointment code + date/time in the tooltip
        return rx.table.cell(rx.cond(r["appt_label"] != "", r["appt_label"], "—"), white_space="nowrap", title=r["appt_tip"])
    if c.kind == "bold" and S is not None and cfg is not None and not cfg.readonly:
        # keyboard-reachable entry point for the whole-row click: Tab to the ID, press Enter
        return rx.table.cell(rx.el.button(r[c.key], type="button", class_name="id-link", on_click=S.view_row(r["code"]),
                                          aria_label="View details for " + r[c.key]), white_space="nowrap")
    if c.kind == "bold":
        return rx.table.cell(rx.text(r[c.key], weight="bold", color=NAVY), white_space="nowrap")
    if c.key.endswith("_code_name"):  # "Dr. Zefrelle Dale Amada (Cardiology)" etc.: wrap to two lines instead of widening the table
        return rx.table.cell(r[c.key], white_space="normal", min_width="100px", max_width="125px", **al)
    return rx.table.cell(r[c.key], white_space="nowrap", **al)


def _qa_url(qa, r):
    """Deep link to another module's add form, pre-filled from this row: /route?field=value&field=value"""
    url = qa.route + "?"
    for i, (field_key, row_key) in enumerate(qa.params.items()):
        url = url + ("&" if i else "") + field_key + "=" + r[row_key]
    return url


def _can(cfg, action: str):
    """Reactive 'may this role <action> in this module' (write / delete / status). Hides buttons the server would refuse anyway."""
    perms = AuthState.perms
    return perms.contains("*") | perms.contains(f"{perm_key(cfg)}.{action}")


def _more_menu(S, r):
    """Row '...' menu: related tasks in other modules, inline Set status, and Delete."""
    cfg = S.CFG
    items = [rx.menu.item(rx.icon(qa.icon, size=14), qa.label, cursor="pointer", on_click=S.open_related(i, r["code"]))
             for i, qa in enumerate(cfg.quick_actions)]
    status_opts = next((f.options for f in cfg.fields if f.key == cfg.status_key), [])
    if status_opts:
        items.append(rx.cond(_can(cfg, "write") | _can(cfg, "status"), rx.menu.sub(
            rx.menu.sub_trigger("Set status"),
            rx.menu.sub_content(*[rx.menu.item(o, cursor="pointer", on_click=S.quick_set(r["code"], cfg.status_key, o))
                                  for o in status_opts]))))
    if items:
        items.append(rx.menu.separator())
    items.append(rx.cond(_can(cfg, "delete"), rx.menu.item(rx.icon("trash-2", size=14), "Delete", color="red", cursor="pointer",
                                                           on_click=S.ask_delete(r["code"]))))
    return rx.menu.root(
        rx.menu.trigger(rx.icon_button(rx.icon("ellipsis", size=15), variant="soft", color_scheme="blue", size="1",
                                       cursor="pointer", aria_label="More actions for " + r["code"],
                                       title="More actions (status, related tasks, delete)")),
        rx.menu.content(*items))


def _patient_key(cfg) -> str:
    """Row key holding the patient this record belongs to ('' for non-patient modules: no shortcut shown)."""
    if cfg.singular == "Patient":
        return "code"
    return "patient_code" if any(f.key == "patient_code" for f in cfg.fields) else ""


def _actions(S, r, extra=None):
    cfg = S.CFG
    pkey = _patient_key(cfg)
    # Row click already opens details, so the old eye icon is replaced by a shortcut to the patient's context drawer.
    btns = [] if (cfg.readonly or not pkey) else [rx.tooltip(rx.icon_button(
        rx.icon("file-heart", size=15), variant="soft", color_scheme="blue", size="1", cursor="pointer",
        aria_label="View chart " + r[pkey], title="View chart", on_click=PC.open_patient(r[pkey])), content="View chart")]
    if extra:
        btns.append(extra(r))
    if not cfg.readonly:
        btns += [
            rx.cond(_can(cfg, "write"), rx.tooltip(rx.icon_button(rx.icon("pencil", size=14), size="1", variant="soft", color_scheme="blue",
                                                                  cursor="pointer", aria_label="Edit " + r["code"], title="Edit",
                                                                  on_click=S.open_edit(r["code"])), content="Edit")),
            rx.cond(_can(cfg, "write") | _can(cfg, "status") | _can(cfg, "delete"), _more_menu(S, r))]
    return rx.table.cell(rx.hstack(*btns, spacing="0", gap="3px", justify="end"), white_space="nowrap", on_click=rx.stop_propagation, class_name="act-col")


def _pagination(S):
    return rx.hstack(
        rx.icon_button(rx.icon("chevron-left", size=16), variant="outline", color_scheme="gray", disabled=S.page <= 1,
                       on_click=S.prev_page, cursor="pointer", aria_label="Previous page", size="1"),
        rx.foreach(S.page_numbers, lambda p: rx.button(p, size="1", cursor="pointer",
                                                       variant=rx.cond(p == S.page, "solid", "outline"),
                                                       color_scheme=rx.cond(p == S.page, "blue", "gray"),
                                                       on_click=S.set_page(p))),
        rx.icon_button(rx.icon("chevron-right", size=16), variant="outline", color_scheme="gray",
                       disabled=S.page >= S.total_pages, on_click=S.next_page, cursor="pointer", aria_label="Next page",
                       size="1"),
        spacing="2")


def _delete_dialog(S):
    return rx.alert_dialog.root(rx.alert_dialog.content(
        rx.alert_dialog.title(f"Delete {S.CFG.singular.lower()}?"),
        rx.alert_dialog.description(rx.vstack(
            rx.text(S.delete_label, weight="bold"),
            rx.text("This action cannot be undone. It will be recorded in the audit log."), spacing="1", align="start")),
        rx.flex(rx.alert_dialog.cancel(rx.button("Cancel", variant="soft", color_scheme="gray", cursor="pointer")),
                rx.alert_dialog.action(rx.button(rx.icon("trash-2", size=15), "Delete", color_scheme="red", cursor="pointer",
                                                 on_click=S.confirm_delete)),
                gap="12px", justify="end", margin_top="16px"), max_width="440px"),
        open=S.delete_open, on_open_change=S.set_delete_open)


def _view_dialog(S):
    return rx.dialog.root(rx.dialog.content(
        rx.box(
            rx.hstack(rx.icon(S.CFG.icon, color=BLUE), rx.dialog.title(S.view_title, margin="0"), rx.spacer(),
                      rx.badge(S.view_code, size="2", color_scheme="blue"), align="center", margin_bottom="12px"),
            rx.cond(S.view_alert != "", rx.box(rx.icon("triangle-alert", size=20), rx.text(S.view_alert, size="2"),
                                               class_name="cc-alert", role="alert", margin_bottom="12px")),
            rx.grid(rx.foreach(S.view_items, lambda i: rx.vstack(
                rx.text(i["label"], size="1", color=MUTED, weight="medium"),
                rx.text(i["value"], size="2", weight="medium", color=NAVY, white_space="pre-wrap"), spacing="0", align="start")),
                columns=rx.breakpoints(initial="1", sm="2"), spacing="4", width="100%"),
            rx.cond(S.view_history.length() > 0, rx.vstack(
                rx.divider(margin_y="14px"),
                rx.flex(rx.text(S.CFG.history_title, weight="bold", color=NAVY), rx.spacer(),
                        rx.cond(S.hist_kinds.length() > 0, rx.segmented_control.root(
                            rx.foreach(S.hist_kinds, lambda k: rx.segmented_control.item(k, value=k)),
                            value=S.hist_kind, on_change=S.set_hist_kind, size="1")),
                        rx.cond(S.hist_kinds.length() > 0, rx.input(
                            rx.input.slot(rx.icon("search", size=14)), placeholder="Filter by patient, diagnosis, date...", value=S.hist_q,
                            on_change=S.set_hist_q, size="1", width="220px", aria_label="Filter history")),
                        gap="12px", align="center", wrap="wrap", width="100%", class_name="no-print"),
                rx.box(rx.foreach(S.hist_shown, lambda h: rx.fragment(
                    rx.cond(h["day"] != "", rx.box(h["day"], class_name="hist-day")),
                    rx.box(
                        rx.vstack(rx.badge(h["kind"], variant="soft", radius="full", size="1"),
                                  rx.text(h["ref"], size="1", color=MUTED), spacing="1", align="start"),
                        rx.vstack(
                            rx.text(h["title"], size="2", weight="medium", color=NAVY),
                            rx.cond(h["detail"] != "", rx.text(h["detail"], size="1", color=MUTED)),
                            rx.cond(h["dx"] != "", rx.text(h["dx"], size="2", color=NAVY, white_space="normal")),
                            spacing="1", align="start", min_width="0"),
                        class_name="hist-row"))),
                    width="100%", max_height="46vh", overflow_y="auto"),
                rx.cond(S.hist_shown.length() == 0, rx.text("Nothing matches that filter.", size="2", color=MUTED)),
                spacing="2", align="start", width="100%")),
            class_name="print-area"),
        rx.flex(*[rx.button(rx.icon(qa.icon, size=15), qa.label, variant="soft", cursor="pointer", on_click=S.view_action(i))
                  for i, qa in enumerate(S.CFG.view_actions)],
                rx.cond(S.view_patient_code != "", rx.button(
                    rx.icon("file-heart", size=15), "View chart", variant="soft", cursor="pointer",
                    on_click=[S.set_view_open(False), PC.open_patient(S.view_patient_code)])),
                rx.button(rx.icon("printer", size=15), "Print", variant="soft", cursor="pointer",
                          on_click=rx.call_script("window.print()")),
                rx.dialog.close(rx.button("Close", cursor="pointer")), gap="12px", justify="end", margin_top="18px",
                class_name="no-print"),
        max_width="730px"), open=S.view_open, on_open_change=S.set_view_open)


def _bulk_fields(cfg):
    return [f for f in cfg.fields if (f.bulk if f.bulk is not None else f.kind in ("select", "date", "time"))]


def _same_control(S, f: F):
    key = f.key
    if f.kind == "select":
        return search_select(f.options, S.bulk_vals[key], lambda v: S.combo_pick("bulk:" + key, v),
                             placeholder=f"Select {f.label.lower()}", small=True, block=True, aria=f.label)
    t = {"date": "date", "time": "time", "number": "number"}.get(f.kind, "text")
    return rx.input(value=S.bulk_vals[key], on_change=lambda v: S.set_bulk_val(key, v), type=t, size="2", width="100%",
                    placeholder=f"New {f.label.lower()}")


def _same_view(S):
    """Same value for every selected record - tick the fields to change, give each a value."""
    return rx.vstack(
        rx.text("Tick the fields to change. Everything ticked is applied to every selected record.", size="2", color=MUTED),
        *[rx.grid(
            rx.hstack(rx.checkbox(checked=S.bulk_on.contains(f.key), on_change=lambda _, k=f.key: S.toggle_bulk_on(k), aria_label=f.label),
                      rx.text(f.label, size="2", weight="medium", color=NAVY, white_space="nowrap"), align="center", spacing="2"),
            _same_control(S, f), columns="170px 1fr", gap="12px", align="center", width="100%") for f in _bulk_fields(S.CFG)],
        spacing="3", align="start", width="100%")


def _grid_cell(S, f: F, row):
    key = f.key
    if f.kind == "select":
        return search_select(f.options, row[key], lambda v: S.combo_pick("grid:" + row["code"] + ":" + key, v),
                             placeholder=f.label, small=True, aria=f.label)
    t = {"date": "date", "time": "time", "number": "number"}.get(f.kind, "text")
    return rx.input(value=row[key], on_change=lambda v: S.set_grid_cell(row["code"], key, v), type=t, size="1",
                    min_width="120px" if f.kind in ("text", "email", "tel") else "110px")


def _grid_view(S):
    """Different value per row - a small spreadsheet of the selected records."""
    gf = grid_fields(S.CFG)
    head = rx.table.header(rx.table.row(
        rx.table.column_header_cell("Record", white_space="nowrap"),
        *[rx.table.column_header_cell(f.label, white_space="nowrap") for f in gf],
        rx.table.column_header_cell("Result")))
    body = rx.table.body(rx.foreach(S.grid_rows, lambda r: rx.table.row(
        rx.table.cell(rx.vstack(rx.text(r["code"], weight="bold", size="2", color=NAVY),
                                rx.text(r["_label"], size="1", color=MUTED, max_width="180px", overflow="hidden", text_overflow="ellipsis",
                                        white_space="nowrap"), spacing="0", align="start")),
        *[rx.table.cell(_grid_cell(S, f, r)) for f in gf],
        rx.table.cell(rx.cond(r["_msg"] == "✓ Saved", rx.text(r["_msg"], size="1", color=SUCCESS, weight="bold"),
                              rx.text(r["_msg"], size="1", color=DANGER, weight="medium", max_width="220px"))),
        background=rx.cond((r["_msg"] != "") & (r["_msg"] != "✓ Saved"), "var(--cc-danger-bg)", "transparent"), align="center")))
    return rx.vstack(
        rx.text("Edit any cell - each row keeps its own values. Only rows you change are saved, and each row is checked against the "
                "normal rules on its own.", size="2", color=MUTED),
        rx.box(rx.table.root(head, body, variant="surface", size="1", width="100%"), overflow="auto", max_height="52vh", width="100%"),
        spacing="3", align="start", width="100%")


def _bulk_dialog(S):
    cfg = S.CFG
    return rx.dialog.root(rx.dialog.content(
        rx.hstack(rx.icon("pencil-line", color=BLUE), rx.dialog.title(rx.text("Edit ", S.sel_count, " selected"), margin="0"), align="center"),
        rx.dialog.description(rx.text(f"Changes are checked against each {cfg.singular.lower()}'s rules and logged in the audit trail."),
                              margin_bottom="12px"),
        rx.segmented_control.root(
            rx.segmented_control.item("Same value for all", value="Same value"),
            rx.segmented_control.item("Different value per row", value="Individually"),
            value=S.bulk_mode, on_change=S.set_bulk_mode, size="2", margin_bottom="14px"),
        rx.cond(S.bulk_mode == "Individually", _grid_view(S), _same_view(S)),
        rx.cond(S.bulk_error != "", rx.callout(S.bulk_error, icon="triangle-alert", color_scheme="red", size="1", width="100%",
                                               margin_top="12px")),
        rx.flex(rx.dialog.close(rx.button("Close", variant="soft", color_scheme="gray", cursor="pointer")),
                rx.button(rx.icon("check", size=16), rx.cond(S.bulk_mode == "Individually", "Save changes", rx.text("Apply to ", S.sel_count)),
                          cursor="pointer", on_click=S.apply_bulk),
                gap="12px", justify="end", margin_top="18px"),
        max_width=rx.cond(S.bulk_mode == "Individually", "min(1180px, 96vw)", "560px")),
        open=S.bulk_open, on_open_change=S.set_bulk_open)


def _bulk_delete_dialog(S):
    return rx.alert_dialog.root(rx.alert_dialog.content(
        rx.alert_dialog.title(rx.text("Delete ", S.sel_count, f" {S.CFG.plural.lower()}?")),
        rx.alert_dialog.description("This cannot be undone and is recorded in the audit log. Records that other records depend on "
                                    "(for example an appointment with a consultation) are kept and reported."),
        rx.flex(rx.alert_dialog.cancel(rx.button("Cancel", variant="soft", color_scheme="gray", cursor="pointer")),
                rx.alert_dialog.action(rx.button(rx.icon("trash-2", size=15), "Delete selected", color_scheme="red", cursor="pointer",
                                                 on_click=S.confirm_bulk_delete)),
                gap="12px", justify="end", margin_top="16px"), max_width="460px"),
        open=S.bulk_delete_open, on_open_change=S.set_bulk_delete_open)


def _bulk_bar(S):
    """Floating pill dock at the bottom of the workspace: appears with >= 1 selected row, never pushes the table down."""
    cfg = S.CFG
    has_edit = bool(_bulk_fields(cfg) or grid_fields(cfg))
    dock = rx.box(
        rx.hstack(rx.icon("square-check-big", size=16, color=BLUE),
                  rx.text(S.sel_count, " selected", class_name="sel-count"),
                  rx.button("Clear", variant="ghost", color_scheme="gray", size="1", cursor="pointer", on_click=S.clear_selection,
                            aria_label="Clear selection"),
                  rx.cond(S.can_select_more, rx.button(rx.text("Select all ", S.total), variant="ghost", size="1", cursor="pointer",
                                                       on_click=S.select_all_filtered)),
                  spacing="2", align="center"),
        rx.hstack(
            *([rx.cond(_can(cfg, "write"), rx.button(rx.icon("pencil", size=14), "Edit", size="2", variant="soft", cursor="pointer", on_click=S.open_bulk))] if has_edit else []),
            rx.button(rx.icon("download", size=14), "Export", size="2", variant="soft", cursor="pointer", on_click=S.export_selected),
            rx.cond(_can(cfg, "delete"), rx.button(rx.icon("trash-2", size=14), "Delete", size="2", variant="outline", color_scheme="red",
                                                   cursor="pointer", on_click=S.set_bulk_delete_open(True))),
            spacing="2", align="center"),
        class_name="sel-dock", role="toolbar", aria_label="Batch actions")
    return rx.cond(S.sel_count > 0, dock, rx.fragment())


# ------------------------------------------------------------------ calendar mode ------------------
def _chip(ch):
    edge = rx.match(ch.status, ("Completed", f"3px solid {SUCCESS}"), ("Seen", f"3px solid {SUCCESS}"),
                    ("Cancelled", f"3px solid {DANGER}"), ("No Show", f"3px solid {DANGER}"),
                    ("In Lobby", f"3px solid {WARN}"), f"3px solid {BLUE}")
    return rx.hstack(
        rx.text(ch.time, size="1", weight="bold", color=NAVY, white_space="nowrap"),
        rx.text(ch.label, size="1", color=NAVY, overflow="hidden", text_overflow="ellipsis", white_space="nowrap"),
        spacing="1", align="center", padding="1px 6px", border_radius="6px", background=SURFACE_ALT,
        border_left=edge, width="100%", overflow="hidden")


def _cal_cell(S, c, form=False):
    free = [rx.cond(c.free > 0, rx.badge(c.free, " free", size="1", variant="soft", color_scheme="green", radius="full"),
                    rx.cond(c.free == 0, rx.badge("Full", size="1", variant="soft", color_scheme="red", radius="full")))] if form else []
    return rx.box(
        rx.hstack(
            rx.center(c.day, width="24px", height="24px", border_radius="50%", font_size="12px", font_weight="600",
                      background=rx.cond(c.today, ACCENT_SOLID, "transparent"), color=rx.cond(c.today, "white", NAVY)),
            rx.spacer(), *free,
            rx.cond(c.count > 0, rx.text(c.count, size="1", color=MUTED, weight="medium")),
            align="center", width="100%"),
        rx.vstack(rx.foreach(c.chips, _chip),
                  rx.cond(c.more > 0, rx.text("+", c.more, " more", size="1", color=BLUE, weight="medium")),
                  spacing="1", width="100%", align="start"),
        on_click=S.cal_form_pick(c.iso) if form else S.cal_pick(c.iso),
        **({"on_double_click": S.cal_open_day(c.iso), "title": "Double-click to see this day's times"} if form else {}),
        cursor="pointer", min_height="104px", padding="6px", overflow="hidden",
        background=rx.cond(c.selected, TINT, rx.cond(c.in_month, SURFACE, SURFACE_ALT)),
        border=rx.cond(c.selected, "2px solid " + BLUE, "1px solid " + BORDER), border_radius="10px",
        opacity=rx.cond(c.in_month, "1", "0.6"))


def _agenda_row(S, a):
    cfg = S.CFG
    return rx.flex(
        rx.text(a["time"], weight="bold", color=NAVY, min_width="78px", size="2"),
        rx.vstack(rx.text(a["label"], weight="medium", color=NAVY, size="2"),
                  rx.text((a["meta"] + " · " + a["desc"] + " · " + a["sub"]) if cfg.cal_meta_key else a["sub"], color=MUTED, size="1"),
                  spacing="0", align="start", flex="1", min_width="140px"),
        status_badge(a["status"]),
        rx.cond(a["patient_code"] != "", rx.icon_button(rx.icon("file-heart", size=15), variant="soft", color_scheme="gray", size="1", cursor="pointer",
                       title="View chart", aria_label="View chart", on_click=PC.open_patient(a["patient_code"]))),
        rx.icon_button(rx.icon("pencil", size=14), size="1", variant="soft", color_scheme="blue", cursor="pointer", title="Edit",
                       aria_label="Edit record", on_click=S.open_edit(a["code"])),
        _more_menu(S, a),
        gap="12px", align="center", wrap="wrap", padding="10px 12px", border=f"1px solid {BORDER}", border_radius="10px",
        background=SURFACE_ALT)


def _book_url(cfg, iso, hhmm, extra=""):
    """Booking form URL for a calendar slot / shift block (date + time + optional staff member pre-filled)."""
    return (cfg.cal_book_route or cfg.route + "/new") + "?" + (cfg.cal_date_param or cfg.cal_date) + "=" + iso + "&" \
        + (cfg.cal_time_param or cfg.cal_time) + "=" + hhmm + extra


def _book_open(cfg, iso, hhmm, extra=""):
    """Open that booking form in the modal popup instead of redirecting away from the calendar."""
    return rx.call_script("window.ccQuick('" + _book_url(cfg, iso, hhmm, extra) + "','" + (cfg.cal_add_label or f"Add {cfg.singular}") + "')")


def _event_block(S, e, d, form=False):
    cfg = S.CFG
    # Physicians: a shift block is a clickable way to book THAT physician (date, time and physician pre-filled in the popup);
    # elsewhere it opens the record's details.
    shift = cfg.cal_color_fixed and not cfg.cal_clash  # Physicians: a block is a working shift, not a booking
    click = _book_open(cfg, d.iso, e.start, "&" + (cfg.cal_staff_param or cfg.cal_staff_key) + "=" + e.code) if shift else S.view_row(e.code)
    if form:  # inside the booking form a booked block only explains itself - it must never navigate away from the form
        click = S.cal_taken(e.label)
    title = ("Book " + e.label + " (" + e.desc + ") · " + e.time) if shift else (e.label + " · " + (e.meta + " · " if cfg.cal_meta_key else "") + e.desc + " · " + e.time)
    # colour = the physician; the type (specialty / visit type) is plain text, never a colour.
    # Shift blocks are vertical: the description gets its own line. Appointment blocks are short: it shares the time line.
    ell = dict(white_space="nowrap", overflow="hidden", text_overflow="ellipsis", line_height="1.25", text_decoration=e.deco)
    if cfg.cal_meta_key and not shift:  # appointment block: patient name / date of birth / visit type (time = row position + tooltip)
        lines = [rx.text(e.label, size="1", weight="bold", color=NAVY, **ell),
                 rx.text(e.meta, size="1", color=NAVY, **ell),
                 rx.text(e.desc, size="1", color=MUTED, **ell)]
    else:
        lines = [rx.text(e.time if shift else e.time + " · " + e.desc, size="1", weight="bold", color=NAVY, **ell),
                 rx.text(e.label, size="1", color=NAVY, **ell),
                 *([rx.text("· " + e.desc, size="1", color=MUTED, **ell)] if shift else [])]
    return rx.box(
        *lines,
        class_name="cal-ev cal-v" if not cfg.cal_clash else "cal-ev", title=title, on_click=click, tab_index=0,
        position="absolute", top=e.top, height=e.height, left=e.left, width=e.width, background=e.bg, border_left=e.edge,
        outline=e.outline, outline_offset="-2px", role="button", aria_label=e.label + " " + e.time,
        border_radius="6px", padding="2px 6px", opacity=e.opacity, box_sizing="border-box")


def _day_column(S, d, form=False):
    cfg = S.CFG
    slots = []
    for h in range(cfg.cal_start_hour, cfg.cal_end_hour):
        for half in (0, 30):
            hhmm = f"{h:02d}:{half:02d}"
            slots.append(rx.box(
                class_name="cal-slot half" if half else "cal-slot", height=f"{cfg.cal_hour_px // 2}px", title=("Pick " if form else "Book at ") + hhmm, role="button", tab_index=0,
                aria_label=("Pick " if form else "Book at ") + hhmm,
                on_click=S.cal_slot(d.iso, hhmm) if form else _book_open(cfg, d.iso, hhmm, S.cal_new_extra)))
    return rx.box(
        rx.vstack(*slots, spacing="0", width="100%"),
        rx.box(rx.foreach(d.shade, lambda b: rx.box(
            position="absolute", left="0", right="0", top=b["top"], height=b["height"], pointer_events="none", z_index="0",
            background="repeating-linear-gradient(135deg, var(--cc-surface-alt) 0 6px, var(--cc-border) 6px 7px)", opacity="0.7",
            title="Outside shift hours")), position="absolute", inset="0", pointer_events="none"),
        rx.box(rx.foreach(d.events, lambda e: _event_block(S, e, d, form)), position="absolute", inset="0", pointer_events="none",
               class_name="cal-evlayer"),
        *([rx.cond(S.sel_mark["iso"] == d.iso, rx.box(
            rx.text("Selected", size="1", weight="bold", color=NAVY, padding="1px 6px"),
            position="absolute", left="2px", right="2px", top=S.sel_mark["top"], height=S.sel_mark["height"], pointer_events="none", z_index="3",
            border=f"2px solid {BLUE}", border_radius="6px", background=TINT, opacity="0.9"))] if form else []),
        rx.cond(d.now_top != "", rx.box(rx.box(width="10px", height="10px", border_radius="50%", background=DANGER,
                                              position="absolute", left="-5px", top="-4px"),
                                       position="absolute", left="0", right="0", top=d.now_top, height="2px", background=DANGER,
                                       pointer_events="none", z_index="4")),
        position="relative", border_left=f"1px solid {BORDER}", min_width="0",
        background=rx.cond(d.today, "var(--cc-tint-soft)", "transparent"))


def _time_grid(S, form=False):
    cfg = S.CFG
    cols = rx.cond(S.cal_view == "Day", "minmax(0, 1fr)", "repeat(7, minmax(0, 1fr))")
    head = rx.box(
        rx.foreach(S.cal_days, lambda d: rx.vstack(
            rx.text(d.dow, size="1", weight="bold", color=rx.cond(d.today, BLUE, MUTED), letter_spacing="0.04em"),
            rx.center(d.num, width="34px", height="34px", border_radius="50%", font_size="18px", font_weight="600", cursor="pointer",
                      on_click=S.cal_open_day(d.iso), title="Open day view",
                      background=rx.cond(d.today, ACCENT_SOLID, "transparent"), color=rx.cond(d.today, "white", NAVY)),
            spacing="1", align="center", padding="8px 0")),
        display="grid", grid_template_columns=cols, flex="1", min_width="0")
    hours = rx.vstack(*[rx.box(rx.text(("12" if h % 12 == 0 else str(h % 12)) + (" AM" if h < 12 else " PM"), size="1", color=MUTED,
                                       margin_top="-8px" if h > cfg.cal_start_hour else "2px"), height=f"{cfg.cal_hour_px}px", width="100%", text_align="right", padding_right="8px")
                        for h in range(cfg.cal_start_hour, cfg.cal_end_hour)], spacing="0", width="100%")
    body = rx.box(rx.foreach(S.cal_days, lambda d: _day_column(S, d, form)), display="grid", grid_template_columns=cols, flex="1", min_width="0")
    return rx.box(rx.box(
        rx.flex(rx.box(width="56px", flex_shrink="0"), head, border_bottom=f"1px solid {BORDER}", position="sticky", top="0",
                background=SURFACE, z_index="5"),
        rx.flex(rx.box(hours, width="56px", flex_shrink="0", padding_top="0"), body),
        min_width="720px"), overflow_x="auto", border=f"1px solid {BORDER}", border_radius="12px", background=SURFACE)


def _agenda_readonly(a):
    """Booked visit in the form calendar's day list: no edit / status actions (they would navigate away from the form)."""
    return rx.flex(
        rx.text(a["time"], weight="bold", color=NAVY, min_width="78px", size="2"),
        rx.vstack(rx.text(a["label"], weight="medium", color=NAVY, size="2"), rx.text(a["sub"], color=MUTED, size="1"),
                  spacing="0", align="start", flex="1", min_width="140px"),
        status_badge(a["status"]),
        gap="12px", align="center", wrap="wrap", padding="10px 12px", border=f"1px solid {BORDER}", border_radius="10px", background=SURFACE_ALT)


def _month_view(S, form=False):
    cfg = S.CFG
    weekdays = rx.grid(*[rx.text(d, size="1", weight="bold", color=MUTED, text_align="center") for d in
                         ("Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat")], columns="7", gap="6px", width="100%", margin_bottom="6px")
    grid = rx.box(rx.box(weekdays, rx.grid(rx.foreach(S.cal_cells, lambda c: _cal_cell(S, c, form)), columns="7", gap="6px", width="100%"),
                         min_width="720px"), overflow_x="auto")
    agenda = rx.box(
        rx.flex(rx.vstack(rx.heading(S.cal_day_label, size="4", color=NAVY),
                          rx.text(S.cal_agenda.length(), f" {cfg.plural.lower()} on this day", size="2", color=MUTED),
                          spacing="0", align="start"), rx.spacer(),
                *([rx.text("Tip: double-click a day to see its times.", size="1", color=MUTED)] if form else []),
                align="center", gap="12px", wrap="wrap", margin_bottom="12px"),
        rx.cond(S.cal_agenda.length() > 0,
                rx.vstack(rx.foreach(S.cal_agenda, (_agenda_readonly if form else lambda a: _agenda_row(S, a))), spacing="2", width="100%"),
                rx.center(rx.vstack(rx.icon("calendar-x", size=30, color=ICON_MUTED),
                                    rx.text(f"No {cfg.plural.lower()} on this day.", color=MUTED, size="2"),
                                    align="center", spacing="2", padding="24px"))),
        margin_top="18px", padding_top="16px", border_top=f"1px solid {BORDER}")
    return rx.box(grid, agenda)


def _mini_cal(S):
    return rx.box(
        rx.flex(rx.select(_MONTHS, value=S.cal_month_name, on_change=S.cal_set_month, size="1", aria_label="Month"),
                rx.input(default_value=S.cal_year_txt, key="m" + S.cal_year_key, on_blur=S.cal_set_year, type="number", min=1900, max=2100, size="1",
                         width="74px", aria_label="Year", margin_left="4px",
                         on_key_down=lambda k: rx.cond(k == "Enter", rx.call_script("document.activeElement.blur()"), rx.noop())), rx.spacer(),
                rx.icon_button(rx.icon("chevron-left", size=15), variant="ghost", color_scheme="gray", size="1", cursor="pointer",
                               on_click=S.cal_prev, aria_label="Previous month"),
                rx.icon_button(rx.icon("chevron-right", size=15), variant="ghost", color_scheme="gray", size="1", cursor="pointer",
                               on_click=S.cal_next, aria_label="Next month"), align="center", margin_bottom="8px"),
        rx.grid(*[rx.text(d, size="1", color=MUTED, text_align="center", weight="medium") for d in "SMTWTFS"], columns="7", gap="2px"),
        rx.grid(rx.foreach(S.cal_cells, lambda c: rx.center(
            rx.vstack(rx.text(c.day, size="1", weight="medium"), rx.box(width="4px", height="4px", border_radius="50%",
                                                                       background=rx.cond(c.count > 0, BLUE, "transparent")),
                      spacing="0", align="center"),
            on_click=S.cal_pick(c.iso), cursor="pointer", height="34px", border_radius="8px",
            background=rx.cond(c.today, ACCENT_SOLID, rx.cond(c.in_week, TINT, "transparent")),
            color=rx.cond(c.today, "white", NAVY), opacity=rx.cond(c.in_month, "1", "0.45"))), columns="7", gap="2px"))


def _filter_list(title, items, toggle, name_key, swatch=True, book=None):
    return rx.vstack(
        rx.text(title, size="1", weight="bold", color=MUTED, letter_spacing="0.06em", text_transform="uppercase", margin_top="14px"),
        rx.foreach(items, lambda it: rx.hstack(
            rx.checkbox(checked=it["on"] == "1", on_change=lambda _: toggle(it[name_key]), aria_label=it[name_key]),
            *([rx.box(width="10px", height="10px", border_radius="3px", background=it["bar"], flex_shrink="0")] if swatch else []),
            rx.text(it["name"] if name_key == "code" else it[name_key], size="2", color=NAVY, cursor="pointer",
                    on_click=toggle(it[name_key])),
            *([rx.spacer(), rx.tooltip(rx.icon_button(rx.icon("calendar-plus", size=14), variant="ghost", color_scheme="blue", size="1",
                                                      cursor="pointer", aria_label="Book " + it["name"], on_click=book(it)),
                                       content="Book this physician")] if book else []),
            align="center", spacing="2", width="100%")),
        spacing="2", align="start", width="100%")


_MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"]


def _month_year_picker(S) -> rx.Component:
    """Calendar header title: pick the month from a list and TYPE the year (Enter or click away to apply); the < > arrows still work.
    Day view also shows the full date next to it."""
    return rx.hstack(
        rx.select(_MONTHS, value=S.cal_month_name, on_change=S.cal_set_month, size="2", aria_label="Month"),
        rx.input(default_value=S.cal_year_txt, key=S.cal_year_key, on_blur=S.cal_set_year, type="number", min=1900, max=2100, size="2",
                 width="92px", aria_label="Year", title="Type a year, then press Enter",
                 on_key_down=lambda k: rx.cond(k == "Enter", rx.call_script("document.activeElement.blur()"), rx.noop())),
        rx.cond(S.cal_view == "Day", rx.text(S.cal_day_label, size="2", color=MUTED)),
        spacing="2", align="center", margin_left="6px", wrap="wrap")


def _calendar(S):
    cfg = S.CFG
    side = rx.box(
        _mini_cal(S),
        _filter_list("Staff", S.cal_staff, S.cal_toggle_staff, "code",
                     book=(lambda it: rx.call_script("window.ccQuick('" + cfg.route + "/new?" + cfg.cal_staff_key + "=" + it["code"]
                                                     + "&date=" + S.cal_day + "','Book appointment')"))
                     if (cfg.cal_staff_key == "physician_code" and cfg.route == "/appointments") else None) if cfg.cal_staff_key else rx.fragment(),
        # cal_color_fixed (Physicians): colour always = the physician; the type is a text filter only (no swatch, no "Color by")
        _filter_list(cfg.cal_type_label, S.cal_types, S.cal_toggle_type, "name",
                     swatch=not cfg.cal_color_fixed) if cfg.cal_type_key else rx.fragment(),
        *([] if cfg.cal_color_fixed else [
            rx.text("Color by", size="1", weight="bold", color=MUTED, letter_spacing="0.06em", text_transform="uppercase", margin_top="14px",
                    margin_bottom="6px"),
            rx.segmented_control.root(*[rx.segmented_control.item(x, value=x) for x in ("Staff", "Type", "Status")],
                                      value=S.cal_color_by, on_change=S.set_cal_color_by, size="1", width="100%")]),
        width=rx.breakpoints(initial="100%", lg="260px"), flex_shrink="0", padding="14px", border=f"1px solid {BORDER}",
        border_radius="12px", background=SURFACE_ALT, align_self="start")
    head = rx.flex(
        rx.icon_button(rx.icon("chevron-left", size=16), variant="outline", color_scheme="gray", size="2", cursor="pointer",
                       on_click=S.cal_step(-1), aria_label="Previous"),
        rx.button("Today", variant="outline", color_scheme="gray", size="2", cursor="pointer", on_click=S.cal_today),
        rx.icon_button(rx.icon("chevron-right", size=16), variant="outline", color_scheme="gray", size="2", cursor="pointer",
                       on_click=S.cal_step(1), aria_label="Next"),
        rx.spacer(),
        rx.segmented_control.root(*[rx.segmented_control.item(x, value=x) for x in ("Day", "Week", "Month")],
                                  value=S.cal_view, on_change=S.set_cal_view, size="2", flex_shrink="0"),
        align="center", gap="8px", wrap="wrap", margin_bottom="12px")
    main = rx.box(head, rx.cond(S.cal_view == "Month", _month_view(S), _time_grid(S)), flex="1", min_width="0")
    return rx.flex(side, main, gap="16px", direction=rx.breakpoints(initial="column", lg="row"), width="100%", align="start")


def _sched_cell(c) -> rx.Component:
    """Same interaction as the Appointments calendar: click a free day to book (physician + date pre-filled)."""
    book = "/appointments/new?physician_code=" + c["phys"] + "&date=" + c["iso"]
    return rx.box(
        rx.text(c["hours"], size="1", weight="medium", color=rx.cond(c["off"] == "1", MUTED, NAVY), white_space="nowrap"),
        rx.cond(c["booked"] != "", rx.badge(c["booked"], size="1", variant="soft", radius="full",
                                            color_scheme=rx.cond(c["clash"] == "1", "red", rx.cond(c["busy"] == "1", "blue", "green")))),
        class_name=rx.cond(c["works"] == "1", "cal-slot sched-cell", "sched-cell"), role=rx.cond(c["works"] == "1", "button", "cell"),
        tab_index=rx.cond(c["works"] == "1", 0, -1), title=rx.cond(c["works"] == "1", "Book an appointment on this day", "Not on shift"),
        on_click=rx.cond(c["works"] == "1", rx.redirect(book), rx.noop()),
        padding="8px", min_width="104px", height="100%", border_left=f"1px solid {BORDER}", display="flex", flex_direction="column", gap="4px",
        align_items="flex-start", background=rx.cond(c["off"] == "1", SURFACE_ALT, "transparent"))


def _schedule(S) -> rx.Component:
    """Week grid (one row per physician): same header controls, side legend, colours and click-to-book behaviour as the
    Appointments calendar, so the two views feel like one feature."""
    side = rx.box(
        rx.text("Legend", size="1", weight="bold", color=MUTED, letter_spacing="0.06em", text_transform="uppercase", margin_bottom="8px"),
        *[rx.hstack(rx.badge(lb, size="1", variant="soft", radius="full", color_scheme=col), rx.text(txt, size="1", color=MUTED), spacing="2",
                    align="center") for lb, col, txt in (("Free", "green", "on shift, nothing booked"), ("2 booked", "blue", "visits booked"),
                                                        ("Off", "gray", "off / inactive"), ("Off day!", "red", "booked on an off day"))],
        rx.text("Click a free day to book an appointment. Click a physician's name for details and their patient log, or the calendar icon beside it to book them right away.", size="1", color=MUTED,
                margin_top="12px"),
        width=rx.breakpoints(initial="100%", lg="260px"), flex_shrink="0", padding="14px", border=f"1px solid {BORDER}",
        border_radius="12px", background=SURFACE_ALT, align_self="start")
    head = rx.flex(
        rx.icon_button(rx.icon("chevron-left", size=16), variant="outline", color_scheme="gray", size="2", cursor="pointer",
                       on_click=S.sched_step(-1), aria_label="Previous week"),
        rx.button("Today", variant="outline", color_scheme="gray", size="2", cursor="pointer", on_click=S.sched_today),
        rx.icon_button(rx.icon("chevron-right", size=16), variant="outline", color_scheme="gray", size="2", cursor="pointer",
                       on_click=S.sched_step(1), aria_label="Next week"),
        rx.heading(S.sched_title, size="5", color=NAVY, margin_left="6px"), rx.spacer(),
        primary_btn("Add Appointment", "plus", on_click=rx.redirect("/appointments/new")),
        align="center", gap="8px", wrap="wrap", margin_bottom="12px")
    grid = rx.box(
        rx.box(
            rx.flex(rx.box("Physician", min_width="200px", padding="8px", font_size="12px", color=MUTED, font_weight="700"),
                    rx.foreach(S.sched_head, lambda h: rx.box(
                        rx.text(h["label"], size="1", weight="bold", color=rx.cond(h["today"] == "1", BLUE, MUTED), letter_spacing="0.04em"),
                        rx.text(h["num"], size="1", color=NAVY), padding="8px", min_width="104px", flex="1",
                        border_left=f"1px solid {BORDER}", background=rx.cond(h["today"] == "1", TINT_SOFT, "transparent"))),
                    border_bottom=f"1px solid {BORDER}", background=SURFACE, position="sticky", top="0", z_index="5"),
            rx.foreach(S.sched_rows, lambda r: rx.flex(
                rx.box(rx.hstack(rx.el.button(r["name"], type="button", class_name="id-link", on_click=S.view_row(r["code"]),
                                              aria_label="View " + r["name"].to(str) + " and patient log"),
                                 rx.spacer(),
                                 rx.tooltip(rx.icon_button(rx.icon("calendar-plus", size=14), variant="soft", color_scheme="blue", size="1",
                                                           cursor="pointer", aria_label="Book " + r["name"].to(str),
                                                           on_click=rx.call_script("window.ccQuick('/appointments/new?physician_code=" + r["code"]
                                                                                   + "','Book appointment')")),
                                            content="Book an appointment with this physician"), align="center", width="100%"),
                       rx.text(r["spec"], size="1", color=MUTED), min_width="200px", padding="8px"),
                rx.foreach(r["cells"].to(list[dict[str, str]]), lambda c: rx.box(_sched_cell(c), flex="1", min_width="104px")),
                align="stretch", border_bottom=f"1px solid {BORDER}")),
            min_width="940px"),
        overflow_x="auto", border=f"1px solid {BORDER}", border_radius="12px", background=SURFACE)
    return rx.flex(side, rx.box(head, grid, flex="1", min_width="0"), gap="16px",
                   direction=rx.breakpoints(initial="column", lg="row"), width="100%", align="start")


def _print_patient_picker(S):
    """Inline searchable patient box: 'Name · date of birth · contact number' labels, list as wide as the input and part of the dialog flow
    (never clipped by the modal), a clear x next to the chevron, and a hint while typed text is not yet a real selection."""
    return rx.box(
        rx.box(
            rx.el.input(value=S.print_q, on_change=S.print_search, on_focus=S.print_focus, placeholder="Search patient by name, birth date or contact number...",
                        auto_complete="off", role="combobox", aria_label="Patient to print", class_name="ss-input",
                        on_key_down=lambda k: rx.cond(k == "Escape", S.print_close_list, rx.noop())),
            rx.box(rx.cond(S.print_q != "", rx.el.button(rx.icon("x", size=13), type="button", class_name="ss-x", aria_label="Clear patient",
                                                         on_click=S.print_clear)),
                   rx.el.button(rx.icon("chevron-down", size=15), type="button", class_name="ss-x", aria_label="Show patients",
                                tab_index=-1, on_click=S.print_focus), class_name="ss-icons"),
            class_name="ss-wrap block"),
        rx.cond(S.print_hint != "", rx.text(S.print_hint, class_name="cc-hint-text warn", role="status")),
        rx.cond(S.print_list_open, rx.box(
            rx.foreach(S.print_matches, lambda o: rx.el.button(o, type="button", class_name="cb-opt", role="option", on_click=S.print_pick(o))),
            rx.cond(S.print_matches.length() == 0, rx.text("No matching patients", size="2", color=MUTED, padding="8px 12px")),
            class_name="cb-list", role="listbox")),
        margin_top="12px", width="100%")


def _print_dialog(S):
    cfg = S.CFG
    opt = lambda value, label, sub: rx.hstack(  # noqa: E731
        rx.radio_group.item(value=value), rx.vstack(rx.text(label, size="2", weight="medium", color=NAVY),
                                                  rx.text(sub, size="1", color=MUTED), spacing="0", align="start"),
        spacing="2", align="start")
    return rx.dialog.root(rx.dialog.content(
        rx.hstack(rx.icon("printer", color=BLUE), rx.dialog.title(f"Print {cfg.plural.lower()}", margin="0"), align="center"),
        rx.dialog.description("Choose what goes on the printout.", margin_bottom="12px"),
        rx.radio_group.root(
            rx.vstack(
                rx.cond(S.sel_count > 0, opt("selected", rx.text("Selected rows (", S.sel_count, ")"), "Only the rows you ticked")),
                opt("view", "Current view", "Everything matching the search and filters on screen"),
                # when everything fits on one page this would just repeat "Current view"
                rx.cond(S.total_pages > 1, opt("page", "This page only", "Just the rows visible now")),
                *([opt("patient", "One patient", "Pick a patient and print only their records")] if cfg.singular != "Audit Entry" else []),
                opt("everything", "Everything", "All records, ignoring filters"),
                spacing="3", align="start"),
            value=S.print_scope, on_change=S.set_print_scope),
        rx.cond((S.print_scope == "patient") & S.has_patient_col, _print_patient_picker(S)),
        rx.text(S.print_count, " record(s) will be printed", size="2", color=MUTED, margin_top="12px"),
        rx.flex(rx.dialog.close(rx.button("Cancel", variant="soft", color_scheme="gray", cursor="pointer")),
                rx.button(rx.icon("printer", size=16), "Print", cursor="pointer", on_click=S.run_print, disabled=S.print_count == 0),
                gap="12px", justify="end", margin_top="18px"),
        max_width="460px", overflow="visible"), open=S.print_open, on_open_change=S.set_print_open)


def _facet_pill(S, p):
    on = p["open"] == "1"
    return rx.el.button(
        rx.el.span(p["label"]),
        rx.cond(p["count"] != "0", rx.badge(p["count"], variant="solid", color_scheme="blue", radius="full", size="1")),
        rx.icon(rx.cond(on, "chevron-up", "chevron-down"), size=15),
        type="button", on_click=S.open_facet(p["key"]), class_name=rx.cond(on, "fx-pill on", "fx-pill"),
        aria_expanded=on, aria_haspopup="listbox")


def _facet_option(S, o):
    return rx.el.label(
        rx.checkbox(checked=o["on"] == "1", on_change=lambda _: S.toggle_facet(S.facet_open, o["v"])),
        rx.el.span(o["show"]), class_name="fx-opt")


def _filters_popover(S, cfg, has_date: bool, has_facets: bool) -> rx.Component:
    """'Filters' button with a count badge -> popover: active chips, one pill per dropdown filter (multi-select with a
    search box and checkboxes), date range, Clear all / Done."""
    trigger = rx.popover.trigger(rx.button(
        rx.icon("list-filter", size=16), "Filters",
        rx.cond(S.facet_count > 0, rx.badge(S.facet_count, variant="solid", color_scheme="blue", radius="full", size="1")),
        rx.icon("chevron-down", size=15), variant=rx.cond(S.facet_count > 0, "soft", "outline"), color_scheme=rx.cond(S.facet_count > 0, "blue", "gray"),
        size="3", cursor="pointer", aria_label="Open filters"))
    pills = rx.cond(S.facet_pills.length() > 0, rx.vstack(
        rx.flex(rx.foreach(S.facet_pills, lambda p: _facet_pill(S, p)), gap="8px", wrap="wrap"),
        rx.cond(S.facet_open != "", rx.vstack(
            rx.input(rx.input.slot(rx.icon("search", size=15)), placeholder="Search", value=S.facet_q, on_change=S.set_facet_q,
                     size="2", width="100%", aria_label="Search options", auto_focus=True),
            rx.box(rx.foreach(S.facet_opts, lambda o: _facet_option(S, o)),
                   rx.cond(S.facet_opts.length() == 0, rx.text("No matches", size="2", color=MUTED, padding="8px")),
                   max_height="210px", overflow_y="auto", width="100%", role="listbox", aria_multiselectable=True),
            rx.button("Clear selection", variant="ghost", size="1", color_scheme="gray", cursor="pointer",
                      on_click=S.clear_facet(S.facet_open)),
            spacing="2", align="stretch", width="100%", class_name="fx-list")),
        spacing="3", align="stretch", width="100%")) if has_facets else rx.fragment()
    dates = rx.vstack(
        rx.text("Date added" if date_key_for(cfg) == "created_at" else "Date range", size="2", weight="medium", color=NAVY),
        rx.hstack(
            rx.hstack(rx.text("From", size="2", color=MUTED, padding_left="8px"),
                      rx.input(type="date", value=S.date_from, on_change=S.set_date_from, size="2", variant="soft", aria_label="From date"),
                      rx.text("To", size="2", color=MUTED, padding_left="4px"),
                      rx.input(type="date", value=S.date_to, on_change=S.set_date_to, size="2", variant="soft", aria_label="To date"),
                      spacing="2", align="center", padding="3px 6px 3px 4px", background=SURFACE, border="1px solid " + BORDER,
                      border_radius="10px", class_name="date-range"),
            spacing="2", align="center", wrap="wrap"), spacing="2", align="stretch", width="100%") if has_date else rx.fragment()
    times = rx.vstack(
        rx.text("Time of day", size="2", weight="medium", color=NAVY),
        rx.hstack(rx.text("From", size="2", color=MUTED, padding_left="8px"),
                  rx.input(type="time", value=S.time_from, on_change=S.set_time_from, size="2", variant="soft", aria_label="From time"),
                  rx.text("To", size="2", color=MUTED, padding_left="4px"),
                  rx.input(type="time", value=S.time_to, on_change=S.set_time_to, size="2", variant="soft", aria_label="To time"),
                  spacing="2", align="center", padding="3px 6px 3px 4px", background=SURFACE, border="1px solid " + BORDER,
                  border_radius="10px", class_name="date-range"),
        spacing="2", align="stretch", width="100%") if time_key_for(cfg) else rx.fragment()
    content = rx.popover.content(
        rx.vstack(
            rx.hstack(rx.heading("Filters", size="4", color=NAVY), rx.spacer(),
                      rx.cond(S.has_filter_value, rx.button("Clear all", variant="ghost", size="2", color_scheme="gray", cursor="pointer",
                                                            on_click=S.clear_filters)), align="center", width="100%"),
            rx.cond(S.filter_chips.length() > 0, rx.flex(rx.foreach(S.filter_chips, lambda c: rx.badge(
                c["label"], rx.icon("x", size=12, cursor="pointer", role="button", aria_label="Remove filter", on_click=S.remove_chip(c["key"])),
                variant="solid", color_scheme="blue", size="2", radius="full")), gap="8px", wrap="wrap")),
            rx.divider(), pills, dates, times,
            rx.flex(rx.spacer(), rx.popover.close(primary_btn("Done", "check")), width="100%"),
            spacing="3", align="stretch", width="100%"),
        width="min(460px, calc(100vw - 32px))", side="bottom", align="start", class_name="fx-pop")
    return rx.popover.root(trigger, content)


def list_page(S, extra_actions=None, header_extra=None, toolbar_extra=None) -> rx.Component:
    cfg = S.CFG
    views = [*([rx.segmented_control.root(
        rx.segmented_control.item(rx.hstack(rx.icon("list", size=14), "List", spacing="1", align="center"), value="list"),
        rx.segmented_control.item(rx.hstack(rx.icon("calendar-days", size=14), "Calendar", spacing="1", align="center"),
                                  value="calendar"),
        value=S.view_mode, on_change=S.set_view_mode, size="3", flex_shrink="0")] if cfg.cal_date else []),
        *([rx.segmented_control.root(
            rx.segmented_control.item(rx.hstack(rx.icon("list", size=14), "List", spacing="1", align="center"), value="list"),
            rx.segmented_control.item(rx.hstack(rx.icon("calendar-range", size=14), "Weekly schedule", spacing="1", align="center"),
                                      value="schedule"),
            value=S.view_mode, on_change=S.set_view_mode, size="3", flex_shrink="0")] if cfg.schedule_view else [])]
    has_date, has_phys = bool(date_key_for(cfg)), bool(phys_key_for(cfg))
    # Tier 1: view switch + search on the left, actions pinned right (one line on desktop, wraps cleanly on small screens).
    today_btn = None
    if has_date:
        today_btn = rx.button(rx.cond(S.today_active, rx.icon("check", size=14)), "Today", variant=rx.cond(S.today_active, "solid", "outline"),
                              color_scheme=rx.cond(S.today_active, "blue", "gray"), size="3", radius="full", cursor="pointer",
                              on_click=S.quick_today, aria_pressed=S.today_active, flex_shrink="0",
                              title="Show only today's records (click again to clear)")
    elif cfg.schedule_view or cfg.cal_date:  # no date column (Physicians): Today jumps to today in the calendar
        today_btn = rx.button(rx.cond(S.schedule_today_active, rx.icon("check", size=14)), "Today",
                              variant=rx.cond(S.schedule_today_active, "solid", "outline"),
                              color_scheme=rx.cond(S.schedule_today_active, "blue", "gray"), size="3", radius="full", cursor="pointer",
                              on_click=S.schedule_today, aria_pressed=S.schedule_today_active, flex_shrink="0",
                              title="Show today in the weekly schedule (click again to return to the list)")
    has_filters = has_date or cfg.filter_key or cfg.filter2_key or has_phys
    # Tier 1, left group: view switch | search | Filters | Today, with an explicit 12px gap between each control.
    left = rx.flex(
        *views,
        rx.input(rx.input.slot(rx.icon("search", size=16)), placeholder=cfg.search_placeholder, value=S.search,
                 on_change=S.set_search, size="3", flex="1 1 240px", min_width="150px", max_width="460px", debounce_timeout=250),
        *([_filters_popover(S, cfg, has_date, bool(cfg.filter_key or cfg.filter2_key or has_phys))] if has_filters else []),
        *([today_btn] if today_btn is not None else []),
        gap="12px", align="center", wrap="nowrap", flex="1 1 auto", min_width="0", class_name="cc-tb-left")
    # Right group: quiet secondary actions (ghost-style outline), a divider, then the solid primary CTA.
    # "+ New" opens the form as a modal popup over the list (see layout._QUICK_JS); the list refreshes only after a save.
    add_label = cfg.add_label or f"Add New {cfg.singular}"
    primary = [] if cfg.readonly else [rx.cond(_can(cfg, "write"), primary_btn(add_label, "plus", on_click=_quick_open(add_label, cfg.route + "/new")))]
    secondary = rx.hstack(
        rx.button(rx.icon("download", size=16), "Export CSV", variant="outline", color_scheme="gray", size="3", cursor="pointer",
                  on_click=S.export_csv),
        rx.button(rx.icon("printer", size=16), "Print", variant="outline", color_scheme="gray", size="3", cursor="pointer",
                  on_click=S.open_print, title="Print selected rows, one patient, or this view"),
        *([toolbar_extra] if toolbar_extra is not None else []),
        spacing="2", align="center", wrap="wrap")
    right = rx.hstack(secondary, *([rx.box(width="1px", height="28px", background=BORDER, class_name="cc-tb-sep")] if primary else []),
                      *primary, spacing="4", align="center", wrap="wrap", flex_shrink="0", class_name="cc-tb-right")
    top_row = rx.flex(left, right, gap="16px 24px", align="center", wrap="wrap", width="100%", justify="between")
    toolbar = rx.vstack(top_row, spacing="3", align="stretch", padding="14px", background=SURFACE_ALT,
                        border="1px solid " + BORDER, border_radius="12px", margin_bottom="14px", width="100%")

    chips = rx.cond(S.filter_chips.length() > 0, rx.hstack(
        rx.text("Filters:", size="2", color=MUTED),
        rx.foreach(S.filter_chips, lambda c: rx.badge(
            c["label"], rx.icon("x", size=12, cursor="pointer", role="button", aria_label="Remove filter", on_click=S.remove_chip(c["key"])),
            variant="soft", color_scheme="blue", size="2", radius="full")),
        rx.button("Clear all", variant="ghost", size="1", color_scheme="gray", cursor="pointer", on_click=S.clear_filters),
        spacing="2", align="center", wrap="wrap", margin_bottom="12px"))

    table = rx.box(rx.table.root(
        rx.table.header(rx.table.row(
            *([] if cfg.readonly else [rx.table.column_header_cell(
                rx.box(rx.checkbox(checked=S.page_all_selected, on_change=S.toggle_page, aria_label="Select all on this page"),
                       class_name="sel-cb"), width="36px")]),
            *[_head(S, c) for c in cfg.cols], *([] if (cfg.readonly and not extra_actions) else [rx.table.column_header_cell(
                "Actions", text_align="right", width="196px" if extra_actions else "124px", class_name="act-col")]))),
        rx.table.body(rx.foreach(S.rows, lambda r: rx.table.row(
            *([] if cfg.readonly else [rx.table.cell(rx.box(rx.checkbox(checked=S.selected.contains(r["code"]),
                                                                        on_change=lambda _: S.toggle_select(r["code"]),
                                                                        aria_label="Select row"),
                                                            class_name=rx.cond(S.selected.contains(r["code"]), "sel-cb on", "sel-cb")),
                                                     on_click=rx.stop_propagation)]),
            *[_cell(c, r, cfg, S) for c in cfg.cols], *([] if (cfg.readonly and not extra_actions) else [_actions(S, r, extra_actions)]),
            class_name=rx.cond(S.selected.contains(r["code"]), "row-hover row-click row-sel" if not cfg.readonly else "row-hover row-sel",
                               "row-hover row-click" if not cfg.readonly else "row-hover"), align="center",
            on_click=S.view_row(r["code"]) if not cfg.readonly else None, title="Click to view details" if not cfg.readonly else None,
            background=rx.cond(S.selected.contains(r["code"]), TINT_SOFT, "transparent")))),
        variant="ghost", size="1", width="100%"), overflow_x="auto",
        style={"--cc-cols": S.tbl_w, "--cc-extra": f"{(0 if cfg.readonly else 36) + (0 if (cfg.readonly and not extra_actions) else (196 if extra_actions else 124))}px"},
        class_name=rx.cond(S.sel_count > 0, rx.cond(S.total > 0, "cc-list cc-fixed cc-tall has-sel", "cc-list cc-fixed has-sel"),
                           rx.cond(S.total > 0, "cc-list cc-fixed cc-tall", "cc-list cc-fixed")))

    empty = rx.cond(S.total == 0, rx.center(rx.vstack(
        rx.icon("inbox", size=40, color=ICON_MUTED), rx.text("No records found", weight="bold", color=NAVY),
        rx.text(rx.cond(S.has_filter_value, "Try a different search or clear the filters.",
                        f"Get started by adding your first {cfg.singular.lower()}."), color=MUTED, size="2"),
        rx.cond(S.has_filter_value, rx.button("Clear filters", variant="soft", on_click=S.clear_filters, cursor="pointer"),
                rx.fragment() if cfg.readonly else primary_btn(f"Add {cfg.singular}", "plus",
                                                                       on_click=_quick_open(f"Add {cfg.singular}", cfg.route + "/new"))),
        align="center", spacing="2", padding="40px")))

    list_view = rx.fragment(
        chips,
        *([] if cfg.readonly else [_bulk_bar(S)]),
        table, empty,
        rx.flex(rx.text(S.showing_text, size="2", color=MUTED), rx.spacer(), _pagination(S), align="center",
                margin_top="16px", wrap="wrap", gap="12px"))
    critical_banner = rx.cond(S.critical_count > 0, rx.box(
        rx.icon("triangle-alert", size=20),
        rx.text(S.critical_count, " critical reading(s) need clinician review - shown as solid red flags below.", size="2"),
        class_name="cc-alert", role="alert", margin_bottom="12px")) if any(c.key == "flag" for c in cfg.cols) else None
    body = rx.box(
        page_header(cfg.icon, cfg.page_title or (f"{cfg.singular} Records" if cfg.singular != "Audit Entry" else "Audit Log"), cfg.subtitle),
        *([header_extra] if header_extra is not None else []),
        *([critical_banner] if critical_banner is not None else []),
        card(toolbar, rx.cond(S.view_mode == "calendar", _calendar(S), list_view) if cfg.cal_date
             else (rx.cond(S.view_mode == "schedule", _schedule(S), list_view) if cfg.schedule_view else list_view)),
        _delete_dialog(S), _view_dialog(S), _print_dialog(S),
        *([] if cfg.readonly else [_bulk_dialog(S), _bulk_delete_dialog(S)]))
    return shell(body)


# ------------------------------------------------------------------ form page ------------------
def _err(S, key: str):
    return rx.cond(S.errors.contains(key), rx.text(S.errors[key], color=DANGER, size="1", weight="medium"))


def _label(f: F):
    return rx.hstack(rx.text(f.label, size="2", weight="bold", color=NAVY),
                     rx.text("*" if f.required else "(Optional)", size="2", color=DANGER if f.required else MUTED),
                     spacing="1")


_CREATE_ROUTE = {"patient": "/patients/new", "physician": "/physicians/new", "pharmacy": "/pharmacies/new",
                 "medication": "/inventory/new", "service": "/services/new", "supplier": "/suppliers/new", "insurance": "/insurance/new"}


def _combobox(S, f: F, val, err_color):
    """Searchable type-ahead for reference fields: server returns only the top matches (debounced 250 ms)."""
    key = f.key
    shown = S.ref_shown[key] if f.kind == "ref" else val  # a picked patient reads "Name · DOB", not "P001 - Name"
    opens = S.ref_open == key
    create = _CREATE_ROUTE.get(f.ref)
    empty = rx.vstack(rx.text("No matches", size="2", color=MUTED), spacing="1", align="start", padding="8px 12px")
    # Always-visible "create new" footer. A patient is registered in a small dialog on this very form and selected automatically; the
    # other lookups open their add form in a new tab (the half-filled form here is never lost; the list searches live, so type the name).
    create_row = rx.box(
        rx.hstack(rx.icon("user-plus" if f.ref == "patient" else "plus", size=15),
                  rx.text("Register new patient" if f.ref == "patient" else f"New {f.ref} (opens in a new tab)", size="2", weight="medium"),
                  spacing="2", align="center"),
        role="option", padding="8px 12px", cursor="pointer", color=BLUE, class_name="row-hover", border_top=f"1px solid {BORDER}",
        position="sticky", bottom="0", background=SURFACE,
        on_mouse_down=S.qp_show(key) if f.ref == "patient" else rx.call_script(f"window.open('{create}','_blank')")) if create else None
    listbox = rx.box(
        rx.foreach(S.ref_opts[key], lambda o: rx.box(
            rx.text(o["title"], size="2", weight="medium", color=NAVY, white_space="normal"),
            rx.cond(o["sub"] != "", rx.text(o["sub"], size="1", color=MUTED)),
            role="option", padding="7px 12px", cursor="pointer", class_name="row-hover",
            on_mouse_down=S.ref_pick(key, o["label"]))),  # mouse-down fires before the input's blur closes the list
        rx.cond(S.ref_opts[key].length() == 0, empty),
        rx.cond(S.ref_more[key], rx.text("Showing the top 10 - keep typing to narrow", size="1", color=MUTED, padding="6px 12px")),
        *([create_row] if create_row is not None else []),
        role="listbox", position="absolute", top="100%", left="0", right="0", z_index="30", margin_top="4px", max_height="260px",
        overflow_y="auto", background=SURFACE, border=f"1px solid {BORDER}", border_radius="10px", box_shadow="var(--cc-shadow)")
    return rx.box(
        rx.input(
            rx.input.slot(rx.icon("search", size=15, color=ICON_MUTED)),
            rx.input.slot(rx.hstack(
                rx.cond(val != "", rx.icon_button(rx.icon("x", size=13), variant="ghost", size="1", cursor="pointer",
                                                  aria_label="Clear " + f.label.lower(), on_click=S.ref_clear(key))),
                rx.icon("chevron-down", size=15, color=ICON_MUTED), spacing="1", align="center"), side="right"),
            value=rx.cond(opens, S.ref_q[key], shown),
            placeholder=rx.cond(val != "", shown, f"Select {f.label.lower()}..." if f.kind == "select" else f"Search {f.label.lower()}..."),
            on_focus=S.ref_focus(key), on_change=lambda v: S.ref_search(key, v), on_blur=S.ref_close,
            debounce_timeout=250, size="3", width="100%", color_scheme=err_color, variant="surface", auto_complete="off",
            role="combobox", aria_label=f.label),
        rx.cond(opens, listbox), position="relative", width="100%")


def _control(S, f: F):
    val = S.form[f.key]
    chg = lambda v: S.set_field(f.key, v)  # noqa: E731
    err_color = rx.cond(S.errors.contains(f.key), "red", "blue")
    if f.kind in ("text", "email", "tel", "date", "time", "number"):
        t = {"text": "text", "email": "email", "tel": "tel", "date": "date", "time": "time", "number": "number"}[f.kind]
        return rx.input(value=val, on_change=chg, type=t, placeholder=f.placeholder or f"Enter {f.label.lower()}",
                        size="3", width="100%", color_scheme=err_color, variant="surface", max_length=f.maxlen,
                        on_blur=(lambda: S.normalize_field(f.key)) if f.title else None)
    if f.kind == "textarea":
        return rx.text_area(value=val, on_change=chg, placeholder=f.placeholder or f"Enter {f.label.lower()}",
                            size="3", width="100%", rows="4", max_length=1000, color_scheme=err_color, variant="surface",
                            on_blur=(lambda: S.normalize_field(f.key)) if f.title else None)
    if f.kind in ("select", "ref"):  # every dropdown is type-to-search with a chevron; x only when a value is set
        return _combobox(S, f, val, err_color)
    if f.kind == "days":
        from ..utils import DAYS
        return rx.hstack(*[rx.checkbox(d, checked=val.contains(d), on_change=lambda _, d=d: S.toggle_day(f.key, d),
                                       size="2") for d in DAYS], spacing="3", wrap="wrap")
    return rx.fragment()


def _field(S, f: F):
    parts = [_label(f), _control(S, f)]
    if f.note_var:
        val = getattr(S, f.note_var, "")
        parts.append(rx.cond(val != "", rx.text(val, size="1", color=MUTED), rx.fragment()))
    parts.append(_err(S, f.key))
    return rx.vstack(*parts, spacing="1", align="start", width="100%",
                     grid_column=rx.breakpoints(initial="span 1", sm="span 2" if f.full else "span 1"))


def _checklist(S):
    cfg = S.CFG
    rows = []
    for f in cfg.fields:
        ok = (S.form[f.key] != "") & ~S.errors.contains(f.key)
        rows.append(rx.hstack(
            rx.cond(ok, rx.icon("circle-check", size=18, color=SUCCESS), rx.icon("circle", size=18, color=ICON_MUTED)),
            rx.text(f.label, rx.text(" · required" if f.required else " · optional", as_="span", size="1", color=MUTED), size="2", color=NAVY,
                    line_height="1.35"),
            spacing="2", align="start"))
    return rx.vstack(*rows, spacing="2", align="start")


def _pill(it, toggle, key, bar=False, spec=False):
    """One tick-box pill in the form calendar's filter card."""
    return rx.hstack(
        rx.checkbox(checked=it["on"] == "1", on_change=lambda _: toggle(it[key]), aria_label=it["name"]),
        rx.text(it["name"], size="2", color=NAVY, cursor="pointer", on_click=toggle(it[key]), white_space="nowrap"),
        *([rx.text("· " + it["spec"], size="2", color=NAVY, white_space="nowrap")] if spec else []),
        *([rx.box(width="9px", height="9px", border_radius="50%", background=it["bar"], flex_shrink="0")] if bar else []),
        align="center", spacing="2", padding="6px 12px", border=f"1px solid {BORDER}", border_radius="999px", background=SURFACE,
        width="fit-content", max_width="100%", box_shadow="0 1px 2px rgba(16,24,40,.06)")


def _filter_card(S) -> rx.Component:
    doctors = rx.vstack(
        rx.text("Doctors", size="1", weight="bold", color=NAVY, letter_spacing="0.08em", text_transform="uppercase"),
        rx.foreach(S.cal_staff, lambda it: _pill(it, S.cal_toggle_staff, "code", bar=True, spec=True)),
        rx.cond(~S.cal_all_shown, rx.button(rx.icon("users", size=14), "Show all doctors", variant="ghost", size="1", cursor="pointer",
                                            type="button", on_click=S.cal_show_all)),
        spacing="2", align="start", flex="1.4", min_width="240px")
    kinds = rx.vstack(
        rx.text("Practitioner", size="1", weight="bold", color=NAVY, letter_spacing="0.08em", text_transform="uppercase"),
        rx.foreach(S.cal_specs, lambda it: _pill(it, S.cal_toggle_spec, "name")),
        spacing="2", align="start", flex="1", min_width="180px")
    return rx.flex(doctors, rx.box(width="1px", background=BORDER, align_self="stretch", display=rx.breakpoints(initial="none", sm="block")), kinds,
                   gap="20px", wrap="wrap", padding="16px", border=f"1px solid {BORDER}", border_radius="12px", background=SURFACE_ALT, width="100%")


def _board_chip(S, c, ch):
    """A doctor's remaining places in one hour. Click = book that doctor in that hour."""
    full = ch.left == 0
    return rx.hstack(
        rx.box(width="8px", height="8px", border_radius="50%", background=ch.bar, flex_shrink="0"),
        rx.text(ch.name, size="1", color=NAVY, overflow="hidden", text_overflow="ellipsis", white_space="nowrap", flex="1", min_width="0"),
        rx.text(rx.cond(full, "Full", ch.left.to_string() + " left"), size="1", weight="bold", white_space="nowrap",
                color=rx.cond(full, DANGER, SUCCESS)),
        on_click=S.cal_slot(c.iso, c.hhmm, ch.code).stop_propagation,
        spacing="1", align="center", padding="1px 6px", border_radius="6px", border=f"1px solid {BORDER}", width="100%", min_width="0",
        background=rx.cond(full, "var(--cc-danger-bg)", SURFACE), cursor=rx.cond(full | c.past, "not-allowed", "pointer"),
        opacity=rx.cond(full, "0.75", "1"), role="button", tab_index=0, aria_label=ch.name + " " + c.hhmm,
        title=rx.cond(full, ch.name + " is full this hour", "Book " + ch.name + " at " + c.hhmm))


def _board_cell(S, c):
    return rx.box(
        rx.vstack(rx.foreach(c.chips, lambda ch: _board_chip(S, c, ch)), spacing="1", width="100%", padding="3px"),
        on_click=S.cal_slot(c.iso, c.hhmm, ""), height=f"{FORM_ROW_PX}px", width="100%", overflow="hidden", box_sizing="border-box",
        border_top=f"1px solid {BORDER}", cursor=rx.cond(c.off, "default", "pointer"),
        class_name=rx.cond(c.off, "", "cal-slot"), role=rx.cond(c.off, "presentation", "button"), tab_index=rx.cond(c.off, -1, 0),
        aria_label="Pick " + c.hhmm, title=rx.cond(c.off, "Nobody on shift", "Pick any free doctor at " + c.hhmm),
        background=rx.cond(c.mine, TINT, rx.cond(c.off, "repeating-linear-gradient(135deg, var(--cc-surface-alt) 0 6px, var(--cc-border) 6px 7px)", "transparent")),
        outline=rx.cond(c.mine, f"2px solid {BLUE}", "none"), outline_offset="-2px", z_index=rx.cond(c.mine, "1", "0"),
        opacity=rx.cond(c.off, "0.7", rx.cond(c.past, "0.55", "1")))


DANGER_BG_V = "var(--cc-danger-bg)"
SUCCESS_BG_V = "var(--cc-success-bg)"


def _week_cell(S, c):
    """Week board cell: ONE summary (places open / doctors free) instead of a stack of truncated doctor names."""
    full = c.open == 0
    return rx.box(
        rx.cond(c.off, rx.fragment(), rx.vstack(
            rx.text(rx.cond(full, "Full", c.open.to_string() + " open"), size="2", weight="bold", color=rx.cond(full, DANGER, SUCCESS)),
            rx.text(rx.cond(full, "all booked", c.docs.to_string() + rx.cond(c.docs == 1, " doctor", " doctors")), size="1", color=MUTED),
            spacing="0", align="center", justify="center", height="100%", width="100%")),
        on_click=S.cal_week_pick(c.iso, c.hhmm), height=f"{FORM_ROW_PX}px", width="100%", overflow="hidden", box_sizing="border-box",
        border_top=f"1px solid {BORDER}", cursor=rx.cond(c.off | c.past, "default", "pointer"),
        class_name=rx.cond(c.off, "", "cal-slot"), role=rx.cond(c.off, "presentation", "button"), tab_index=rx.cond(c.off, -1, 0),
        aria_label="Pick " + c.hhmm, title=c.tip,
        background=rx.cond(c.mine, TINT, rx.cond(c.off, "repeating-linear-gradient(135deg, var(--cc-surface-alt) 0 6px, var(--cc-border) 6px 7px)",
                                                 rx.cond(full, DANGER_BG_V, SUCCESS_BG_V))),
        outline=rx.cond(c.mine, f"2px solid {BLUE}", "none"), outline_offset="-2px", z_index=rx.cond(c.mine, "1", "0"),
        opacity=rx.cond(c.off, "0.7", rx.cond(c.past, "0.5", "1")))


def _col_cell(S, c, col):
    """Day board cell: one doctor, one hour -> 'N open' / 'Full' / not on shift. Click = book that doctor then."""
    full = c.left == 0
    tint = lambda pct: "color-mix(in srgb, " + col.bar + " " + pct + ", transparent)"  # noqa: E731  low-opacity version of the doctor's colour
    return rx.box(
        rx.cond(c.off, rx.cond(c.tag != "", rx.center(rx.text(c.tag, size="1", weight="medium", color=MUTED), height="100%")), rx.center(
            rx.text(rx.cond(full, "Full", c.left.to_string() + " open"), size="2", weight="bold", color=rx.cond(full, DANGER, NAVY)),
            height="100%")),
        on_click=S.cal_slot(c.iso, c.hhmm, col.code), height=f"{FORM_ROW_PX}px", width="100%", box_sizing="border-box",
        border_top=f"1px solid {BORDER}", cursor=rx.cond(c.off | c.past | full, "not-allowed", "pointer"),
        class_name=rx.cond(c.off | full, "", "cal-slot"), role=rx.cond(c.off, "presentation", "button"), tab_index=rx.cond(c.off, -1, 0),
        aria_label=col.name + " " + c.hhmm, title=rx.cond(c.off, col.name + " is off shift", rx.cond(full, col.name + " is full this hour", "Book " + col.name + " at " + c.hhmm)),
        background=rx.cond(c.mine, tint("38%"), rx.cond(c.off, rx.cond(c.tag != "", "repeating-linear-gradient(135deg, var(--cc-surface-alt) 0 4px, var(--cc-border) 4px 5px)",
                                                                      "repeating-linear-gradient(135deg, var(--cc-surface-alt) 0 6px, var(--cc-border) 6px 7px)"),
                                                 rx.cond(full, tint("7%"), tint("20%")))),
        outline=rx.cond(c.mine, "2px solid " + col.bar, "none"), outline_offset="-2px", z_index=rx.cond(c.mine, "1", "0"),
        opacity=rx.cond(c.off, "0.8", rx.cond(c.past, "0.5", "1")))


def _board_day(S) -> rx.Component:
    """Day board (multi-provider day view): one COLUMN per doctor with the full name + specialty on top, hours down the side."""
    n = S.form_cols.length()
    cols = "repeat(" + n.to_string() + ", minmax(150px, 1fr))"
    head = rx.box(rx.foreach(S.form_cols, lambda col: rx.vstack(
        rx.hstack(rx.box(width="10px", height="10px", border_radius="50%", background=col.bar, flex_shrink="0"),
                  rx.text(col.name, size="2", weight="bold", color=NAVY, white_space="nowrap"), spacing="2", align="center"),
        rx.text(col.spec, size="1", color=MUTED, white_space="nowrap"),
        rx.cond(col.cutoff != "", rx.text(col.cutoff, size="1", color=BLUE, white_space="nowrap")),
        spacing="0", align="center", padding="8px 4px", border_left=f"1px solid {BORDER}")),
        display="grid", grid_template_columns=cols, flex="1", min_width="0")
    labels = rx.vstack(*[rx.box(rx.text(f"{12 if h % 12 == 0 else h % 12}" + (" AM" if h < 12 else " PM"), size="1", color=MUTED),
                                height=f"{FORM_ROW_PX}px", width="100%", text_align="right", padding="4px 8px 0 0", box_sizing="border-box",
                                border_top=f"1px solid {BORDER}") for h in range(S.CFG.cal_start_hour, S.CFG.cal_end_hour)],
                        spacing="0", width="100%")
    body = rx.box(rx.foreach(S.form_cols, lambda col: rx.box(
        rx.vstack(rx.foreach(col.cells, lambda c: _col_cell(S, c, col)), spacing="0", width="100%"),
        border_left=f"1px solid {BORDER}", min_width="0")), display="grid", grid_template_columns=cols, flex="1", min_width="0")
    return rx.cond(n == 0,
                   rx.callout("No doctor is shown - tick at least one doctor above.", icon="info", size="1"),
                   rx.box(rx.box(
                       rx.flex(rx.box(width="64px", flex_shrink="0"), head, border_bottom=f"1px solid {BORDER}", background=SURFACE),
                       rx.flex(rx.box(labels, width="64px", flex_shrink="0"), body), min_width="480px"),
                       overflow_x="auto", border=f"1px solid {BORDER}", border_radius="12px", background=SURFACE))


def _board(S) -> rx.Component:
    """Week board: hour rows x day columns, each cell one summary of the places still open in that hour."""
    cols = rx.cond(S.cal_view == "Day", "minmax(0, 1fr)", "repeat(7, minmax(0, 1fr))")
    head = rx.box(rx.foreach(S.form_days, lambda d: rx.vstack(
        rx.text(d.dow, size="1", weight="bold", color=rx.cond(d.today, BLUE, MUTED), letter_spacing="0.04em"),
        rx.center(d.num, width="34px", height="34px", border_radius="50%", font_size="18px", font_weight="600", cursor="pointer",
                  on_click=S.cal_open_day(d.iso), title="Open day view",
                  background=rx.cond(d.today, ACCENT_SOLID, "transparent"), color=rx.cond(d.today, "white", NAVY)),
        spacing="1", align="center", padding="8px 0")), display="grid", grid_template_columns=cols, flex="1", min_width="0")
    labels = rx.vstack(*[rx.box(rx.text(f"{12 if h % 12 == 0 else h % 12}" + (" AM" if h < 12 else " PM"), size="1", color=MUTED),
                                height=f"{FORM_ROW_PX}px", width="100%", text_align="right", padding="4px 8px 0 0", box_sizing="border-box",
                                border_top=f"1px solid {BORDER}") for h in range(S.CFG.cal_start_hour, S.CFG.cal_end_hour)],
                        spacing="0", width="100%")
    body = rx.box(rx.foreach(S.form_days, lambda d: rx.box(
        rx.vstack(rx.foreach(d.cells, lambda c: _week_cell(S, c)), spacing="0", width="100%"),
        rx.cond(d.now_top != "", rx.box(rx.box(width="10px", height="10px", border_radius="50%", background=DANGER, position="absolute", left="-5px", top="-4px"),
                                        position="absolute", left="0", right="0", top=d.now_top, height="2px", background=DANGER, pointer_events="none", z_index="4")),
        position="relative", border_left=f"1px solid {BORDER}", min_width="0",
        background=rx.cond(d.today, "var(--cc-tint-soft)", "transparent"))), display="grid", grid_template_columns=cols, flex="1", min_width="0")
    return rx.box(rx.box(
        rx.flex(rx.box(width="56px", flex_shrink="0"), head, border_bottom=f"1px solid {BORDER}", background=SURFACE),
        rx.flex(rx.box(labels, width="56px", flex_shrink="0"), body), min_width="640px"),
        overflow_x="auto", border=f"1px solid {BORDER}", border_radius="12px", background=SURFACE)


def _form_calendar(S) -> rx.Component:
    """Appointment form: Day / Week / Month calendar. Clicking a doctor's open hour fills the date, time and doctor.
    Wave scheduling: each doctor takes several patients in the same hour, so the board shows places left per hour."""
    head = rx.flex(
        rx.icon_button(rx.icon("chevron-left", size=16), variant="outline", color_scheme="gray", size="2", cursor="pointer", type="button",
                       on_click=S.cal_step(-1), aria_label="Previous"),
        rx.button("Today", variant="outline", color_scheme="gray", size="2", cursor="pointer", type="button", on_click=S.cal_today),
        rx.icon_button(rx.icon("chevron-right", size=16), variant="outline", color_scheme="gray", size="2", cursor="pointer", type="button",
                       on_click=S.cal_step(1), aria_label="Next"),
        _month_year_picker(S), rx.spacer(),
        rx.segmented_control.root(*[rx.segmented_control.item(x, value=x) for x in ("Day", "Week", "Month")],
                                  value=S.cal_view, on_change=S.set_cal_view, size="2", flex_shrink="0"),
        align="center", gap="8px", wrap="wrap", margin_bottom="12px")
    legend = rx.hstack(
        rx.hstack(rx.box(width="14px", height="14px", border_radius="3px", border=f"2px solid {BLUE}", background=TINT), rx.text("Your pick", size="1", color=MUTED), spacing="1", align="center"),
        rx.hstack(rx.box(width="14px", height="14px", border_radius="3px", background="repeating-linear-gradient(135deg, var(--cc-surface-alt) 0 3px, var(--cc-border) 3px 4px)"),
                  rx.text("Nobody on shift", size="1", color=MUTED), spacing="1", align="center"),
        rx.text("Day view colours = the doctor's colour (strong = open, faint = full). 'Time off' hours can't be booked; a doctor's walk-in cutoff shows under their name.", size="1", color=MUTED),
        rx.text("Each doctor takes 4 patients per hour. Day view: click a doctor's column to book them. Week view: click an hour.", size="1", color=MUTED),
        spacing="4", align="center", wrap="wrap", margin_top="10px")
    return rx.box(
        rx.hstack(rx.icon("calendar-days", size=18, color=BLUE), rx.text("Appointment calendar", weight="bold", color=NAVY, size="3"), rx.spacer(),
                  rx.badge(S.sel_summary, size="2", variant="soft", color_scheme="blue", white_space="normal"), align="center", wrap="wrap"),
        rx.text("Browse by day, week or month and click an open hour to fill the date, time and doctor above (in Month view, double-click a day to see its times). "
                "Tick more doctors, or a type of practitioner, to compare who is free.", size="2", color=MUTED, margin_y="8px"),
        _filter_card(S),
        rx.box(height="1px", background=BORDER, margin_y="16px"),
        head,
        rx.cond(S.cal_msg != "", rx.callout(S.cal_msg, icon=rx.cond(S.cal_msg_bad, "triangle-alert", "info"), size="1", margin_bottom="10px",
                                            color_scheme=rx.cond(S.cal_msg_bad, "red", "blue"), role="status")),
        rx.cond(S.cal_view == "Month", _month_view(S, True), rx.cond(S.cal_view == "Day", _board_day(S), _board(S))),
        legend,
        margin_top="18px", width="100%")


def _addons_panel(S) -> rx.Component:
    """Charge form: base price comes from the appointment's visit type; tick extra services to bill on the same visit."""
    chip = lambda o: rx.button(  # noqa: E731
        rx.cond(o["on"] != "", rx.icon("check", size=14), rx.icon("plus", size=14)), o["name"],
        rx.text(o["price_disp"], size="1", weight="regular"), type="button", size="2", cursor="pointer", aria_label="Add " + o["name"],
        variant=rx.cond(o["on"] != "", "solid", "outline"), on_click=S.toggle_addon(o["code"]))
    return rx.cond(S.editing_code == "", rx.box(
        rx.hstack(rx.icon("circle-plus", size=18, color=BLUE), rx.text("Add more services", weight="bold", color=NAVY, size="3"),
                  rx.spacer(), rx.text("Invoice total: ", S.invoice_total, size="2", weight="bold", color=NAVY), align="center", wrap="wrap"),
        rx.cond(S.base_hint != "", rx.text(S.base_hint, size="2", color=MUTED, margin_top="6px")),
        rx.cond(S.coverage_hint != "", rx.hstack(rx.icon("shield-check", size=15, color=BLUE), rx.text(S.coverage_hint, size="2", color=NAVY),
                                                 spacing="2", align="center", margin_top="6px")),
        rx.text("Tick any extra services done on this visit (e.g. Chest X-ray, Urinalysis, Medical Certificate). "
                "Each is saved as its own charge line.", size="2", color=MUTED, margin_y="6px"),
        rx.box(rx.foreach(S.addon_choices, chip), display="flex", flex_wrap="wrap", gap="8px"),
        rx.cond(S.addon_count > 0, rx.text(S.addon_count, " extra service(s) will be added when you save.", size="1", color=MUTED, margin_top="8px")),
        margin_top="18px", padding="14px", border=f"1px solid {BORDER}", border_radius="12px", background=SURFACE_ALT, width="100%"))


def _qp_lbl(label: str, required: bool = True):
    return rx.hstack(rx.text(label, size="1", weight="bold", color=NAVY),
                     rx.text("*" if required else "(Optional)", size="1", color=DANGER if required else MUTED), spacing="1", align="center")


def _qp_field(S, k: str, label: str, required: bool = True, span2: bool = False, **kw):
    return rx.vstack(_qp_lbl(label, required),
                     rx.input(value=S.qp[k], on_change=lambda v: S.qp_set(k, v), on_blur=lambda: S.qp_norm(k), size="2", width="100%", variant="surface",
                              color_scheme=rx.cond(S.qp_err.contains(k), "red", "blue"), **kw),
                     rx.cond(S.qp_err.contains(k), rx.text(S.qp_err[k], size="1", color=DANGER)),
                     spacing="1", align="start", width="100%", grid_column="1 / -1" if span2 else "auto")


def _qp_dialog(S) -> rx.Component:
    """Register a brand-new patient without leaving the form; the new patient is selected automatically.
    Same compact card layout as the Patient form: tinted header with the next Patient ID, two-column grid, required marks."""
    from ..states.people import GENDERS
    two = rx.breakpoints(initial="1fr", sm="1fr 1fr")
    return rx.dialog.root(rx.dialog.content(
        rx.hstack(rx.icon("user-round", size=16, color=BLUE), rx.dialog.title("Register new patient", size="3", margin="0", color=NAVY),
                  rx.spacer(), rx.badge(rx.text("Patient ID: ", S.qp_code), variant="soft", color_scheme="blue", size="1"),
                  align="center", spacing="2", padding="9px 14px", background=TINT, border_radius="10px", width="100%"),
        rx.box(_qp_field(S, "first_name", "First Name", placeholder="Enter first name", max_length=50),
               _qp_field(S, "middle_name", "Middle Name", required=False, placeholder="Enter middle name", max_length=50),
               _qp_field(S, "last_name", "Last Name", span2=True, placeholder="Enter last name", max_length=50),
               _qp_field(S, "dob", "Date of Birth", type="date"),
               rx.vstack(_qp_lbl("Gender"),
                         rx.select(GENDERS, value=S.qp["gender"], on_change=lambda v: S.qp_set("gender", v), placeholder="Select gender...",
                                   size="2", width="100%"),
                         rx.cond(S.qp_err.contains("gender"), rx.text(S.qp_err["gender"], size="1", color=DANGER)),
                         spacing="1", align="start", width="100%"),
               _qp_field(S, "phone", "Phone Number", type="tel", placeholder="09XXXXXXXXX", max_length=16),
               _qp_field(S, "email", "Email", required=False, type="email", placeholder="Enter email", max_length=120),
               rx.vstack(_qp_lbl("Address"),
                         rx.text_area(value=S.qp["address"], on_change=lambda v: S.qp_set("address", v), on_blur=lambda: S.qp_norm("address"), placeholder="Enter complete address",
                                      size="2", rows="3", width="100%", variant="surface", resize="none", max_length=300,
                                      color_scheme=rx.cond(S.qp_err.contains("address"), "red", "blue")),
                         rx.cond(S.qp_err.contains("address"), rx.text(S.qp_err["address"], size="1", color=DANGER)),
                         spacing="1", align="start", width="100%", grid_column="1 / -1"),
               display="grid", grid_template_columns=two, gap="10px 14px", margin_top="14px"),
        rx.flex(rx.button("Cancel", variant="soft", color_scheme="gray", size="2", cursor="pointer", on_click=S.qp_cancel),
                rx.button(rx.icon("user-plus", size=15), "Register & select", size="2", cursor="pointer", on_click=S.qp_save),
                gap="10px", justify="end", margin_top="14px"), max_width="640px", padding="16px", aria_describedby=None),
        open=S.qp_open, on_open_change=S.set_qp_open)


def _form_switch(S) -> rx.Component:
    """Tabs above a new-record form to hop to a sibling form (Vitals <-> Allergies) with the patient carried over."""
    cfg = S.CFG
    here = rx.button(rx.icon(cfg.icon, size=15), cfg.singular, size="2", variant="solid", color_scheme="blue", cursor="pointer", type="button")
    others = [rx.button(rx.icon(ic, size=15), lb, size="2", variant="soft", cursor="pointer", type="button", on_click=S.switch_form(i),
                        aria_label=f"Switch to {lb} (keeps the patient)") for i, (lb, ic, _r, _k) in enumerate(cfg.form_switch)]
    return rx.hstack(rx.text("Recording together:", size="2", color=MUTED), here, *others, spacing="2", align="center", wrap="wrap",
                     margin_bottom="14px", class_name="no-print")


def form_page(S) -> rx.Component:
    cfg = S.CFG
    form_card = card(
        rx.hstack(rx.icon(cfg.icon, size=20, color=BLUE), rx.heading(f"{cfg.singular} Information", size="4", color=NAVY),
                  rx.spacer(), rx.badge(rx.hstack(rx.text(f"{cfg.singular} ID:"), rx.text(S.code_preview, weight="bold"), spacing="1"),
                                        size="2", variant="soft"),
                  background=TINT_SOFT, padding="12px 16px", border_radius="10px", margin_bottom="18px", align="center"),
        rx.cond(S.editing_code == "", _form_switch(S)) if cfg.form_switch else rx.fragment(),
        rx.box(*[_field(S, f) for f in cfg.fields], display="grid",
               grid_template_columns=rx.breakpoints(initial="1fr", sm="1fr 1fr"), gap="16px 20px"),
        _form_calendar(S) if hasattr(S, "form_days") else rx.fragment(),
        _addons_panel(S) if hasattr(S, "addon_choices") else rx.fragment(),
        rx.flex(rx.button(rx.icon("x", size=16), "Cancel", variant="outline", size="3", cursor="pointer",
                          on_click=[rx.call_script("window.__ccCancel=1"), rx.redirect(cfg.route)]),
                rx.spacer(),
                *[rx.cond(S.editing_code == "", rx.button(rx.icon(ic, size=16), f"Save & add {lb.lower()}", variant="soft", size="3", cursor="pointer",
                                                          on_click=S.save_then(i), margin_right="10px"))
                  for i, (lb, ic, _r, _k) in enumerate(cfg.form_switch)],
                rx.button(rx.icon("save", size=16), rx.cond(S.editing_code != "", f"Update {cfg.singular}", f"Save {cfg.singular}"),
                          size="3", cursor="pointer", on_click=S.save, color_scheme="blue"),
                margin_top="24px", align="center"), flex="1", min_width="0")
    helper = card(
        rx.icon("clipboard-check", size=30, color=BLUE),
        rx.heading(f"{cfg.singular} Checklist", size="4", color=NAVY, margin_y="8px"),
        rx.text(cfg.helper_text or "Complete the fields. Required fields are marked with *.", size="2", color=MUTED, margin_bottom="12px"),
        _checklist(S),
        rx.callout(cfg.id_hint or f"{cfg.singular} ID is generated automatically ({cfg.prefix}{1:0{cfg.width}d}, ...).",
                   icon="info", size="1", margin_top="16px"),
        width=["100%", "100%", "280px", "340px"], flex_shrink="0", align_self="flex-start",
        position=rx.breakpoints(initial="static", md="sticky"), top="16px", class_name="cc-form-helper")
    body = rx.box(
        page_header(cfg.icon, S.form_title, rx.cond(S.editing_code != "", f"Update this {cfg.singular.lower()}'s details.",
                                                    f"Register a new {cfg.singular.lower()} in the clinic system.")),
        rx.flex(form_card, helper, gap="20px", direction=rx.breakpoints(initial="column", md="row"), align="start",
                class_name="cc-form-split"))
    if any(f.kind == "ref" and f.ref == "patient" for f in cfg.fields):
        body = rx.box(body, _qp_dialog(S))
    return shell(body)
