import os
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from scripts import backup as bk


def test_sqlite_backup_encrypt_restore_roundtrip(tmp_path, monkeypatch):
    db = tmp_path / "live.db"
    con = sqlite3.connect(db); con.execute("create table t(x)"); con.execute("insert into t values (42)"); con.commit(); con.close()
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db}")
    monkeypatch.setenv("BACKUP_DIR", str(tmp_path / "b"))
    monkeypatch.setenv("BACKUP_KEY", "correct horse battery")
    out = bk.run_once()
    assert out.suffix == ".enc" and not list((tmp_path / "b").glob("*.sqlite"))   # plaintext copy removed
    assert b"SQLite format" not in out.read_bytes()
    plain = bk.decrypt_file(out, "correct horse battery", tmp_path / "plain.sqlite")
    assert sqlite3.connect(plain).execute("select x from t").fetchone()[0] == 42
    with pytest.raises(Exception):
        bk.decrypt_file(out, "wrong passphrase", tmp_path / "x.sqlite")


def test_retention_keeps_recent_and_weekly(tmp_path):
    start = datetime(2026, 1, 1)
    for i in range(40):
        (tmp_path / f"clinic-{(start + timedelta(days=i)).strftime('%Y%m%d')}T020000Z.sqlite").write_text("x")
    gone = bk.retention(tmp_path, keep_daily=7, keep_weekly=3)
    left = {p.name for p in tmp_path.iterdir()}
    assert len(left) < 40 and len(gone) == 40 - len(left)
    assert "clinic-20260209T020000Z.sqlite" in left          # newest
    assert not (tmp_path / "clinic-20260102T020000Z.sqlite").exists()  # old non-Sunday pruned
