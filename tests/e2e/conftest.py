"""Playwright E2E fixtures.

Run against an already-running app:   E2E_BASE_URL=http://localhost:3000 pytest tests/e2e
Or let the fixture start one (scratch SQLite DB):   pytest tests/e2e   (needs bun/node: `reflex run --env prod` is used)
Setup: pip install pytest-playwright && playwright install chromium
Second clinic for the isolation test: python -m scripts.create_clinic --code northside --name Northside --admin ns_admin  (password in E2E_NS_PASS)
"""
import os
import subprocess
import sys
import time
import urllib.request

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
BASE = os.environ.get("E2E_BASE_URL", "http://localhost:3000")
ADMIN = (os.environ.get("E2E_USER", "admin"), os.environ.get("E2E_PASS", "admin123"))


def _up(url: str) -> bool:
    try:
        urllib.request.urlopen(url, timeout=2)
        return True
    except Exception:
        return False


@pytest.fixture(scope="session", autouse=True)
def app_server():
    if _up(BASE):
        yield BASE
        return
    env = {**os.environ, "REFLEX_TELEMETRY_ENABLED": "false"}
    proc = subprocess.Popen([sys.executable, "-m", "reflex", "run", "--env", "prod"], cwd=ROOT, env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(180):
            if _up(BASE):
                break
            time.sleep(2)
        else:
            pytest.exit("app did not start within 6 minutes")
        yield BASE
    finally:
        proc.terminate()


def sign_in(page, user, password, base=BASE):
    page.goto(f"{base}/login")
    page.get_by_placeholder("admin").fill(user)
    page.get_by_placeholder("Enter password").fill(password)
    page.get_by_role("button", name="Sign in").click()
    page.wait_for_url("**/dashboard", timeout=20000)


@pytest.fixture()
def admin_page(page):
    sign_in(page, *ADMIN)
    return page
