"""Persistent accounts, expiring opaque bearer sessions, and validated profiles."""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import time

from .db import transaction
from .policy import GROUP_TTL, CommerceError, profile_fields

ROUNDS = 600_000
TOKEN_TTL = 24 * 3600


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def timestamp():
    return int(time.time())


def _prune_expired(db, now):
    # Each issuance pays for a bounded batch. Registered orders remain owned
    # by their account after sessions expire.
    db.execute("""DELETE FROM order_groups WHERE id IN (
        SELECT id FROM order_groups WHERE created_at<=? ORDER BY created_at LIMIT 32)""", (now - GROUP_TTL,))
    # A guest's contribution can outlive their bearer. Keep the contributor
    # profile available until the shared cart is checked out or expires.
    guests = db.execute("""SELECT e.user_id FROM guest_expiry e JOIN users u ON u.id=e.user_id
        WHERE e.expires_at<=? AND u.email IS NULL AND NOT EXISTS (
        SELECT 1 FROM sessions s WHERE s.user_id=u.id AND s.expires_at>?)
        AND NOT EXISTS (SELECT 1 FROM group_cart_items c WHERE c.added_by=u.id)
        ORDER BY e.expires_at LIMIT 32""", (now, now)).fetchall()
    db.executemany("DELETE FROM orders WHERE user_id=?", guests)
    db.executemany("DELETE FROM users WHERE id=? AND email IS NULL", guests)
    db.execute("""DELETE FROM sessions WHERE digest IN (
        SELECT digest FROM sessions WHERE expires_at<=? ORDER BY expires_at LIMIT 128)""", (now,))


def _session(db, uid):
    token = secrets.token_urlsafe(32)
    now = timestamp()
    _prune_expired(db, now)
    db.execute("INSERT INTO sessions VALUES (?,?,?)", (digest(token), uid, now + TOKEN_TTL))
    db.execute("""INSERT OR REPLACE INTO guest_expiry (user_id,expires_at)
        SELECT id,? FROM users WHERE id=? AND email IS NULL""", (now + TOKEN_TTL, uid))
    return token


def _create(profile, email=None, password_hash=None, *, evaluation=False):
    clean = profile_fields(profile)
    uid = secrets.token_urlsafe(16)
    with transaction(write=True) as db:
        if email and db.execute("SELECT 1 FROM users WHERE email=?", (email,)).fetchone():
            raise CommerceError("email_in_use", "This email is already registered.", 409)
        db.execute("INSERT INTO users (id,email,password_hash,profile) VALUES (?,?,?,?)",
                   (uid, email, password_hash, json.dumps(clean)))
        if evaluation:
            db.execute("INSERT INTO eval_accounts (user_id) VALUES (?)", (uid,))
        return _session(db, uid)


def create_eval_user(profile):
    return _create(profile, evaluation=True)


def create_guest_user(profile):
    return _create(profile)


def _email(value):
    if not isinstance(value, str) or len(value) > 254 or not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", value.strip()):
        raise CommerceError("invalid_email", "Enter a valid email address.")
    return value.strip().casefold()


def _hash(password, salt, rounds):
    return hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), rounds).hex()


def signup(email, password, profile, uid=None):
    name = _email(email)
    if not isinstance(password, str) or not 10 <= len(password) <= 256:
        raise CommerceError("invalid_password", "Use a password of 10–256 characters.")
    salt = secrets.token_hex(16)
    password_hash = f"{ROUNDS}:{salt}:{_hash(password, salt, ROUNDS)}"
    if uid is None:
        return _create(profile, name, password_hash)
    clean = profile_fields(profile)
    with transaction(write=True) as db:
        user = account(db, uid)
        if user["email"] is not None:
            raise CommerceError("account_exists", "This session already belongs to a registered account.", 409)
        if db.execute("SELECT 1 FROM users WHERE email=?", (name,)).fetchone():
            raise CommerceError("email_in_use", "This email is already registered.", 409)
        db.execute("UPDATE users SET email=?,password_hash=?,profile=? WHERE id=?",
                   (name, password_hash, json.dumps(clean), uid))
        if clean != json.loads(user["profile"]):
            _revalidate_personal_cart(db, uid)
        db.execute("DELETE FROM guest_expiry WHERE user_id=?", (uid,))
        db.execute("DELETE FROM eval_accounts WHERE user_id=?", (uid,))
        db.execute("DELETE FROM sessions WHERE user_id=?", (uid,))
        return _session(db, uid)


def login(email, password):
    with transaction() as db:
        row = db.execute("SELECT id,password_hash FROM users WHERE email=?", (_email(email),)).fetchone()
    if not isinstance(password, str) or len(password) > 256:
        raise CommerceError("invalid_credentials", "Email or password is incorrect.", 401)
    encoded = row["password_hash"] if row else f"{ROUNDS}:" + "00" * 16 + ":" + "00" * 32
    rounds, salt, expected = encoded.split(":")
    if not hmac.compare_digest(expected, _hash(password, salt, int(rounds))) or not row:
        raise CommerceError("invalid_credentials", "Email or password is incorrect.", 401)
    with transaction(write=True) as db:
        return _session(db, row["id"])


def authenticate(token):
    if isinstance(token, str) and 1 <= len(token) <= 1024:
        with transaction() as db:
            row = db.execute("SELECT user_id FROM sessions WHERE digest=? AND expires_at>?",
                             (digest(token), timestamp())).fetchone()
        if row:
            return row["user_id"]
    raise CommerceError("unauthorized", "Supply a valid, unexpired Twiggy bearer token.", 401)


def logout(token):
    with transaction(write=True) as db:
        db.execute("DELETE FROM sessions WHERE digest=?", (digest(token),))


def account(db, uid):
    row = db.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
    if not row:
        raise CommerceError("unauthorized", "User session is invalid.", 401)
    return row


def get_profile(uid):
    with transaction() as db:
        return json.loads(account(db, uid)["profile"])


def _revalidate_personal_cart(db, uid):
    from .commerce import cart_snapshot, clear_cart

    db.execute("UPDATE users SET cart_revision=cart_revision+1 WHERE id=?", (uid,))
    db.execute("DELETE FROM previews WHERE user_id=?", (uid,))
    try:
        cart_snapshot(db, uid)
    except CommerceError:
        clear_cart(db, uid)


def update_profile(uid, **fields):
    with transaction(write=True) as db:
        profile = json.loads(account(db, uid)["profile"])
        if set(fields) - set(profile):
            raise CommerceError("invalid_profile", "Unknown profile field.")
        if "city" in fields and fields["city"] != profile["city"]:
            profile.update(lat=None, lng=None)
        profile.update(fields)
        updated = profile_fields(profile)
        db.execute("UPDATE users SET profile=? WHERE id=?", (json.dumps(updated), uid))
        _revalidate_personal_cart(db, uid)
        return updated
