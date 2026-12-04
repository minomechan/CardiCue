# Copyright (c) 2026 Frances Angelica V. Tomales. All rights reserved.
# This source code is for educational/portfolio use only.
# Commercial use is strictly prohibited without written permission.
"""Restock dialog - mounted once in the app shell so any page can open it.

Two intents: request stock (logged as Pending Delivery, inventory untouched) or receive stock (inventory updated and
'Received By' recorded). No unit cost: clinic staff do not set supplier prices."""
import reflex as rx

from ..states.pharmacy import RestockState as R
from .ui import BLUE, DANGER, INPUT_DEFAULT, MUTED, NAVY, search_select


def _label(text, **kw):
    return rx.text(text, size="2", weight="bold", color=NAVY, margin_top=kw.pop("margin_top", "6px"))


def restock_dialog() -> rx.Component:
    return rx.dialog.root(
        rx.dialog.content(
            rx.hstack(rx.icon("package-plus", color=BLUE),
                      rx.dialog.title(rx.cond(R.is_receive, "Receive stock", "Request restock"), margin="0"),
                      align="center", margin_bottom="4px"),
            rx.dialog.description(
                rx.cond(R.is_receive,
                        "Stock has arrived: this adds it to inventory and records who received it.",
                        "Log a request for stock. Inventory does not change until the delivery is received."),
                margin_bottom="10px"),
            rx.cond(~R.fixed_mode, rx.segmented_control.root(
                rx.segmented_control.item("Request stock", value="request"),
                rx.segmented_control.item("Receive now", value="receive"),
                value=R.mode, on_change=R.set_mode, size="2", margin_bottom="12px")),
            rx.vstack(
                rx.cond(R.needs_item, rx.vstack(
                    _label("Item delivered", margin_top="0"),
                    search_select(R.item_opts, R.item, lambda v: R.set_item(v), placeholder="Search inventory item...",
                                  block=True, aria="Item delivered"),
                    spacing="1", align="start", width="100%"),
                    rx.hstack(rx.text(R.name, weight="bold", color=NAVY),
                              rx.text("· on hand:", color=MUTED), rx.text(R.on_hand, color=NAVY), rx.text(R.unit, color=MUTED),
                              rx.text("· reorder at", color=MUTED), rx.text(R.reorder, color=NAVY), spacing="1", wrap="wrap")),
                _label(rx.cond(R.is_receive, "Quantity received", "Quantity to request")),
                rx.input(value=R.qty, on_change=R.set_qty, type="number", min="1", size="3", width="100%", **INPUT_DEFAULT),
                rx.cond(R.is_receive & ~R.needs_item, rx.hstack(rx.text("New total on hand:", size="2", color=MUTED),
                                                                rx.text(R.new_total, size="2", weight="bold", color=NAVY), spacing="2")),
                _label("Supplier"),
                rx.select(R.supplier_opts, value=R.supplier, on_change=R.set_supplier, placeholder="Select supplier", size="3",
                          width="100%", aria_label="Supplier"),
                rx.cond(R.supplier_opts.length() == 0, rx.hstack(
                    rx.text("No active suppliers yet.", size="2", color=MUTED),
                    rx.link("Add a supplier", href="/suppliers/new", size="2", on_click=R.set_open(False)), spacing="2")),
                rx.cond(R.is_receive, rx.vstack(
                    _label("Received by"),
                    rx.input(value=R.received_by, on_change=R.set_received_by, max_length=100, size="3", width="100%",
                             placeholder="Name of the person who received the delivery", **INPUT_DEFAULT),
                    spacing="1", align="start", width="100%")),
                _label("Notes / delivery receipt no. (optional)"),
                rx.input(value=R.notes, on_change=R.set_notes, max_length=200, size="3", width="100%", **INPUT_DEFAULT),
                rx.cond(R.error != "", rx.text(R.error, size="2", color=DANGER, weight="medium")),
                spacing="2", align="start", width="100%"),
            rx.flex(rx.dialog.close(rx.button("Cancel", variant="soft", color_scheme="gray", cursor="pointer")),
                    rx.button(rx.cond(R.is_receive, rx.icon("package-check", size=16), rx.icon("send", size=16)),
                              rx.cond(R.is_receive, "Receive stock", "Request restock"), on_click=R.confirm, cursor="pointer"),
                    gap="12px", justify="end", margin_top="18px"),
            max_width="460px"),
        open=R.open, on_open_change=R.set_open)
