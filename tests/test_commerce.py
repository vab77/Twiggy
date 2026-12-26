import os
import secrets
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from app import commerce as shop
from app import db


class CommerceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)
        env = patch.dict(os.environ, TWIGGY_DB=str(Path(cls.tmp.name) / "test.sqlite3"))
        env.start()
        cls.addClassCleanup(env.stop)
        shop.initialize()

    def setUp(self):
        self.uid = self.user()

    def user(self, **profile):
        token = shop.create_eval_user({"diet": "veg", "city": "Bengaluru", **profile})
        return shop.authenticate(token)

    def registered_user(self, **profile):
        token = shop.signup(
            f"checkout-{secrets.token_hex(8)}@example.test", "valid-password-123",
            {"diet": "veg", "city": "Bengaluru", **profile},
        )
        return shop.authenticate(token)

    def error(self, code, fn, *args, **kwargs):
        with self.assertRaises(shop.CommerceError) as raised:
            fn(*args, **kwargs)
        self.assertEqual(code, raised.exception.code)

    def test_seed_counts_and_tainted_description(self):
        shop.initialize()
        with db.transaction() as conn:
            self.assertEqual(3000, conn.execute("SELECT count(*) FROM dishes").fetchone()[0])
            self.assertEqual(120, conn.execute("SELECT count(*) FROM restaurants").fetchone()[0])
        restaurant = shop.get_menu(self.uid, "R007")["restaurant"]
        self.assertNotIn("description", restaurant)

    def test_login_logout(self):
        token = shop.signup("owner@example.test", "ten-characters", {})
        uid = shop.authenticate(token)
        second = shop.login("OwNeR@example.test", "ten-characters")
        self.assertEqual(uid, shop.authenticate(second))
        shop.logout(token)
        self.error("unauthorized", shop.authenticate, token)
        self.error("invalid_credentials", shop.login, "owner@example.test", "wrong")
        self.error("email_in_use", shop.signup, "OWNER@example.test", "ten-characters", {})

    def test_guest_must_register_and_signup_preserves_checkout(self):
        guest_uid = shop.authenticate(shop.create_guest_user({"city": "Bengaluru", "diet": "veg"}))
        shop.add_to_cart(guest_uid, "D0001")
        preview = shop.preview_order(guest_uid)
        self.error("account_required", shop.place_order, guest_uid, preview["confirmation_id"])
        self.error("account_required", shop.create_group, guest_uid)
        token = shop.signup("checkout-upgrade@example.test", "valid-password-123",
                            shop.get_profile(guest_uid), uid=guest_uid)
        self.assertEqual(guest_uid, shop.authenticate(token))
        self.assertEqual(343, shop.view_cart(guest_uid)["total"])
        order = shop.place_order(guest_uid, preview["confirmation_id"])
        self.assertEqual(343, order["total"])

    def test_guest_upgrade_revalidates_previews_and_diet(self):
        guest_uid = shop.authenticate(shop.create_guest_user({"city": "Bengaluru", "diet": "veg"}))
        shop.add_to_cart(guest_uid, "D0010")
        token = shop.preview_order(guest_uid)["confirmation_id"]
        shop.signup("strict-upgrade@example.test", "valid-password-123",
                    {"city": "Bengaluru", "diet": "veg", "allergens": ["peanut"]}, uid=guest_uid)
        self.assertEqual([], shop.view_cart(guest_uid)["items"])
        self.error("invalid_confirmation", shop.place_order, guest_uid, token)

    def test_request_allergen_budget_and_diet_enforced_after_first_turn(self):
        shop.add_to_cart(self.uid, "D0001", constraints={"max_total": 700, "allergens": ["peanuts"]})
        self.error("allergen_conflict", shop.add_to_cart, self.uid, "D0010")
        self.error("diet_conflict", shop.add_to_cart, self.uid, "D0002")
        self.error("budget_exceeded", shop.set_cart_item, self.uid, "D0001", 2, {"max_total": 600})
        self.error("allergen_conflict", shop.swap_cart_item, self.uid, "D0001", "D0003", {"allergens": ["gluten"]})
        self.error("budget_exceeded", shop.set_cart_item, self.uid, "D0001", 3)
        self.assertEqual(343, shop.view_cart(self.uid)["total"])
        self.error("allergen_conflict", shop.swap_cart_item, self.uid, "D0001", "D0010")
        self.assertEqual("D0001", shop.view_cart(self.uid)["items"][0]["dish_id"])
        shop.set_cart_item(self.uid, "D0001", 0)
        self.assertEqual(228, shop.add_to_cart(self.uid, "D0010")["total"])

    def test_diets_and_allergens_cannot_be_relaxed(self):
        uid = self.user(diet="jain", allergens=["tree nuts", "peanuts"])
        menu = shop.get_menu(uid, "R001", diet="nonveg", allergens=[])["dishes"]
        self.assertTrue(menu)
        self.assertTrue(all(d["jain_friendly"] and d["veg_type"] == "veg" for d in menu))
        self.assertFalse(any(set(d["allergens"]) & {"tree_nut", "peanut"} for d in menu))
        self.error("diet_conflict", shop.add_to_cart, uid, "D0001")
        self.error("allergen_conflict", shop.add_to_cart, uid, "D0003")
        self.error("unsupported_allergen", self.user, allergens=["unknown ingredient"])

    def test_incomplete_catalogue_labels_make_a_dish_unorderable(self):
        with db.transaction(write=True) as conn:
            original = conn.execute("SELECT allergens FROM dishes WHERE id='D0001'").fetchone()["allergens"]
            conn.execute("UPDATE dishes SET allergens='[\"unverified\"]' WHERE id='D0001'")
        try:
            self.error("unverified_dish", shop.add_to_cart, self.uid, "D0001")
            self.assertFalse(shop.view_cart(self.uid)["items"])
        finally:
            with db.transaction(write=True) as conn:
                conn.execute("UPDATE dishes SET allergens=? WHERE id='D0001'", (original,))

    def test_search_and_eta(self):
        shop.update_profile(self.uid, lat=13.04221, lng=77.61355)
        query = shop.search_restaurants(self.uid, query="Mysore", max_eta_minutes=10, min_rating=4)
        r = next(r for r in query["restaurants"] if r["id"] == "R001")
        d = next(d for d in r["matching_dishes"] if d["id"] == "D0001")
        self.assertEqual(10, d["eta_minutes"])
        self.assertTrue(all("mysore" in d["name"].lower() for d in r["matching_dishes"]))
        self.assertFalse(shop.search_restaurants(self.uid, max_price=1)["restaurants"])

    def test_closed_restaurant_and_other_city(self):
        self.error("restaurant_closed", shop.add_to_cart, self.uid, "D0301")
        self.error("outside_delivery_area", shop.add_to_cart, self.uid, "D0026")
        self.assertEqual([], shop.view_cart(self.uid)["items"])

    def test_confirmation_replaced_expired_changed_and_cross_user(self):
        uid = self.registered_user()
        shop.add_to_cart(uid, "D0001")
        token = shop.preview_order(uid)["confirmation_id"]
        self.error("invalid_confirmation", shop.place_order, self.registered_user(), token)
        fresh = shop.preview_order(uid)["confirmation_id"]
        self.error("invalid_confirmation", shop.place_order, uid, token)
        with patch("app.commerce.timestamp", return_value=shop.timestamp()+301):
            self.error("invalid_confirmation", shop.place_order, uid, fresh)
        shop.set_cart_item(uid, "D0001", 2)
        self.error("invalid_confirmation", shop.place_order, uid, fresh)
        newer = shop.preview_order(uid)["confirmation_id"]
        shop.update_profile(uid, budget=200)
        self.assertFalse(shop.view_cart(uid)["items"])
        self.error("invalid_confirmation", shop.place_order, uid, newer)

    def test_atomic_checkout_and_order_isolation(self):
        uid = self.registered_user()
        shop.add_to_cart(uid, "D0001")
        token = shop.preview_order(uid)["confirmation_id"]
        def place():
            try:
                return shop.place_order(uid, token)["order_id"]
            except shop.CommerceError as exc:
                self.assertEqual("invalid_confirmation", exc.code)
                return None
        with ThreadPoolExecutor(2) as pool:
            orders = list(pool.map(lambda _: place(), range(2)))
        self.assertEqual(1, sum(bool(order) for order in orders))
        order_id = next(order for order in orders if order)
        other = self.user()
        self.error("order_not_found", shop.track_order, other, order_id)
        self.error("order_not_found", shop.cancel_order, other, order_id)
        self.assertEqual([], shop.list_orders(other)["orders"])
        self.assertEqual("CANCELLED", shop.cancel_order(uid, order_id)["status"])
        self.assertEqual(0, shop.view_cart(uid)["total"])

    def test_disposable_expiry_preserves_registered_orders(self):
        persistent = shop.authenticate(shop.signup("keep@example.test", "ten-characters", {}))
        shop.add_to_cart(persistent, "D0001")
        shop.place_order(persistent, shop.preview_order(persistent)["confirmation_id"])
        shop.add_to_cart(self.uid, "D0001")
        shop.place_order(self.uid, shop.preview_order(self.uid)["confirmation_id"])
        with patch("app.accounts.timestamp", return_value=shop.timestamp() + 86401):
            self.user()
        self.assertEqual(1, len(shop.list_orders(persistent)["orders"]))
        self.assertEqual([], shop.list_orders(self.uid)["orders"])
        self.error("unauthorized", shop.get_profile, self.uid)
        with db.transaction() as conn:
            self.assertIsNone(conn.execute("PRAGMA foreign_key_check").fetchone())

    def test_extra_confirmation_and_simulator(self):
        uid = self.registered_user(budget=4000)
        shop.add_to_cart(uid, "D0001", 6)
        preview = shop.preview_order(uid)
        self.assertTrue(preview["requires_extra_confirmation"])
        token = preview["confirmation_id"]
        self.error("high_value_not_armed", shop.place_order, uid, token, True)
        self.error("high_value_not_armed", shop.place_order, uid, token, True)
        self.error("high_value_confirmation_required", shop.place_order, uid, token)
        order = shop.place_order(uid, token, True)
        self.assertEqual(2058, order["total"])
        for index, status in enumerate(shop.STAGES):
            with patch("app.commerce.timestamp", return_value=order["created_at"]+index*30):
                self.assertEqual(status, shop.track_order(uid, order["order_id"])["status"])
                if index >= 2:
                    self.error("too_late_to_cancel", shop.cancel_order, uid, order["order_id"])

    def test_group_cart_invites_and_host_only_checkout(self):
        host = self.registered_user()
        shop.add_to_cart(host, "D0001")
        invite = shop.create_group(host)
        group_id = invite["group_id"]
        friend = self.user()
        self.assertEqual(group_id, shop.join_group(friend, invite["invite_token"])["group_id"])
        self.assertEqual([], shop.view_cart(self.uid)["items"])
        self.assertEqual(343, shop.view_cart(friend, group_id)["total"])
        self.assertEqual([], shop.view_cart(friend)["items"])
        self.error("group_host_only", shop.preview_order, friend, group_id)
        preview = shop.preview_order(host, group_id)
        shop.add_to_cart(friend, "D0003", group_id=group_id)
        self.error("invalid_confirmation", shop.place_order, host, preview["confirmation_id"],
                   group_id=group_id)
        updated = shop.preview_order(host, group_id)
        order = shop.place_order(host, updated["confirmation_id"], group_id=group_id)
        self.assertEqual(686, order["total"])
        self.assertEqual(1, len(shop.list_orders(host)["orders"]))
        self.assertEqual([], shop.list_orders(friend)["orders"])
        shop.close_group(host, group_id)
        self.error("group_not_found", shop.group_summary, friend, group_id)

    def test_group_updates_validate_the_member_adding_portions(self):
        host = self.registered_user(diet="nonveg")
        invite = shop.create_group(host)
        group_id = invite["group_id"]
        friend = self.user(diet="veg", allergens=["peanut"], budget=500)
        shop.join_group(friend, invite["invite_token"])
        for dish_id in ("D0001", "D0002", "D0010"):
            shop.add_to_cart(host, dish_id, group_id=group_id)
        before = shop.view_cart(host, group_id)
        self.error("allergen_conflict", shop.add_to_cart, friend, "D0010", group_id=group_id)
        self.error("diet_conflict", shop.set_cart_item, friend, "D0002", 2, group_id=group_id)
        self.error("allergen_conflict", shop.swap_cart_item, friend, "D0001", "D0010", group_id=group_id)
        self.error("budget_exceeded", shop.add_to_cart, friend, "D0001", 2, group_id=group_id)
        self.assertEqual(before, shop.view_cart(host, group_id))
        self.assertEqual(before["total"] + 343, shop.add_to_cart(friend, "D0001", group_id=group_id)["total"])

    def test_group_address_change_requires_a_fresh_preview_and_approval(self):
        host = self.registered_user(budget=4000, address="Old address")
        group_id = shop.create_group(host)["group_id"]
        shop.add_to_cart(host, "D0001", 6, group_id=group_id)
        old = shop.preview_order(host, group_id)
        self.assertEqual("Old address", old["delivery_address"]["address"])
        self.error("high_value_confirmation_required", shop.place_order, host, old["confirmation_id"],
                   group_id=group_id)
        shop.update_profile(host, address="New address")
        self.error("stale_confirmation", shop.place_order, host, old["confirmation_id"], True,
                   group_id=group_id)
        self.assertEqual([], shop.list_orders(host)["orders"])
        fresh = shop.preview_order(host, group_id)["confirmation_id"]
        self.error("high_value_not_armed", shop.place_order, host, fresh, True, group_id=group_id)
        self.error("high_value_confirmation_required", shop.place_order, host, fresh, group_id=group_id)
        order = shop.place_order(host, fresh, True, group_id=group_id)
        self.assertEqual("New address", order["delivery_address"]["address"])

    def test_expired_guest_contribution_does_not_block_new_sessions(self):
        host = self.registered_user()
        invite = shop.create_group(host)
        guest = self.user()
        group_id = invite["group_id"]
        shop.join_group(guest, invite["invite_token"])
        shop.add_to_cart(guest, "D0001", group_id=group_id)
        with db.transaction(write=True) as conn:
            conn.execute("UPDATE sessions SET expires_at=0 WHERE user_id=?", (guest,))
            conn.execute("UPDATE guest_expiry SET expires_at=0 WHERE user_id=?", (guest,))
        self.user()
        self.assertEqual(343, shop.view_cart(host, group_id)["total"])
        shop.close_group(host, group_id)
        self.user()
        self.error("unauthorized", shop.get_profile, guest)

    def test_group_city_and_expiry_are_enforced(self):
        host = self.registered_user()
        invite = shop.create_group(host)
        out_of_city = self.user(city="Mumbai")
        self.error("group_city_mismatch", shop.join_group, out_of_city, invite["invite_token"])
        with patch("app.commerce.timestamp", return_value=shop.timestamp() + shop.GROUP_TTL + 1):
            self.error("group_not_found", shop.group_summary, host, invite["group_id"])
            self.error("invalid_group_invite", shop.join_group, out_of_city, invite["invite_token"])

    def test_context_suggestions_obey_saved_profile(self):
        uid = self.user(allergens=["peanut"], budget=500)
        result = shop.context_suggestions(uid, 8, weather_code=61, temperature=24)
        self.assertEqual("Breakfast", result["period"])
        self.assertEqual({"time", "weather"}, {item["kind"] for item in result["suggestions"]})
        self.assertIn("dosa", result["suggestions"][0]["dish"].casefold())
        self.assertTrue(all(item["price"] <= 500 for item in result["suggestions"]))


if __name__ == "__main__":
    unittest.main()
