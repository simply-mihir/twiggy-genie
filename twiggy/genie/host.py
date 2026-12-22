"""One Genie turn.

The planner (LLM or rules) only finds food and edits the cart. The steps that commit money belong to this
file: it previews after every cart change, and it alone calls place_order, only when the user's whole
message is a yes to the preview they were just shown. The model never sees a confirmation id.
"""

import json
import logging
import re
import time
from collections.abc import AsyncIterator

from anyio import to_thread
from openai import OpenAIError

from ..config import settings
from ..db import Conversation, User, new_id, read, write
from ..services import auth, catalog
from . import planner_llm, understand
from .planner_rules import RulePlanner
from .tools import Limits, Tools, connect

log = logging.getLogger("twiggy.genie")
_CLAIMS_PLACED = re.compile(r"\border (?:has been |is |was )?(?:now )?(?:placed|confirmed)\b|\bplaced (?:your|the) order\b", re.I)


def has_safe_match(user: User, idea: str) -> bool:
    msg = understand.read(idea)
    return bool(catalog.search(
        user, query=" ".join(msg.words), max_price=msg.max_total, max_eta_minutes=msg.max_eta,
        min_spice=msg.min_spice, max_spice=msg.max_spice, limit=1).restaurants)


def _load(user_id: str, conversation_id: str | None) -> tuple[str, list, dict]:
    if conversation_id:
        with read() as s:
            c = s.get(Conversation, conversation_id)
            if c and c.user_id == user_id:
                return c.id, list(c.messages), dict(c.state)
    return new_id("cnv"), [], {}


def _save(cid: str, user_id: str, messages: list, state: dict) -> None:
    with write() as s:
        s.merge(Conversation(id=cid, user_id=user_id, messages=messages[-40:], state=state, updated_at=time.time()))


def _summary(name: str, r) -> str:
    """One readable line for the tool trace."""
    d = r.data
    if not r.ok:
        return r.message
    if name == "search_restaurants":
        n = sum(h["matching_dishes"] for h in d["restaurants"])
        held = f", {d['blocked_for_user']} withheld for your diet or allergies" if d["blocked_for_user"] else ""
        return f"{n} safe dishes at {len(d['restaurants'])} places{held}"
    if name == "get_menu":
        return f"{d['restaurant']['name']}: {len(d['dishes'])} dishes"
    if name in ("add_to_cart", "update_cart_item", "view_cart", "preview_order"):
        return f"{sum(i['quantity'] for i in d['items'])} items, ₹{d['total']}"
    if name in ("place_order", "track_order", "cancel_order"):
        return f"{d['status'].replace('_', ' ').lower()}, ₹{d['total']}"
    return "ok"


class Turn:
    def __init__(self, user: User, tools: Tools, state: dict, limits: Limits):
        self.user, self.tools, self.state, self.limits = user, tools, state, limits
        self.events: list[dict] = []
        self.cart: dict = {}
        self.changed = False
        self.reply = ""

    # --- tool access shared by both planners ---

    async def act(self, name: str, args: dict):
        args = self.limits.apply(name, args)
        r = await self.tools.call(name, args)
        shown = {k: v for k, v in args.items() if k != "confirmation_id"}
        self.events.append({"type": "tool", "name": name, "args": shown, "ok": r.ok, "summary": _summary(name, r), "ms": r.ms})
        if r.ok and name in ("add_to_cart", "update_cart_item", "view_cart"):
            self.changed |= name != "view_cart"
            self.cart = r.data
            self.events.append({"type": "cart", "cart": r.data})
        if r.ok and name == "search_restaurants":
            self.state["shown"] = [
                {"id": d["id"], "name": d["name"], "price": d["price"], "restaurant": h["name"]}
                for h in (r.data["restaurants"] or r.data["alternatives"])[:4] for d in h["dishes"][:2]
            ]
        if r.ok and name in ("track_order", "cancel_order"):
            self.events.append({"type": "order", "order": r.data})
        return r

    def say(self, text: str) -> None:
        text = ("\n\n" if self.reply else "") + text
        self.reply += text
        self.events.append({"type": "delta", "text": text})

    def drain(self) -> list[dict]:
        out, self.events = self.events, []
        return out

    # --- checkout, never delegated ---

    async def show_preview(self) -> None:
        """Preview, and if the user's own limit is in the way, ask whether to raise it. Raising is not ordering."""
        problem = await self.preview()
        if not problem:
            return
        over = self.state.get("over_limit")
        self.say(f"{problem} " + ("Shall I go over that limit this time? I'll show you the order before placing it."
                                  if over else "What would you like to change?"))

    async def preview(self) -> str | None:
        """Preview the cart and ask. Returns the problem if a limit does not hold."""
        self.state.pop("over_limit", None)
        self.state.pop("pending", None)
        r = await self.act("preview_order", {"max_total": self.limits.max_total, "max_eta_minutes": self.limits.max_eta})
        if not r.ok:
            err = r.data["error"]
            if r.code in ("OVER_MAX_TOTAL", "OVER_MAX_ETA"):
                self.state["over_limit"] = {"max_total": err["total"]} if r.code == "OVER_MAX_TOTAL" else {"max_eta": err["eta_minutes"]}
            return r.message
        p = r.data
        self.state["pending"] = p["confirmation_id"]
        self.events.append({"type": "preview", "preview": {k: v for k, v in p.items() if k != "confirmation_id"}})
        lines = "\n".join(f"• {i['quantity']} × {i['name']}: ₹{i['line_total']}" for i in p["items"])
        over = f"\nHeads-up: this is over your usual ₹{self.user.budget} budget." if p["over_budget"] else ""
        big = f"\nIt is above ₹{settings.reconfirm_above:,}, so I'll check with you twice." if p["requires_second_confirmation"] else ""
        self.say(f"{p['restaurant_name']}\n{lines}\nTotal ₹{p['total']}, about {p['eta_minutes']} min, to {p['delivery_address']}."
                 f"{over}{big}\nShall I place this order? (yes / no)")
        return None

    async def place(self) -> None:
        r = await self.act("place_order", {"confirmation_id": self.state.pop("pending")})
        if r.ok:
            self.limits.max_total = self.limits.max_eta = None
            self.state["last_order"] = r.data["order_id"]
            self.cart = {"items": [], "total": 0, "restaurant_id": None, "restaurant_name": None, "eta_minutes": None}
            self.events += [{"type": "cart", "cart": self.cart}, {"type": "order", "order": r.data}]
            self.say(f"Order placed with {r.data['restaurant_name']}! ₹{r.data['total']}, about {r.data['eta_minutes']} min. "
                     "I'll post updates here. You can cancel until the kitchen starts.")
        elif r.code == "SECOND_CONFIRMATION_REQUIRED":
            err = r.data["error"]
            self.state["pending"] = err["confirmation_id"]
            self.say(f"Just to be sure, because it's a big one: ₹{err['total']:,} in total. Place it? (yes / no)")
        elif r.code in ("CONFIRMATION_EXPIRED", "CART_CHANGED", "CONFIRMATION_INVALID", "CONFIRMATION_USED") and self.cart["items"]:
            self.say("That preview is out of date, so I haven't ordered anything. Here is the current one.")
            await self.show_preview()
        else:
            self.say(f"I couldn't place it. {r.message}")

    async def cancel(self) -> None:
        latest = await self.act("track_order", {})
        if not latest.ok:
            return self.say("You have no order to cancel.")
        if latest.data["status"] == "CANCELLED":
            return self.say("Your latest order is already cancelled.")
        r = await self.act("cancel_order", {"order_id": latest.data["order_id"]})
        self.say(f"Cancelled your order from {r.data['restaurant_name']}." if r.ok else r.message)


async def _llm(turn: Turn, history: list[dict], usage: planner_llm.Usage, quantity: int | None) -> AsyncIterator[dict]:
    tools = [t for t in await turn.tools.schemas() if t["function"]["name"] != "cancel_order"]
    allowed = {t["function"]["name"] for t in tools}
    tools = [planner_llm.slim_schema(t) for t in tools]
    messages = [{"role": "system", "content": planner_llm.system_prompt(
        turn.user, turn.limits, turn.cart, turn.state.get("shown", []),
        any(understand.is_hinglish(m["content"]) for m in history[-3:] if m["role"] == "user"), quantity)}, *history]
    may_retry = not turn.cart["items"]  # an edit the user asked for is theirs to decide, not the model's to undo
    for _ in range(settings.max_tool_rounds):
        final: dict = {}
        said_before = turn.reply
        async for piece in planner_llm.stream_reply(messages, tools, usage):
            if isinstance(piece, dict):
                final = piece
            else:
                turn.reply += piece
                yield {"type": "delta", "text": piece}
        messages.append(final)
        if calls := final.get("tool_calls"):
            if turn.reply != said_before:  # thinking aloud between tools is not part of the answer
                turn.reply = said_before
                yield {"type": "replace", "text": said_before}
            for c in calls:
                name = c["function"]["name"]
                try:
                    args = json.loads(c["function"]["arguments"] or "{}")
                    assert isinstance(args, dict)
                except (ValueError, AssertionError):
                    args = None
                if name not in allowed or args is None:
                    content = {"error": {"code": "INVALID_CALL", "message": "Unknown tool or malformed arguments."}}
                else:
                    content = (await turn.act(name, args)).data
                    for e in turn.drain():
                        yield e
                messages.append({"role": "tool", "tool_call_id": c["id"],
                                 "content": json.dumps(planner_llm.compact(content), ensure_ascii=False)[:12000]})
            continue
        if turn.changed and turn.cart["items"]:
            problem = await turn.preview() if may_retry else await turn.show_preview()
            if problem:
                may_retry = False
                messages.append({"role": "user", "content": f"[app] Preview refused: {problem} Fix the cart within the "
                                 "user's limits, or explain what is not possible."})
                for e in turn.drain():
                    yield e
                continue
        break
    else:
        turn.say("That took more steps than it should. Could you say it a bit more simply?")
    if _CLAIMS_PLACED.search(turn.reply):
        turn.say("To be clear: nothing has been ordered yet.")


async def _rules(turn: Turn, msg) -> None:
    turn.say(await RulePlanner(turn.act, turn.state, turn.limits, turn.cart, turn.user).run(msg))
    if turn.changed and turn.cart["items"]:
        await turn.show_preview()


async def run_turn(user: User, conversation_id: str | None, text: str, planner: str = "auto") -> AsyncIterator[dict]:
    """Yields UI events. planner: auto | llm | rules (the evals pin one)."""
    t0 = time.perf_counter()
    text = text.strip()
    cid, history, state = await to_thread.run_sync(_load, user.id, conversation_id)
    limits = Limits(**state.get("limits", {}))
    msg = understand.read(text)
    limits.tighten(msg)
    usage = planner_llm.Usage()
    use_llm = planner == "llm" or (planner == "auto" and settings.llm_enabled)
    engine = "host"
    yield {"type": "meta", "conversation_id": cid}

    token = await to_thread.run_sync(auth.issue_token, user.id, "genie", 600)
    turn = None
    try:
        async with connect(token) as tools:
            turn = Turn(user, tools, state, limits)
            cart = await tools.call("view_cart", {})
            turn.cart = cart.data
            # A yes only counts for the question asked in the message right before it.
            pending, offer = state.pop("pending", None), state.pop("offer", None)
            over_limit = state.pop("over_limit", None)
            asked_before = state.pop("asked", False)
            low = text.lower()

            if pending and understand.is_yes(text):
                state["pending"] = pending
                await turn.place()
            elif pending and understand.is_no(text):
                turn.say("Okay, not ordering. Your cart is still here if you want to change something.")
                if understand.CANCEL_ORDER.search(low) and state.get("last_order"):
                    turn.say("If you meant the order you already placed, say 'cancel my order' again.")
            elif offer and understand.is_yes(re.sub(r"\b(the )?first( one)?\b", "", low)):
                r = await turn.act("add_to_cart", offer)
                if r.code == "DIFFERENT_RESTAURANT":
                    state["offer"] = offer | {"replace_cart": True}
                    turn.say(f"Your cart has items from {turn.cart['restaurant_name']}. Clear it and start with this instead?")
                elif not r.ok:
                    turn.say(r.message)
                else:
                    await turn.show_preview()
            elif offer and msg.quantity and understand.EDIT_QTY.search(low) and not turn.cart["items"]:
                if (await turn.act("add_to_cart", offer | {"quantity": msg.quantity})).ok:
                    await turn.show_preview()
            elif understand.ADDRESS.search(low):
                turn.say("I can't change your address from chat, so nobody can redirect your food. Open Profile to update it.")
            elif over_limit and understand.is_yes(text):
                for name, value in over_limit.items():
                    setattr(limits, name, value)
                await turn.show_preview()
            elif understand.CLEAR.search(low):
                for i in turn.cart["items"]:
                    await turn.act("update_cart_item", {"dish_id": i["dish_id"], "quantity": 0})
                turn.say("Your cart is empty. What would you like?")
            elif understand.CANCEL_ORDER.search(low):
                await turn.cancel()
            elif turn.cart["items"] and understand.wants_checkout(text, msg):
                await turn.show_preview()
            elif question := understand.clarification(msg, not turn.cart["items"], asked_before):
                state["asked"] = True
                turn.say(question)
            elif use_llm:
                engine = "llm"
                past = [{"role": m["role"], "content": m["content"]} for m in history[-12:]]
                try:
                    async for e in _llm(turn, [*past, {"role": "user", "content": text}], usage, msg.quantity):
                        for queued in turn.drain():
                            yield queued
                        yield e
                except OpenAIError as e:
                    if planner == "llm":
                        raise
                    log.warning("LLM unavailable, using rules: %s", type(e).__name__)
                    engine = "rules-fallback"
                    if turn.changed:  # the cart already moved: show it, do not add more on top
                        turn.say("My language model dropped out, so here is where your cart stands.")
                        if turn.cart["items"]:
                            await turn.show_preview()
                    else:
                        await _rules(turn, msg)
            else:
                engine = "rules"
                await _rules(turn, msg)
            for e in turn.drain():
                yield e
    finally:
        if turn:
            state["limits"] = vars(limits)
            history += [{"role": "user", "content": text}, {"role": "assistant", "content": turn.reply or "(no reply)"}]
            await to_thread.run_sync(_save, cid, user.id, history, state)
        await to_thread.run_sync(auth.revoke, token)

    yield {"type": "done", "engine": engine, "tool_calls": turn.tools.calls, "ms": round((time.perf_counter() - t0) * 1000),
           "tokens_in": usage.input, "tokens_out": usage.output, "models": sorted(usage.models), "cost_usd": round(usage.cost, 6)}
