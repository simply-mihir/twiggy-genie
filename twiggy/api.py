"""HTTP app: REST commerce API, auth, Genie chat, order events, the web client and /mcp."""

import asyncio
import json
import logging
import time
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from typing import Annotated

from anyio import to_thread
from fastapi import Cookie, Depends, FastAPI, Header, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlalchemy import text

from .config import CITIES, ROOT, settings
from .db import User, read
from .errors import TwiggyError
from .genie import host
from .guardrails import ALLERGENS, normalize_allergens
from .mcp_server import mcp, mcp_app
from .ratelimit import limit
from .schemas import CartOut, MenuOut, OrderOut, PastOrders, PreviewOut, SearchOut
from .seed import seed
from .services import auth, catalog, checkout, orders

log = logging.getLogger("twiggy")
_mcp = mcp_app()


@asynccontextmanager
async def lifespan(_: FastAPI):
    await to_thread.run_sync(seed)
    async with mcp.session_manager.run():
        yield


app = FastAPI(title="Twiggy Commerce API", version="1.0.0", lifespan=lifespan)


@app.exception_handler(TwiggyError)
async def _business_error(_: Request, e: TwiggyError):
    return JSONResponse(e.as_dict(), status_code=e.status)


@app.exception_handler(RequestValidationError)
async def _bad_input(_: Request, e: RequestValidationError):
    first = e.errors()[0]
    where = ".".join(str(p) for p in first["loc"][1:])
    return JSONResponse({"error": {"code": "INVALID_INPUT", "message": f"{where}: {first['msg']}"}}, status_code=422)


@app.middleware("http")
async def _headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "same-origin"
    if not request.url.path.startswith(("/docs", "/openapi")):
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; frame-ancestors 'none'")
    return response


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


def _ip(request: Request) -> str:
    return request.client.host if request.client else "?"


# --- auth and profile -------------------------------------------------------------------------

class ProfileIn(BaseModel):
    name: str = Field("", max_length=80)
    diet: str = Field(max_length=20)
    allergens: list[Annotated[str, Field(max_length=40)]] = Field(default=[], max_length=20)
    city: str = Field(max_length=40)
    address: str = Field("", max_length=300)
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
    return {k: getattr(u, k) for k in ("id", "email", "name", "diet", "allergens", "city", "address", "budget")}


def _set_session(response: Response, token: str) -> None:
    response.set_cookie("session", token, max_age=settings.session_days * 86400, httponly=True, samesite="lax",
                        secure=settings.public_url.startswith("https"))


@app.post("/api/auth/signup", status_code=201)
def signup(body: SignupIn, request: Request, response: Response):
    limit(f"auth:{_ip(request)}", 20)
    user, token = auth.signup(body.email, body.password, body.name, body.clean())
    _set_session(response, token)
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
    return _profile(auth.update_profile(user.id, body.name, body.clean()))


@app.get("/api/options")
def options():
    return {"cities": list(CITIES), "allergens": list(ALLERGENS), "mcp_url": f"{settings.public_url}/mcp",
            "llm": settings.llm_enabled}


class LabelIn(BaseModel):
    label: str = Field("MCP client", max_length=60)


@app.get("/api/tokens")
def tokens(user: WebMe):
    return auth.list_mcp_tokens(user.id)


@app.post("/api/tokens", status_code=201)
def create_token(body: LabelIn, user: WebMe):
    limit(f"token:{user.id}", 10)
    return {"token": auth.issue_token(user.id, "mcp", settings.mcp_token_days * 86400, body.label)}


@app.delete("/api/tokens/{token_id}", status_code=204)
def delete_token(token_id: str, user: WebMe):
    auth.revoke_mcp_token(user.id, token_id)


class EvalProfile(BaseModel):
    diet: str = Field("nonveg", max_length=20)
    allergens: list[Annotated[str, Field(max_length=40)]] = Field(default=[], max_length=20)
    city: str = Field("Bengaluru", max_length=40)
    budget: int | None = None


@app.post("/api/eval/token")
def eval_token(body: EvalProfile, request: Request):
    """Contract endpoint: a fresh user with this profile, and a bearer token for /mcp."""
    limit(f"eval:{_ip(request)}", 240)
    return {"token": auth.create_eval_user(auth.clean_profile(**body.model_dump(), address=None))}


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


@app.put("/api/cart/items/{dish_id}", response_model=CartOut)
def cart_set(dish_id: str, body: QuantityIn, user: Me):
    return checkout.set_quantity(user, dish_id, body.quantity)


@app.delete("/api/cart", response_model=CartOut)
def cart_clear(user: Me):
    return checkout.clear_cart(user)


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


@app.post("/api/chat")
async def chat(body: ChatIn, user: Me):
    limit(f"chat:{user.id}", 30)

    async def stream():
        try:
            async for event in host.run_turn(user, body.conversation_id, body.message):
                yield _sse(event)
        except TwiggyError as e:
            yield _sse({"type": "error", **e.as_dict()["error"]})
        except Exception:
            log.exception("chat turn failed")
            yield _sse({"type": "error", "code": "INTERNAL", "message": "Something broke on our side. Nothing was "
                        "ordered unless you see an order number above. Please try again."})

    return StreamingResponse(stream(), **_STREAM)


_MOODS = [
    (5, 11, "Good morning", ["idli sambar for breakfast", "masala dosa under 300", "something light and quick"]),
    (11, 16, "Lunch time", ["veg thali for lunch", "biryani for one under 350", "a healthy bowl in 45 minutes"]),
    (16, 19, "Evening snack?", ["pav bhaji under 200", "vada pav for two", "something sweet under 200"]),
    (19, 24, "Dinner time", ["something spicy under 300", "butter chicken for two", "kuch accha veg under 350"]),
    (0, 5, "Up late?", ["a dessert under 200", "fried rice under 300", "something quick in 40 minutes"]),
]


@app.get("/api/suggestions")
def suggestions(user: Me):
    """Starters for the time of day, keeping only those this user can actually order."""
    hour = datetime.now(timezone(timedelta(hours=5, minutes=30))).hour
    _, _, greeting, ideas = next(m for m in _MOODS if m[0] <= hour < m[1])
    good = [i for i in ideas if host.has_safe_match(user, i)]
    usual = orders.past(user).usual
    return {"greeting": greeting, "ideas": (["my usual"] if usual else []) + good + ["something light and mild"]}


@app.get("/healthz")
def healthz():
    with read() as s:
        s.execute(text("SELECT 1"))
    return {"ok": True, "time": time.time(), "llm": settings.llm_enabled,
            "model": settings.llm_model if settings.llm_enabled else None}


STATIC = ROOT / "twiggy/static"
app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.get("/", include_in_schema=False)
def index():
    return FileResponse(STATIC / "index.html")


app.mount("/", _mcp)  # last: serves /mcp and its OAuth metadata
