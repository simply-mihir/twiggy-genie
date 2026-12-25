"""Genie's connection to Twiggy's MCP server, plus the code that keeps the planner inside the user's limits."""

import asyncio
import json
import logging
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass, field

import httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

from ..config import settings
from ..guardrails import DIETS, normalize_allergens, stricter_diet

log = logging.getLogger("twiggy.genie")

# The planner never sees these. The host calls them, see host.py.
HOST_ONLY = {"preview_order", "place_order"}
STATED_TIME = "user_said_max_minutes"
STATED_LIMIT = "user_said_max_total"  # both added to the schemas the model sees, and removed before the call
WHY = "why"  # likewise, on add_to_cart: the model's reason comes with the choice, not in a round of its own
_LIMITED = {"search_restaurants", "get_menu", "add_to_cart", "preview_order"}


@dataclass
class Limits:
    """What the user said in this conversation, on top of their profile."""

    allergens: list[str] = field(default_factory=list)
    unlabelled: list[str] = field(default_factory=list)  # said, but no menu can confirm it
    diet: str | None = None
    max_total: int | None = None
    max_eta: int | None = None
    budget: int | None = None  # the profile's, so that a model reading it back is not taken for a new limit
    heard: dict = field(default_factory=dict)  # what the model searched with this turn, for the rules if it drops out
    dish: dict = field(default_factory=dict)  # "veg biryani", "no chicken": for this message only

    def saved(self) -> dict:
        return {k: v for k, v in vars(self).items() if k not in ("dish", "budget", "heard")}

    def take_over(self) -> None:
        """The model failed halfway. What it had already understood is still what the user said."""
        self.max_eta = self.max_eta or self.heard.get("max_eta_minutes")
        self.dish = self.dish | {"max_price": self.heard.get("max_price")}

    def tighten(self, msg) -> None:
        self.allergens = sorted({*self.allergens, *msg.allergens})
        self.unlabelled = list(dict.fromkeys([*self.unlabelled, *msg.unlabelled, *msg.uncheckable]))
        self.dish = {"diet": msg.dish_diet, "without": msg.without}
        if msg.diet:
            self.diet = stricter_diet(self.diet or "nonveg", msg.diet)
        self.max_total = msg.max_total or self.max_total  # money and time: the latest word wins
        self.max_eta = msg.max_eta or self.max_eta

    def apply(self, tool: str, args: dict) -> dict:
        """Merge limits into a tool call. A planner can narrow them but not drop them."""
        args = {k: v for k, v in args.items() if v is not None and k != WHY}
        # A price limit only the model understood ("not a rupee over...") must hold at checkout too.
        said = args.pop(STATED_LIMIT, None)
        if isinstance(said, int) and said > 0 and not self.max_total and said != self.budget:
            self.max_total = said
        soon = args.pop(STATED_TIME, None)
        if isinstance(soon, int) and 5 <= soon <= 720 and not self.max_eta:
            self.max_eta = soon
        if tool not in _LIMITED:
            return args
        asked = args.get("exclude_allergens")
        known, unknown = normalize_allergens([str(a) for a in asked] if isinstance(asked, list) else [])
        # Whatever the planner understood that the parser missed holds for the rest of the chat too.
        self.allergens = sorted({*known, *self.allergens})
        self.unlabelled = list(dict.fromkeys([*self.unlabelled, *(u[:30].lower() for u in unknown)]))
        if self.allergens:
            args["exclude_allergens"] = self.allergens
        else:
            args.pop("exclude_allergens", None)
        diet = self.diet
        if tool != "preview_order" and self.dish.get("diet"):  # the cart may hold other things as well
            diet = stricter_diet(diet or "nonveg", self.dish["diet"])
        if diet:
            args["diet"] = stricter_diet(diet, args.get("diet") if args.get("diet") in DIETS else None)
        if tool == "search_restaurants":
            self.heard = {k: args[k] for k in ("max_eta_minutes", "max_price") if isinstance(args.get(k), int)}
            if self.dish.get("max_price"):
                args["max_price"] = min(self.dish["max_price"], args.get("max_price") or 10**6)
            # An allergy no menu labels can still be avoided where a dish is named after it.
            asked = args.get("exclude_words")
            if words := list(dict.fromkeys([*(asked if isinstance(asked, list) else []), *self.dish.get("without", []), *self.unlabelled]))[:10]:
                args["exclude_words"] = words
            for key, cap in (("max_price", self.max_total), ("max_eta_minutes", self.max_eta)):
                if cap:
                    given = args.get(key)
                    args[key] = min(given, cap) if isinstance(given, int) else cap
        return args


@dataclass
class ToolResult:
    ok: bool
    data: dict
    ms: int

    @property
    def code(self) -> str | None:
        return None if self.ok else self.data.get("error", {}).get("code", "ERROR")

    @property
    def message(self) -> str:
        return self.data.get("error", {}).get("message", "") if not self.ok else ""


_schemas: list[dict] | None = None


def _with_limit(tool) -> dict:
    if tool.name not in ("search_restaurants", "add_to_cart"):
        return tool.input_schema
    extra = {STATED_LIMIT: {"type": "integer", "description": "The most the user said, in this chat, that the whole order may cost. "
                                                             "Leave out if they did not say. Never the profile's usual budget"},
             STATED_TIME: {"type": "integer", "description": "The most minutes the user said, in this chat, that they can wait. Leave out if they did not say"}}
    if tool.name == "add_to_cart":
        extra[WHY] = {"type": "string", "description": "One short, warm sentence to the user, in the language you reply in: why this suits what they said, such as "
                                                       "\"Light and easy after a long day.\" Do not name the dish or the restaurant, and leave out prices and questions"}
    return tool.input_schema | {"properties": tool.input_schema["properties"] | extra}


class Tools:
    def __init__(self, client: Client):
        self._client = client
        self.calls = 0

    async def schemas(self) -> list[dict]:
        global _schemas
        if _schemas is None:  # the same for every user, so one round trip per process is enough
            _schemas = [
                {"type": "function", "function": {"name": t.name, "description": t.description, "parameters": _with_limit(t)}}
                for t in (await self._client.list_tools()).tools
                if t.name not in HOST_ONLY
            ]
        return _schemas

    async def call(self, name: str, args: dict) -> ToolResult:
        self.calls += 1
        t0 = time.perf_counter()
        r = await self._client.call_tool(name, args)
        ms = round((time.perf_counter() - t0) * 1000)
        if not r.is_error:
            return ToolResult(True, r.structured_content, ms)
        raw = r.content[0].text if r.content else ""
        try:
            data = json.loads(raw[raw.index("{"):])
            assert "error" in data
        except (ValueError, AssertionError):
            # What the schema refused, in the library's words. Those are for whoever wrote the call, not for the person who asked
            log.warning("%s refused: %s", name, " ".join(raw.split())[:300])
            data = {"error": {"code": "INVALID_INPUT", "message": f"I can add 1 to {settings.max_quantity} of a dish to one order. How many would you like?" if "quantity" in raw
                              else "I could not do that. Could you put it another way?"}}
        return ToolResult(False, data, ms)


_ssl = httpx2.create_ssl_context()  # loading the certificates costs more than the rest of a turn, so once is enough


_local: dict = {}  # the app this process serves, if it serves the MCP server that Genie is told to use


def serve_locally(app) -> None:
    """Genie stays an MCP client with a token of its own. When the server is this very process, the same requests are handed
    over in memory: opening a socket to oneself, and writing and reading HTTP at both ends, was a good part of a message's cost."""
    url = httpx2.URL(settings.mcp_url)
    if url.host in ("127.0.0.1", "localhost") and url.port == settings.port:
        _local.update(app=app, loop=asyncio.get_running_loop())


def is_here() -> bool:
    return _local.get("loop") is asyncio.get_running_loop()


def _http(token: str) -> httpx2.AsyncClient:
    how = {"transport": httpx2.ASGITransport(_local["app"], raise_app_exceptions=False)} if is_here() else {"verify": _ssl}
    return httpx2.AsyncClient(headers={"Authorization": f"Bearer {token}"}, timeout=30, **how)


_server: dict = {}  # what the server said about itself the first time: it cannot change while this process runs


@asynccontextmanager
async def connect(token: str):
    http = _http(token)
    # The server checks its own results against the same schemas; checking them again doubled the work of a turn.
    async with http, Client(streamable_http_client(settings.mcp_url, http_client=http), validate_tool_results=False, **_server) as client:
        if not _server and client.session.discover_result:
            _server.update(mode=client.protocol_version, prior_discover=client.session.discover_result)
        yield Tools(client)
