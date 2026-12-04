# Copyright (c) 2026 Frances Angelica V. Tomales. All rights reserved.
# This source code is for educational/portfolio use only.
# Commercial use is strictly prohibited without written permission.
"""Verify the tamper-evident audit chain:  python -m scripts.verify_audit [--clinic CODE] [--anchor]
Exit code 1 if any chain is broken. --anchor also prints each clinic's latest hash: keep it off-server (e.g. with the backups) so that
deleting the newest rows can be detected later. Run it from cron / CI after restores."""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--clinic"); ap.add_argument("--anchor", action="store_true")
    a = ap.parse_args()
    import reflex as rx
    from sqlmodel import select
    from clinic_app import audit_integrity as ai
    from clinic_app.models import Clinic
    with rx.session() as s:
        codes = [a.clinic] if a.clinic else [c.code for c in s.exec(select(Clinic)).all()]
        bad = 0
        for c in codes:
            r = ai.verify_chain(s.connection(), c)
            bad += not r["ok"]
            print(f"{c:20s} {'OK ' if r['ok'] else 'BROKEN'} checked={r['checked']}" + ("" if r["ok"] else f" at id={r['broken_at']}: {r['reason']}")
                  + (f"  head={r['head']}" if a.anchor else ""))
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
