# Copyright (c) 2026 Frances Angelica V. Tomales. All rights reserved.
# This source code is for educational/portfolio use only.
# Commercial use is strictly prohibited without written permission.
"""Per-browser UI preferences (sort + filters per module) kept in localStorage - audit 2.3 / 2.4."""
import reflex as rx


class PrefsState(rx.State):
    prefs: str = rx.LocalStorage("{}", name="cc_prefs")
