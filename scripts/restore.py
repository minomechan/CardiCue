# Copyright (c) 2026 Frances Angelica V. Tomales. All rights reserved.
# This source code is for educational/portfolio use only.
# Commercial use is strictly prohibited without written permission.
"""Restore a backup made by scripts/backup.py.

  python -m scripts.restore backups/clinic-XXXX.pgdump.enc --target postgresql+psycopg://user:pw@host/db   (target should be EMPTY or a scratch DB)
  python -m scripts.restore backups/clinic-XXXX.sqlite --target sqlite:///restored.db
Passphrase from BACKUP_KEY. Add --clean to drop existing objects first (DESTRUCTIVE)."""
import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from scripts.backup import _pg_args, decrypt_file  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("backup"); ap.add_argument("--target", required=True); ap.add_argument("--clean", action="store_true")
    a = ap.parse_args()
    src = Path(a.backup)
    with tempfile.TemporaryDirectory() as tmp:
        if src.suffix == ".enc":
            key = os.environ.get("BACKUP_KEY") or sys.exit("BACKUP_KEY is required for an encrypted backup")
            src = decrypt_file(src, key, Path(tmp) / src.name[:-4])
        if a.target.startswith("sqlite"):
            dest = Path(a.target.split("sqlite:///", 1)[1])
            shutil.copyfile(src, dest)
            print(f"restored to {dest}")
            return
        args, dbname, pw = _pg_args(a.target)
        env = {**os.environ, **({"PGPASSWORD": pw} if pw else {})}
        cmd = ["pg_restore", *args, "-d", dbname, "--no-owner", *(["--clean", "--if-exists"] if a.clean else []), str(src)]
        r = subprocess.run(cmd, env=env, capture_output=True, text=True)
        if r.returncode != 0:
            sys.exit("pg_restore reported problems:\n" + r.stderr[-2000:])
        print("restore complete")


if __name__ == "__main__":
    main()
