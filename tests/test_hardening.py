import time

import pytest
from fastapi.testclient import TestClient

from clinic_app import ratelimit
from clinic_app.utils import password_problem


def test_sliding_window_blocks_then_recovers():
    w = ratelimit.SlidingWindow(3, 0.3)
    assert [w.hit("k") for _ in range(3)] == [0, 0, 0]
    assert w.hit("k") > 0                     # 4th refused, and not counted
    assert w.hit("other") == 0                # keys are independent
    time.sleep(0.35)
    assert w.hit("k") == 0                    # window slid


@pytest.mark.parametrize("pw,ok", [("short1", False), ("password123", False), ("aaaaaaaaaaaa", False), ("onlyletters!!", False),
                                   ("1234567890123", False), ("abc1234", False), ("abc12345", True), ("correct horse 42", True), ("Tr0ub4dor&3xyz", True)])
def test_password_policy(pw, ok):
    assert (password_problem(pw) == "") is ok


def test_password_cannot_contain_username():
    assert password_problem("maria2026secure", "maria")


def test_api_rate_limit_and_security_headers(monkeypatch):
    from clinic_app.api import create_api_app
    monkeypatch.setattr(ratelimit, "api_ip", ratelimit.SlidingWindow(3, 60))
    c = TestClient(create_api_app())
    codes = [c.get("/api/v1/patients").status_code for _ in range(5)]
    assert codes[:3] != [429] * 3 and codes[3:] == [429, 429]
    r = c.get("/api/v1/patients")
    assert r.status_code == 429 and int(r.headers["Retry-After"]) >= 1
    ok = c.get("/health")                                    # probes are never throttled
    assert ok.status_code == 200 and ok.headers["X-Content-Type-Options"] == "nosniff"
    assert ok.headers["X-Frame-Options"] == "SAMEORIGIN"


def test_phi_endpoints_are_not_cacheable(monkeypatch):
    from clinic_app.api import create_api_app
    monkeypatch.setattr(ratelimit, "api_ip", ratelimit.SlidingWindow(100, 60))
    r = TestClient(create_api_app()).get("/api/v1/patients")
    assert r.headers.get("Cache-Control") == "no-store"


def test_web_ui_files_are_never_rate_limited(monkeypatch):
    """Single-port mode serves JS/icons/pages through the same app: they must not get 429 (that made the whole UI crawl)."""
    from clinic_app.api import create_api_app
    monkeypatch.setattr(ratelimit, "api_ip", ratelimit.SlidingWindow(2, 60))
    c = TestClient(create_api_app())
    codes = {c.get(f"/assets/icon-{i}.js").status_code for i in range(30)}
    assert 429 not in codes
