"""Exercise restoration of persistent state and invalidation of old approvals."""
import pytest

from app import backup, chat_store, commerce, db


def test_restore_recovers_orders_and_carts_and_expires_sessions_and_approvals(tmp_path, monkeypatch):
    source, stage, target = (tmp_path / name for name in ("source.db", "stage.db", "target.db"))
    monkeypatch.setenv("TWIGGY_DB", str(source))
    db.initialize()
    chat_store.initialize()

    email, password = "restore@example.test", "test-password-123"
    old_token = commerce.signup(email, password, {"city": "Bengaluru", "diet": "veg", "budget": 1000})
    uid = commerce.authenticate(old_token)
    commerce.add_to_cart(uid, "D0001")
    approved = commerce.preview_order(uid)["confirmation_id"]
    order = commerce.place_order(uid, approved)
    group_id = commerce.create_group(uid)["group_id"]
    commerce.add_to_cart(uid, "D0001", group_id=group_id)
    group_stale = commerce.preview_order(uid, group_id)["confirmation_id"]
    original_cart = commerce.add_to_cart(uid, "D0001")
    stale = commerce.preview_order(uid)["confirmation_id"]

    lease, _ = chat_store.start(uid)
    chat_store.finish(uid, lease, {"pending": {"kind": "checkout", "id": stale}, "query": "dosa"},
                      "Order a dosa", "Confirm order?")
    history = chat_store.history(uid)
    with db.transaction(write=True) as conn:
        conn.execute("UPDATE conversations SET lease='previous-process', expires=4000000000")

    backup.snapshot(source, stage)
    backup.restore(stage, target)
    assert commerce.authenticate(old_token) == uid
    monkeypatch.setenv("TWIGGY_DB", str(target))
    with pytest.raises(commerce.CommerceError, match="valid, unexpired"):
        commerce.authenticate(old_token)
    assert commerce.authenticate(commerce.login(email, password)) == uid
    assert commerce.list_orders(uid)["orders"][0]["order_id"] == order["order_id"]
    assert commerce.view_cart(uid) == original_cart
    for confirmation, group in ((stale, None), (group_stale, group_id)):
        with pytest.raises(commerce.CommerceError) as denied:
            commerce.place_order(uid, confirmation, group_id=group)
        assert denied.value.code == "invalid_confirmation"
    assert chat_store.history(uid) == history
    _, state = chat_store.start(uid, history["revision"])
    assert state == {"query": "dosa"}
