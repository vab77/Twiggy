"""Exercise cross-turn state and the agent's independent consent boundary."""

import asyncio
from types import SimpleNamespace

import pytest

from app import commerce
from app.genie import ToolError, Turn
from app.interpret import OpenAIUnavailable, interpret
from app.language import request


@pytest.fixture
def chat(tmp_path, monkeypatch):
    monkeypatch.setenv("TWIGGY_DB", str(tmp_path / "chat.sqlite3"))
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    commerce.initialize()
    async def no_interpret(_message):
        return None

    monkeypatch.setattr("app.genie.interpret", no_interpret)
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
    assert send("find a dosa")[0] == "recommend"
    assert not commerce.view_cart(uid)["items"]
    assert send("yes")[0] == "preview"
    assert commerce.view_cart(uid)["items"][0]["quantity"] == 2
    assert send("don't place this order")[0] == "declined"
    assert not commerce.list_orders(uid)["orders"]


@pytest.mark.parametrize(
    "text",
    [
        "paneer without mushrooms",
        "order paneer with sesame allergy",
        "a keto dinner under 300",
        "no peanuts and walnuts, order dosa",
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
        return "dosa"

    monkeypatch.setattr("app.genie.interpret", proposal)
    assert send("I could go for a breakfast classic")[0] == "clarify"
    assert not calls
    assert send("yes")[0] == "recommend"
    assert "search_restaurants" in calls
    assert "add_to_cart" not in calls
    assert send("yes")[0] == "preview"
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
    assert outcome == "recommend" and reply.startswith(f"For {period},")
    assert "search_restaurants" in calls
    assert commerce.view_cart(uid)["items"] == []
    assert send("yes")[0] == "preview"
    assert commerce.view_cart(uid)["items"]


def test_openai_key_is_required(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    with pytest.raises(OpenAIUnavailable, match="OPENAI_API_KEY"):
        asyncio.run(interpret("order a dosa"))


def test_openai_unavailable_stops_planning(chat, monkeypatch):
    send, uid, calls = chat

    async def unavailable(_message):
        raise OpenAIUnavailable("OpenAI is unavailable.")

    monkeypatch.setattr("app.genie.interpret", unavailable)
    outcome, reply = send("order dosa")
    assert outcome == "model_unavailable" and "OpenAI is unavailable" in reply
    assert not calls and not commerce.view_cart(uid)["items"]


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
    guest_uid = commerce.authenticate(commerce.create_eval_user(profile))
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
