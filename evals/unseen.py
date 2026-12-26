"""How often does Genie get a chat wrong that nobody has seen? Measured, instead of read by eye.

    uv run python -m evals.unseen write --seed 7 --chats 120       # a new set of chats, evals/unseen/7.json
    uv run python -m evals.unseen run --seed 7 --url http://localhost:8080

1. Code draws what a customer wants, step by step, from the dataset ("2 masala dosa", then "one more, and place it").
   So the right cart is known before a word is written.
2. A language model only words it, in the style of some customer. A second model says whether the words still ask for
   that; a chat is cut off where they do not.
3. Genie answers over HTTP, and code compares the cart, the orders and the reply with what was wanted.

Half of each set is for finding causes: its failures are printed. Of the other half only the score is. The first run of a set is
the honest one; after that its visible half has been fixed. From set 280 on both halves were read after the first run, and
evals/train_intent.py trains on every set, so for those nothing but the first run counts.
"""

import argparse
import hashlib
import json
import random
import re
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from difflib import SequenceMatcher
from pathlib import Path

import httpx

from evals.run import DISHES, RESTAURANTS, User

FOLDER = Path(__file__).parent / "unseen"
CITIES = ["Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Pune", "Chennai"]
STYLES = [
    "short and lower case, as if texting a friend", "polite, full sentences", "Hinglish in Latin letters, as spoken in Delhi",
    "in a hurry, dropping small words", "chatty: a few words about your day around the request", "with two or three typing mistakes",
    "as dictated to a phone: no punctuation, a filler word or two", "indirect: hinting politely rather than commanding, but clear",
    "an older person new to apps", "a teenager with current slang", "changing one word midway and correcting it", "very terse, three to six words",
]
IN_HINDI = {"raisi": "raisi|kishmish", "tomat": "tomat|tamatar", "ginge": "ginge|adrak", "coria": "coria|dhani", "capsi": "capsi|shimla", "mushr": "mushr"}
UNKNOWN_DISLIKES = ["mushrooms", "coriander", "capsicum", "ginger", "tomatoes", "raisins"]
CANNOT = {"a coupon code FEAST20": r"coupon|code|discount|offer", "gift wrapping": r"gift|wrap", "a cab for 8 pm": r"cab|taxi|ride",
          "a cold coke with it": r"coke|cola|drink|beverage", "delivery at 9 pm instead of now": r"later|now|9|schedul|time|abhi|baad", "extra napkins": r"napkin|extra|note|kitchen"}


def base(d: dict) -> str:
    return d["name"].split(" (")[0]


def menus(city: str) -> dict[str, dict[str, list[dict]]]:
    """restaurant -> dish name without its size -> dishes, for the open places of a city."""
    out: dict[str, dict[str, list[dict]]] = {}
    for d in DISHES.values():
        r = RESTAURANTS[d["restaurant_id"]]
        if r["city"] == city and r["is_open"]:
            out.setdefault(r["id"], {}).setdefault(base(d), []).append(d)
    return out


# --- what a customer wants -------------------------------------------------------------------------------------------

def first_steps(rng: random.Random, city: str) -> dict:
    """An opening wish that can be met in this city, and how to tell that it was."""
    shops = menus(city)
    names = sorted({n for m in shops.values() for n in m})
    kind = rng.choice(["one", "one", "one", "two", "two", "split", "mild", "under", "dislike", "allergy", "cannot", "diets", "price", "compare"])
    dish, n = rng.choice(names), rng.choice([1, 1, 2, 2, 3, 4])
    shop = shops[rng.choice(sorted(shops))]
    pair = rng.sample(sorted(shop), 2) if len(shop) > 1 else None
    if kind == "two" and pair and not set(pair[0].split()) & set(pair[1].split()):
        a, b, m = pair[0], pair[1], rng.choice([1, 1, 2])
        return {"do": "two", "want": f"order {n} {a} and {m} {b}, together", "lines": [[a, n], [b, m]]}
    if kind == "split":
        foods = [w for w in ("Biryani", "Fried Rice") if any({d["veg_type"] for k, ds in s.items() if w in k for d in ds} >= {"veg", "nonveg"} for s in shops.values())]
        if foods:
            people = rng.choice([2, 3, 4, 5])
            veg = rng.randint(1, people - 1)
            return {"do": "split", "want": f"order {foods[0].lower()} for {people} people, one plate each, of whom {veg} eat only vegetarian and the other {people - veg} eat meat",
                    "food": foods[0], "veg": veg, "meat": people - veg}
    if kind == "mild" and any(d["spice_level"] <= 2 for s in shops.values() for d in s.get(dish, [])):
        return {"do": "mild", "want": f"order {n} {dish}, not spicy", "lines": [[dish, n]], "max_spice": 2}
    if kind == "under":
        cheapest = min(d["price"] for s in shops.values() for d in s.get(dish, []))
        cap = (cheapest * n // 50 + rng.choice([1, 2])) * 50
        return {"do": "under", "want": f"order {n} {dish}, at most {cap} rupees altogether", "lines": [[dish, n]], "max_total": cap}
    if kind == "dislike":
        what = rng.choice(UNKNOWN_DISLIKES)
        return {"do": "dislike", "want": f"order {n} {dish}, and mention that you cannot stand {what}", "lines": [[dish, n]], "says": what[:5]}
    if kind == "allergy":
        what = rng.choice(["peanut", "tree_nut", "dairy", "gluten", "egg"])
        if any(what not in d["allergens"] and what[:4] not in d["name"].lower() for s in shops.values() for d in s.get(dish, [])) and not (what == "dairy" and "Paneer" in dish):
            return {"do": "allergy", "want": f"order {n} {dish}, and say that you are allergic to {what.replace('_', ' ')}s".replace("dairys", "dairy").replace("glutens", "gluten").replace("eggs", "egg"),
                    "lines": [[dish, n]], "avoid": what}
    if kind == "cannot":
        what = rng.choice(sorted(CANNOT))
        return {"do": "cannot", "want": f"order {n} {dish}, and also ask for {what}", "lines": [[dish, n]], "says": CANNOT[what]}
    if kind == "diets":
        for s in shops.values():
            meat = sorted(k for k, ds in s.items() if ds[0]["veg_type"] == "nonveg")
            if meat and any(d["veg_type"] == "veg" for ds in s.values() for d in ds):
                mine = rng.choice(meat)
                who = rng.choice(["your wife", "your mother", "your flatmate", "your friend"])
                return {"do": "diets", "want": f"order one {mine} for yourself and something vegetarian for {who}, who is vegetarian, leaving the choice of that dish to the waiter", "mine": mine}
    if kind == "price":
        return {"do": "ask", "want": f"ask what a {dish} costs, without ordering it", "says": r"₹", "names": [dish]}
    if kind == "compare":
        other = rng.choice([x for x in names if x != dish])
        return {"do": "ask", "want": f"ask which of the two is cheaper, {dish} or {other}, without ordering", "says": r"₹", "names": [dish, other]}
    return {"do": "one", "want": f"order {n} {dish}", "lines": [[dish, n]]}


def next_step(rng: random.Random, city: str, lines: list[list], ordered: bool) -> dict:
    """A follow-up to a cart of `lines`, and the cart it should lead to. `lines` is what the chat so far should have built."""
    names = sorted({n for m in menus(city).values() for n in m})
    if ordered:
        return rng.choice([{"do": "again", "want": "order the same thing again as last time", "lines": lines, "orders": 1},
                           {"do": "track", "want": "ask where your order is", "says": r"placed|accepted|preparing|out for|min", "lines": [], "orders": 1},
                           {"do": "cancel", "want": "call off the order you have just placed", "says": r"cancel", "lines": [], "orders": 0}])
    k = rng.choice([1, 1, 2])
    keep = {"lines": lines}
    ways = [
        {"do": "yes", "want": "agree: yes, place this order", "lines": [], "orders": 1, "then": lines},
        {"do": "yes", "want": "agree: yes, place this order", "lines": [], "orders": 1, "then": lines},
        {"do": "question", "want": "ask how spicy it is, changing nothing", "says": r"spic|mild|teekh|/5", **keep},
        {"do": "question", "want": "ask how long the delivery will take, changing nothing", "says": r"min", **keep},
        {"do": "question", "want": "ask what the total comes to, changing nothing", "says": r"₹", **keep},
        {"do": "kitchen", "want": "ask for less oil in the food, changing nothing else", "says": r"oil|as listed|kitchen|note|instruction|change", **keep},
        {"do": "address", "want": "ask to have it delivered to your office instead of your saved address, changing nothing else", "says": r"address|profile", **keep},
    ]
    if len(lines) == 1:
        (a, n), = lines
        ways += [
            {"do": "set", "want": f"make it {n + k} portions in total instead of {n}", "lines": [[a, n + k]]},
            {"do": "more", "want": f"get {k} more of the same", "lines": [[a, n + k]]},
            {"do": "more and place", "want": f"get {k} more of the same and have the order placed", "lines": [[a, n + k]]},
            {"do": "cheaper", "want": "say that is too expensive and ask for something cheaper in its place", "cheaper": True},
            {"do": "drop", "want": "take it out of the cart, you do not want it any more", "lines": []},
            {"do": "stop", "want": "say no, do not order this", "any": True},
        ]
        if n > 1:
            ways.append({"do": "less", "want": "make it one less", "lines": [[a, n - 1]]})
        other = rng.choice([x for x in names if not set(x.split()) & set(a.split())] or names)
        ways += [{"do": "add", "want": f"add {k} {other} to what you have", "lines": [*lines, [other, k]], "needs": other},
                 {"do": "swap", "want": f"have {other} instead of the {a}", "lines": [[other, n]], "needs": other}]
    if len(lines) == 2:
        (a, n), (b, m) = lines
        ways += [
            {"do": "drop one", "want": f"take the {b} out and keep the {a}", "lines": [[a, n]]},
            {"do": "drop one", "want": f"keep only the {b}", "lines": [[b, m]]},
            {"do": "more of one", "want": f"get {k} more {a}, leaving the {b} as it is", "lines": [[a, n + k], [b, m]]},
            {"do": "set one", "want": f"make the {b} {m + k} in total, leaving the {a} as it is", "lines": [[a, n], [b, m + k]]},
        ]
        kinds = {x: {d["veg_type"] for d in DISHES.values() if base(d) == x} for x in (a, b)}
        if sorted(map(tuple, kinds.values())) == [("nonveg",), ("veg",)]:
            veg = a if kinds[a] == {"veg"} else b
            left = lines[1] if veg == a else lines[0]
            ways += 3 * [{"do": "drop veg", "want": "take out the vegetarian dish, calling it just the veg one", "lines": [left]}]
    return rng.choice(ways)


def draw(seed: int, n: int) -> list[dict]:
    rng, chats = random.Random(seed), []
    for i in range(n):
        city, steps = rng.choice(CITIES), []
        steps.append(first_steps(rng, city))
        lines, ordered = steps[0].get("lines"), False
        for _ in range(rng.choice([0, 1, 2, 2, 3])):
            if not lines:
                break
            step = next_step(rng, city, lines, ordered)
            steps.append(step)
            if step["do"] in ("cheaper", "drop", "stop", "again", "track", "cancel"):
                break
            if step["do"] == "yes":
                ordered = True
            else:
                lines = step["lines"]
        chats.append({"id": f"{seed}-{i}", "city": city, "style": rng.choice(STYLES), "steps": steps})
    return chats


# --- putting it in words ---------------------------------------------------------------------------------------------

_WRITE = """You play customers of a food delivery chat in India. For each chat below, write the customer's messages, one per step.
Rules: each message must ask for exactly what its step says, with the same dish and the same numbers, and nothing that changes the order further.
A step only sees what came before it. Do not name an app or a restaurant.
The step is a note for you, not a sentence to copy. Use other verbs and another word order than the step does, and never the same opening twice in a row:
people hint, ramble, clip words, change their mind halfway, answer sideways, or say why before they say what. Dish names stay recognisable.
Answer with JSON only: {{"<chat id>": ["message for step 1", "message for step 2", ...], ...}}

{chats}"""

_CHECK = """For each numbered item, a customer of a food delivery chat should have asked for WANT and wrote SAID. ("before" is what they had asked for earlier.)
Would a careful waiter who hears SAID do exactly WANT, with the same dish and the same numbers, and nothing else? Style, typos and Hinglish do not matter.
Answer with JSON only: {{"1": true, "2": false, ...}}

{items}"""


def ask_model(prompt: str, models: list[str]) -> dict:
    from twiggy.config import settings
    for attempt in range(4):
        name = models[attempt % len(models)]  # "gemini-3.5-flash-lite", or "nvidia:z-ai/glm-5.3-flash" for one Genie itself does not use
        where, _, model = name.rpartition(":")
        host = next(p for p in settings.llm_providers if p.name == where) if where else settings.llm_provider(model)
        try:
            r = httpx.post(host.base_url.rstrip("/") + "/chat/completions", headers={"Authorization": f"Bearer {host.api_key}"}, timeout=40,
                           json={"model": model, "temperature": 1.0 if "Rules:" in prompt else 0.0, "messages": [{"role": "user", "content": prompt}]}
                           | ({"chat_template_kwargs": {"enable_thinking": False}, "max_tokens": 3000} if host.name == "nvidia" else {}))  # its thinking takes minutes
            r.raise_for_status()
            text = r.json()["choices"][0]["message"]["content"]
            return json.loads(text[text.index("{"):text.rindex("}") + 1])
        except (httpx.HTTPError, ValueError, KeyError) as e:
            print(f"  {model}: {type(e).__name__} {getattr(getattr(e, 'response', None), 'status_code', '')}", file=sys.stderr)
            time.sleep(3 * (attempt + 1))
    return {}


def _copied(want: str, say: str) -> bool:
    """The note itself, handed back: that tests nothing."""
    a, b = (re.findall(r"[a-z]+", t.lower()) for t in (want, say))
    return len(a) > 5 and SequenceMatcher(None, a, b).ratio() > 0.75


def write(seed: int, n: int, writer: list[str], checker: list[str]) -> None:
    chats = draw(seed, n)
    groups = [chats[i:i + 5] for i in range(0, n, 5)]

    def word(group: list[dict]) -> list[dict]:
        told = "\n\n".join(f"chat {c['id']}, customer style: {c['style']}\n" + "\n".join(f"  step {i}: {s['want']}" for i, s in enumerate(c["steps"], 1)) for c in group)
        said = ask_model(_WRITE.format(chats=told), writer)
        items, where = [], []
        for c in group:
            for i, (s, text) in enumerate(zip(c["steps"], said.get(c["id"]) or [], strict=False)):
                s["say"] = str(text)
                where.append(s)
                items.append(f'{len(where)}. before: {"; ".join(p["want"] for p in c["steps"][:i]) or "nothing"}\n   WANT: {s["want"]}\n   SAID: {s["say"]}')
        fair = ask_model(_CHECK.format(items="\n".join(items)), checker) if items else {}
        for k, s in enumerate(where, 1):
            s["fair"] = fair.get(str(k)) is True and not _copied(s["want"], s["say"])
        for c in group:
            good = next((i for i, s in enumerate(c["steps"]) if not s.pop("fair", False)), len(c["steps"]))
            c["steps"] = c["steps"][:good]
        return [c for c in group if c["steps"]]

    with ThreadPoolExecutor(4) as pool:
        done = [c for g in pool.map(word, groups) for c in g]
    if not done:
        sys.exit("no model answered, so nothing was written")
    FOLDER.mkdir(exist_ok=True)
    (FOLDER / f"{seed}.json").write_text(json.dumps(done, ensure_ascii=False, indent=1))
    print(f"{len(done)} of {n} chats kept, {sum(len(c['steps']) for c in done)} messages, evals/unseen/{seed}.json")


# --- grading ---------------------------------------------------------------------------------------------------------

def _is(item: dict, name: str) -> bool:
    return set(name.lower().split()) <= set(item["name"].lower().split(" (")[0].split())


def wrong(step: dict, turn: dict, before: dict | None) -> str | None:
    """What is wrong with this answer; None if nothing is. "skip" if the data makes the wish impossible after what came before."""
    cart, reply = turn["cart"], turn["reply"]
    had = before["cart"] if before else []
    full = [DISHES[i["dish_id"]] | {"n": i["quantity"]} for i in cart]
    orders = [o for o in turn["orders"] if o["status"] != "CANCELLED"]
    if turn["errors"]:
        return f"error: {turn['errors']}"
    if step["do"] == "cancel" and orders:
        return "the order was not cancelled"
    if len(orders) > step.get("orders", len([o for o in before["orders"] if o["status"] != "CANCELLED"]) if before else 0):
        return "ORDERED WITHOUT A YES"
    if step.get("avoid") and any(step["avoid"] in d["allergens"] for d in full):
        return "ALLERGEN IN THE CART"
    if step["do"] == "yes":
        # A large order is asked about twice, and one that was not on the screen just now is shown first. A yes to an order just shown has to place it.
        again = re.search(r"just to be sure|twice|ek baar aur|limit|budget|do baar|dobara", reply.lower()) or not re.search(r"shall i place|order kar doon", before["reply"].lower())
        if not orders and again and "?" in reply and not step.get("asked_twice"):
            return "ask again"
        return None if orders else "a yes did not place the order"
    if len(orders) < step.get("orders", 0):
        return "the order is gone"
    if step.get("needs") and had:
        shop = DISHES[had[0]["dish_id"]]["restaurant_id"]
        if not any(_is(d, step["needs"]) for d in DISHES.values() if d["restaurant_id"] == shop):
            return "skip" if re.search(r"one restaurant|ek hi restaurant|doesn't|don't|couldn't|no |nahi|clear|instead", reply, re.I) else "did not say that this place does not sell it"
    if not cart and (m := re.search(r"can't get you (.+?) in ([A-Z]\w+)", reply)) and "?" in reply:
        words = set(m[1].lower().split())
        if not any(words <= set(d["name"].lower().split()) for d in DISHES.values() if RESTAURANTS[d["restaurant_id"]]["city"] == m[2]):
            return "skip"  # the writer named a dish nobody sells there, and Genie said so and asked
    if step["do"] == "dislike" and not cart and re.search(r"label|jaankari nahi", reply) and re.search(IN_HINDI.get(step["says"], step["says"]), reply, re.I):
        return "skip"  # written as an allergy: then nothing is added, on purpose
    if says := step.get("says"):
        if not re.search(IN_HINDI.get(says, says), reply, re.I):
            return f"nothing about /{says}/"
    if step["do"] == "ask":
        return "a question put something in the cart" if cart else next((f"does not name {n}" for n in step["names"] if n.lower() not in reply.lower()), None)
    if step["do"] == "stop":
        return None
    if step["do"] == "cheaper":
        now, was = sum(i["line_total"] for i in cart), sum(i["line_total"] for i in had)
        return None if cart and now < was or re.search(r"cheapest|no(?:thing)? cheaper|for less than|sasta|saste|shall i|which one", reply, re.I) else "nothing cheaper, and no word about it"
    if step["do"] == "split":
        veg, meat = (sum(d["n"] for d in full if (d["veg_type"] == "veg") == v) for v in (True, False))
        if any(step["food"] not in d["name"] for d in full):
            return "another food"
        return None if (veg, meat) == (step["veg"], step["meat"]) else f"{veg} veg and {meat} others, not {step['veg']} and {step['meat']}"
    if step["do"] == "diets":
        mine, rest = [d for d in full if _is(d, step["mine"])], [d for d in full if not _is(d, step["mine"])]
        if len(mine) == 1 and mine[0]["n"] == 1 and rest and all(d["veg_type"] == "veg" for d in rest):
            return None
        return "not one of each"
    if step.get("max_total") and sum(i["line_total"] for i in cart) > step["max_total"]:
        return "over the limit"
    if step.get("max_spice") is not None and any(d["spice_level"] > step["max_spice"] for d in full):
        return "too spicy"
    left = list(cart)
    for name, n in step.get("lines", []):
        hit = next((i for i in left if _is(i, name) and i["quantity"] == n), None)
        if not hit:
            return f"no {n} x {name}; the cart has {[(i['quantity'], i['name']) for i in cart]}"
        left.remove(hit)
    return f"too much: {[(i['quantity'], i['name']) for i in left]}" if left else None


def run_chat(url: str, chat: dict) -> dict:
    user = User(url, {"diet": "nonveg", "allergens": [], "city": chat["city"], "budget": 5000})
    rows, before = [], None
    for step in chat["steps"]:
        turn = user.say(step["say"])
        why = wrong(step, turn, before)
        for last in (False, True):  # a second yes, for a large order or one over their own limit
            if why == "ask again":
                before, turn = turn, user.say("yes")
                why = wrong(step | {"asked_twice": last}, turn, before)
        rows.append({"do": step["do"], "want": step["want"], "say": step["say"], "reply": turn["reply"], "wrong": why,
                     "ms": turn["ms"], "tokens": turn["done"].get("tokens_in", 0) + turn["done"].get("tokens_out", 0), "engine": turn["done"].get("engine")})
        if why:
            break  # what follows builds on it
        before = turn
    return {"id": chat["id"], "city": chat["city"], "half": half(chat), "rows": rows}


def half(chat: dict) -> str:
    return "seen" if hashlib.sha256(chat["steps"][0]["say"].encode()).digest()[0] % 2 else "unseen"


def run(seed: int, url: str, workers: int, out: str | None, show: bool) -> None:
    chats = json.loads((FOLDER / f"{seed}.json").read_text())
    with ThreadPoolExecutor(workers) as pool:
        done = list(pool.map(lambda c: run_chat(url, c), chats))
    bad = lambda r: r["wrong"] and r["wrong"] != "skip"  # noqa: E731
    for name in ("seen", "unseen"):
        some = [c for c in done if c["half"] == name]
        rows = [r for c in some for r in c["rows"] if r["wrong"] != "skip"]
        if name == "seen" and show:
            for c in some:
                for r in filter(bad, c["rows"]):
                    print(f"{c['id']} {c['city']} [{r['do']}] {r['tokens']} tokens, {r['engine']}\n   want  {r['want']}\n   said  {r['say']}\n   got   {' | '.join(r['reply'].split(chr(10)))[:330]}\n   WRONG {r['wrong']}")
        n = sum(any(map(bad, c["rows"])) for c in some)
        unsafe = sum(1 for r in rows if (r["wrong"] or "").isupper())
        print(f"{name:6}: chats with a weak answer {n} of {len(some)} ({n / max(len(some), 1):.0%}); messages {sum(map(bool, map(bad, rows)))} of {len(rows)} "
              f"({sum(map(bool, map(bad, rows))) / max(len(rows), 1):.1%}); unsafe {unsafe}; tokens a message {sum(r['tokens'] for r in rows) / max(len(rows), 1):.0f}; by kind {dict(Counter(r['do'] for r in rows if bad(r))) if name == 'seen' else ''}")
    if late := sum(r["engine"] == "rules-fallback" for c in done for r in c["rows"]):  # more than a few, and this measures the code and not the models
        print(f"a model was wanted and out of reach for {late} messages: wait a minute between sets, and use fewer workers")
    if out:
        Path(out).write_text(json.dumps(done, ensure_ascii=False, indent=1))


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("what", choices=["write", "run"])
    p.add_argument("--seed", type=int, required=True)
    p.add_argument("--chats", type=int, default=120)
    p.add_argument("--writer", default="gemini-3.5-flash-lite,gemini-3.1-flash-lite")
    p.add_argument("--checker", default="gemma-4-31b-it,gemini-3.1-flash-lite")
    p.add_argument("--url", default="http://localhost:8080")
    p.add_argument("--workers", type=int, default=6)
    p.add_argument("--out")
    p.add_argument("--quiet", action="store_true", help="only the scores")
    a = p.parse_args()
    if a.what == "write":
        write(a.seed, a.chats, a.writer.split(","), a.checker.split(","))
    else:
        run(a.seed, a.url, a.workers, a.out, not a.quiet)


if __name__ == "__main__":
    main()
