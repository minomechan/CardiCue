# Copyright (c) 2026 Frances Angelica V. Tomales. All rights reserved.
# This source code is for educational/portfolio use only.
# Commercial use is strictly prohibited without written permission.
"""Split-screen sign in / sign up / forgot-password layout (white illustration panel + blue form panel), clinic themed.

Used by pages/auth_pages.py and pages/signup_page.py. All colours are fixed (not theme variables) so the pages look the same in
light and dark mode, like the reference design.
"""
import reflex as rx

CREDIT = "Website made by Frances Angelica V. Tomales in Fulfilment of the Requirements of Advanced Programming"

# Illustration: assets/cardicueLanding.svg, served as a static file (cached by the browser; not re-sent inside every page's HTML).
# The SVG is 600x400 with wide empty margins, so the box below crops it to the artwork (x 95..473, y 55..350 of the viewBox).
def _illustration() -> rx.Component:
    """A real component (not rx.html): its box is a DIRECT flex child of .au-left, so `width:100%` resolves; the rx.html wrapper div shrank to
    its content inside the centered flex column and collapsed the cropped box to 0 px."""
    return rx.box(rx.el.img(src="/cardicueLanding.svg", alt="Doctor next to a secure patient record", width="600", height="400",
                            decoding="async", fetchpriority="high"), class_name="au-ill")

AUTH_CSS = """
html body .au-wrap{min-height:100vh;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:14px;padding:24px 16px;background:var(--cc-bg);}
html body .au-card{display:grid;grid-template-columns:1fr 1fr;width:min(1080px,100%);min-height:620px;border-radius:14px;overflow:hidden;
  border:1px solid var(--cc-border);box-shadow:0 18px 48px rgba(16,42,90,.18);background:var(--cc-surface);}
html body .au-left{background:#fff;display:flex;flex-direction:column;align-items:center;justify-content:center;padding:28px 24px;gap:10px;text-align:center;}
html body .au-brand{display:flex;align-items:center;justify-content:center;gap:10px;color:#0B2A5B;font-weight:800;font-size:40px;line-height:1.1;letter-spacing:.3px;}
html body .au-brand svg{color:var(--cc-accent-solid);}
html body .au-tag{color:#4C6FA5;font-size:15px;text-align:center;max-width:420px;line-height:1.5;margin-top:4px;}
html body .au-ill{position:relative;width:100%;max-width:470px;aspect-ratio:378/295;overflow:hidden;}
html body .au-ill img{position:absolute;display:block;max-width:none;width:158.73%;height:auto;left:-25.13%;top:-18.64%;user-select:none;pointer-events:none;}
html body .au-right{background:var(--cc-accent-solid);color:#fff;display:flex;flex-direction:column;justify-content:center;padding:44px 56px;}
html body .au-title{font-size:56px;font-weight:800;line-height:1.1;margin:0 0 10px;color:#fff;letter-spacing:.3px;text-align:center;}
html body .au-sub{font-size:17px;color:#E6EEFC;margin:0 auto 26px;line-height:1.5;text-align:center;max-width:460px;}
html body .au-form{display:flex;flex-direction:column;gap:14px;width:100%;}
html body .au-input.rt-TextFieldRoot{height:44px;border-radius:999px;background:#fff;box-shadow:none;color:#0B2A5B;padding:0 6px;}
html body .au-input.rt-TextFieldRoot::before{display:none;}
html body .au-input .rt-TextFieldInput{color:#0B2A5B;font-size:14px;height:44px;}
html body .au-input .rt-TextFieldInput::placeholder{color:#6F8DB8;}
html body .au-input .rt-TextFieldSlot{color:#4C6FA5;padding-left:12px;}
html body .au-input:focus-within{outline:2px solid #fff;outline-offset:2px;}
html body .au-chk{color:#E6EEFC;font-size:13px;display:flex;align-items:center;gap:8px;cursor:pointer;width:fit-content;}
html body .au-chk input{width:16px;height:16px;accent-color:#fff;cursor:pointer;margin:0;}
html body .au-meter{display:flex;align-items:center;gap:10px;color:#E6EEFC;font-size:13px;}
html body .au-meter .bars{display:flex;gap:6px;flex:1;}
html body .au-meter .bar{height:4px;border-radius:4px;flex:1;background:rgba(255,255,255,.28);}
html body .au-meter .bar.on{background:#fff;}
html body .au-actions{display:flex;gap:16px;align-items:center;justify-content:center;margin-top:8px;flex-wrap:wrap;}
html body .au-btn,html body a.au-btn{display:inline-flex;align-items:center;justify-content:center;height:44px;padding:0 30px;border-radius:999px;font-size:14px;
  font-weight:700;cursor:pointer;text-decoration:none;transition:transform .12s,box-shadow .12s;font-family:inherit;}
html body .au-btn.primary{border:0;color:var(--cc-accent-solid);background:#fff;box-shadow:0 6px 16px rgba(5,25,70,.28);}
html body .au-btn.primary:hover{transform:translateY(-1px);box-shadow:0 8px 20px rgba(5,25,70,.36);}
html body .au-btn.ghost{border:1.5px solid #fff;color:#fff;background:transparent;}
html body .au-btn.ghost:hover{background:rgba(255,255,255,.14);}
html body .au-btn:focus-visible{outline:3px solid #fff;outline-offset:3px;}
html body .au-links{display:flex;justify-content:center;}
html body .au-link,html body a.au-link{color:#E6EEFC;font-size:13px;text-decoration:underline;text-underline-offset:3px;}
html body .au-link:hover{color:#fff;}
html body .au-err{background:var(--cc-danger-bg);color:var(--cc-danger-title);border:1px solid var(--cc-danger-border);border-radius:14px;padding:10px 16px;font-size:13px;display:flex;gap:8px;align-items:flex-start;}
html body .au-ok{background:var(--cc-tint);color:var(--cc-text);border-radius:14px;padding:10px 16px;font-size:13px;}
html body .au-demo{font-size:13px;color:#E6EEFC;margin-top:16px;text-align:center;}
html body .au-demo b{color:#fff;}
html body .au-credit{font-size:12px;color:var(--cc-muted);text-align:center;max-width:900px;line-height:1.5;}
html body .au-scroll{max-height:calc(100vh - 150px);overflow-y:auto;}
@media (max-width:860px){
  html body .au-card{grid-template-columns:1fr;}
  html body .au-left{padding:20px 16px 8px;}
  html body .au-ill{max-width:300px;}
  html body .au-brand{font-size:32px;}
  html body .au-right{padding:30px 24px;}
  html body .au-title{font-size:40px;}
}
"""


def au_input(**kw) -> rx.Component:
    """Pill-shaped white input; pass icon=... for the leading icon, plus normal rx.input props."""
    icon = kw.pop("icon", None)
    kids = [rx.input.slot(rx.icon(icon, size=16))] if icon else []
    return rx.input(*kids, class_name="au-input", size="3", width="100%", variant="surface", **kw)


def au_check(label: str, checked, on_toggle) -> rx.Component:
    """White native checkbox + label (readable on the blue panel)."""
    return rx.el.label(rx.el.input(type="checkbox", checked=checked, on_change=on_toggle), rx.el.span(label), class_name="au-chk")


def au_error(msg) -> rx.Component:
    return rx.cond(msg != "", rx.box(rx.icon("triangle-alert", size=16, flex_shrink="0"), rx.text(msg), class_name="au-err", role="alert"))


def au_meter(password) -> rx.Component:
    """Three-bar password strength (length based): <8 weak, 8-11 fair, 12+ strong."""
    n = password.length()
    return rx.box(
        rx.text("Password strength"),
        rx.box(rx.box(class_name=rx.cond(n > 0, "bar on", "bar")),
               rx.box(class_name=rx.cond(n >= 8, "bar on", "bar")),
               rx.box(class_name=rx.cond(n >= 12, "bar on", "bar")), class_name="bars"),
        class_name="au-meter")


def auth_shell(title: str, subtitle: str, *form_children: rx.Component, tagline: str = "Secure access for clinic staff - patients, appointments and billing in one place.",
               scroll: bool = False) -> rx.Component:
    """Full page: illustration card + blue form panel + the required credit line underneath."""
    left = rx.box(
        rx.box(rx.icon("cross", size=40, stroke_width=3.5), rx.text("CardiCue"), class_name="au-brand"),
        _illustration(),
        rx.text(tagline, class_name="au-tag"),
        class_name="au-left")
    right = rx.box(rx.heading(title, class_name="au-title", as_="h1"), rx.text(subtitle, class_name="au-sub"), *form_children,
                   class_name="au-right au-scroll" if scroll else "au-right")
    return rx.box(rx.el.style(AUTH_CSS), rx.box(left, right, class_name="au-card"), rx.text(CREDIT, class_name="au-credit"),
                  class_name="au-wrap")
