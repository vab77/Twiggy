"""Same-origin web, commerce and MCP entry points."""
import asyncio
import json
import logging
import os
import time
from collections import OrderedDict, deque
from contextlib import asynccontextmanager

import anyio
from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response, StreamingResponse
from mcp.server.transport_security import RequestBodyLimitMiddleware
from starlette.concurrency import run_in_threadpool
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.routing import Route
from starlette.staticfiles import StaticFiles

from . import chat_store, commerce as c
from .db import ROOT, transaction
from .mcp_server import mcp_http, origin, server
from .schemas import (AddItem, Cart, ChatInput, Checkout, Diet, EditItem, Login, Menu,
                      Order, Orders, Preview, Profile, ProfileUpdate, Rating, SearchResult,
                      ShortText, Signup)

log = logging.getLogger("twiggy")
SSE_HEADERS = {"Cache-Control": "no-store", "X-Accel-Buffering": "no"}
INTERNAL_MCP = f"http://127.0.0.1:{int(os.getenv('PORT', '8000'))}/mcp"


@asynccontextmanager
async def lifespan(_):
    c.initialize()
    chat_store.initialize()
    async with server.session_manager.run():
        yield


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


def bearer(request):
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    return token if scheme.lower() == "bearer" else ""


def user(request: Request):
    return c.authenticate(bearer(request))


# A bounded per-IP limiter for public account issuance, login and chat.
# Uvicorn trusts forwarded addresses only from the configured reverse proxy.
windows = OrderedDict()


def limited(request, bucket, limit, seconds):
    key = (request.client.host if request.client else "unknown", bucket)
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


@app.middleware("http")
async def protect(request, call_next):
    path = request.url.path
    rate = {"/api/eval/token": (100, 60), "/api/auth/signup": (12, 60),
            "/api/auth/login": (24, 60), "/api/chat": (240, 60)}
    if request.method == "POST" and path in rate and limited(request, path, *rate[path]):
        response = JSONResponse({"code": "rate_limited", "message": "Please try again in a minute."}, 429,
                                headers={"Retry-After": "60"})
    elif path.rstrip("/") == "/mcp":
        try:
            request.state.uid = await run_in_threadpool(c.authenticate, bearer(request))
        except c.CommerceError as exc:
            response = error(exc)
        else:
            response = await call_next(request)
    else:
        response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
        "connect-src 'self'; frame-ancestors 'none'; object-src 'none'; base-uri 'none'; form-action 'self'")
    if path.startswith(("/api", "/mcp")):
        response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/healthz")
def health():
    with transaction() as db:
        db.execute("SELECT id FROM restaurants LIMIT 1").fetchone()
    return {"status": "ok"}


@app.post("/api/eval/token")
def eval_token(profile: Profile):
    return {"token": c.create_eval_user(profile.model_dump())}


@app.post("/api/auth/signup", status_code=201)
def signup(form: Signup):
    return {"token": c.signup(form.email, form.password.get_secret_value(), form.profile.model_dump())}


@app.post("/api/auth/login")
def login(form: Login):
    return {"token": c.login(form.email, form.password.get_secret_value())}


@app.post("/api/auth/logout", status_code=204)
def logout(request: Request, uid=Depends(user)):
    c.logout(bearer(request))
    return Response(status_code=204)


@app.get("/api/me")
def me(uid=Depends(user)):
    return c.get_profile(uid)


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


@app.get("/api/cart", response_model=Cart)
def cart(uid=Depends(user)):
    return c.view_cart(uid)


@app.post("/api/cart/items", response_model=Cart)
def add(form: AddItem, uid=Depends(user)):
    return c.add_to_cart(uid, **form.model_dump(exclude_none=True))


@app.patch("/api/cart/items/{dish_id}", response_model=Cart)
def edit(dish_id: str, form: EditItem, uid=Depends(user)):
    return c.set_cart_item(uid, dish_id, **form.model_dump(exclude_none=True))


@app.post("/api/orders/preview", response_model=Preview)
def preview(uid=Depends(user)):
    return c.preview_order(uid)


@app.post("/api/orders", response_model=Order, status_code=201)
def checkout(form: Checkout, uid=Depends(user)):
    return c.place_order(uid, **form.model_dump())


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
def history(uid=Depends(user)):
    return chat_store.history(uid)


@app.delete("/api/chat", status_code=204)
def reset(uid=Depends(user)):
    chat_store.reset(uid)
    return Response(status_code=204)


@app.post("/api/chat")
async def chat(form: ChatInput, request: Request, uid=Depends(user)):
    from .genie import stream_turn
    message = form.message.strip()
    if not message:
        raise c.CommerceError("empty_message", "Enter a message.")
    profile = await run_in_threadpool(c.get_profile, uid)
    lease, state = await run_in_threadpool(chat_store.start, uid, form.seen_revision)

    async def reply():
        fragments = []
        try:
            async with asyncio.timeout(110):
                async for event in stream_turn(message, state, bearer(request), INTERNAL_MCP, profile):
                    if event["type"] == "delta":
                        fragments.append(event["text"])
                    if event["type"] == "done":
                        state_out = event.pop("state")
                        event["revision"] = await run_in_threadpool(chat_store.finish, uid, lease, state_out, message, "".join(fragments))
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
