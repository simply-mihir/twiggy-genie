"""Rule planner: handles the common requests with no LLM.

It takes over when no key is configured or the provider fails mid-turn, and it is the free, repeatable
baseline for CI and the evals.
"""

import itertools
import re
from collections import Counter
from dataclasses import replace

from ..config import settings
from ..guardrails import dish_allergens
from ..services.catalog import MADE_OF, answers_to, left_out, tokens
from . import loosely, whole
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
    return (set(msg.words) <= answers_to(d["name"], cuisine) and not left_out(d["name"], msg.without, msg.words)
            and (msg.dish_diet != "veg" or d["veg_type"] == "veg")
            and (msg.max_spice is None or d["spice_level"] <= msg.max_spice)
            and (msg.min_spice is None or d["spice_level"] >= msg.min_spice))


_WORTH_IT = 5  # minutes. Nobody changes their dinner to have it two minutes sooner

_COMPARED_ON = {"price": re.compile(r"\b(?:on|by|in|for) (?:the )?(?:price|cost|rate)s?\b|\bprice wise\b"), "eta": re.compile(r"\b(?:on|by|in) (?:the )?(?:time|speed|delivery time)\b"),
                "less": re.compile(r"\b(?:on|by) (?:the )?(?:spice|heat|spiciness)\b")}
_CHANGE = re.compile(r"\b(?:change|switch|swap|replace|exchange|convert|turn|badal\w*)\b (?P<old>.+?) (?:to|for|with|into) (?P<new>.+)")
_IN_PLACE = re.compile(r"(?P<old>.+?) (?:ki|ke) (?:jagah|badle) (?P<new>.+)")


def _wish(m: Message) -> str:
    return " ".join(m.words) or ("something spicy" if m.min_spice else "something mild")


def _limits_beside_the_name(msg: Message) -> bool:
    """Is there a limit in it, other than the "veg" of a Veg Thali?"""
    return msg.has_limits and u.read(re.sub(r"#\S+", " ", whole.mark(normalize(msg.text), []))).has_limits


class RulePlanner:
    """`act` is the host's guarded tool caller. Returns the reply text; the host adds the preview.

    `shown` holds the dishes named in the previous reply if that reply was a question, so that 'haan',
    'the second one' or just a dish name can answer it, whoever asked: the rules or the model.
    """

    def __init__(self, act, state: dict, limits, cart: dict, user, hinglish: bool = False, shown: list[dict] | None = None):
        self.act, self.state, self.limits, self.cart, self.user = act, state, limits, cart, user
        self.hinglish, self.shown = hinglish, shown or []
        self.settled = False  # said why it cannot be: no model has more to add

    def say(self, key: str, **values) -> str:
        return say(key, self.hinglish, **values)

    async def run(self, msg: Message) -> str:
        t = normalize(msg.text)
        items = self.cart["items"]
        if items and (steps := u.edits(msg.text)):
            said = []
            for step in steps:
                said.append(await self.run(u.read(step)))
                self.cart = (await self.act("view_cart", {})).data
            return " ".join(said)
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
                return self.say("track_none") + (f" {self._describe_cart()}" if items else "")
            return self._whereabouts(r.data)
        if kind == "usual":
            return await self._usual(msg)
        if kind == "swap" and not items and u.FASTER.search(t) and not msg.words and (r := await self.act("track_order", {})).ok:
            return self._whereabouts(r.data)  # "it's taking too long"
        if items and (wish := u.bare_wish(msg.text)):
            return await self.recheck(replace(msg, words=[]), veg=True) if wish == "veg" else await self._swap(replace(msg, text=wish, words=[]))
        if items and u.goes_beside(msg.text, msg, names := [i["name"] for i in items]):  # no model chose one
            menu = await self.act("get_menu", {"restaurant_id": self.cart["restaurant_id"], "only_safe": True})
            fits = [d for d in menu.data.get("dishes", []) if u.accompanies(d["name"], names)] if menu.ok else []
            if not fits:
                return self.say("nothing_beside", restaurant=self.cart["restaurant_name"])
            best = max(fits, key=lambda d: (d["rating"], -d["price"]))
            self.state["offer"] = {"dish_id": best["id"], "quantity": 1, "replace_cart": False}
            return f"{self.say('goes_with', what=best['name'], price=best['price'])} {self.say('shall_i_add', what=best['name'])}"
        if items:
            if kind == "order" and any(map(u.is_food_word, msg.words)) and self._line(msg.without, only_named=True):
                kind = "swap"  # "naan nahi, roti chahiye"
            if kind == "keep":
                return await self._keep_only(msg)
            if kind == "swap":
                return await self._swap(msg)
            named = [w for w in [*msg.words, *msg.without] if u.is_food_word(w) and w != "meat"]
            if msg.allergens and kind == "order" and not named or msg.diet and kind in ("order", "remove") and not named:  # "prawns make my throat swell": a word left over changes nothing
                return await self.recheck(msg)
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
        labels = ", ".join(a.replace("_", " ") for a in sorted(dish_allergens(d["name"], d["allergens"]))) or self.say("no_labels")
        return self.say("details", dish=_say_dish(d, h["name"]), spice=d["spice_level"], rating=d["rating"], labels=labels)

    def _whereabouts(self, order: dict) -> str:
        said = self.say("track", restaurant=order["restaurant_name"], status=order["status"].replace("_", " ").lower())
        return said if order["status"] in ("DELIVERED", "CANCELLED") else f"{said} {self.say('quoted', eta=order['eta_minutes'])}"

    async def _about(self, msg: Message, named: list[dict] = ()) -> str | None:
        """How spicy it is, whether it is veg, what its label says: from the menu, about the cart, the dishes they name, or those just named."""
        aspects, asked, food = u.asks_aspects(msg.text, msg)
        if not aspects:
            return None
        lines = [i for i in self.cart["items"] if not food or {t for w in food for t in _tokens(w)} & _tokens(i["name"])]
        if lines:
            ids = {i["dish_id"] for i in lines}
            menu = (await self.act("get_menu", {"restaurant_id": self.cart["restaurant_id"], "only_safe": False})).data
            dishes = [(d, "") for d in menu.get("dishes", []) if d["id"] in ids]
        elif food:
            found = await self.search(replace(msg, words=food, max_spice=None, min_spice=None, dish_diet=None), 1, limit=3)
            dishes = [(h["dishes"][0], h["name"]) for h in found.get("restaurants", [])] if found["match"] == "exact" else []
        else:
            dishes = []
            for n in [n for n in named if n.get("restaurant_id")][:3]:
                menu = (await self.act("get_menu", {"restaurant_id": n["restaurant_id"], "only_safe": False})).data
                dishes += [(d, n["restaurant"]) for d in menu.get("dishes", []) if d["id"] == n["id"]]
        if not dishes:
            return None
        said = []
        for d, place in dishes[:3]:
            about = []
            if "spice" in aspects:
                about.append(self.say("spice_is", spice=d["spice_level"], how=self.say(("heat_none", "heat_mild", "heat_little", "heat_medium", "heat_hot", "heat_very")[d["spice_level"]])))
            if "veg" in aspects:
                about.append(self.say({"veg": "is_veg", "egg": "is_egg"}.get(d["veg_type"], "is_meat")))
            if "jain" in aspects:
                about.append(self.say("is_jain" if d["jain_friendly"] else "not_jain"))
            for a in asked if "labels" in aspects else []:
                about.append(self.say("label_has" if a in d["allergens"] else "in_name" if a in dish_allergens(d["name"], []) else "label_lacks", what=a.replace("_", " ")))
            said.append(f"{d['name']}{f' ({place})' if place else ''}: {', '.join(about)}.")
        text = " ".join(said) + (" " + self.say("labels") if "labels" in aspects else "")
        fit = next(((d, p) for d, p in dishes if d.get("safe_for_user", True) and ("jain" not in aspects or d["jain_friendly"]) and not set(asked) & dish_allergens(d["name"], d["allergens"])), None)
        if lines or not fit:
            return text
        if "spice" in aspects and fit[0]["spice_level"] >= 3 and u._FOR_A_CHILD.search(normalize(msg.text)):  # do not offer what they fear is too hot
            found = await self.search(replace(msg, words=food, max_spice=2, min_spice=None, dish_diet=None, quantity=None), 1, limit=1) if food else {}
            mild = next(((h["dishes"][0], h["name"]) for h in found.get("restaurants") or found.get("alternatives", [])), None)
            text = f"{text} {self.say('may_be_hot')}"
            if not mild or mild[0]["spice_level"] > 2:
                return text
            fit = mild
        self.state["offer"] = {"dish_id": fit[0]["id"], "quantity": msg.quantity or 1, "replace_cart": False}
        return f"{text} {self.say('shall_i_add', what=_say_dish(*fit))}"

    async def bigger(self) -> str | None:
        """"Is there a bigger portion?" The size is in the name, "(Large)", and nowhere else: a higher price is no bigger plate."""
        if len(self.cart["items"]) != 1:
            return None
        line = self.cart["items"][0]
        menu = (await self.act("get_menu", {"restaurant_id": self.cart["restaurant_id"], "only_safe": True})).data
        base = line["name"].split(" (")[0]
        large = next((d for d in menu.get("dishes", []) if d["name"] == f"{base} (Large)" and d["id"] != line["dish_id"]), None)
        if not large or line["name"].endswith("(Large)"):
            return self.say("no_bigger", what=line["name"], restaurant=self.cart["restaurant_name"])
        self.state["offer"] = {"dish_id": large["id"], "quantity": line["quantity"], "replace_cart": True}
        return self.say("bigger", what=large["name"], price=large["price"], old=line["name"])

    async def _compare(self, msg: Message) -> str | None:
        """Which of two is better: by rating, then by price. That is what the menu can tell."""
        sides, picks = u.compared(msg.text, msg), []
        which = u.WHICH_OF_TWO.search(normalize(msg.text))
        by = which.lastgroup if which else next((k for k, rx in _COMPARED_ON.items() if rx.search(normalize(msg.text))), None)
        if by in ("less", "more"):
            msg = replace(msg, min_spice=None, max_spice=None)  # "which is less spicy?" asks, it does not ask for mild
        for words in sides if not self.cart["items"] else []:
            more = [w for s in sides if set(words) < set(s) for w in s if w not in words]  # a Mysore masala dosa is no answer to "masala dosa" here
            found = await self.search(replace(msg, words=words, quantity=None, without=[*msg.without, *more]), 1, limit=2 if len(sides) == 1 else 1, **({"sort": by} if by in ("price", "eta") else {}))
            if found["match"] == "exact":
                picks += [(h["dishes"][0], h["name"]) for h in found.get("restaurants", [])]
        if len(picks) != 2:
            return None
        (a, at), (b, bt) = sorted(picks, key=lambda p: (-p[0]["rating"], p[0]["price"]))
        key = {"less": "spice_level", "more": "spice_level", "price": "price", "eta": "eta_minutes"}.get(by, "rating")
        settled = by and a[key] != b[key]
        if settled:
            (a, at), (b, bt) = sorted(picks, key=lambda p: p[0][key], reverse=by == "more")
        self.state["offer"] = {"dish_id": a["id"], "quantity": msg.quantity or 1, "replace_cart": False}
        facts = "; ".join(self.say("compare_line", what=d["name"], place=p, rating=d["rating"], spice=d["spice_level"], price=d["price"], eta=d["eta_minutes"]) for d, p in ((a, at), (b, bt)))
        if settled:
            return self.say({"less": "compare_mild", "more": "compare_hot", "price": "compare_cheap", "eta": "compare_fast"}[by], what=a["name"], facts=facts)
        if by:  # "which is spicier?", and both are the same
            facts = f"{facts}. {self.say('compare_same')}"
        return self.say("compare" if a["rating"] > b["rating"] else "compare_even", what=a["name"], facts=facts)

    async def facts(self, msg: Message) -> str:
        """What it costs, how long it takes, what a place has. Nothing is added; a yes then takes the first one."""
        if u.complains(msg.text):
            found = await self.search(replace(msg, words=[], quantity=None), 1, limit=3)
            return f"{self.say('sorry_past')} {self._offer(found['restaurants'], 1) if found.get('restaurants') else self.say('ask_dish')}"
        if sort := u.extreme(msg.text):
            food = [w for w in msg.words if u.is_food_word(w)]
            for heat in (5, 4, 3) if sort == "spice_high" else (0, 1, 2, 3, 5) if sort == "spice_low" else (None,):
                wish = replace(msg, words=food, unknown=[], quantity=None, min_spice=heat if sort == "spice_high" else None, max_spice=heat if sort == "spice_low" else None)
                found = await self.search(wish, 1, sort="rating" if heat is not None else sort, limit=1 if sort == "rating_low" else 3)
                if found.get("restaurants") and found["match"] == "exact":
                    break
            if found.get("restaurants") and found["match"] == "exact":
                picks = [(h["dishes"][0], h["name"]) for h in found["restaurants"]]
                what = "; ".join(f"{_say_dish(d, r)}{self.say('rated', rating=d['rating']) if sort == 'rating_low' else self.say('heat', spice=d['spice_level']) if sort.startswith('spice') else ''}" for d, r in picks)
                if sort == "rating_low" or self.cart["items"]:
                    return self.say(sort, what=what)
                self.state["offer"] = {"dish_id": picks[0][0]["id"], "quantity": 1, "replace_cart": False}
                return f"{self.say(sort, what=what)} {self.say('add_first')}"
        if u.asks_last_time(msg.text):
            past = [o for o in (await self.act("get_past_orders", {"limit": 3})).data.get("orders", []) if o.get("items")]
            if not past:
                return self.say("no_past")
            what = "; ".join(f"{', '.join(f'{i['quantity']} × {i['name']}' for i in o['items'])} from {o['restaurant_name']} (₹{o['total']})" for o in past)
            return self.say("past", what=what)
        if said := await self._about(msg) or await self._compare(msg):
            return said
        if u.asks_nutrition(msg.text):
            food = [w for w in msg.words if u.is_food_word(w) and w != "healthy"]
            shown = [i for i in self.cart["items"] if not food or self._line(food, only_named=True) == i]
            if not shown and food:
                found = await self.search(replace(msg, words=food, uncheckable=[]), 1, limit=1)
                shown = [h["dishes"][0] for h in found.get("restaurants", []) if found["match"] == "exact"]
                if shown and not self.cart["items"]:
                    self.state["offer"] = {"dish_id": shown[0]["id"], "quantity": msg.quantity or 1, "replace_cart": False}
            said = " ".join([self.say("no_nutrition"), *(self.say("known", what=d["name"], spice=d["spice_level"]) for d in shown[:3])])
            return f"{said} {self.say('shall_i_add', what=shown[0]['name'])}" if "offer" in self.state else said
        if u.asks_popular(msg.text, msg):
            found = await self.search(replace(msg, words=[]), 1, limit=3)
            picks, key, named = [(h["dishes"][0], h["name"]) for h in found.get("restaurants", [])], "top_rated", {}
            if not picks:
                return self.say("ask_dish")
        elif not msg.restaurant:
            found = await self.search(msg, 1, limit=3)
            if not found.get("restaurants") or found["match"] != "exact":
                return await self._order(msg)  # it can only say why not, and what there is instead
            picks, key, named = [(h["dishes"][0], h["name"]) for h in found["restaurants"]], "prices", {}
        else:
            hits = (await self.act("search_restaurants", {"query": msg.restaurant, "limit": 20})).data
            place = next((h for h in hits.get("restaurants", []) if h["name"].lower() == msg.restaurant), None)
            if not place:
                return self.say("closed" if hits.get("closed_restaurants") else "no_place", restaurant=msg.restaurant.title(), place=msg.restaurant.title(), city=self.user.city)
            menu = (await self.act("get_menu", {"restaurant_id": place["id"], "only_safe": True})).data
            fits = [d for d in menu["dishes"] if wanted(msg, d, place["cuisine"]) and d["price"] <= (self.limits.max_total or d["price"])]
            best = {d["name"].split(" (")[0]: d for d in sorted(fits, key=lambda d: (d["rating"], -d["price"]))}
            picks, key, named = [(d, None) for d in [*best.values()][::-1][:3]], "place_has", {"restaurant": place["name"], "hours": place["open_hours"]}
            if not picks:
                return self.say("no_fit_there", restaurant=place["name"])
        self.state["offer"] = {"dish_id": picks[0][0]["id"], "quantity": msg.quantity or 1, "replace_cart": False}
        return self.say(key, what="; ".join(_say_dish(d, r) for d, r in picks), **named)

    # --- several dishes at once ---

    async def _several(self, dishes: list[Message]) -> str:
        """One order is one restaurant, so look for a place that has everything."""
        places: dict[str, list[str]] = {}
        names, sold, missing = {}, [], []
        for m in dishes:
            found = await self.search(m, m.quantity or 1, limit=20)
            if not found.get("restaurants") or found["match"] != "exact":
                why = f": {found['blocked_examples'][0]}" if found.get("blocked_examples") else ""
                missing.append((_wish(m), why))
                continue
            sold.append((m, found["restaurants"][0]))
            for h in found["restaurants"]:
                names[h["id"]] = h["name"]
                places.setdefault(h["id"], []).append(_wish(m))
        if missing:
            what, why = missing[0]
            if len(sold) != 1 or len(missing) > 1:
                return self.say("several_missing", what=what, city=self.user.city, why=why)
            m, h = sold[0]
            self.state["offer"] = {"dish_id": h["dishes"][0]["id"], "quantity": m.quantity or 1, "replace_cart": False}
            return self.say("several_rest", what=what, city=self.user.city, why=why, rest=f"{m.quantity or 1} × {_say_dish(h['dishes'][0], h['name'])}")
        whole = [p for p, n in places.items() if len(n) == len(dishes)]
        if not whole:
            also = " aur " if self.hinglish else " and "
            most = max(places, key=lambda p: len(places[p]))
            if len(places[most]) > 1:
                rest = [w for m in dishes if (w := _wish(m)) not in places[most]]
                return self.say("several_most", restaurant=names[most], what=also.join(places[most]), rest=also.join(rest))
            return self.say("several_apart", what=also.join(map(_wish, dishes)))
        if self.cart["items"]:
            if self.cart["restaurant_id"] not in whole:
                return self.say("several_other_cart", restaurant=self.cart["restaurant_name"])
            whole = [self.cart["restaurant_id"]]
        first = None
        for place in whole[:4]:  # "keep it below 900": the best rated of each may be too much together, here or everywhere
            menu = (await self.act("get_menu", {"restaurant_id": place, "only_safe": True})).data
            picks, fits = self._together(dishes, menu)
            if any(picks) and not first or fits:
                first = menu, picks
            if fits:
                break
        menu, picks = first or (menu, [])
        added, left = {}, []  # by name: two wishes may end in the same dish
        for m, best in zip(dishes, picks or [None] * len(dishes), strict=True):
            if best and (await self.act("add_to_cart", {"dish_id": best["id"], "quantity": m.quantity or 1})).ok:
                added[best["name"]] = added.get(best["name"], 0) + (m.quantity or 1)
            else:
                left.append(_wish(m))
        if not added:
            return self.say("several_apart", what=(" aur " if self.hinglish else " and ").join(left))
        return self.say("several_part" if left else "several", restaurant=menu["restaurant"]["name"], what=", ".join(f"{n} × {name}" for name, n in added.items()), rest=", ".join(left))

    def _together(self, dishes: list[Message], menu: dict) -> tuple[list[dict | None], bool]:
        """The best rated dish for each wish, within what they may cost together. If nothing is, the cheapest, and False."""
        choices = [sorted((d for d in menu["dishes"] if wanted(m, d, menu["restaurant"]["cuisine"]) and d["eta_minutes"] <= (self.limits.max_eta or 10**6)),
                          key=lambda d: (-d["rating"], d["price"]))[:6] for m in dishes[:4]]
        if len(choices) < len(dishes) or not all(choices):
            choices = [sorted((d for d in menu["dishes"] if wanted(m, d, menu["restaurant"]["cuisine"])), key=lambda d: -d["rating"])[:1] for m in dishes]
            return [c[0] if c else None for c in choices], all(choices) and not self.limits.max_total
        cost = lambda ds: sum(d["price"] * (m.quantity or 1) for m, d in zip(dishes, ds, strict=True))  # noqa: E731
        cap = (self.limits.max_total or 10**9) - (self.cart["total"] if self.cart["items"] else 0)
        sets = list(itertools.product(*choices))
        within = [s for s in sets if cost(s) <= cap]
        return (list(max(within, key=lambda s: (sum(d["rating"] for d in s), -cost(s)))), True) if within else (list(min(sets, key=cost)), False)

    # --- edits ---

    def _describe_cart(self) -> str:
        if not self.cart["items"]:
            return self.say("cart_empty")
        lines = ", ".join(f"{i['quantity']} × {i['name']}" for i in self.cart["items"])
        return self.say("cart", restaurant=self.cart["restaurant_name"], lines=lines, total=self.cart["total"])

    def _line(self, words: list[str], only_named: bool = False) -> dict | None:
        items, said = self.cart["items"], {t for w in words for t in _tokens(w)}
        most = max((len(said & _tokens(i["name"])) for i in items), default=0)  # "the vada pav" is not the pav bhaji
        named = [i for i in items if most and len(said & _tokens(i["name"])) == most]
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
        if n > settings.max_quantity:
            return self.say("too_many", most=settings.max_quantity)
        r = await self.act("update_cart_item", {"dish_id": line["dish_id"], "quantity": n})
        if r.ok and n < 1:  # "one less", of one
            return self.say("removed", what=line["name"]) + ("" if r.data.get("items") else f" {self.say('now_empty')}")
        return self.say("quantity", what=f"{n} × {line['name']}") if r.ok else r.message

    async def _remove(self, msg: Message) -> str:
        foods = [w for w in [*msg.words, *msg.without] if u.is_food_word(w)]
        foods = foods or [w for w in [*msg.words, *msg.without] if u.sounds_like_food(w)]  # "the lassi", which nobody here sells
        if foods and not self._line(foods, only_named=True):  # "remove the egg one" must not take out the only dish there is
            return f"{self.say('not_in_cart', what=' '.join(foods))} {self._describe_cart()}"
        line = self._line([*msg.words, *msg.without])
        if not line:
            return self._which()
        some = msg.quantity or (1 if re.search(r"\b(?:one|1|ek) of (?:the|those|my)\b", normalize(msg.text)) else 0)
        if 0 < some < line["quantity"]:  # "remove one chicken biryani", of the two there are
            await self.act("update_cart_item", {"dish_id": line["dish_id"], "quantity": line["quantity"] - some})
            return self.say("removed", what=f"{some} × {line['name']}")
        r = await self.act("update_cart_item", {"dish_id": line["dish_id"], "quantity": 0})
        done = self.say("removed", what=line["name"])
        return done if r.data.get("items") else f"{done} {self.say('now_empty')}"

    async def _keep_only(self, msg: Message) -> str:
        foods = [w for w in [*msg.words, *msg.without] if u.is_food_word(w)]
        kept = [i for i in self.cart["items"] if {t for w in foods for t in _tokens(w)} & _tokens(i["name"])]
        if not kept:
            return f"{self.say('not_in_cart', what=' '.join(foods))} {self._describe_cart()}" if foods else self._which()
        out = [i for i in self.cart["items"] if i not in kept]
        for i in out:
            await self.act("update_cart_item", {"dish_id": i["dish_id"], "quantity": 0})
        return self.say("removed", what=", ".join(i["name"] for i in out)) if out else self._describe_cart()

    async def recheck(self, msg: Message, veg: bool = False) -> str:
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
        if m := u.forget_for(t) or _CHANGE.search(t) or _IN_PLACE.search(t) or re.search(r"(?P<new>.+) instead of (?P<old>.+)", t):
            before, after = m["old"], m["new"]
        old, new = u.read(before), u.read(after) if after else Message(text="")
        if not after and msg.without:
            old, new = Message(text="", words=msg.without), replace(msg)
            after = msg.text
        if not after and re.search(r"^(?:(?:please|ok|actually|can you)[ ,]+)*(?:swap|change|switch|replace|exchange) (?:for|to|with|into)\b|\bmake (?:it|that|mine|this|them)\b|\b(?:isko|ise|usko|instead|rather|prefer|second thought|changed my mind|jagah)\b", t) and not re.search(r"\binstead of\b", t):
            old, new = Message(text=""), replace(msg)  # "get me fish instead", "I'd rather have fish": only the new one is named
        if not (old.words and new.words) and not any(map(u.is_food_word, msg.words)) and len(self.cart["items"]) == 1 and not (msg.has_limits or u.CHEAPER.search(t) or u.FASTER.search(t) or re.search(r"\b(?:else|different|other|another|aur|alag|new|kuch)\b", t)) and (
                said := re.findall(r"\b(\d+|one|ek|two|teen|three|four|char)\b", t)):  # "2 ki jagah sirf ek hi bhej dena": a number, and no other dish
            return await self._quantity(replace(msg, text="", quantity=u._number(said[-1])))
        line = self._line(old.words)
        menu = await self.act("get_menu", {"restaurant_id": self.cart["restaurant_id"], "only_safe": True}) if line or not old.words else None
        if not line and menu and not new.words and (by := "eta_minutes" if u.FASTER.search(t) else "price" if u.CHEAPER.search(t) else "spice_level" if msg.max_spice is not None else None):
            here = {d["id"]: d for d in menu.data.get("dishes", [])}  # "too long", with several dishes: the one that takes longest
            line = max((i for i in self.cart["items"] if i["dish_id"] in here), key=lambda i: here[i["dish_id"]][by], default=None)
        if not line:
            return self._which()
        base = line["name"].split(" (")[0]
        compared = bool(msg.max_spice or msg.min_spice or u.CHEAPER.search(t) or u.FASTER.search(t))  # the same dish, but milder, is the best answer to "less spicy"
        sooner = u.FASTER.search(t) and not u.CHEAPER.search(t)
        options = [d for d in menu.data.get("dishes", []) if d["id"] != line["dish_id"] and (d["name"].split(" (")[0] != base or compared and d["name"] != line["name"])]
        if not new.words:  # "something else": not what they had, nor what they already turned down
            passed = self.state["passed"] = list(dict.fromkeys([*self.state.get("passed", []), *([] if compared else [base])]))[-20:]
            options = [d for d in options if d["name"].split(" (")[0] not in passed]
            wish = self.state.get("wish", {})  # they asked for something mild, and still want it
            if msg.min_spice is None and msg.max_spice is None:
                options = [d for d in options if (wish.get("min_spice") or 0) <= d["spice_level"] <= (wish.get("max_spice") or 9)]
            new.dish_diet = "veg" if wish.get("veg") else None
        if msg.max_spice is not None:
            options = [d for d in options if d["spice_level"] < line["spice_level"]]
        elif msg.min_spice is not None:
            options = [d for d in options if d["spice_level"] > line["spice_level"]]
        if u.CHEAPER.search(t):
            options = [d for d in options if d["price"] < line["unit_price"]]
        if sooner:
            now = next((d["eta_minutes"] for d in menu.data.get("dishes", []) if d["id"] == line["dish_id"]), self.cart["eta_minutes"] or 0)
            options = [d for d in options if d["eta_minutes"] <= now - _WORTH_IT]
        new.max_spice = new.min_spice = None  # already compared with the old dish, which is what "less" means
        new.without, new.dish_diet = msg.without, new.dish_diet or (None if new.words and old.words else msg.dish_diet)  # "veg manchurian for a chicken bowl"
        options = [d for d in options if wanted(new, d)]
        if cap := self.limits.max_total:
            others = self.cart["total"] - line["line_total"]
            options = [d for d in options if d["price"] * line["quantity"] + others <= cap]
        if not options and len(self.cart["items"]) == 1 and not new.words and u.CHEAPER.search(t):  # nothing cheaper here: the same dish may cost less elsewhere
            said, self.settled = await self.cheaper_place(), True
            if "offer" not in self.state and msg.max_total and (others := await self.top(Message(text=""), 3, least=1, max_price=msg.max_total)):
                self.state["offer"]["replace_cart"] = True  # it is instead of what they found too dear
                return f"{said} {others}"  # what does fit the limit they named
            return said
        if not options and compared and not new.words:
            self.settled = True  # a model has no more to choose from here, and one doubled the dish instead
            if msg.min_spice is not None:
                return self.say("hottest_here", what=line["name"], spice=line["spice_level"])
        if not options and not new.words and u.CHEAPER.search(t):
            return self.say("no_cheaper", old=line["name"], restaurant=self.cart["restaurant_name"])
        if not options:
            if new.words and not _limits_beside_the_name(new) and (else_ := await self._not_here(new, line["quantity"])):
                return else_
            named = {*re.findall(r"#(\S+)", loosely.of_the_name(whole.mark(t, self.cart["items"])))}
            if len(named) == 1 and not (replace(msg, dish_diet=None) if whole.dish_kind([*named][0].replace("_", " ")) == "veg" else msg).has_limits and (else_ := await self._not_here(Message(text=(dish := [*named][0].replace("_", " ")), words=dish.split()), line["quantity"])):
                return else_  # "hakka noodles veg instead": say which dish it is that they do not sell
            self.settled = self.settled or any(w in MADE_OF for w in new.words)  # "something with rice", where there is none: a model once swapped in a fish fry
            return self.say("no_swap", restaurant=self.cart["restaurant_name"])
        was = next((d for d in menu.data.get("dishes", []) if d["id"] == line["dish_id"]), None)

        def far(d: dict) -> bool:  # "something else" than a mild idli is not the hottest curry there is
            return bool(was) and not (new.words or msg.min_spice or msg.max_spice) and (
                abs(d["spice_level"] - was["spice_level"]) > 2 or was["veg_type"] == "veg" and d["veg_type"] == "nonveg")

        def kin(d: dict) -> int:  # paneer that is too hot should become milder paneer, if there is any
            return 0 if not compared or new.words else 0 if d["name"].split(" (")[0] == base else 1 if _tokens(d["name"]) & _tokens(base) - {"masala", "special"} else 2
        best = min(options, key=lambda d: (far(d), kin(d), -d["rating"], abs(d["price"] - line["unit_price"])))
        if msg.max_spice and line["spice_level"] <= 2 and kin(best) == 2 and len(self.cart["items"]) == 1:
            self.state["offer"] = {"dish_id": best["id"], "quantity": line["quantity"], "replace_cart": True}
            return self.say("already_mild", old=line["name"], before=line["spice_level"], new=best["name"], spice=best["spice_level"], price=best["price"])
        # Add first: if that fails, the user still has what they had.
        added = await self.act("add_to_cart", {"dish_id": best["id"], "quantity": line["quantity"]})
        if not added.ok:
            return added.message
        await self.act("update_cart_item", {"dish_id": line["dish_id"], "quantity": 0})
        if sooner:
            return self.say("swapped_sooner", old=line["name"], new=best["name"], eta=best["eta_minutes"], before=now)
        if best["spice_level"] != line["spice_level"] and not (u.CHEAPER.search(t) and best["price"] != line["unit_price"]):
            return self.say("swapped", old=line["name"], new=best["name"], spice=best["spice_level"], before=line["spice_level"])
        return self.say("swapped_price" if best["price"] != line["unit_price"] else "swapped_same", old=line["name"], new=best["name"], price=best["price"], before=line["unit_price"])

    # --- new orders ---

    async def _not_here(self, new: Message, qty: int) -> str | None:
        """The dish they would rather have is sold, only not where this order comes from."""
        if "#" not in whole.mark(normalize(new.text), []):
            return None  # "something with rice" is no dish
        found = await self.search(new, qty, limit=1)
        if found.get("match") != "exact" or not found.get("restaurants"):  # not within their limits, wherever it is sold
            dish = whole.mark(normalize(new.text), []).split("#")[1].split()[0].replace("_", " ")
            menu = await self.act("get_menu", {"restaurant_id": self.cart["restaurant_id"], "only_safe": False})
            if not menu.ok or any(whole.base(d["name"]) == dish for d in menu.data.get("dishes", [])):
                return None
            self.settled = True
            return f"{self.say('not_sold_here', restaurant=self.cart['restaurant_name'], what=dish.title())} {self.say('left_as_is')}"
        self.settled, d = True, found["restaurants"][0]["dishes"][0]
        self.state["offer"] = {"dish_id": d["id"], "quantity": qty, "replace_cart": True}
        here = self.cart["restaurant_name"]
        return f"{self.say('not_sold_here', restaurant=here, what=d['name'].split(' (')[0])} {self.say('other_cart', restaurant=here, what=d['name'])}"

    async def _usual(self, msg: Message) -> str:
        place = msg.restaurant or ""
        usual = (await self.act("get_past_orders", {"restaurant": place})).data.get("usual") or []
        if usual:
            return await self._add({"id": usual[0]["dish_id"], "name": usual[0]["name"]}, msg.quantity or usual[0]["quantity"], self.say("usual", what="{}"))
        if not place:
            return self.say("usual_none")
        name = place.removesuffix("'s").title()
        if not (anywhere := (await self.act("get_past_orders", {})).data.get("usual")):
            return self.say("usual_nowhere", place=name)
        self.state["offer"] = {"dish_id": anywhere[0]["dish_id"], "quantity": msg.quantity or 1, "replace_cart": False}
        return self.say("usual_not_there", place=name, what=anywhere[0]["name"])

    async def again(self, n: int | None = None) -> str | None:
        """"Order it again": the last order as it was, even one called off. What they can no longer have is left out, and named."""
        last = await self.act("track_order", {})
        if not last.ok or not last.data.get("items"):
            return self.say("no_past")
        had, left = [], []
        items = last.data["items"]
        for i in [items[0] | {"quantity": n}] if n and len(items) == 1 else items:
            r = await self.act("add_to_cart", {"dish_id": i["dish_id"], "quantity": i["quantity"]})
            (had if r.ok else left).append(f"{i['quantity']} × {i['name']}")
        if not had:
            return self.say("again_none")
        return self.say("again", restaurant=last.data["restaurant_name"], what=", ".join(had)) + (f" {self.say('again_part', what=', '.join(left))}" if left else "")

    async def nth(self, msg: Message, n: int, by: str, add: bool = True) -> str | None:
        """"The second cheapest thing": counted by price, rating or time, where equals share a place."""
        food = [w for w in msg.words if u.is_food_word(w)]
        look, bound = replace(msg, words=food, unknown=[], quantity=None, text=" ".join(food)), {}
        found = await self.search(look, 1, sort=by, limit=20)
        for _ in range(n if by.startswith("price") else 0):  # a search shows three dishes a place, so step from one price to the next
            if hits := found.get("restaurants"):
                at = hits[0]["dishes"][0]["price"]
                bound = {"min_price": at + 1} if by == "price" else {"max_price": at - 1}
                found = await self.search(look, 1, sort=by, limit=20, **bound)
        n = 0 if bound else n
        if not found.get("restaurants") or found["match"] != "exact":
            return None
        key = {"price": "price", "price_high": "price", "rating": "rating", "eta": "eta_minutes"}[by]
        dishes = [(d, h["name"]) for h in found["restaurants"] for d in h["dishes"]]
        steps = sorted({d[key] for d, _ in dishes}, reverse=by in ("price_high", "rating"))
        if len(steps) <= n:
            return None
        d, place = min(((d, p) for d, p in dishes if d[key] == steps[n]), key=lambda x: (-x[0]["rating"], x[0]["price"]))
        said = self.say("nth", by=self.say("by_price" if key == "price" else f"by_{by}"), what="{}", restaurant=place)
        if add:
            return await self._add(d, msg.quantity or 1, said)
        self.state["offer"] = {"dish_id": d["id"], "quantity": 1, "replace_cart": False}
        return f"{said.format(_say_dish(d))} {self.say('shall_i_add', what=d['name'])}"

    async def halves(self, msg: Message, veg: int, meat: int) -> str | None:
        """"Half veg half non veg": one restaurant, one dish of each kind, and as many as there are people."""
        food = [w for w in msg.words if u.is_food_word(w) and w not in u._MEAT]
        look = replace(msg, words=food, unknown=[], odd=[], quantity=None, dish_diet=None)
        found = await self.search(look, veg + meat, limit=20, exclude_words=[*msg.without, "dessert"])
        for h in found.get("restaurants", [])[:6] if found.get("match") == "exact" else []:
            menu = (await self.act("get_menu", {"restaurant_id": h["id"], "only_safe": True})).data
            fits = sorted((d for d in menu["dishes"] if wanted(look, d, menu["restaurant"]["cuisine"]) and not left_out(d["name"], ["dessert"])
                           and d["price"] * (veg + meat) <= (self.limits.max_total or 10**9)), key=lambda d: (-d["rating"], d["price"]))
            pair = [next((d for kind in kinds for d in fits if d["veg_type"] == kind), None) for kinds in (("veg",), ("nonveg", "egg"))]  # egg is no answer to "veg"
            if all(pair):
                for d, n in zip(pair, (veg, meat), strict=True):
                    if not (r := await self.act("add_to_cart", {"dish_id": d["id"], "quantity": n})).ok:
                        return r.message
                return self.say("halves", restaurant=h["name"], veg=f"{veg} × {pair[0]['name']}", meat=f"{meat} × {pair[1]['name']}")
        return None

    async def split_off(self, n: int, food: str) -> str | None:
        """"Make one of them a vada": one fewer of what there is, once the vada is in."""
        old = self.cart["items"][0]
        if n >= old["quantity"]:
            return None
        kin = f"{food} {normalize(old['name'].split(' (')[0]).split()[-1]}"  # two egg biryanis, "replace one with chicken": a chicken biryani
        menu = (await self.act("get_menu", {"restaurant_id": self.cart["restaurant_id"], "only_safe": True})).data
        food = kin if any(wanted(u.read(kin), d) for d in menu.get("dishes", [])) else food
        said = await self.run(u.read(f"add {n} {food}"))
        now = (await self.act("view_cart", {})).data["items"]
        if len(now) == 2:
            await self.act("update_cart_item", {"dish_id": old["dish_id"], "quantity": old["quantity"] - n})
        return said

    async def trim(self, limit: int) -> str | None:
        """"Reduce so it stays below 1000": the same dishes, fewer of them. None if even one of each is too much."""
        lines = [dict(i) for i in self.cart["items"]]
        cost = lambda: sum(i["unit_price"] * i["quantity"] for i in lines)  # noqa: E731
        if cost() <= limit or sum(i["unit_price"] for i in lines) > limit:
            return None
        while cost() > limit:
            max((i for i in lines if i["quantity"] > 1), key=lambda i: (i["quantity"], i["unit_price"]))["quantity"] -= 1
        for i, old in zip(lines, self.cart["items"], strict=True):
            if i["quantity"] != old["quantity"]:
                await self.act("update_cart_item", {"dish_id": i["dish_id"], "quantity": i["quantity"]})
        return self.say("trimmed", limit=limit, what=", ".join(f"{i['quantity']} × {i['name']}" for i in lines))

    async def split_heat(self, n: int, msg: Message) -> str | None:
        """"Make one of them less spicy": one fewer of what there is, once a milder one is in."""
        old = self.cart["items"][0]
        if n >= old["quantity"]:
            return None
        said = await self.one_more_but(msg, n)
        now = (await self.act("view_cart", {})).data["items"]
        if len(now) == 2:
            await self.act("update_cart_item", {"dish_id": old["dish_id"], "quantity": old["quantity"] - n})
        return said

    async def sooner(self, elsewhere: bool) -> str:
        """"Anything sooner?": the same dish here, then the same dish anywhere, then something like it here, then whatever is quickest.
        What comes from another restaurant is offered, not put in the cart."""
        line = self.cart["items"][0]
        dish, now = line["name"].split(" (")[0], self.cart["eta_minutes"] or 0
        if not elsewhere:
            menu = (await self.act("get_menu", {"restaurant_id": self.cart["restaurant_id"], "only_safe": True})).data
            if any(d["name"].split(" (")[0] == dish and d["eta_minutes"] <= now - _WORTH_IT for d in menu.get("dishes", [])):
                return await self._swap(Message(text="faster"))

        async def quickest(words: list[str], base: str = "", **how) -> tuple[dict, str] | None:
            found = await self.search(Message(text=" ".join(words), words=words), 1, sort="eta", limit=20, max_eta_minutes=now - _WORTH_IT, **how)
            hits = [(d, h["name"]) for h in found.get("restaurants", []) for d in h["dishes"] if not base or d["name"].split(" (")[0] == base] if found.get("match") == "exact" else []
            return min(hits, key=lambda x: (x[0]["eta_minutes"], -x[0]["rating"]), default=None)
        if now <= _WORTH_IT:
            return self.say("quickest_already", old=line["name"], eta=now)
        key, best = "quicker_place", await quickest([*tokens(dish)], dish)
        if not best and not elsewhere:
            said = await self._swap(Message(text="faster"))
            if said != self.say("no_swap", restaurant=self.cart["restaurant_name"]):
                return said
        if not best:
            wish = self.state.get("wish", {})
            sweet = bool(answers_to(dish, "") & {"dessert"})
            key, best = "quicker_other", await quickest(["dessert"] if sweet else [], min_spice=wish.get("min_spice"), max_spice=wish.get("max_spice"),
                                                        veg_only=line.get("veg_type") == "veg" or wish.get("veg") or None, exclude_words=None if sweet else ["dessert"])
        if not best:
            return self.say("quickest_already", old=line["name"], eta=now)
        self.state["offer"] = {"dish_id": best[0]["id"], "quantity": line["quantity"], "replace_cart": True}
        return self.say(key, dish=dish, what=_say_dish(*best), old=line["name"])

    async def heat_of(self, shown: list[dict], more: int) -> str | None:
        """"Make it spicier", of a dish that was only offered: others, hotter than that one."""
        was = (await self.act("get_menu", {"restaurant_id": shown[0]["restaurant_id"], "only_safe": True})).data.get("dishes", []) if shown[0].get("restaurant_id") else []
        level = next((d["spice_level"] for d in was if d["id"] == shown[0]["id"]), None)
        if level is None:
            return None
        look = Message(text="", **({"min_spice": max(level + 1, 3)} if more > 0 else {"max_spice": level - 1}))
        found = await self.top(look, 3, least=1) if 0 <= level + more <= 5 else None
        return found or self.say("hottest_already", how=("zyada teekha" if self.hinglish else "hotter") if more > 0 else ("kam teekha" if self.hinglish else "milder"))

    async def elsewhere(self) -> str:
        """"Not that restaurant": the same dish, from the best rated of the others."""
        line = self.cart["items"][0]
        dish, here = line["name"].split(" (")[0], self.cart["restaurant_id"]
        found = await self.search(Message(text=dish, words=[*tokens(dish)]), 1, sort="rating", limit=20)
        hits = [(d, h["name"]) for h in found.get("restaurants", []) if h["id"] != here for d in h["dishes"] if d["name"].split(" (")[0] == dish] if found.get("match") == "exact" else []
        if not hits:
            return self.say("nowhere_else", dish=dish)
        d, place = max(hits, key=lambda x: (x[0]["rating"], -x[0]["price"]))
        self.state["offer"] = {"dish_id": d["id"], "quantity": line["quantity"], "replace_cart": True}
        return self.say("elsewhere", what=_say_dish(d, place), rating=d["rating"], old=line["name"])

    async def one_here(self, what: str, veg: bool = False) -> str:
        """One dish more from where the cart is, and none of those already in it: "another dessert", "something veg for my friend"."""
        menu = (await self.act("get_menu", {"restaurant_id": self.cart["restaurant_id"], "only_safe": True})).data
        have = {i["name"].split(" (")[0] for i in self.cart["items"]}
        look = Message(text="", words=[what] if what else [], dish_diet="veg" if veg else None)
        fits = [d for d in menu.get("dishes", []) if d["name"].split(" (")[0] not in have and wanted(look, d, menu["restaurant"]["cuisine"]) and (what == "dessert" or not left_out(d["name"], ["dessert"]))]
        if not fits:
            return self.say("no_other", restaurant=self.cart["restaurant_name"], what=what or "veg dish")
        best = max(fits, key=lambda d: (d["rating"], -d["price"]))
        r = await self.act("add_to_cart", {"dish_id": best["id"], "quantity": 1})
        return self.say("added", what=f"1 × {best['name']}") if r.ok else r.message

    async def better_place(self) -> str:
        """"From a better rated place": the same dish, where it is rated higher."""
        line = self.cart["items"][0]
        dish = line["name"].split(" (")[0]
        menu = (await self.act("get_menu", {"restaurant_id": self.cart["restaurant_id"], "only_safe": True})).data
        now = next((d["rating"] for d in menu.get("dishes", []) if d["id"] == line["dish_id"]), 0)
        found = await self.search(Message(text=dish, words=[*tokens(dish)]), 1, sort="rating", limit=20)
        hits = [(d, h["name"]) for h in found.get("restaurants", []) for d in h["dishes"] if d["name"].split(" (")[0] == dish and d["rating"] > now] if found.get("match") == "exact" else []
        if not hits:
            return self.say("best_already", dish=dish, old=line["name"])
        d, place = max(hits, key=lambda x: (x[0]["rating"], -x[0]["price"]))
        self.state["offer"] = {"dish_id": d["id"], "quantity": line["quantity"], "replace_cart": True}
        return self.say("better_place", dish=dish, what=_say_dish(d, place), rating=d["rating"], old=line["name"])

    async def breakfast(self, msg: Message) -> str | None:
        """What people eat in the morning, one of each."""
        picks = []
        for food in ("idli", "dosa", "upma", "paratha", "vada"):
            found = await self.search(replace(msg, words=[food], unknown=[], text=food), 1, limit=1)
            if found.get("match") == "exact" and found.get("restaurants"):
                picks.append((found["restaurants"][0]["dishes"][0], found["restaurants"][0]["name"]))
            if len(picks) == 3:
                break
        if not picks:
            return None
        self.state["offer"] = {"dish_id": picks[0][0]["id"], "quantity": 1, "replace_cart": False}
        return self.say("prices", what="; ".join(_say_dish(d, r) for d, r in picks))

    async def cheaper_place(self) -> str:
        """"Is there a cheaper restaurant for the same?": the same dish, wherever it costs least."""
        line = self.cart["items"][0]
        dish = line["name"].split(" (")[0]
        found = await self.search(Message(text=dish, words=[*tokens(dish)]), 1, sort="price", limit=20, max_price=line["unit_price"] - 1)
        hits = [(d, h["name"]) for h in found.get("restaurants", []) for d in h["dishes"] if d["name"].split(" (")[0] == dish] if found.get("match") == "exact" else []
        if not hits:
            return self.say("cheapest_already", dish=dish, old=line["name"], price=line["unit_price"])
        d, place = min(hits, key=lambda x: (x[0]["price"], -x[0]["rating"]))
        self.state["offer"] = {"dish_id": d["id"], "quantity": line["quantity"], "replace_cart": True}
        return self.say("cheaper_place", dish=dish, what=_say_dish(d, place), old=line["name"])

    async def places(self, rated: float | None = None, best: bool = False, cuisine: str | None = None) -> str | None:
        """"Restaurants near me": the nearest that are open and have something for them. Or the best rated of them."""
        found = (await self.act("search_restaurants", {"sort": "rating" if best else "eta", "limit": 20, "min_rating": rated} | ({"cuisine": cuisine} if cuisine else {}))).data
        near = sorted(found.get("restaurants", []), key=lambda h: (-h["rating"], h["travel_minutes"]) if best else (h["travel_minutes"], -h["rating"]))[:5]
        if not near:
            return None
        self.state["places"] = [h["name"] for h in near]
        return self.say("best_places" if best else "places", what="; ".join(f"{h['name']} ({h['cuisine']}, rated {h['rating']}, {h['travel_minutes']} min away)" for h in near))

    async def size(self, size: str) -> str:
        """"The regular is fine": the same dish under that name, from the same place."""
        line = self.cart["items"][0]
        base = line["name"].split(" (")[0]
        menu = (await self.act("get_menu", {"restaurant_id": self.cart["restaurant_id"], "only_safe": True})).data
        other = next((d for name in (f"{base} ({size})", base if size == "Regular" else None) for d in menu.get("dishes", []) if d["name"] == name), None)
        if not other:
            return self.say("no_size", restaurant=self.cart["restaurant_name"], what=f"{base} ({size})", old=line["name"])
        if other["id"] == line["dish_id"]:
            return self.say("have_size", what=line["name"])
        r = await self.act("add_to_cart", {"dish_id": other["id"], "quantity": line["quantity"]})
        if not r.ok:
            return r.message
        await self.act("update_cart_item", {"dish_id": line["dish_id"], "quantity": 0})
        return self.say("swapped_price", old=line["name"], new=other["name"], price=other["price"], before=line["unit_price"])

    async def smaller(self) -> str | None:
        """"Can I get a smaller portion?" Only "(Large)" and "(Regular)" say anything about size."""
        if len(self.cart["items"]) != 1:
            return None
        line = self.cart["items"][0]
        menu = (await self.act("get_menu", {"restaurant_id": self.cart["restaurant_id"], "only_safe": True})).data
        base = line["name"].split(" (")[0]
        regular = next((d for d in menu.get("dishes", []) if d["name"] in (f"{base} (Regular)", base) and d["id"] != line["dish_id"]), None)
        if not regular or not line["name"].endswith(("(Large)", "(Combo)")):
            return self.say("no_smaller", what=line["name"], restaurant=self.cart["restaurant_name"])
        self.state["offer"] = {"dish_id": regular["id"], "quantity": line["quantity"], "replace_cart": True}
        return self.say("smaller", what=regular["name"], price=regular["price"], old=line["name"])

    async def normal_plate(self, msg: Message) -> str:
        """"Biryani, but a smaller portion": nothing marked as large. The preview says that no menu tells the size."""
        plain = replace(msg, uncheckable=[], without=["large", "combo"])
        found = await self.search(plain, msg.quantity or 1)
        return await self.run(plain if found.get("match") == "exact" and found.get("restaurants") else replace(plain, without=[]))

    async def nearest(self, msg: Message) -> str | None:
        """"The total should be exactly 500": the dish that comes closest without going over."""
        found = await self.search(replace(msg, words=[w for w in msg.words if u.is_food_word(w)], unknown=[]), msg.quantity or 1, sort="price_high", limit=1)
        if not found.get("restaurants") or found["match"] != "exact":
            return None
        h = found["restaurants"][0]
        d, qty = h["dishes"][0], msg.quantity or 1
        if d["price"] * qty == msg.max_total:
            return await self._add(d, qty, self.say("nth", by=self.say("by_price"), what="{}", restaurant=h["name"]))
        return await self._add(d, qty, self.say("nearest", limit=msg.max_total, what="{}", restaurant=h["name"]))

    async def both_ends(self, msg: Message) -> str | None:
        ends = []
        for sort in ("price", "price_high"):
            found = await self.search(replace(msg, words=[w for w in msg.words if u.is_food_word(w)], unknown=[], text=""), 1, sort=sort, limit=1)
            if not found.get("restaurants") or found["match"] != "exact":
                return None
            ends.append((found["restaurants"][0]["dishes"][0], found["restaurants"][0]["name"]))
        self.state["offer"] = {"dish_id": ends[0][0]["id"], "quantity": 1, "replace_cart": False}
        return self.say("both_ends", low=_say_dish(*ends[0]), high=_say_dish(*ends[1]))

    async def after(self, by: str, food: list[str] | None) -> str | None:
        """"And the next cheapest?": what comes after the one dish in the cart, of the kind they asked for."""
        line = self.cart["items"][0]
        if food is None:  # they only named a dish: more of its kind
            food = [normalize(line["name"].split(" (")[0]).split()[-1]]
        at = line["unit_price"]
        found = await self.search(Message(text=" ".join(food), words=food), 1, sort=by, limit=20, **({"min_price": at + 1} if by == "price" else {"max_price": at - 1}))
        if not found.get("restaurants") or found["match"] != "exact":
            return self.say("no_next", old=line["name"])
        h = found["restaurants"][0]
        self.state["offer"] = {"dish_id": h["dishes"][0]["id"], "quantity": line["quantity"], "replace_cart": True}
        return self.say("next_one", what=_say_dish(h["dishes"][0], h["name"]), old=line["name"])

    async def one_more_but(self, msg: Message, n: int = 1) -> str | None:
        """"One more but mild": the same dish if it comes milder, else what is most like it, next to what is there."""
        line = self.cart["items"][0]
        menu = (await self.act("get_menu", {"restaurant_id": self.cart["restaurant_id"], "only_safe": True})).data
        base = line["name"].split(" (")[0]
        fits = [d for d in menu.get("dishes", []) if wanted(Message(text="", max_spice=msg.max_spice, min_spice=msg.min_spice), d) and d["id"] != line["dish_id"]]
        if n < line["quantity"]:  # "one of them less spicy": less than the others
            fits = [d for d in fits if (d["spice_level"] < line["spice_level"] if msg.max_spice is not None else d["spice_level"] > line["spice_level"])]
        if not fits:
            return self.say("no_swap", restaurant=self.cart["restaurant_name"])
        d = min(fits, key=lambda d: (d["name"].split(" (")[0] != base, not _tokens(d["name"]) & _tokens(base), bool(answers_to(d["name"], "") & {"dessert"}), -d["rating"]))
        r = await self.act("add_to_cart", {"dish_id": d["id"], "quantity": n})
        return self.say("one_more", n=n, what=d["name"], spice=d["spice_level"]) if r.ok else r.message

    async def drop_kind(self, kind: str) -> str:
        """"Drop the veg one", of a chicken biryani and a paneer one: the menu knows which that is, its name does not."""
        menu = (await self.act("get_menu", {"restaurant_id": self.cart["restaurant_id"], "only_safe": False})).data
        kinds = {d["id"]: d["veg_type"] for d in menu.get("dishes", [])}
        fits = [i for i in self.cart["items"] if kinds.get(i["dish_id"]) == kind]
        if not fits:
            return f"{self.say('not_in_cart', what=kind.replace('nonveg', 'non-veg') + ' dish')} {self._describe_cart()}"
        if len(fits) > 1:
            return self.say("which_line", what=(" ya " if self.hinglish else " or ").join(i["name"] for i in fits))
        r = await self.act("update_cart_item", {"dish_id": fits[0]["dish_id"], "quantity": 0})
        done = self.say("removed", what=fits[0]["name"])
        return done if r.data.get("items") else f"{done} {self.say('now_empty')}"

    async def for_two(self, diet: str, msg: Message) -> str | None:
        """"Jain food for my mother and butter chicken for me": each their own, from one restaurant."""
        look = replace(msg, diet=None, dish_diet=None, quantity=None)
        found = await self.search(look, 2, limit=20)
        for h in found.get("restaurants", [])[:8] if found.get("match") == "exact" else []:
            menu = (await self.act("get_menu", {"restaurant_id": h["id"], "only_safe": True})).data
            best = sorted((d for d in menu["dishes"] if not left_out(d["name"], ["dessert"])), key=lambda d: (-d["rating"], d["price"]))
            mine = next((d for d in best if wanted(look, d, menu["restaurant"]["cuisine"])), None)
            theirs = next((d for d in best if mine and d["id"] != mine["id"] and d["veg_type"] == "veg" and (diet != "jain" or d["jain_friendly"]) and (diet != "vegan" or not {"dairy", "egg"} & {*d["allergens"]})
                           and d["price"] + mine["price"] <= (self.limits.max_total or 10**9)), None)
            if theirs:
                for d in (theirs, mine):
                    if not (r := await self.act("add_to_cart", {"dish_id": d["id"], "quantity": 1})).ok:
                        return r.message
                return self.say("for_two", restaurant=h["name"], theirs=theirs["name"], diet=diet, mine=mine["name"])
        return self.say("several_apart", what=f"{diet} food{' aur ' if self.hinglish else ' and '}{' '.join(msg.words)}") if found.get("match") == "exact" else None

    async def drop_sweet(self) -> str:
        sweet = [i for i in self.cart["items"] if answers_to(i["name"], "") & {"dessert"}]
        if not sweet:
            return f"{self.say('not_in_cart', what='dessert')} {self._describe_cart()}"
        for i in sweet:
            await self.act("update_cart_item", {"dish_id": i["dish_id"], "quantity": 0})
        done = self.say("removed", what=", ".join(i["name"] for i in sweet))
        return done if len(sweet) < len(self.cart["items"]) else f"{done} {self.say('now_empty')}"

    async def kinds(self, food: str) -> str | None:
        """"What breads do you have?": up to three, or that there are none here. A question puts nothing in the cart."""
        msg = Message(text=food, words=food.split())
        return await self.top(msg, 3, least=1) or (None if (await self.search(msg, 1)).get("match") == "exact" else await self._order(msg))

    async def top(self, msg: Message, n: int, key: str = "prices", least: int = 2, **how) -> str | None:
        """"Top 3 dishes under 250": that many to choose from, one from each place."""
        found = await self.search(replace(msg, words=[w for w in msg.words if u.is_food_word(w) or w in MADE_OF], unknown=[], quantity=None), 1, limit=20, **how)
        hits = found.get("restaurants", []) if found.get("match") == "exact" else []
        named = {}
        for h in hits:
            named.setdefault(h["dishes"][0]["name"].split(" (")[0], (h["dishes"][0], h["name"]))
        picks = [*named.values()][:n]
        if len(picks) < least:
            return None
        self.state["offer"] = {"dish_id": picks[0][0]["id"], "quantity": 1, "replace_cart": False}
        self.listed = "; ".join(_say_dish(d, r) for d, r in picks)
        return self.say(key, what=self.listed)

    async def dish_hours(self, msg: Message) -> str | None:
        """"Is vada pav available after 11 pm?": when the places that sell it are open."""
        found = await self.search(replace(msg, words=[w for w in msg.words if u.is_food_word(w)], odd=[], unknown=[], quantity=None), 1, limit=3)
        if found.get("match") != "exact" or not found.get("restaurants"):
            return None
        return self.say("dish_hours", what="; ".join(self.say("open_from", dish=h["dishes"][0]["name"].split(" (")[0], restaurant=h["name"], hours=h["open_hours"].replace("-", " to ")) for h in found["restaurants"]))

    async def half_price(self) -> str:
        """"What do I get for half the price?", with an order in the cart."""
        total = self.cart["total"]
        said = await self.top(Message(text=""), 3, least=1, max_price=total // 2)
        if not said:
            return self.say("none_half", total=total, half=total // 2)
        self.state["offer"]["replace_cart"] = True
        return self.say("half_price", total=total, half=total // 2, what=self.listed)

    async def hours(self) -> str | None:
        found = (await self.act("search_restaurants", {"limit": 20})).data
        kept = Counter(h["open_hours"] for h in found.get("restaurants", []))
        if not kept:
            return None
        return self.say("hours", city=self.user.city, hours=(" ya " if self.hinglish else " or ").join(h.replace("-", " to ") for h, _ in kept.most_common(3)))

    async def _add(self, dish: dict, qty: int, text: str) -> str:
        if qty > settings.max_quantity:
            return self.say("too_many", most=settings.max_quantity)
        r = await self.act("add_to_cart", {"dish_id": dish["id"], "quantity": qty})
        if r.code == "DIFFERENT_RESTAURANT":
            self.state["offer"] = {"dish_id": dish["id"], "quantity": qty, "replace_cart": True}
            return self.say("other_cart", restaurant=self.cart["restaurant_name"], what=dish["name"])
        return text.format(f"{qty} × {dish['name']}") if r.ok else r.message

    async def search(self, msg: Message, qty: int, **over) -> dict:
        t = normalize(msg.text)
        sort = "price" if u.CHEAPEST.search(t) and not (self.limits.max_total and u.FASTEST.search(t)) else "eta" if u.FASTEST.search(t) else "relevance"
        args = {"query": " ".join(msg.words), "sort": sort, "min_spice": msg.min_spice, "max_spice": msg.max_spice,
                "min_rating" if u.RATED_PLACE.search(t) else "min_dish_rating": msg.min_rating, "exclude_words": msg.without or None, "veg_only": msg.dish_diet == "veg" or None}
        if self.limits.max_total:
            args["max_price"] = self.limits.max_total // qty
        if msg.not_from:  # a search cannot leave a place out, so ask for a few more
            args["limit"] = min(over.pop("limit", 5) + 6, 20)
        meal = (msg.meal or qty > 2) and not (msg.words or sort == "price")  # a party of twelve is not fed on sweets either
        if meal:  # nobody means a gulab jamun by "dinner"
            args["exclude_words"] = [*msg.without, "dessert"]
        found = (await self.act("search_restaurants", args | over)).data
        if msg.not_from:
            for key in ("restaurants", "alternatives"):
                found[key] = [h for h in found.get(key, []) if not h["name"].lower().startswith(msg.not_from)]
        if sort == "price" and u.FASTEST.search(t) and (hits := found.get("restaurants")):  # "cheap thali jaldi": of those about as cheap, the quickest
            low = min(d["price"] for h in hits for d in h["dishes"])
            key = lambda d: (d["price"] > low * 1.1, d["eta_minutes"] if d["price"] <= low * 1.1 else d["price"])  # noqa: E731
            for h in hits:
                h["dishes"].sort(key=key)
            hits.sort(key=lambda h: key(h["dishes"][0]))
        return found

    def _offer(self, hits: list[dict], qty: int) -> str:
        """List up to three alternatives and remember the first, so 'yes' can pick it."""
        picks = [(h["dishes"][0], h["name"]) for h in hits[:3]]
        self.state["offer"] = {"dish_id": picks[0][0]["id"], "quantity": qty, "replace_cart": False}
        cost = self.say("cost", n=qty, total=picks[0][0]["price"] * qty) if qty > 1 else ""
        return self.say("offer", what="; ".join(_say_dish(d, r) for d, r in picks), cost=cost)

    async def _order(self, msg: Message) -> str:
        qty = msg.quantity or 1
        if msg.words and not any(map(u.sounds_like_food, msg.words)) and u.DELEGATES.search(normalize(msg.text)):
            msg = replace(msg, words=[], unknown=[])  # "surprise me with something I wouldn't normally eat"
        if msg.restaurant:
            return await self._from_restaurant(msg, qty)
        if self.cart["items"] and u.ADD.search(normalize(msg.text)) and (msg.words or msg.dish_diet):
            menu = await self.act("get_menu", {"restaurant_id": self.cart["restaurant_id"], "only_safe": True})
            fits = [d for d in menu.data.get("dishes", []) if wanted(msg, d)]
            if fits:
                return await self._add(max(fits, key=lambda d: d["rating"]), qty, self.say("added", what="{}"))

        found = await self.search(msg, qty)
        wish = u.as_said(msg.words, msg.text) + (" food" if msg.words == ["healthy"] else "")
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

        if msg.min_spice and not (found.get("blocked_for_user") and found["match"] == "exact") and "#" in (at := whole.mark(normalize(msg.text), [])):
            return f"{self.say('no_hotter', what=at.split('#')[1].split()[0].replace('_', ' ').strip('.,!?').title())} {await self._order(replace(msg, min_spice=None))}"  # they named the dish, and like it hot
        if found.get("blocked_for_user") and found["match"] == "exact":
            why = self.say("blocked", why=found["blocked_examples"][0])
        elif wish:
            limited = self.limits.max_total or self.limits.max_eta or msg.min_spice or msg.max_spice or msg.min_rating
            why = self.say("not_within" if limited else "not_found", what=("veg " if msg.dish_diet else "") + wish + (self.say("without", what=" / ".join(msg.without)) if msg.without and msg.words else ""), city=self.user.city)
        else:
            why = self.say("nothing_fits", city=self.user.city)
        if wish and self.cart["items"] and not found.get("blocked_for_user") and found["match"] != "exact":
            return why  # they have an order. A dish of another place would mean starting over
        close = found.get("restaurants") or found.get("alternatives")
        if self.limits.max_eta and msg.words and not close and (quick := await self._quickest(msg, qty)):
            return quick
        if self.limits.max_total and msg.words and not close and (cheapest := await self._least(msg, qty)):
            return cheapest
        return f"{why} {self._offer(close, qty) if close else self.say('loosen')}"

    async def _quickest(self, msg: Message, qty: int) -> str | None:
        """Nothing is that fast. Better to say how long the quickest takes than only that there is none."""
        limit, self.limits.max_eta = self.limits.max_eta, None
        found = await self.search(msg, qty, sort="eta", limit=1)
        self.limits.max_eta = limit
        if not found.get("restaurants") or found["match"] != "exact":
            return None
        h = found["restaurants"][0]
        self.state["offer"] = {"dish_id": h["dishes"][0]["id"], "quantity": qty, "replace_cart": False, "lifts": "max_eta"}
        self.settled = True
        return self.say("not_so_fast", what=" ".join(msg.words), limit=limit, dish=_say_dish(h["dishes"][0], h["name"]))

    async def _least(self, msg: Message, qty: int) -> str | None:
        """"5 vada pav for 500", when the cheapest five cost more: what they do cost. The limit is theirs to raise, so nothing is offered."""
        limit, self.limits.max_total = self.limits.max_total, None
        found = await self.search(msg, qty, sort="price", limit=1)
        self.limits.max_total = limit
        if not found.get("restaurants") or found["match"] != "exact":
            return None
        h = found["restaurants"][0]
        d = h["dishes"][0]
        self.settled = True
        return self.say("not_that_cheap", n=qty, what=" ".join(msg.words), limit=limit, dish=_say_dish(d, h["name"]), total=d["price"] * qty)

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
