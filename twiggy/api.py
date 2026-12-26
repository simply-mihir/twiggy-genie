"""HTTP app: REST commerce API, auth, Genie chat, order events, the web client and /mcp."""

import asyncio
import gc
import json
import logging
import secrets
import time
from contextlib import asynccontextmanager
from typing import Annotated, Literal

from anyio import to_thread
from fastapi import Cookie, Depends, FastAPI, Header, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import text
from starlette.datastructures import MutableHeaders
from starlette.requests import HTTPConnection

from .config import AREAS, CITIES, PLACES, REACH_KM, ROOT, settings
from .db import Conversation, User, read
from .errors import TwiggyError
from .genie import host, intent
from .genie.tools import serve_locally
from .guardrails import ALLERGENS, normalize_allergens
from .mcp_server import mcp, mcp_app
from .ratelimit import limit
from .schemas import CartOut, GroupOut, MenuOut, OrderOut, PastOrders, PreviewOut, SearchOut
from .seed import seed
from .services import auth, catalog, checkout, groups, housekeeping, orders, suggest

log = logging.getLogger("twiggy")
if settings.sentry_dsn:
    import sentry_sdk

    # Messages and profiles hold allergies and addresses, so no request bodies, users or local variables are sent.
    sentry_sdk.init(settings.sentry_dsn, send_default_pii=False, max_request_body_size="never", include_local_variables=False)
_mcp = mcp_app()


@asynccontextmanager
async def lifespan(_: FastAPI):
    to_thread.current_default_thread_limiter().total_tokens = settings.threads
    await to_thread.run_sync(seed)
    await to_thread.run_sync(catalog.warm_up)
    suggest.warm_up()
    await to_thread.run_sync(intent.warm_up)
    gc.collect()
    gc.freeze()  # these 324,000 objects stay for good. Now and then all replies stood still for 0.14 s while Python looked through them again
    chores = asyncio.create_task(housekeeping.run())
    try:
        async with mcp.session_manager.run():
            serve_locally(app)
            yield
    finally:
        chores.cancel()


app = FastAPI(title="Twiggy Commerce API", version="1.0.0", lifespan=lifespan)


@app.exception_handler(TwiggyError)
async def _business_error(_: Request, e: TwiggyError):
    return JSONResponse(e.as_dict(), status_code=e.status)


@app.exception_handler(RequestValidationError)
async def _bad_input(_: Request, e: RequestValidationError):
    first = e.errors()[0]
    where = ".".join(str(p) for p in first["loc"][1:])
    return JSONResponse({"error": {"code": "INVALID_INPUT", "message": f"{where}: {first['msg']}"}}, status_code=422)


def _too_many(request: HTTPConnection) -> TwiggyError | None:
    """/mcp is limited per token inside the tools. This is the wall in front of it, for requests with no valid token."""
    ip = _ip(request)
    if request.url.path != "/mcp" or ip in ("127.0.0.1", "::1"):  # Genie itself
        return None
    try:
        limit(f"mcp-ip:{ip}", settings.mcp_requests_per_minute)
    except TwiggyError as e:
        return e


class _Headers:
    """Plain ASGI: Starlette's own http middleware starts two tasks per request, and one chat message makes several requests."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        started = False

        async def with_headers(message):
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
                headers = MutableHeaders(scope=message)
                headers["X-Content-Type-Options"] = "nosniff"
                headers["Referrer-Policy"] = "same-origin"
                if settings.public_url.startswith("https"):
                    headers["Strict-Transport-Security"] = "max-age=31536000"
                if not scope["path"].startswith(("/docs", "/openapi")):
                    headers["Content-Security-Policy"] = (
                        "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; frame-ancestors 'none'")
            await send(message)

        if refused := _too_many(HTTPConnection(scope)):
            return await JSONResponse(refused.as_dict(), status_code=refused.status, headers={"Retry-After": "60"})(scope, receive, with_headers)
        try:
            await self.app(scope, receive, with_headers)
        except Exception:
            ref = _broke(f"{scope['method']} {scope['path']}")
            if started:  # too late for another answer; the server cuts the connection, so nobody takes half for the whole
                raise
            body = {"error": {"code": "INTERNAL", "message": f"Something broke on our side. Reference: {ref}."}}
            await JSONResponse(body, status_code=500)(scope, receive, with_headers)


app.add_middleware(_Headers)


def _bearer(header: str | None) -> str | None:
    return header[7:].strip() if header and header.lower().startswith("bearer ") else None


def current_user(session: Annotated[str | None, Cookie()] = None,
                 authorization: Annotated[str | None, Header()] = None) -> User:
    raw = _bearer(authorization)
    found = auth.authenticate(raw, ("mcp", "eval")) if raw else auth.authenticate(session, ("session",))
    if not found:
        raise TwiggyError("UNAUTHENTICATED", "Log in first.", 401)
    return found[0]


def web_user(session: Annotated[str | None, Cookie()] = None) -> User:
    """Profile and token management need the browser session: an assistant's token must not edit allergies."""
    found = auth.authenticate(session, ("session",))
    if not found:
        raise TwiggyError("UNAUTHENTICATED", "Log in first.", 401)
    return found[0]


Me = Annotated[User, Depends(current_user)]
WebMe = Annotated[User, Depends(web_user)]


def _broke(where: str) -> str:
    """Log the current exception under a short reference that the user can quote."""
    ref = secrets.token_hex(4)
    log.exception("[%s] %s failed", ref, where)
    return ref


def _ip(request: HTTPConnection) -> str:
    sent = request.headers.get(settings.client_ip_header, "") if settings.client_ip_header else ""
    return sent.strip()[:45] or (request.client.host if request.client else "?")


# --- auth and profile -------------------------------------------------------------------------

class ProfileIn(BaseModel):
    name: str = Field("", max_length=80)
    diet: str = Field(max_length=20)
    allergens: list[Annotated[str, Field(max_length=40)]] = Field(default=[], max_length=20)
    city: str = Field(max_length=40)
    address: str = Field("", max_length=300)
    area: str = Field("", max_length=40)
    lat: float | None = Field(None, ge=-90, le=90)
    lng: float | None = Field(None, ge=-180, le=180)
    budget: int | None = None

    def clean(self) -> dict:
        return auth.clean_profile(**self.model_dump(exclude={"name", "email", "password"}))


class SignupIn(ProfileIn):
    email: str = Field(max_length=254)
    password: str = Field(max_length=200)


class LoginIn(BaseModel):
    email: str = Field(max_length=254)
    password: str = Field(max_length=200)


def _profile(u: User) -> dict:
    return {k: getattr(u, k) for k in ("id", "email", "name", "diet", "allergens", "city", "area", "address", "lat", "lng", "budget")}


def _set_session(response: Response, token: str, seconds: int = settings.session_days * 86400) -> None:
    response.set_cookie("session", token, max_age=seconds, httponly=True, samesite="lax",
                        secure=settings.public_url.startswith("https"))


@app.post("/api/auth/signup", status_code=201)
def signup(body: SignupIn, request: Request, response: Response):
    limit(f"auth:{_ip(request)}", 20)
    user, token = auth.signup(body.email, body.password, body.name, body.clean())
    _set_session(response, token)
    return _profile(user)


@app.post("/api/auth/demo", status_code=201)
def demo(request: Request, response: Response):
    """A look around without signing up: a fresh account for a day, with nothing to type."""
    limit(f"demo:{_ip(request)}", 20)
    user, token = auth.try_demo()
    _set_session(response, token, settings.eval_token_hours * 3600)
    return _profile(user)


@app.post("/api/auth/login")
def login(body: LoginIn, request: Request, response: Response):
    limit(f"auth:{_ip(request)}", 20)
    limit(f"login:{body.email.strip().lower()}", 10)
    user, token = auth.login(body.email, body.password)
    _set_session(response, token)
    return _profile(user)


@app.post("/api/auth/logout", status_code=204)
def logout(response: Response, session: Annotated[str | None, Cookie()] = None):
    if session:
        auth.revoke(session)
    response.delete_cookie("session")


@app.get("/api/me")
def me(user: Me):
    return _profile(user)


@app.put("/api/me")
def update_me(body: ProfileIn, user: WebMe):
    unsaid = body.lat is None and "area" not in body.model_fields_set
    return _profile(auth.update_profile(user.id, body.name, body.clean(), keep_location=unsaid))


@app.get("/api/options")
def options():
    return {"cities": list(CITIES), "areas": {c: list(a) for c, a in AREAS.items()}, "places": PLACES, "reach_km": REACH_KM, "allergens": list(ALLERGENS), "mcp_url": f"{settings.public_url}/mcp",
            "llm": settings.llm_enabled}


class LabelIn(BaseModel):
    label: str = Field("MCP client", max_length=60)


@app.get("/api/tokens")
def tokens(user: WebMe):
    return auth.list_mcp_tokens(user.id)


@app.post("/api/tokens", status_code=201)
def create_token(body: LabelIn, user: WebMe):
    limit(f"token:{user.id}", 10)
    seconds = settings.mcp_token_days * 86400 if user.email else settings.eval_token_hours * 3600  # a demo account's end with it
    return {"token": auth.issue_token(user.id, "mcp", seconds, body.label)}


@app.delete("/api/tokens/{token_id}", status_code=204)
def delete_token(token_id: str, user: WebMe):
    auth.revoke_mcp_token(user.id, token_id)


class EvalProfile(BaseModel):
    """Lenient about form (null, "peanut, soy", 499.5), strict about meaning."""

    diet: str = Field("nonveg", max_length=20)
    allergens: list[Annotated[str, Field(max_length=40)]] = Field(default=[], max_length=20)
    city: str = Field("Bengaluru", max_length=40)
    budget: int | None = None

    @field_validator("allergens", mode="before")
    @classmethod
    def _list(cls, v):
        return [] if v is None else [x for x in v.split(",") if x.strip()] if isinstance(v, str) else v

    @field_validator("diet", "city", mode="before")
    @classmethod
    def _default(cls, v, info):
        return cls.model_fields[info.field_name].default if v is None else v

    @field_validator("budget", mode="before")
    @classmethod
    def _whole(cls, v):
        return int(v) if isinstance(v, float) and 0 <= v < 1e9 else v


@app.post("/api/eval/token")
def eval_token(body: EvalProfile, request: Request):
    """Contract endpoint: a fresh user with this profile, and a bearer token for /mcp."""
    limit(f"eval:{_ip(request)}", 240)
    return {"token": auth.create_eval_user(auth.clean_profile(**body.model_dump() | {"budget": body.budget or None}, address=None, keep_unknown=True))}


# --- commerce ---------------------------------------------------------------------------------

def _avoid(values: list[str]) -> list[str]:
    known, unknown = normalize_allergens(values)
    if unknown:
        raise TwiggyError("UNSUPPORTED_ALLERGEN", f"Menus do not label {', '.join(unknown)}.", 422)
    return known


class SearchIn(BaseModel):
    q: str = Field("", max_length=200)
    cuisine: str | None = Field(None, max_length=40)
    veg: bool = False
    min_price: int | None = Field(None, ge=0)
    max_price: int | None = Field(None, ge=0)
    min_rating: float | None = Field(None, ge=0, le=5)
    max_eta: int | None = Field(None, ge=1)
    min_spice: int | None = Field(None, ge=0, le=5)
    max_spice: int | None = Field(None, ge=0, le=5)
    sort: str = "relevance"
    limit: int = Field(10, ge=1, le=20)


@app.get("/api/restaurants", response_model=SearchOut)
def restaurants(user: Me, p: Annotated[SearchIn, Depends()]):
    return catalog.search(user, query=p.q, cuisine=p.cuisine, veg_only=p.veg, min_price=p.min_price,
                          max_price=p.max_price, min_rating=p.min_rating, max_eta_minutes=p.max_eta,
                          min_spice=p.min_spice, max_spice=p.max_spice, sort=p.sort, limit=p.limit)


@app.get("/api/restaurants/{restaurant_id}/menu", response_model=MenuOut)
def menu(restaurant_id: str, user: Me, only_safe: bool = False):
    return catalog.get_menu(user, restaurant_id, only_safe=only_safe)


@app.get("/api/cart", response_model=CartOut)
def cart(user: Me):
    return checkout.view_cart(user)


class AddIn(BaseModel):
    dish_id: str = Field(max_length=20)
    quantity: int = 1
    replace_cart: bool = False


@app.post("/api/cart/items", response_model=CartOut)
def cart_add(body: AddIn, user: Me):
    return checkout.add_to_cart(user, body.dish_id, body.quantity, replace_cart=body.replace_cart)


class QuantityIn(BaseModel):
    quantity: int
    added_by: str | None = Field(None, max_length=24)  # whose line, in a group order; "" is the owner


@app.put("/api/cart/items/{dish_id}", response_model=CartOut)
def cart_set(dish_id: str, body: QuantityIn, user: Me):
    return checkout.set_quantity(user, dish_id, body.quantity, body.added_by)


@app.delete("/api/cart", response_model=CartOut)
def cart_clear(user: Me):
    return checkout.clear_cart(user)


# --- group orders -------------------------------------------------------------------------------

@app.post("/api/groups", response_model=GroupOut)
def group_start(user: Me):
    return groups.start(user)


@app.get("/api/groups/mine", response_model=GroupOut | None)
def group_mine(user: Me):
    return groups.mine(user)


@app.delete("/api/groups/mine", status_code=204)
def group_stop(user: Me):
    groups.stop(user)


class JoinIn(BaseModel):
    name: str = Field(min_length=1, max_length=40)
    diet: str = Field(max_length=20)
    allergens: list[Annotated[str, Field(max_length=40)]] = Field(default=[], max_length=20)


Guest = Annotated[str | None, Cookie(alias="group_member")]


@app.get("/api/groups/{code}")
def group_view(code: str, request: Request, member: Guest = None):
    limit(f"group:{_ip(request)}", 300)
    return groups.view(code, member)


@app.post("/api/groups/{code}/join")
def group_join(code: str, body: JoinIn, request: Request, response: Response):
    limit(f"join:{_ip(request)}", 20)
    token = groups.join(code, body.name, body.diet, body.allergens)
    # Scoped to this link, so one browser can be in several groups.
    response.set_cookie("group_member", token, max_age=settings.group_ttl_s * 2, httponly=True, samesite="lax",
                        path=f"/api/groups/{code}", secure=settings.public_url.startswith("https"))
    return groups.view(code, token)


@app.get("/api/groups/{code}/menu")
def group_menu(code: str, member: Guest = None):
    return groups.menu(code, member)


class GuestItemIn(BaseModel):
    quantity: int


@app.put("/api/groups/{code}/items/{dish_id}")
def group_item(code: str, dish_id: str, body: GuestItemIn, request: Request, member: Guest = None):
    limit(f"group:{_ip(request)}", 300)
    return groups.set_item(code, member, dish_id, body.quantity)


class PreviewIn(BaseModel):
    max_total: int | None = Field(None, ge=1)
    max_eta_minutes: int | None = Field(None, ge=1)
    exclude_allergens: list[str] = Field(default=[], max_length=20)


@app.post("/api/orders/preview", response_model=PreviewOut)
def preview(body: PreviewIn, user: Me):
    return checkout.preview(user, max_total=body.max_total, max_eta_minutes=body.max_eta_minutes,
                            exclude_allergens=_avoid(body.exclude_allergens))


class PlaceIn(BaseModel):
    confirmation_id: str = Field(max_length=100)


@app.post("/api/orders", response_model=OrderOut, status_code=201)
def place(body: PlaceIn, user: Me):
    return checkout.place(user, body.confirmation_id)


@app.get("/api/orders", response_model=PastOrders)
def order_history(user: Me):
    return orders.past(user, 20)


@app.get("/api/orders/{order_id}", response_model=OrderOut)
def order(order_id: str, user: Me):
    return orders.track(user, order_id)


@app.post("/api/orders/{order_id}/cancel", response_model=OrderOut)
def cancel(order_id: str, user: Me):
    return orders.cancel(user, order_id)


def _sse(event: dict) -> str:
    return f"data: {json.dumps(event, ensure_ascii=False)}\n\n"


_STREAM = {"media_type": "text/event-stream", "headers": {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}}


@app.get("/api/orders/{order_id}/events")
async def order_events(order_id: str, user: Me, request: Request):
    """Pushes each status change until the order is finished."""
    first = await to_thread.run_sync(orders.track, user, order_id)

    async def stream():
        current, last, idle = first, None, 0
        while not await request.is_disconnected():
            if current.status != last:
                last, idle = current.status, 0
                yield _sse(current.model_dump())
                if last in ("DELIVERED", "CANCELLED"):
                    return
            elif (idle := idle + 1) % 15 == 0:
                yield ": keep-alive\n\n"
            await asyncio.sleep(1)
            current = await to_thread.run_sync(orders.track, user, order_id)

    return StreamingResponse(stream(), **_STREAM)


# --- Genie ------------------------------------------------------------------------------------

class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=1000)
    conversation_id: str | None = Field(None, max_length=60)
    models: Literal["all", "backup", "nvidia", "ollama"] = Field("all", description="Only this provider's, to test how Genie does on those")


@app.post("/api/chat")
async def chat(body: ChatIn, user: Me):
    limit(f"chat:{user.id}", 30)

    async def stream():
        try:
            async for event in host.run_turn(user, body.conversation_id, body.message, "auto" if body.models == "all" else body.models):
                yield _sse(event)
        except TwiggyError as e:
            yield _sse({"type": "error", **e.as_dict()["error"]})
        except Exception:
            ref = _broke("chat turn")
            yield _sse({"type": "error", "code": "INTERNAL", "message": "Something broke on our side. Nothing was "
                        f"ordered unless the order panel shows it. Please try again. (Reference: {ref})"})

    return StreamingResponse(stream(), **_STREAM)


@app.get("/api/conversations/{conversation_id}")
def conversation(conversation_id: str, user: Me):
    """Lets the page pick the chat up again after a refresh."""
    with read() as s:
        c = s.get(Conversation, conversation_id)
    if not c or c.user_id != user.id:
        raise TwiggyError("NOT_FOUND", "No such conversation.", 404)
    return {"messages": c.messages, "awaiting_yes": bool(c.state.get("pending"))}


@app.get("/api/suggestions")
def suggestions(user: Me):
    return suggest.starters(user)


@app.get("/healthz")
def healthz():
    """Is the process up? Asked every few seconds, so it leaves the database alone and lets it sleep when idle."""
    return {"ok": True, "time": time.time(), "llm": settings.llm_enabled,
            "model": ",".join(settings.llm_models) if settings.llm_enabled else None}


@app.get("/readyz")
def readyz():
    """Can it serve? Checks the database as well."""
    with read() as s:
        s.execute(text("SELECT 1"))
    return {"ok": True}


DIST = ROOT / "web/dist"  # the React build


class Hashed(StaticFiles):
    """The build puts a hash of each file in its name, so a browser never has to ask for one twice."""

    def file_response(self, *args, **kwargs):
        r = super().file_response(*args, **kwargs)
        r.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return r


app.mount("/assets", Hashed(directory=DIST / "assets", check_dir=False), name="assets")


@app.get("/", include_in_schema=False)
@app.get("/g/{code}", include_in_schema=False)
def page(code: str = ""):
    if not (DIST / "index.html").exists():
        raise TwiggyError("WEB_NOT_BUILT", "Build the web app first: npm --prefix web ci && npm --prefix web run build", 503)
    return FileResponse(DIST / "index.html", headers={"Cache-Control": "no-cache"})


app.mount("/", _mcp)  # last: serves /mcp and its OAuth metadata
