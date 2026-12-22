"""Genie's connection to Twiggy's MCP server, plus the code that keeps the planner inside the user's limits."""

import json
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass, field

import httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

from ..config import settings
from ..guardrails import normalize_allergens, stricter_diet

# The planner never sees these. The host calls them, see host.py.
HOST_ONLY = {"preview_order", "place_order"}
_LIMITED = {"search_restaurants", "get_menu", "add_to_cart", "preview_order"}


@dataclass
class Limits:
    """What the user said in this conversation, on top of their profile."""

    allergens: list[str] = field(default_factory=list)
    unlabelled: list[str] = field(default_factory=list)  # said, but no menu can confirm it
    diet: str | None = None
    max_total: int | None = None
    max_eta: int | None = None

    def tighten(self, msg) -> None:
        self.allergens = sorted({*self.allergens, *msg.allergens})
        self.unlabelled = list(dict.fromkeys([*self.unlabelled, *msg.unlabelled]))
        if msg.diet:
            self.diet = stricter_diet(self.diet or "nonveg", msg.diet)
        self.max_total = msg.max_total or self.max_total  # money and time: the latest word wins
        self.max_eta = msg.max_eta or self.max_eta

    def apply(self, tool: str, args: dict) -> dict:
        """Merge limits into a tool call. A planner can narrow them but not drop them."""
        args = {k: v for k, v in args.items() if v is not None}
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
        if self.diet:
            args["diet"] = self.diet
        if tool == "search_restaurants":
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


class Tools:
    def __init__(self, client: Client):
        self._client = client
        self.calls = 0

    async def schemas(self) -> list[dict]:
        return [
            {"type": "function", "function": {"name": t.name, "description": t.description, "parameters": t.input_schema}}
            for t in (await self._client.list_tools()).tools
            if t.name not in HOST_ONLY
        ]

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
            data = {"error": {"code": "INVALID_INPUT", "message": raw[:400]}}
        return ToolResult(False, data, ms)


@asynccontextmanager
async def connect(token: str):
    http = httpx2.AsyncClient(headers={"Authorization": f"Bearer {token}"}, timeout=30)
    async with http, Client(streamable_http_client(settings.mcp_url, http_client=http)) as client:
        yield Tools(client)
