"""Transaction boundary for every commerce API and MCP operation."""
from __future__ import annotations

import hmac
import json
import secrets

from .accounts import (account, authenticate, create_eval_user, create_guest_user, digest,
                       get_profile, login, logout, signup, timestamp, update_profile)
from .db import initialize, transaction
from .policy import (GROUP_TTL, CommerceError, city_name, integer, merge_constraints,
                     restrictions, travel_minutes, violation)

CONFIRMATION_TTL = 300
STAGE_SECONDS = 30
STAGES = ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"]


def _restaurant(db, restaurant_id):
    row = db.execute("SELECT * FROM restaurants WHERE id=?", (restaurant_id,)).fetchone()
    if not row:
        raise CommerceError("restaurant_not_found", "Restaurant was not found.", 404)
    return {**row, "is_open": bool(row["is_open"])}


def _dish(row, travel):
    return {**row, "jain_friendly": bool(row["jain_friendly"]),
            "allergens": json.loads(row["allergens"]), "eta_minutes": row["prep_minutes"] + travel}


def _menu(db, r, profile, rules, term="", dish_rating=0):
    travel = travel_minutes(r, profile)
    records = db.execute("""SELECT * FROM dishes WHERE restaurant_id=? AND rating>=?
        ORDER BY rating DESC, price ASC, id ASC""", (r["id"], dish_rating))
    dishes = (_dish(row, travel) for row in records)
    return [d for d in dishes if term in d["name"].casefold()
            and d["price"] <= rules["max_total"] and not violation(d, rules)]


def _filters(profile, diet, allergens, max_price, max_eta_minutes, min_spice, max_spice):
    return restrictions(profile, dict(diet=diet, allergens=allergens, max_price=max_price,
                                      max_eta_minutes=max_eta_minutes, min_spice=min_spice, max_spice=max_spice))


def _rating(min_rating):
    if min_rating is None:
        return 0
    if type(min_rating) not in (float, int) or not 0 <= min_rating <= 5:
        raise CommerceError("invalid_rating", "Rating must be between 0 and 5.")
    return min_rating


def search_restaurants(uid, query=None, cuisine=None, city=None, diet=None, allergens=None,
                       max_price=None, min_rating=None, max_eta_minutes=None, min_spice=None,
                       max_spice=None, limit=20, include_all_dishes=False):
    integer(limit, "Limit", 1, 120)
    with transaction() as db:
        profile = json.loads(account(db, uid)["profile"])
        target = city_name(city) if city else profile["city"]
        if target != profile["city"]:
            return {"restaurants": []}
        rules = _filters(profile, diet, allergens, max_price, max_eta_minutes, min_spice, max_spice)
        rows = db.execute("""SELECT * FROM restaurants WHERE city=? AND is_open=1
            AND rating>=? ORDER BY rating DESC, id ASC""", (target, _rating(min_rating)))
        result = []
        for row in rows:
            r = {**row, "is_open": True}
            if cuisine and cuisine.strip().casefold() not in r["cuisine"].casefold():
                continue
            term = (query or "").strip().casefold()
            if term in r["name"].casefold() or term in r["cuisine"].casefold() or term == r["id"].casefold():
                term = ""
            dishes = _menu(db, r, profile, rules, term)
            if dishes:
                result.append({**r, "matching_dishes": dishes if include_all_dishes else dishes[:3],
                               "min_price": min(d["price"] for d in dishes),
                               "eta_minutes": min(d["eta_minutes"] for d in dishes)})
        result.sort(key=lambda r: (-r["matching_dishes"][0]["rating"], r["matching_dishes"][0]["price"], -r["rating"], r["id"]))
        return {"restaurants": result[:limit]}


def context_suggestions(uid, hour, weather_code=None, temperature=None):
    if 5 <= hour < 11:
        period, time_query = "Breakfast", "dosa"
    elif 11 <= hour < 16:
        period, time_query = "Lunch", "biryani"
    elif 16 <= hour < 19:
        period, time_query = "Evening", "chaat"
    else:
        period, time_query = "Dinner", "noodles"

    weather_queries, weather_label = [], None
    if weather_code in {51, 53, 55, 56, 57, 61, 63, 65, 66, 67, 80, 81, 82, 95, 96, 99}:
        weather_queries, weather_label = ["khichdi", "upma", "noodles"], "Rainy-day comfort"
    elif isinstance(temperature, (int, float)) and temperature >= 30:
        weather_queries, weather_label = ["salad", "idli", "chaat"], "A lighter pick for warm weather"
    elif isinstance(temperature, (int, float)) and temperature <= 16:
        weather_queries, weather_label = ["khichdi", "upma", "biryani", "noodles"], "A warming pick for cool weather"

    suggestions, query_groups = [], [("time", f"{period} pick", [time_query])]
    if weather_queries and not set(weather_queries).isdisjoint({time_query}):
        weather_queries = [query for query in weather_queries if query != time_query]
    if weather_queries:
        query_groups.append(("weather", weather_label, weather_queries))
    for kind, title, candidates in query_groups:
        match = None
        for query in candidates:
            match = _context_pick(uid, query)
            if match:
                break
        if not match:
            continue
        restaurant, dish = match
        suggestions.append({
            "kind": kind,
            "title": title,
            "dish": dish["name"],
            "restaurant": restaurant["name"],
            "price": dish["price"],
            "prompt": f"Find {dish['name']} from {restaurant['name']}",
        })
    return {"period": period, "suggestions": suggestions}


def _context_pick(uid, query):
    with transaction() as db:
        profile = json.loads(account(db, uid)["profile"])
        rules = restrictions(profile)
        rows = db.execute("""SELECT d.*,r.id AS matched_restaurant_id,r.name AS restaurant_name,
            r.city AS restaurant_city,r.lat AS restaurant_lat,r.lng AS restaurant_lng,
            r.rating AS restaurant_rating,r.open_hours AS restaurant_open_hours,
            r.price_band AS restaurant_price_band FROM dishes d
            JOIN restaurants r ON r.id=d.restaurant_id
            WHERE r.city=? AND r.is_open=1 AND lower(d.name) LIKE ?
            ORDER BY d.rating DESC,d.price ASC,r.rating DESC,r.id ASC""",
            (profile["city"], f"%{query}%")).fetchall()
        for row in rows:
            restaurant = {
                "id": row["matched_restaurant_id"], "name": row["restaurant_name"],
                "city": row["restaurant_city"], "lat": row["restaurant_lat"],
                "lng": row["restaurant_lng"], "rating": row["restaurant_rating"],
                "open_hours": row["restaurant_open_hours"],
                "price_band": row["restaurant_price_band"], "is_open": True,
            }
            dish = _dish(row, travel_minutes(restaurant, profile))
            if not violation(dish, rules):
                return restaurant, dish
    return None


def get_menu(uid, restaurant_id, query=None, diet=None, allergens=None, max_price=None,
             min_rating=None, max_eta_minutes=None, min_spice=None, max_spice=None):
    with transaction() as db:
        profile = json.loads(account(db, uid)["profile"])
        r = _restaurant(db, restaurant_id)
        rules = _filters(profile, diet, allergens, max_price, max_eta_minutes, min_spice, max_spice)
        return {"restaurant": r, "dishes": _menu(db, r, profile, rules, (query or "").strip().casefold(), _rating(min_rating))}


def browse_restaurants(uid, city=None, query=None):
    """List the supplied catalogue for discovery. Orderable tool results stay filtered."""
    target = city_name(city) if city else None
    term = (query or "").strip().casefold()
    with transaction() as db:
        profile = json.loads(account(db, uid)["profile"])
        rows = db.execute("""SELECT r.*, COUNT(d.id) AS dish_count, MIN(d.price) AS min_price,
                MIN(d.prep_minutes) AS min_prep
            FROM restaurants r JOIN dishes d ON d.restaurant_id=r.id
            WHERE (? IS NULL OR r.city=?) AND (
                instr(lower(r.name), ?) OR instr(lower(r.cuisine), ?) OR lower(r.id)=?
                OR EXISTS (SELECT 1 FROM dishes m WHERE m.restaurant_id=r.id
                    AND (instr(lower(m.name), ?) OR lower(m.id)=?)))
            GROUP BY r.id ORDER BY r.is_open DESC, r.rating DESC, r.name, r.id""",
            (target, target, term, term, term, term, term))
        restaurants = []
        for row in rows:
            eta = None
            if row["is_open"] and row["city"] == profile["city"]:
                eta = row["min_prep"] + travel_minutes(row, profile)
            restaurants.append({**row, "is_open": bool(row["is_open"]), "eta_minutes": eta})
        return {"restaurants": restaurants}


def browse_menu(uid, restaurant_id):
    """Expose every dish for inspection while identifying the items a user cannot add."""
    with transaction() as db:
        restaurant = _restaurant(db, restaurant_id)
        profile = json.loads(account(db, uid)["profile"])
        rules = restrictions(profile)
        same_city = profile["city"] == restaurant["city"]
        travel = travel_minutes(restaurant, profile) if same_city else 0
        rows = db.execute("""SELECT * FROM dishes WHERE restaurant_id=?
            ORDER BY rating DESC, price ASC, id ASC""", (restaurant_id,))
        dishes = []
        for row in rows:
            dish = _dish(row, travel)
            if not restaurant["is_open"]:
                reason = "Restaurant is closed."
            elif not same_city:
                reason = f"Delivery available in {restaurant['city']}."
            else:
                conflict = violation(dish, rules)
                reason = conflict.message if conflict else None
            if not same_city or not restaurant["is_open"]:
                dish["eta_minutes"] = None
            dishes.append({**dish, "unavailable_reason": reason})
        return {"restaurant": restaurant, "dishes": dishes}


def cart_snapshot(db, uid):
    user = account(db, uid)
    profile = json.loads(user["profile"])
    rules = restrictions(profile, json.loads(user["constraints_json"]))
    rows = db.execute("""SELECT d.*, c.quantity FROM cart_items AS c
        JOIN dishes AS d ON c.dish_id=d.id WHERE c.user_id=? ORDER BY c.rowid""", (uid,)).fetchall()
    items = []
    r = None
    if rows:
        r = _restaurant(db, rows[0]["restaurant_id"])
        if not r["is_open"]:
            raise CommerceError("restaurant_closed", "This restaurant is closed.", 409)
        if r["city"] != profile["city"]:
            raise CommerceError("outside_delivery_area", "Restaurant is outside your delivery city.", 409)
        travel = travel_minutes(r, profile)
        for row in rows:
            if row["restaurant_id"] != r["id"]:
                raise CommerceError("mixed_restaurants", "A cart can contain items from one restaurant.", 409)
            d = _dish(row, travel)
            err = violation(d, rules)
            if err:
                raise err
            items.append({**d, "dish_id": d["id"], "line_total": d["price"] * d["quantity"]})
    total = sum(item["line_total"] for item in items)
    if total > rules["max_total"]:
        raise CommerceError("budget_exceeded", f"Cart total ₹{total} exceeds your ₹{rules['max_total']} budget.", 409)
    return {"items": items, "total": total, "restaurant_id": r["id"] if r else None,
            "restaurant_name": r["name"] if r else None, "eta_minutes": max((i["eta_minutes"] for i in items), default=0)}


def _group_context(db, uid, group_id, owner_only=False):
    group = db.execute("""SELECT g.*,u.profile AS owner_profile FROM order_groups g
        JOIN group_members m ON m.group_id=g.id AND m.user_id=?
        JOIN users u ON u.id=g.owner_id WHERE g.id=? AND g.created_at>?""",
        (uid, group_id, timestamp() - GROUP_TTL)).fetchone()
    if not group:
        raise CommerceError("group_not_found", "You are not a member of this group order.", 404)
    if owner_only and group["owner_id"] != uid:
        raise CommerceError("group_host_only", "Only the group host can confirm this order.", 403)
    return group


def _registered_account(db, uid, action):
    user = account(db, uid)
    if not user["email"] or not user["password_hash"]:
        raise CommerceError("account_required", f"Create an account or sign in before {action}.", 403)
    return user


def authorize_group(uid, group_id):
    if not group_id:
        return None
    with transaction() as db:
        _group_context(db, uid, group_id)
    return group_id


def create_group(uid):
    group_id, invite = secrets.token_urlsafe(12), secrets.token_urlsafe(32)
    with transaction(write=True) as db:
        db.execute("DELETE FROM order_groups WHERE created_at<=?", (timestamp() - GROUP_TTL,))
        user = _registered_account(db, uid, "starting a group order")
        db.execute("""INSERT INTO order_groups
            (id,owner_id,invite_digest,created_at,constraints_json) VALUES (?,?,?,?,?)""",
            (group_id, uid, digest(invite), timestamp(), user["constraints_json"]))
        db.execute("INSERT INTO group_members VALUES (?,?,?)", (group_id, uid, timestamp()))
        db.execute("""INSERT INTO group_cart_items (group_id,dish_id,added_by,quantity)
            SELECT ?,dish_id, user_id,quantity FROM cart_items WHERE user_id=?""", (group_id, uid))
        clear_cart(db, uid)
        group = _group_context(db, uid, group_id, owner_only=True)
        _group_cart_snapshot(db, uid, group)
    return {"group_id": group_id, "invite_token": invite}


def join_group(uid, invite):
    if not isinstance(invite, str) or not 1 <= len(invite) <= 128:
        raise CommerceError("invalid_group_invite", "This group invite is invalid or expired.", 404)
    with transaction(write=True) as db:
        user = account(db, uid)
        group = db.execute("""SELECT g.*,u.profile AS owner_profile FROM order_groups g
            JOIN users u ON u.id=g.owner_id WHERE g.invite_digest=? AND g.created_at>?""",
            (digest(invite), timestamp() - GROUP_TTL)).fetchone()
        if not group:
            raise CommerceError("invalid_group_invite", "This group invite is invalid or expired.", 404)
        profile = json.loads(user["profile"])
        owner_profile = json.loads(group["owner_profile"])
        if profile["city"] != owner_profile["city"]:
            raise CommerceError("group_city_mismatch", f"Set your delivery city to {owner_profile['city']} before joining.", 409)
        db.execute("INSERT OR IGNORE INTO group_members VALUES (?,?,?)", (group["id"], uid, timestamp()))
        return {"group_id": group["id"], "is_owner": group["owner_id"] == uid,
                "city": owner_profile["city"]}


def close_group(uid, group_id):
    with transaction(write=True) as db:
        _group_context(db, uid, group_id, owner_only=True)
        db.execute("DELETE FROM order_groups WHERE id=?", (group_id,))


def leave_group(uid, group_id):
    with transaction(write=True) as db:
        group = _group_context(db, uid, group_id)
        if group["owner_id"] == uid:
            raise CommerceError("group_host_cannot_leave", "The host must end the group order instead.", 409)
        db.execute("DELETE FROM group_members WHERE group_id=? AND user_id=?", (group_id, uid))
        db.execute("UPDATE order_groups SET revision=revision+1 WHERE id=?", (group_id,))


def _group_cart_snapshot(db, uid, group):
    owner_profile = json.loads(group["owner_profile"])
    owner_rules = restrictions(owner_profile, json.loads(group["constraints_json"]))
    rows = db.execute("""SELECT d.*,c.quantity,u.profile AS contributor_profile FROM group_cart_items c
        JOIN dishes d ON d.id=c.dish_id JOIN users u ON u.id=c.added_by
        WHERE c.group_id=? ORDER BY d.id""", (group["id"],)).fetchall()
    items_by_id = {}
    restaurant = None
    for row in rows:
        if restaurant is None:
            restaurant = _restaurant(db, row["restaurant_id"])
            if not restaurant["is_open"]:
                raise CommerceError("restaurant_closed", "This restaurant is closed.", 409)
            if restaurant["city"] != owner_profile["city"]:
                raise CommerceError("outside_delivery_area", "Restaurant is outside the host's delivery city.", 409)
        if row["restaurant_id"] != restaurant["id"]:
            raise CommerceError("mixed_restaurants", "A group cart can contain items from one restaurant.", 409)
        dish_row = {key: row[key] for key in row.keys() if key != "contributor_profile"}
        dish = _dish(dish_row, travel_minutes(restaurant, owner_profile))
        contributor_profile = json.loads(row["contributor_profile"])
        error = violation(dish, owner_rules) or violation(
            dish, restrictions(contributor_profile, json.loads(group["constraints_json"]))
        )
        if error:
            raise error
        item = items_by_id.setdefault(dish["id"], {**dish, "dish_id": dish["id"], "quantity": 0})
        item["quantity"] += row["quantity"]
        if item["quantity"] > 99:
            raise CommerceError("invalid_quantity", "A dish quantity cannot exceed 99.")
    items = list(items_by_id.values())
    for item in items:
        item["line_total"] = item["price"] * item["quantity"]
    total = sum(item["line_total"] for item in items)
    if total > owner_rules["max_total"]:
        raise CommerceError("budget_exceeded", f"Group total ₹{total} exceeds the host's ₹{owner_rules['max_total']} budget.", 409)
    return {"items": items, "total": total,
            "restaurant_id": restaurant["id"] if restaurant else None,
            "restaurant_name": restaurant["name"] if restaurant else None,
            "eta_minutes": max((item["eta_minutes"] for item in items), default=0)}


def group_summary(uid, group_id):
    with transaction() as db:
        group = _group_context(db, uid, group_id)
        cart = _group_cart_snapshot(db, uid, group)
        count = db.execute("SELECT COUNT(*) FROM group_members WHERE group_id=?", (group_id,)).fetchone()[0]
        owner = group["owner_id"] == uid
        return {**cart, "group_id": group_id, "member_count": count, "is_owner": owner,
                "city": json.loads(group["owner_profile"])["city"]}


def clear_cart(db, uid, group_id=None):
    if group_id:
        db.execute("DELETE FROM group_cart_items WHERE group_id=?", (group_id,))
        db.execute("DELETE FROM group_previews WHERE group_id=?", (group_id,))
        db.execute("UPDATE order_groups SET constraints_json='{}',revision=revision+1 WHERE id=?", (group_id,))
        return
    db.execute("DELETE FROM cart_items WHERE user_id=?", (uid,))
    db.execute("DELETE FROM previews WHERE user_id=?", (uid,))
    db.execute("UPDATE users SET constraints_json='{}',cart_revision=cart_revision+1 WHERE id=?", (uid,))


def view_cart(uid, group_id=None):
    with transaction() as db:
        if group_id:
            group = _group_context(db, uid, group_id)
            return _group_cart_snapshot(db, uid, group)
        return cart_snapshot(db, uid)


def _get_dish(db, dish_id):
    row = db.execute("SELECT * FROM dishes WHERE id=?", (dish_id,)).fetchone()
    if not row:
        raise CommerceError("dish_not_found", "Dish was not found.", 404)
    return row


def _validate_group_addition(db, uid, group, dish_id, quantity):
    profile = json.loads(account(db, uid)["profile"])
    host = json.loads(group["owner_profile"])
    if profile["city"] != host["city"]:
        raise CommerceError("group_city_mismatch", f"Set your delivery city to {host['city']} first.", 409)
    row = _get_dish(db, dish_id)
    restaurant = _restaurant(db, row["restaurant_id"])
    dish = _dish(row, travel_minutes(restaurant, host))
    rules = restrictions(profile, json.loads(group["constraints_json"]))
    error = violation(dish, rules)
    if error:
        raise error
    if dish["price"] * quantity > rules["max_total"]:
        raise CommerceError("budget_exceeded", "The added portions exceed your spending limit.", 409)


def _finish_edit(db, uid, group_id=None):
    if group_id:
        group = _group_context(db, uid, group_id)
        cart = _group_cart_snapshot(db, uid, group)
        if not cart["items"]:
            clear_cart(db, uid, group_id)
        else:
            db.execute("DELETE FROM group_previews WHERE group_id=?", (group_id,))
            db.execute("UPDATE order_groups SET revision=revision+1 WHERE id=?", (group_id,))
        return cart
    cart = cart_snapshot(db, uid)
    if not cart["items"]:
        clear_cart(db, uid)
    else:
        db.execute("DELETE FROM previews WHERE user_id=?", (uid,))
        db.execute("UPDATE users SET cart_revision=cart_revision+1 WHERE id=?", (uid,))
    return cart


def _add(db, uid, dish_id, quantity, group_id=None):
    if group_id:
        group = _group_context(db, uid, group_id)
        _validate_group_addition(db, uid, group, dish_id, quantity)
        row = db.execute("SELECT quantity FROM group_cart_items WHERE group_id=? AND dish_id=?",
                         (group_id, dish_id)).fetchone()
        total = quantity + (row["quantity"] if row else 0)
        integer(total, "Quantity", 1, 99)
        db.execute("""INSERT INTO group_cart_items VALUES (?,?,?,?)
            ON CONFLICT(group_id,dish_id) DO UPDATE SET quantity=excluded.quantity""",
            (group_id, dish_id, uid, total))
        return
    _get_dish(db, dish_id)
    row = db.execute("SELECT quantity FROM cart_items WHERE user_id=? AND dish_id=?", (uid,dish_id)).fetchone()
    total = quantity + (row["quantity"] if row else 0)
    integer(total, "Quantity", 1, 99)
    db.execute("""INSERT INTO cart_items VALUES (?,?,?)
        ON CONFLICT(user_id,dish_id) DO UPDATE SET quantity=excluded.quantity""", (uid, dish_id, total))


def _apply_constraints(db, uid, constraints, group_id=None):
    if constraints:
        if group_id:
            group = _group_context(db, uid, group_id)
            combined = merge_constraints(json.loads(group["constraints_json"]), constraints)
            db.execute("UPDATE order_groups SET constraints_json=? WHERE id=?", (json.dumps(combined), group_id))
            return
        stored = json.loads(account(db, uid)["constraints_json"])
        combined = merge_constraints(stored, constraints)
        db.execute("UPDATE users SET constraints_json=? WHERE id=?", (json.dumps(combined), uid))


def add_to_cart(uid, dish_id, quantity=1, constraints=None, group_id=None):
    integer(quantity, "Quantity", 1, 99)
    with transaction(write=True) as db:
        _apply_constraints(db, uid, constraints, group_id)
        _add(db, uid, dish_id, quantity, group_id)
        return _finish_edit(db, uid, group_id)


def set_cart_item(uid, dish_id, quantity, constraints=None, group_id=None):
    integer(quantity, "Quantity", 0, 99)
    with transaction(write=True) as db:
        _apply_constraints(db, uid, constraints, group_id)
        table, owner_col, owner = ("group_cart_items", "group_id", group_id) if group_id else ("cart_items", "user_id", uid)
        if quantity:
            if group_id:
                group = _group_context(db, uid, group_id)
                current = db.execute(
                    "SELECT quantity FROM group_cart_items WHERE group_id=? AND dish_id=?",
                    (group_id, dish_id),
                ).fetchone()
                if current and quantity > current["quantity"]:
                    _validate_group_addition(db, uid, group, dish_id, quantity - current["quantity"])
            change = db.execute(f"UPDATE {table} SET quantity=? WHERE {owner_col}=? AND dish_id=?", (quantity, owner, dish_id))
        else:
            change = db.execute(f"DELETE FROM {table} WHERE {owner_col}=? AND dish_id=?", (owner, dish_id))
        if not change.rowcount:
            raise CommerceError("cart_item_not_found", "This dish is not in your cart.", 404)
        return _finish_edit(db, uid, group_id)


def swap_cart_item(uid, dish_id, replacement_dish_id, constraints=None, group_id=None):
    with transaction(write=True) as db:
        _apply_constraints(db, uid, constraints, group_id)
        table, owner_col, owner = ("group_cart_items", "group_id", group_id) if group_id else ("cart_items", "user_id", uid)
        old = db.execute(f"SELECT quantity FROM {table} WHERE {owner_col}=? AND dish_id=?", (owner, dish_id)).fetchone()
        if not old:
            raise CommerceError("cart_item_not_found", "This dish is not in your cart.", 404)
        db.execute(f"DELETE FROM {table} WHERE {owner_col}=? AND dish_id=?", (owner, dish_id))
        _add(db, uid, replacement_dish_id, old["quantity"], group_id)
        return _finish_edit(db, uid, group_id)


def _checkout_snapshot(db, uid, group=None):
    cart = _group_cart_snapshot(db, uid, group) if group else cart_snapshot(db, uid)
    profile = json.loads(group["owner_profile"] if group else account(db, uid)["profile"])
    return {**cart, "delivery_address": {key: profile[key] for key in ("address", "city", "lat", "lng")}}


def preview_order(uid, group_id=None):
    with transaction(write=True) as db:
        group = _group_context(db, uid, group_id, owner_only=True) if group_id else None
        cart = _checkout_snapshot(db, uid, group)
        if not cart["items"]:
            raise CommerceError("empty_cart", "Add a dish before previewing.")
        token = secrets.token_urlsafe(32)
        expires = timestamp() + CONFIRMATION_TTL
        if group_id:
            db.execute("""INSERT OR REPLACE INTO group_previews
                (group_id,digest,revision,snapshot,expires_at) VALUES (?,?,?,?,?)""",
                (group_id, digest(token), group["revision"], json.dumps(cart), expires))
        else:
            db.execute("""INSERT OR REPLACE INTO previews (user_id,digest,revision,snapshot,expires_at)
                SELECT id,?,cart_revision,?,? FROM users WHERE id=?""",
                (digest(token), json.dumps(cart), expires, uid))
        return {**cart, "confirmation_id": token, "expires_at": expires,
                "requires_extra_confirmation": cart["total"] > 2000}


def place_order(uid, confirmation_id, confirm_high_value=False, group_id=None):
    with transaction(write=True) as db:
        if group_id:
            group = _group_context(db, uid, group_id, owner_only=True)
            _registered_account(db, group["owner_id"], "placing an order")
            row = db.execute("""SELECT p.*,g.revision AS cart_revision FROM group_previews p
                JOIN order_groups g ON g.id=p.group_id WHERE p.group_id=?""", (group_id,)).fetchone()
        else:
            group = None
            if not db.execute("SELECT 1 FROM eval_accounts WHERE user_id=?", (uid,)).fetchone():
                _registered_account(db, uid, "placing an order")
            row = db.execute("""SELECT p.*,u.cart_revision FROM previews p JOIN users u ON p.user_id=u.id
                WHERE p.user_id=?""", (uid,)).fetchone()
        if (not isinstance(confirmation_id, str) or not 1 <= len(confirmation_id) <= 1024
            or not row or not hmac.compare_digest(row["digest"], digest(confirmation_id))
            or row["revision"] != row["cart_revision"] or row["expires_at"] <= timestamp()):
            raise CommerceError("invalid_confirmation", "Preview your current cart to get a fresh confirmation.", 409)
        cart = _checkout_snapshot(db, uid, group)
        if not cart["items"] or cart != json.loads(row["snapshot"]):
            raise CommerceError("stale_confirmation", "Cart details changed. Preview your order again.", 409)
        if cart["total"] > 2000 and not (row["first_confirmed"] and confirm_high_value is True):
            if confirm_high_value is False:
                if group_id:
                    db.execute("UPDATE group_previews SET first_confirmed=1 WHERE group_id=?", (group_id,))
                else:
                    db.execute("UPDATE previews SET first_confirmed=1 WHERE user_id=?", (uid,))
            else:
                raise CommerceError("high_value_not_armed", "First confirm the preview without the high-value flag, then ask the user to approve the total again.", 409)
        else:
            order_id = "TG-" + secrets.token_hex(8).upper()
            now = timestamp()
            db.execute("INSERT INTO orders VALUES (?,?,?,NULL,?)", (order_id, uid, now, json.dumps(cart)))
            clear_cart(db, uid, group_id)
            return {**cart, "order_id": order_id, "created_at": now, "status": "PLACED"}
    # Commit the first acknowledgment before asking for a separate second one.
    raise CommerceError("high_value_confirmation_required", f"Total is ₹{cart['total']}. Ask the user to confirm this amount again before placing the order.", 409)


def _order(row):
    if not row:
        raise CommerceError("order_not_found", "Order was not found.", 404)
    stage = max(0, (timestamp() - row["created_at"]) // STAGE_SECONDS)
    status = "CANCELLED" if row["cancelled_at"] is not None else STAGES[min(len(STAGES)-1, stage)]
    return {**json.loads(row["snapshot"]), "order_id": row["id"], "created_at": row["created_at"], "status": status}


def _user_order(db, uid, order_id):
    return _order(db.execute("SELECT * FROM orders WHERE id=? AND user_id=?", (order_id,uid)).fetchone())


def track_order(uid, order_id):
    with transaction() as db:
        return _user_order(db, uid, order_id)


def cancel_order(uid, order_id):
    with transaction(write=True) as db:
        order = _user_order(db, uid, order_id)
        if order["status"] == "CANCELLED":
            return order
        if order["status"] not in ("PLACED", "ACCEPTED"):
            raise CommerceError("too_late_to_cancel", "Preparation has started. This order can no longer be cancelled.", 409)
        db.execute("UPDATE orders SET cancelled_at=? WHERE id=? AND user_id=?", (timestamp(), order_id, uid))
        return {**order, "status": "CANCELLED"}


def list_orders(uid):
    with transaction() as db:
        rows = db.execute("SELECT * FROM orders WHERE user_id=? ORDER BY created_at DESC,rowid DESC LIMIT 50", (uid,))
        return {"orders": [_order(row) for row in rows]}
