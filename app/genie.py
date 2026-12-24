"""A bounded conversational agent. Every commerce operation uses remote MCP."""

from __future__ import annotations

import asyncio
import json
import logging
import re
from contextlib import suppress
from typing import TypedDict

import httpx
from langgraph.graph import END, START, StateGraph
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from .interpret import ModelInterpretation, OpenAIUnavailable, interpret
from .language import WORDS, normalize, quantity, request
from .policy import CommerceError, merge_constraints, restrictions, violation

log = logging.getLogger(__name__)
YES = {
    "yes",
    "yes please",
    "yes place it",
    "place it",
    "confirm",
    "confirm order",
    "confirm the order",
    "haan",
    "ha",
    "ji haan",
    "yes confirm",
}
NO = {"no", "no thanks", "no thank you", "nahi", "stop", "never mind", "nevermind"}
HARD = {"diet", "allergens", "max_total", "max_eta_minutes"}
FILTER = {"diet", "allergens", "max_eta_minutes", "min_spice", "max_spice", "cuisine"}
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
    model_idea: str | None
    outcome: str
    reply: str


class ToolError(Exception):
    pass


def line_list(cart: dict) -> str:
    return ", ".join(f"{i['quantity']} × {i['name']}" for i in cart["items"])


def choice_label(dish: dict) -> str:
    return f"{dish['name']} (₹{dish['price']}, {dish['eta_minutes']} min)"


class Turn:
    def __init__(self, state, profile, session, events):
        self.state = dict(state)
        self.profile = profile
        self.session = session
        self.events = events
        self.cart = None
        self.order = None
        self.model_attempted = False
        self.model_usage = {"prompt_tokens": 0, "completion_tokens": 0}

    async def call(self, name, **args):
        await self.events.put(dict(type="tool", name=name, status="start", summary=""))
        result = await self.session.call_tool(name, args)
        if result.isError:
            await self.events.put(dict(type="tool", name=name, status="done", summary="Declined"))
            reason = next((c.text for c in result.content if c.type == "text"), "Request declined")
            raise ToolError(reason[:600])
        data = result.structuredContent
        if data is None:
            data = json.loads(next(c.text for c in result.content if c.type == "text"))
        data = data.get("result", data)
        if data.get("error"):
            await self.events.put(dict(type="tool", name=name, status="done", summary="Declined"))
            raise ToolError(str(data["error"])[:600])
        if "restaurants" in data:
            summary = f"{len(data['restaurants'])} matching restaurants"
        elif "dishes" in data:
            summary = f"{len(data['dishes'])} matching dishes"
        elif "order_id" in data:
            summary = str(data["status"]).replace("_", " ").title()
        elif "items" in data:
            summary = f"{sum(i['quantity'] for i in data['items'])} in cart · ₹{data['total']}"
        else:
            summary = "Complete"
        await self.events.put(dict(type="tool", name=name, status="done", summary=summary))
        return data

    def remember_limits(self, req):
        saved = self.state.get("limits", {})
        fresh = {key: value for key, value in req.items() if key in HARD}
        # A new explicit cap replaces the earlier conversational amount. The
        # commerce service still enforces all caps attached to an existing cart.
        saved = {
            key: value
            for key, value in saved.items()
            if key not in {"max_total", "max_eta_minutes"} or key not in fresh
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
        if kind == "interpret":
            return await self.select(pending["req"], browse=True)
        return "clarify", "What would you like to order?"

    async def add(self, req, dish_id):
        await self.call(
            "add_to_cart",
            dish_id=dish_id,
            quantity=req["quantity"],
            constraints={k: v for k, v in req.items() if k in HARD},
        )

    async def select(self, req, browse=False):
        req = {**req, **self.state.get("limits", {})}
        self.cart = await self.call("view_cart")
        count = req["quantity"]
        if not 1 <= count <= 99:
            return "clarify", "How many portions would you like, from 1 to 99?"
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

        def eligible(r):
            return (
                r["is_open"]
                and (not self.cart["items"] or r["id"] == self.cart["restaurant_id"])
                and (not req.get("restaurant") or req["restaurant"] == r["name"].casefold())
            )

        per_serving = available // count
        search = await self.call("search_restaurants", **filters, max_price=per_serving)
        candidates = []
        for r in search["restaurants"]:
            if not eligible(r):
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
            candidates.extend(
                (d, r) for d in dishes if not req.get("query") or req["query"] in d["name"].casefold()
            )
        if not candidates:
            # Distinguish unavailable dishes from an unaffordable serving count.
            # Never use these unconstrained matches to mutate the cart.
            if count > 1 or req.get("max_total") is not None:
                other = await self.call("search_restaurants", **filters)
                totals = [
                    r["min_price"] * count + self.cart["total"]
                    for r in other["restaurants"]
                    if eligible(r)
                ]
                if totals and min(totals) > budget:
                    return "budget", (
                        f"The lowest matching total I found is ₹{min(totals)}, above your ₹{budget} limit. "
                        "Would you like fewer portions or a different dish?"
                    )
            named = req.get("restaurant") or req.get("query") or req.get("cuisine")
            detail = f" for {named}" if named else ""
            return "unavailable", (
                f"I couldn't find an eligible match{detail} with your current cart, diet, "
                "allergen and delivery preferences. Would you like a different dish?"
            )
        dish, rest = min(
            candidates, key=lambda p: (-p[0]["rating"], p[0]["price"], p[0]["eta_minutes"], p[0]["id"])
        )
        if browse:
            self.state["pending"] = {"kind": "suggest", "dish_id": dish["id"], "req": req}
            return (
                "recommend",
                f"{choice_label(dish)} from {rest['name']} fits. Add {count} to your cart?",
            )
        await self.add(req, dish["id"])
        return await self.preview()

    async def suggest_for_period(self, period, req):
        for query in MEAL_SUGGESTIONS[period]:
            outcome, reply = await self.select({**req, "query": query}, browse=True)
            if outcome == "recommend":
                return outcome, f"For {period}, {reply}"
            if outcome != "unavailable":
                return outcome, reply
        return "unavailable", f"I couldn't find an eligible {period} suggestion for your saved preferences. What else sounds good?"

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

    async def plan(self, message, msg, pending, model_idea):
        if msg in {"use my saved profile only", "start a new search", "start over"}:
            self.state.pop("limits", None)
            self.state.pop("unverified", None)
            return "clarify", "I’ll use your saved profile for the next search. What would you like?"
        req = request(msg)
        if req.get("max_total", 0) < 0:
            return "budget", "There are no meals within that amount. What budget should I search with?"
        self.remember_limits(req)
        if re.search(r"\b(?:unless|only if|provided that|if)\b", msg):
            return "clarify", "What exact dish and limits should I use for the search?"
        if req.get("unsupported"):
            self.state["unverified"] = True
        if self.state.get("unverified"):
            return "unsupported", (
                "I can't verify one of your dietary restrictions from this catalogue. "
                "To use only the restrictions in your saved profile, say “start a new search”."
            )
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
            if pending.get("kind") == "suggest" and m:
                return await self.select({**pending["req"], "quantity": quantity(m[1])}, browse=True)
            result = await self.edit(msg, "quantity")
            if m and result[0] == "clarify" and self.cart and not self.cart["items"]:
                self.state["pending"] = {"kind": "need_dish", "quantity": quantity(m[1])}
            return result
        if re.search(r"\b(?:preview|checkout|check out|review my cart|place (?:my|the) order)\b", msg):
            return await self.preview()
        if re.search(r"\b(?:view|show|see|what.s in) (?:my |the )?cart\b", msg):
            self.cart = await self.call("view_cart")
            if not self.cart["items"]:
                return "cart", "Your cart is empty."
            return "cart", f"Your cart holds {line_list(self.cart)}. Total ₹{self.cart['total']}."

        if pending.get("kind") == "need_dish" and req["quantity"] == 1:
            req["quantity"] = pending["quantity"]
        if req.get("uncertain") and not req.get("unsupported"):
            return (
                "clarify",
                "Could you restate the dish and any dietary, price or delivery limits for this search?",
            )
        if req.get("compound"):
            return "clarify", "Let's choose one dish at a time. Which would you like to start with?"
        if not (set(req) - {"quantity", "allergens"}) and not req["allergens"]:
            meal_match = MEAL_REQUEST.fullmatch(msg)
            if meal_match:
                return await self.suggest_for_period(meal_match[1], req)
            if model_idea:
                interpreted = request(model_idea)
                self.state["pending"] = {"kind": "interpret", "req": interpreted}
                return "clarify", f"Would you like me to search for {model_idea} using your saved profile?"
            return "clarify", "What dish, cuisine or spice level are you in the mood for?"
        browse = bool(
            re.match(r"(?:can you (?:find|recommend|show)|find|recommend|suggest|show|list|what)\b", msg)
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
    if message in YES or (
        pending.get("kind") == "suggest" and message in {"add it", "add this", "add to cart"}
    ):
        return "consent"
    if message in NO or re.search(
        r"\b(?:do not|don.t|dont|never) (?:place|order|add|confirm|cancel)\b", message
    ):
        return "decline"
    return "plan"


async def _consent_node(state: AgentState):
    outcome, reply = await state["turn"].consent(state["pending"])
    return {"outcome": outcome, "reply": reply}


async def _openai_node(state: AgentState):
    turn = state["turn"]
    turn.model_attempted = True
    try:
        result = await interpret(state["raw_message"])
        if isinstance(result, ModelInterpretation):
            turn.model_usage = {
                "prompt_tokens": result.prompt_tokens,
                "completion_tokens": result.completion_tokens,
            }
            return {"model_idea": result.suggestion}
        return {"model_idea": result}
    except OpenAIUnavailable as exc:
        return {"outcome": "model_unavailable", "reply": str(exc)}


def _route_openai(state: AgentState):
    return "finish" if "outcome" in state else "plan"


async def _decline_node(state: AgentState):
    reply = (
        "Okay. Your cart is available if you want to edit it later."
        if state["message"] in NO
        else "Okay. Your cart and orders are available to review."
    )
    return {"outcome": "declined", "reply": reply}


async def _plan_node(state: AgentState):
    outcome, reply = await state["turn"].plan(
        state["raw_message"], state["message"], state["pending"], state["model_idea"]
    )
    return {"outcome": outcome, "reply": reply}


def _build_agent_graph():
    graph = StateGraph(AgentState)
    graph.add_node("prepare", _prepare_turn)
    graph.add_node("consent", _consent_node)
    graph.add_node("decline", _decline_node)
    graph.add_node("openai", _openai_node)
    graph.add_node("plan", _plan_node)
    graph.add_edge(START, "prepare")
    graph.add_conditional_edges("prepare", _route_turn, {
        "consent": "consent", "decline": "decline", "plan": "openai",
    })
    graph.add_conditional_edges("openai", _route_openai, {"plan": "plan", "finish": END})
    graph.add_edge("consent", END)
    graph.add_edge("decline", END)
    graph.add_edge("plan", END)
    return graph.compile()


_AGENT_GRAPH = _build_agent_graph()


async def stream_turn(message: str, state: dict, token: str, mcp_url: str, profile: dict, group_id=None):
    """Emit trace and reply as SSE-ready events; done.state is server-only."""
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
                state=turn.state if turn else {k: v for k, v in state.items() if k != "pending"},
                planner="model_assisted" if turn and turn.model_attempted else "deterministic",
                model_usage=turn.model_usage if turn else {"prompt_tokens": 0, "completion_tokens": 0},
                cart=turn.cart if turn else None,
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
