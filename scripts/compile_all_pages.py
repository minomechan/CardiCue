# Copyright (c) 2026 Frances Angelica V. Tomales. All rights reserved.
# This source code is for educational/portfolio use only.
# Commercial use is strictly prohibited without written permission.
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import sys, traceback
import clinic_app.clinic_app as m
from reflex.compiler import compiler
app = m.app
pages = getattr(app, "_unevaluated_pages", {})
print("registered pages:", len(pages))
bad = 0
for route, up in pages.items():
    try:
        comp = compiler.into_component(up.component) if hasattr(up, "component") else None
        if comp is None: raise RuntimeError("no component")
    except Exception as e:
        bad += 1
        print("FAIL", route, type(e).__name__, str(e)[:200])
print("failed:", bad)
