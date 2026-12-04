# Copyright (c) 2026 Frances Angelica V. Tomales. All rights reserved.
# This source code is for educational/portfolio use only.
# Commercial use is strictly prohibited without written permission.
"""Automated backups for PostgreSQL (pg_dump) or SQLite, with encryption, retention, verification and optional S3 copy.

  python -m scripts.backup --once            one backup now
  python -m scripts.backup --loop            daily at BACKUP_HOUR (default 02) - used by the compose `backup` service
  python -m scripts.backup --list            show stored backups

Env: DATABASE_URL (default sqlite:///reflex.db) | BACKUP_DIR (./backups) | BACKUP_KEEP_DAILY (14) | BACKUP_KEEP_WEEKLY (8)
     BACKUP_KEY (passphrase -> AES-encrypted .enc files; STRONGLY recommended, dumps contain PHI)
     BACKUP_S3_BUCKET / BACKUP_S3_PREFIX (optional off-site copy via boto3)
Restore with scripts/restore.py. A backup you have never restored is not a backup: test a restore regularly."""
import argparse
import base64
import logging
import os
import shutil
import sqlite3
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import unquote, urlparse

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
log = logging.getLogger("backup")
MAGIC = b"CCBK1"  # header of encrypted backups: MAGIC + 16-byte salt + Fernet token


def db_url() -> str:
    return os.environ.get("DATABASE_URL") or "sqlite:///reflex.db"


def _fernet(passphrase: str, salt: bytes):
    from cryptography.fernet import Fernet
    from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
    key = Scrypt(salt=salt, length=32, n=2 ** 15, r=8, p=1).derive(passphrase.encode())
    return Fernet(base64.urlsafe_b64encode(key))


def encrypt_file(src: Path, passphrase: str) -> Path:
    salt = os.urandom(16)
    out = src.with_name(src.name + ".enc")
    out.write_bytes(MAGIC + salt + _fernet(passphrase, salt).encrypt(src.read_bytes()))
    src.unlink()
    return out


def decrypt_file(src: Path, passphrase: str, dest: Path) -> Path:
    raw = src.read_bytes()
    if not raw.startswith(MAGIC):
        raise ValueError("not an encrypted CardiCue backup")
    dest.write_bytes(_fernet(passphrase, raw[len(MAGIC):len(MAGIC) + 16]).decrypt(raw[len(MAGIC) + 16:]))
    return dest


def _pg_args(url: str) -> list[str]:
    u = urlparse(url.replace("+psycopg", "").replace("+psycopg2", ""))
    args = ["-h", u.hostname or "localhost", "-p", str(u.port or 5432), "-U", unquote(u.username or "postgres")]
    return args, (u.path or "/").lstrip("/"), unquote(u.password or "")


def dump(url: str, out_dir: Path) -> Path:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    if url.startswith("sqlite"):
        path = Path(urlparse(url).path.lstrip("/")) if url.startswith("sqlite:///") and not url.startswith("sqlite:////") else Path(url.split("sqlite:///", 1)[1])
        out = out_dir / f"clinic-{stamp}.sqlite"
        src, dst = sqlite3.connect(str(path)), sqlite3.connect(str(out))
        with dst:
            src.backup(dst)  # consistent online copy
        src.close(); dst.close()
        return out
    args, dbname, pw = _pg_args(url)
    out = out_dir / f"clinic-{stamp}.pgdump"
    env = {**os.environ, **({"PGPASSWORD": pw} if pw else {})}
    subprocess.run(["pg_dump", *args, "-Fc", "-f", str(out), dbname], check=True, env=env, capture_output=True)
    return out


def verify(path: Path, url: str) -> None:
    """Cheap structural check right after the dump (a full restore test is still your job)."""
    if path.suffix == ".sqlite":
        con = sqlite3.connect(str(path))
        ok = con.execute("PRAGMA integrity_check").fetchone()[0]
        con.close()
        if ok != "ok":
            raise RuntimeError(f"sqlite integrity_check failed: {ok}")
    else:
        r = subprocess.run(["pg_restore", "--list", str(path)], capture_output=True, text=True)
        if r.returncode != 0 or "TABLE" not in r.stdout:
            raise RuntimeError("pg_restore --list could not read the dump")


def retention(out_dir: Path, keep_daily: int, keep_weekly: int) -> list[Path]:
    """Keep the newest `keep_daily` backups plus the newest `keep_weekly` Sunday backups; delete the rest."""
    files = sorted((p for p in out_dir.glob("clinic-*") if p.is_file()), reverse=True)
    keep = set(files[:keep_daily])
    sundays = [p for p in files if datetime.strptime(p.name.split("-")[1][:8], "%Y%m%d").weekday() == 6]
    keep |= set(sundays[:keep_weekly])
    gone = [p for p in files if p not in keep]
    for p in gone:
        p.unlink()
    return gone


def upload_s3(path: Path) -> None:
    bucket = os.environ.get("BACKUP_S3_BUCKET")
    if not bucket:
        return
    import boto3
    key = f"{os.environ.get('BACKUP_S3_PREFIX', 'cardicue').strip('/')}/{path.name}"
    boto3.client("s3").upload_file(str(path), bucket, key, ExtraArgs={"ServerSideEncryption": "AES256"})
    log.info("uploaded to s3://%s/%s", bucket, key)


def run_once() -> Path:
    out_dir = Path(os.environ.get("BACKUP_DIR", "backups"))
    out_dir.mkdir(parents=True, exist_ok=True)
    url = db_url()
    path = dump(url, out_dir)
    verify(path, url)
    key = os.environ.get("BACKUP_KEY")
    if key:
        path = encrypt_file(path, key)
    else:
        log.warning("BACKUP_KEY not set: backup is NOT encrypted")
    os.chmod(path, 0o600)
    upload_s3(path)
    gone = retention(out_dir, int(os.environ.get("BACKUP_KEEP_DAILY", 14)), int(os.environ.get("BACKUP_KEEP_WEEKLY", 8)))
    log.info("backup ok: %s (%d KB), pruned %d old", path.name, path.stat().st_size // 1024, len(gone))
    return path


def loop() -> None:
    hour = int(os.environ.get("BACKUP_HOUR", 2))
    while True:
        now = datetime.now()
        nxt = now.replace(hour=hour, minute=0, second=0, microsecond=0)
        if nxt <= now:
            nxt += timedelta(days=1)
        time.sleep((nxt - now).total_seconds())
        try:
            run_once()
        except Exception:
            log.exception("BACKUP FAILED")
            try:
                from clinic_app.observability import capture
                capture()
            except Exception:
                pass


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--once", action="store_true"); g.add_argument("--loop", action="store_true"); g.add_argument("--list", action="store_true")
    a = ap.parse_args()
    if a.list:
        for p in sorted(Path(os.environ.get("BACKUP_DIR", "backups")).glob("clinic-*")):
            print(f"{p.name}  {p.stat().st_size // 1024} KB")
    elif a.once:
        run_once()
    else:
        loop()


if __name__ == "__main__":
    main()
