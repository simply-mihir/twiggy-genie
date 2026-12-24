"""Rule planner: handles the common requests with no LLM.

It takes over when no key is configured or the provider fails mid-turn, and it is the free, repeatable
baseline for CI and the evals.
"""

import re
from dataclasses import replace

from ..services.catalog import tokens
from . import understand as u
from .normalize import normalize
from .phrases import say
from .understand import Message


def _tokens(name: str) -> set[str]:
    return set(tokens(name))


def _say_dish(d: dict, r: str | None = None) -> str:
    where = f" from {r}" if r else ""
    return f"{d['name']}{where} (₹{d['price']}, {d['eta_minutes']} min)"


NO_DISH = {"name": "", "veg_type": "nonveg", "spice_level": 0}  # matches nothing that was asked for by name


def wanted(msg: Message, d: dict, cuisine: str = "") -> bool:
    """Whether a menu dish is what this message describes. Safety is the server's business, not decided here."""
    name = _tokens(d["name"])
    return (set(msg.words) <= name | _tokens(cuisine) and not any(_tokens(w) <= name for w in msg.without)
            and (msg.dish_diet != "veg" or d["veg_type"] == "veg")
            and (msg.max_spice is None or d["spice_level"] <= msg.max_spice)
            and (msg.min_spice is None or d["spice_level"] >= msg.min_spice))


_CHANGE = re.compile(r"\b(?:change|switch|swap|replace|exchange|convert|turn|badal\w*)\b (?P<old>.+?) (?:to|for|with|into) (?P<new>.+)")
_IN_PLACE = re.compile(r"(?P<old>.+?) (?:ki|ke) (?:jagah|badle) (?P<new>.+)")


class RulePlanner:
    """`act` is the host's guarded tool caller. Returns the reply text; the host adds the preview.

    `shown` holds the dishes named in the previous reply if that reply was a question, so that 'haan',
    'the second one' or just a dish name can answer it, whoever asked: the rules or the model.
    """

    def __init__(self, act, state: dict, limits, cart: dict, user, hinglish: bool = False, shown: list[dict] | None = None):
        self.act, self.state, self.limits, self.cart, self.user = act, state, limits, cart, user
        self.hinglish, self.shown = hinglish, shown or []

    def say(self, key: str, **values) -> str:
        return say(key, self.hinglish, **values)

    async def run(self, msg: Message) -> str:
        t = normalize(msg.text)
        items = self.cart["items"]
        if answer := await self._answers_our_question(msg):
            return answer
        if u.GREETING.match(t) or u.SECOND_PERSON_QUESTION.search(t) and not msg.words:
            return self.say("hello")
        kind = u.kind(msg.text, msg)
        if kind == "view":
            return self._describe_cart()
        if kind == "track":
            r = await self.act("track_order", {})
            if not r.ok:
                return self.say("track_none")
            return self.say("track", restaurant=r.data["restaurant_name"], status=r.data["status"].replace("_", " ").lower())
        if kind == "usual":
            return await self._usual(msg)
        if kind == "swap" and not items and u.FASTER.search(t) and not msg.words and (r := await self.act("track_order", {})).ok:
            return self.say("track", restaurant=r.data["restaurant_name"], status=r.data["status"].replace("_", " ").lower())  # "it's taking too long"
        if items and (wish := u.bare_wish(msg.text)):
            return await self._recheck(replace(msg, words=[]), veg=True) if wish == "veg" else await self._swap(replace(msg, text=wish, words=[]))
        if items:
            if kind == "order" and any(map(u.is_food_word, msg.words)) and self._line(msg.without, only_named=True):
                kind = "swap"  # "naan nahi, roti chahiye"
            if kind == "swap":
                return await self._swap(msg)
            if kind == "order" and (msg.allergens or msg.diet) and not msg.words:
                return await self._recheck(msg)
            if kind == "remove" and (u.REMOVE.search(t) or self._line(msg.without, only_named=True)):
                return await self._remove(msg)
            if kind == "quantity" and (not any(map(u.is_food_word, msg.words)) or self._line(msg.words, only_named=True)):
                return await self._quantity(msg)  # "two more naan" with no naan in the cart is a new dish, below
        if u.QUESTION.search(t) and msg.words:
            return await self._answer(msg)
        dishes = u.split_dishes(msg)
        if len(dishes) > 1 and not msg.restaurant:
            return await self._several(dishes)
        if self.shown and not (msg.words or msg.has_limits or msg.restaurant or u.DELEGATES.search(t)):
            if u.CHEAPEST.search(t) or u.CHEAPER.search(t):  # "the cheap one": of these
                least = min(self.shown, key=lambda d: d["price"])
                return await self._add(least, msg.quantity or 1, self.say("picked_from", what="{}", restaurant=least["restaurant"]))
            if not (u.FASTEST.search(t) or u.FASTER.search(t)):
                return self._which_shown()
        return await self._order(msg)

    def _which_shown(self) -> str:
        return self.say("ask_which", what="; ".join(f"{d['name']} from {d['restaurant']} (₹{d['price']})" for d in self.shown[:3]))

    async def _answers_our_question(self, msg: Message) -> str | None:
        n, chosen = u.picked(msg.text), None
        if n is not None and self.shown:
            chosen = self.shown[n] if n < len(self.shown) else None
        elif u.is_yes(msg.text) and len(self.shown) == 1:
            chosen = self.shown[0]
        elif msg.words and not (msg.has_limits or msg.restaurant):
            named = [d for d in self.shown if set(msg.words) <= _tokens(f"{d['name']} {d['restaurant']}")]
            chosen = named[0] if len(named) == 1 else None
        if chosen:
            return await self._add(chosen, msg.quantity or 1, self.say("picked_from", what="{}", restaurant=chosen["restaurant"]))
        if n is not None or u.is_yes(msg.text):  # an answer, but not to anything we can point at
            return self._which_shown() if self.shown else self.say("ask_dish")
        return None

    # --- questions ---

    async def _answer(self, msg: Message) -> str:
        msg.words = [w for w in msg.words if u.is_food_word(w)]
        found = await self.search(msg, 1)
        if not found.get("restaurants") or found["match"] != "exact":
            why = f" ({found['blocked_examples'][0]})" if found.get("blocked_examples") else ""
            return self.say("not_orderable", why=why)
        h = found["restaurants"][0]
        d = h["dishes"][0]
        self.state["offer"] = {"dish_id": d["id"], "quantity": 1, "replace_cart": False}
        labels = ", ".join(a.replace("_", " ") for a in d["allergens"]) or self.say("no_labels")
        return self.say("details", dish=_say_dish(d, h["name"]), spice=d["spice_level"], rating=d["rating"], labels=labels)

    # --- several dishes at once ---

    async def _several(self, dishes: list[Message]) -> str:
        """One order is one restaurant, so look for a place that has everything."""
        places: dict[str, int] = {}
        for m in dishes:
            found = await self.search(m, m.quantity or 1, limit=20)
            if not found.get("restaurants") or found["match"] != "exact":
                why = f": {found['blocked_examples'][0]}" if found.get("blocked_examples") else ""
                return self.say("several_missing", what=" ".join(m.words), city=self.user.city, why=why)
            for h in found["restaurants"]:
                places[h["id"]] = places.get(h["id"], 0) + 1
        place = next((p for p, n in places.items() if n == len(dishes)), None)
        if not place:
            return self.say("several_apart", what=(" aur " if self.hinglish else " and ").join(" ".join(m.words) for m in dishes))
        if self.cart["items"] and self.cart["restaurant_id"] != place:
            return self.say("several_other_cart", restaurant=self.cart["restaurant_name"])
        menu = (await self.act("get_menu", {"restaurant_id": place, "only_safe": True})).data
        added = []
        for m in dishes:
            best = max((d for d in menu["dishes"] if wanted(m, d, menu["restaurant"]["cuisine"])), key=lambda d: d["rating"], default=None)
            if best and (await self.act("add_to_cart", {"dish_id": best["id"], "quantity": m.quantity or 1})).ok:
                added.append(f"{m.quantity or 1} × {best['name']}")
        return self.say("several", restaurant=menu["restaurant"]["name"], what=", ".join(added))

    # --- edits ---

    def _describe_cart(self) -> str:
        if not self.cart["items"]:
            return self.say("cart_empty")
        lines = ", ".join(f"{i['quantity']} × {i['name']}" for i in self.cart["items"])
        return self.say("cart", restaurant=self.cart["restaurant_name"], lines=lines, total=self.cart["total"])

    def _line(self, words: list[str], only_named: bool = False) -> dict | None:
        items = self.cart["items"]
        named = [i for i in items if {t for w in words for t in _tokens(w)} & _tokens(i["name"])]
        if only_named:
            return named[0] if named else None
        return named[0] if len(named) == 1 else items[0] if len(items) == 1 else None

    def _which(self) -> str:
        return self.say("which_line", what=(" ya " if self.hinglish else " or ").join(i["name"] for i in self.cart["items"]))

    async def _quantity(self, msg: Message) -> str:
        line = self._line(msg.words)
        if not line:
            return self._which()
        t, now = normalize(msg.text), line["quantity"]
        n = now * 2 if u.DOUBLE.search(t) else now + more if (more := u.how_many_more(t)) else msg.quantity or now
        r = await self.act("update_cart_item", {"dish_id": line["dish_id"], "quantity": n})
        return self.say("quantity", what=f"{n} × {line['name']}") if r.ok else r.message

    async def _remove(self, msg: Message) -> str:
        foods = [w for w in [*msg.words, *msg.without] if u.is_food_word(w)]
        if foods and not self._line(foods, only_named=True):  # "remove the egg one" must not take out the only dish there is
            return f"{self.say('not_in_cart', what=' '.join(foods))} {self._describe_cart()}"
        line = self._line([*msg.words, *msg.without])
        if not line:
            return self._which()
        r = await self.act("update_cart_item", {"dish_id": line["dish_id"], "quantity": 0})
        done = self.say("removed", what=line["name"])
        return done if r.data.get("items") else f"{done} {self.say('now_empty')}"

    async def _recheck(self, msg: Message, veg: bool = False) -> str:
        """"Yes, but no nuts" with food in the cart is about that food, not a wish for one more dish."""
        lines = list(self.cart["items"])
        menu = await self.act("get_menu", {"restaurant_id": self.cart["restaurant_id"], "only_safe": True} | ({"diet": "veg"} if veg else {}))
        if not menu.ok:
            return menu.message
        safe = {d["id"] for d in menu.data["dishes"]}
        clash = [i for i in lines if i["dish_id"] not in safe]
        for i in clash or lines[:1]:  # with nothing to take out, the same quantity again: the host shows the order afresh
            await self.act("update_cart_item", {"dish_id": i["dish_id"], "quantity": 0 if clash else i["quantity"]})
        if not clash:
            return self.say("still_fits")
        gone = self.say("took_out", what=", ".join(i["name"] for i in clash))
        if len(lines) > 1:
            return gone
        wish = self.state.get("wish", {})
        return f"{gone} " + await self._order(replace(
            msg, text="", words=wish.get("words", []), quantity=lines[0]["quantity"], min_spice=wish.get("min_spice"),
            max_spice=wish.get("max_spice"), dish_diet="veg" if veg or wish.get("veg") else None))

    async def _swap(self, msg: Message) -> str:
        t = normalize(msg.text)
        # "swap the paneer for chicken": words before the pivot name the old dish, after it the new one.
        before, after = t, ""
        if m := _CHANGE.search(t) or _IN_PLACE.search(t) or re.search(r"(?P<new>.+) instead of (?P<old>.+)", t):
            before, after = m["old"], m["new"]
        old, new = u.read(before), u.read(after) if after else Message(text="")
        if not after and msg.without:
            old, new = Message(text="", words=msg.without), replace(msg)
            after = msg.text
        if not after and re.search(r"\bmake (?:it|that|mine|this|them)\b|\b(?:isko|ise|usko|instead|rather|prefer|second thought|changed my mind|jagah)\b", t) and not re.search(r"\binstead of\b", t):
            old, new = Message(text=""), replace(msg)  # "get me fish instead", "I'd rather have fish": only the new one is named
        line = self._line(old.words)
        if not line:
            return self._which()
        menu = await self.act("get_menu", {"restaurant_id": self.cart["restaurant_id"], "only_safe": True})
        options = [d for d in menu.data.get("dishes", []) if d["name"].split(" (")[0] != line["name"].split(" (")[0]]
        if not new.words:  # "something else": not what they had, nor what they already turned down
            passed = self.state["passed"] = list(dict.fromkeys([*self.state.get("passed", []), line["name"].split(" (")[0]]))[-20:]
            options = [d for d in options if d["name"].split(" (")[0] not in passed]
            wish = self.state.get("wish", {})  # they asked for something mild, and still want it
            if msg.min_spice is None and msg.max_spice is None:
                options = [d for d in options if (wish.get("min_spice") or 0) <= d["spice_level"] <= (wish.get("max_spice") or 9)]
            new.dish_diet = "veg" if wish.get("veg") else None
        if msg.max_spice is not None:
            options = [d for d in options if d["spice_level"] < line["spice_level"]]
        elif msg.min_spice is not None:
            options = [d for d in options if d["spice_level"] > line["spice_level"]]
        if cheaper := bool(u.CHEAPER.search(t)):
            options = [d for d in options if d["price"] < line["unit_price"]]
        if u.FASTER.search(t) and not cheaper:
            now = next((d["eta_minutes"] for d in menu.data.get("dishes", []) if d["id"] == line["dish_id"]), self.cart["eta_minutes"] or 0)
            options = [d for d in options if d["eta_minutes"] < now]
        new.max_spice = new.min_spice = None  # already compared with the old dish, which is what "less" means
        new.without, new.dish_diet = msg.without, new.dish_diet or msg.dish_diet
        options = [d for d in options if wanted(new, d)]
        if cap := self.limits.max_total:
            others = self.cart["total"] - line["line_total"]
            options = [d for d in options if d["price"] * line["quantity"] + others <= cap]
        if not options:
            return self.say("no_swap", restaurant=self.cart["restaurant_name"])
        best = min(options, key=lambda d: (-d["rating"], abs(d["price"] - line["unit_price"])))
        # Add first: if that fails, the user still has what they had.
        added = await self.act("add_to_cart", {"dish_id": best["id"], "quantity": line["quantity"]})
        if not added.ok:
            return added.message
        await self.act("update_cart_item", {"dish_id": line["dish_id"], "quantity": 0})
        return self.say("swapped", old=line["name"], new=best["name"], spice=best["spice_level"], before=line["spice_level"])

    # --- new orders ---

    async def _usual(self, msg: Message) -> str:
        place = msg.restaurant or ""
        usual = (await self.act("get_past_orders", {"restaurant": place})).data.get("usual") or []
        if usual:
            return await self._add({"id": usual[0]["dish_id"], "name": usual[0]["name"]}, msg.quantity or 1, self.say("usual", what="{}"))
        if not place:
            return self.say("usual_none")
        name = place.removesuffix("'s").title()
        if not (anywhere := (await self.act("get_past_orders", {})).data.get("usual")):
            return self.say("usual_nowhere", place=name)
        self.state["offer"] = {"dish_id": anywhere[0]["dish_id"], "quantity": msg.quantity or 1, "replace_cart": False}
        return self.say("usual_not_there", place=name, what=anywhere[0]["name"])

    async def _add(self, dish: dict, qty: int, text: str) -> str:
        r = await self.act("add_to_cart", {"dish_id": dish["id"], "quantity": qty})
        if r.code == "DIFFERENT_RESTAURANT":
            self.state["offer"] = {"dish_id": dish["id"], "quantity": qty, "replace_cart": True}
            return self.say("other_cart", restaurant=self.cart["restaurant_name"], what=dish["name"])
        return text.format(f"{qty} × {dish['name']}") if r.ok else r.message

    async def search(self, msg: Message, qty: int, **over) -> dict:
        t = normalize(msg.text)
        sort = "price" if u.CHEAPEST.search(t) else "eta" if u.FASTEST.search(t) else "relevance"
        args = {"query": " ".join(msg.words), "sort": sort, "min_spice": msg.min_spice, "max_spice": msg.max_spice,
                "min_rating": msg.min_rating, "exclude_words": msg.without or None, "veg_only": msg.dish_diet == "veg" or None}
        if self.limits.max_total:
            args["max_price"] = self.limits.max_total // qty
        return (await self.act("search_restaurants", args | over)).data

    def _offer(self, hits: list[dict], qty: int) -> str:
        """List up to three alternatives and remember the first, so 'yes' can pick it."""
        picks = [(h["dishes"][0], h["name"]) for h in hits[:3]]
        self.state["offer"] = {"dish_id": picks[0][0]["id"], "quantity": qty, "replace_cart": False}
        cost = self.say("cost", n=qty, total=picks[0][0]["price"] * qty) if qty > 1 else ""
        return self.say("offer", what="; ".join(_say_dish(d, r) for d, r in picks), cost=cost)

    async def _order(self, msg: Message) -> str:
        qty = msg.quantity or 1
        if msg.restaurant:
            return await self._from_restaurant(msg, qty)
        if self.cart["items"] and u.ADD.search(normalize(msg.text)) and msg.words:
            menu = await self.act("get_menu", {"restaurant_id": self.cart["restaurant_id"], "only_safe": True})
            fits = [d for d in menu.data.get("dishes", []) if wanted(msg, d)]
            if fits:
                return await self._add(max(fits, key=lambda d: d["rating"]), qty, self.say("added", what="{}"))

        found = await self.search(msg, qty)
        wish = " ".join(msg.words)
        if msg.unknown and found["match"] != "exact":
            # Words we cannot place. Go by the rest of the message, and say so.
            rest = replace(msg, words=[w for w in msg.words if w not in msg.unknown], unknown=[])
            if rest.words or rest.has_limits:
                return f"{self.say('unplaced', what=' '.join(msg.unknown))} {await self._order(rest)}"
        if found.get("restaurants") and found["match"] == "exact":
            top = found["restaurants"][0]
            d = top["dishes"][0]
            return await self._add(d, qty, self.say("picked", what="{}", restaurant=top["name"], rating=d["rating"],
                                                    spice=d["spice_level"], eta=d["eta_minutes"]))

        if found.get("blocked_for_user") and found["match"] == "exact":
            why = self.say("blocked", why=found["blocked_examples"][0])
        elif wish:
            limited = self.limits.max_total or self.limits.max_eta or msg.min_spice or msg.max_spice or msg.min_rating
            why = self.say("not_within" if limited else "not_found", what=("veg " if msg.dish_diet else "") + wish, city=self.user.city)
        else:
            why = self.say("nothing_fits", city=self.user.city)
        close = found.get("restaurants") or found.get("alternatives")
        return f"{why} {self._offer(close, qty) if close else self.say('loosen')}"

    async def _from_restaurant(self, msg: Message, qty: int) -> str:
        name, city = msg.restaurant, self.user.city
        want = _tokens(name)
        found = (await self.act("search_restaurants", {"query": name, "limit": 20})).data
        hits = found.get("restaurants", [])
        exact = [h for h in hits if want <= _tokens(h["name"])]
        if found.get("closed_restaurants") and not exact:
            return self.say("closed", restaurant=found["closed_restaurants"][0])
        if not exact:
            if not hits:
                return self.say("no_place", place=name.title(), city=city)
            numbers = {w for w in want if w.isdigit()}
            near = max(hits, key=lambda h: (bool(numbers & _tokens(h["name"])), len(want & _tokens(h["name"]))))
            d = near["dishes"][0]
            self.state["offer"] = {"dish_id": d["id"], "quantity": qty, "replace_cart": False}
            return self.say("near_place", place=name.title(), city=city, near=near["name"], cuisine=near["cuisine"], what=_say_dish(d))
        menu = (await self.act("get_menu", {"restaurant_id": exact[0]["id"], "only_safe": True})).data
        fits = [d for d in menu["dishes"] if wanted(msg, d, exact[0]["cuisine"])]
        if cap := self.limits.max_total:
            fits = [d for d in fits if d["price"] * qty <= cap]
        if not fits:
            return self.say("no_fit_there", restaurant=exact[0]["name"])
        return await self._add(max(fits, key=lambda d: d["rating"]), qty, self.say("picked_from", what="{}", restaurant=exact[0]["name"]))
