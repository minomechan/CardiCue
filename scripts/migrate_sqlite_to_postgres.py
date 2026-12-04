# Copyright (c) 2026 Frances Angelica V. Tomales. All rights reserved.
# This source code is for educational/portfolio use only.
# Commercial use is strictly prohibited without written permission.
"""One-off: copy an existing SQLite database into PostgreSQL (all rows become clinic 'default').

  python -m scripts.migrate_sqlite_to_postgres --sqlite reflex.db --postgres postgresql+psycopg://user:pw@host/db

Safe to re-run only against an EMPTY target. Row counts are compared at the end."""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sqlite", required=True)
    ap.add_argument("--postgres", required=True)
    a = ap.parse_args()
    from sqlalchemy import create_engine, func, select, text
    from sqlmodel import SQLModel
    from clinic_app import models  # noqa: F401  (register tables)
    from clinic_app.seed import upgrade_schema
    from clinic_app.tenancy import DEFAULT_CLINIC

    src = create_engine(f"sqlite:///{a.sqlite}")
    dst = create_engine(a.postgres)
    upgrade_schema(src)  # make sure the old file has clinic_id and the default-clinic backfill
    SQLModel.metadata.create_all(dst)
    with dst.begin() as d, src.connect() as s:
        if d.execute(select(func.count()).select_from(models.Clinic.__table__)).scalar():
            sys.exit("Target already has data; refusing to copy into a non-empty database.")
        d.execute(models.Clinic.__table__.insert().values(code=DEFAULT_CLINIC, name="Default Clinic", status="Active"))
        for table in SQLModel.metadata.sorted_tables:
            if table.name == "clinic":
                continue
            cols = {c.name for c in table.columns}
            rows = [{k: v for k, v in r._mapping.items() if k in cols} for r in s.execute(select(table)).all()]
            for r in rows:
                if "clinic_id" in r and not r["clinic_id"]:
                    r["clinic_id"] = DEFAULT_CLINIC
            if rows:
                d.execute(table.insert(), rows)
            if "id" in cols:  # keep serial sequences ahead of the copied ids
                d.execute(text(f"SELECT setval(pg_get_serial_sequence('\"{table.name}\"', 'id'), "
                               f"COALESCE((SELECT MAX(id) FROM \"{table.name}\"), 0) + 1, false)"))
            n = d.execute(select(func.count()).select_from(table)).scalar()
            print(f"{table.name:20s} source={len(rows):5d} target={n:5d}{'' if n == len(rows) else '   <-- MISMATCH'}")


if __name__ == "__main__":
    main()
