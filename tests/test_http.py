"""Exercise the same auth and SDK transport dispatch paths used by remote clients."""
import itertools
import logging
import secrets
import sqlite3
from uuid import UUID

import pytest
from fastapi.testclient import TestClient

from app.main import app


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("TWIGGY_DB", str(tmp_path_factory.mktemp("api") / "commerce.sqlite3"))
        async def no_interpret(_message):
            return None

        mp.setattr("app.genie.interpret", no_interpret)
        with TestClient(app, base_url="http://127.0.0.1:8000") as session:
            yield session


def auth(client):
    res = client.post("/api/eval/token", json={"diet": "veg", "allergens": ["peanut"],
                                              "city": "Bengaluru", "budget": 500})
    assert res.status_code == 200
    assert set(res.json()) == {"token"}
    return {"Authorization": "Bearer " + res.json()["token"], "Accept": "application/json, text/event-stream"}


def registered_auth(client, profile=None):
    response = client.post("/api/auth/signup", json={
        "email": f"http-{secrets.token_hex(8)}@example.test",
        "password": "valid-password-123",
        "profile": profile or {"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500},
    })
    assert response.status_code == 201
    return {"Authorization": "Bearer " + response.json()["token"],
            "Accept": "application/json, text/event-stream"}


ids = itertools.count(1)


def rpc(client, headers, method, params):
    return client.post("/mcp", headers=headers, json={
        "jsonrpc": "2.0", "id": next(ids), "method": method, "params": params,
    })


def tool(client, headers, name, **arguments):
    response = rpc(client, headers, "tools/call", {"name": name, "arguments": arguments})
    response.raise_for_status()
    return response.json()["result"]


def test_health_probes_and_request_id(client, monkeypatch):
    ready = client.get("/healthz", headers={"X-Request-ID": "client-controlled"})
    assert ready.status_code == 200 and ready.headers["Cache-Control"] == "no-store"
    assert UUID(ready.headers["X-Request-ID"]).version == 4
    monkeypatch.setattr("app.main.catalogue_ready", lambda _db: False)
    assert client.get("/healthz").status_code == 503
    assert client.get("/livez").status_code == 200


def test_mcp_request_limit_is_per_authenticated_user(client, monkeypatch, caplog):
    monkeypatch.setattr("app.main.MCP_REQUESTS_PER_MINUTE", 1)
    caplog.set_level(logging.INFO, logger="uvicorn.error.twiggy")
    alice, bob = auth(client), auth(client)
    first = rpc(client, alice, "tools/list", {})
    denied = rpc(client, alice, "tools/list", {})
    assert first.status_code == 200 and denied.status_code == 429
    assert denied.headers["Retry-After"] == "60"
    assert denied.headers["X-Request-ID"] != first.headers["X-Request-ID"]
    assert f'request_id={denied.headers["X-Request-ID"]} route=/mcp method=POST status=429' in caplog.text
    assert rpc(client, bob, "tools/list", {}).status_code == 200


def test_storage_errors_are_sanitized_at_rest_and_mcp_boundaries(client, monkeypatch, caplog):
    def failed_storage(_uid, *, group_id=None):
        raise sqlite3.OperationalError("private SQLite error detail")

    headers = auth(client)
    monkeypatch.setattr("app.commerce.get_profile", failed_storage)
    monkeypatch.setattr("app.commerce.view_cart", failed_storage)
    rest = client.get("/api/me", headers=headers)
    assert rest.status_code == 503 and rest.headers["Retry-After"] == "1"
    assert rest.json()["code"] == "storage_unavailable"
    assert rest.headers["X-Request-ID"] in caplog.text
    result = tool(client, headers, "view_cart")
    assert result["isError"] and "storage_unavailable" in result["content"][0]["text"]
    assert "private SQLite error detail" not in rest.text + repr(result) + caplog.text


def test_remote_tool_contract_and_isolation(client):
    alice, bob = auth(client), auth(client)
    assert rpc(client, {}, "tools/list", {}).status_code == 401
    schema = rpc(client, alice, "tools/list", {}).json()["result"]["tools"]
    assert {"search_restaurants", "get_menu", "add_to_cart", "view_cart", "preview_order",
            "place_order", "track_order", "cancel_order"} <= {t["name"] for t in schema}
    assert all(t["inputSchema"]["type"] == "object" and t["outputSchema"]["properties"] for t in schema)
    assert tool(client, alice, "get_menu", restaurant_id="R001")["structuredContent"]["restaurant"]["id"] == "R001"
    assert tool(client, alice, "add_to_cart", dish_id="D0001")["structuredContent"]["total"] == 343
    assert tool(client, bob, "view_cart")["structuredContent"]["items"] == []
    preview = tool(client, alice, "preview_order")["structuredContent"]
    assert tool(client, bob, "place_order", confirmation_id=preview["confirmation_id"])["isError"]
    assert tool(client, alice, "place_order")["isError"]
    order = tool(client, alice, "place_order", confirmation_id=preview["confirmation_id"])["structuredContent"]
    assert order["total"] == 343
    assert tool(client, alice, "place_order", confirmation_id=preview["confirmation_id"])["isError"]
    assert tool(client, bob, "track_order", order_id=order["order_id"])["isError"]
    assert tool(client, alice, "track_order", order_id=order["order_id"])["structuredContent"]["status"] == "PLACED"
    assert tool(client, alice, "cancel_order", order_id=order["order_id"])["structuredContent"]["status"] == "CANCELLED"


def test_rest_filters_profile_and_revocation(client):
    headers = auth(client)
    results = client.get("/api/restaurants", headers=headers, params={"max_price": 200, "max_eta_minutes": 45})
    results.raise_for_status()
    hits = results.json()["restaurants"]
    assert hits
    assert all(d["price"] <= 200 and d["eta_minutes"] <= 45 for r in hits for d in r["matching_dishes"])
    assert client.post("/api/cart/items", headers=headers, json={"dish_id": "D0002"}).status_code >= 400
    assert client.patch("/api/me", headers=headers, json={"diet": "jain"}).json()["diet"] == "jain"
    assert client.post("/api/auth/logout", headers=headers).status_code == 204
    assert rpc(client, headers, "tools/list", {}).status_code == 401
    assert client.get("/api/me", headers=headers).status_code == 401


def test_full_catalogue_keeps_closed_and_ineligible_dishes_read_only(client):
    headers = auth(client)
    listing = client.get("/api/catalogue/restaurants", headers=headers)
    assert listing.status_code == 200
    restaurants = listing.json()["restaurants"]
    assert len(restaurants) == 120 and sum(row["dish_count"] for row in restaurants) == 3000
    assert sum(not row["is_open"] for row in restaurants) == 9
    matches = client.get("/api/catalogue/restaurants", headers=headers,
                         params={"city": "Bengaluru", "query": "Chettinad Chicken"}).json()["restaurants"]
    assert any(row["id"] == "R001" for row in matches)
    menu = client.get("/api/catalogue/restaurants/R001/menu", headers=headers).json()
    assert "description" not in menu["restaurant"]
    dishes = {dish["id"]: dish for dish in menu["dishes"]}
    assert len(dishes) == 25
    assert not dishes["D0001"]["unavailable_reason"]
    assert "diet" in dishes["D0002"]["unavailable_reason"]
    assert "peanut" in dishes["D0010"]["unavailable_reason"]
    closed = client.get("/api/catalogue/restaurants/R013/menu", headers=headers).json()
    assert closed["restaurant"]["is_open"] is False
    assert all(dish["unavailable_reason"] and dish["eta_minutes"] is None for dish in closed["dishes"])
    denied = client.post("/api/cart/items", headers=headers, json={"dish_id": closed["dishes"][0]["id"]})
    assert denied.json()["code"] == "restaurant_closed"
    remote = next(row for row in restaurants if row["city"] == "Pune" and row["is_open"])
    remote_menu = client.get(f"/api/catalogue/restaurants/{remote['id']}/menu", headers=headers).json()
    assert all(dish["unavailable_reason"] == "Delivery available in Pune." for dish in remote_menu["dishes"])
    assert client.get("/api/me", headers=headers).json()["city"] == "Bengaluru"
    assert client.get("/api/cart", headers=headers).json()["items"] == []


def test_guest_checkout_requires_signup_and_upgrade_keeps_cart(client):
    from app import commerce

    session = client.post("/api/auth/guest", json={
        "city": "Bengaluru", "diet": "veg", "allergens": ["peanut"], "budget": 500,
    })
    assert session.status_code == 200
    guest = {"Authorization": "Bearer " + session.json()["token"]}
    guest_uid = commerce.authenticate(guest["Authorization"].split(" ")[1])
    assert client.post("/api/cart/items", headers=guest, json={"dish_id": "D0001"}).status_code == 200
    preview = client.post("/api/orders/preview", headers=guest).json()
    denied = client.post("/api/orders", headers=guest,
                         json={"confirmation_id": preview["confirmation_id"]})
    assert denied.status_code == 403 and denied.json()["code"] == "account_required"
    denied_group = client.post("/api/groups", headers=guest)
    assert denied_group.status_code == 403 and denied_group.json()["code"] == "account_required"
    upgraded = client.post("/api/auth/signup", headers=guest, json={
        "email": "checkout-upgrade@example.test",
        "password": "valid-password-123",
        "profile": {"city": "Bengaluru", "diet": "veg", "allergens": ["peanut"], "budget": 500},
    })
    assert upgraded.status_code == 201
    registered = {"Authorization": "Bearer " + upgraded.json()["token"]}
    assert commerce.authenticate(upgraded.json()["token"]) == guest_uid
    assert client.get("/api/cart", headers=registered).json()["total"] == 343
    placed = client.post("/api/orders", headers=registered,
                         json={"confirmation_id": preview["confirmation_id"]})
    assert placed.status_code == 201 and placed.json()["total"] == 343


def test_group_order_routes_are_member_scoped(client):
    host, friend = registered_auth(client), auth(client)
    for headers in (host, friend):
        assert client.patch("/api/me", headers=headers, json={"budget": 1000}).status_code == 200
    assert client.post("/api/cart/items", headers=host, json={"dish_id": "D0001"}).status_code == 200
    created = client.post("/api/groups", headers=host)
    assert created.status_code == 200
    invite = created.json()
    group_id = invite["group_id"]
    joined = client.post("/api/groups/join", headers=friend, json={"invite_token": invite["invite_token"]})
    assert joined.status_code == 200 and joined.json()["group_id"] == group_id
    host_group = {**host, "X-Group-ID": group_id}
    friend_group = {**friend, "X-Group-ID": group_id}
    assert client.get("/api/cart", headers=host).json()["items"] == []
    assert client.post("/api/cart/items", headers=friend_group, json={"dish_id": "D0003"}).status_code == 200
    assert client.get("/api/cart", headers=host_group).json()["total"] == 686
    assert client.get("/api/cart", headers={**friend, "X-Group-ID": "unknown"}).status_code == 404
    assert client.post("/api/orders/preview", headers=friend_group).json()["code"] == "group_host_only"
    preview = client.post("/api/orders/preview", headers=host_group).json()
    assert client.post("/api/orders", headers=friend_group,
                       json={"confirmation_id": preview["confirmation_id"]}).status_code == 403
    order = client.post("/api/orders", headers=host_group,
                        json={"confirmation_id": preview["confirmation_id"]})
    assert order.status_code == 201 and order.json()["total"] == 686
    assert len(client.get("/api/orders", headers=host).json()["orders"]) == 1
    assert client.get("/api/orders", headers=friend).json()["orders"] == []
    assert client.delete(f"/api/groups/{group_id}", headers=host).status_code == 204


def test_context_suggestions_endpoint_uses_catalogue_and_weather(client, monkeypatch):
    async def weather(_lat, _lng):
        return {"temperature": 24, "weather_code": 61}

    monkeypatch.setattr("app.main.current_weather", weather)
    result = client.get("/api/suggestions", headers=auth(client))
    assert result.status_code == 200
    payload = result.json()
    assert payload["period"] in {"Breakfast", "Lunch", "Evening", "Dinner"}
    assert payload["weather"] == {"condition": "Rainy", "temperature": 24}
    assert {item["kind"] for item in payload["suggestions"]} == {"time", "weather"}
    assert all(item["price"] <= 500 for item in payload["suggestions"])


def test_origin_and_input_boundaries(client):
    headers = auth(client)
    headers["Origin"] = "https://unrelated.example"
    assert rpc(client, headers, "tools/list", {}).status_code == 403
    assert client.post("/api/chat", headers=headers, json={"message": "x" * 33000}).status_code == 413
    leaked = "invalid-login-secret"
    response = client.post("/api/auth/login", json={"email": {}, "password": leaked})
    assert response.status_code == 422 and leaked not in response.text


def test_chat_revision_and_interrupted_consent(client):
    from app import chat_store, commerce

    headers = auth(client)
    uid = commerce.authenticate(headers["Authorization"].split(" ")[1])
    lease, _ = chat_store.start(uid, "")
    rev_a = chat_store.finish(uid, lease, {"pending": {"kind": "suggest"}}, "find a dosa", "Add a dosa?")
    lease, _ = chat_store.start(uid, rev_a)
    rev_b = chat_store.finish(uid, lease, {"pending": {"kind": "suggest"}}, "find noodles", "Add noodles?")
    stale = client.post("/api/chat", headers=headers, json={"message": "yes", "seen_revision": rev_a})
    assert stale.status_code == 409 and stale.json()["code"] == "stale_conversation"
    assert client.get("/api/chat", headers=headers).json()["revision"] == rev_b
    lease, state = chat_store.start(uid, rev_b)
    assert state["pending"]["kind"] == "suggest"
    chat_store.release(uid, lease)  # Simulate the stream closing before finish.
    retry, state = chat_store.start(uid, rev_b)
    assert "pending" not in state
    chat_store.release(uid, retry)
