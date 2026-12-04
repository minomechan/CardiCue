import json
import logging

from clinic_app import observability as ob
from clinic_app.tenancy import use_clinic


def test_scrub_masks_pii_and_secrets():
    s = ob.scrub("mail ana@example.com call 09171234567 password=hunter2 Bearer abc123")
    assert "ana@example.com" not in s and "09171234567" not in s and "hunter2" not in s and "abc123" not in s


def test_json_log_has_clinic_and_request_id():
    rec = logging.LogRecord("t", logging.INFO, "f", 1, "saved P001 for ana@x.io", (), None)
    ob.request_id.set("req123")
    with use_clinic("northside"):
        d = json.loads(ob.JsonFormatter().format(rec))
    assert d["clinic"] == "northside" and d["req"] == "req123" and "ana@x.io" not in d["msg"]


def test_sentry_before_send_strips_phi():
    ev = {"request": {"data": {"name": "Ana"}, "cookies": {"a": 1}, "url": "/x"}, "user": {"ip": "1.2.3.4"},
          "exception": {"values": [{"value": "bad for ana@x.io", "stacktrace": {"frames": [{"vars": {"patient": "Ana"}}]}}]}}
    out = ob._before_send(ev, {})
    assert "data" not in out["request"] and "user" not in out and "vars" not in out["exception"]["values"][0]["stacktrace"]["frames"][0]
    assert "ana@x.io" not in out["exception"]["values"][0]["value"]
