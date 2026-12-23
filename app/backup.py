"""Operator-only SQLite snapshot streaming for the single-volume deployment."""
import argparse
import os
import shutil
import sqlite3
import sys
import tempfile
from contextlib import closing
from pathlib import Path


def validate(db):
    if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
        raise ValueError("SQLite snapshot failed its integrity check.")
    if db.execute("PRAGMA foreign_key_check").fetchone():
        raise ValueError("Snapshot contains broken references.")
    if db.execute("SELECT COUNT(*) FROM restaurants").fetchone()[0] != 120:
        raise ValueError("This file does not contain the Twiggy v1 catalogue.")
    for table in ("users", "cart_items", "orders", "sessions"):
        db.execute(f"SELECT 1 FROM {table} LIMIT 0")


def snapshot(source, destination):
    with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as db:
        with closing(sqlite3.connect(destination)) as out:
            db.backup(out)
            validate(out)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["save", "restore"])
    action = parser.parse_args().action
    current = Path(os.environ["TWIGGY_DB"]).resolve()
    with tempfile.TemporaryDirectory() as directory:
        staging = Path(directory) / "snapshot.sqlite3"
        if action == "save":
            snapshot(current, staging)
            with staging.open("rb") as f:
                shutil.copyfileobj(f, sys.stdout.buffer)
        else:
            with staging.open("wb") as f:
                shutil.copyfileobj(sys.stdin.buffer, f)
            with closing(sqlite3.connect(staging)) as db:
                validate(db)
            snapshot(staging, current)


if __name__ == "__main__":
    main()
