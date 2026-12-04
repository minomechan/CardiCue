# Copyright (c) 2026 Frances Angelica V. Tomales. All rights reserved.
# This source code is for educational/portfolio use only.
# Commercial use is strictly prohibited without written permission.
"""Drag-to-dock layout for the dashboard (IDE style). The engine lives in dock.js; see the header comment there."""
import json
from pathlib import Path

DOCK_JS = (Path(__file__).with_name("dock.js")).read_text(encoding="utf-8")


def dock_init_script(sections: dict, default_tree: dict) -> str:
    """JS run when the dashboard mounts: defines CCDock (once) and docks the panels according to the saved layout."""
    cfg = json.dumps({"sections": sections, "def": default_tree})
    return DOCK_JS + f"\nCCDock.init('cc-dock', {cfg});"
