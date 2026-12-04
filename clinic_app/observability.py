# Copyright (c) 2026 Frances Angelica V. Tomales. All rights reserved.
# This source code is for educational/portfolio use only.
# Commercial use is strictly prohibited without written permission.
"""Structured logging, error tracking (Sentry, optional) and request correlation - with PHI kept out of logs and reports.

Env: LOG_LEVEL (INFO) | LOG_FORMAT=json|text (json) | SENTRY_DSN (enables error tracking) | SENTRY_ENV | SENTRY_TRACES (0.0) | APP_RELEASE
Rules: never log request bodies, form values, patient names or tokens. Log codes (P001, A014) and the clinic id only.
"""
import contextvars
import json
import logging
import os
import re
import sys
import uuid
from datetime import datetime, timezone

from .tenancy import current_clinic

request_id: contextvars.ContextVar[str] = contextvars.ContextVar("request_id", default="-")

# Last line of defence: scrub things that look like PHI/secrets if they slip into a message.
_SCRUBBERS = [
    (re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+"), "[email]"),
    (re.compile(r"\b(?:\+?63|0)9\d{9}\b"), "[phone]"),
    (re.compile(r"(?i)\b(bearer|token|password|passwd|secret|authorization)(\s*[=:]\s*|\s+)\S+"), r"\1=[redacted]"),
]


def scrub(text: str) -> str:
    for rx_, rep in _SCRUBBERS:
        text = rx_.sub(rep, text)
    return text


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        d = {"ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds"), "level": record.levelname, "logger": record.name,
             "msg": scrub(record.getMessage()), "clinic": current_clinic() or "-", "req": request_id.get()}
        if record.exc_info:
            d["exc"] = scrub(self.formatException(record.exc_info))
        extra = getattr(record, "ctx", None)
        if isinstance(extra, dict):
            d.update({k: v for k, v in extra.items() if k not in d})
        return json.dumps(d, ensure_ascii=False)


class TextFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        record.msg = scrub(str(record.getMessage())); record.args = ()
        return super().format(record)


_configured = False


def setup_logging() -> None:
    global _configured
    if _configured:
        return
    _configured = True
    h = logging.StreamHandler(sys.stdout)
    if os.environ.get("LOG_FORMAT", "json").lower() == "json":
        h.setFormatter(JsonFormatter())
    else:
        h.setFormatter(TextFormatter("%(asctime)s %(levelname)s %(name)s [%(req)s] %(message)s"))
        h.addFilter(lambda r: setattr(r, "req", request_id.get()) or True)
    root = logging.getLogger()
    root.handlers = [h]
    root.setLevel(os.environ.get("LOG_LEVEL", "INFO").upper())
    for noisy in ("sqlalchemy.engine", "httpx", "urllib3"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def _before_send(event, hint):
    """Strip anything that could carry PHI before it leaves the server."""
    req = event.get("request") or {}
    for k in ("data", "cookies", "query_string", "headers", "env"):
        req.pop(k, None)
    event["request"] = req
    event.pop("user", None)
    for bc in (event.get("breadcrumbs") or {}).get("values", []):
        bc["message"] = scrub(str(bc.get("message", "")))
        bc.pop("data", None)
    for ex in (event.get("exception") or {}).get("values", []):
        ex["value"] = scrub(str(ex.get("value", "")))
        for fr in (ex.get("stacktrace") or {}).get("frames", []):
            fr.pop("vars", None)  # local variables hold patient data
    if "message" in event:
        event["message"] = scrub(str(event["message"]))
    event.setdefault("tags", {})["clinic"] = current_clinic() or "-"
    return event


_sentry_on = False


def init_sentry() -> bool:
    global _sentry_on
    dsn = os.environ.get("SENTRY_DSN")
    if not dsn or _sentry_on:
        return _sentry_on
    try:
        import sentry_sdk
        sentry_sdk.init(dsn=dsn, environment=os.environ.get("SENTRY_ENV", "production"), release=os.environ.get("APP_RELEASE"),
                        send_default_pii=False, include_local_variables=False, attach_stacktrace=True, max_request_body_size="never",
                        traces_sample_rate=float(os.environ.get("SENTRY_TRACES", "0")), before_send=_before_send)
        _sentry_on = True
        logging.getLogger(__name__).info("error tracking enabled")
    except Exception:
        logging.getLogger(__name__).warning("Sentry could not be initialised; continuing without it", exc_info=True)
    return _sentry_on


def capture(exc: BaseException | None = None) -> None:
    """Report an exception (or the one being handled) to Sentry if enabled; always safe to call."""
    if not _sentry_on:
        return
    try:
        import sentry_sdk
        sentry_sdk.capture_exception(exc) if exc else sentry_sdk.capture_exception()
    except Exception:
        pass


def new_request_id() -> str:
    rid = uuid.uuid4().hex[:12]
    request_id.set(rid)
    return rid
