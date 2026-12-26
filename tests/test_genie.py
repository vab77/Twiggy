"""Exercise cross-turn state and the agent's independent consent boundary."""

import asyncio
from types import SimpleNamespace

import pytest

from app import commerce
from app.genie import ToolError, Turn
from app.interpret import ModelInterpretation, OpenAIUnavailable, interpret
from app.language import request


@pytest.fixture
def chat(tmp_path, monkeypatch):
    monkeypatch.setenv("TWIGGY_DB", str(tmp_path / "chat.sqlite3"))
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    commerce.initialize()
    profile = {"diet": "veg", "allergens": [], "budget": 5000, "city": "Bengaluru"}
    uid = commerce.authenticate(commerce.signup("chat@example.test", "ten-characters", profile))
    history = {}
    calls = []

    class Session:
        async def call_tool(self, name, args):
            calls.append(name)
            try:
                result = getattr(commerce, name)(uid, **args)
                return SimpleNamespace(isError=False, structuredContent=result)
            except commerce.CommerceError as exc:
                return SimpleNamespace(
                    isError=True,
                    content=[SimpleNamespace(type="text", text=f"{exc.code} {exc.message}")],
                )

    def send(text):
        obj = Turn(history, profile, Session(), asyncio.Queue())
        result = asyncio.run(obj.run(text))
        history.clear()
        history.update(obj.state)
        send.choices = obj.choices
        return result

    return send, uid, calls


def test_edits_and_exact_consent(chat):
    send, uid, calls = chat
    assert send("order chilli paneer")[0] == "preview"
    old = commerce.view_cart(uid)["items"][0]
    assert send("make it two")[0] == "preview"
    assert send("swap the paneer for something less spicy")[0] == "preview"
    new = commerce.view_cart(uid)["items"][0]
    assert new["quantity"] == 2
    assert new["spice_level"] < old["spice_level"]
    assert "swap_cart_item" in calls
    assert send("yes, only if it will be free")[0] == "clarify"
    assert send("yes")[0] == "clarify"
    assert commerce.list_orders(uid)["orders"] == []
    assert send("preview my cart")[0] == "preview"
    assert send("yes")[0] == "placed"
    assert send("yes")[0] == "clarify"
    assert len(commerce.list_orders(uid)["orders"]) == 1


def test_tool_trace_exposes_approval_outcome_without_confirmation_id():
    confirmation = "private-confirmation-value"

    class Session:
        async def call_tool(self, name, args):
            assert name == "place_order"
            assert args["confirmation_id"] == confirmation
            return SimpleNamespace(isError=True, content=[SimpleNamespace(
                type="text",
                text=f"high_value_confirmation_required: second approval for {confirmation}",
            )])

    async def trace():
        queue = asyncio.Queue()
        turn = Turn({}, {}, Session(), queue)
        with pytest.raises(ToolError, match="high_value_confirmation_required"):
            await turn.call("place_order", confirmation_id=confirmation, confirm_high_value=False)
        return queue.get_nowait(), queue.get_nowait()

    started, blocked = asyncio.run(trace())
    assert started["status"] == "start" and started["inputs"] == {"confirm_high_value": False}
    assert started["call_id"] == blocked["call_id"]
    assert blocked["name"] == "place_order" and blocked["status"] == "blocked"
    assert blocked["summary"] == "A second confirmation is required"
    assert confirmation not in repr((started, blocked))


def test_new_request_constraints_survive_edit(chat):
    send, uid, _ = chat
    assert send("order vegetarian dinner without dairy under 350")[0] == "preview"
    for item in commerce.view_cart(uid)["items"]:
        assert "dairy" not in item["allergens"]
    assert commerce.view_cart(uid)["total"] < 350
    # A new quantity may exceed the last utterance's cap although the profile
    # budget is much higher. The domain must keep the previous cart intact.
    with pytest.raises(ToolError, match="budget_exceeded"):
        send("make it 99")
    assert all(i["quantity"] == 1 for i in commerce.view_cart(uid)["items"])


def test_recommendation_and_ambiguity(chat):
    send, uid, _ = chat
    assert send("make it two")[0] == "clarify"
    assert send("find a dosa")[0] == "choices"
    assert not commerce.view_cart(uid)["items"]
    assert send("yes")[0] == "choices"
    assert not commerce.view_cart(uid)["items"]
    assert send("choose 1")[0] == "preview"
    assert commerce.view_cart(uid)["items"][0]["quantity"] == 2
    assert send("don't place this order")[0] == "declined"
    assert not commerce.list_orders(uid)["orders"]


def test_category_lists_every_eligible_match_and_can_choose_the_last(chat):
    send, uid, calls = chat
    restaurants = commerce.search_restaurants(uid, query="dosa", limit=120)["restaurants"]
    expected = {
        dish["id"]
        for restaurant in restaurants
        for dish in commerce.get_menu(uid, restaurant["id"], query="dosa", allergens=["peanut"],
                                      max_price=499)["dishes"]
    }
    assert len(expected) > 6
    outcome, reply = send("Show all dosas under ₹500, no peanuts")
    options = send.choices["items"]
    assert outcome == "choices" and str(len(expected)) in reply
    assert len(options) == len(expected) and {dish["dish_id"] for dish in options} == expected
    assert "add_to_cart" not in calls
    assert send("show all in that category")[0] == "choices"
    assert send.choices["items"] == options
    assert send(f"choose {len(options) + 1}")[0] == "choices"
    assert not commerce.view_cart(uid)["items"]
    assert send(f"choose {len(options)}")[0] == "preview"
    assert commerce.view_cart(uid)["items"][0]["dish_id"] == options[-1]["dish_id"]
    assert not commerce.list_orders(uid)["orders"]


def test_refinements_keep_the_dish_and_existing_limits(chat):
    send, uid, calls = chat
    assert send("Show dosas under ₹500, no peanuts")[0] == "choices"
    original = send.choices
    assert send("Only under 25 minutes")[0] == "choices"
    faster = send.choices
    assert faster["filters"]["changed"] == ["max_eta_minutes"]
    assert faster["filters"]["max_eta_minutes"] == 24
    assert faster["filters"]["max_total"] == 499
    assert faster["filters"]["allergens"] == ["peanut"]
    assert {item["dish_id"] for item in faster["items"]} == {
        item["dish_id"] for item in original["items"] if item["eta_minutes"] < 25
    }

    assert send("Show Jain options")[0] == "unavailable"
    assert send.choices["items"] == []
    assert send.choices["filters"]["diet"] == "jain"
    assert send.choices["filters"]["changed"] == ["diet"]
    assert send.choices["filters"]["dish"] == "dosa"
    assert send.choices["filters"]["max_eta_minutes"] == 24
    assert "add_to_cart" not in calls and not commerce.view_cart(uid)["items"]


@pytest.mark.parametrize(
    "text",
    [
        "paneer without mushrooms",
        "order paneer with sesame allergy",
        "a keto dinner under 300",
        "no peanuts and mustard, order dosa",
    ],
)
def test_unverified_restrictions_never_become_mutations(chat, text):
    send, uid, _ = chat
    assert send(text)[0] in {"clarify", "unsupported"}
    assert not commerce.view_cart(uid)["items"]


def test_requested_filter_parsing():
    assert request("mujhe teekha dosa ₹300 ke andar chahiye") == {
        "quantity": 1,
        "allergens": [],
        "query": "dosa",
        "max_total": 300,
        "min_spice": 4,
    }
    fields = request("under ₹300 in 30 minutes with no peanuts or dairy")
    assert fields["allergens"] == ["dairy", "peanut"]
    assert fields["max_total"] == 299
    assert fields["max_eta_minutes"] == 30


def test_restrictions_use_catalogue_allergen_aliases_and_the_strictest_bounds():
    fields = request("order dosa, no tree-nuts, eggs, and soya, no more than ₹500, ₹450 max, "
                     "in 30 minutes or less, below 25 minutes")
    assert fields["allergens"] == ["egg", "soy", "tree_nut"]
    assert fields["max_total"] == 450
    assert fields["max_eta_minutes"] == 24
    assert not fields.get("unsupported")
    assert request("dosa without nuts")["allergens"] == ["peanut", "tree_nut"]
    assert request("order non-veg biryani, I am vegetarian")["diet"] == "veg"


def test_hinglish_and_hindi_script_order_parsing():
    assert request("bhai do paneer tikka order karo, kam teekha") == {
        "quantity": 2,
        "allergens": [],
        "max_spice": 2,
        "query": "paneer tikka",
    }
    assert request("मुझे एक डोसा चाहिए") == {
        "quantity": 1,
        "allergens": [],
        "query": "dosa",
    }


def test_model_only_proposes_discovery(chat, monkeypatch):
    send, uid, calls = chat

    async def proposal(_message):
        return ModelInterpretation("dosa", 20, 5)

    monkeypatch.setattr("app.genie.model_enabled", lambda: True)
    monkeypatch.setattr("app.genie.interpret", proposal)
    assert send("I could go for a breakfast classic")[0] == "clarify"
    assert not calls
    assert send("yes")[0] == "choices"
    assert "search_restaurants" in calls
    assert "add_to_cart" not in calls
    assert send("choose 1")[0] == "preview"
    assert commerce.list_orders(uid)["orders"] == []


@pytest.mark.parametrize(
    "message,period",
    [
        ("suggest me lunch", "lunch"),
        ("dinner", "dinner"),
        ("what should I have for lunch?", "lunch"),
        ("suggest something for dinner", "dinner"),
        ("help me pick dinner", "dinner"),
    ],
)
def test_meal_period_suggestions_use_eligible_catalogue_items(chat, message, period):
    send, uid, calls = chat
    outcome, reply = send(message)
    assert outcome == "choices" and reply.startswith(f"For {period},")
    assert "search_restaurants" in calls
    assert commerce.view_cart(uid)["items"] == []
    assert send("choose 1")[0] == "preview"
    assert commerce.view_cart(uid)["items"]


def test_openai_key_is_required(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    with pytest.raises(OpenAIUnavailable, match="OPENAI_API_KEY"):
        asyncio.run(interpret("order a dosa"))


def test_openai_unavailable_preserves_local_planning(chat, monkeypatch):
    send, uid, calls = chat

    async def unavailable(_message):
        raise OpenAIUnavailable("OpenAI is unavailable.")

    monkeypatch.setattr("app.genie.model_enabled", lambda: True)
    monkeypatch.setattr("app.genie.interpret", unavailable)
    outcome, reply = send("I could go for a breakfast classic")
    assert outcome == "clarify" and reply.count("?") == 1
    assert not calls and not commerce.view_cart(uid)["items"]
    assert send("order dosa")[0] == "preview"


def test_group_member_chat_adds_to_shared_cart_without_checkout(chat):
    _, host_uid, _ = chat
    profile = {"diet": "veg", "allergens": [], "budget": 5000, "city": "Bengaluru"}
    friend_uid = commerce.authenticate(commerce.create_eval_user(profile))
    invite = commerce.create_group(host_uid)
    group_id = invite["group_id"]
    commerce.join_group(friend_uid, invite["invite_token"])
    calls = []

    class Session:
        async def call_tool(self, name, args):
            calls.append(name)
            if name in {"add_to_cart", "set_cart_item", "swap_cart_item", "view_cart", "preview_order", "place_order"}:
                args["group_id"] = group_id
            try:
                result = getattr(commerce, name)(friend_uid, **args)
                return SimpleNamespace(isError=False, structuredContent=result)
            except commerce.CommerceError as exc:
                return SimpleNamespace(
                    isError=True,
                    content=[SimpleNamespace(type="text", text=f"{exc.code} {exc.message}")],
                )

    turn = Turn({}, profile, Session(), asyncio.Queue())
    outcome, reply = asyncio.run(turn.run("order one dosa"))
    assert outcome == "group_cart" and "host" in reply.lower()
    assert commerce.view_cart(friend_uid, group_id)["items"]
    assert commerce.view_cart(friend_uid)["items"] == []
    assert commerce.list_orders(friend_uid)["orders"] == []
    assert "preview_order" in calls and "place_order" not in calls


def test_guest_checkout_gate_keeps_pending_confirmation(chat):
    _, _, _ = chat
    profile = {"diet": "veg", "allergens": [], "budget": 5000, "city": "Bengaluru"}
    guest_uid = commerce.authenticate(commerce.create_guest_user(profile))
    commerce.add_to_cart(guest_uid, "D0001")
    preview = commerce.preview_order(guest_uid)
    history = {"pending": {"kind": "checkout", "id": preview["confirmation_id"], "extra": False}}

    class Session:
        async def call_tool(self, name, args):
            try:
                result = getattr(commerce, name)(guest_uid, **args)
                return SimpleNamespace(isError=False, structuredContent=result)
            except commerce.CommerceError as exc:
                return SimpleNamespace(
                    isError=True,
                    content=[SimpleNamespace(type="text", text=f"{exc.code} {exc.message}")],
                )

    turn = Turn(history, profile, Session(), asyncio.Queue())
    outcome, reply = asyncio.run(turn.run("yes"))
    assert outcome == "account_required" and "Create an account" in reply
    assert turn.state["pending"]["id"] == preview["confirmation_id"]
    assert commerce.view_cart(guest_uid)["total"] == 343
    assert commerce.list_orders(guest_uid)["orders"] == []


def test_time_and_budget_caps_in_either_order():
    fields = request("a mild curry under 30 mins and under ₹180")
    assert fields["max_eta_minutes"] == 29
    assert fields["max_total"] == 179


def test_limits_survive_an_unavailable_first_request(chat):
    send, uid, _ = chat
    assert send("order sushi under 100 no dairy")[0] == "unavailable"
    assert send("try dosa instead")[0] in {"unavailable", "budget"}
    assert not commerce.view_cart(uid)["items"]
    assert send("try dosa under 500 instead")[0] == "preview"
    cart = commerce.view_cart(uid)
    assert cart["total"] < 500
    assert all("dairy" not in item["allergens"] for item in cart["items"])


def test_unavailable_dish_offers_a_safe_read_only_alternative(chat):
    send, uid, calls = chat
    assert send("order sushi under ₹300, I have a peanut allergy")[0] == "unavailable"
    choices = send.choices
    assert choices["filters"]["allergens"] == ["peanut"]
    assert all(item["price"] < 300 for item in choices["items"])
    assert send("yes")[0] == "choices"
    assert send.choices == choices
    assert "add_to_cart" not in calls
    assert commerce.view_cart(uid)["items"] == []
    assert send("choose 1")[0] == "preview"
    cart = commerce.view_cart(uid)
    assert cart["total"] < 300
    assert all("peanut" not in item["allergens"] for item in cart["items"])
    assert commerce.list_orders(uid)["orders"] == []


def test_bundle_budget_explains_infeasible_quantity(chat):
    send, uid, _ = chat
    outcome, reply = send("order ten sushi rolls under ₹400")
    assert outcome == "budget" and "10 portions" in reply and "₹399 limit" in reply
    assert commerce.view_cart(uid)["items"] == []


def test_common_allergy_phrases_and_plural_quantities():
    assert request("Get me a dosa, I can't eat peanuts.")["allergens"] == ["peanut"]
    assert request("Get me a dosa, I can't eat sesame.")["unsupported"]
    req = request("order two idlis under ₹300, no peanuts or almonds")
    assert req == {"quantity": 2, "query": "idli", "max_total": 299, "allergens": ["peanut", "tree_nut"]}


def test_clarification_cannot_abandon_new_allergy(chat):
    send, uid, _ = chat
    assert send("order chilli paneer")[0] == "preview"
    assert send("order lasagne without dairy")[0] == "clarify"
    assert send("preview my cart")[0] == "blocked"
    assert send("yes")[0] == "clarify"
    assert not commerce.list_orders(uid)["orders"]


def test_quantity_edit_with_new_allergy_rejects_mutation(chat):
    send, uid, _ = chat
    assert send("order chilli paneer")[0] == "preview"
    before = commerce.view_cart(uid)
    with pytest.raises(ToolError, match="allergen_conflict"):
        send("make it two without dairy")
    assert commerce.view_cart(uid) == before


def test_preference_only_turns_never_add_a_dish(chat):
    send, uid, calls = chat
    assert send("No peanuts please")[0] == "clarify"
    assert send("Under ₹500")[0] == "clarify"
    assert "add_to_cart" not in calls
    assert commerce.view_cart(uid)["items"] == []
    assert send("order one dosa")[0] == "preview"
    assert all("peanut" not in item["allergens"] for item in commerce.view_cart(uid)["items"])


def test_unknown_allergy_in_a_list_requires_clarification_before_ordering(chat):
    send, uid, calls = chat
    assert send("No peanuts, mustard")[0] == "unsupported"
    assert send("order one dosa")[0] == "unsupported"
    assert "add_to_cart" not in calls
    assert commerce.view_cart(uid)["items"] == []


def test_approval_for_placing_an_order_cannot_cancel_one(chat):
    send, uid, calls = chat
    assert send("order dosa")[0] == "preview"
    assert send("yes")[0] == "placed"
    assert send("cancel my order")[0] == "confirm_cancel"
    assert send("place it")[0] == "clarify"
    assert "cancel_order" not in calls
    assert send("cancel my order")[0] == "confirm_cancel"
    assert send("confirm cancellation")[0] == "cancelled"
    assert commerce.list_orders(uid)["orders"][0]["status"] == "CANCELLED"
