"""Exercise the same auth and SDK transport dispatch paths used by remote clients."""
import itertools

import pytest
from fastapi.testclient import TestClient

from app.main import app


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("TWIGGY_DB", str(tmp_path_factory.mktemp("api") / "commerce.sqlite3"))
        with TestClient(app, base_url="http://127.0.0.1:8000") as session:
            yield session


def auth(client):
    res = client.post("/api/eval/token", json={"diet": "veg", "allergens": ["peanut"],
                                              "city": "Bengaluru", "budget": 500})
    assert res.status_code == 200
    return {"Authorization": "Bearer " + res.json()["token"], "Accept": "application/json, text/event-stream"}


ids = itertools.count(1)


def rpc(client, headers, method, params):
    return client.post("/mcp", headers=headers, json={
        "jsonrpc": "2.0", "id": next(ids), "method": method, "params": params,
    })


def tool(client, headers, name, **arguments):
    response = rpc(client, headers, "tools/call", {"name": name, "arguments": arguments})
    response.raise_for_status()
    return response.json()["result"]


def test_remote_tool_contract_and_isolation(client):
    alice, bob = auth(client), auth(client)
    assert rpc(client, {}, "tools/list", {}).status_code == 401
    schema = rpc(client, alice, "tools/list", {}).json()["result"]["tools"]
    assert len(schema) >= 8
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
