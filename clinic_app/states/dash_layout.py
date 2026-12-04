# Copyright (c) 2026 Frances Angelica V. Tomales. All rights reserved.
# This source code is for educational/portfolio use only.
# Commercial use is strictly prohibited without written permission.
"""Dashboard layout: which sections exist and the default arrangement.

The arrangement itself (drag-to-dock, resize, hide) is handled in the browser by components/dock.js and saved in localStorage;
this state only tracks whether 'Customize layout' mode is on.
"""
import reflex as rx

SECTIONS = {
    "kpis": "Key metrics",
    "quick": "Quick actions",
    "alerts": "Inventory alerts",
    "safety": "Clinical safety",
    "followups": "Front-desk follow-ups",
    "today": "Today's patients",
    "chart": "Revenue chart",
    "recent": "Recent appointments",
}


def _leaf(k):
    return {"t": "leaf", "k": k}


# DEFAULT LAYOUT = the one recommended in clinic_dashboard_ui_ux_audit.md (section 4):
#   KPIs / Quick Actions / Inventory alerts, then [ Clinical Safety over Front-Desk Follow-Ups | Today's Patients ],
#   then the revenue chart and the recent appointments log. Bump KEY in dock.js whenever this changes.
DEFAULT_TREE = {"t": "col", "w": [1, 1, 1, 1, 1, 1], "c": [
    _leaf("kpis"), _leaf("quick"), _leaf("alerts"),
    {"t": "row", "w": [1, 1], "c": [
        {"t": "col", "w": [1, 1], "c": [_leaf("safety"), _leaf("followups")]},
        _leaf("today")]},
    _leaf("chart"), _leaf("recent")]}


class DashLayoutState(rx.State):
    editing: bool = False

    @rx.event
    def set_editing(self, v: bool):
        self.editing = v
