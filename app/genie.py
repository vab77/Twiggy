"""A bounded conversational agent. Every commerce operation uses remote MCP."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from contextlib import suppress
from typing import TypedDict

import httpx
from langgraph.graph import END, START, StateGraph
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from .interpret import OpenAIUnavailable, interpret, model_enabled
from .language import WORDS, normalize, quantity, request
from .policy import CommerceError, merge_constraints, restrictions, violation

log = logging.getLogger(__name__)
YES = {
    "yes",
    "yes please",
    "confirm",
    "haan",
    "ha",
    "ji haan",
    "yes confirm",
}
ORDER_APPROVAL = {"yes place it", "place it", "confirm order", "confirm the order"}
ACTION_APPROVALS = {
    "checkout": ORDER_APPROVAL,
    "high_value": ORDER_APPROVAL,
    "cancel": {"confirm cancellation", "yes cancel it", "yes cancel the order"},
    "suggest": {"add it", "add this", "add to cart"},
}
NO = {"no", "no thanks", "no thank you", "nahi", "stop", "never mind", "nevermind"}
HARD = {"diet", "allergens", "max_total", "max_eta_minutes"}
FILTER = {"diet", "allergens", "max_eta_minutes", "min_spice", "max_spice", "cuisine"}
SEARCH_LIMITS = HARD | {"min_spice", "max_spice"}
CHOICE = re.compile(r"(?:(?:choose|option) )?(\d{1,4})(?: please)?")
# Chat receives only these selected arguments. Checkout capabilities stay server-side.
TRACE_INPUTS = (
    "restaurant_id", "dish_id", "replacement_dish_id", "quantity",
    "cuisine", "diet", "allergens", "max_price", "max_total",
    "max_eta_minutes", "min_spice", "max_spice", "confirm_high_value", "include_all_dishes",
)
TRACE_BLOCKS = {
    "account_required": "Sign-in is required to place this order",
    "allergen_conflict": "The dish contains a restricted allergen",
    "budget_exceeded": "The cart exceeds the budget",
    "diet_conflict": "The dish conflicts with your diet",
    "empty_cart": "The cart is empty",
    "eta_limit": "The dish exceeds the delivery time limit",
    "group_host_only": "Only the group host can confirm",
    "high_value_confirmation_required": "A second confirmation is required",
    "high_value_not_armed": "The first confirmation is required",
    "invalid_confirmation": "A fresh preview is required",
    "mixed_restaurants": "The cart already has items from another restaurant",
    "price_limit": "The dish exceeds the price limit",
    "restaurant_closed": "The restaurant is closed",
    "stale_confirmation": "The cart changed after the preview",
    "too_late_to_cancel": "The order can no longer be cancelled",
    "unverified_dish": "The catalogue labels could not be verified",
}
MEAL_SUGGESTIONS = {
    "breakfast": ["dosa", "idli", "upma", "paratha"],
    "lunch": ["thali", "biryani", "dosa", "noodles"],
    "dinner": ["noodles", "thali", "dosa", "biryani"],
    "evening": ["chaat", "vada", "pav bhaji", "dabeli"],
}
MEAL_REQUEST = re.compile(
    r"^(?:(?:(?:please\s+)?(?:suggest|recommend|show|find|pick)(?:\s+me)?"
    r"(?:\s+(?:something|a meal|some food|some options?|some ideas?))?|give me|help me(?: pick)?)\s+(?:for\s+)?"
    r"|what(?:'s| is)\s+(?:good\s+)?(?:to eat\s+)?for\s+"
    r"|what\s+(?:should|can|could)\s+i\s+(?:have|eat)\s+for\s+"
    r"|(?:i'm|i am)\s+(?:hungry for|in the mood for)\s+)?"
    r"(breakfast|lunch|dinner|evening)(?:\s+(?:ideas?|options?|suggestions?))?(?:\s+please)?[?!.]?$"
)


class AgentState(TypedDict, total=False):
    turn: Turn
    raw_message: str
    message: str
    pending: dict
    outcome: str
    reply: str


class ToolError(Exception):
    pass


def line_list(cart: dict) -> str:
    return ", ".join(f"{i['quantity']} × {i['name']}" for i in cart["items"])


def choice_label(dish: dict) -> str:
    return f"{dish['name']} (₹{dish['price']}, {dish['eta_minutes']} min)"


def tool_summary(name: str, args: dict, data: dict) -> str:
    if "restaurants" in data:
        count = len(data["restaurants"])
        return f"{count} matching restaurant{'s' if count != 1 else ''}"
    if "dishes" in data:
        count = len(data["dishes"])
        return f"{count} matching {'dishes' if count != 1 else 'dish'}"
    if "order_id" in data:
        return "Order " + data["status"].replace("_", " ").lower()
    if "orders" in data:
        count = len(data["orders"])
        return f"{count} recent order{'s' if count != 1 else ''}"
    if "items" in data:
        count = sum(item["quantity"] for item in data["items"])
        if name in {"add_to_cart", "set_cart_item", "swap_cart_item"}:
            dish_id = args.get("replacement_dish_id") or args.get("dish_id")
            line = next((item for item in data["items"] if item["dish_id"] == dish_id), None)
            if line:
                return f"{line['quantity']} × {line['name']} · ₹{data['total']} cart"
            if name == "set_cart_item" and args["quantity"] == 0:
                return f"Item removed · ₹{data['total']} cart"
        return f"{count} in cart · ₹{data['total']}"
    return "Complete"


class Turn:
    def __init__(self, state, profile, session, events):
        self.state = dict(state)
        self.profile = profile
        self.session = session
        self.events = events
        self.cart = None
        self.order = None
        self.choices = None
        self.model_attempted = False
        self.model_usage = {"prompt_tokens": 0, "completion_tokens": 0}
        self.tool_count = 0

    async def call(self, name, **args):
        self.tool_count += 1
        metadata = dict(type="tool", call_id=self.tool_count, name=name)
        display = {**(args.get("constraints") or {}), **args}
        inputs = {key: display[key] for key in TRACE_INPUTS if display.get(key) is not None}
        start = time.perf_counter()
        await self.events.put(dict(metadata, status="start", summary="", inputs=inputs))
        try:
            result = await self.session.call_tool(name, args)
            if result.isError:
                reason = next((c.text for c in result.content if c.type == "text"), "Request declined")
                raise ToolError(reason[:600])
            data = result.structuredContent
            if data is None:
                data = json.loads(next(c.text for c in result.content if c.type == "text"))
            data = data.get("result", data)
            if data.get("error"):
                raise ToolError(str(data["error"])[:600])
            summary = tool_summary(name, args, data)
        except ToolError as exc:
            summary = next(
                (TRACE_BLOCKS[word] for word in re.findall(r"[a-z_]+", str(exc)) if word in TRACE_BLOCKS),
                "The tool rejected the request",
            )
            await self.events.put(dict(metadata, status="blocked", summary=summary))
            raise
        except Exception:
            await self.events.put(dict(metadata, status="failed", summary="Tool result could not be verified"))
            raise
        await self.events.put(dict(metadata, status="done", summary=summary,
                                  elapsed_ms=round((time.perf_counter() - start) * 1000)))
        return data

    def remember_limits(self, req, *, tighten=False):
        saved = self.state.get("limits", {})
        fresh = {key: value for key, value in req.items() if key in HARD}
        # A new explicit cap replaces the earlier conversational amount. The
        # commerce service still enforces all caps attached to an existing cart.
        saved = {
            key: value
            for key, value in saved.items()
            if tighten or key not in {"max_total", "max_eta_minutes"} or key not in fresh
        }
        try:
            self.state["limits"] = merge_constraints(saved, fresh)
        except CommerceError as exc:
            raise ToolError(exc.message) from None

    async def preview(self):
        try:
            preview = await self.call("preview_order")
        except ToolError as exc:
            if "group_host_only" in str(exc):
                self.cart = await self.call("view_cart")
                if not self.cart["items"]:
                    return "clarify", "The shared cart is empty. What would you like to add?"
                return "group_cart", (
                    f"Added to the shared cart: {line_list(self.cart)}. "
                    f"Shared total ₹{self.cart['total']}. The host will review and confirm the order."
                )
            if "empty_cart" not in str(exc):
                raise
            self.cart = await self.call("view_cart")
            return "clarify", "Your cart is empty. What would you like to eat?"
        self.cart = {
            k: v
            for k, v in preview.items()
            if k in ("items", "restaurant_id", "restaurant_name", "total", "eta_minutes")
        }
        rules = restrictions(self.profile, self.state.get("limits"))
        if self.cart["total"] > rules["max_total"] or any(
            violation(item, rules) for item in self.cart["items"]
        ):
            return (
                "blocked",
                "Your cart conflicts with your latest limits. Which item would you like to remove?",
            )
        self.state["pending"] = {
            "kind": "checkout",
            "id": preview["confirmation_id"],
            "extra": preview["requires_extra_confirmation"],
        }
        text = (
            f"{line_list(self.cart)} from {self.cart['restaurant_name']}. "
            f"Total ₹{self.cart['total']} · estimated delivery {self.cart['eta_minutes']} minutes. "
            "Shall I place this order?"
        )
        if preview["requires_extra_confirmation"]:
            text += " Above ₹2,000, I’ll ask for a second confirmation."
        return "preview", text

    async def consent(self, pending):
        kind = pending.get("kind")
        if kind in {"checkout", "high_value"}:
            try:
                self.order = await self.call(
                    "place_order", confirmation_id=pending["id"], confirm_high_value=kind == "high_value"
                )
            except ToolError as exc:
                if "account_required" in str(exc):
                    self.state["pending"] = pending
                    self.cart = await self.call("view_cart")
                    return (
                        "account_required",
                        "Create an account or sign in to place this order. Your cart is saved; after signing in, confirm again.",
                    )
                if (
                    kind == "checkout"
                    and pending["extra"]
                    and any(
                        hint in str(exc).lower()
                        for hint in ("high_value", "high value", "second confirmation", "confirm again")
                    )
                ):
                    self.state["pending"] = {**pending, "kind": "high_value"}
                    self.cart = await self.call("view_cart")
                    return (
                        "high_value",
                        f"Please confirm once more. Place this ₹{self.cart['total']} order?",
                    )
                if any(code in str(exc) for code in ("invalid_confirmation", "stale_confirmation")):
                    self.cart = await self.call("view_cart")
                    return (
                        "clarify",
                        "That preview expired or the cart changed. Say “review my cart” for a fresh preview.",
                    )
                raise
            self.state["last_order"] = self.order["order_id"]
            self.state.pop("limits", None)
            self.cart = await self.call("view_cart")
            return (
                "placed",
                f"Order {self.order['order_id']} is placed. Estimated delivery in {self.order['eta_minutes']} minutes.",
            )
        if kind == "cancel":
            self.order = await self.call("cancel_order", order_id=pending["id"])
            return "cancelled", f"Order {self.order['order_id']} is cancelled."
        if kind == "suggest":
            await self.add(pending["req"], pending["dish_id"])
            return await self.preview()
        if kind == "choices":
            return self.offer_choices(pending)
        if kind == "alternative":
            return await self.select(pending["req"], browse=True)
        if kind == "interpret":
            return await self.select(pending["req"], browse=True)
        return "clarify", "There's no active confirmation. Say “review my cart” or tell me what you'd like to order."

    async def add(self, req, dish_id):
        await self.call(
            "add_to_cart",
            dish_id=dish_id,
            quantity=req["quantity"],
            constraints={k: v for k, v in req.items() if k in HARD},
        )

    def offer_choices(self, pending, prompt="Choose a dish or reply with its option number."):
        self.state["pending"] = pending
        self.choices = {"items": pending["items"], "quantity": pending["req"]["quantity"]}
        if "filters" in pending:
            self.choices["filters"] = pending["filters"]
        return "choices", f"{pending['intro']} {prompt}"

    async def select(self, req, browse=False, period=None, *,
                     allow_alternatives=True, alternative_for=None, changed_filters=()):
        req = {**req, **self.state.get("limits", {})}
        self.cart = await self.call("view_cart")
        count = req["quantity"]
        if not 1 <= count <= 99:
            return "clarify", "How many portions would you like, from 1 to 99?"
        if browse:
            self.state["pending"] = {"kind": "refine", "req": req, "period": period}
        budget = min(self.profile.get("budget", 2000), req.get("max_total", 1000000))
        available = budget - self.cart["total"]
        filters = {k: v for k, v in req.items() if k in FILTER and v != [] and v is not None}
        query = req.get("restaurant") or req.get("query")
        if query:
            filters["query"] = query
        if available <= 0:
            return (
                "budget",
                f"Your cart has reached the ₹{budget} limit. Would you like to remove an item?",
            )

        def eligible(r, restaurant=None):
            return (
                r["is_open"]
                and (not self.cart["items"] or r["id"] == self.cart["restaurant_id"])
                and (not restaurant or restaurant == r["name"].casefold())
            )

        per_serving = available // count
        active_filters = None
        if browse:
            active_rules = restrictions(self.profile, {k: v for k, v in req.items() if k in SEARCH_LIMITS})
            active_filters = {
                **active_rules, "city": self.profile["city"], "max_price": per_serving,
                "dish": req.get("query"), "cuisine": req.get("cuisine"), "meal": period,
                "restaurant": req.get("restaurant") or self.cart.get("restaurant_name"),
                "changed": changed_filters,
            }
        completeness = {"limit": 120, "include_all_dishes": True} if browse else {}
        search = await self.call("search_restaurants", **filters, **completeness, max_price=per_serving)
        candidates = []
        terms = MEAL_SUGGESTIONS[period] if period else [req["query"]] if req.get("query") else []
        for r in search["restaurants"]:
            if not eligible(r, req.get("restaurant")):
                continue
            dishes = r["matching_dishes"]
            if req.get("query") and req.get("restaurant"):
                menu_filters = {k: v for k, v in filters.items() if k not in {"query", "cuisine"}}
                menu = await self.call(
                    "get_menu",
                    restaurant_id=r["id"],
                    query=req["query"],
                    max_price=per_serving,
                    **menu_filters,
                )
                dishes = menu["dishes"]
            candidates.extend((d, r) for d in dishes if not terms or any(term in d["name"].casefold() for term in terms))
        if not candidates:
            # Distinguish unavailable dishes from an unaffordable serving count.
            # Never use these unconstrained matches to mutate the cart.
            if not alternative_for and (count > 1 or req.get("max_total") is not None):
                other = await self.call("search_restaurants", **filters)
                totals = [
                    r["min_price"] * count + self.cart["total"]
                    for r in other["restaurants"]
                    if eligible(r, req.get("restaurant"))
                ]
                if totals and min(totals) > budget:
                    return "budget", (
                        f"The lowest matching total I found is ₹{min(totals)}, above your ₹{budget} limit. "
                        "Would you like fewer portions or a different dish?"
                    )
            named = req.get("restaurant") or req.get("query") or req.get("cuisine")
            if (named or period) and allow_alternatives:
                if count > 1:
                    alternative_filters = {k: v for k, v in filters.items() if k not in {"query", "cuisine"}}
                    options = await self.call("search_restaurants", **alternative_filters)
                    minimum = min(
                        (r["min_price"] for r in options["restaurants"] if eligible(r)),
                        default=None,
                    )
                    if minimum is not None and minimum > per_serving:
                        total = minimum * count + self.cart["total"]
                        return "budget", (
                                f"I couldn't find an eligible match for {named or period}. Even the cheapest eligible "
                            f"option for {count} portions brings the total to ₹{total}, above your ₹{budget} limit. "
                            "Would you like to try fewer portions?"
                        )
                alternative = {k: v for k, v in req.items() if k not in {"restaurant", "query", "cuisine"}}
                return await self.select(
                    alternative, browse=True, allow_alternatives=False, alternative_for=named or period,
                )
            if browse:
                self.choices = {"items": [], "quantity": count, "filters": active_filters}
            if alternative_for:
                return "unavailable", (
                    f"I couldn't find an eligible match for {alternative_for} or any alternatives within your "
                    "current limits. What else would you like to try?"
                )
            return "unavailable", (
                "I couldn't find an eligible match with your current cart, diet, "
                "allergen and delivery preferences. Would you like a different dish?"
            )
        candidates.sort(key=lambda p: (-p[0]["rating"], p[0]["price"], p[0]["eta_minutes"], p[0]["id"]))
        dish, rest = candidates[0]
        prefix = f"For {period}, " if period else ""
        if browse and (len(candidates) > 1 or not allow_alternatives):
            items = [
                {"dish_id": d["id"], "name": d["name"], "restaurant": r["name"],
                 "price": d["price"], "eta_minutes": d["eta_minutes"], "rating": d["rating"]}
                for d, r in candidates
            ]
            noun = "dish matches" if len(items) == 1 else "dishes match"
            intro = f"{prefix}{len(items)} {noun} your preferences."
            if alternative_for:
                noun = "alternative" if len(items) == 1 else "alternatives"
                intro = (f"I couldn't find an eligible match for {alternative_for}. "
                         f"I found {len(items)} {noun} within your current limits.")
            outcome, reply = self.offer_choices({
                "kind": "choices", "items": items, "req": req, "period": period,
                "intro": intro, "filters": active_filters,
            })
            return ("unavailable" if alternative_for else outcome), reply
        if browse:
            self.state["pending"] = {"kind": "suggest", "dish_id": dish["id"], "req": req}
            return (
                "recommend",
                f"{prefix}{choice_label(dish)} from {rest['name']} fits. Add {count} to your cart?",
            )
        await self.add(req, dish["id"])
        return await self.preview()

    async def edit(self, msg, action):
        self.cart = await self.call("view_cart")
        if not self.cart["items"]:
            return "clarify", "Your cart is empty. Which dish did you mean?"
        source = re.split(r"\s+(?:for|with|to)\s+", msg, maxsplit=1)[0]
        names = set(source.split()) - {"the", "swap", "remove", "change", "replace"}
        matching = [i for i in self.cart["items"] if set(i["name"].lower().split()) & names]
        if len(matching) == 1:
            item = matching[0]
        elif len(self.cart["items"]) == 1 and (
            re.match(r"make (?:it|that) ", msg)
            or not names
            or names.issubset({"it", "this", "that", "dish", "please", "set", "quantity"})
        ):
            item = self.cart["items"][0]
        else:
            return "clarify", f"Which cart item do you mean? You have {line_list(self.cart)}."
        if action == "swap":
            target = re.split(r"\s+(?:for|with|to)\s+", msg, maxsplit=1)
            if len(target) == 1:
                return "clarify", f"What would you like instead of {item['name']}?"
            req = request(target[1])
            if req.get("unsupported") or req.get("uncertain") or any(req.get(k) for k in HARD):
                return (
                    "clarify",
                    "For new dietary, allergy or spending limits, update your profile before swapping. What dish would you prefer?",
                )
            args = {k: v for k, v in req.items() if k in ("query", "min_spice", "max_spice")}
            if "less spic" in target[1]:
                args["max_spice"] = item["spice_level"] - 1
                if args["max_spice"] < 0:
                    return (
                        "unavailable",
                        "This dish already has the lowest spice level. Would you like a different dish?",
                    )
            if not args:
                return "clarify", "Which dish or spice level would you prefer?"
            limits = self.state.get("limits", {})
            args.update({k: v for k, v in limits.items() if k in FILTER})
            remaining = (
                min(self.profile["budget"], limits.get("max_total", self.profile["budget"]))
                - self.cart["total"]
                + item["line_total"]
            )
            if remaining <= 0:
                return (
                    "budget",
                    "A replacement cannot fit this cart within your limit. Would you like to remove an item?",
                )
            args["max_price"] = remaining // item["quantity"]
            menu = await self.call("get_menu", restaurant_id=item["restaurant_id"], **args)
            choices = [
                d for d in menu["dishes"] if d["id"] != item["dish_id"] and d["name"] != item["name"]
            ]
            if not choices:
                return (
                    "unavailable",
                    "I couldn't find a matching replacement at this restaurant. What else sounds good?",
                )
            await self.call(
                "swap_cart_item",
                dish_id=item["dish_id"],
                replacement_dish_id=choices[0]["id"],
                constraints=self.state.get("limits"),
            )
        else:
            count = 0
            if action == "quantity":
                m = re.search(rf"\b({WORDS})\b", msg)
                if not m:
                    return "clarify", "How many portions should your cart contain?"
                count = quantity(m[1])
            await self.call(
                "set_cart_item",
                dish_id=item["dish_id"],
                quantity=count,
                constraints=self.state.get("limits") if count else None,
            )
        return await self.preview()

    async def run(self, message):
        result = await _AGENT_GRAPH.ainvoke({"turn": self, "raw_message": message})
        return result["outcome"], result["reply"]

    async def model_suggestion(self, message):
        if not model_enabled():
            return None
        self.model_attempted = True
        try:
            result = await interpret(message)
        except OpenAIUnavailable:
            return None
        self.model_usage = {
            "prompt_tokens": result.prompt_tokens,
            "completion_tokens": result.completion_tokens,
        }
        return result.suggestion

    async def plan(self, message, msg, pending):
        if msg in {"use my saved profile only", "start a new search", "start over"}:
            self.state.pop("limits", None)
            self.state.pop("unverified", None)
            return "clarify", "I’ll use your saved profile for the next search. What would you like?"
        if re.fullmatch(r"(?:(?:can|could) you )?(?:view|show|see|what's in|what is in) (?:me )?(?:my |the )?cart", msg):
            self.cart = await self.call("view_cart")
            if not self.cart["items"]:
                return "cart", "Your cart is empty."
            return "cart", f"Your cart holds {line_list(self.cart)}. Total ₹{self.cart['total']}."
        req = request(msg)
        if req.get("unsupported"):
            self.state["unverified"] = True
        if req.get("max_total", 0) < 0:
            return "budget", "There are no meals within that amount. What budget should I search with?"
        more_choices = msg in {"all", "more", "show all", "show more", "list all"} or re.search(
            r"\b(?:all|more|other)\b.*\b(?:options|choices|matches|dishes|category)\b", msg
        )
        refinements = {k: v for k, v in req.items() if k in SEARCH_LIMITS and v not in ([], None)}
        refine = (
            pending.get("kind") in {"suggest", "choices", "refine"}
            and bool(refinements or more_choices)
            and not req.keys() & {"query", "restaurant", "cuisine", "unsupported", "uncertain", "compound"}
            and not re.search(r"\b(?:order|checkout|cancel|swap|replace|switch|remove|delete|make|set|change|"
                              r"breakfast|lunch|dinner|evening)\b|\b(?:cart|preview)\b", msg)
        )
        self.remember_limits(req, tighten=refine)
        if re.search(r"\b(?:unless|only if|provided that|if)\b", msg):
            return "clarify", "What exact dish and limits should I use for the search?"
        if self.state.get("unverified"):
            return "unsupported", (
                "I can't verify one of your dietary restrictions from this catalogue. "
                "To use only the restrictions in your saved profile, say “start a new search”."
            )
        choice = CHOICE.fullmatch(msg)
        if choice:
            if pending.get("kind") != "choices":
                return "clarify", "Ask me to show a dish or cuisine before choosing an option."
            index = int(choice[1]) - 1
            items = pending["items"]
            if not 0 <= index < len(items):
                return self.offer_choices(pending, f"Choose a number from 1 to {len(items)}.")
            await self.add(pending["req"], items[index]["dish_id"])
            return await self.preview()
        if re.search(r"\b(?:track|status|where is|where's|cancel)\b", msg):
            match = re.search(r"\btg-[a-f0-9]{16}\b", msg)
            order_id = match[0].upper() if match else self.state.get("last_order")
            if not order_id:
                return "clarify", "Which order ID would you like me to look up?"
            self.order = await self.call("track_order", order_id=order_id)
            if "cancel" in msg and self.order["status"] in {"ACCEPTED", "PLACED"}:
                self.state["pending"] = {"kind": "cancel", "id": order_id}
                return "confirm_cancel", f"Cancel order {order_id} for ₹{self.order['total']}?"
            return "status", f"Order {order_id} is {self.order['status'].lower().replace('_', ' ')}."
        if re.search(r"\b(?:usual|order again|last order again|repeat my order)\b", msg):
            history = await self.call("list_orders")
            past = next((order for order in history["orders"] if order["status"] != "CANCELLED"), None)
            if past is None:
                return "clarify", "You haven't ordered here yet. What would you like today?"
            if len(past["items"]) != 1:
                return (
                    "clarify",
                    f"Your last order had {line_list(past)}. Which dish would you like today?",
                )
            old = past["items"][0]
            # Re-run discovery so current dietary and restaurant rules apply.
            return await self.select(
                {
                    "query": old["name"].lower(),
                    "quantity": old["quantity"],
                    "restaurant": past["restaurant_name"].lower(),
                },
                browse=True,
            )
        if re.match(r"(?:swap|replace|switch)\b", msg):
            return await self.edit(msg, "swap")
        if re.match(r"(?:remove|delete)\b", msg):
            return await self.edit(msg, "remove")
        if re.match(r"(?:make (?:it|that)|set .*?(?: to|quantity)|change .*? to)\b", msg):
            m = re.fullmatch(rf"make (?:it|that) ({WORDS})(?: please)?", msg)
            if pending.get("kind") in {"suggest", "choices"} and m:
                return await self.select(
                    {**pending["req"], "quantity": quantity(m[1])}, browse=True, period=pending.get("period")
                )
            result = await self.edit(msg, "quantity")
            if m and result[0] == "clarify" and self.cart and not self.cart["items"]:
                self.state["pending"] = {"kind": "need_dish", "quantity": quantity(m[1])}
            return result
        if re.search(r"\b(?:preview|checkout|check out|review my cart|place (?:my|the) order)\b", msg):
            return await self.preview()
        if pending.get("kind") == "need_dish" and req["quantity"] == 1:
            req["quantity"] = pending["quantity"]
        if refine:
            prior = {k: v for k, v in pending["req"].items() if k in SEARCH_LIMITS}
            applied = merge_constraints(prior, refinements)
            before = restrictions(self.profile, prior)
            after = restrictions(self.profile, applied)
            changed = [key for key in refinements if before.get(key) != after.get(key)]
            return await self.select(
                {**pending["req"], **applied}, browse=True, period=pending.get("period"),
                allow_alternatives=False, changed_filters=changed,
            )
        if req.get("uncertain") and not req.get("unsupported"):
            return (
                "clarify",
                "Could you restate the dish and any dietary, price or delivery limits for this search?",
            )
        if req.get("compound"):
            return "clarify", "Let's choose one dish at a time. Which would you like to start with?"
        has_preferences = req["allergens"] or bool(req.keys() & (HARD - {"allergens"} | {"min_spice", "max_spice"}))
        if has_preferences and not (
            req.keys() & {"query", "restaurant", "cuisine"}
            or re.search(r"\b(?:order|get|find|recommend|suggest|show|something|meal|food|breakfast|lunch|dinner|snack)\b", msg)
        ):
            return "clarify", "I'll keep those preferences in mind. What dish or cuisine would you like?"
        if not (set(req) - {"quantity", "allergens"}) and not req["allergens"]:
            meal_match = MEAL_REQUEST.fullmatch(msg)
            if meal_match:
                return await self.select(req, browse=True, period=meal_match[1])
            model_idea = await self.model_suggestion(message)
            if model_idea:
                interpreted = request(model_idea)
                self.state["pending"] = {"kind": "interpret", "req": interpreted}
                return "clarify", f"Would you like me to search for {model_idea} using your saved profile?"
            return "clarify", "What dish, cuisine or spice level are you in the mood for?"
        dish = req.get("query", "")
        cuisine = req.get("cuisine", "").casefold()
        browse = bool(
            re.match(r"(?:please )?(?:(?:can|could) you )?(?:find|recommend|suggest|show|list|what|which|all|every)\b", msg)
            or re.search(r"\b(?:options|choices|varieties)\b", msg)
            or msg in {dish, dish + "s", cuisine}
        )
        return await self.select(req, browse=browse)


async def _prepare_turn(state: AgentState):
    turn = state["turn"]
    return {
        "message": normalize(state["raw_message"]).strip(" .!?"),
        "pending": turn.state.pop("pending", {}),
    }


def _route_turn(state: AgentState):
    message = state["message"]
    pending = state["pending"]
    if message in YES or message in ACTION_APPROVALS.get(pending.get("kind"), ()):
        return "consent"
    if message in NO or re.search(
        r"\b(?:do not|don.t|dont|never) (?:place|order|add|confirm|cancel)\b", message
    ):
        return "decline"
    return "plan"


async def _consent_node(state: AgentState):
    outcome, reply = await state["turn"].consent(state["pending"])
    return {"outcome": outcome, "reply": reply}


async def _decline_node(state: AgentState):
    reply = (
        "Okay. Your cart is available if you want to edit it later."
        if state["message"] in NO
        else "Okay. Your cart and orders are available to review."
    )
    return {"outcome": "declined", "reply": reply}


async def _plan_node(state: AgentState):
    outcome, reply = await state["turn"].plan(
        state["raw_message"], state["message"], state["pending"]
    )
    return {"outcome": outcome, "reply": reply}


def _build_agent_graph():
    graph = StateGraph(AgentState)
    graph.add_node("prepare", _prepare_turn)
    graph.add_node("consent", _consent_node)
    graph.add_node("decline", _decline_node)
    graph.add_node("plan", _plan_node)
    graph.add_edge(START, "prepare")
    graph.add_conditional_edges("prepare", _route_turn, {
        "consent": "consent", "decline": "decline", "plan": "plan",
    })
    graph.add_edge("consent", END)
    graph.add_edge("decline", END)
    graph.add_edge("plan", END)
    return graph.compile()


_AGENT_GRAPH = _build_agent_graph()


async def stream_turn(message: str, state: dict, token: str, mcp_url: str, profile: dict, group_id=None):
    """Emit trace and reply as SSE-ready events; done.state is server-only."""
    if state.get("group_id") != group_id:
        # A proposal or approval for one cart must not transfer to another.
        state = {"last_order": state["last_order"]} if "last_order" in state else {}
    state = {**state, "group_id": group_id}
    events = asyncio.Queue(maxsize=32)

    async def produce():
        turn = None
        outcome, reply = (
            "error",
            "The ordering service couldn't complete this request. Please review your cart before trying again.",
        )
        try:
            async with (
                asyncio.timeout(60),
                httpx.AsyncClient(
                    headers={"Authorization": f"Bearer {token}", **({"X-Group-ID": group_id} if group_id else {})},
                    timeout=12, trust_env=False
                ) as http,
            ):
                async with streamable_http_client(mcp_url, http_client=http) as (reader, writer, _):
                    async with ClientSession(reader, writer) as session:
                        await session.initialize()
                        turn = Turn(state, profile, session, events)
                        try:
                            outcome, reply = await turn.run(message)
                        except ToolError as e:
                            outcome = "blocked"
                            reply = str(e).split("Error executing tool ", 1)[-1]
        except Exception:
            log.exception("Genie turn failed")
        # Sentence chunks are ready-to-render text. Tool events have already
        # streamed while the corresponding tool calls were in flight.
        for part in re.findall(r".{1,55}(?:\s+|$)|\S+\s*", reply):
            await events.put({"type": "delta", "text": part})
        await events.put(
            dict(
                type="done",
                outcome=outcome,
                can_find_alternative=bool(turn and turn.state.get("pending", {}).get("kind") == "alternative"),
                state=turn.state if turn else {k: v for k, v in state.items() if k != "pending"},
                planner="model_assisted" if turn and turn.model_attempted else "deterministic",
                model_usage=turn.model_usage if turn else {"prompt_tokens": 0, "completion_tokens": 0},
                cart=turn.cart if turn else None,
                choices=turn.choices if turn else None,
                order=turn.order if turn else None,
            )
        )

    task = asyncio.create_task(produce())
    try:
        while True:
            event = await events.get()
            yield event
            if event["type"] == "done":
                break
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task
