# Copyright (c) 2026 Frances Angelica V. Tomales. All rights reserved.
# This source code is for educational/portfolio use only.
# Commercial use is strictly prohibited without written permission.
"""Top-bar 'Staff invites' menu item (admin only) + its dialog (Invites tab, Accounts tab)."""
import reflex as rx

from ..invites import EXPIRY_CHOICES, INVITE_ROLES
from ..states.auth import AuthState
from ..states.invite_admin import InviteState
from .ui import BLUE, BORDER, MUTED, NAVY, TINT


def invites_menu_item() -> rx.Component:
    """Put inside the user dropdown (rx.menu.content). Rendered for admins only."""
    return rx.cond(AuthState.role == "admin",
                   rx.menu.item(rx.icon("user-plus", size=15), "Staff invites", cursor="pointer", on_click=InviteState.open_dialog))


def _lab(t: str) -> rx.Component:
    return rx.text(t, size="2", weight="bold", color=NAVY)


def _code_box(code: rx.Var, hint: str, copy_ev, extra=None) -> rx.Component:
    return rx.vstack(
        rx.text(hint, size="1", color=MUTED),
        rx.text(code, size="7", weight="bold", color=BLUE, style={"fontFamily": "monospace", "letterSpacing": "0.08em"}),
        rx.hstack(rx.button(rx.icon("copy", size=14), "Copy code", size="2", variant="soft", cursor="pointer", on_click=copy_ev), *([extra] if extra is not None else []),
                  spacing="2", wrap="wrap"),
        spacing="2", align="center", width="100%", padding="14px", background=TINT, border=f"1px solid {BORDER}", border_radius="10px")


def _invite_row(r: rx.Var) -> rx.Component:
    return rx.hstack(
        rx.vstack(rx.text(r["label"], size="2", weight="medium", color=NAVY),
                  rx.text(r["role"], " · created ", r["created"],
                          rx.cond(r["status"] == "Active", " · expires " + r["expires"],
                                  rx.cond(r["used_by"] != "", " · used by " + r["used_by"], "")),
                          size="1", color=MUTED), spacing="0", align="start", flex="1", min_width="0"),
        rx.badge(r["status"], variant="soft", color_scheme=rx.match(r["status"], ("Active", "green"), ("Used", "gray"), ("Expired", "orange"), "red")),
        rx.cond(r["can_revoke"] == "1", rx.button("Revoke", size="1", variant="soft", color_scheme="red", cursor="pointer",
                                                  on_click=InviteState.revoke(r["id"]))),
        align="center", spacing="3", width="100%", padding="8px 10px", border=f"1px solid {BORDER}", border_radius="8px")


def _account_row(a: rx.Var) -> rx.Component:
    return rx.hstack(
        rx.vstack(rx.text(a["name"], " (", a["username"], ")", size="2", weight="medium", color=NAVY),
                  rx.text(a["role"], rx.cond(a["linked"] != "", " · " + a["linked"], ""), size="1", color=MUTED),
                  spacing="0", align="start", flex="1", min_width="0"),
        rx.badge(a["active"], variant="soft", color_scheme=rx.cond(a["active"] == "Active", "green", "gray")),
        rx.cond(a["can_manage"] == "1", rx.hstack(
            rx.button("Reset password", size="1", variant="soft", cursor="pointer", on_click=InviteState.reset_password(a["username"])),
            rx.button(rx.cond(a["active"] == "Active", "Disable", "Enable"), size="1", variant="soft", color_scheme="gray", cursor="pointer",
                      on_click=InviteState.toggle_active(a["username"])), spacing="2")),
        align="center", spacing="3", width="100%", padding="8px 10px", border=f"1px solid {BORDER}", border_radius="8px", wrap="wrap")


def _invites_tab() -> rx.Component:
    S = InviteState
    return rx.vstack(
        rx.text("Create a one-time code for each new staff member. It works once, expires, and fixes their role.", size="2", color=MUTED),
        rx.flex(
            rx.vstack(_lab("Account type"), rx.select([r.capitalize() for r in INVITE_ROLES], value=S.role.capitalize(),
                                                       on_change=lambda v: S.set_role(v.lower()), width="100%"), spacing="1", align="start", flex="1", min_width="140px"),
            rx.vstack(_lab("Valid for"), rx.select(list(EXPIRY_CHOICES), value=S.expiry, on_change=S.set_expiry, width="100%"),
                      spacing="1", align="start", flex="1", min_width="120px"), gap="12px", width="100%", wrap="wrap"),
        rx.cond(S.role == "doctor",
                rx.vstack(_lab("Which doctor?"),
                          rx.select(S.doctor_opts, value=S.doctor_pick, on_change=S.set_doctor_pick, width="100%"),
                          rx.text("Pick an existing doctor (they can then only make one account), or add a new doctor. "
                                  "Doctors who already have an account or a pending invite are not listed.", size="1", color=MUTED),
                          spacing="1", align="start", width="100%"),
                rx.vstack(_lab("Staff member's name"),
                          rx.input(value=S.label, on_change=S.set_label, placeholder="e.g. Ana Cruz", max_length=60, width="100%"),
                          spacing="1", align="start", width="100%")),
        rx.button(rx.icon("key-round", size=15), "Generate one-time code", cursor="pointer", on_click=S.generate, width="100%"),
        rx.cond(S.error != "", rx.callout(S.error, icon="triangle-alert", color_scheme="red", size="1", width="100%")),
        rx.cond(S.new_code != "", _code_box(
            S.new_code, "Copy it now - it is shown only once:", S.copy_code,
            rx.button(rx.icon("link", size=14), "Copy invite link", size="2", variant="soft", cursor="pointer", on_click=S.copy_link))),
        _lab("Recent invites"),
        rx.cond(S.rows.length() > 0,
                rx.vstack(rx.foreach(S.rows, _invite_row), spacing="2", width="100%", max_height="220px", overflow_y="auto"),
                rx.text("No invites yet.", size="2", color=MUTED)),
        spacing="3", width="100%", margin_top="12px")


def _accounts_tab() -> rx.Component:
    S = InviteState
    return rx.vstack(
        rx.text("Forgot password? Generate a one-time reset code and give it to the person. They enter it at Sign in → Forgot password.", size="2", color=MUTED),
        rx.cond(S.error != "", rx.callout(S.error, icon="triangle-alert", color_scheme="red", size="1", width="100%")),
        rx.cond(S.reset_code != "", _code_box(S.reset_code, "Reset code for the account below - shown only once, valid 24 hours:", S.copy_reset,
                                              rx.badge(S.reset_user, variant="soft", size="2"))),
        rx.vstack(rx.foreach(S.accounts, _account_row), spacing="2", width="100%", max_height="320px", overflow_y="auto"),
        spacing="3", width="100%", margin_top="12px")


def invites_dialog() -> rx.Component:
    """This sits in the shared layout (every page). The body is wrapped in rx.cond(S.show, ...): React only builds it while the dialog is
    open (the untaken branch of the compiled ternary is never evaluated), so the closed dialog costs almost nothing per page render."""
    S = InviteState
    return rx.dialog.root(rx.cond(S.show, rx.dialog.content(
        rx.dialog.title("Staff"),
        rx.tabs.root(
            rx.tabs.list(rx.tabs.trigger("Invites", value="invites"), rx.tabs.trigger("Accounts", value="accounts")),
            rx.tabs.content(_invites_tab(), value="invites"),
            rx.tabs.content(_accounts_tab(), value="accounts"),
            value=S.tab, on_change=S.set_tab, width="100%"),
        rx.flex(rx.dialog.close(rx.button("Close", variant="soft", color_scheme="gray", cursor="pointer")), justify="end", margin_top="16px"),
        max_width="560px")), open=S.show, on_open_change=S.set_show)
