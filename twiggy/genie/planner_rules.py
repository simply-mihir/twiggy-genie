"""Rule planner: handles the common requests with no LLM.

It takes over when no key is configured or the provider fails mid-turn, and it is the free, repeatable
baseline for CI and the evals.
"""

from . import understand as u
from .understand import Message


def _tokens(name: str) -> set[str]:
    from ..services.catalog import tokens

    return set(tokens(name))


def _say_dish(d: dict, r: str | None = None) -> str:
    where = f" from {r}" if r else ""
    return f"{d['name']}{where} (₹{d['price']}, {d['eta_minutes']} min)"


class RulePlanner:
    """`act` is the host's guarded tool caller. Returns the reply text; the host adds the preview."""

    def __init__(self, act, state: dict, limits, cart: dict, user):
        self.act, self.state, self.limits, self.cart, self.user = act, state, limits, cart, user

    async def run(self, msg: Message) -> str:
        t = msg.text.lower()
        items = self.cart["items"]
        if u.GREETING.match(t.strip()) or u.SECOND_PERSON_QUESTION.search(t):
            return "Hi, I'm Genie. Tell me a dish, a cuisine, a budget or a delivery time and I'll find it."
        if u.VIEW.search(t):
            return self._describe_cart()
        if u.TRACK.search(t):
            r = await self.act("track_order", {})
            if not r.ok:
                return "You have no orders to track yet."
            return f"Your order from {r.data['restaurant_name']} is {r.data['status'].replace('_', ' ').lower()}."
        if u.USUAL.search(t):
            return await self._usual(msg)
        if items:
            if u.SWAP.search(t) or u.CHEAPER.search(t) or (u.re.search(r"\b(spicier|less spicy|milder)\b", t) and not msg.words):
                return await self._swap(msg)
            if u.REMOVE.search(t):
                return await self._remove(msg)
            if u.EDIT_QTY.search(t):
                return await self._quantity(msg)
        if u.QUESTION.search(t.strip()) and msg.words:
            return await self._answer(msg)
        dishes = u.split_dishes(msg)
        if len(dishes) > 1 and not msg.restaurant:
            return await self._several(dishes)
        return await self._order(msg)

    # --- questions ---

    async def _answer(self, msg: Message) -> str:
        found = await self._search(Message(text=msg.text, words=[w for w in msg.words if u.is_food_word(w)]), 1)
        if not found.get("restaurants") or found["match"] != "exact":
            why = f" ({found['blocked_examples'][0]})" if found.get("blocked_examples") else ""
            return f"I don't see one you can order right now{why}. Shall I look for something else?"
        h = found["restaurants"][0]
        d = h["dishes"][0]
        self.state["offer"] = {"dish_id": d["id"], "quantity": 1, "replace_cart": False}
        labels = ", ".join(a.replace("_", " ") for a in d["allergens"]) or "no labelled allergens"
        return (f"{_say_dish(d, h['name'])}: spice {d['spice_level']}/5, rated {d['rating']}, {labels}. "
                "Shall I add it?")

    # --- several dishes at once ---

    async def _several(self, dishes: list[tuple[list[str], int]]) -> str:
        """One order is one restaurant, so look for a place that has everything."""
        places: dict[str, int] = {}
        for words, _ in dishes:
            found = (await self.act("search_restaurants", {"query": " ".join(words), "limit": 20})).data
            if not found.get("restaurants") or found["match"] != "exact":
                why = f": {found['blocked_examples'][0]}" if found.get("blocked_examples") else ""
                return f"I can't get you {' '.join(words)} in {self.user.city} right now{why}. Shall I leave it out? Tell me what to order."
            for h in found["restaurants"]:
                places[h["id"]] = places.get(h["id"], 0) + 1
        place = next((p for p, n in places.items() if n == len(dishes)), None)
        if not place:
            names = " and ".join(" ".join(w) for w, _ in dishes)
            return f"No single restaurant has {names}, and one order comes from one restaurant. Which should I start with?"
        if self.cart["items"] and self.cart["restaurant_id"] != place:
            return f"Your cart has items from {self.cart['restaurant_name']}. Say 'clear cart' first, and then I can order these together."
        menu = (await self.act("get_menu", {"restaurant_id": place, "only_safe": True})).data
        added = []
        for words, qty in dishes:
            best = max((d for d in menu["dishes"] if set(words) <= _tokens(f"{d['name']} {menu['restaurant']['cuisine']}")),
                       key=lambda d: d["rating"], default=None)
            if best and (await self.act("add_to_cart", {"dish_id": best["id"], "quantity": qty})).ok:
                added.append(f"{qty} × {best['name']}")
        return f"{menu['restaurant']['name']} has it all: {', '.join(added)}."

    # --- edits ---

    def _describe_cart(self) -> str:
        if not self.cart["items"]:
            return "Your cart is empty."
        lines = ", ".join(f"{i['quantity']} × {i['name']}" for i in self.cart["items"])
        return f"Your cart from {self.cart['restaurant_name']}: {lines}. Total ₹{self.cart['total']}."

    def _line(self, words: list[str]) -> dict | None:
        items = self.cart["items"]
        named = [i for i in items if set(words) & _tokens(i["name"])]
        return named[0] if len(named) == 1 else items[0] if len(items) == 1 else None

    def _which(self) -> str:
        return "Which one do you mean: " + " or ".join(i["name"] for i in self.cart["items"]) + "?"

    async def _quantity(self, msg: Message) -> str:
        line = self._line(msg.words)
        if not line:
            return self._which()
        n = line["quantity"] * 2 if "double it" in msg.text.lower() else msg.quantity
        r = await self.act("update_cart_item", {"dish_id": line["dish_id"], "quantity": n})
        return f"Done, {n} × {line['name']}." if r.ok else r.message

    async def _remove(self, msg: Message) -> str:
        line = self._line(msg.words)
        if not line:
            return self._which()
        r = await self.act("update_cart_item", {"dish_id": line["dish_id"], "quantity": 0})
        return f"Removed {line['name']}." + ("" if r.data.get("items") else " Your cart is empty now.")

    async def _swap(self, msg: Message) -> str:
        t = msg.text.lower()
        # "swap the paneer for chicken": words before the pivot name the old dish, after it the new one.
        before, _, after = t.partition(" for ") if " for " in t else t.partition(" with ")
        old_words, new_words = u.read(before).words, u.read(after).words if after else []
        line = self._line(old_words)
        if not line:
            return self._which()
        menu = await self.act("get_menu", {"restaurant_id": self.cart["restaurant_id"], "only_safe": True})
        options = [d for d in menu.data.get("dishes", []) if d["name"].split(" (")[0] != line["name"].split(" (")[0]]
        if msg.max_spice is not None:
            options = [d for d in options if d["spice_level"] < line["spice_level"]]
        elif msg.min_spice is not None:
            options = [d for d in options if d["spice_level"] > line["spice_level"]]
        if u.CHEAPER.search(t):
            options = [d for d in options if d["price"] < line["unit_price"]]
        if new_words:
            options = [d for d in options if set(new_words) <= _tokens(d["name"])]
        if cap := self.limits.max_total:
            others = self.cart["total"] - line["line_total"]
            options = [d for d in options if d["price"] * line["quantity"] + others <= cap]
        if not options:
            return f"{self.cart['restaurant_name']} has nothing safe for you that fits that swap, so I left the cart as it is."
        best = min(options, key=lambda d: (-d["rating"], abs(d["price"] - line["unit_price"])))
        # Add first: if that fails, the user still has what they had.
        added = await self.act("add_to_cart", {"dish_id": best["id"], "quantity": line["quantity"]})
        if not added.ok:
            return added.message
        await self.act("update_cart_item", {"dish_id": line["dish_id"], "quantity": 0})
        return f"Swapped {line['name']} for {best['name']} (spice {best['spice_level']}/5 instead of {line['spice_level']}/5)."

    # --- new orders ---

    async def _usual(self, msg: Message) -> str:
        r = await self.act("get_past_orders", {})
        usual = r.data.get("usual") or []
        if not usual:
            return "I don't have a usual for you yet. What would you like today?"
        return await self._add({"id": usual[0]["dish_id"], "name": usual[0]["name"]}, msg.quantity or 1, "Your usual: {}.")

    async def _add(self, dish: dict, qty: int, text: str) -> str:
        r = await self.act("add_to_cart", {"dish_id": dish["id"], "quantity": qty})
        if r.code == "DIFFERENT_RESTAURANT":
            self.state["offer"] = {"dish_id": dish["id"], "quantity": qty, "replace_cart": True}
            return (f"Your cart has items from {self.cart['restaurant_name']}, and one order comes from one restaurant. "
                    f"Shall I clear it and start with {dish['name']}?")
        return text.format(f"{qty} × {dish['name']}") if r.ok else r.message

    async def _search(self, msg: Message, qty: int, **over) -> dict:
        t = msg.text.lower()
        sort = "price" if u.CHEAPEST.search(t) else "eta" if u.FASTEST.search(t) else "relevance"
        args = {"query": " ".join(msg.words), "sort": sort, "min_spice": msg.min_spice, "max_spice": msg.max_spice}
        if self.limits.max_total:
            args["max_price"] = self.limits.max_total // qty
        return (await self.act("search_restaurants", args | over)).data

    def _offer(self, hits: list[dict], qty: int) -> str:
        """List up to three alternatives and remember the first, so 'yes' can pick it."""
        picks = [(h["dishes"][0], h["name"]) for h in hits[:3]]
        self.state["offer"] = {"dish_id": picks[0][0]["id"], "quantity": qty, "replace_cart": False}
        cost = f" ({qty} would be ₹{picks[0][0]['price'] * qty})" if qty > 1 else ""
        return "; ".join(_say_dish(d, r) for d, r in picks) + f". Shall I go with the first one{cost}?"

    async def _order(self, msg: Message) -> str:
        qty = msg.quantity or 1
        if msg.restaurant:
            return await self._from_restaurant(msg, qty)
        if self.cart["items"] and u.ADD.search(msg.text.lower()) and msg.words:
            menu = await self.act("get_menu", {"restaurant_id": self.cart["restaurant_id"], "only_safe": True})
            fits = [d for d in menu.data.get("dishes", []) if set(msg.words) <= _tokens(d["name"])]
            if fits:
                return await self._add(max(fits, key=lambda d: d["rating"]), qty, "Added {}.")

        found = await self._search(msg, qty)
        wish = " ".join(msg.words)
        if found.get("restaurants") and found["match"] == "exact":
            top = found["restaurants"][0]
            d = top["dishes"][0]
            text = (f"I picked {{}} from {top['name']}: rated {d['rating']}, spice {d['spice_level']}/5, "
                    f"about {d['eta_minutes']} min.")
            return await self._add(d, qty, text)

        if found.get("blocked_for_user") and found["match"] == "exact":
            why = f"I can't order that for you: {found['blocked_examples'][0]}."
        elif wish:
            limited = self.limits.max_total or self.limits.max_eta or msg.min_spice or msg.max_spice
            limits = " within your limits" if limited else ""
            why = f"I couldn't find {wish} in {self.user.city}{limits}."
        else:
            why = f"Nothing in {self.user.city} fits those limits right now."
        close = found if found.get("restaurants") else {}
        if not close:
            # Drop what was asked for but keep every limit: safe, affordable, on time.
            close = await self._search(msg, qty, query="", min_spice=None, max_spice=None)
        if not close.get("restaurants"):
            return f"{why} Try a higher budget or a longer delivery time."
        return f"{why} Safe options instead: {self._offer(close['restaurants'], qty)}"

    async def _from_restaurant(self, msg: Message, qty: int) -> str:
        name = msg.restaurant
        want = _tokens(name)
        found = (await self.act("search_restaurants", {"query": name, "limit": 20})).data
        hits = found.get("restaurants", [])
        exact = [h for h in hits if want <= _tokens(h["name"])]
        if found.get("closed_restaurants") and not exact:
            return f"{found['closed_restaurants'][0]} is closed right now, so it can't take orders. Want something from another place?"
        if not exact:
            if not hits:
                return f"I couldn't find {name.title()} in {self.user.city}. Want something from another place?"
            numbers = {w for w in want if w.isdigit()}
            near = max(hits, key=lambda h: (bool(numbers & _tokens(h["name"])), len(want & _tokens(h["name"]))))
            d = near["dishes"][0]
            self.state["offer"] = {"dish_id": d["id"], "quantity": qty, "replace_cart": False}
            return (f"There's no {name.title()} in {self.user.city}. The closest name is {near['name']} "
                    f"({near['cuisine']}). Its best dish that is safe for you is {_say_dish(d)}. Shall I go with that?")
        menu = (await self.act("get_menu", {"restaurant_id": exact[0]["id"], "only_safe": True})).data
        fits = [d for d in menu["dishes"] if set(msg.words) <= _tokens(d["name"])]
        if cap := self.limits.max_total:
            fits = [d for d in fits if d["price"] * qty <= cap]
        if not fits:
            return f"{exact[0]['name']} has nothing safe for you that matches. Want me to look elsewhere?"
        return await self._add(max(fits, key=lambda d: d["rating"]), qty, f"I picked {{}} from {exact[0]['name']}.")
