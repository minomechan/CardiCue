# Copyright (c) 2026 Frances Angelica V. Tomales. All rights reserved.
# This source code is for educational/portfolio use only.
# Commercial use is strictly prohibited without written permission.
import os

import reflex as rx

config = rx.Config(
    app_name="clinic_app",
    db_url=os.environ.get("DATABASE_URL", "sqlite:///clinic.db"),  # e.g. postgresql+psycopg://user:pass@host/db
    telemetry_enabled=False,
    show_built_with_reflex=False,  # no sticky "Built with Reflex" badge
    plugins=[rx.plugins.RadixThemesPlugin(theme=rx.theme(accent_color="blue", radius="medium", has_background=False))],
    disable_plugins=[rx.plugins.SitemapPlugin],
)
