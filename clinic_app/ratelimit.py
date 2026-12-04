# Copyright (c) 2026 Frances Angelica V. Tomales. All rights reserved.
# This source code is for educational/portfolio use only.
# Commercial use is strictly prohibited without written permission.
"""Sliding-window rate limiting (in-process). Used for the REST API (per IP and per token) and for sign-in attempts (per IP).

In-process means each server process keeps its own counters: right for a single container (the default deployment).
Behind several instances, ALSO enforce limits at the reverse proxy (deploy/nginx.conf has `limit_req` examples).
Env: API_RATE_LIMIT (requests per window per IP, 120) | API_TOKEN_RATE_LIMIT (per token, 300) | API_RATE_WINDOW (seconds, 60)
     TRUST_PROXY=1 -> use the first X-Forwarded-For address as the client IP (only behind YOUR proxy)."""
import os
import threading
import time
from collections import deque


class SlidingWindow:
    def __init__(self, limit: int, window: float):
        self.limit, self.window = limit, window
        self._hits: dict[str, deque] = {}
        self._lock = threading.Lock()
        self._last_prune = time.monotonic()

    def _trim(self, q: deque, now: float) -> None:
        while q and now - q[0] >= self.window:
            q.popleft()

    def _prune(self, now: float) -> None:
        if now - self._last_prune < self.window:
            return
        self._last_prune = now
        for k in [k for k, q in self._hits.items() if not q or now - q[-1] >= self.window]:
            del self._hits[k]

    def blocked(self, key: str) -> int:
        """Seconds until `key` may try again (0 = allowed). Does not count a hit."""
        now = time.monotonic()
        with self._lock:
            q = self._hits.get(key)
            if not q:
                return 0
            self._trim(q, now)
            return int(self.window - (now - q[0])) + 1 if len(q) >= self.limit else 0

    def add(self, key: str) -> None:
        now = time.monotonic()
        with self._lock:
            self._prune(now)
            self._hits.setdefault(key, deque()).append(now)

    def hit(self, key: str) -> int:
        """Count a request; returns 0 if allowed, else seconds to wait (the request is NOT counted when refused)."""
        wait = self.blocked(key)
        if not wait:
            self.add(key)
        return wait


def _int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


WINDOW = _int("API_RATE_WINDOW", 60)
api_ip = SlidingWindow(_int("API_RATE_LIMIT", 120), WINDOW)
api_token = SlidingWindow(_int("API_TOKEN_RATE_LIMIT", 300), WINDOW)
login_ip = SlidingWindow(_int("LOGIN_IP_FAIL_LIMIT", 20), 600)  # failed sign-ins per IP per 10 minutes


def client_ip(request) -> str:
    if os.environ.get("TRUST_PROXY") == "1":
        fwd = request.headers.get("x-forwarded-for", "")
        if fwd:
            return fwd.split(",")[0].strip()
    return request.client.host if request.client else "unknown"
