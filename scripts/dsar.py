# Copyright (c) 2026 Frances Angelica V. Tomales. All rights reserved.
# This source code is for educational/portfolio use only.
# Commercial use is strictly prohibited without written permission.
"""Data-subject requests.
  python -m scripts.dsar export    --clinic default --patient P001 --actor admin [--out p001.json]
  python -m scripts.dsar anonymize --clinic default --patient P001 --actor admin --reason "erasure request 2026-11-30" --yes
`anonymize` is IRREVERSIBLE (identifiers only; clinical/billing rows are kept de-identified - see clinic_app/privacy.py)."""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("action", choices=["export", "anonymize"])
    ap.add_argument("--clinic", required=True); ap.add_argument("--patient", required=True); ap.add_argument("--actor", required=True)
    ap.add_argument("--out"); ap.add_argument("--reason", default=""); ap.add_argument("--yes", action="store_true")
    a = ap.parse_args()
    import reflex as rx
    from clinic_app import privacy
    from clinic_app.seed import init_db
    from clinic_app.tenancy import use_clinic
    init_db()
    with use_clinic(a.clinic), rx.session() as s:
        if a.action == "export":
            data = privacy.export_json(s, a.patient, a.actor)
            if a.out:
                open(a.out, "w", encoding="utf-8").write(data)
                os.chmod(a.out, 0o600)
                print(f"written to {a.out} (contains PHI: send it only to the verified data subject)")
            else:
                print(data)
        else:
            if not a.yes:
                sys.exit("Refusing without --yes: this permanently removes the patient's identifiers.")
            privacy.anonymize_patient(s, a.patient, a.actor, a.reason)
            print(f"{a.patient} de-identified.")


if __name__ == "__main__":
    main()
