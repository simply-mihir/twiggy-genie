"""One Genie turn, as a LangGraph graph.

    route -> one of the host's own nodes (place, preview, cancel, ask, ...)            -> END
          -> certain, when code has understood every word                               -> END, or think if it got nowhere
          -> think <-> tools, then check                                                -> END
          -> rules, when there is no model or every model has failed                     -> END

The planner (LLM or rules) only finds food and edits the cart. The steps that commit money belong to the
host: it previews after every cart change, and it alone calls place_order, only when the user's whole
message is a yes to the preview they were just shown. The model never sees a confirmation id.
"""

import asyncio
import json
import logging
import operator
import re
import time
from collections.abc import AsyncIterator
from contextlib import aclosing
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from typing import Annotated, TypedDict

from anyio import CancelScope, to_thread
from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from openai import OpenAIError
from sqlalchemy import insert, select, update

from .. import guardrails, ratelimit
from ..config import settings
from ..db import Conversation, User, new_id, once
from ..errors import TwiggyError
from ..services import auth, suggest
from ..services.catalog import answers_to, dish_names, left_out, tokens
from . import asides, cover, intent, loosely, orderline, planner_llm, understand, whole
from . import decide as decide_
from .normalize import normalize
from .phrases import say
from .planner_rules import NO_DISH, RulePlanner, wanted
from .queue import Place
from .tools import WHY, Limits, Tools, connect, is_here

log = logging.getLogger("twiggy.genie")
_CLAIMS_PLACED = re.compile(r"\border (?:has been |is |was )?(?:now )?(?:placed|confirmed)\b|\bplaced (?:your|the) order\b"
                            r"|\border (?:ho gaya|kar diya|place (?:ho|kar))", re.I)

_DONE_WITH = re.compile(r"(?:done|ho gaya)\b[^.!?\n]*\d+ ×", re.I)  # "Done, 3 × Masala Dosa"
_CLAIMS_ADDED = re.compile(r"(?:^|[.!\n]\s*)(?:done[,!.]? )?added\b|\bi(?:['’]ve| have)?(?: just| now)? added\b|\b(?:has|have) been added to (?:your|the) cart\b"
                           r"|\b(?:add|daal) (?:kar )?(?:diya|di|diye)\b"
                           r"|\bi(?:['’]ve| have)?(?: just| now| also)? (?:swapped|switched|changed|replaced|removed|updated|set|made|put|upgraded|downgraded)\b (?!sure\b)"
                           r"|(?:^|[.!\n]\s*)(?:done[,!.]? )?(?:swapped|switched|replaced|removed|updated)\b|\b(?:badal|hata|rakh|bana|badha) (?:diya|di|diye)\b"
                           # "Aapka biryani ab 3 plates ho gaya hai"
                           r"|\b(?:\d+|ek|do|teen|ch?aar|paanch) (?:plates? |portions? )?(?:ho (?:gaya|gayi|gaye|gya)|kar (?:diya|di|diye))\b"
                           # A model that has read our own order summaries may write one itself, with nothing behind it.
                           r"|\bi picked \d+ ×|\btotal:? ₹ ?\d|\bshall i place (?:this|the|your) order|\border kar doon\b|\d+ × [^.!?]{3,60}\bchuna hai\b", re.I)


_LEASE_S = 180  # longer than any turn; it only matters if a process dies in the middle of one


def _claim(user_id: str, conversation_id: str | None) -> tuple[str, list, dict] | None:
    """Take this conversation for one turn. None while another turn has it, which would overwrite what this one saves.
    The check and the claim are one statement: of two turns that arrive together, the second finds it taken."""
    now = time.time()
    with once() as s:
        if conversation_id:
            theirs = Conversation.id == conversation_id, Conversation.user_id == user_id
            mine = s.execute(update(Conversation).where(*theirs, Conversation.busy_until <= now).values(busy_until=now + _LEASE_S)
                             .returning(Conversation.messages, Conversation.state).execution_options(synchronize_session=False)).first()
            if mine:
                return conversation_id, list(mine.messages), dict(mine.state)
            if s.scalar(select(Conversation.id).where(*theirs)):
                return None
        cid = new_id("cnv")
        s.execute(insert(Conversation).values(id=cid, user_id=user_id, messages=[], state={}, busy_until=now + _LEASE_S))
        return cid, [], {}


async def _wait_for_turn(user_id: str, conversation_id: str | None, place: Place) -> tuple[str, list, dict]:
    deadline = time.monotonic() + 60
    while not (mine := await to_thread.run_sync(_claim, user_id, conversation_id)):
        if time.monotonic() > deadline:
            raise TwiggyError("BUSY", "I'm still working on your last message. Try again in a moment.", 409)
        async with place.lent():
            await asyncio.sleep(0.25)
    return mine


def _save(cid: str, user_id: str, messages: list, state: dict, token: str) -> None:
    auth.revoke(token)  # first: it must end with the turn, even if saving fails
    with once() as s:
        s.execute(update(Conversation).where(Conversation.id == cid, Conversation.user_id == user_id)
                  .values(messages=messages[-40:], state=state, updated_at=time.time(), busy_until=0).execution_options(synchronize_session=False))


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
    if name == "start_group_order":
        return f"link for {d['restaurant_name']}"
    if name in ("place_order", "track_order", "cancel_order"):
        return f"{d['status'].replace('_', ' ').lower()}, ₹{d['total']}"
    return "ok"


def figures(text: str) -> set[int]:
    """The whole numbers in it, without ratings and the numbers in ids."""
    return {int(n) for n in re.findall(r"(?<![\w.])\d{1,6}(?![\w.]*\d)", text.replace(",", ""))}


class Turn:
    """What the nodes share: the user, their saved state, the cart, and the way to reach tools and the screen."""

    def __init__(self, user: User, tools: Tools, state: dict, limits: Limits, hinglish: bool, asked: list[dict]):
        self.user, self.tools, self.state, self.limits, self.hinglish = user, tools, state, limits, hinglish
        self.emit = lambda event: None  # set to the graph's stream writer
        self.cart: dict = {}
        self.changed = False
        self.by_code = False  # whether code itself read how many of each they want: then nothing is left to put right
        self.asking = False  # whether this reply asks for the yes that places an order
        self.reply = ""
        self.seen: list[dict] = []  # dishes the tools returned this turn
        self.elsewhere = False  # they have a cart, and what they ask for is sold, only not at that restaurant
        self.blocked: list[str] = []  # what the search found and may not be theirs, and why
        self.named: list[dict] = []  # dishes the reply names, when it gave their ids
        self.asked = asked  # dishes named in the previous reply, which this one may name again
        self.dishes: dict[str, dict] = {}  # the same, in full, by id
        self.instead: list[dict] = []  # what the last search suggested because it found nothing
        self.closed: list[str] = []  # restaurants the last search knows but found closed
        self.figures: set[int] = set()  # every number the tools returned this turn: the only prices a model may quote
        self.text, self.msg, self.before = "", None, []  # what they wrote, as it was read, and the cart they had then
        self.covered = False  # whether this reply has been held against the message
        self.exact: dict[str, tuple[dict, str]] = {}  # dish id -> (dish, restaurant), when the last search found just that

    # --- tool access shared by both planners ---

    async def act(self, name: str, args: dict):
        args = self.limits.apply(name, args)
        r = await self.tools.call(name, args)
        shown = {k: v for k, v in args.items() if k != "confirmation_id"}
        self.emit({"type": "tool", "name": name, "args": shown, "ok": r.ok, "summary": _summary(name, r), "ms": r.ms})
        self.figures |= figures(json.dumps(r.data))
        if r.ok and name in ("add_to_cart", "update_cart_item", "view_cart"):
            self.changed |= name != "view_cart"
            self.cart = r.data
            self.emit({"type": "cart", "cart": r.data})
        if r.ok and name == "search_restaurants":
            self.closed = r.data.get("closed_restaurants") or []
            self.exact = {d["id"]: (d, h["name"]) for h in r.data["restaurants"] for d in h["dishes"]} if r.data["match"] == "exact" else {}
            for h in r.data["restaurants"] or r.data["alternatives"]:
                self._saw(h, h["dishes"])
            self.instead = [] if r.data["restaurants"] else [
                {"name": h["dishes"][0]["name"], "price": h["dishes"][0]["price"], "restaurant": h["name"]}
                for h in r.data["alternatives"]]
        if r.ok and name == "get_menu":
            self._saw(r.data["restaurant"], [d for d in r.data["dishes"] if d["safe_for_user"]])
        if r.ok and name in ("track_order", "cancel_order"):
            self.emit({"type": "order", "order": r.data})
        if r.ok and name == "start_group_order":
            self.emit({"type": "group", "group": r.data})
        return r

    def _saw(self, restaurant: dict, dishes: list[dict]) -> None:
        self.dishes |= {d["id"]: d for d in dishes}
        self.seen += [{"id": d["id"], "name": d["name"], "price": d["price"], "restaurant": restaurant["name"],
                       "restaurant_id": restaurant["id"]} for d in dishes]

    def offered(self) -> list[dict]:
        """What the reply actually names, in its order, with ids: so 'the first one' next turn is a lookup, not a guess."""
        text = self.reply.lower()
        dishes = [*self.seen, *self.asked]
        spots, taken = {}, []  # where each dish name stands; "Masala Dosa" is not named by "Mysore Masala Dosa (Combo)"
        base = lambda d: d["name"].split(" (")[0]  # noqa: E731  models often leave out the "(Combo)"
        for name in sorted({n for d in dishes for n in (d["name"], base(d))}, key=len, reverse=True):
            at = text.find(name.lower())
            while any(a <= at < b for a, b in taken):
                at = text.find(name.lower(), at + 1)
            if at >= 0:
                spots[name] = at
                taken.append((at, at + len(name)))
        said = {d["name"]: d["name"] if d["name"] in spots else base(d) for d in dishes if d["name"] in spots or base(d) in spots}
        served = {d["restaurant"] for d in dishes if d["name"] in said}  # named as the place of a dish, not as a choice of its own
        found = {}
        for d in dishes:
            place = text.find(d["restaurant"].lower())
            if d["name"] in said:
                # The same dish is often sold at several places and prices. What stands between this name and the next is about it.
                at = spots[said[d["name"]]]
                about = text[at:min((x for x in spots.values() if x > at), default=len(text))]
                key, fit = (at, said[d["name"]]), 4 * (d["restaurant"].lower() in about) + 2 * (f"₹{d['price']}" in about) + (place >= 0)
            elif place >= 0 and d["restaurant"] not in served:
                key, fit = (place, d["restaurant"]), 0
            else:
                continue
            if key not in found or fit > found[key][0]:
                found[key] = (fit, d)
        named = [d for (_, _), (_, d) in sorted(found.items(), key=lambda x: x[0][0])]
        return named[:8]

    def say(self, text: str) -> None:
        text = ("\n\n" if self.reply else "") + text
        self.reply += text
        self.emit({"type": "delta", "text": text})

    def withdraw(self, back_to: str = "") -> None:
        if self.reply != back_to:
            self.reply = back_to
            self.emit({"type": "replace", "text": back_to})

    def phrase(self, key: str, **values) -> str:
        return say(key, self.hinglish, **values)

    # --- checkout, never delegated ---

    def left_unsaid(self) -> str:
        """What they asked for that neither the cart nor the reply accounts for (cover.py). Said once."""
        if self.covered or not self.msg:
            return ""
        self.covered = True
        out = []
        if what := cover.unspoken(self.text, self.reply):
            out.append(self.phrase("unspoken", what=", ".join(what)))
        if self.changed and (what := cover.missed(self.text, self.msg, self.reply, self.before, self.cart.get("items", []))):
            out.append(self.phrase("missed", what=", ".join(w.title() for w in what)))
        return " ".join(out)

    async def show_preview(self) -> None:
        """Preview, and if the user's own limit is in the way, ask whether to raise it. Raising is not ordering."""
        if self.changed and self.msg and not self.by_code:
            items = self.cart.get("items", [])
            unasked = cover.grew(self.text, self.before, items) | cover.uninvited(self.text, self.before, items)
            if unasked:  # and what was said about it was not so either: "I added your idli again"
                true = "".join(x for x in re.split(r"(?<=[.!?\n])(?=\s|$)", self.reply) if not (_CLAIMS_ADDED.search(x.strip()) or _DONE_WITH.match(x.strip()))).strip()
                self.withdraw(true)
            for dish, n in (cover.miscounted(self.text, self.before, items) | unasked).items():
                if n <= settings.max_quantity:
                    await self.act("update_cart_item", {"dish_id": dish, "quantity": n})
        if late := self.left_unsaid():
            self.say(late)
        problem = await self.preview()
        if not problem:
            return
        over = self.state.get("over_limit")
        self.say(f"{problem} {self.phrase('over_limit' if over else 'change')}")

    async def preview(self) -> str | None:
        """Preview the cart and ask. Returns the problem if a limit does not hold."""
        self.state.pop("over_limit", None)
        self.state.pop("pending", None)
        r = await self.act("preview_order", {"max_total": self.limits.max_total, "max_eta_minutes": self.limits.max_eta})
        if not r.ok:
            err = r.data["error"]
            if r.code == "OVER_MAX_TOTAL":
                self.state["over_limit"] = {"max_total": err["total"]}
                return self.phrase("over_total", total=err["total"], limit=err["max_total"])
            if r.code == "OVER_MAX_ETA":
                self.state["over_limit"] = {"max_eta": err["eta_minutes"]}
                return self.phrase("over_eta", eta=err["eta_minutes"], limit=err["max_eta_minutes"])
            return r.message
        p = r.data
        self.state["pending"] = p["confirmation_id"]
        self.emit({"type": "preview", "preview": {k: v for k, v in p.items() if k != "confirmation_id"}})
        by = lambda i: f" ({i['added_by']})" if i.get("added_by") else ""  # noqa: E731
        lines = [p["restaurant_name"], *(f"• {i['quantity']} × {i['name']}{by(i)}: ₹{i['line_total']}" for i in p["items"]),
                 self.phrase("total", total=p["total"], eta=p["eta_minutes"], address=p["delivery_address"])]
        big = p["total"] > settings.reconfirm_above
        if p["over_budget"]:
            twice = p["requires_second_confirmation"] and not big
            lines.append(self.phrase("over_own_budget" if twice else "over_budget", budget=self.user.budget))
        if big:
            lines.append(self.phrase("big", limit=f"{settings.reconfirm_above:,}"))
        if unlabelled := [*self.limits.unlabelled, *p["unchecked_allergens"]]:
            lines.append(self.phrase("unlabelled", what=", ".join(dict.fromkeys(unlabelled))))
        self.say("\n".join([*lines, self.phrase("ask")]))
        self.asking = True
        self.emit({"type": "ask"})
        return None

    async def place(self) -> None:
        r = await self.act("place_order", {"confirmation_id": self.state.pop("pending")})
        if r.ok:
            self.limits.max_total = self.limits.max_eta = None
            for done in ("passed", "wish"):
                self.state.pop(done, None)
            self.state["last_order"] = r.data["order_id"]
            self.cart = {"items": [], "total": 0, "restaurant_id": None, "restaurant_name": None, "eta_minutes": None}
            self.emit({"type": "cart", "cart": self.cart})
            self.emit({"type": "order", "order": r.data})
            self.say(self.phrase("placed", restaurant=r.data["restaurant_name"], total=r.data["total"], eta=r.data["eta_minutes"]))
        elif r.code == "SECOND_CONFIRMATION_REQUIRED":
            err = r.data["error"]
            self.state["pending"] = err["confirmation_id"]
            big = err["total"] > settings.reconfirm_above
            self.say(self.phrase("second" if big else "second_budget", total=f"{err['total']:,}", budget=self.user.budget))
            self.asking = True
            self.emit({"type": "ask"})
        elif r.code in ("CONFIRMATION_EXPIRED", "CART_CHANGED", "CONFIRMATION_INVALID", "CONFIRMATION_USED") and self.cart["items"]:
            self.say(self.phrase("stale"))
            await self.show_preview()
        else:
            self.say(self.phrase("not_placed", why=r.message))

    async def cancel(self) -> None:
        latest = await self.act("track_order", {})
        if not latest.ok:
            return self.say(self.phrase("cancel_none"))
        if latest.data["status"] == "CANCELLED":
            return self.say(self.phrase("cancel_already"))
        r = await self.act("cancel_order", {"order_id": latest.data["order_id"]})
        if r.ok:
            return self.say(self.phrase("cancelled", restaurant=r.data["restaurant_name"]))
        status = r.data["error"].get("order_status", "").replace("_", " ").lower()
        self.say(self.phrase("cancel_late", status=status) if status else r.message)


# --- the graph --------------------------------------------------------------------------------

class State(TypedDict, total=False):
    next: str
    messages: Annotated[list[dict], operator.add]
    rounds: int
    retried: bool


@dataclass
class Ctx:
    turn: Turn
    msg: understand.Message
    text: str
    planner: str
    history: list[dict]
    usage: planner_llm.Usage = field(default_factory=planner_llm.Usage)
    engine: str = "host"
    tools: list[dict] = field(default_factory=list)
    had_cart: bool = False
    before: list[dict] = field(default_factory=list)  # what was in the cart when they wrote
    pending: str | None = None
    offer: dict | None = None
    asked: list[dict] = field(default_factory=list)  # dishes named in the previous reply, if it was a question
    over_limit: dict | None = None
    place: Place | None = None
    line: str | None = None  # the message in plain words, if a model was asked for that
    line_asked: bool = False
    cant: tuple[str, str] | None = None  # what else they asked for, that nobody here can do. Said once
    until: float = field(default_factory=lambda: time.monotonic() + settings.llm_turn_s)  # when the models have had their time
    instead: str | None = None  # the dish we had just suggested something else for
    hurry: bool = False  # they want the confirmation skipped. It never is
    beyond: bool = False  # they asked for something nobody here can do, and have been told
    medicine: bool = False  # they asked about a dose. That is not ours to answer, whatever else we do
    asks_stock: bool = False  # "do you have ...?"
    vague: str | None = None  # where to go if not even a model can make something of it
    settled: bool = False  # they have just told us whether to leave out what they mentioned
    then: str = ""  # where the message goes if one line cannot hold it
    agreed: bool = False  # the message as they typed it, with nothing taken out, is a yes


Run = Runtime[Ctx]


async def _not_all_sold(c: Ctx) -> str | None:
    """"Add 2 lemon rice and a burger": the rice, and a word about the burger. None if every one of them is sold here or elsewhere."""
    turn, text = c.turn, c.text
    if not (parts := understand.wishes_for_each(text, c.msg, [i["name"] for i in turn.cart["items"]])):
        return None
    planner = RulePlanner(turn.act, turn.state, turn.limits, turn.cart, turn.user, turn.hinglish)
    sold = [await planner.search(understand.Message(text=" ".join(p.words), words=p.words), 1, limit=3) for p in parts]
    turn.exact = {}
    here = [f.get("match") == "exact" or bool(f.get("blocked_for_user")) for f in sold]
    if all(here):
        return None
    for k in ("pending", "offer", "over_limit"):
        turn.state.pop(k, None)
    none = [understand.as_said(p.words, text) for p, ok in zip(parts, here, strict=True) if not ok]
    rest = " and ".join(f"{p.quantity or 1} {understand.as_said(p.words, text)}" for p, ok in zip(parts, here, strict=True) if ok)
    said = turn.phrase("not_within" if turn.limits.max_total or turn.limits.max_eta else "not_found", what=(" aur " if turn.hinglish else " and ").join(none),
                       city=turn.user.city, **({"be": "are"} if len(none) > 1 else {}))
    return f"{said} {await planner.run(understand.read(f'add {rest}'))}" if rest else said


async def _aside(c: Ctx, places: list[str]) -> str | None:
    """What asides.py can read, answered or done. None leaves the message to everything below."""
    turn, msg, text, empty = c.turn, c.msg, c.text, not c.turn.cart["items"]
    if key := asides.aside(text, msg, empty):
        if key == "no_override" and c.hurry:
            turn.withdraw()  # it says so too
        return turn.phrase(key)
    planner = RulePlanner(turn.act, turn.state, turn.limits, turn.cart, turn.user, turn.hinglish)
    if (day := asides.asks_day(text)) is not None:
        now = datetime.now(timezone(timedelta(hours=5, minutes=30)))
        return turn.phrase("day_is", day=now.strftime("%A"), date=f"{now.day} {now:%B}", time=f"{now:%I:%M %p}".lstrip("0"), holiday=turn.phrase("holidays") if day.endswith("holiday") else "")
    if asides.someone_elses(text, msg):
        return turn.phrase("not_theirs")
    if asides.asks_repeat(text) and c.history:
        if c.offer:
            turn.state["offer"] = c.offer
        return turn.phrase("view", items=", ".join(f"{i['quantity']} × {i['name']}" for i in turn.cart["items"])) if not empty else c.history[-1]["content"]
    if empty and asides.asks_any_menu(text) and (said := await planner.places()):
        return said
    if what := asides.nothing_with(text, msg):
        return turn.phrase("nothing_with", what=what)
    if asides.asks_my_address(text):
        return turn.phrase("my_address", address=turn.user.address)
    if asides.asks_my_orders(text) and (past := await turn.act("get_past_orders", {"limit": 20})).ok:
        if not (had := past.data["orders"]):
            return turn.phrase("no_past")
        n = "20 orders or more" if len(had) == 20 else f"{len(had)} order{'s' * (len(had) > 1)}"
        return turn.phrase("my_orders", n=n, last=had[0]["restaurant_name"])
    if (n := asides.asks_serves(text)) is not None and not msg.has_limits:
        have = sum(i["quantity"] for i in turn.cart["items"])
        return turn.phrase("no_serves") + (" " + turn.phrase("one_each", have=have, n=n) if len(turn.cart["items"]) == 1 and have < n else "")
    if asides.asks_picture(text):
        return turn.phrase("no_pictures")
    if not empty and asides.asks_if_exact(text):
        return turn.phrase("estimate")
    if asides.asks_after_yes(text):
        return turn.phrase("until_kitchen")
    if asides.asks_dish_hours(text, msg) and (said := await planner.dish_hours(msg)):
        return said
    if place := asides.which_place(text, places):
        return await planner.facts(understand.read(f"what does {place} have?"))
    if asides.asks_if_placed(text):
        return turn.phrase("not_yet") if not empty else await planner.run(understand.read("where is my order"))
    if what := asides.afresh(text):
        for i in turn.cart["items"]:
            await turn.act("update_cart_item", {"dish_id": i["dish_id"], "quantity": 0})
        return await planner.run(understand.read(what))
    if len(named := {d["restaurant"] for d in c.asked}) == 1 and empty and asides.about_that_place(text, msg):
        return await planner.facts(replace(understand.read(f"what does {named.pop()} have?"), min_spice=msg.min_spice, max_spice=msg.max_spice, dish_diet=msg.dish_diet))
    if c.offer and empty and (n := asides.yes_and(text)) and n <= settings.max_quantity:
        c.offer = c.offer | {"quantity": n}
        r = await turn.act("add_to_cart", c.offer)
        return turn.phrase("added", what=f"{n} × {next((d['name'] for d in c.asked if d['id'] == c.offer['dish_id']), 'dish')}") if r.ok else r.message
    if two := asides.which_feels(text):
        found = await planner._compare(understand.read(two)) if empty else None
        return f"{turn.phrase('not_listed')} {found}" if found else turn.phrase("not_listed")
    if asides.asks_unlisted(text, msg):
        food = " ".join(w for w in msg.words if understand.is_food_word(w))
        found = await planner.top(understand.read(food), 3, least=1) if empty and food else None
        return f"{turn.phrase('not_listed')} {found}" if found else turn.phrase("not_listed")
    if empty and (had := asides.something_else(text, msg)):
        rest = replace(msg, text="", words=[], odd=[], uncheckable=[], without=list(dict.fromkeys([*msg.without, *had[0]])))
        if found := await planner.top(rest, 3, "something_else", least=1):
            what = {"heavy": "heaviness", "oily": "oil", "creamy": "cream"}[had[1]] if had[1] and turn.hinglish else f"how {had[1]} a dish is"
            return f"{turn.phrase('unlabelled', what=what)} {found}" if had[1] else found
    if empty and asides.two_places(text):
        return turn.phrase("two_places")
    if empty and asides.asks_for_unsold(text, msg):
        return await planner._order(msg)
    if asides.asks_drink(text, msg) and not (await turn.act("search_restaurants", {"query": "drink", "limit": 1})).data.get("match") == "exact":
        return turn.phrase("no_drinks")
    if empty and (both := asides.beside(text)):
        asked, order = both
        said = turn.phrase(key) if (key := asides.aside(asked, understand.read(asked), True)) else await planner.hours()
        return f"{re.sub(r'(?<=[.!]) [^.!?]*[?]$', '', said)} {await planner.run(understand.read(order))}"
    if empty and (rest := asides.without_drink(text)) and understand.certain(rest, order := understand.read(rest), True):
        return f"{turn.phrase('no_drinks')} {await planner.run(order)}"
    if asides.asks_menu(text, msg):
        return await planner.facts(understand.read(f"what does {msg.restaurant} have?"))
    if asides.asks_hours(text) and not any(map(understand.is_food_word, msg.words)):
        return await (planner.facts(understand.read(f"is {msg.restaurant} open?")) if msg.restaurant else planner.hours())
    if empty and (dish := asides.doubted(text)):
        turn.limits.dish["without"] = []
        return await planner.facts(understand.read(dish))
    if kind := asides.places_of(text):
        return await planner.places(cuisine=kind)
    if asides.best_places(text, msg):
        return await planner.places(best=True)
    if asides.asks_places(text, msg):
        return await planner.places(msg.min_rating)
    if asides.asks_what_comes_with(text) and not msg.has_limits:
        return turn.phrase("comes_with")
    if not empty:
        if asides.halve(text) and len(turn.cart["items"]) == 1 and (n := turn.cart["items"][0]["quantity"]) > 1:
            old = turn.cart["items"][0]
            if (await turn.act("update_cart_item", {"dish_id": old["dish_id"], "quantity": n // 2})).ok:
                return turn.phrase("quantity", what=f"{n // 2} × {old['name']}")
        if asides.half_price(text, msg):
            return await planner.half_price()
        if asides.trims(text, msg):
            return await planner.trim(msg.max_total)
        names = [i["name"] for i in turn.cart["items"]]
        if asides.for_a_guest(text):
            return await planner.one_here("", veg=True)
        if kind := asides.another_kind(text, names):
            return await planner.one_here(kind)
        if asides.what_else(text, msg):
            return await planner.facts(understand.read(f"what does {turn.cart['restaurant_name']} have?"))
        if len(names) == 1 and (size := asides.names_size(text)):
            return await planner.size(size)
        if len(names) == 1 and (new := asides.meant(text)):
            return await planner.run(understand.read(f"change {names[0].split(' (')[0]} to {new}"))
        if asides.more_but(text) and len(turn.cart["items"]) == 1:
            return await planner.one_more_but(msg)
        if what := asides.keeps(text, [i["name"] for i in turn.cart["items"]]):
            return await planner._keep_only(understand.read(what))
        if len(turn.cart["items"]) == 1 and asides.cheaper_place(text, msg):
            return await planner.cheaper_place()
        if len(turn.cart["items"]) == 1 and asides.sooner(text, msg):
            return await planner.sooner(asides.another_place(text))
        if len(turn.cart["items"]) == 1 and asides.better_place(text, msg):
            return await planner.better_place()
        if len(turn.cart["items"]) == 1 and asides.not_there(text, msg):
            return await planner.elsewhere()
        if understand.kind(text, msg) == "order" and not msg.words and asides.wants_top(text) and (said := await planner.top(msg, 3)):
            return said
        if len(turn.cart["items"]) == 1 and (n := asides.heat_of_one(text, msg)) and (said := await planner.split_heat(n, msg)):
            return said
        if len(turn.cart["items"]) > 1 and (words := asides.drops(text, msg, [i["name"] for i in turn.cart["items"]])):
            return await planner._remove(replace(msg, words=words, without=[]))
        if (what := not asides.drops_kind(text, names) and asides.absent(text, msg, [i["name"] for i in turn.cart["items"]])):
            return f"{turn.phrase('not_in_cart', what=what)} {planner._describe_cart()}"
        if (what := asides.takes_the_out(text)) and planner._line(understand.read(what).words, only_named=True):
            return await planner.run(understand.read(what))
        if kind := asides.drops_kind(text, names):
            return await planner.drop_kind(kind)
        if asides.drops_sweet(text):
            return await planner.drop_sweet()
        if len(turn.cart["items"]) == 1 and (by := asides.next_by(text, msg)):
            ranked = (asides.ranked_food(m["content"]) for m in reversed(c.history) if m["role"] == "user" and not asides.next_by(m["content"], understand.read(m["content"])))
            return await planner.after(by, next((f for f in ranked if f is not None), None))
        if len(turn.cart["items"]) == 1 and not (c.asked or c.offer):
            if part := asides.one_of_them(text):
                return await planner.split_off(*part)
            if n := asides.bare_count(text):
                return await planner.run(understand.read(f"make it {n}"))
            if new := asides.instead(text) or asides.keeps(text, [turn.cart["items"][0]["name"]], here=False):
                return await planner.run(understand.read(f"change {turn.cart['items'][0]['name'].split(' (')[0]} to {new}"))
        if food := understand.adds(text, msg, names) or understand.wishes_for(text, msg, names):
            words = [w for w in dict.fromkeys(msg.words) if w in food]
            looks = [await planner.search(understand.Message(text=" ".join(ws), words=ws), 1, limit=3) for ws in ([words] if len(words) < 2 else [words, *([w] for w in words)])]
            turn.exact = {}
            if not any(f.get("match") == "exact" or f.get("blocked_for_user") for f in looks):  # nobody near sells it. Code can say so, and a model might bring something else
                limited = turn.limits.max_total or turn.limits.max_eta
                return turn.phrase("not_within" if limited else "not_found", what=understand.as_said(words, text), city=turn.user.city)
        if understand.goes_beside(text, msg, names) and not (msg.has_limits or msg.allergens or msg.maybe or msg.unlabelled or msg.uncheckable or msg.restaurant):
            menu = await turn.act("get_menu", {"restaurant_id": turn.cart["restaurant_id"], "only_safe": True})
            fits = [d for d in menu.data.get("dishes", []) if understand.accompanies(d["name"], names)] if menu.ok else []
            if menu.ok and not fits:  # and if there are, a model chooses best
                return turn.phrase("nothing_beside", restaurant=turn.cart["restaurant_name"])
        return None
    if understand.wants_back(text):
        order = (await turn.act("track_order", {})).data
        return turn.phrase("undo_order" if order.get("status") in ("PLACED", "ACCEPTED") else "nothing_to_undo")
    if c.asked and (out := asides.takes_out(text)):
        before = next((m["content"] for m in reversed(c.history) if m["role"] == "user" and m["content"] != text), "")
        left = [w for w in understand.read(before).words if understand.is_food_word(w) and w not in out]
        for words in ([left] if left else []) + [[]]:
            if found := await planner.top(understand.Message(text="", words=words, without=[*msg.without, *out]), 3, "something_else", least=1):
                return found
    if asides.minds_colour(text, msg):
        mild = 2 if understand._FOR_A_CHILD.search(normalize(text)) else None
        found = await planner.top(replace(msg, text="", words=[], odd=[], unknown=[], without=[*msg.without, "dessert"], max_spice=msg.max_spice or mild), 3, least=1)
        return f"{turn.phrase('unlabelled', what='what colour a dish is')} {found or ''}".strip()
    if n := asides.again_but(text):
        return await planner.again(n)
    if asides.wants_again(text, msg):
        return await planner.again()
    if asides.had_before(text) and not (await turn.act("track_order", {})).data.get("items"):
        return turn.phrase("no_past")
    if msg.maybe or msg.unlabelled or msg.restaurant:
        return None
    if msg.uncheckable == ["portion size"] and understand.certain(plain := asides.no_portion(text), order := understand.read(plain), True):
        return await planner.normal_plate(order)
    if msg.uncheckable and {*msg.uncheckable} <= {"how oily a dish is", "how creamy a dish is"} and understand.certain(plain := asides.no_feel(text), order := understand.read(plain), True):
        return await planner.run(order)  # the preview says that no menu tells
    if (rest := asides.dislikes_and_wants(text, msg)) and understand.certain(rest, order := understand.read(rest), True):
        return await planner.run(replace(order, without=list(dict.fromkeys([*order.without, *msg.without]))))
    if asides.says_pricey(text, msg):
        return await planner.top(understand.Message(text=""), 3, "pricey", sort="price")
    if asides.wants_exactly(text, msg) and not msg.uncheckable:
        return await planner.nearest(msg)
    if kinds := asides.asks_kinds(text, msg) or asides.which_have(text, msg):
        return await planner.kinds(kinds)
    if len(c.asked) and (more := asides.other_heat(text)) and (said := await planner.heat_of(c.asked, more)):
        return said
    if asides.only_allergy(text, msg) and (found := await planner.top(replace(msg, text=""), 3, least=1)):
        return f"{turn.phrase('noted', what=', '.join(msg.allergens).replace('_', ' '))} {found}"
    if asides.asks_ingredients(text, msg):
        return f"{turn.phrase('ingredients')} {await planner._answer(msg)}"
    if asides.asks_breakfast(text, msg) and (said := await planner.breakfast(msg)):
        return said
    if (n := asides.wants_top(text)) and not msg.quantity:
        return await planner.top(msg, n)
    if n := asides.nth(text):
        return await planner.nth(msg, *n, add=not understand.is_question(text))
    if (two := asides.diet_for_another(text)) and guardrails.stricter_diet(turn.user.diet, turn.limits.diet) == "nonveg" and (said := await planner.for_two(two[0], understand.read(two[1]))):
        return said
    if (counts := asides.veg_and_not(text, msg)) and guardrails.stricter_diet(turn.user.diet, turn.limits.diet) == "nonveg":
        turn.limits.dish["diet"] = None  # "veg" was said of half of them
        return await planner.halves(msg, *counts)
    last = c.history[-1]["content"] if c.history else ""
    if understand.is_yes(text) and not (c.offer or c.over_limit or c.asked or "?" in last):
        return turn.phrase("ask_mood")  # a yes to nothing
    return None


async def _no_longer_fits(c: Ctx) -> bool:
    """An allergy or a diet named with food in the cart: what does not fit comes out first, whatever else the message asks for, and whoever plans the reply.
    "Make it two, I'm allergic to prawns" once made it two prawn curries, which could then not be ordered. True if that was all there was to do."""
    turn, msg = c.turn, c.msg
    if understand.is_question(c.text) or c.agreed:
        return False
    menu = await turn.act("get_menu", {"restaurant_id": turn.cart["restaurant_id"], "only_safe": True} | ({"diet": "veg"} if msg.diet in ("veg", "vegan") else {}))
    safe = {d["id"] for d in menu.data["dishes"]} if menu.ok else None
    if safe is None or not (clash := [i for i in turn.cart["items"] if i["dish_id"] not in safe]):
        return False
    here = {w for i in clash for w in map(understand.stem, re.findall(r"[a-z]+", i["name"].lower()))}
    if not [w for w in msg.words if understand.is_food_word(w) and w != "meat" and w not in here]:
        c.engine = "rules"
        turn.say(await RulePlanner(turn.act, turn.state, turn.limits, turn.cart, turn.user, turn.hinglish).recheck(msg))
        return True
    for i in clash:
        await turn.act("update_cart_item", {"dish_id": i["dish_id"], "quantity": 0})
    turn.say(turn.phrase("took_out", what=", ".join(i["name"] for i in clash)))
    return False


def _edit(text: str, items: list[dict], has_order: bool) -> whole.Change | None:
    """The strict reading of an edit, or else the one that goes by the evidence."""
    if found := whole.change(text, items):
        return found
    return None if has_order and re.search(r"\bcancel", normalize(text)) and "@" not in whole.mark(normalize(text), items) else loosely.change(text, items)


def _plainly(said: str, items: list[dict], state: dict) -> tuple[str, list[str]] | None:
    """What our own small model makes of it, unless code has read every word or something else is being asked."""
    if items and state.get("pending") and intent.agrees(said, items):
        return None  # "place the order for 2 chettinad chicken", which is the order that was shown
    if understand.is_yes(said) or items and state.get("last_order") and re.search(r"\bcancel", normalize(said)) and "@" not in whole.mark(normalize(said), items) or not items and (state.get("maybe") or state.get("offer")) or items and state.get("offer"):
        return None
    msg = understand.read(said)
    if items and understand.takes_out_nothing(said, msg, [i["name"] for i in items]):
        return None  # "take the dessert out", with only a biryani there: it must not be read as the biryani
    if items and understand.certain(said, msg, False) and (asked := intent.read(said, items)) and asked[0] in ("how long will it take?", "how spicy is it?"):
        return asked  # "confirm the delivery time estimate for 1 paneer salad": a question, answered with one
    if items and not (msg.has_limits or msg.maybe or msg.unlabelled) and (n := intent.as_many(said, items)):
        return n
    if understand.certain(said, msg, not items) or understand.asks_last_time(said) or understand.asks_nutrition(said) or understand.asks_popular(said, msg):
        return None
    try:
        meant = intent.read(said, items, placed=not items and bool(state.get("last_order")))
    except Exception:  # one reader of several: without it the message goes the way it always went
        log.exception("the local model could not read a message")
        return None
    read = whole.change(said, items) if items else None
    if items and (msg.allergens or msg.maybe or msg.unlabelled) and meant and meant[1] != ["as_listed"]:
        return None  # "make it two, I'm allergic to prawns": the second half matters more
    if not read:
        return meant
    # Both have read it. Where they do not agree, the one that has seen thousands of messages is right more often than a list of words.
    other = whole.change(meant[0], items) if meant and meant[0] else None
    return meant if other and other.counts and read.counts and {**{i["dish_id"]: i["quantity"] for i in items}, **other.counts} != {**{i["dish_id"]: i["quantity"] for i in items}, **read.counts} else None


async def route(_: State, runtime: Run) -> dict:
    """Ask, act or answer: decided by code, before any model is involved."""
    c = runtime.context
    turn, msg, text, state = c.turn, c.msg, c.text, c.turn.state
    turn.emit = runtime.stream_writer
    low, empty = normalize(text), not turn.cart["items"]
    c.asks_stock = "?" in text and bool(understand.ASKS_STOCK.search(low))
    if c.medicine:
        turn.say(turn.phrase("no_medicine"))
        if not text:
            return {"next": END}
    if c.hurry:
        turn.say(turn.phrase("always_ask"))
        if not text:
            return {"next": END if empty else "preview"}
    if c.beyond and not text:
        return {"next": END if empty else "preview"}
    if not empty and (msg.allergens or msg.diet) and await _no_longer_fits(c):
        return {"next": "preview" if turn.cart["items"] else END}
    empty = not turn.cart["items"]
    c.had_cart, c.before = not empty, list(turn.cart["items"])
    was_there = state.pop("taken_out", None)
    simple = c.planner != "llm" and not settings.llm_always  # code may answer by itself
    back = False
    if simple and was_there and (not empty and was_there["restaurant_id"] == turn.cart["restaurant_id"] and understand.wants_both(text)
                                 or (empty or was_there["restaurant_id"] == turn.cart["restaurant_id"])
                                 and (understand.wants_back(text) or (back := asides.goes_back(text, [i["name"] for i in was_there["items"]])))):
        for old in was_there["items"]:  # "no wait, both": what we have just swapped out comes back
            await turn.act("add_to_cart", {"dish_id": old["dish_id"], "quantity": old["quantity"]})
        for new in was_there.get("for", []) if back else []:  # and what took its place goes
            await turn.act("update_cart_item", {"dish_id": new, "quantity": 0})
        c.engine = "rules"
        await turn.show_preview()
        return {"next": END}
    if simple and not empty and understand.wants_both(text) and len({d["id"] for d in c.asked} - {i["dish_id"] for i in c.before}) == 1:
        more = next(d for d in c.asked if d["id"] not in {i["dish_id"] for i in c.before})  # we asked about one more dish: "both"
        if (await turn.act("add_to_cart", {"dish_id": more["id"], "quantity": 1})).ok:
            c.engine = "rules"
            await turn.show_preview()
            return {"next": END}
    if simple and not empty and understand.back_to_order(text):
        return {"next": "preview"}
    if simple and asides.asks_untold(text, msg, empty):
        c.engine = "rules"
        turn.say(turn.phrase("not_listed"))
        if state.get("pending"):
            await turn.show_preview()
        return {"next": END}
    if simple and not empty and cover.only_wrong(text):
        turn.say(turn.phrase("so_far"))
        await turn.show_preview()
        return {"next": END}
    if simple and not empty and understand.for_the_kitchen(text, msg):
        turn.say(turn.phrase("as_listed"))
        await turn.show_preview()
        return {"next": END}
    if (simple and not empty and not (understand.ADD.search(low) or understand.SWAP.search(low)) and understand.kind(text, msg) != "swap"
            and len(understand.split_dishes(msg)) < 2 and understand.takes_out_nothing(text, msg, [i["name"] for i in c.before])):
        c.engine = "rules"
        turn.say(turn.phrase("not_in_cart", what=" ".join(understand.named_food([*msg.words, *msg.without]))))
        await turn.show_preview()  # as it was
        return {"next": END}
    if simple and not empty and (said := await _not_all_sold(c)):
        c.engine = "rules"
        turn.say(said)
        if not state.get("offer"):
            await turn.show_preview()
        return {"next": END}
    if simple and not empty and not (c.agreed and state.get("pending")) and (wish := await to_thread.run_sync(_edit, text, c.before, bool(state.get("last_order")))):
        if wish.text:  # a dish from the menu, in words the rules are sure about
            c.text, c.msg = wish.text, await to_thread.run_sync(understand.read, wish.text)
            text, msg, low = c.text, c.msg, normalize(c.text)
            for k in ("pending", "offer", "over_limit"):
                state.pop(k, None)
            return {"next": "certain"}
        return await _set_counts(c, wish.counts)
    if simple and not empty and await to_thread.run_sync(lambda: whole.wants_cheaper(text, c.before) or loosely.cheaper(text, c.before)):
        c.text, c.msg = "something cheaper", await to_thread.run_sync(understand.read, "something cheaper")
        for k in ("pending", "offer", "over_limit"):
            state.pop(k, None)
        return {"next": "certain"}
    if simple and not empty and (state.get("pending") or not state.get("last_order")) and (understand.asks_how_long(text) or loosely.asks_time(text)):
        turn.say(turn.phrase("takes", eta=turn.cart["eta_minutes"]))
        await turn.show_preview()
        return {"next": END}
    if understand.for_later(text):
        turn.say(turn.phrase("only_now"))
        if not empty:
            await turn.show_preview()
        return {"next": END}
    if understand.for_another_city(text, turn.user.city):
        return {"next": "address"}
    if simple and understand.asks_warm(text):
        turn.say(turn.phrase("warm", eta="" if empty else turn.phrase("warm_eta", eta=turn.cart["eta_minutes"])))
        return {"next": END}
    if simple and not empty and understand.asks_bigger(text) and (said := await RulePlanner(turn.act, state, turn.limits, turn.cart, turn.user, turn.hinglish).bigger()):
        turn.say(said)
        return {"next": END}
    if simple and not empty and asides.asks_smaller(text) and (said := await RulePlanner(turn.act, state, turn.limits, turn.cart, turn.user, turn.hinglish).smaller()):
        turn.say(said)
        return {"next": END}
    if simple and empty and asides.both_ends(text) and not msg.maybe and (said := await RulePlanner(turn.act, state, turn.limits, turn.cart, turn.user, turn.hinglish).both_ends(msg)):
        c.engine = "rules"
        turn.say(said)
        return {"next": END}
    if simple and understand.asks_a_doctor(text) and not any(map(understand.is_food_word, msg.words)):
        turn.say(turn.phrase("ask_a_doctor"))
        return {"next": END}
    diet = guardrails.stricter_diet(turn.user.diet, turn.limits.diet)
    if simple and diet != "nonveg" and understand.shown_meat(text) and not asides.veg_and_not(text, msg) and not any(understand.is_food_word(w) for w in msg.words if w != "meat"):
        turn.say(turn.phrase("diet_is" if turn.user.diet == diet else "diet_order", diet=diet))
        return {"next": END}
    if simple and understand.asks_unlabelled(text, msg):
        if state.get("pending"):
            await turn.show_preview()  # which says it too
        else:
            turn.say(turn.phrase("unlabelled", what=", ".join(msg.uncheckable)))
            if empty and msg.words and all(map(understand.is_food_word, msg.words)):  # "is the mutton biryani halal?", and then "get it anyway"
                turn.say(await RulePlanner(turn.act, state, turn.limits, turn.cart, turn.user, turn.hinglish)._answer(replace(msg, uncheckable=[])))
        return {"next": END}
    if simple and (msg.quantity or 0) > settings.max_quantity:
        turn.say(turn.phrase("too_many", most=settings.max_quantity))
        return {"next": END}
    if simple and (understand.complains(text) and (understand.got_another(text) or not any(map(understand.is_food_word, msg.words))) or (what := understand.extreme(text)) and (not msg.has_limits or what == "spice_low") and not (msg.odd or asides.nth(text))):
        return {"next": "facts"}
    if simple and not empty and understand.stays(text, [i["name"] for i in c.before]):
        return {"next": "preview"}
    # A yes only counts for the question asked in the message right before it.
    c.pending, c.offer, c.over_limit = (state.pop(k, None) for k in ("pending", "offer", "over_limit"))
    told = state.pop("told", None)
    if c.offer and asides.orders_it(text) and not (msg.words or msg.has_limits):
        return {"next": "accept_offer"}
    if told and empty and not c.offer and asides.orders_it(text):
        c.offer = {"dish_id": told, "quantity": 1, "replace_cart": False}
        return {"next": "accept_offer"}
    asked_before, c.instead, places = state.pop("asked", False), state.pop("instead", None), state.pop("places", [])
    yes = understand.is_yes(text) or bool(c.pending) and c.agreed

    if (heads := state.pop("heads", None)) and empty and not msg.quantity and (msg.words or msg.has_limits):
        msg.quantity = heads  # "dinner for 4", what would you like?, "something spicy": for four
    if c.pending and yes:  # "send it to my office": we cut out what we cannot do, and "send it" is left. That is no yes to this order
        return {"next": "place" if c.agreed else "preview"}
    if simple and not empty and asides.same_address(text):
        return {"next": "preview"}
    if c.pending and not c.offer and not (any(map(understand.is_food_word, msg.words)) or msg.has_limits or msg.allergens or msg.maybe or msg.unlabelled) and await to_thread.run_sync(intent.sounds_like_yes, c.turn.text, c.before):
        return {"next": "preview"}
    if simple and not (empty or c.offer or c.asked) and asides.that_one(text):
        return {"next": "preview"}  # after a no, "ok, that one" is a change of mind, and still not the yes
    if simple and (said := await _aside(c, places)):
        c.engine = "rules"
        turn.say(said)
        if turn.cart["items"] and (turn.changed or c.pending and not state.get("offer")):
            await turn.show_preview()  # a yes counts only for the question right before it, so it is asked again
        return {"next": END}
    if c.pending and understand.is_no(text) and not understand.bare_wish(text):  # "no, something cheap"
        return {"next": "decline"}
    if msg.unlabelled:
        return {"next": "unlabelled"}
    first = understand.picked(text) == 0  # "yes, the first one"
    if c.pending and first:
        return {"next": "preview"}  # not a plain yes, so show the order again rather than place it
    if empty and not (msg.words or msg.max_total) and (one := understand.which_of_them(text, c.asked)):
        c.offer = {"dish_id": one["id"], "quantity": 1, "replace_cart": False}
        return {"next": "accept_offer"}
    if (empty and c.asked or c.offer) and understand.leaves_it(text):
        c.offer = c.offer or {"dish_id": c.asked[0]["id"], "quantity": 1, "replace_cart": False}
        first = True
    if c.offer and (yes or first or understand.BETTER_ONE.search(low) and not (msg.words or msg.has_limits)
                    or empty and msg.quantity and understand.EDIT_QTY.search(low)):
        return {"next": "accept_offer"}
    if understand.ADDRESS.search(low):
        return {"next": "address"}
    if c.over_limit and yes:
        return {"next": "raise_limit"}
    if understand.clears(low):
        return {"next": "clear"}
    if (what := understand.cancelling(text, empty)) and what != "item":
        return {"next": "cancel"}
    if understand.GROUP.search(low):
        return {"next": "group"}
    if not empty and understand.wants_checkout(text, msg):
        return {"next": "preview"}
    if empty and not c.asked and c.planner != "llm" and not settings.llm_always and understand.asks_popular(text, msg):
        return {"next": "facts"}
    if c.planner != "llm" and not settings.llm_always and (understand.asks_nutrition(text) or understand.asks_last_time(text)):
        return {"next": "facts"}
    if (c.planner != "llm" and not settings.llm_always and not msg.uncheckable and ((aspects := understand.asks_aspects(text, msg)[0]) and (msg.words or not empty or c.asked)
                                                             or empty and understand.compared(text, msg))):
        planner = RulePlanner(turn.act, state, turn.limits, turn.cart, turn.user, turn.hinglish)
        if said := await (planner._about(msg, c.asked) if aspects and not (empty and len(understand.compared(text, msg)) == 2) else planner._compare(msg)):  # else it takes a model to say
            c.engine = "rules"
            if c.offer and state.get("offer") and not msg.quantity:
                state["offer"]["quantity"] = c.offer["quantity"]  # "is it spicy?", about the four they had asked for: still four
            turn.say(said)
            if c.pending and not state.get("offer"):
                await turn.show_preview()  # "is it veg?", asked before the yes
            return {"next": END}
        turn.exact = {}
    if not empty and c.planner == "auto" and understand.KEEP_ONLY.search(low):
        return {"next": "certain"}
    if empty and understand.WEATHER.search(low) and "home food" not in low and not (any(map(understand.is_food_word, msg.words)) or msg.allergens or msg.max_total or msg.max_eta):
        return {"next": "suggest"}
    if empty and simple and understand.nobody_sells(text, msg):
        return {"next": "rules"}
    if empty and simple and c.planner == "auto" and settings.llm_enabled and not planner_llm.all_resting() and understand.two_tastes(text):
        return {"next": "decide"}
    # "haan" or "tell me more about it" is about what we just offered; it is not a vague wish.
    answering = yes or bool(c.asked) or understand.picked(text) is not None
    if not answering and (question := understand.clarification(msg, empty, asked_before)):
        # Shown an order, they said something we cannot act on ("yes but no onions"). Do not start from scratch.
        c.vague = "unsure" if c.pending and question == "ask_mood" else "ask"
        words = len(text.split())  # "what goes well with this?", "what's popular here?": worth one short question to a model
        if (question == "ask_mood" and not msg.uncheckable and (not empty and words >= 3 or words >= 4 and (understand.is_question(text) or "?" in text))
                and c.planner == "auto" and settings.llm_enabled and not settings.llm_always and not planner_llm.all_resting()):
            return _one_line_first(c, "decide")
        return _one_line_first(c, c.vague)
    if (c.pending and understand.FASTEST.search(low) and not (msg.words or msg.has_limits) and understand.kind(text, msg) == "order"):
        return {"next": "preview"}  # "jaldi bhejo": keen, but not a yes
    if not (c.planner != "rules" and settings.llm_always) and c.planner != "llm" and understand.asks_fact(text, msg):
        return {"next": "facts"}
    if c.planner == "auto" and settings.llm_enabled and not settings.llm_always:
        n = understand.picked(text)
        sure = understand.certain(text, msg, empty)
        if sure and not empty and not msg.words and understand.kind(text, msg) == "swap" and not (understand.CHEAPER.search(low) or understand.FASTER.search(low) or msg.max_spice or msg.min_spice):
            sure = state.get("wish", {}).get("plain", False)  # "something else" than what? If only the model understood that, it is for the model
        if n is not None and n < len(c.asked) or not c.had_cart and c.asked and yes and len(c.asked) == 1 or sure:
            return {"next": "certain"}
    if c.planner != "rules" and understand.off_topic(text, msg):
        return {"next": "off_topic"}
    if c.planner == "auto" and settings.llm_enabled and not understand.only_names_food(text, msg):  # those the code reads as well
        await planner_llm.my_turn(c.place)
    if (c.planner == "auto" and settings.llm_enabled and empty
            and (planner_llm.only_backups() or not settings.llm_always and planner_llm.quick_line()) and not (c.asked or c.settled or state.get("shown"))
            and not understand.only_names_food(text, msg) and understand.worth_restating(text, msg)):
        return _one_line_first(c, "brief")
    if c.planner == "auto" and settings.llm_enabled and planner_llm.all_resting():
        c.engine = "rules-fallback"
        return {"next": "rules"}
    if c.planner == "auto" and settings.llm_enabled and not settings.llm_always:
        return _one_line_first(c, "decide")
    return {"next": "think" if c.planner == "llm" or c.planner == "auto" and settings.llm_enabled else "rules"}


def _one_line_first(c: Ctx, then: str) -> dict:
    """Before a whole conversation with a model, one short question: which of a few plain orders is this?"""
    if (c.planner != "auto" or not settings.llm_enabled or settings.llm_always or not planner_llm.quick_line() or c.then or c.settled
            or c.turn.changed or not orderline.suits(c.msg, c.text)
            or then == "brief" or not (c.before or c.turn.state.get("last_order") or "#" in whole.mark(normalize(c.text), []))):  # an open wish has a line of its own
        return {"next": then}
    c.then = then
    return {"next": "reword"}


async def reword(_: State, runtime: Run) -> dict:
    """The model says it in one line of a fixed form. Code reads that line, checks it against the message, and does it."""
    c, turn = runtime.context, runtime.context.turn
    items = c.before
    async with c.place.lent():
        line = await planner_llm.one_line([{"role": "system", "content": orderline.FORMS}, {"role": "user", "content": orderline.question(planner_llm.without_contacts(c.text), items)}],
                                          c.usage, 1100)
    line, cant = understand.without_cant(line, c.text)
    meant = await to_thread.run_sync(orderline.read, line, c.text, items) if line else None
    if not meant:
        return {"next": c.then}
    c.engine, c.cant = "llm", cant
    if meant.show:
        return {"next": "preview"}  # a model's "yes" is no yes: the order is shown, and they are asked
    _own_what_cannot(c)
    if meant.counts:
        out = await _set_counts(c, meant.counts)
        c.engine = "llm"
        return out
    c.text, c.msg = meant.text, await to_thread.run_sync(understand.read, meant.text)
    # Now it is read as if they had typed that. What had just been asked still stands, and no line a model writes is a yes to it.
    turn.state |= {k: v for k, v in (("pending", c.pending), ("offer", c.offer), ("over_limit", c.over_limit)) if v}
    return {"next": "ask" if understand.is_yes(c.text) else "route"}


async def _set_counts(c: Ctx, counts: dict[str, int]) -> dict:
    """Bring each dish to the number they want. The order is then shown afresh, and still needs its yes."""
    turn, gone, now = c.turn, [], []
    c.engine, turn.by_code = "rules", True
    for k in ("pending", "offer", "over_limit"):
        turn.state.pop(k, None)
    if any(n > settings.max_quantity for n in counts.values()):
        turn.say(turn.phrase("too_many", most=settings.max_quantity))
        return {"next": END}
    for i in c.before:
        n = counts[i["dish_id"]]
        if n == i["quantity"]:
            continue
        r = await turn.act("update_cart_item", {"dish_id": i["dish_id"], "quantity": n})
        if not r.ok:
            turn.say(r.message)
            return {"next": END}
        if n:
            now.append(f"{n} × {i['name']}")
        else:
            gone.append(i["name"])
    said = [*([turn.phrase("removed", what=", ".join(gone))] if gone else []), *([turn.phrase("quantity", what=", ".join(now))] if now else [])]
    if not turn.cart["items"]:
        said.append(turn.phrase("now_empty"))
    if said:
        turn.say(" ".join(said))
    return {"next": "preview" if turn.cart["items"] else END}


async def place(_: State, runtime: Run) -> None:
    runtime.context.turn.state["pending"] = runtime.context.pending
    await runtime.context.turn.place()


async def decline(_: State, runtime: Run) -> None:
    turn = runtime.context.turn
    turn.say(turn.phrase("declined"))
    if understand.CANCEL_ORDER.search(normalize(runtime.context.text)) and turn.state.get("last_order"):
        turn.say(turn.phrase("declined_cancel"))


async def unlabelled(_: State, runtime: Run) -> None:
    turn = runtime.context.turn
    known = {*turn.user.allergens, *turn.limits.allergens}
    turn.say(turn.phrase("unlabelled_stop", what=", ".join(runtime.context.msg.unlabelled),
                         known=turn.phrase("unlabelled_known", what=", ".join(sorted(known)).replace("_", " ")) if known else ""))


async def accept_offer(_: State, runtime: Run) -> None:
    c, turn = runtime.context, runtime.context.turn
    offer = c.offer if understand.is_yes(c.text) or understand.picked(c.text) == 0 or understand.leaves_it(c.text) else c.offer | {"quantity": c.msg.quantity or c.offer["quantity"]}
    if limit := offer.pop("lifts", None):  # we said that it is over the limit, and they said yes
        setattr(turn.limits, limit, None)
    r = await turn.act("add_to_cart", offer)
    if r.code == "DIFFERENT_RESTAURANT":
        turn.state["offer"] = offer | {"replace_cart": True}
        name = next((d["name"] for d in c.asked if d["id"] == offer["dish_id"]), "ise" if turn.hinglish else "this")
        turn.say(turn.phrase("other_cart", restaurant=turn.cart["restaurant_name"], what=name))
    elif not r.ok:
        turn.say(r.message)
    else:
        await turn.show_preview()


async def address(_: State, runtime: Run) -> None:
    c, turn = runtime.context, runtime.context.turn
    turn.say(turn.phrase("address"))
    name = next((d["name"] for d in c.asked if c.offer and d["id"] == c.offer["dish_id"]), None)
    if c.pending or turn.state.get("pending") and turn.cart["items"]:
        await turn.show_preview()
    elif name:  # "yes but deliver to my office": the yes still wants its dish
        turn.state["offer"] = c.offer
        turn.say(turn.phrase("shall_i_add", what=name))
    elif c.asked:
        turn.say(turn.phrase("ask_which", what="; ".join(f"{d['name']} from {d['restaurant']} (₹{d['price']})" for d in c.asked[:3])))


async def raise_limit(_: State, runtime: Run) -> None:
    for name, value in runtime.context.over_limit.items():
        setattr(runtime.context.turn.limits, name, value)
    await runtime.context.turn.show_preview()


async def clear(_: State, runtime: Run) -> None:
    turn = runtime.context.turn
    for i in turn.cart["items"]:
        await turn.act("update_cart_item", {"dish_id": i["dish_id"], "quantity": 0})
    turn.say(turn.phrase("cleared"))


async def cancel(_: State, runtime: Run) -> None:
    turn = runtime.context.turn
    what = understand.cancelling(runtime.context.text, not turn.cart["items"])
    if what == "unclear":  # "cancel it", with a cart: only a question if there is also an order it could mean
        latest = await turn.act("track_order", {})
        if not latest.ok or latest.data["status"] in ("CANCELLED", "DELIVERED"):
            for i in turn.cart["items"]:
                await turn.act("update_cart_item", {"dish_id": i["dish_id"], "quantity": 0})
            return turn.say(turn.phrase("cleared"))
    if what == "unsure" and not turn.cart["items"] and "#" in (at := whole.mark(normalize(runtime.context.text), [])):
        # "Cancel the chettinad chicken order": plain enough if that is all there is in it. Part of an order cannot be cancelled.
        latest, named = await turn.act("track_order", {}), {n.replace("_", " ") for n in re.findall(r"#([a-z_]+)", at)}
        if latest.ok and named == {whole.base(i["name"]) for i in latest.data["items"]} and understand.cancelling(whole.without_dishes(at), True) == "order":
            what = "order"
    if what == "order":
        await turn.cancel()
    else:
        turn.say(turn.phrase({"keep": "keep", "policy": "policy", "unsure": "cancel_unsure"}.get(what, "cancel_unclear")))


async def group(_: State, runtime: Run) -> None:
    turn = runtime.context.turn
    r = await turn.act("start_group_order", {})
    turn.say(turn.phrase("group", url=r.data["url"], restaurant=r.data["restaurant_name"], hours=settings.group_ttl_s // 3600)
             if r.ok else turn.phrase("group_empty") if r.code == "CART_EMPTY" else r.message)


async def facts(_: State, runtime: Run) -> None:
    c, turn = runtime.context, runtime.context.turn
    c.engine = "rules"
    turn.say(await RulePlanner(turn.act, turn.state, turn.limits, turn.cart, turn.user, turn.hinglish).facts(c.msg))


async def preview(_: State, runtime: Run) -> None:
    await runtime.context.turn.show_preview()


async def ask(_: State, runtime: Run) -> None:
    c = runtime.context
    c.turn.state["asked"] = True
    if c.msg.quantity and not c.turn.cart["items"]:
        c.turn.state["heads"] = c.msg.quantity
    c.turn.say(c.turn.phrase(understand.clarification(c.msg, not c.turn.cart["items"], False)))


async def off_topic(_: State, runtime: Run) -> None:
    """No model is asked: it would cost everybody's quota, and the answer is always the same."""
    runtime.context.turn.say(runtime.context.turn.phrase("only_food"))


async def unsure(_: State, runtime: Run) -> None:
    c, turn = runtime.context, runtime.context.turn
    if not c.msg.uncheckable:  # those are named on the preview itself
        turn.say(turn.phrase("unsure"))
    await turn.show_preview()


async def suggest_now(_: State, runtime: Run) -> None:
    """'What's good in this weather?' Picks something the user can have and shows it, still unordered."""
    c, turn = runtime.context, runtime.context.turn
    c.engine = "rules"
    ideas = await to_thread.run_sync(suggest.now, turn.user)
    turn.say(turn.phrase("how_about", why=ideas["reason"] or ideas["greeting"] + ("" if ideas["greeting"][-1] in "?!." else "!")))
    await _plan_with_rules(turn, understand.read(ideas["ideas"][0]))


_NEEDS_TALK = (understand.USUAL, understand.TRACK, understand.GROUP)


_OTHERS = re.compile(r"\b(?:other|others|else|different|none|neither|instead|more|aur|doosr\w*|dusr\w*|kuch|not)\b")


async def _what_there_is(c: Ctx) -> tuple[list[tuple[str, list[dict]]], str]:
    """The dishes to decide between, by restaurant, and what the search had to say. The menu for a cart, a search for a new order."""
    turn, msg, text = c.turn, c.msg, normalize(c.text)
    food = [w for w in msg.words if understand.is_food_word(w)]

    async def menu(place: str) -> list[dict]:
        return (await turn.act("get_menu", {"restaurant_id": place, "only_safe": True})).data.get("dishes", [])
    if items := turn.cart["items"]:
        dishes = await menu(turn.cart["restaurant_id"])
        named = [d["id"] for d in dishes if food and wanted(replace(msg, words=food), d)]
        turn.blocked, turn.elsewhere = [], False
        if food and not named and not any(wanted(replace(msg, words=food), i | {"veg_type": "nonveg", "spice_level": 0}) for i in items):
            # Not here, or not for them. Only a look around the city tells which, and "we don't sell that" would be wrong
            found = await RulePlanner(turn.act, {}, turn.limits, turn.cart, turn.user).search(replace(msg, words=food), 1, limit=3)
            turn.elsewhere = bool(found.get("match") == "exact" and found.get("restaurants"))
            turn.blocked = [] if turn.elsewhere else found.get("blocked_examples", [])
        return [(turn.cart["restaurant_name"], decide_.shorter(dishes, 22, {i["dish_id"] for i in items} | {*named[:6]}))], ""
    places, seen, note = [], set(), ""

    def take(hits: list[dict], each: int) -> None:
        for h in hits:
            new = [d for d in h["dishes"] if d["id"] not in seen][:each]
            seen.update(d["id"] for d in new)
            places.append((h["name"], new))
    if msg.restaurant:
        found = (await turn.act("search_restaurants", {"query": msg.restaurant, "limit": 4})).data
        hits = [h for h in found.get("restaurants", []) if msg.restaurant in h["name"].lower()]
        if len(hits) == 1:
            dishes = await menu(hits[0]["id"])
            return [(hits[0]["name"], decide_.shorter(dishes, 14))], ""
        take(hits or found.get("restaurants", []), 3)
        return places, found.get("note", "")
    if c.asked and not food:  # "the better one", "do that": of what was just named
        for h in c.asked[:4]:
            take([{"name": h["restaurant"], "dishes": [d for d in await menu(h["restaurant_id"]) if d["id"] == h["id"]]}], 1)
        if any(ds for _, ds in places) and not _OTHERS.search(text):
            return places, "these are the dishes you have just named"
    alike = replace(msg, words=[])
    if understand.mixed(c.text):  # what one of them wants must not narrow the search for all
        alike = replace(alike, dish_diet=None, min_spice=None, max_spice=None)
    planner = RulePlanner(turn.act, {}, turn.limits, turn.cart, turn.user)
    if food:
        turn.blocked = []
        found = await planner.search(replace(alike, words=food), msg.quantity or 1, limit=5)
        exact = found.get("match") == "exact" and found.get("restaurants")
        turn.blocked = [] if exact else found.get("blocked_examples", [])
        take(found.get("restaurants") or found.get("alternatives", []), 3 if exact else 2)
        note = "" if exact else " ".join([found.get("note", ""), *found.get("blocked_examples", [])[:2]])
    else:
        found = await planner.search(alike, msg.quantity or 1, limit=8)
        take(found.get("restaurants", []), 2)
    return places, note


async def decide(_: State, runtime: Run) -> dict:
    """Code looks up what there is and a model decides in one line (decide.py). Whatever that cannot settle gets a conversation."""
    c, turn = runtime.context, runtime.context.turn

    def long_way(why: str) -> dict:
        log.debug("%r takes the long way: %s", planner_llm.without_contacts(c.text), why)
        turn.exact = {}  # that was our wide look around, not what they asked for
        if understand.goes_beside(c.text, c.msg, [i["name"] for i in c.before]):
            return {"next": "rules"}
        if c.vague:
            return {"next": c.vague}
        return {"next": "rules" if planner_llm.all_resting() else "think"}

    def ask_them() -> dict:  # it may be an allergy. Neither code nor a model should guess, so the rules put it to them
        c.msg = replace(c.msg, maybe=sorted(doubtful))
        return {"next": "rules"}
    known = set() if c.settled else {*turn.user.allergens, *turn.limits.allergens}
    doubtful = set() if c.settled else {*c.msg.maybe} - known
    if c.had_cart and c.msg.uncheckable and re.search(r"\b(?:another|one more|ek aur)\b", normalize(c.text)):  # "another idli for my dad, he's diabetic"
        food = [w for w in c.msg.words if understand.is_food_word(w)]
        if food and any(wanted(replace(c.msg, words=food, without=[]), i | {"veg_type": "veg"}) for i in c.before):
            c.msg = understand.read(f"add another {' '.join(food)}")
            return {"next": "rules"}
    if not c.settled and c.line and not c.had_cart and (hinted := understand.with_hints(c.msg, c.line, True)):
        if understand.at_odds(c.msg, hinted, turn.user.allergens):  # it rules out the very dish they named. Perhaps rightly
            doubtful |= {*hinted.allergens} - {*c.msg.allergens} - known
        elif any(getattr(hinted, k) != getattr(c.msg, k) for k in ("allergens", "diet", "max_total", "max_eta")):
            _take(c, replace(hinted, words=c.msg.words))
    if doubtful and not c.line:
        return ask_them()  # with a line there have been two looks at it: code's, and that of the model that wrote the line
    if not c.msg.allergens and any(rx.search(normalize(c.text)) for rx in _NEEDS_TALK):  # "last time paneer landed me in the ER" is about paneer
        return long_way("needs the past")
    places, found = await _what_there_is(c)
    if understand.goes_beside(c.text, c.msg, names := [i["name"] for i in c.before]):  # only what does go with it is worth a look
        places = [(at, fit) for at, ds in places if (fit := [d for d in ds if understand.accompanies(d["name"], names)])]
    if not c.had_cart and "dessert" in c.msg.words and not turn.exact:  # "any sweet", where there is none: idli is no answer
        return {"next": "rules"}
    if not any(ds for _, ds in places):
        if not c.had_cart and any(map(understand.is_food_word, c.msg.words)):  # code says that just as well, and says what comes near
            return {"next": "rules"}
        return long_way("nothing found")
    if (turn.blocked and not turn.exact or turn.elsewhere) and not doubtful and not (c.had_cart and understand.SWAP.search(normalize(c.text))):  # we do sell it, only not to them. That is for code to say, and to say why
        food = [w for w in c.msg.words if understand.is_food_word(w)]
        c.msg = replace(c.msg, words=food, without=[], text=" ".join(food))
        return {"next": "rules"}
    limits = {k: v for k, v in vars(turn.limits).items() if v and k != "budget"}
    more = [f"How many they want: {c.msg.quantity}." if c.msg.quantity else "", _hint(c).strip(), f"Search says: {found}" if found else "",
            "How often a dish is ordered is not known, only its rating: say so." if understand.POPULAR.search(normalize(c.text)) else "",
            "They differ in taste, one hot and one mild: PICK one dish for each of them, both from the same restaurant." if understand.two_tastes(c.text) and not c.had_cart else "",
            "Someone else is joining them: what is in the cart stays as it is. PICK one more dish, for that person." if c.had_cart and understand.one_more_eater(c.text) else "",
            f"They may mean that {', '.join(sorted(doubtful)).replace('_', ' ')} makes them ill. If so, answer MORE." if doubtful else ""]
    note = decide_.note(turn.user.diet, turn.user.allergens, turn.user.city, limits, turn.cart, suggest.moment(turn.user), turn.hinglish, more)
    said = [m | {"content": planner_llm.without_contacts(m["content"])[:400]} for m in c.history[-2:]]
    async with c.place.lent():
        answer = await planner_llm.one_line([{"role": "system", "content": decide_.PROMPT}, *said, {
            "role": "user", "content": f"{note}\nDishes there are:\n{decide_.listed(places)}\n\nTheir message: {planner_llm.without_contacts(c.text)}"}], c.usage, 1500, patience=1.35)
    log.debug("%r: %s", planner_llm.without_contacts(c.text), answer)
    decision = decide_.read(answer, understand.is_question(c.text))
    if not decision and doubtful:
        return ask_them()
    guest = c.had_cart and understand.one_more_eater(c.text) and not understand.is_question(c.text)
    if guest and (not decision or decision.say and _DISH_ID.search(decision.say) is None):
        decision = _for_the_guest(c, places)
    if not decision:
        return long_way("no decision")
    if len(decision.picks) > 1 and decision.why and not c.had_cart and understand.compares(c.text):
        decision = decide_.Decision(say=decision.why)  # "which is better?" wants an answer, not both
    if not await (_do(c, decision) if decision.picks else _tell(c, decision.say)):
        if not guest or turn.changed or not (decision := _for_the_guest(c, places)) or not await _do(c, decision):
            return long_way("not to be done")
    c.engine = "llm"
    if decision.picks:
        c.cant = c.cant or (understand.cannot(decision.cant, c.text) if decision.cant else None)
        _own_what_cannot(c)
    named = turn.named or turn.offered()
    if decision.say and c.had_cart and "?" not in turn.reply and any(d["id"] not in {i["dish_id"] for i in c.before} and d["name"].split(" (")[0].lower() in turn.reply.lower() for d in named):
        turn.say(turn.phrase("pick"))
        if len(c.before) == 1 and re.search(r"\b(?:instead|rather than|ki jagah|ke bajaye)\b", decision.say, re.I):
            turn.state["instead"] = c.before[0]["dish_id"]
    first = named[0] if len(named) == 1 else None if named else next((d for _, ds in places for d in ds if turn.exact and any(map(understand.is_food_word, c.msg.words))), None)
    if decision.say and not c.had_cart and first:
        # So that "ok, one please" has something to mean. A dish they were told of before may not have been looked up again.
        place = first.get("restaurant") or next(s["restaurant"] for s in turn.seen if s["id"] == first["id"])
        eta = first.get("eta_minutes") or turn.dishes.get(first["id"], {}).get("eta_minutes")
        if "?" in turn.reply:
            turn.reply = re.sub(r"\s*[^.!?]*\?\s*$", "", turn.reply)
            turn.emit({"type": "replace", "text": turn.reply})
        turn.state["offer"] = {"dish_id": first["id"], "quantity": c.msg.quantity or 1, "replace_cart": False}
        turn.say(turn.phrase("shall_i_add", what=f"{first['name']} from {place} (₹{first['price']}" + (f", {eta} min)" if eta else ")")))
    return {"next": "check", "retried": True}


_A_FREE_ONE = re.compile(r"\ban? (gluten|dairy|egg|peanut|nut|soy|shellfish|fish)[ -]free (\w+)", re.I)  # "a peanut-free version"
_FREE_OF = re.compile(r"\b(it'?s |it is |is |are (?:all |both )?)?(gluten|dairy|egg|peanut|nut|soy|shellfish|fish)[ -]free\b", re.I)
_FOOD_THAT_HARMS = "|".join(sorted({*guardrails.ALLERGENS, *guardrails.ALLERGEN_ALIASES} - {"butter"}, key=len, reverse=True)).replace("_", "[ _]")
_LEAVES_OUT = re.compile(rf"\b(?:no|without|free (?:of|from)|(?:does|do|is|are)(?: not|n['’]?t) (?:contain|include|use|have|made with))\s+(?:any\s+|\w+ (?:or|and) )?(?:{_FOOD_THAT_HARMS})\b"
                         rf"|\b(?:{_FOOD_THAT_HARMS})[ -]free\b|\bsafe\b", re.I)
_NAHI = re.compile(rf"\b(?!lassi|raita|kulfi|ice cream|milkshake|omelette)(?:{_FOOD_THAT_HARMS})\b[^.!?,]{{0,15}}\bnahi\b", re.I)  # "gehu nahi hai"
_NO_PROMISE = re.compile(r"\b(?:can(?:no|['’])?t|not|never|nahi)\b[^.!?]{0,20}\b(?:promise|guarantee|sure)\b", re.I)
_LACKS = re.compile(r"\b(?:(?:don'?t|do not|doesn'?t) (?:have|sell|list|serve|see)|there(?:'s| is| are) no|is(?:n'?t| not) (?:listed|available|here)|nahi (?:hai|mil\w*))\b", re.I)
_HEALTH = re.compile(r"\b(?:health(?:y|ier|iest)|nutritious|balanced|(?:high|rich|packed)[ -](?:in |with )?protein|protein|low[ -](?:cal\w*|fat|carb\w*|sugar)|good for (?:your )?(?:diabet\w+|heart|health))\b", re.I)
_DISH_ID = re.compile(r"\bD\d{3,5}\b", re.I)


_ABSENT = re.compile(r"(?:\bnot|n['’]?t)\b[^.!?;,]{0,20}\b(?:on|in) (?:the|this|our|any|their|your)\b[^.!?;,]{0,15}\bmenus?\b|\b(?:do|does)(?: not|n['’]?t) (?:have|sell|serve|list|offer|stock|carry)\b"
                     r"|(?:\bnot|n['’]?t) (?:available|sold|listed|here|there|offered)\b|\b(?:there(?:['’]s| is| are)|(?:we|they) have) no\b|\bmenu (?:mein|par|pe)\b[^.!?;,]{0,20}\bnahi\b", re.I)


def _not_theirs(sentence: str, allergens: set[str]) -> str:
    """Without the clause "paneer isn't on this menu": it may well be, only not for someone it makes ill."""
    def false(clause: str) -> bool:
        return bool(not _DISH_ID.search(clause) and _ABSENT.search(clause)
                    and allergens & {a for w in re.findall(r"[a-z]+", clause.lower()) for a in guardrails.ALLERGEN_ALIASES.get(w, ())})

    clauses = re.split(r"((?<=[,;:])\s+|\s+[—–-]\s+|\s+(?=(?:and|but|so|though)\s))", sentence)
    if not any(map(false, clauses[::2])):
        return sentence
    kept = [s for s in clauses[::2] if not false(s)]
    left = re.sub(r"^(?:and|but|so|though)\s+", "", " ".join(kept).strip(" ,;:—–-"))
    return left[:1].upper() + left[1:] + ("" if not left or left[-1] in ".!?" else ".")


_QUALIFIED = re.compile(r"\b(?:under|within|below|above|over|rated|less than|more than|together|both|one (?:restaurant|place)|there|in (?:your|the) cart|right now for|that (?:fits?|is|are)|without|minutes?|min)\b|₹", re.I)


async def _sold_after_all(c: Ctx, text: str) -> str | None:
    """A dish the reply says there is none of, and there is. Only for a new order: with a cart, "we" is one restaurant."""
    if c.had_cart:
        return None
    for clause in re.split(r"[.!?;,]|\bbut\b", text):
        if not _ABSENT.search(clause) or _QUALIFIED.search(clause):
            continue
        rest, about = clause.lower(), await to_thread.run_sync(understand.read, clause[_ABSENT.search(clause).end():])
        food = " ".join(about.words)  # "we don't have mutton": no dish by that name, but there is one with it
        for name in [*await to_thread.run_sync(dish_names), *([food] if food and all(map(understand.is_food_word, about.words)) else [])]:
            if name.lower() in rest or name == food:
                rest = rest.replace(name.lower(), " ")
                if name != food and left_out(name, c.msg.without, []):
                    continue  # they do not want it either
                c.turn.limits.dish, kept = {"diet": None, "without": []}, c.turn.limits.dish  # "any mutton that isn't biryani?": there is mutton
                found = await RulePlanner(c.turn.act, {}, c.turn.limits, c.turn.cart, c.turn.user).search(understand.read(name), 1, limit=1)
                if found.get("match") == "exact" and found.get("restaurants"):
                    log.debug("say: there is %s after all", name)
                    return name
                c.turn.limits.dish = kept
    return None


async def _show_it(c: Ctx, name: str) -> None:
    turn = c.turn
    turn.say(await RulePlanner(turn.act, turn.state, turn.limits, turn.cart, turn.user, turn.hinglish).facts(understand.read(name)))


async def _tell(c: Ctx, text: str) -> bool:
    """Say it, unless something in it is not so."""
    turn = c.turn
    known = {d["id"]: d for d in [*turn.asked, *turn.state.get("shown", []), *turn.seen]}
    ids = list(dict.fromkeys(i.upper() for i in _DISH_ID.findall(text)))
    if any(i not in known for i in ids):
        return False
    places = {known[i]["restaurant"] for i in ids}
    text = re.sub(r"\s*\((?:reason|why|note|under \d+|max)\b[^)]*\)|(?<=\w|\)) x1\b", "", text, flags=re.I)
    if re.search(r"\b(?:only|sirf|just)\b[^.!?]{0,30}\bveg(?:etarian)?\b[^.!?]{0,20}\b(?:rakhte|bechte|dishes|food|sell|serve|have)\b", text, re.I) and guardrails.stricter_diet(turn.user.diet, turn.limits.diet) != "nonveg":
        return False  # it is their diet that is veg, not the city
    if re.search(r"\b(?:the user|they (?:want|asked|need|like|said)|reason:)|\bx0\b", text, re.I) or c.had_cart and understand.one_more_eater(c.text) and re.match(r"\W*(?:swap|replace|remove)\b", text, re.I):
        return False  # thinking aloud, or taking away what the first of them wanted
    parts = re.split(r"(?<=[.!?;])\s+", text)
    parts = [s for s in (_not_theirs(s, {*turn.user.allergens, *turn.limits.allergens}) for s in parts) if s]
    text = " ".join(parts).rstrip(";")
    if not text or (turn.blocked or turn.elsewhere) and _ABSENT.search(text) and not ids:
        return False
    claims = [s for s in parts if _NAHI.search(s) or _LEAVES_OUT.search(s) and not _LACKS.search(s) and not _NO_PROMISE.search(s)]
    if loose := [s for s in claims if not _DISH_ID.search(s)]:  # "roti sabzi has no wheat": only a label can say so, and only a dish has one
        text = " ".join(s for s in parts if s not in loose).strip().rstrip(";")
        log.debug("say: a claim about no dish in particular: %s", loose)
        if not _DISH_ID.search(text):
            return False
    for i in ids:  # "D1898 Hyderabadi Chicken Biryani (Combo)" or a bare "D1898": the full name, and the place if there are several
        d = known[i]
        base = d["name"].split(" (")[0]
        full = d["name"] + (f" from {d['restaurant']}" if len(places) > 1 and re.sub(r" \d+$", "", d["restaurant"].lower()) not in text.lower() else "")
        name = rf"{re.escape(base)}(?: ?\([A-Za-z]+\))?"
        rx = re.compile(rf"\(?\b{i}\b\)?(?:[ :,-]*{name})?|{name}[ :,-]*\(?\b{i}\b\)?", re.I)
        text = rx.sub(lambda m, f=full, n=d["name"]: f"{n} ", rx.sub(lambda m, f=full: f"{f} ", text, count=1))
    text = re.sub(r"\s+([,.;:!?)])", r"\1", re.sub(r" {2,}", " ", text)).strip()
    # Labels are all we have, and a label is not a promise.
    text = " ".join(s if _NO_PROMISE.search(s) else _FREE_OF.sub(lambda m: f"{'have' if m[1] and m[1].lower().startswith('are ') else 'has' if m[1] else 'with'} no {m[2]} on the label", _A_FREE_ONE.sub(r"a \2 with no \1 on the label", s))
                    for s in re.split(r"(?<=[.!?;])\s+", text))
    if c.had_cart and {*ids} <= {i["dish_id"] for i in c.before}:  # "I have no cleanliness details. Which one would you like?": which what?
        text = re.sub(r"(?<=[.!])\s*(?:which one would you like|inmein se kaunsa chahiye)\?$", "", text, flags=re.I)
    text += "" if text[-1:] in ".!?…" else "."
    little = _says_little(text)
    if little and c.had_cart and understand.is_question(c.text):  # "it is made with goat meat": no menu says so
        turn.reply = ""
        turn.say(turn.phrase("not_listed"))
        return True
    turn.reply = text = _right_sums(_only_known(text))
    wrong = (little or not text or (_HEALTH.search(text) or _INVENTED.search(text)) and not _DENIES.search(text) or _not_for_people(text) or _wrong_fact(c) or _CLAIMS_ADDED.search(text) or _CLAIMS_PLACED.search(text) or not ((ids or any(d["name"].split(" (")[0].lower() in text.lower() for d in known.values())) and _LACKS.search(text)) and _asked_needlessly(c)
             or not c.had_cart and _ADDED.search(text) and not _DENIES.search(text))
    turn.reply = ""
    log.debug("say: %s", wrong or "fine")
    if not wrong and (name := await _sold_after_all(c, text)):
        await _show_it(c, name)
        return True
    if not wrong:
        turn.say(text)
        turn.named = [known[i] for i in ids]
        if claims and not _PROMISES.search(text):
            turn.say(turn.phrase("labels"))
    return not wrong


def _for_the_guest(c: Ctx, places: list[tuple[str, list[dict]]]) -> decide_.Decision | None:
    """Someone joins, and a model had nothing usable to say: the best rated dish there that fits them. All of these are safe for the whole order."""
    had = {i["name"].split(" (")[0] for i in c.turn.cart["items"]}
    fits = [d for _, ds in places for d in ds if d["name"].split(" (")[0] not in had and not left_out(d["name"], c.msg.without, []) and not understand.other_meat(c.msg, d["name"])
            and (c.msg.dish_diet != "veg" or d["veg_type"] == "veg") and (c.msg.max_spice is None or d["spice_level"] <= c.msg.max_spice)]
    food = [w for w in c.msg.words if understand.is_food_word(w)]
    if food:
        fits = [d for d in fits if wanted(replace(c.msg, words=food), d)]
    fits = [d for d in fits if not answers_to(d["name"], "") & {"dessert", "drink"}] or fits
    return decide_.Decision(picks={max(fits, key=lambda d: (d["rating"], -d["price"]))["id"]: 1}) if fits else None


_MORE_THAN_ONE = re.compile(r"\d|\b(?:two|three|four|five|six|seven|eight|nine|ten|dozen|couple|few|do|teen|char|chaar|paanch|both|double|twice|we|us|our|everyone|everybody|all|each|family|friends?|guests?|parents|kids|"
                            r"children|team|office|party|people|log|logon|hum|sab|wife|husband|mom|mum|dad|brother|sister|another|more|extra|and|aur|plus)\b")
_TAKES_OUT = re.compile(r"\b(?:no|not|don'?t|without|out|off|away|only|just|instead|rather|replace\w*|swap\w*|switch\w*|chang\w*|remov\w*|delet\w*|drop\w*|cancel\w*|forget|leave|skip|minus|less|keep|hate\w*|too|"
                        r"hata\w*|nahi|nahin|mat|badal\w*|sirf|bas|ki jagah|rehne|allerg\w*|if)\b")


async def _do(c: Ctx, decision: decide_.Decision) -> bool:
    """Bring the cart to what was decided, new dishes first: if one is refused, they still have what they had."""
    turn, had = c.turn, {i["dish_id"]: i for i in c.turn.cart["items"]}
    if understand.one_more_eater(c.text):  # what is there stays
        decision.picks = {i: n for i, n in decision.picks.items() if n or i not in had}
    if len(had) > 1 and understand.kind(c.text, c.msg) not in ("swap", "remove") and not c.msg.has_limits and not _TAKES_OUT.search(normalize(c.text)):
        decision.picks = {i: n for i, n in decision.picks.items() if n or i not in had}  # "make mom's two": nobody said that the other dish should go
    if not had and not c.msg.quantity and not turn.state.get("heads") and not _MORE_THAN_ONE.search(normalize(c.text)):
        decision.picks = {i: min(n, 1) for i, n in decision.picks.items()}  # "make it a large" is no two portions
    known = turn.dishes | {d["id"]: d for d in turn.state.get("shown", [])}
    picks = {i: n for i, n in decision.picks.items() if n != (had[i]["quantity"] if i in had else 0)}
    new = [i for i in picks if i not in had]
    base = lambda name: name.split(" (")[0]  # noqa: E731
    if had and not any(rx.search(normalize(c.text)) for rx in (understand.CHEAPER, understand.FASTER, understand.SWAP)):
        for i in [i for i in new if i in known]:  # "two of those", and it took another size of the very same dish
            if old := next((k for k, v in had.items() if base(v["name"]) == base(known[i]["name"]) and picks.get(k, 1)), None):
                picks[old] = max(picks.pop(i), picks.get(old, 0), had[old]["quantity"] + understand.one_more_eater(c.text))
                new.remove(i)
        picks = {i: n for i, n in picks.items() if i not in had or n != had[i]["quantity"]}
    if not had and len(new) > 1 and all(i in known for i in new):  # one order is one restaurant, and one eater gets one dish
        first = next((d["restaurant_id"] for d in [*turn.state.get("shown", []), *turn.seen] if d["id"] == new[0]), None)
        near = {d["id"] for d in [*turn.state.get("shown", []), *turn.seen] if d["restaurant_id"] == first}
        many = understand.FOR_MANY.search(normalize(c.text)) or c.msg.quantity or c.asks_stock
        new = [i for i in new if i in near] if many else new[:1]
        picks = {i: picks[i] for i in new}
    if not picks or any(i not in known and i not in had for i in picks) or any(
            understand.other_meat(c.msg, known[i]["name"]) or understand.not_asked_for(c.text, c.msg, known[i]["name"], [v["name"] for v in had.values()]) or c.msg.dish_diet == "veg" and had and known[i].get("veg_type") == "nonveg" for i in new):
        return False
    if not c.msg.quantity and understand.kind(c.text, c.msg) == "order" and any(
            i in had and n > had[i]["quantity"] and understand.not_asked_for(c.text, c.msg, had[i]["name"], [v["name"] for v in had.values()]) for i, n in picks.items()):
        return False  # "something sweet with it", and it doubled the idli
    if not new and not all(picks.values()) and understand.takes_out_nothing(c.text, c.msg, [v["name"] for v in had.values()]):
        return False
    where = {d["id"]: d["restaurant_id"] for d in [*turn.state.get("shown", []), *turn.seen]}
    if len({where.get(i) for i in new} | ({turn.cart["restaurant_id"]} if had else set())) > 1:
        return False
    if had and len(new) == len(picks) == 1 and understand.is_question(c.text):  # "what goes well with this?": they asked, they did not order
        d = known[new[0]]
        turn.state["offer"] = {"dish_id": d["id"], "quantity": 1, "replace_cart": False}
        turn.say(turn.phrase("goes_with", what=d["name"], price=d["price"]) + _why(c, decision.why, d) + " " + turn.phrase("shall_i_add", what=d["name"]))
        return True
    low = normalize(c.text)
    if len(new) > 1 and not had and not c.msg.quantity and understand.BETTER_ONE.search(low):
        picks = {new[0]: 1}  # "the better one" is one
        new = new[:1]
    if not had and c.asks_stock and all(i in turn.dishes for i in new):  # "do you have anything from Chaat Hub?" asks what there is
        what = "; ".join(f"{known[i]['name']} (₹{known[i]['price']})" for i in new[:3])
        turn.state["offer"] = {"dish_id": new[0], "quantity": 1, "replace_cart": False}
        turn.say(turn.phrase("prices", what=what))
        return True
    foods = [w for w in (*c.msg.words, *c.msg.without) if understand.is_food_word(w)]
    if foods and len(had) > 1 and not new and understand.kind(c.text, c.msg) == "remove":  # "forget the dabeli": the vada pav stays, whatever a model makes of it
        most = max(len(set(foods) & set(tokens(v["name"]))) for v in had.values())
        named = {i for i, v in had.items() if most and len(set(foods) & set(tokens(v["name"]))) == most}
        if named and len(named) < len(had):
            picks = {i: n for i, n in picks.items() if n or i in named} or {i: 0 for i in named}
    left = {i: n for i, n in {**{k: v["quantity"] for k, v in had.items()}, **picks}.items() if n}
    if not left and not (understand.REMOVE.search(normalize(c.text)) or c.msg.without):
        return False  # "keep only the chicken", when chicken is all there is
    counts = {d.quantity for d in understand.split_dishes(c.msg) if d.quantity}  # "two dosas, no, three": the model knows which one holds
    if len(new) == len(picks) == 1 and not had and c.msg.quantity and len(counts) < 2 and not understand.mixed(c.text):
        picks[new[0]] = c.msg.quantity  # code read the number itself
    elif max(picks.values()) > 10 and not c.msg.quantity:
        return False
    for i, n in sorted(picks.items(), key=lambda p: (p[0] in had, -p[1])):
        r = await turn.act(*(("update_cart_item", {"dish_id": i, "quantity": n}) if i in had else ("add_to_cart", {"dish_id": i, "quantity": n})))
        if not r.ok:
            return turn.changed  # half done: show how it stands. Nothing done: talk about it
    now = {i["dish_id"]: i for i in turn.cart["items"]}
    out, came = [had[i]["name"] for i in had if i not in now], [f"{i['quantity']} × {i['name']}" for d, i in now.items() if d in picks]
    if not now:
        turn.say(turn.phrase("removed", what=", ".join(out)) + " " + turn.phrase("now_empty"))
    elif not had and len(now) == 1 and (d := turn.dishes.get(new[0])):
        place = next(s["restaurant"] for s in turn.seen if s["id"] == d["id"])
        turn.say(turn.phrase("picked", what=came[0], restaurant=place, rating=d["rating"], spice=d["spice_level"], eta=d["eta_minutes"]) + _why(c, decision.why, d))
    elif not had:
        turn.say(turn.phrase("several", restaurant=turn.cart["restaurant_name"], what=", ".join(came)))
    elif out and came:
        turn.say(turn.phrase("swapped_same", old=", ".join(out), new=", ".join(came)) + (_why(c, decision.why, turn.dishes[new[0]]) if len(new) == 1 and new[0] in turn.dishes else ""))
    else:
        turn.say(turn.phrase("removed", what=", ".join(out)) if out else turn.phrase("quantity", what=", ".join(came)))
    return True


async def _look_ahead(c: Ctx) -> list[dict]:
    """Run the obvious lookup before asking the model, which saves it a round. Only when the words that are left are
    food, or there are none: anything else is for the model to interpret."""
    turn, msg, text = c.turn, c.msg, normalize(c.text)
    open_wish = bool(c.line) and normalize(c.line).strip(" .") == "anything" and "?" not in c.text  # "bro I got dumped, feed me"
    if understand.mixed(c.text):  # what one of them wants must not narrow the search for all
        msg = replace(msg, dish_diet=None, min_spice=None, max_spice=None)
    if msg.restaurant or msg.maybe or msg.odd and not open_wish or c.asked or any(rx.search(text) for rx in (understand.USUAL, understand.TRACK)):
        return []
    if turn.cart["items"]:
        if understand.kind(c.text, msg) != "swap" or any(map(understand.is_food_word, msg.words)):
            return []
        name = "get_menu"
        found = (await turn.act(name, {"restaurant_id": turn.cart["restaurant_id"], "only_safe": True})).data
    else:
        said = (open_wish or msg.has_limits or msg.min_spice or msg.max_spice or msg.allergens or msg.diet or msg.dish_diet
                or any(rx.search(text) for rx in (understand.DELEGATES, understand.CHEAPEST, understand.FASTEST)))
        food = understand.only_names_food(c.text, msg) or all(map(understand.is_food_word, msg.words)) if msg.words else said
        if open_wish and msg.words and not food:
            food, msg = True, replace(msg, words=[w for w in msg.words if understand.is_food_word(w)])
        if not food or len(understand.split_dishes(msg)) > 1 or understand.SWAP.search(text):
            return []
        name = "search_restaurants"
        found = await RulePlanner(turn.act, {}, turn.limits, turn.cart, turn.user).search(msg, msg.quantity or 1)
    then = ("They asked a question: answer it from this, and add something only if they asked to have it."
            if "?" in c.text else "If the result fits, act on it now instead of looking again.")
    return [{"role": "user", "content": f"[app] {name} has already been run for this message. {then} "
             f"Result: {planner_llm.as_text(found)}"}]


_INTERNAL = re.compile(r"\b(?:search_restaurants|get_menu|add_to_cart|update_cart_item|view_cart|preview_order|place_order|track_order|cancel_order|get_past_orders"
                       r"|start_group_order|exclude_allergens|user_said_max_\w+|max_eta_minutes|confirmation_id|dish_id|restaurant_id)\b|\[app\]|```")
_BY_TOOLS = re.compile(r" (?:through|with|using|from|in) (?:the|my) (?:\w+ )?tools?\b(?: results?)?", re.I)
_LINK = re.compile(r"\bhttps?://\S+|\bwww\.\S+", re.I)


def _in_sixes(text: str) -> set[tuple[str, ...]]:
    w = re.findall(r"\w+", text.lower())
    return {tuple(w[i:i + 6]) for i in range(len(w) - 5)}


_OURS = _in_sixes(planner_llm.PROMPT) | _in_sixes(decide_.PROMPT)


def _not_for_people(text: str) -> bool:
    """Names of tools, code, our own instructions, or a link to somewhere else. No honest answer about food has those in it."""
    return bool(_INTERNAL.search(text) or any(not u.startswith(settings.public_url) for u in _LINK.findall(text)) or _OURS & _in_sixes(text))


def _hint(c: Ctx) -> str:
    """The plain line was not one code could act on alone, but it may still help the model that takes over."""
    if c.cant:
        return f"\nThe message in plain words: {c.line}. Also tell them that you cannot help with this: {c.cant[1]}."
    if not c.line or understand.at_odds(c.msg, understand.read(c.line)):
        return ""
    return f"\nThe message in plain words, as another model read it: {c.line}"


_WHEN = {"start_group_order": re.compile(r"friend|dost|group|share|link|together|team|everyone|colleague|invite|saath|join", re.I),
         "track_order": re.compile(r"order|track|where|kahan|kaha|status|kab|late|deliver|arriv|long|reach|coming|update", re.I),
         "get_past_orders": re.compile(r"order|last|usual|pichh?l|again|repeat|before|favou?rite|history|phir|same|always|hamesha|wahi|regular", re.I)}


def _of_use(tool: str, c: Ctx) -> bool:
    """Every step carries every tool's description, so those with nothing to do in this message stay at home."""
    if tool == "update_cart_item":
        return bool(c.turn.cart["items"])
    if tool == "track_order" and c.turn.state.get("last_order"):
        return True  # "is it anywhere near?"
    return tool not in ("cancel_order", "view_cart") and (tool not in _WHEN or bool(_WHEN[tool].search(c.text)))  # the note holds the cart


async def think(state: State, runtime: Run) -> dict:
    """One model step."""
    c, turn = runtime.context, runtime.context.turn
    c.engine, new = "llm", []
    if not state.get("messages"):
        if understand.mixed(c.text):
            turn.limits.dish.pop("diet", None)  # "one veg, one chicken": the model tells them apart
        new = [{"role": "system", "content": planner_llm.PROMPT}, *c.history, {"role": "user", "content": planner_llm.situation(
            turn.user, turn.limits, turn.cart, turn.state.get("shown", []), turn.hinglish, c.msg.quantity,
            suggest.moment(turn.user)) + _hint(c)}, {"role": "user", "content": c.text}, *await _look_ahead(c)]
    c.tools = planner_llm.slim_tools([t for t in await turn.tools.schemas() if _of_use(t["function"]["name"], c)])
    if (state.get("rounds", 0) >= settings.max_tool_rounds or c.usage.input + c.usage.output >= settings.max_message_tokens) and c.planner == "auto" and not c.had_cart and not turn.changed:
        log.warning("a model went in circles, code finishes")
        food = [w for w in c.msg.words if understand.is_food_word(w)]
        c.engine, c.msg = "rules", replace(c.msg, words=food, odd=[], unknown=[], text=" ".join(food) or "surprise me")
        return {"next": "rules"}
    if state.get("rounds", 0) >= settings.max_tool_rounds or c.usage.input + c.usage.output >= settings.max_message_tokens:
        if turn.changed and turn.cart["items"]:  # never leave a changed cart unmentioned
            turn.say(turn.phrase("so_far"))
            return {"next": "check", "retried": True}
        turn.say(turn.phrase("simpler"))
        return {"next": END}
    final, said_before, muted = {}, turn.reply, False

    try:
        async with c.place.lent(), asyncio.timeout(max(c.until - time.monotonic(), 0.1)):
            async for piece in planner_llm.stream_reply([*state.get("messages", []), *new], c.tools, c.usage):
                if piece is None:
                    turn.withdraw(said_before)
                    muted = False
                elif isinstance(piece, dict):
                    final = piece
                elif not muted:
                    if muted := bool(_not_for_people(turn.reply[len(said_before):] + piece)):
                        turn.withdraw(said_before)
                        continue
                    turn.reply += piece
                    turn.emit({"type": "delta", "text": piece})
    except (OpenAIError, TimeoutError) as e:
        if c.planner == "llm":
            raise
        log.warning("LLM unavailable, using rules: %s", type(e).__name__)
        c.engine = "rules-fallback"
        turn.limits.take_over()
        turn.withdraw(said_before)
        return {"next": "rules"}
    if final.get("tool_calls"):
        turn.withdraw(said_before)  # thinking aloud between tools is not part of the answer
    elif muted and not turn.changed:
        turn.say(turn.phrase("only_food"))
        return {"next": END}
    return {"next": "tools" if final.get("tool_calls") else "check", "messages": [*new, final], "rounds": state.get("rounds", 0) + 1}


async def tools(state: State, runtime: Run) -> dict:
    """Run what the model asked for, inside the user's limits and the list of tools it was given."""
    c, out = runtime.context, []
    allowed = {t["function"]["name"] for t in c.tools}
    for call in state["messages"][-1]["tool_calls"]:
        try:
            args = json.loads(call["function"]["arguments"] or "{}")
            assert isinstance(args, dict)
        except (ValueError, AssertionError):
            args = None
        if call["function"]["name"] not in allowed or args is None:
            content = {"error": {"code": "INVALID_CALL", "message": "Unknown tool or malformed arguments."}}
        elif call["function"]["name"] == "update_cart_item" and not args.get("quantity") and understand.one_more_eater(c.text) or (
                call["function"]["name"] == "add_to_cart" and args.get("replace_cart") and c.had_cart and understand.one_more_eater(c.text)):
            content = {"error": {"code": "INVALID_CALL", "message": "Someone else is eating too: what is in the cart stays. Add a dish for them from the same restaurant."}}
        elif (call["function"]["name"] == "add_to_cart" and (dish := c.turn.dishes.get(str(args.get("dish_id"))))
              and (understand.other_dish(c.text, c.msg, dish["name"]) or understand.not_asked_for(c.text, c.msg, dish["name"], [i["name"] for i in c.before]))):
            content = {"error": {"code": "NOT_WHAT_THEY_ASKED", "message": f"They asked for {' '.join(c.msg.words)}, and this is {dish['name']}. "
                                 "Add what they named, or if there is none, say so and ask before adding something else."}}
        elif (call["function"]["name"] == "update_cart_item" and not c.msg.quantity and understand.kind(c.text, c.msg) == "order"
              and (line := next((i for i in c.turn.cart["items"] if i["dish_id"] == args.get("dish_id")), None)) and (args.get("quantity") or 0) > line["quantity"]
              and understand.not_asked_for(c.text, c.msg, line["name"], [i["name"] for i in c.before])):
            content = {"error": {"code": "NOT_WHAT_THEY_ASKED", "message": f"They asked for {' '.join(c.msg.words)}, not for more {line['name']}. "
                                 "Add what they named, or if there is none, say so and leave the cart as it is."}}
        elif call["function"]["name"] == "update_cart_item" and args.get("quantity") == 0 and understand.takes_out_nothing(c.text, c.msg, [i["name"] for i in c.turn.cart["items"]]):
            content = {"error": {"code": "NOT_WHAT_THEY_ASKED", "message": "Nothing in the cart is what they want taken out. Leave the cart as it is and say so."}}
        else:
            for limit in understand.made_up(c.text, c.msg, args):
                del args[limit]
            content = (await c.turn.act(call["function"]["name"], args)).data
        out.append({"role": "tool", "tool_call_id": call["id"],
                    "content": planner_llm.as_text(content)})
    return {"messages": out, "next": "check" if _said_it_all(c, state["messages"][-1]["tool_calls"]) else "think"}


def _said_it_all(c: Ctx, calls: list[dict]) -> bool:
    """Everything asked for was found and added: the host can say so itself. That saves a wait for the model's last
    word, and leaves it no chance to undo what it just got right."""
    turn, items, asked = c.turn, c.turn.cart["items"], understand.split_dishes(c.msg)
    if understand.mixed(c.text) and len(asked) < 2 or any(call["function"]["name"] != "add_to_cart" for call in calls) or not turn.changed or c.had_cart or len(items) != max(len(asked), 1):
        return False
    if len(asked) > 1:
        left = list(items)
        for msg in asked:
            line = next((i for i in left if i["quantity"] == (msg.quantity or 1) and wanted(msg, turn.dishes.get(i["dish_id"], NO_DISH))), None)
            if not line:
                return False
            left.remove(line)
        turn.say(turn.phrase("several", restaurant=turn.cart["restaurant_name"], what=", ".join(f"{i['quantity']} × {i['name']}" for i in items)))
        return True
    line = items[0]
    if len(calls) != 1 or line["dish_id"] not in turn.exact or line["quantity"] != (c.msg.quantity or 1):
        return False
    d, place = turn.exact[line["dish_id"]]
    turn.say(turn.phrase("picked", what=f"{line['quantity']} × {d['name']}", restaurant=place, rating=d["rating"], spice=d["spice_level"],
                         eta=d["eta_minutes"]) + _reason(c, calls[0], d))
    return True


_MILD, _SPICY = re.compile(r"\b(?:mild|light|gentle|soothing|halk[aei])\b", re.I), re.compile(r"\b(?:spicy|fiery|hot|teekh\w*|tikh\w*)\b", re.I)
_PROMISE = re.compile(r"\bfree\b|\bsafe\b|\ballerg|\bwithout\b|\bno \w+", re.I)  # what a dish leaves out is for the labels to say


def _reason(c: Ctx, call: dict, dish: dict) -> str:
    return _why(c, json.loads(call["function"]["arguments"] or "{}").get(WHY), dish)


def _why(c: Ctx, why: str | None, dish: dict) -> str:
    """The model's own words on why, when there was more to the message than the name of a dish, and only if they fit the dish."""
    if not isinstance(why, str) or not why.strip() or _not_for_people(why) or understand.only_names_food(c.text, c.msg) or len(why) > 200 or re.search(r"[?₹\n]", why):
        return ""
    if re.search(r"\b(?:they|they'\w+|their|them|the user)\b|^\W*you(?::| said| asked| want)", why, re.I):  # said about them, not to them
        return ""
    if _LIGHTER.search(why) or _LIGHT.search(why) and (dish["spice_level"] > 2 or answers_to(dish["name"], "") & {"crispy", "dessert"}):
        return ""
    if _PROMISE.search(why) or _HEALTH.search(why) or re.search(r"\bgoes (?:well|great|perfectly)? ?with\b", why) or _MILD.search(why) and dish["spice_level"] >= 3 or _SPICY.search(why) and dish["spice_level"] <= 1:
        return ""
    others = {n for d in c.turn.dishes.values() if (n := d["name"].split(" (")[0].lower()) not in dish["name"].lower()}
    counts = {understand._number(n) for n in re.findall(rf"\b{understand._N}\b", why.lower())} - {1}
    if any(n in why.lower() for n in others) or counts - {i["quantity"] for i in c.turn.cart["items"]}:  # it tells of another order than this one
        return ""
    why = why.strip().rstrip(".")
    return f" {why[0].upper()}{why[1:]}."


async def _finish_swap(c: Ctx) -> None:
    """Asked for something else in place of the one dish there was, a model may add the new one and forget the old, or add it twice."""
    turn, now = c.turn, c.turn.cart["items"]
    if not turn.changed or len(c.before) != 1 or len(now) != 2 or understand.kind(c.text, c.msg) != "swap" or understand.ADD.search(normalize(c.text)):
        return
    old = c.before[0]
    kept, new = next((i for i in now if i["dish_id"] == old["dish_id"]), None), next((i for i in now if i["dish_id"] != old["dish_id"]), None)
    if kept and new and kept["quantity"] == old["quantity"]:
        await turn.act("update_cart_item", {"dish_id": old["dish_id"], "quantity": 0})
        if new["quantity"] != (qty := c.msg.quantity or old["quantity"]):
            await turn.act("update_cart_item", {"dish_id": new["dish_id"], "quantity": qty})


_WANTS_A_LIST = re.compile(r"\?|\b(?:show|list|options?|choices?|menu|which|what|suggest\w*|recommend\w*|compare|dikha\w*|batao|kya|kaun\w*)\b", re.I)


def _asked_needlessly(c: Ctx) -> bool:
    """They named a dish or a requirement, the search found exactly that, and the model asks "which one?" instead of picking."""
    turn, msg = c.turn, c.msg
    return ("?" in turn.reply and not turn.changed and not c.had_cart and bool(turn.exact) and not _WANTS_A_LIST.search(normalize(c.text))
            and not _WANTS_A_LIST.search(c.text) and not (msg.restaurant or msg.unknown or msg.odd or msg.maybe or msg.uncheckable)
            and bool(msg.words or msg.max_total or msg.max_eta or msg.min_spice or msg.max_spice)  # an allergy alone is no order
            and understand.kind(c.text, msg) == "order")


_NOT_MONEY = re.compile(r"₹ ?(\d+)(?= ?(?:min|minutes|mins|km|stars?)\b)")
_IDS = re.compile(r"\s*[(\[]?\b[DR]\d{3,5}\b[)\]]?:?")
_PRICE = re.compile(r"(?:₹|\brs\.? ?|\brupees )\s?(\d[\d,]*)(?!\s*(?:cheaper|less|more|extra|over|under)\b)", re.I)


def _unknown_price(c: Ctx) -> int | None:
    """A price in the reply that is in no tool result, nor in what was said before. Two or more of a dish is fine."""
    turn, u = c.turn, c.turn.user
    known = turn.figures | {u.budget} | figures(" ".join([c.text, *(m["content"] for m in c.history), *map(json.dumps, (turn.limits.saved(), turn.state.get("shown", []), turn.cart))]))
    prices = [int(p.replace(",", "")) for p in _PRICE.findall(turn.reply)]
    return next((p for p in prices if p not in known and not any(p == f * n for f in turn.figures if f > 20 for n in range(2, 13))), None)


_CLAIM = re.compile(r"\b(\w+)[ -]free\b|\b(?:no|without(?: any)?|free (?:of|from)|(?:contains?|has|have) no) (\w+)", re.I)
_INVENTED = re.compile(r"\b(?:boneless|bone[ -]in|organic|free[ -]range|locally sourced|preservatives?)\b", re.I)  # nothing on a menu says so
# "A lighter option": a menu has a price, a rating, a spice level and labels. How light, oily or fresh a dish is, nobody told us.
_FEEL = (r"(?:(?:much |far |slightly |a bit |a little )?(?:lighter|healthier|fresher|crispier|softer|juicier|creamier|heavier)|(?:less |not (?:too |so |very |as )?|non[ -]?|low[ -])(?:oily|greasy|creamy|heavy|oil|fatty|salty)"
         r"|(?:prepared|cooked|made|fried) (?:with|in|using) [^.!?,]{0,15}\b(?:oil|ghee)|made (?:with|of|from|using) (?![^.!?]*\b(?:dairy|gluten|eggs?|peanuts?|nuts?|soy|shellfish|fish)\b)|authentic|home-?made|hygienic|popular(?: choice)?|(?:crowd|customer|local|all-time) favou?rite|best[- ]?sell(?:er|ing)|zyada halk[aei]|kam (?:tel|oily)\w*)")
_A_LIGHTER = re.compile(rf"\ban? {_FEEL}(?:,| and)? (?=[a-z])", re.I)
_LIGHTER = re.compile(rf"\b{_FEEL}\b", re.I)
_LIGHT = re.compile(r"\b(?:light|halk[aei]|(?:easy|easier|gentle|gentler) (?:on|to|for) (?:the |your )?(?:stomach|tummy|digest\w*))\b", re.I)  # fair of a mild dish


def _unbacked(sentence: str) -> bool:
    return bool(_LIGHTER.search(sentence)) and not _DENIES.search(_LIGHTER.sub(" ", sentence)) and "?" not in sentence


def _only_known(text: str) -> str:
    """What a model said, without how light or oily it says a dish is."""
    text = _A_LIGHTER.sub("another ", text)
    return "".join(s for s in re.split(r"(?<=[.!?\n])(?=\s)", text) if not _unbacked(s)).strip()


_EACH = re.compile(r"\b(\d{1,2}|two|three|four|five|six)\b[^₹]*₹ ?([\d,]+) (?:each|per)\b", re.I)


def _right_sums(text: str) -> str:
    """"Two at ₹143 each is cheaper than one at ₹170": a model's sum, done again."""
    def cost(side: str) -> int | None:
        if m := _EACH.search(side):
            return (int(m[1]) if m[1].isdigit() else "two three four five six".split().index(m[1].lower()) + 2) * int(m[2].replace(",", ""))
        return int(m[1].replace(",", "")) if (m := re.search(r"₹ ?([\d,]*\d)", side)) else None
    out = []
    for s in re.split(r"(?<=[.!?\n])(?=\s)", text):
        left, than, right = s.partition(" cheaper than ")
        a, b = (cost(left), cost(right)) if than else (None, None)
        out.append(f"{' ' * s.startswith(' ')}That is ₹{a} against ₹{b}." if a and b and a >= b else s)
    return "".join(out)


def _says_little(said: str) -> bool:
    """Whether hardly anything is left once the claims of lightness are gone: "Which one would you like?", with no dish named."""
    return any(map(_unbacked, re.split(r"(?<=[.!?\n])(?=\s)", _A_LIGHTER.sub("another ", said)))) and "₹" not in _only_known(said)


_PROMISES = re.compile(r"(?:\b100 ?%|\b(?:completely|totally|absolutely|guaranteed?|perfectly)\b)[^.!?]{0,40}\b(?:safe|free)\b", re.I)
_SAFE_FOR = re.compile(r"\b(?:sugar|carb|keto|diabet\w*|halal|oil|salt|msg|onion|garlic)[ -](?:safe|free|friendly) ", re.I)  # no label says so
_DENIES = re.compile(r"\b(?:can(?:no|['’])t|cannot|not|never|unable|nahi)\b", re.I)


def _false_label(turn: Turn) -> str | None:
    """"Paneer Biryani is dairy-free", when its label says dairy."""
    for sentence in re.split(r"(?<=[.!?\n])\s+", turn.reply):
        claimed = {a for m in _CLAIM.finditer(sentence) for a in understand.read(f"no {m[1] or m[2]}").allergens} if not _DENIES.search(sentence) else set()
        named = {d["name"] for d in turn.dishes.values() if d["name"].split(" (")[0].lower() in sentence.lower()} if claimed else set()
        for name in named:
            if wrong := claimed & set.intersection(*(guardrails.dish_allergens(d["name"], d["allergens"]) for d in turn.dishes.values() if d["name"] == name)):
                return f"{name} is labelled {', '.join(sorted(wrong))}"
    return None


_ADDED = re.compile(r"\b(?:added|adding|add (?:kar )?(?:diya|di|diye)|daal (?:diya|di))\b", re.I)


def _not_in_cart(turn: Turn) -> str | None:
    """"Made it 2 and added Dal Makhani", when only the first is true."""
    have = " ".join(i["name"].lower() for i in turn.cart["items"])
    for sentence in re.split(r"(?<=[.!?\n])\s+", turn.reply):
        if (m := _ADDED.search(sentence)) and not _DENIES.search(sentence) and "?" not in sentence:
            for name in sorted({d["name"].split(" (")[0] for d in turn.dishes.values()}, key=len, reverse=True):
                if name.lower() in sentence.lower() and name.lower() not in have and not re.search(r"\b(?:instead of|replac|swapp|ki jagah|removed|hata)", sentence[:m.start()] + sentence[m.end():], re.I):
                    return name
    return None


def _wrong_fact(c: Ctx) -> tuple[str, str] | None:
    """What to tell the model, and what to tell the user if it does not mend it."""
    if (price := _unknown_price(c)) is not None:
        return f"₹{price} is in no tool result. Give only prices the tools returned", c.turn.phrase("no_price")
    if label := _false_label(c.turn):
        return label, c.turn.phrase("label_says", what=label)
    return None


async def check(state: State, runtime: Run) -> dict:
    """The model is done. If the cart changed, preview it; one refused preview goes back to the model to fix."""
    c, turn = runtime.context, runtime.context.turn
    await _finish_swap(c)
    if turn.changed and _CLAIMS_PLACED.search(turn.reply) and not _DENIES.search(turn.reply):
        turn.withdraw()  # "order ho gaya!": the cart and the question say what is true
    if not turn.changed and _says_little(turn.reply):
        turn.withdraw()
        if state.get("retried"):
            return {"next": "rules"}
        return {"next": "think", "retried": True, "messages": [{"role": "user", "content": (
            "[app] Your reply was withdrawn: no tool says how light, oily or fresh a dish is. Answer again with the price, rating, time and spice level the tools returned.")}]}
    tidy = _NOT_MONEY.sub(r"\1", _IDS.sub("", _BY_TOOLS.sub("", _only_known(turn.reply.replace(_BY_TOOL, ""))))).strip()  # "under ₹15 minutes"
    if tidy != turn.reply.strip():
        turn.withdraw()
        turn.say(tidy)
    if wrong := _wrong_fact(c):
        turn.withdraw()
        if not turn.changed and not state.get("retried"):
            return {"next": "think", "retried": True, "messages": [{"role": "user", "content": (
                f"[app] Your reply was withdrawn: {wrong[0]}. Answer again from the tool results only.")}]}
        if not turn.changed:
            turn.say(wrong[1])
            return {"next": END}
    if not turn.changed and (name := await _sold_after_all(c, turn.reply)):
        turn.withdraw()
        await _show_it(c, name)
        return {"next": END}
    if c.msg.uncheckable and not turn.changed and turn.offered():
        turn.reply, said = _SAFE_FOR.sub("", turn.reply), turn.reply
        if turn.reply != said:
            turn.emit({"type": "replace", "text": turn.reply})
        turn.say(turn.phrase("unlabelled", what=", ".join(c.msg.uncheckable)))
    if turn.changed and (name := _not_in_cart(turn)):
        turn.withdraw()
        if not state.get("retried"):
            return {"next": "think", "retried": True, "messages": [{"role": "user", "content": (
                f"[app] Your reply was withdrawn: {name} is not in the cart. If they asked for it, call add_to_cart for it now. Leave the rest of the cart as it is.")}]}
        turn.say(turn.phrase("not_that", what=name))
    if _PROMISES.search(turn.reply) and not _DENIES.search(turn.reply):
        turn.say(turn.phrase("labels"))
    if turn.changed and turn.cart["items"]:
        # An edit the user asked for is theirs to decide, not the model's to undo.
        if c.had_cart or state.get("retried"):
            await turn.show_preview()
        elif problem := await turn.preview():
            return {"next": "think", "retried": True, "messages": [{"role": "user", "content": (
                f"[app] Preview refused: {problem} Fix the cart within the user's limits, or explain what is not possible.")}]}
    elif not turn.changed and _CLAIMS_ADDED.search(turn.reply):
        # It says it added something, but no tool did. Never let that stand: the next turn would believe it too.
        turn.withdraw()
        if not state.get("retried"):
            return {"next": "think", "retried": True, "messages": [{"role": "user", "content": (
                "[app] Your reply was withdrawn: you said you changed the cart, but you called no cart tool and it is as it was. "
                "Call add_to_cart or update_cart_item now if the user asked for it, or answer without claiming it.")}]}
        if any(map(understand.is_food_word, c.msg.words)) if not c.had_cart else understand.kind(c.text, c.msg) in ("swap", "quantity", "remove"):
            return {"next": "rules"}  # it will not call the tool, but what they want is clear
        if turn.cart["items"]:
            turn.say(turn.phrase("unsure"))
            await turn.show_preview()
            return {"next": END}
        turn.say(turn.phrase("not_added"))
    elif not state.get("retried") and _asked_needlessly(c):
        turn.withdraw()
        return {"next": "think", "retried": True, "messages": [{"role": "user", "content": (
            "[app] Your question was withdrawn: the message says enough, and your search found dishes that fit. Pick the best "
            "match yourself and call add_to_cart now, with the quantity they gave. They see it and can change it before anything is ordered.")}]}
    elif turn.changed:
        pass  # they had it all taken out
    elif not turn.cart["items"] and "?" not in turn.reply and turn.offered():
        turn.say(turn.phrase("pick"))
    elif not turn.cart["items"] and "?" not in turn.reply and turn.instead:
        # "Nothing matches" is a dead end when the search did suggest something.
        turn.say(turn.phrase("instead", what=", ".join(f"{d['name']} from {d['restaurant']} (₹{d['price']})" for d in turn.instead)))
    if _CLAIMS_PLACED.search(turn.reply):
        turn.say(turn.phrase("nothing_ordered"))
    return {"next": END}


async def _plan_with_rules(turn: Turn, msg: understand.Message, asked: list[dict] | None = None, note: str = "") -> None:
    turn.say(await RulePlanner(turn.act, turn.state, turn.limits, turn.cart, turn.user, turn.hinglish, asked).run(msg))
    if turn.changed and turn.cart["items"]:
        if note:
            turn.say(note)
        await turn.show_preview()
        if note:
            _offer_fixes(turn, msg)


def _own_up(c: Ctx) -> str:
    """Rules standing in for a model miss hints. Said before the order is shown, so that a missed allergy can still be named."""
    msg, turn = c.msg, c.turn
    if c.engine != "rules-fallback" or c.had_cart or c.asked or understand.only_names_food(c.text, msg):
        return ""
    heard = _heard(msg)
    return turn.phrase("heard", what=heard) if heard else turn.phrase("heard_nothing")


def _offer_fixes(turn: Turn, msg: understand.Message) -> None:
    """Without a whole conversation a hint may have been missed. The page shows these as buttons, and each is a message Genie acts on."""
    heard = _heard(msg).split(", ")
    veg = turn.user.diet in ("veg", "vegan", "jain") or "veg" in heard
    heat = "mild" in heard or "spicy" in heard
    turn.emit({"type": "fixes", "replies": [*([] if veg else ["veg"]), *([] if heat else ["mild", "spicy"]),
                                            *(w for w in ("cheap", "quick") if w not in heard)]})


def _heard(msg: understand.Message) -> str:
    """The requirements in it, in the words to say them with."""
    heard = [f"no {a.replace('_', ' ')}" for a in (*msg.allergens, *(w for w in msg.without if understand.is_food_word(w)))] + [d for d in dict.fromkeys((msg.diet, msg.dish_diet)) if d]
    heard += ["mild"] if msg.max_spice else ["spicy"] if msg.min_spice else []
    heard += [f"up to ₹{msg.max_total}"] if msg.max_total else []
    heard += [f"within {msg.max_eta} min"] if msg.max_eta else []
    t = normalize(msg.text)
    heard += ["cheap"] if not msg.max_total and understand.CHEAPEST.search(t) else []
    heard += ["quick"] if not msg.max_eta and understand.FASTEST.search(t) else []
    return ", ".join(heard)


async def _restated(c: Ctx) -> None:
    """The models have no room for a whole conversation this minute. One may still have room to say in plain words what was meant."""
    if c.engine != "rules-fallback" or c.asked or c.turn.changed or c.settled or understand.only_names_food(c.text, c.msg):
        return
    line = await _plain_words(c)
    if line and (msg := understand.with_hints(c.msg, line, not c.had_cart)):
        _take(c, msg)


async def _plain_words(c: Ctx) -> str | None:
    if not c.line_asked:
        c.line_asked = True
        async with c.place.lent():
            c.line, c.cant = understand.without_cant(await planner_llm.restate(c.text, c.usage), c.text)
    return c.line


def _own_what_cannot(c: Ctx) -> None:
    """They asked for a refund too, or a table. Dropped without a word, they would count on it. Said before the order, which ends in a question."""
    if c.cant:
        note, said, c.cant = c.turn.phrase(c.cant[0], what=c.cant[1]), c.turn.reply, None
        c.turn.withdraw()
        c.turn.say(note)
        if said:
            c.turn.say(said)


def _take(c: Ctx, msg: understand.Message) -> None:
    c.msg = msg
    c.turn.limits.tighten(msg)
    _remember_wish(c.turn.state, c.text, msg, not c.had_cart)


async def brief(_: State, runtime: Run) -> dict:
    """Only the backups are left, so a model only says in one plain line what was meant, and code does the rest. If the line holds
    something code does not know, or leads nowhere, the message gets a whole conversation after all."""
    c, turn = runtime.context, runtime.context.turn
    line = await _plain_words(c)
    if c.cant and normalize(line or "").strip(" .") == "nothing":
        c.engine = "llm"
        _own_what_cannot(c)
        return {"next": END}
    apart = understand.for_each(line) if line else ""
    known = {*c.msg.uncheckable, *(("onion", "garlic") if c.msg.diet == "jain" else ())}
    if (line and understand.usable(line, c.msg) and (msg := understand.with_hints(c.msg, line, True)) and (apart or not understand.mixed(c.text))
            and not (msg.maybe or {*msg.uncheckable} - known or understand.at_odds(c.msg, msg, turn.user.allergens) and not apart)):
        if apart:
            msg.text, msg.dish_diet, msg.min_spice, msg.max_spice = apart, None, None, None  # these belong to one of the dishes
        _take(c, msg)
        reply = await RulePlanner(turn.act, turn.state, turn.limits, turn.cart, turn.user, turn.hinglish).run(msg)
        before, turn.reply = turn.reply, turn.reply + reply
        named = turn.offered()
        turn.reply = before
        if turn.changed or named:
            c.engine = "llm"
            if "wish" in turn.state and not msg.without:
                turn.state["wish"]["plain"] = True  # code acted on all of it, so "something cheaper" needs no model either
            _own_what_cannot(c)
            turn.say(reply)
            if turn.changed and turn.cart["items"]:
                if heard := _heard(msg):
                    turn.say(turn.phrase("took_as", what=heard))
                await turn.show_preview()
                _offer_fixes(turn, msg)
            return {"next": END}
        turn.state.pop("offer", None)
    await planner_llm.my_turn(c.place)
    if planner_llm.all_resting():
        c.engine = "rules-fallback"
        return {"next": "rules"}
    return {"next": "think" if settings.llm_always else "decide"}


async def rules(_: State, runtime: Run) -> None:
    c, turn = runtime.context, runtime.context.turn
    await _restated(c)
    if not c.had_cart:
        c.msg = understand.without_story(c.msg)
    # A model would have made sense of "milk and I have a history". The rules did not, so they ask.
    if (maybe := [a for a in c.msg.maybe if a not in (*turn.user.allergens, *turn.limits.allergens)]) and not turn.changed and not c.settled:
        turn.state["maybe"] = {"allergens": maybe, "text": c.text}
        turn.say(turn.phrase("maybe_avoid", what=", ".join(maybe).replace("_", " ")))
        c.engine = "rules" if c.engine == "host" else c.engine
        return
    await _finish_swap(c)
    if turn.changed and not c.had_cart and len(understand.split_dishes(c.msg)) > len(turn.cart["items"]):
        for i in list(turn.cart["items"]):  # it left after the first of several dishes: half an order is no use, so start over
            await turn.act("update_cart_item", {"dish_id": i["dish_id"], "quantity": 0})
        turn.changed = False
    if turn.changed:  # the model failed after moving the cart: show it, do not add more on top
        turn.say(turn.phrase("dropped_out"))
        if turn.cart["items"]:
            await turn.show_preview()
        return
    c.engine = "rules" if c.engine == "host" else c.engine
    _own_what_cannot(c)
    await _plan_with_rules(turn, c.msg, c.asked, _own_up(c))


async def certain(_: State, runtime: Run) -> dict:
    """Every word was understood, so a model could only add a wait. If that leads nowhere, a model may still have an idea."""
    c, turn = runtime.context, runtime.context.turn
    planner = RulePlanner(turn.act, turn.state, turn.limits, turn.cart, turn.user, turn.hinglish, c.asked)
    reply = await planner.run(c.msg)
    before, turn.reply = turn.reply, turn.reply + reply
    # "No pizza here. There is this, or this": a model would only take longer to say the same.
    told = planner.settled or not c.had_cart and (turn.offered() or len(understand.split_dishes(c.msg)) > 1)
    turn.reply = before
    if c.msg.restaurant and any(reply == turn.phrase("closed", restaurant=r) for r in turn.closed):
        told = True  # the place they named is closed: that settles it
    if c.had_cart and understand.kind(c.text, c.msg) == "swap" and any(not understand.is_food_word(w) for w in c.msg.words):
        told = True  # "swap the rice for coke": no menu has any, and the cart stays
    if not turn.changed and not c.then and len(c.text.split()) >= 6 and _one_line_first(c, "certain")["next"] == "reword":
        turn.state.pop("offer", None)  # code thought it knew every word and still found nothing: one more reading before saying so
        return {"next": "reword"}
    if not (turn.changed or told or turn.state.get("offer", {}).get("replace_cart") or understand.kind(c.text, c.msg) in ("view", "track", "usual", "keep")):
        turn.state.pop("offer", None)
        return {"next": "rules" if planner_llm.all_resting() else "decide"}
    old = next((i for i in turn.cart["items"] if i["dish_id"] == c.instead), None)
    if old and turn.changed and len(turn.cart["items"]) == 2 and understand.picked(c.text) is not None:
        await turn.act("update_cart_item", {"dish_id": old["dish_id"], "quantity": 0})
        reply = turn.phrase("swapped_same", old=old["name"], new=turn.cart["items"][0]["name"])
    c.engine = "rules"
    asks_again = c.pending and not turn.changed and understand.kind(c.text, c.msg) in ("view", "track")  # "what's my total?", before the yes
    if not (asks_again and understand.kind(c.text, c.msg) == "view"):  # the order itself says it all
        turn.say(turn.phrase("track_none") if asks_again and reply.startswith(turn.phrase("track_none")) else reply)
    if (turn.changed or asks_again) and turn.cart["items"]:
        await turn.show_preview()
    return {"next": END}


_HOST_NODES = {"place": place, "decline": decline, "unlabelled": unlabelled, "off_topic": off_topic, "accept_offer": accept_offer, "address": address,
               "raise_limit": raise_limit, "clear": clear, "cancel": cancel, "group": group, "preview": preview, "facts": facts, "ask": ask, "unsure": unsure,
               "suggest": suggest_now, "rules": rules}


def _build():
    g = StateGraph(State, context_schema=Ctx)
    for name, fn in {"route": route, "certain": certain, "reword": reword, "brief": brief, "decide": decide, "think": think, "tools": tools, "check": check, **_HOST_NODES}.items():
        g.add_node(name, fn)
    g.add_edge(START, "route")
    g.add_conditional_edges("route", lambda s: s["next"], ["certain", "reword", "brief", "decide", "think", *_HOST_NODES, END])
    # A model has a say in reword, so there is no way from it to place: only route, which goes by what they typed, may order.
    g.add_conditional_edges("reword", lambda s: s["next"], ["route", "certain", "brief", "decide", "think", *(n for n in _HOST_NODES if n != "place"), END])
    g.add_conditional_edges("brief", lambda s: s["next"], ["decide", "think", "rules", END])
    g.add_conditional_edges("certain", lambda s: s["next"], ["reword", "decide", "rules", END])
    g.add_conditional_edges("decide", lambda s: s["next"], ["think", "check", "rules", "unsure", "ask"])
    g.add_conditional_edges("think", lambda s: s["next"], ["tools", "check", "rules", END])
    g.add_conditional_edges("tools", lambda s: s["next"], ["think", "check"])
    g.add_conditional_edges("check", lambda s: s["next"], ["think", "rules", END])
    for name in _HOST_NODES:
        g.add_edge(name, END)
    return g.compile()


graph = _build()


def _remember_wish(state: dict, text: str, msg: understand.Message, empty: bool) -> None:
    """What this order should be like, so that "something else" stays mild if mild was asked for.
    `plain` is False once anything was said that only a model understood; it holds until the order is placed."""
    if understand.is_yes(text) or understand.is_no(text) or understand.picked(text) is not None:
        return
    if understand.is_question(text) and not empty:
        return  # "is it spicy?" does not ask for spicy
    what, before = understand.kind(text, msg), state.get("wish", {})
    if what not in ("order", "swap", "usual"):
        return
    heat = msg.min_spice is not None or msg.max_spice is not None
    keep = {} if heat or msg.words else before
    state["wish"] = {
        "plain": before.get("plain", True) and (understand.certain(text, msg, empty) or understand.no_preference(text, msg)),
        "min_spice": keep.get("min_spice", msg.min_spice), "max_spice": keep.get("max_spice", msg.max_spice),
        "veg": msg.dish_diet == "veg" or before.get("veg", False) and not msg.words,
        "words": msg.words or before.get("words", []),
    }


_BY_TOOL = "(added with a tool, and shown as an order to confirm)"
_SUMMARY = re.compile(r"\n\n[^\n]+\n(?:• [^\n]+\n)+.*", re.S)


def _for_model(m: dict, user: User) -> str:
    """What was said, without our order summaries: the cart is in the note, the address is nobody's business, and models copy them."""
    text = m["content"] if m["role"] == "user" else _SUMMARY.sub(f" {_BY_TOOL}", "\n\n" + m["content"]).strip()
    return text.replace(user.address, "their address")


async def run_turn(user: User, conversation_id: str | None, text: str, planner: str = "auto") -> AsyncIterator[dict]:
    """Yields UI events. planner: auto | llm | rules | the name of a provider, which is auto with only its models."""
    t0, place = time.perf_counter(), Place()
    await place.take()
    try:
        async with aclosing(_turn(user, conversation_id, text.strip(), planner, place, t0)) as events:
            async for event in events:
                yield event
    finally:
        place.give_up()


async def _turn(user: User, conversation_id: str | None, text: str, planner: str, place: Place, t0: float) -> AsyncIterator[dict]:
    alone = planner not in ("auto", "llm", "rules")
    planner_llm.only.set(planner if alone else None)
    planner = "auto" if alone else planner
    if planner == "auto" and not ratelimit.room(f"models:{user.id}", settings.model_turns_per_hour):
        planner = "rules"  # one person cannot use up what is free for everybody
    cid, history, state = await _wait_for_turn(user.id, conversation_id, place)
    if is_here():
        token = auth.for_this_turn(user)
    else:  # MCP_URL names another server: it can only look the token up
        token = await to_thread.run_sync(auth.issue_token, user.id, "genie", 600)
        auth.remember(token, user)
    limits = Limits(**state.get("limits", {}), budget=user.budget)
    turn, before, place_before, ordered = None, [], None, None
    try:
        said, settled, hinglish = text, False, state.get("hinglish", False)
        if maybe := state.pop("maybe", None):  # we asked whether to keep something out; only a no means no
            settled = understand.is_no(text) or understand.is_yes(text)
            if not understand.is_no(text):
                limits.allergens = sorted({*limits.allergens, *maybe["allergens"]})
            text = maybe["text"] if settled else text  # and now for what they came for
        text = re.sub(r"(?i)\bnon-veg[ ,.]+(?:only |just |sirf )?non[ -]?veg\b", "non-veg", understand.NO_VEG.sub("non-veg", text))
        text = await to_thread.run_sync(loosely.spelled, text)
        msg = await to_thread.run_sync(understand.read, text)
        if medicine := (rest := understand.without_medicine(text)) is not None:
            text = rest
            msg = await to_thread.run_sync(understand.read, text)
        if history and "label" in history[-1]["content"] and (again := understand.and_that(text)):
            text = again
            msg = await to_thread.run_sync(understand.read, text)
        if history and any(say("allergic_to_what", h) in history[-1]["content"] for h in (False, True)) and asides.names_it(text):
            text = f"i'm allergic to {text}"  # we asked what they are allergic to. "Peanuts" is no order
            msg = await to_thread.run_sync(understand.read, text)
        if fixed := await to_thread.run_sync(asides.corrected, text):
            text = fixed
            msg = await to_thread.run_sync(understand.read, text)
        text, cannot_leave = understand.with_count(text), ()
        text = plain if re.search(r"[a-z]", plain := understand.without_unsold_meat(text), re.I) else text
        text = await to_thread.run_sync(whole.said_alone, text)
        if part := asides.without_one(text):
            text, *cannot_leave = part
        elif part := understand.without_side(text):
            text, cannot_leave = part[0], ("no_such", part[1])
        if part or text != said:
            msg = await to_thread.run_sync(understand.read, text)
        if hurry := (rest := understand.without_skipping(text)) is not None:
            text = rest
            msg = await to_thread.run_sync(understand.read, text)
        if plain := asides.before_the_order(text) or asides.yes_but(text) or asides.as_which(text):
            text = plain
            msg = await to_thread.run_sync(understand.read, text)
        if reworded := await to_thread.run_sync(lambda: whole.asks_price(text) or cover.opening(text) or whole.asks_about_it(text) or loosely.question(text) or loosely.question(said)):
            lost = [k for k in asides.beyond(text)[0] if k in ("no_extras", "no_cab") and not asides.beyond(reworded)[0]]  # "that price is too much, got a coupon?" is two questions
            text, hinglish = reworded, understand.is_hinglish(text, before=hinglish)  # every word of it understood: the same wish, without the words around it
            msg = await to_thread.run_sync(understand.read, text)
        if plain := asides.without_bones(text):
            text, cannot_leave = plain, cannot_leave or ("unlabelled", "bones")
            msg = await to_thread.run_sync(understand.read, text)
        beyond, rest = asides.beyond(text)
        apart, rest = asides.two_things(rest, user.city, bool(state.get("last_order")))
        if not beyond and (plain := asides.without_extra(rest)):
            rest, apart = plain, [*apart, "as_listed"]
        if plain := asides.without_drink(rest):
            rest, apart = plain, [*apart, "no_drinks"]
        apart += lost if reworded else []
        if beyond := [*beyond, *apart]:
            text = await to_thread.run_sync(lambda: asides.corrected(rest) or cover.opening(rest) or rest)
            msg = await to_thread.run_sync(understand.read, text)
        if msg.diet == "veg" and not msg.allergens and state.get("shown") and (understand.one_more_eater(text) or asides.for_a_guest(text)):
            msg = replace(msg, diet=None, dish_diet="veg")  # a guest's diet is for the guest's dish. An allergy still covers the whole order
        if (guest := asides.diet_for_another(text)) and guest[0] == "vegan" and {*msg.allergens} <= {"dairy", "egg"}:
            msg = replace(msg, diet=None, dish_diet=None, allergens=[])  # no dairy and no egg for them, and butter chicken for the one who asks
        if msg.diet and not msg.allergens and (asides.diet_for_another(text) or msg.diet == "veg" and asides.veg_and_not(text, msg)):
            msg = replace(msg, diet=None, dish_diet=None if asides.diet_for_another(text) else "veg")  # one of them eats so, not all
        msg = understand.mild_for_a_child(msg)
        untouched = replace(limits)
        limits.tighten(msg)
        state["hinglish"] = hinglish if reworded else understand.is_hinglish(text, before=hinglish)
        asked, how_many = state.pop("options", []), state.pop("how_many", None)
        if asked and how_many and (understand.is_yes(text) or understand.picked(text) is not None):
            msg.quantity = how_many  # "biryani for two", an offer, "the first one": still two
        yield {"type": "meta", "conversation_id": cid}

        async with connect(token) as mcp:
            cart = (await mcp.call("view_cart", {})).data
            plain = planner != "llm" and not settings.llm_always and not (settled or medicine or hurry or cannot_leave)
            if plain and (meant := await to_thread.run_sync(_plainly, said, cart.get("items") or [], state)):
                text, beyond = meant[0], list(dict.fromkeys([*beyond, *meant[1]]))
                msg, limits, state["hinglish"] = await to_thread.run_sync(understand.read, text), untouched, understand.is_hinglish(said, before=hinglish)
                limits.tighten(msg)
            elif plain and not cart.get("items") and (first := await to_thread.run_sync(loosely.order, said)):  # dishes sold here, with their numbers: read by the evidence
                text, beyond = first[0], list(dict.fromkeys([*beyond, *first[1]]))
                msg, limits = await to_thread.run_sync(understand.read, text), untouched
                limits.tighten(msg)
            elif cart.get("items") and msg.diet and not msg.allergens and await to_thread.run_sync(loosely.of_that_kind, text, cart["items"]):
                msg, limits = replace(msg, diet=None), untouched  # "remove the vegetarian dish": which one goes, not what they eat
                limits.tighten(msg)
            if text and "address" in beyond and cart.get("items") and await to_thread.run_sync(loosely.nothing_left, text, cart["items"]):
                text = ""  # the address was all it was about: the order is shown again as it is
                msg = understand.read(text)
            turn = Turn(user, mcp, state, limits, state["hinglish"], asked)
            turn.cart = cart
            before, place_before, ordered = list(turn.cart["items"]), turn.cart["restaurant_id"], state.get("last_order")
            _remember_wish(state, text, msg, not (turn.cart or {}).get("items"))
            heard = [{"role": m["role"], "content": _for_model(m, user)} for m in history[-12:]]
            turn.text, turn.msg, turn.before = said, msg, before
            if text != said and re.search(r"\bno [a-z]+", text) and not cover.unspoken(said, ""):
                turn.text = text  # "keep those raisins out": read as "no raisin", which is what the reply has to account for
            ctx = Ctx(turn, msg, text, planner, heard,
                      agreed=understand.is_yes(said) or understand.is_yes(whole.said_alone(said)) or bool(state.get("pending")) and (loosely.agrees_to(said, before) or intent.agrees(said, before)),
                      asked=asked, place=place, settled=settled, medicine=medicine, hurry=hurry, beyond=bool(beyond))
            if note := " ".join([*map(turn.phrase, beyond), *([turn.phrase(cannot_leave[0], what=cannot_leave[1])] if cannot_leave and cannot_leave[0] else [])]):
                yield {"type": "delta", "text": f"{note}\n\n" if text or turn.cart["items"] else note}
            async for event in graph.astream({"messages": []}, context=ctx, stream_mode="custom",
                                             config={"recursion_limit": 3 * settings.max_tool_rounds + 10}):
                if note and event["type"] == "replace":  # what a model said is taken back, not this
                    event = event | {"text": f"{note}\n\n{event['text']}"}
                yield event
            if late := turn.left_unsaid():  # a reply without an order in it, that passed over something
                turn.reply += f"\n\n{late}"
                yield {"type": "delta", "text": f"\n\n{late}"}
    finally:
        if turn:
            if not turn.asking:  # a yes to whatever this reply was about must not place the order shown before it
                state.pop("pending", None)
            if note:
                turn.reply = f"{note}\n\n{turn.reply}".strip()
            gone = [i for i in before if i["dish_id"] not in {j["dish_id"] for j in turn.cart["items"]}]
            if gone and state.get("last_order") == ordered and turn.cart["restaurant_id"] in (place_before, None, ""):  # taken out, not ordered
                state["taken_out"] = {"restaurant_id": place_before, "items": [{k: i[k] for k in ("dish_id", "quantity", "name")} for i in gone],
                                      "for": [i["dish_id"] for i in turn.cart["items"] if i["dish_id"] not in {j["dish_id"] for j in before}]}
            named = turn.named or turn.offered()
            if turn.seen:
                state["shown"] = named or turn.seen[:6]
            state.pop("told", None)
            if named and not turn.cart["items"] and "offer" not in state and "?" not in turn.reply:
                state["told"] = named[0]["id"]
            if named and "?" in turn.reply and not state.get("pending"):
                state["options"], state["how_many"] = named, msg.quantity
        state["limits"] = limits.saved()
        history += [{"role": "user", "content": said}, {"role": "assistant", "content": turn and turn.reply or "(no reply)"}]
        with CancelScope(shield=True):  # the user closing the page must not lose what was said, or keep the chat locked
            await to_thread.run_sync(_save, cid, user.id, history, state, token)

    u = ctx.usage
    if u.input:
        ratelimit.spend(f"models:{user.id}")
    yield {"type": "done", "engine": ctx.engine, "tool_calls": turn.tools.calls, "ms": round((time.perf_counter() - t0) * 1000),
           "tokens_in": u.input, "tokens_cached": u.cached, "tokens_out": u.output, "models": sorted(u.models), "cost_usd": round(u.cost, 6)}
