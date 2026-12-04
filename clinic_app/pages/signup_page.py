# Copyright (c) 2026 Frances Angelica V. Tomales. All rights reserved.
# This source code is for educational/portfolio use only.
# Commercial use is strictly prohibited without written permission.
"""Staff signup page (route /signup): needs a one-time invite code from the clinic administrator."""
import reflex as rx

from ..states.signup import SignupState
from ..components.auth_ui import au_check, au_error, au_input, au_meter, auth_shell


def signup_page() -> rx.Component:
    S = SignupState
    pw = dict(auto_complete="new-password", type=rx.cond(S.show_password, "text", "password"))
    return auth_shell(
        "Welcome!", "Create your staff account. You need a one-time invite code from your clinic administrator.",
        rx.form(
            rx.box(
                au_input(icon="ticket", value=S.invite, on_change=S.set_invite, on_blur=S.check_invite, placeholder="One-time invite code (e.g. 7K3QD-M9XWP)",
                         aria_label="One-time invite code", auto_complete="off", auto_focus=True),
                rx.cond(S.invite_role != "", rx.box(S.invite_note, class_name="au-ok")),
                au_input(icon="user", value=S.full_name, on_change=S.set_full_name, placeholder="Your name (e.g. Gio Tinan)", aria_label="Full name"),
                au_input(icon="at-sign", value=S.username, on_change=S.set_username, placeholder="Username (e.g. dr.santos)", aria_label="Username",
                         auto_complete="username"),
                rx.cond(S.is_doctor, rx.box(
                    au_input(icon="stethoscope", value=S.specialization, on_change=S.set_specialization, placeholder="Specialization (e.g. Cardiology)",
                             aria_label="Specialization"),
                    au_input(icon="phone", value=S.phone, on_change=S.set_phone, placeholder="Mobile number (09XXXXXXXXX)", aria_label="Mobile number"),
                    class_name="au-form")),
                au_input(icon="lock", value=S.password, on_change=S.set_password, placeholder="Create password (8+ characters)", aria_label="Password", **pw),
                au_meter(S.password),
                au_input(icon="lock", value=S.confirm, on_change=S.set_confirm, placeholder="Confirm password", aria_label="Confirm password", **pw),
                au_check("Show passwords", S.show_password, lambda _: S.toggle_show()),
                au_error(S.error),
                rx.box(rx.el.button("Create account", type="submit", class_name="au-btn primary"),
                       rx.link("Sign in", href="/login", class_name="au-btn ghost"), class_name="au-actions"),
                class_name="au-form"),
            on_submit=lambda _: S.submit(), width="100%"),
        scroll=True, tagline="Join the clinic team - your administrator's invite code links your account to the right role.",
    )
