"""Same-origin web, commerce and MCP entry points."""
import asyncio
import json
import logging
import os
import sqlite3
import time
from collections import OrderedDict, deque
from contextlib import asynccontextmanager
from datetime import datetime
from uuid import uuid4
from zoneinfo import ZoneInfo

import anyio
import httpx
from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response, StreamingResponse
from mcp.server.transport_security import RequestBodyLimitMiddleware
from starlette.concurrency import run_in_threadpool
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.routing import Route
from starlette.staticfiles import StaticFiles

from . import chat_store, commerce as c
from .db import ROOT, catalogue_ready, transaction
from .mcp_server import mcp_http, origin, server
from .schemas import (AddItem, Cart, Catalogue, CatalogueMenu, ChatInput, Checkout,
                      Diet, EditItem, GroupJoin, Login, Menu, Order, Orders, Preview,
                      Profile, ProfileUpdate, Rating, RestaurantId, SearchResult, ShortText, Signup)

log = logging.getLogger("uvicorn.error.twiggy")
SSE_HEADERS = {"Cache-Control": "no-store", "X-Accel-Buffering": "no"}
INTERNAL_MCP = f"http://127.0.0.1:{int(os.getenv('PORT', '8000'))}/mcp"
MCP_REQUESTS_PER_MINUTE = 120
POST_LIMITS = {
    "/api/eval/token": (100, 60), "/api/auth/guest": (100, 60), "/api/auth/signup": (12, 60),
    "/api/auth/login": (24, 60), "/api/chat": (240, 60), "/api/groups": (12, 60), "/api/groups/join": (30, 60),
}


@asynccontextmanager
async def lifespan(application):
    application.state.ready = False
    c.initialize()
    chat_store.initialize()
    async with server.session_manager.run():
        application.state.ready = True
        try:
            yield
        finally:
            application.state.ready = False


app = FastAPI(title="Twiggy Commerce", version="1.0.0", lifespan=lifespan, redoc_url=None, docs_url=None)
app.add_middleware(RequestBodyLimitMiddleware, max_body_size=32_768)
allowed_hosts = ["localhost", "127.0.0.1", "[::1]"]
if origin:
    from urllib.parse import urlsplit
    allowed_hosts.append(urlsplit(origin).hostname)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=allowed_hosts)


def error(exc):
    headers = {"WWW-Authenticate": 'Bearer realm="twiggy"'} if exc.status == 401 else {}
    return JSONResponse({"code": exc.code, "message": exc.message}, status_code=exc.status, headers=headers)


@app.exception_handler(c.CommerceError)
async def commerce_error(request, exc):
    return error(exc)


@app.exception_handler(RequestValidationError)
async def invalid_request(request, exc):
    # Never echo submitted credentials or tokens in validation errors.
    fields = [".".join(str(p) for p in entry["loc"]) for entry in exc.errors()]
    return JSONResponse({"code": "invalid_request", "message": "Check these fields: " + ", ".join(fields[:8])}, 422)


def storage_unavailable():
    return JSONResponse(
        {"code": "storage_unavailable", "message": "Storage is temporarily unavailable. Please try again."},
        503, headers={"Cache-Control": "no-store", "Retry-After": "1"},
    )


@app.exception_handler(sqlite3.Error)
async def storage_error(request, exc):
    log.warning("storage_unavailable request_id=%s error=%s", request.state.request_id, type(exc).__name__)
    return storage_unavailable()


def bearer(request):
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    return token if scheme.lower() == "bearer" else ""


def user(request: Request):
    return c.authenticate(bearer(request))


def active_group(request: Request, uid=Depends(user)):
    return c.authorize_group(uid, request.headers.get("x-group-id"))


# A bounded per-IP limiter for public account issuance, login and chat.
# Uvicorn trusts forwarded addresses only from the configured reverse proxy.
windows = OrderedDict()
weather_cache = OrderedDict()


async def current_weather(lat, lng):
    key = (round(lat, 1), round(lng, 1))
    now = time.monotonic()
    cached = weather_cache.get(key)
    if cached and now - cached[0] < 900:
        weather_cache.move_to_end(key)
        return cached[1]
    try:
        async with httpx.AsyncClient(timeout=2.5, trust_env=False) as client:
            response = await client.get(
                "https://api.open-meteo.com/v1/forecast",
                params={"latitude": key[0], "longitude": key[1],
                        "current": "temperature_2m,weather_code", "timezone": "Asia/Kolkata"},
            )
            response.raise_for_status()
            current = response.json()["current"]
            result = {"temperature": float(current["temperature_2m"]),
                      "weather_code": int(current["weather_code"])}
    except (httpx.HTTPError, KeyError, TypeError, ValueError):
        return None
    weather_cache[key] = (now, result)
    weather_cache.move_to_end(key)
    while len(weather_cache) > 256:
        weather_cache.popitem(last=False)
    return result


def limited(identity, bucket, limit, seconds):
    key = (identity, bucket)
    now = time.monotonic()
    window = windows.setdefault(key, deque())
    windows.move_to_end(key)
    if len(windows) > 8192:
        windows.popitem(last=False)
    while window and window[0] <= now - seconds:
        window.popleft()
    if len(window) >= limit:
        return True
    window.append(now)
    return False


def rate_limited():
    return JSONResponse({"code": "rate_limited", "message": "Please try again in a minute."}, 429,
                        headers={"Retry-After": "60"})


async def dispatch(request, call_next):
    path = request.url.path
    ip = request.client.host if request.client else "unknown"
    if request.method == "POST" and path in POST_LIMITS and limited(ip, path, *POST_LIMITS[path]):
        return rate_limited()
    if path.rstrip("/") == "/mcp":
        try:
            uid = await run_in_threadpool(c.authenticate, bearer(request))
            if request.method == "POST" and limited(uid, "/mcp", MCP_REQUESTS_PER_MINUTE, 60):
                return rate_limited()
            request.state.uid = uid
            request.state.group_id = await run_in_threadpool(c.authorize_group, uid, request.headers.get("x-group-id"))
        except c.CommerceError as exc:
            return error(exc)
        except sqlite3.Error as exc:
            return await storage_error(request, exc)
    return await call_next(request)


@app.middleware("http")
async def protect(request, call_next):
    start = time.monotonic()
    request.state.request_id = uuid4().hex
    path = request.url.path
    response = await dispatch(request, call_next)
    response.headers["X-Request-ID"] = request.state.request_id
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
        "connect-src 'self'; frame-ancestors 'none'; object-src 'none'; base-uri 'none'; form-action 'self'")
    if path.startswith(("/api", "/mcp")):
        response.headers["Cache-Control"] = "no-store"
        route = "/mcp" if path.rstrip("/") == "/mcp" else getattr(request.scope.get("route"), "path", "unmatched")
        log.info("request request_id=%s route=%s method=%s status=%s headers_ms=%d",
                 request.state.request_id, route, request.method, response.status_code,
                 round((time.monotonic() - start) * 1000))
    return response


@app.get("/livez")
def live():
    return JSONResponse({"status": "ok"}, headers={"Cache-Control": "no-store"})


@app.get("/healthz")
def health(request: Request):
    if not getattr(request.app.state, "ready", False):
        return JSONResponse({"status": "unavailable"}, 503, headers={"Cache-Control": "no-store"})
    with transaction() as db:
        if not catalogue_ready(db):
            return JSONResponse({"status": "unavailable"}, 503, headers={"Cache-Control": "no-store"})
    return JSONResponse({"status": "ok"}, headers={"Cache-Control": "no-store"})


@app.post("/api/eval/token")
def eval_token(profile: Profile):
    return {"token": c.create_eval_user(profile.model_dump())}


@app.post("/api/auth/guest")
def guest_token(profile: Profile):
    return {"token": c.create_guest_user(profile.model_dump())}


@app.post("/api/auth/signup", status_code=201)
def signup(form: Signup, request: Request):
    guest_uid = c.authenticate(bearer(request)) if bearer(request) else None
    return {"token": c.signup(form.email, form.password.get_secret_value(), form.profile.model_dump(), uid=guest_uid)}


@app.post("/api/auth/login")
def login(form: Login):
    return {"token": c.login(form.email, form.password.get_secret_value())}


@app.post("/api/groups")
def create_group(uid=Depends(user)):
    return c.create_group(uid)


@app.post("/api/groups/join")
def join_group(form: GroupJoin, uid=Depends(user)):
    return c.join_group(uid, form.invite_token)


@app.get("/api/groups/{group_id}")
def group_info(group_id: str, uid=Depends(user)):
    return c.group_summary(uid, group_id)


@app.delete("/api/groups/{group_id}/membership", status_code=204)
def leave_group(group_id: str, uid=Depends(user)):
    c.leave_group(uid, group_id)
    return Response(status_code=204)


@app.delete("/api/groups/{group_id}", status_code=204)
def end_group(group_id: str, uid=Depends(user)):
    c.close_group(uid, group_id)
    return Response(status_code=204)


@app.post("/api/auth/logout", status_code=204)
def logout(request: Request, uid=Depends(user)):
    c.logout(bearer(request))
    return Response(status_code=204)


@app.get("/api/me")
def me(uid=Depends(user)):
    return c.get_profile(uid)


@app.get("/api/suggestions")
async def suggestions(uid=Depends(user)):
    profile = await run_in_threadpool(c.get_profile, uid)
    weather = await current_weather(profile["lat"], profile["lng"])
    result = await run_in_threadpool(
        c.context_suggestions, uid, datetime.now(ZoneInfo("Asia/Kolkata")).hour,
        weather["weather_code"] if weather else None,
        weather["temperature"] if weather else None,
    )
    if weather:
        code = weather["weather_code"]
        if code == 0:
            condition = "Clear"
        elif code in (1, 2, 3):
            condition = "Partly cloudy"
        elif code in (45, 48):
            condition = "Foggy"
        elif code in {51, 53, 55, 56, 57, 61, 63, 65, 66, 67, 80, 81, 82}:
            condition = "Rainy"
        elif code in {71, 73, 75, 77, 85, 86}:
            condition = "Snowy"
        elif code >= 95:
            condition = "Thunderstorms"
        else:
            condition = "Current weather"
        result["weather"] = {"condition": condition, "temperature": round(weather["temperature"])}
    else:
        result["weather"] = None
    return result


@app.patch("/api/me")
def patch_me(form: ProfileUpdate, uid=Depends(user)):
    return c.update_profile(uid, **form.model_dump(exclude_unset=True))


@app.get("/api/restaurants", response_model=SearchResult)
def restaurants(query: ShortText | None = None, cuisine: ShortText | None = None,
                city: ShortText | None = None, diet: Diet | None = None,
                allergens: str | None = None, max_price: int | None = None, min_rating: Rating | None = None,
                max_eta_minutes: int | None = None, min_spice: int | None = None,
                max_spice: int | None = None, limit: int = 20, uid=Depends(user)):
    return c.search_restaurants(uid, query, cuisine, city, diet, allergens.split(",") if allergens else None,
                                max_price, min_rating, max_eta_minutes, min_spice, max_spice, limit)


@app.get("/api/restaurants/{restaurant_id}/menu", response_model=Menu)
def menu(restaurant_id: str, query: ShortText | None = None, diet: Diet | None = None,
         allergens: str | None = None, max_price: int | None = None, min_rating: Rating | None = None,
         max_eta_minutes: int | None = None, min_spice: int | None = None,
         max_spice: int | None = None, uid=Depends(user)):
    return c.get_menu(uid, restaurant_id, query, diet, allergens.split(",") if allergens else None,
                      max_price, min_rating, max_eta_minutes, min_spice, max_spice)


@app.get("/api/catalogue/restaurants", response_model=Catalogue)
def catalogue(city: ShortText | None = None, query: ShortText | None = None, uid=Depends(user)):
    return c.browse_restaurants(uid, city, query)


@app.get("/api/catalogue/restaurants/{restaurant_id}/menu", response_model=CatalogueMenu)
def catalogue_menu(restaurant_id: RestaurantId, uid=Depends(user)):
    return c.browse_menu(uid, restaurant_id)


@app.get("/api/cart", response_model=Cart)
def cart(uid=Depends(user), group_id=Depends(active_group)):
    return c.view_cart(uid, group_id)


@app.post("/api/cart/items", response_model=Cart)
def add(form: AddItem, uid=Depends(user), group_id=Depends(active_group)):
    return c.add_to_cart(uid, **form.model_dump(exclude_none=True), group_id=group_id)


@app.patch("/api/cart/items/{dish_id}", response_model=Cart)
def edit(dish_id: str, form: EditItem, uid=Depends(user), group_id=Depends(active_group)):
    return c.set_cart_item(uid, dish_id, **form.model_dump(exclude_none=True), group_id=group_id)


@app.post("/api/orders/preview", response_model=Preview)
def preview(uid=Depends(user), group_id=Depends(active_group)):
    return c.preview_order(uid, group_id)


@app.post("/api/orders", response_model=Order, status_code=201)
def checkout(form: Checkout, uid=Depends(user), group_id=Depends(active_group)):
    return c.place_order(uid, **form.model_dump(), group_id=group_id)


@app.get("/api/orders", response_model=Orders)
def orders(uid=Depends(user)):
    return c.list_orders(uid)


@app.get("/api/orders/{order_id}", response_model=Order)
def order(order_id: str, uid=Depends(user)):
    return c.track_order(uid, order_id)


@app.post("/api/orders/{order_id}/cancel", response_model=Order)
def cancel(order_id: str, uid=Depends(user)):
    return c.cancel_order(uid, order_id)


def sse(value):
    return "data: " + json.dumps(value, ensure_ascii=False) + "\n\n"


@app.get("/api/orders/{order_id}/events")
async def events(order_id: str, uid=Depends(user)):
    initial = await run_in_threadpool(c.track_order, uid, order_id)

    async def updates():
        current = initial
        previous = ""
        while True:
            if current["status"] != previous:
                previous = current["status"]
                yield sse(current)
            else:
                yield ": heartbeat\n\n"
            if previous in {"CANCELLED", "DELIVERED"}:
                return
            await asyncio.sleep(2)
            current = await run_in_threadpool(c.track_order, uid, order_id)

    return StreamingResponse(updates(), media_type="text/event-stream", headers=SSE_HEADERS)


@app.get("/api/chat")
def history(request: Request, uid=Depends(user)):
    return chat_store.history(uid, request.headers.get("x-group-id"))


@app.delete("/api/chat", status_code=204)
def reset(uid=Depends(user)):
    chat_store.reset(uid)
    return Response(status_code=204)


@app.post("/api/chat")
async def chat(form: ChatInput, request: Request, uid=Depends(user), group_id=Depends(active_group)):
    from .genie import stream_turn
    message = form.message.strip()
    if not message:
        raise c.CommerceError("empty_message", "Enter a message.")
    profile = await run_in_threadpool(c.get_profile, uid)
    lease, state = await run_in_threadpool(chat_store.start, uid, form.seen_revision)

    async def reply():
        fragments = []
        tool_calls = {}
        try:
            async with asyncio.timeout(110):
                async for event in stream_turn(message, state, bearer(request), INTERNAL_MCP, profile, group_id):
                    if event["type"] == "delta":
                        fragments.append(event["text"])
                    if event["type"] == "tool":
                        call = tool_calls.setdefault(event["call_id"], {})
                        call.update({key: value for key, value in event.items() if key != "type"})
                    if event["type"] == "done":
                        state_out = event.pop("state")
                        for call in tool_calls.values():
                            if call["status"] == "start":
                                call.update(status="unknown", summary="Tool result could not be verified")
                        event["revision"] = await run_in_threadpool(
                            chat_store.finish, uid, lease, state_out, message,
                            "".join(fragments), list(tool_calls.values()), event.get("choices"),
                        )
                    yield sse(event)
        except Exception:
            log.exception("Chat turn failed")
            yield sse({"type": "error", "message": "Chat was interrupted. Check your cart and orders before retrying."})
        finally:
            with anyio.CancelScope(shield=True):
                await run_in_threadpool(chat_store.release, uid, lease)

    return StreamingResponse(reply(), media_type="text/event-stream", headers=SSE_HEADERS)


app.router.routes.append(Route("/mcp", mcp_http, methods=["GET", "POST", "DELETE"]))
app.mount("/", StaticFiles(directory=ROOT / "static", html=True), name="frontend")
