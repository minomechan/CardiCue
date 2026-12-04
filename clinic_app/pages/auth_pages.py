# Copyright (c) 2026 Frances Angelica V. Tomales. All rights reserved.
# This source code is for educational/portfolio use only.
# Commercial use is strictly prohibited without written permission.
import reflex as rx

from ..states.auth import AuthState
from ..states.reset_pw import ResetState
from ..components.auth_ui import au_check, au_error, au_input, auth_shell


def login_page() -> rx.Component:
    return auth_shell(
        "Welcome!", "Sign in to manage patients, appointments and billing.",
        rx.form(
            rx.box(
                au_input(icon="user", value=AuthState.login_user, on_change=AuthState.set_login_user, placeholder="Your username",
                         aria_label="Username", auto_focus=True, auto_complete="username"),
                au_input(icon="lock", value=AuthState.login_pass, on_change=AuthState.set_login_pass, placeholder="Your password",
                         aria_label="Password", auto_complete="current-password",
                         type=rx.cond(AuthState.show_password, "text", "password")),
                au_check("Show password", AuthState.show_password, lambda _: AuthState.toggle_password()),
                au_error(AuthState.login_error),
                rx.box(rx.el.button("Sign in", type="submit", class_name="au-btn primary"),
                       rx.link("Create account", href="/signup", class_name="au-btn ghost"),
                       class_name="au-actions"),
                rx.box(rx.link("Forgot password?", href="/forgot-password", class_name="au-link"), class_name="au-links"),
                class_name="au-form"),
            on_submit=lambda _: AuthState.login(), width="100%"),
        
    )


def forgot_page() -> rx.Component:
    S = ResetState
    pw = dict(auto_complete="new-password", type=rx.cond(S.show_password, "text", "password"))
    return auth_shell(
        "Reset password", "Ask your clinic administrator for a one-time reset code (Staff -> Accounts), then enter it here.",
        rx.form(
            rx.box(
                au_input(icon="user", value=S.username, on_change=S.set_username, placeholder="Your username", aria_label="Username",
                         auto_complete="username", auto_focus=True),
                au_input(icon="key-round", value=S.code, on_change=S.set_code, placeholder="One-time reset code (e.g. 7K3QD-M9XWP)",
                         aria_label="One-time reset code", auto_complete="off"),
                au_input(icon="lock", value=S.password, on_change=S.set_password, placeholder="New password (8+ characters)",
                         aria_label="New password", **pw),
                au_input(icon="lock", value=S.confirm, on_change=S.set_confirm, placeholder="Confirm new password",
                         aria_label="Confirm new password", **pw),
                au_check("Show passwords", S.show_password, lambda _: S.toggle_show()),
                au_error(S.error),
                rx.box(rx.el.button("Change password", type="submit", class_name="au-btn primary"),
                       rx.link("Back to sign in", href="/login", class_name="au-btn ghost"), class_name="au-actions"),
                class_name="au-form"),
            on_submit=lambda _: S.submit(), width="100%"),
    )
