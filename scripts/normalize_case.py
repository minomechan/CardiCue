# Copyright (c) 2026 Frances Angelica V. Tomales. All rights reserved.
# This source code is for educational/portfolio use only.
# Commercial use is strictly prohibited without written permission.
"""One-time clean-up of names / addresses saved BEFORE automatic Title Case existed.
  python -m scripts.normalize_case            # dry run: lists what would change, writes nothing
  python -m scripts.normalize_case --apply    # does it (back up clinic.db first; one audit line per clinic)
New and edited records are normalised automatically by the app; this only fixes old rows. Words that are already mixed case (McDonald)
are left alone; search and balances are unaffected (they key on codes, not names)."""
import argparse
import os
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# table -> [(column, mode)]
TARGETS = {
    "patient": [("first_name", "name"), ("middle_name", "name"), ("last_name", "name"), ("address", "address")],
    "physician": [("first_name", "name"), ("middle_name", "name"), ("last_name", "name")],
    "pharmacy": [("contact_person", "name"), ("address", "address")],
    "supplier": [("contact_person", "name"), ("address", "address")],
    "user": [("full_name", "name")],
}


def run(engine, apply: bool = False) -> list[tuple[str, str, str, str, str]]:
    """-> [(table, row id, column, old, new)] for every value that Title Case would change (applied when `apply`)."""
    from sqlalchemy import inspect, text

    from clinic_app.utils import smart_title
    changes = []
    with engine.begin() as conn:
        insp = inspect(conn)  # on the transaction's own connection (a second connection would roll it back on pooled in-memory SQLite)
        for table, cols in TARGETS.items():
            if not insp.has_table(table):
                continue
            have = {c["name"] for c in insp.get_columns(table)}
            for col, mode in cols:
                if col not in have:
                    continue
                for rid, val in conn.execute(text(f'SELECT id, "{col}" FROM "{table}" WHERE "{col}" IS NOT NULL AND "{col}" != \'\'')).all():
                    new = smart_title(val, mode)
                    if new != val:
                        changes.append((table, str(rid), col, val, new))
                        if apply:
                            conn.execute(text(f'UPDATE "{table}" SET "{col}" = :v WHERE id = :i'), {"v": new, "i": rid})
    return changes


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="write the changes (default: dry run)")
    a = ap.parse_args()
    from reflex.model import get_engine
    from clinic_app.seed import init_db
    init_db()
    changes = run(get_engine(), a.apply)
    for t, i, c, old, new in changes:
        print(f"{t}#{i}.{c}: {old!r} -> {new!r}")
    print(f"{len(changes)} value(s) {'changed' if a.apply else 'would change (dry run; add --apply)'}.")
    if a.apply and changes:
        import reflex as rx
        from sqlalchemy import text
        from clinic_app.models import AuditLog
        from clinic_app.tenancy import use_clinic
        with rx.session() as s:
            clinics = [r[0] for r in s.connection().execute(text("SELECT code FROM clinic")).all()]
            for cid in clinics:
                with use_clinic(cid):
                    s.add(AuditLog(timestamp=datetime.now(timezone.utc), username="system", action="UPDATE", entity="System",
                                   detail=f"Names / addresses re-formatted to Title Case (scripts.normalize_case, {len(changes)} value(s) in all clinics)"))
            s.commit()


if __name__ == "__main__":
    main()
