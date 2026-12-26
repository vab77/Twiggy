"""SQLite schema and transactional catalogue import."""
from __future__ import annotations

import json
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CATALOGUE_SIZE = (120, 3000)
SCHEMA = """
CREATE TABLE IF NOT EXISTS restaurants(
 id TEXT PRIMARY KEY, name TEXT NOT NULL, city TEXT NOT NULL, cuisine TEXT NOT NULL,
 lat REAL NOT NULL, lng REAL NOT NULL, rating REAL NOT NULL, open_hours TEXT NOT NULL,
 is_open INTEGER NOT NULL, price_band INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS restaurants_city ON restaurants(city);
CREATE TABLE IF NOT EXISTS dishes(
 id TEXT PRIMARY KEY, restaurant_id TEXT NOT NULL REFERENCES restaurants(id),
 name TEXT NOT NULL, veg_type TEXT NOT NULL, jain_friendly INTEGER NOT NULL,
 spice_level INTEGER NOT NULL, allergens TEXT NOT NULL, price INTEGER NOT NULL CHECK(price>=0),
 prep_minutes INTEGER NOT NULL, rating REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS dishes_restaurant ON dishes(restaurant_id);
CREATE TABLE IF NOT EXISTS users(
 id TEXT PRIMARY KEY, email TEXT UNIQUE, password_hash TEXT, profile TEXT NOT NULL,
 cart_revision INTEGER NOT NULL DEFAULT 0, constraints_json TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS eval_accounts(
 user_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS sessions(
 digest TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
 expires_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS sessions_expiry ON sessions(expires_at);
CREATE INDEX IF NOT EXISTS sessions_user ON sessions(user_id, expires_at);
CREATE TABLE IF NOT EXISTS guest_expiry(
 user_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE, expires_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS guest_expiry_time ON guest_expiry(expires_at);
CREATE TABLE IF NOT EXISTS cart_items(
 user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
 dish_id TEXT NOT NULL REFERENCES dishes(id), quantity INTEGER NOT NULL CHECK(quantity BETWEEN 1 AND 99),
 PRIMARY KEY(user_id,dish_id)
);
CREATE TABLE IF NOT EXISTS previews(
 user_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE, digest TEXT NOT NULL,
 revision INTEGER NOT NULL, snapshot TEXT NOT NULL, expires_at INTEGER NOT NULL,
 first_confirmed INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS order_groups(
 id TEXT PRIMARY KEY, owner_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
 invite_digest TEXT NOT NULL UNIQUE, created_at INTEGER NOT NULL, revision INTEGER NOT NULL DEFAULT 0,
 constraints_json TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS group_members(
 group_id TEXT NOT NULL REFERENCES order_groups(id) ON DELETE CASCADE,
 user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE, joined_at INTEGER NOT NULL,
 PRIMARY KEY(group_id,user_id)
);
CREATE TABLE IF NOT EXISTS group_cart_items(
 group_id TEXT NOT NULL REFERENCES order_groups(id) ON DELETE CASCADE,
 dish_id TEXT NOT NULL REFERENCES dishes(id), added_by TEXT NOT NULL REFERENCES users(id),
 quantity INTEGER NOT NULL CHECK(quantity BETWEEN 1 AND 99), PRIMARY KEY(group_id,dish_id)
);
CREATE INDEX IF NOT EXISTS group_cart_contributor ON group_cart_items(added_by);
CREATE TABLE IF NOT EXISTS group_previews(
 group_id TEXT PRIMARY KEY REFERENCES order_groups(id) ON DELETE CASCADE, digest TEXT NOT NULL,
 revision INTEGER NOT NULL, snapshot TEXT NOT NULL, expires_at INTEGER NOT NULL,
 first_confirmed INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS orders(
 id TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id),
 created_at INTEGER NOT NULL, cancelled_at INTEGER, snapshot TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS orders_user_time ON orders(user_id,created_at DESC);
"""


def connect():
    path = Path(os.environ.get("TWIGGY_DB", ROOT / "data" / "twiggy.sqlite3"))
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=10, isolation_level=None)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    return db


@contextmanager
def transaction(write=False):
    db = connect()
    try:
        db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        yield db
        db.commit()
    except BaseException:
        db.rollback()
        raise
    finally:
        db.close()


def catalogue_ready(db):
    row = db.execute("SELECT (SELECT COUNT(*) FROM restaurants), (SELECT COUNT(*) FROM dishes)").fetchone()
    return tuple(row) == CATALOGUE_SIZE


def initialize():
    db = connect()
    try:
        db.execute("PRAGMA journal_mode=WAL")
        db.executescript("BEGIN IMMEDIATE;\n" + SCHEMA)
        if not db.execute("SELECT 1 FROM restaurants LIMIT 1").fetchone():
            path = ROOT / "twiggy_genie_v1"
            restaurants = json.loads((path / "restaurants.json").read_text())
            dishes = json.loads((path / "dishes.json").read_text())
            # Free-text descriptions are untrusted and unnecessary for ordering.
            db.executemany("""INSERT INTO restaurants VALUES
                (:id,:name,:city,:cuisine,:lat,:lng,:rating,:open_hours,:is_open,:price_band)""", restaurants)
            db.executemany("""INSERT INTO dishes VALUES (:id,:restaurant_id,:name,:veg_type,
                :jain_friendly,:spice_level,:allergens,:price,:prep_minutes,:rating)""",
                ({**d, "allergens": json.dumps(d["allergens"])} for d in dishes))
        if db.execute("PRAGMA user_version").fetchone()[0] < 1:
            # Backfill disposable profiles created before expiry indexing.
            db.execute("""INSERT OR IGNORE INTO guest_expiry
                SELECT u.id, COALESCE(MAX(s.expires_at),0) FROM users u
                LEFT JOIN sessions s ON s.user_id=u.id WHERE u.email IS NULL GROUP BY u.id""")
            db.execute("PRAGMA user_version=1")
        db.commit()
    finally:
        db.close()
