"""Small, bounded per-user history and a crash-recoverable turn lease."""
import json
import secrets
import time

from .db import transaction
from .policy import CommerceError

# The turn deadline in main.py is shorter than the lease.
LEASE_SECONDS = 150


def initialize():
    with transaction(write=True) as db:
        db.execute("""CREATE TABLE IF NOT EXISTS conversations(
            user_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
            state TEXT NOT NULL DEFAULT '{}', history TEXT NOT NULL DEFAULT '[]',
            lease TEXT, expires INTEGER NOT NULL DEFAULT 0,
            revision TEXT NOT NULL DEFAULT '')""")
        if "revision" not in {r["name"] for r in db.execute("PRAGMA table_info(conversations)")}:
            db.execute("ALTER TABLE conversations ADD COLUMN revision TEXT NOT NULL DEFAULT ''")


def start(uid, seen_revision=None):
    now = int(time.time())
    lease = secrets.token_hex(16)
    with transaction(write=True) as db:
        db.execute("INSERT OR IGNORE INTO conversations(user_id) VALUES (?)", (uid,))
        row = db.execute("SELECT * FROM conversations WHERE user_id=?", (uid,)).fetchone()
        if row["lease"] and row["expires"] > now:
            raise CommerceError("turn_in_progress", "A reply is already in progress.", 409)
        if seen_revision is not None and seen_revision != row["revision"]:
            raise CommerceError("stale_conversation", "This conversation changed. Review the latest reply before continuing.", 409)
        state = json.loads(row["state"])
        # Consume pending consent before dispatch. A lost connection must not
        # leave a reusable approval for a cart mutation that already committed.
        recoverable = {key: value for key, value in state.items() if key != "pending"}
        db.execute("UPDATE conversations SET lease=?,expires=?,state=? WHERE user_id=?",
                   (lease, now + LEASE_SECONDS, json.dumps(recoverable), uid))
    return lease, state


def finish(uid, lease, state, message, reply, tool_calls=None, choices=None):
    with transaction(write=True) as db:
        row = db.execute("SELECT history FROM conversations WHERE user_id=? AND lease=?", (uid, lease)).fetchone()
        if not row:
            raise CommerceError("turn_expired", "This chat turn expired.", 409)
        history = json.loads(row["history"])
        response = {"role": "assistant", "text": reply}
        if tool_calls is not None:
            response["tool_calls"] = tool_calls
        if choices:
            response["choices"] = choices
        history.extend([{"role": "user", "text": message}, response])
        revision = secrets.token_hex(16)
        db.execute("UPDATE conversations SET state=?,history=?,revision=?,lease=NULL,expires=0 WHERE user_id=?",
                   (json.dumps(state), json.dumps(history[-40:]), revision, uid))
    return revision


def release(uid, lease):
    with transaction(write=True) as db:
        db.execute("UPDATE conversations SET lease=NULL,expires=0 WHERE user_id=? AND lease=?", (uid, lease))


def history(uid, group_id=None):
    with transaction() as db:
        row = db.execute("SELECT history,revision,state FROM conversations WHERE user_id=?", (uid,)).fetchone()
    state = json.loads(row["state"]) if row else {}
    return {
        "messages": json.loads(row["history"]) if row else [],
        "revision": row["revision"] if row else "",
        "can_choose": state.get("group_id") == group_id and state.get("pending", {}).get("kind") == "choices",
    }


def reset(uid):
    with transaction(write=True) as db:
        active = db.execute("SELECT 1 FROM conversations WHERE user_id=? AND lease IS NOT NULL AND expires>?",
                            (uid, int(time.time()))).fetchone()
        if active:
            raise CommerceError("turn_in_progress", "Wait for the current reply to finish.", 409)
        db.execute("DELETE FROM conversations WHERE user_id=?", (uid,))
