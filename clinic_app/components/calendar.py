# Copyright (c) 2026 Frances Angelica V. Tomales. All rights reserved.
# This source code is for educational/portfolio use only.
# Commercial use is strictly prohibited without written permission.
"""Calendar view component for appointment scheduling."""
import reflex as rx
from datetime import date, timedelta
from clinic_app.states.dashboard import DashboardState as D
from clinic_app.components.ui import NAVY, BLUE, BORDER, MUTED, TINT, TINT_BORDER, card, status_badge


def _weekday_header(day_name: str) -> rx.Component:
    return rx.table.column_header_cell(
        rx.text(day_name, size="2", weight="medium", color=NAVY, text_align="center"),
        white_space="nowrap",
    )


def _time_slot_cell(time_str: str) -> rx.Component:
    return rx.table.cell(
        rx.text(time_str, size="1", color=MUTED, text_align="right", white_space="nowrap"),
        width="80px",
    )


def _appointment_cell(appt: dict) -> rx.Component:
    return rx.table.cell(
        rx.box(
            rx.text(appt["pid"] + " - " + appt["patient"], size="1", weight="bold", color=NAVY),
            rx.text(appt["doctor"], size="1", color=MUTED),
            rx.text(appt["type"], size="1", color=BLUE),
            status_badge(appt["status"], size="1"),
            padding="4px",
            border_radius="6px",
            background=TINT,
            border=f"1px solid {TINT_BORDER}",
            width="100%",
        ),
        white_space="normal",
    )


def calendar_week_view() -> rx.Component:
    """A simple weekly calendar view showing today's appointments by time slot."""
    # Time slots from 08:00 to 17:00 in 30-min increments
    slots = []
    for h in range(8, 17):
        for m in (0, 30):
            slots.append(f"{h:02d}:{m:02d}")

    today = date.today()
    weekdays = [(today + timedelta(days=i)).strftime("%a %m/%d") for i in range(5)]

    return card(
        rx.heading("Weekly Schedule", size="5", color=NAVY, margin_bottom="12px"),
        rx.box(
            rx.table.root(
                rx.table.header(
                    rx.table.row(
                        _table_cell("Time", header=True),
                        *[_weekday_header(d) for d in weekdays],
                    )
                ),
                rx.table.body(
                    rx.foreach(
                        slots,
                        lambda slot: rx.table.row(
                            _time_slot_cell(slot),
                            rx.foreach(
                                weekdays,
                                lambda _d: rx.table.cell(
                                    rx.box(
                                        rx.text("No appointments", size="1", color=MUTED),
                                        padding="4px",
                                        text_align="center",
                                        height="60px",
                                    ),
                                    border_top=f"1px solid {BORDER}",
                                    height="60px",
                                ),
                            ),
                            border_top=f"1px solid {BORDER}",
                        ),
                    )
                ),
                variant="ghost",
                size="1",
                width="100%",
            ),
            overflow_x="auto",
        ),
    )


def _table_cell(text: str, header: bool = False) -> rx.Component:
    cell = rx.table.column_header_cell if header else rx.table.cell
    return cell(
        rx.text(text, size="2", weight="medium", color=NAVY, text_align="center"),
        white_space="nowrap",
    )
