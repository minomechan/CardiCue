# Copyright (c) 2026 Frances Angelica V. Tomales. All rights reserved.
# This source code is for educational/portfolio use only.
# Commercial use is strictly prohibited without written permission.
"""Onboard a new clinic (tenant): python -m scripts.create_clinic --code northside --name "Northside Clinic" --admin ns_admin
The admin password is read from the CLINIC_ADMIN_PASSWORD env var or prompted (never passed on the command line)."""
import argparse
import getpass
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--code", required=True, help="clinic id / slug, e.g. northside")
    ap.add_argument("--name", required=True)
    ap.add_argument("--admin", required=True, help="admin username (unique across all clinics)")
    ap.add_argument("--admin-name", default="Clinic Admin")
    a = ap.parse_args()
    pw = os.environ.get("CLINIC_ADMIN_PASSWORD") or getpass.getpass("Admin password: ")
    from clinic_app.utils import password_problem
    if password_problem(pw, a.admin):
        sys.exit(password_problem(pw, a.admin))
    import reflex as rx
    from clinic_app.seed import init_db, provision_clinic
    init_db()
    with rx.session() as s:
        provision_clinic(s, a.code, a.name, a.admin, pw, a.admin_name)
    print(f"Clinic '{a.code}' created. Sign in as {a.admin.lower()}.")


if __name__ == "__main__":
    main()
