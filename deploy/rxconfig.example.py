"""Copy over rxconfig.py (keep your existing app_name/plugins). Reads the database from DATABASE_URL, e.g.
postgresql+psycopg://clinic:***@db:5432/clinicdb  - falls back to local SQLite for development."""
import os

import reflex as rx

config = rx.Config(
    app_name="clinic_app",
    db_url=os.environ.get("DATABASE_URL", "sqlite:///reflex.db"),
)
