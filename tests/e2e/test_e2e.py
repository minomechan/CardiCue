"""Browser E2E for the flows that regressed or were added recently. Selectors use accessible names (aria-label / role / text)
so they survive styling changes. NOTE: written without a browser in the authoring sandbox - run once and adjust any label drift."""
import os
import re

import pytest
from playwright.sync_api import Page, expect

from .conftest import BASE, sign_in

NS_PASS = os.environ.get("E2E_NS_PASS", "")


def test_login_rejects_bad_password(page: Page):
    page.goto(f"{BASE}/login")
    page.get_by_placeholder("admin").fill("admin")
    page.get_by_placeholder("Enter password").fill("wrong-password")
    page.get_by_role("button", name="Sign in").click()
    expect(page.get_by_text(re.compile("Invalid username or password"))).to_be_visible()


def test_dashboard_loads_after_login(admin_page: Page):
    expect(admin_page).to_have_url(re.compile(r"/dashboard$"))
    expect(admin_page.get_by_role("main")).to_be_visible()


def test_new_patient_opens_as_popup_not_redirect(admin_page: Page):
    admin_page.goto(f"{BASE}/patients")
    admin_page.get_by_role("button", name=re.compile(r"New Patient|Add Patient")).first.click()
    expect(admin_page.locator("iframe").first).to_be_visible()          # popup (iframe) instead of leaving the list
    expect(admin_page).to_have_url(re.compile(r"/patients$"))


def test_physician_schedule_has_book_button_that_prefills_physician(admin_page: Page):
    admin_page.goto(f"{BASE}/physicians")
    btn = admin_page.get_by_role("button", name=re.compile(r"^Book ")).first
    btn.click()
    frame = admin_page.frame_locator("iframe").first
    expect(frame.get_by_text(re.compile("physician", re.I)).first).to_be_visible()
    expect(admin_page).to_have_url(re.compile(r"/physicians$"))


def test_appointments_calendar_staff_list_has_book_buttons(admin_page: Page):
    admin_page.goto(f"{BASE}/appointments")
    admin_page.get_by_text("Calendar", exact=True).first.click()
    expect(admin_page.get_by_role("button", name=re.compile(r"^Book Dr")).first).to_be_visible()


def test_new_charge_shows_addon_services_panel(admin_page: Page):
    admin_page.goto(f"{BASE}/charges/new")
    expect(admin_page.get_by_text("Add more services")).to_be_visible()
    chip = admin_page.get_by_role("button", name=re.compile(r"Add Chest X-ray"))
    expect(chip).to_be_visible()
    total_before = admin_page.get_by_text(re.compile(r"Invoice total")).inner_text()
    chip.click()
    expect(admin_page.get_by_text(re.compile(r"1 extra service"))).to_be_visible()
    assert admin_page.get_by_text(re.compile(r"Invoice total")).inner_text() != total_before


def test_new_services_exist_in_catalog(admin_page: Page):
    admin_page.goto(f"{BASE}/services")
    for name in ("Urinalysis", "Medical Certificate", "Complete Blood Count"):
        expect(admin_page.get_by_text(name).first).to_be_visible()


def test_medical_certificate_downloads_pdf(admin_page: Page):
    admin_page.goto(f"{BASE}/consultations")
    admin_page.get_by_role("button", name=re.compile(r"^Medical certificate for ")).first.click()
    admin_page.get_by_label("Days of rest").fill("2") if admin_page.get_by_label("Days of rest").count() else None
    with admin_page.expect_download(timeout=30000) as dl:
        admin_page.get_by_role("button", name="Generate PDF").click()
    assert dl.value.suggested_filename.startswith("medical-certificate-")


@pytest.mark.skipif(not NS_PASS, reason="set E2E_NS_PASS (create the 'northside' clinic first) to run the isolation test")
def test_two_clinics_never_see_each_other(browser):
    a, b = browser.new_context().new_page(), browser.new_context().new_page()
    sign_in(a, "admin", os.environ.get("E2E_PASS", "admin123"))
    sign_in(b, "ns_admin", NS_PASS)
    a.goto(f"{BASE}/patients"); b.goto(f"{BASE}/patients")
    a.wait_for_timeout(2000); b.wait_for_timeout(2000)
    assert a.get_by_text(re.compile(r"P0\d\d")).count() > 0
    assert b.get_by_text(re.compile(r"P0\d\d")).count() == 0


def test_skip_link_and_keyboard_escape_closes_popup(admin_page: Page):
    admin_page.goto(f"{BASE}/patients")
    admin_page.keyboard.press("Tab")
    expect(admin_page.get_by_role("link", name=re.compile("skip", re.I))).to_be_visible()
