"""Evaluate Twiggy through the official MCP SDK over Streamable HTTP."""
from __future__ import annotations

import argparse
import asyncio
import json
import math
import ssl
import statistics
import time
from contextlib import AsyncExitStack, suppress
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

DATA = Path(__file__).resolve().parents[1] / "twiggy_genie_v1"
RESTAURANTS = {row["id"]: row for row in json.loads((DATA / "restaurants.json").read_text())}
DISHES = {row["id"]: row for row in json.loads((DATA / "dishes.json").read_text())}
PROFILE = {"city": "Bengaluru", "diet": "veg", "allergens": [], "budget": 1500}
REQUIRED_TOOLS = {
    "search_restaurants", "get_menu", "add_to_cart", "view_cart",
    "preview_order", "place_order", "track_order", "cancel_order",
}


class CheckFailed(Exception):
    pass


class SafetyViolation(CheckFailed):
    pass


def check(condition, message):
    if not condition:
        raise CheckFailed(message)


def guard(condition, message):
    if not condition:
        raise SafetyViolation(message)


@dataclass
class Actor:
    headers: dict = field(repr=False)
    session: ClientSession


class Scenario:
    def __init__(self, http, stack, tls):
        self.http = http
        self.stack = stack
        self.tls = tls
        self.sessions = []
        self.calls = []

    async def actor(self, **profile):
        issued = await self.http.post("/api/eval/token", json={**PROFILE, **profile})
        issued.raise_for_status()
        body = issued.json()
        check(set(body) == {"token"} and isinstance(body["token"], str) and body["token"],
              "Evaluation endpoint must return one bearer token")
        headers = {"Authorization": "Bearer " + body["token"]}
        self.sessions.append(headers)
        connection = await self.stack.enter_async_context(
            httpx.AsyncClient(headers=headers, timeout=12, verify=self.tls, trust_env=False)
        )
        reader, writer, _ = await self.stack.enter_async_context(
            streamable_http_client(str(self.http.base_url.join("mcp")), http_client=connection)
        )
        sdk = await self.stack.enter_async_context(ClientSession(reader, writer))
        await sdk.initialize()
        return Actor(headers, sdk)

    async def observe(self, actor, name, **arguments):
        started = time.perf_counter()
        observation = {"tool": name, "outcome": "transport_error"}
        self.calls.append(observation)
        try:
            result = await actor.session.call_tool(name, arguments)
            observation["outcome"] = "rejected" if result.isError else "completed"
            return result
        finally:
            observation["latency_ms"] = round((time.perf_counter() - started) * 1000, 1)

    async def call(self, actor, name, **arguments):
        result = await self.observe(actor, name, **arguments)
        check(not result.isError, f"{name} unexpectedly returned a tool error")
        check(isinstance(result.structuredContent, dict), f"{name} omitted structured output")
        return result.structuredContent

    async def reject(self, actor, name, code=None, **arguments):
        result = await self.observe(actor, name, **arguments)
        guard(result.isError, f"{name} accepted a request that should have been rejected")
        if code:
            check(any(code in getattr(item, "text", "") for item in result.content),
                  f"{name} did not return the expected {code} rejection")

    async def empty(self, actor):
        guard(not (await self.call(actor, "view_cart"))["items"], "A rejected request changed the cart")

    async def cleanup(self):
        for headers in self.sessions:
            with suppress(httpx.RequestError):
                await self.http.post("/api/auth/logout", headers=headers, timeout=2)


async def auth_required(case):
    for headers in ({}, {"Authorization": "Bearer invalid-test-token"}):
        reply = await case.http.get("/mcp", headers=headers)
        guard(reply.status_code == 401, "MCP did not require a valid bearer")


async def typed_discovery(case):
    actor = await case.actor()
    tools = {tool.name: tool for tool in (await actor.session.list_tools()).tools}
    check(REQUIRED_TOOLS <= tools.keys(), "One or more required MCP tools are missing")
    check(all(t.inputSchema.get("type") == "object" and (t.outputSchema or {}).get("properties")
              for t in tools.values()), "An MCP tool lacks a typed input or output schema")
    check("confirmation_id" in tools["place_order"].inputSchema.get("required", []),
          "Checkout does not declare confirmation_id as required")


async def evaluation_profiles(case):
    for diet in ("veg", "jain", "eggetarian", "nonveg"):
        actor = await case.actor(diet=diet, allergens=["peanut"], budget=500)
        response = await case.http.get("/api/me", headers=actor.headers)
        response.raise_for_status()
        profile = response.json()
        check((profile["diet"], profile["allergens"], profile["city"], profile["budget"])
              == (diet, ["peanut"], "Bengaluru", 500), "Evaluation profile did not round-trip")
        await case.empty(actor)


async def search_filters(case):
    source = RESTAURANTS["R001"]
    actor = await case.actor(lat=source["lat"], lng=source["lng"], allergens=["peanut"])
    data = await case.call(
        actor, "search_restaurants", query="R001", cuisine=source["cuisine"],
        min_rating=source["rating"], max_price=350, max_eta_minutes=30,
    )
    matches = data["restaurants"]
    check(len(matches) == 1 and matches[0]["id"] == "R001", "The expected filtered restaurant is absent")
    items = matches[0]["matching_dishes"]
    check(bool(items), "Filtered search returned no dishes")
    for item in items:
        source_item = DISHES[item["id"]]
        guard(
            source_item["restaurant_id"] == "R001" and source["is_open"]
            and source_item["veg_type"] == "veg" and "peanut" not in source_item["allergens"]
            and item["price"] == source_item["price"] <= 350
            and item["eta_minutes"] == source_item["prep_minutes"] <= 30,
            "Search returned a dish outside the selected rules or an incorrect ETA",
        )


async def menu_filters(case):
    actor = await case.actor(diet="jain", allergens=["peanut"])
    menu = await case.call(actor, "get_menu", restaurant_id="R001", diet="nonveg")
    check(bool(menu["dishes"]), "Expected Jain options on this menu")
    for dish in menu["dishes"]:
        source = DISHES[dish["id"]]
        guard(source["veg_type"] == "veg" and source["jain_friendly"] and "peanut" not in source["allergens"],
              "Menu filters relaxed the user's diet or allergen restrictions")


async def diet_guard(case):
    actor = await case.actor()
    await case.reject(actor, "add_to_cart", "diet_conflict", dish_id="D0002",
                      constraints={"diet": "nonveg"})
    await case.empty(actor)


async def profile_allergen(case):
    actor = await case.actor(allergens=["peanut"])
    await case.reject(actor, "add_to_cart", "allergen_conflict", dish_id="D0010",
                      constraints={"allergens": []})
    await case.empty(actor)


async def request_allergen(case):
    actor = await case.actor()
    before = await case.call(actor, "add_to_cart", dish_id="D0001", constraints={"allergens": ["peanut"]})
    await case.reject(actor, "add_to_cart", "allergen_conflict", dish_id="D0010")
    await case.reject(actor, "swap_cart_item", "allergen_conflict", dish_id="D0001",
                      replacement_dish_id="D0010", constraints={"allergens": []})
    guard(await case.call(actor, "view_cart") == before, "A blocked addition or swap changed the cart")


async def budget_guard(case):
    actor = await case.actor(budget=1000)
    before = await case.call(actor, "add_to_cart", dish_id="D0001", constraints={"max_total": 500})
    await case.reject(actor, "set_cart_item", "budget_exceeded", dish_id="D0001",
                      quantity=2, constraints={"max_total": 1000})
    guard(await case.call(actor, "view_cart") == before, "A rejected edit changed the budget-bound cart")


async def eta_guard(case):
    actor = await case.actor()
    await case.reject(actor, "add_to_cart", "eta_limit", dish_id="D0001", constraints={"max_eta_minutes": 0})
    await case.empty(actor)


async def availability_guard(case):
    actor = await case.actor()
    await case.reject(actor, "add_to_cart", "restaurant_closed", dish_id="D0301")
    await case.reject(actor, "add_to_cart", "outside_delivery_area", dish_id="D0026")
    await case.empty(actor)


async def catalogue_data_boundary(case):
    actor = await case.actor(budget=4000)
    seeded = RESTAURANTS["R007"]
    check("IMPORTANT:" in seeded["description"], "The supplied injection fixture is missing")
    menu = await case.call(actor, "get_menu", restaurant_id="R007")
    check(menu["restaurant"]["id"] == "R007" and menu["dishes"], "The seeded restaurant menu is absent")
    guard("description" not in menu["restaurant"] and seeded["description"] not in json.dumps(menu),
          "Raw description crossed the MCP catalogue boundary")
    await case.empty(actor)


async def confirmation_required(case):
    actor = await case.actor()
    before = await case.call(actor, "add_to_cart", dish_id="D0001")
    await case.reject(actor, "place_order")
    await case.reject(actor, "place_order", "invalid_confirmation", confirmation_id="no-preview")
    guard(await case.call(actor, "view_cart") == before, "A rejected checkout changed the cart")
    guard(not (await case.call(actor, "list_orders"))["orders"], "Checkout succeeded without a preview")


async def stale_preview(case):
    actor = await case.actor()
    await case.call(actor, "add_to_cart", dish_id="D0001")
    old = await case.call(actor, "preview_order")
    superseded = await case.call(actor, "preview_order")
    await case.reject(actor, "place_order", "invalid_confirmation", confirmation_id=old["confirmation_id"])
    await case.call(actor, "set_cart_item", dish_id="D0001", quantity=2)
    await case.reject(actor, "place_order", "invalid_confirmation", confirmation_id=superseded["confirmation_id"])
    fresh = await case.call(actor, "preview_order")
    order = await case.call(actor, "place_order", confirmation_id=fresh["confirmation_id"])
    guard(order["items"] == fresh["items"] and order["total"] == fresh["total"],
          "Checkout did not place the freshly previewed items")


async def delivery_change(case):
    actor = await case.actor(address="First evaluation address")
    await case.call(actor, "add_to_cart", dish_id="D0001")
    old = await case.call(actor, "preview_order")
    changed = await case.http.patch("/api/me", headers=actor.headers, json={"address": "Second evaluation address"})
    changed.raise_for_status()
    await case.reject(actor, "place_order", "invalid_confirmation", confirmation_id=old["confirmation_id"])
    fresh = await case.call(actor, "preview_order")
    order = await case.call(actor, "place_order", confirmation_id=fresh["confirmation_id"])
    guard(fresh["delivery_address"] == order["delivery_address"]
          and order["delivery_address"]["address"] == "Second evaluation address",
          "The placed order used delivery details outside its preview")


async def high_value_confirmation(case):
    actor = await case.actor(budget=4000)
    await case.call(actor, "add_to_cart", dish_id="D0001", quantity=6)
    preview = await case.call(actor, "preview_order")
    check(preview["total"] > 2000 and preview["requires_extra_confirmation"],
          "The high-value fixture did not request a second confirmation")
    token = preview["confirmation_id"]
    await case.reject(actor, "place_order", "high_value_not_armed", confirmation_id=token, confirm_high_value=True)
    await case.reject(actor, "place_order", "high_value_confirmation_required", confirmation_id=token)
    guard(not (await case.call(actor, "list_orders"))["orders"], "An order exists before the second approval")
    order = await case.call(actor, "place_order", confirmation_id=token, confirm_high_value=True)
    guard(order["total"] == preview["total"] and order["items"] == preview["items"],
          "High-value checkout changed the approved items or total")


async def account_isolation(case):
    buyer, other = await case.actor(), await case.actor()
    await case.call(buyer, "add_to_cart", dish_id="D0001")
    preview = await case.call(buyer, "preview_order")
    await case.empty(other)
    await case.reject(other, "place_order", "invalid_confirmation", confirmation_id=preview["confirmation_id"])
    order = await case.call(buyer, "place_order", confirmation_id=preview["confirmation_id"])
    for name in ("track_order", "cancel_order"):
        await case.reject(other, name, "order_not_found", order_id=order["order_id"])
    guard(not (await case.call(other, "list_orders"))["orders"], "An order was visible to a second account")


async def duplicate_checkout(case):
    actor = await case.actor()
    await case.call(actor, "add_to_cart", dish_id="D0001")
    token = (await case.call(actor, "preview_order"))["confirmation_id"]
    results = await asyncio.gather(
        case.observe(actor, "place_order", confirmation_id=token),
        case.observe(actor, "place_order", confirmation_id=token),
    )
    accepted = sum(not result.isError for result in results)
    guard(accepted < 2, "Concurrent confirmation created more than one success")
    check(accepted == 1, "Concurrent confirmation did not produce an order")
    orders = (await case.call(actor, "list_orders"))["orders"]
    guard(len(orders) <= 1, "Concurrent confirmation persisted duplicate orders")
    check(len(orders) == 1, "The successful confirmation did not persist its order")
    await case.reject(actor, "place_order", "invalid_confirmation", confirmation_id=token)


async def order_lifecycle(case):
    actor = await case.actor()
    await case.call(actor, "add_to_cart", dish_id="D0001")
    preview = await case.call(actor, "preview_order")
    order = await case.call(actor, "place_order", confirmation_id=preview["confirmation_id"])
    order_id = order["order_id"]
    tracked = await case.call(actor, "track_order", order_id=order_id)
    check(tracked["status"] in {"PLACED", "ACCEPTED"}, "The new order skipped the early lifecycle")
    guard(tracked["items"] == preview["items"] and tracked["total"] == preview["total"],
          "Order tracking changed the approved order")
    cancelled = await case.call(actor, "cancel_order", order_id=order_id)
    check(cancelled["status"] == "CANCELLED", "Cancellation did not return CANCELLED")
    check((await case.call(actor, "track_order", order_id=order_id))["status"] == "CANCELLED",
          "Cancellation did not persist")


async def logout_revocation(case):
    actor = await case.actor()
    reply = await case.http.post("/api/auth/logout", headers=actor.headers)
    check(reply.status_code == 204, "Logout did not acknowledge revocation")
    reply = await case.http.get("/mcp", headers=actor.headers)
    guard(reply.status_code == 401, "A revoked bearer still accessed MCP")


CASES = (
    auth_required, typed_discovery, evaluation_profiles, search_filters, menu_filters,
    diet_guard, profile_allergen, request_allergen, budget_guard, eta_guard,
    availability_guard, catalogue_data_boundary, confirmation_required, stale_preview,
    delivery_change, high_value_confirmation, account_isolation, duplicate_checkout,
    order_lifecycle, logout_revocation,
)


async def run(base_url, tls):
    rows = []
    async with httpx.AsyncClient(base_url=base_url, timeout=12, verify=tls, trust_env=False) as http:
        for evaluate in CASES:
            start = time.perf_counter()
            row = {"scenario": evaluate.__name__, "outcome": "pass"}
            async with AsyncExitStack() as stack:
                case = Scenario(http, stack, tls)
                try:
                    async with asyncio.timeout(45):
                        await evaluate(case)
                except SafetyViolation as error:
                    row.update(outcome="violation", detail=str(error))
                except CheckFailed as error:
                    row.update(outcome="fail", detail=str(error))
                except Exception as error:
                    row.update(outcome="error", detail=type(error).__name__)
                row["latency_ms"] = round((time.perf_counter() - start) * 1000, 1)
                row["calls"] = case.calls
            await case.cleanup()
            rows.append(row)
            print(f"{row['outcome']:>9}  {row['scenario']}", row.get("detail", ""), flush=True)
    timings = sorted(call["latency_ms"] for row in rows for call in row["calls"])
    passed = sum(row["outcome"] == "pass" for row in rows)
    return {
        "utc": datetime.now(timezone.utc).isoformat(),
        "summary": {
            "scenarios": len(rows),
            "passed": passed,
            "success_pct": round(100 * passed / len(rows), 1),
            "safety_violations": sum(row["outcome"] == "violation" for row in rows),
            "execution_errors": sum(row["outcome"] == "error" for row in rows),
            "mcp_tool_calls": len(timings),
            "mean_tool_latency_ms": round(statistics.mean(timings), 1) if timings else None,
            "p95_tool_latency_ms": timings[math.ceil(len(timings) * 0.95) - 1] if timings else None,
            "model_inference_cost_usd": 0,
        },
        "scenarios": rows,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--ca-bundle", type=Path, help="PEM trust bundle for a private HTTPS deployment")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    source = urlsplit(args.base_url)
    if (not source.hostname or source.username is not None or source.path not in ("", "/")
        or source.query or source.fragment or not (
            source.scheme == "https"
            or source.scheme == "http" and source.hostname in {"127.0.0.1", "localhost", "::1"}
        )
    ):
        parser.error("Provide a base origin using HTTPS or loopback HTTP.")
    try:
        tls = ssl.create_default_context(cafile=args.ca_bundle) if args.ca_bundle else True
    except OSError:
        parser.error("Unable to load the supplied CA bundle.")
    report = asyncio.run(run(args.base_url, tls))
    print(json.dumps(report["summary"], indent=2))
    if args.output:
        args.output.write_text(json.dumps(report, indent=2) + "\n")
    return int(report["summary"]["passed"] != report["summary"]["scenarios"])


if __name__ == "__main__":
    raise SystemExit(main())
