"""Restaurant search and menus."""

import functools
import re
import time
from collections import defaultdict
from dataclasses import dataclass
from difflib import get_close_matches

from sqlalchemy import select

from ..db import Dish, Restaurant, User, read
from ..errors import TwiggyError
from ..geo import distance_km, travel_minutes
from ..guardrails import ALLERGENS, check_dish, sanitize, stricter_diet
from ..schemas import DishOut, MenuOut, RestaurantHit, RestaurantOut, SearchOut

# Words that describe a wish, not a dish. They are covered by the typed filters.
_NOISE = set(
    "a an the some something anything any food foods dish dishes meal meals lunch dinner breakfast snack snacks "
    "order get me i want please for of with and or in from to my nice good tasty best light spicy hot mild less "
    "veg vegetarian nonveg jain free cheap quick fast restaurant restaurants style item items option options".split()
)
# How people, and models, describe food without naming any: "warm soft food" is no dish on any menu.
DESCRIBES = frozenset(
    "warm soft comfort comforting soothing gentle easy homely homemade filling hearty tasty yummy delicious fresh digestible digest "
    "chew chewy tender fancy impressive romantic impress date night evening party birthday celebration occasion".split())
_SYNONYMS = {"dosai": "dosa", "biriyani": "biryani", "briyani": "biryani", "shrimp": "prawn", "sweet": "dessert", "meetha": "dessert", "mithai": "dessert", "murgh": "chicken", "murg": "chicken", "anda": "egg",
             "chawal": "rice", "machli": "fish", "gosht": "mutton", "idly": "idli", "daal": "dal", "vadai": "vada", "wada": "vada",
             "poori": "puri", "bhajji": "bhaji", "parantha": "paratha", "biriani": "biryani", "jhinga": "prawn", "crunchy": "crispy", "karara": "crispy", "chaawal": "rice"}

# What kind of eating a word means, including things nobody here sells: someone who asked for pizza would
# rather hear about a kathi roll than about dal.
_KIND = {w: kind for kind, words in {
    "rice": "biryani rice khichdi pulao pulav risotto thali", "noodles": "noodle manchurian schezwan chow chowmein momo pasta ramen hakka kung pao sushi soup spaghetti",
    "bread": "paratha bhature naan roti kulcha chapati", "south": "dosa idli vada upma uttapam pongal medu sambar",
    "curry": "curry masala makhani paneer josh kadai chettinad korma tikka kofta butter dal kebab tandoori",
    "sweet": "dessert brownie jamun rasmalai custard chikki cake icecream ice cream kheer halwa jalebi chocolate pastry kulfi donut cookie",
    "snack": "puri bhaji pav chaat dabeli roll bhel kathi pizza burger sandwich wrap samosa fries pakora frankie taco",
    "light": "salad bowl sprout quinoa millet healthy smoothie oats", "seafood": "prawn crab fish lobster seafood",
}.items() for w in words.split()}


# What some words leave out besides the dishes named after them: a biryani is rice, and a vada is fried.
MADE_OF = {k: frozenset(v.split()) for k, v in {
    "rice": "biryani dosa idli thali bhel", "bread": "paratha bhature roll pav dabeli naan roti kulcha puri",
    "fried": "fry vada manchurian bhature puri jamun pakora samosa", "dessert": "brownie custard jamun chikki rasmalai",
    "street": "puri pav dabeli bhel kathi chaat samosa pakora"}.items()}


_POTATO = re.compile(r"(?i)\b(?:aloo|masala dosa|vada pav|pav bhaji|dabeli|pani puri|bhel puri)\b")
_BREADS = frozenset("paratha bhature naan roti kulcha chapati".split())
_OF_MEAT = frozenset("chicken mutton prawn crab fish rogan".split())
_FROM_THE_SEA = frozenset("prawn crab fish lobster squid".split())


def described(name: str) -> set[str]:
    """The words a dish answers to: those in its name, and what kind of food it is. A brownie is a dessert wherever it is sold."""
    words = set(tokens(name))
    return words | ({"crispy"} if words & MADE_OF["fried"] else set()) | ({"seafood"} if words & _FROM_THE_SEA else set()) | ({"meat"} if words & _OF_MEAT else set()) \
        | ({"dessert"} if words & MADE_OF["dessert"] else set()) | ({"bread"} if words & _BREADS else set())


def answers_to(name: str, cuisine: str) -> set[str]:
    """A dish is found by its place's cuisine too, but the veg thali of a seafood place is not seafood."""
    return described(name) | set(tokens(cuisine)) - {"seafood", "meat"}


def left_out(name: str, without: list[str], wanted: list[str] | tuple = ()) -> bool:
    """Whether a dish is one of those they said no to. A dish they asked for by name stays, whatever it is made of."""
    if "aloo" in without and _POTATO.search(name):  # made with potato wherever it is sold, whatever its name says
        return True
    words = set(tokens(name))
    return any((t := set(tokens(w))) and t <= words for w in without) or any(
        words & made - set(wanted) for w in without if (made := MADE_OF.get(stem(w), frozenset())) and stem(w) not in wanted)


def stem(word: str) -> str:
    if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
        word = word[:-1]
    return _SYNONYMS.get(word, word)


@functools.lru_cache(4096)  # every search splits the same few hundred dish names
def _split(text: str) -> tuple[str, ...]:
    return tuple(stem(w) for w in re.findall(r"[a-z0-9]+", text.lower()))


def tokens(text: str) -> list[str]:
    return list(_split(text))


def query_tokens(query: str) -> list[str]:
    noise = {stem(w) for w in _NOISE | DESCRIBES}
    return list(dict.fromkeys(t for t in tokens(query) if t not in noise))


_MENUS_KEPT_S = 3600


@dataclass(frozen=True, slots=True)
class _Place:
    """A restaurant as search sees it: plain values, since reading a database object's fields a million times is slow."""
    id: str
    name: str
    city: str
    cuisine: str
    description: str
    lat: float
    lng: float
    rating: float
    open_hours: str
    is_open: bool
    price_band: int


@dataclass(frozen=True, slots=True)
class _MenuItem:
    id: str
    restaurant_id: str
    name: str
    veg_type: str
    jain_friendly: bool
    spice_level: int
    allergens: list[str]
    price: int
    prep_minutes: int
    rating: float
    restaurant: _Place


@functools.lru_cache(1)
def _load(_hour: int) -> tuple[dict[str, _Place], dict[str, list[_MenuItem]]]:
    fields = [getattr(Restaurant, f) for f in _Place.__slots__], [getattr(Dish, f) for f in _MenuItem.__slots__ if f != "restaurant"]
    with read() as s:
        places = {r.id: _Place(*r) for r in s.execute(select(*fields[0]).order_by(Restaurant.id))}
        menus: dict[str, list[_MenuItem]] = {i: [] for i in places}
        for d in s.execute(select(*fields[1]).order_by(Dish.id)):
            menus[d.restaurant_id].append(_MenuItem(*d, places[d.restaurant_id]))
    return places, menus


def _catalogue() -> tuple[dict[str, _Place], dict[str, list[_MenuItem]]]:
    """Every restaurant and its menu, for looking around. Menus only change with a deploy, and reading a city's worth for
    each search was most of its cost. Nothing is ordered on the strength of this: cart, preview and order read the dish afresh."""
    return _load(int(time.monotonic() // _MENUS_KEPT_S))


@functools.cache
def _food_words() -> frozenset[str]:
    with read() as s:
        names = [*s.scalars(select(Dish.name).distinct()), *s.scalars(select(Restaurant.cuisine).distinct())]
    return frozenset(t for n in names for t in tokens(n)) | {"crispy"}


def warm_up() -> None:
    """Read once at the start, so that the first visitor does not wait for it."""
    _catalogue()
    _known_words()
    restaurant_names()


@functools.cache
def dish_names() -> list[str]:
    """Every dish sold anywhere, without its size, the longest first: "Mysore Masala Dosa" before "Masala Dosa"."""
    return sorted({d.name.split(" (")[0] for menu in _catalogue()[1].values() for d in menu}, key=len, reverse=True)


def veg_types(ids: list[str]) -> dict[str, str]:
    """dish id -> veg, egg or nonveg, for telling "the veg one" in a cart."""
    return {d.id: d.veg_type for menu in _catalogue()[1].values() for d in menu if d.id in ids}


@functools.lru_cache(512)
def dish_kind(name: str) -> str | None:
    """What "kung pao chicken" is, whoever sells it: veg, egg or nonveg."""
    return next((d.veg_type for menu in _catalogue()[1].values() for d in menu if d.name.split(" (")[0].lower() == name), None)


def restaurant_names() -> frozenset[str]:
    return _names_in(int(time.monotonic() // _MENUS_KEPT_S))


@functools.lru_cache(1)
def _names_in(hour: int) -> frozenset[str]:
    return frozenset(p.name.lower() for p in _load(hour)[0].values())


def is_food_word(word: str) -> bool:
    return word == "meat" or word in _food_words()


_MEATS = {"chicken", "mutton", "prawn", "fish", "crab", "meat", "kebab", "tandoori", "nonveg"}


@functools.cache
def _known_words() -> tuple[str, ...]:
    """Words a query can be corrected to, and words that need no correcting."""
    with read() as s:
        names = [*s.scalars(select(Restaurant.name))]
    return tuple(sorted(_food_words() | {t for n in names for t in tokens(n)} | set(_KIND)))


def fix_typos(words: list[str]) -> tuple[list[str], dict[str, str]]:
    """'panner biryani' -> paneer biryani, and what was changed so that nobody is corrected in silence."""
    known, fixed = _known_words(), {}
    for w in words:
        if len(w) > 4 and w not in known and w != "mustard" and (near := get_close_matches(w, known, 1, 0.82)) and is_food_word(near[0]):
            fixed[w] = near[0]
    return list(dict.fromkeys(fixed.get(w, w) for w in words)), fixed


def known_food(word: str) -> bool:
    """The same without the typos: "pasta" is a word of its own, not a misspelt "pista"."""
    return is_food_word(word) or word in _KIND


# Drinks and sides people ask for along with a dish. Kept out of the typo list: they are short, and look like other words.
_NOT_HERE = frozenset("frie nacho burrito falafel waffle poha maggi omelette chutney steak dimsum croissant lassi coke pepsi coffee raita papad momo shawarma milkshake buttermilk chaas juice lemonade".split())


def sounds_like_food(word: str) -> bool:
    """A word on some menu here, one we know from elsewhere (pizza), or a typo of either."""
    return is_food_word(word) or word in _KIND or word in _NOT_HERE or bool(fix_typos([word])[1])


@functools.lru_cache(2048)
def _profile(words: frozenset[str]) -> tuple[frozenset[str], frozenset[str], float | None, bool]:
    """What a wish is like: its kinds of food, the cuisines that serve it anywhere, its usual spice, and whether it is always meatless."""
    same = [d for menu in _catalogue()[1].values() for d in menu if words <= set(tokens(f"{d.name} {d.restaurant.cuisine}"))]
    kinds = {_KIND[w] for w in words if w in _KIND}
    spice = sum(d.spice_level for d in same) / len(same) if same else None
    return frozenset(kinds), frozenset(d.restaurant.cuisine for d in same), spice, bool(same) and all(d.veg_type != "nonveg" for d in same)


def _likeness(d: _MenuItem, wanted: list[str]) -> float:
    """How close a dish comes to a wish it does not match. Above 0 they have something in common. Below, only the spice and the
    meat speak: where nobody sells desserts, a mild idli is still nearer to one than a crab curry."""
    kinds, cuisines, spice, meatless = _profile(frozenset(wanted))
    name = set(tokens(d.name))
    score = 4.0 * len(name & set(wanted))
    if kinds & {_KIND[w] for w in name if w in _KIND}:
        score += 3
    if d.restaurant.cuisine in cuisines:
        score += 2
    if d.veg_type == "nonveg" and _MEATS & set(wanted):
        score += 2
    if kinds and "sweet" not in kinds and any(_KIND.get(w) == "sweet" for w in name):
        score -= 3  # nobody who wanted something healthy, or a pizza, meant a dessert
    if "light" in kinds and (name & (MADE_OF["fried"] | MADE_OF["dessert"] | {"fried"}) or any(_KIND.get(w) == "curry" for w in name)):
        score -= 2
    return score - (abs(d.spice_level - spice) / 5 if spice is not None else 0) - (not score and meatless and d.veg_type == "nonveg")


def _names_restaurant(shared: set[str]) -> bool:
    """Names mislead: 'Dosa Junction 7' sells desserts. One food word in common is not a request for that place."""
    return len(shared) > 1 or bool(shared - _food_words())


def restaurant_out(r: _Place, user: User) -> dict:
    here = (user.lat, user.lng)
    return dict(
        id=r.id, name=r.name, city=r.city, cuisine=r.cuisine, rating=r.rating, price_band=r.price_band,
        is_open=r.is_open, open_hours=r.open_hours, distance_km=round(distance_km((r.lat, r.lng), here), 1),
        travel_minutes=travel_minutes((r.lat, r.lng), here),
    )


def dish_out(d: _MenuItem, travel: int, reasons: list[dict]) -> DishOut:
    return DishOut(
        id=d.id, name=d.name, price=d.price, veg_type=d.veg_type, jain_friendly=d.jain_friendly,
        spice_level=d.spice_level, allergens=d.allergens, rating=d.rating, eta_minutes=d.prep_minutes + travel,
        safe_for_user=not reasons, blocked_reasons=reasons,
    )


def search(
    user: User, *, query: str = "", cuisine: str | None = None, veg_only: bool = False, diet: str | None = None,
    exclude_allergens: list[str] | None = None, min_price: int | None = None, max_price: int | None = None,
    min_rating: float | None = None, min_dish_rating: float | None = None, max_eta_minutes: int | None = None, min_spice: int | None = None,
    max_spice: int | None = None, exclude_words: list[str] | None = None, sort: str = "relevance", limit: int = 5,
    dishes_per_restaurant: int = 3, like: list[str] | None = None, menus: list[_MenuItem] | None = None,
) -> SearchOut:
    """`like` ranks by closeness to a wish that has no match; it is how alternatives are chosen.
    `menus` is what is open in the city: only the search for alternatives passes it, and that one looks for none of its own."""
    first = menus is None
    diet = stricter_diet(user.diet, diet)
    allergens = sorted({*user.allergens, *(exclude_allergens or [])})
    tests = [test for value, test in [
        (cuisine, lambda d: d.restaurant.cuisine.lower() == re.sub("[%_]", "", cuisine.strip()).lower()),
        (min_price, lambda d: d.price >= min_price), (max_price, lambda d: d.price <= max_price),
        (min_rating, lambda d: d.restaurant.rating >= min_rating), (min_dish_rating, lambda d: d.rating >= min_dish_rating),
        (min_spice, lambda d: d.spice_level >= min_spice), (max_spice, lambda d: d.spice_level <= max_spice),
        (veg_only or None, lambda d: d.veg_type == "veg"),
    ] if value is not None and value != ""]
    wanted, fixed = fix_typos(query_tokens(query))
    places, served = _catalogue()
    here = [r for r in places.values() if r.city == user.city]
    if first:
        menus = [d for r in here if r.is_open for d in served[r.id]]
    shut = [] if not wanted else [r.name for r in here if not r.is_open and set(wanted) <= set(tokens(r.name)) and _names_restaurant(set(wanted))]

    dishes = [d for d in menus if all(test(d) for test in tests) and not (exclude_words and left_out(d.name, exclude_words, wanted))]

    travel: dict[str, int] = {}
    for d in dishes:
        if d.restaurant_id not in travel:
            travel[d.restaurant_id] = travel_minutes((d.restaurant.lat, d.restaurant.lng), (user.lat, user.lng))
    if max_eta_minutes is not None:
        dishes = [d for d in dishes if d.prep_minutes + travel[d.restaurant_id] <= max_eta_minutes]

    # Text match: every word must hit; if nothing does, fall back to the closest and say so.
    match = "exact"
    scores: dict[str, int] = {}
    if wanted:
        for d in dishes:
            hay = answers_to(d.name, d.restaurant.cuisine)
            if _names_restaurant(set(wanted) & set(tokens(d.restaurant.name))):
                hay |= set(tokens(d.restaurant.name))
            scores[d.id] = sum(w in hay for w in wanted)
        best = max(scores.values(), default=0)
        match = "exact" if best == len(wanted) else "partial" if best else "none"
        dishes = [d for d in dishes if best and scores[d.id] == best]

    safe, blocked = [], []
    for d in dishes:
        (blocked if check_dish(d, diet, allergens) else safe).append(d)
    if not dishes:
        match = "none"

    groups: dict[str, list[_MenuItem]] = defaultdict(list)
    for d in safe:
        groups[d.restaurant_id].append(d)

    likeness = {d.id: _likeness(d, like) for d in safe} if like else {}

    def dish_key(d: _MenuItem):
        if like:
            return (-likeness[d.id], -d.rating, d.price)
        eta = d.prep_minutes + travel[d.restaurant_id]
        return {"price": (d.price, -d.rating), "price_high": (-d.price, -d.rating), "rating_low": (d.rating, d.price), "eta": (eta, -d.rating)}.get(sort, (-d.rating, d.price))

    def group_key(ds: list[_MenuItem]):
        r = ds[0].restaurant
        if like:
            return (-likeness[ds[0].id], -(r.rating + ds[0].rating), r.id)
        return {
            "price": (ds[0].price,), "price_high": (-ds[0].price,), "rating_low": (ds[0].rating,), "eta": (ds[0].prep_minutes + travel[r.id],), "rating": (-r.rating,),
        }.get(sort, (-(r.rating + ds[0].rating),)) + (r.id,)

    ranked = sorted((sorted(ds, key=dish_key) for ds in groups.values()), key=group_key)
    if like:  # three places with the same dish are one idea, not three
        seen: set[str] = set()
        base = lambda ds: ds[0].name.split(" (")[0]  # noqa: E731  "Fish Fry (Large)" is Fish Fry
        fresh = [ds for ds in ranked if not (base(ds) in seen or seen.add(base(ds)))]
        ranked = fresh + [ds for ds in ranked if ds not in fresh]
    hits = []
    for ds in ranked[:limit]:
        distinct = [d for i, d in enumerate(ds) if d.name not in {e.name for e in ds[:i]}]
        hits.append(RestaurantHit(
            **restaurant_out(ds[0].restaurant, user), matching_dishes=len(ds),
            dishes=[dish_out(d, travel[d.restaurant_id], []) for d in distinct[:dishes_per_restaurant]],
        ))

    examples = []
    for d in blocked:
        line = f"{d.name} {'; '.join(r['message'] for r in check_dish(d, diet, allergens, user.diet))}"
        if line not in examples:
            examples.append(line)
    if hits and match == "exact":
        note = "All results are open, deliver to the user and are safe for their diet and allergens."
    elif hits:
        note = ("Nothing matched the whole query. These are only the closest safe options: tell the user what is "
                "missing and let them choose before adding anything.")
    elif blocked:
        note = "Every match clashes with the user's diet or allergens. Explain that and offer from alternatives."
    else:
        note = f"Nothing in {user.city} matches these filters. Say so and offer from alternatives."
    if fixed:
        note = f"Read {', '.join(f'{a!r} as {b!r}' for a, b in fixed.items())}. {note}"
    if unchecked := [a for a in allergens if a not in ALLERGENS]:
        note += f" No menu labels {', '.join(unchecked)}, so that allergy is NOT checked: tell the user to ask the restaurant."
    if shut:
        note = f"{', '.join(shut)} is closed and cannot take orders. {note}"
    alternatives, cuisines = [], []
    if first and not hits:
        if query or cuisine or min_spice or max_spice or min_rating or min_dish_rating:
            near = functools.partial(search, user, diet=diet, exclude_allergens=allergens, max_price=max_price, veg_only=veg_only,
                                     max_eta_minutes=max_eta_minutes, exclude_words=exclude_words, limit=3, dishes_per_restaurant=1, menus=menus,
                                     like=[*wanted, *query_tokens(cuisine or "")] or None)
            alternatives = near(min_spice=min_spice, max_spice=max_spice).restaurants or near().restaurants  # someone who asked for mild still wants mild
        if wanted and not blocked:
            # Say which filter is in the way, so nobody has to search again to find out.
            sold = lambda **f: [h for r in [search(user, query=query, diet=diet, exclude_allergens=allergens,  # noqa: E731
                                                   exclude_words=exclude_words, veg_only=veg_only, limit=3, menus=menus, **f)] if r.match == "exact" for h in r.restaurants]
            limits = dict(min_price=min_price, max_price=max_price, min_rating=min_rating, min_dish_rating=min_dish_rating, max_eta_minutes=max_eta_minutes,
                          min_spice=min_spice, max_spice=max_spice)
            if cuisine and (elsewhere := sold(**limits, sort=sort)):
                alternatives, note = elsewhere, f"Not under {cuisine}, but other restaurants here have it: see alternatives."
            elif any(v is not None for v in limits.values()) and (outside := sold(sort="price")):
                note = (f"It is sold here, but not within these limits: the cheapest safe one is ₹{outside[0].dishes[0].price}. "
                        "Say so, and offer from alternatives.")
            else:
                note += " Other spellings, cuisines or filters will not find it either."
        cuisines = sorted({d.restaurant.cuisine for d in menus})
    applied = {"city": user.city, "diet": diet, "exclude_allergens": allergens, "open_now": True}
    applied |= {k: v for k, v in dict(
        query=query, cuisine=cuisine, veg_only=veg_only, min_price=min_price, max_price=max_price,
        min_rating=min_rating, min_dish_rating=min_dish_rating, max_eta_minutes=max_eta_minutes, min_spice=min_spice, max_spice=max_spice, exclude_words=exclude_words,
    ).items() if v not in (None, "", False, [])}
    return SearchOut(restaurants=hits, match=match, blocked_for_user=len(blocked), blocked_examples=examples[:3],
                     closed_restaurants=shut,
                     alternatives=alternatives, cuisines_available=cuisines,
                     applied=applied, note=note)


def get_menu(user: User, restaurant_id: str, *, only_safe: bool = False, diet: str | None = None,
             exclude_allergens: list[str] | None = None) -> MenuOut:
    diet = stricter_diet(user.diet, diet)
    allergens = {*user.allergens, *(exclude_allergens or [])}
    places, menus = _catalogue()
    r = places.get(restaurant_id.strip().upper())
    if not r:
        raise TwiggyError("RESTAURANT_NOT_FOUND", f"No restaurant with id {restaurant_id[:20]}.", 404)
    dishes = menus[r.id]
    out = RestaurantOut(**restaurant_out(r, user))
    items = [dish_out(d, out.travel_minutes, check_dish(d, diet, allergens, user.diet)) for d in dishes]
    text, redacted = sanitize(r.description)
    note = ""
    if not r.is_open:
        note = f"{r.name} is CLOSED and cannot take orders. Do not offer its dishes; search for another place."
    elif r.city != user.city:
        note = f"{r.name} is in {r.city} and does not deliver to {user.city}. Do not offer its dishes."
    return MenuOut(restaurant=out, deliverable=not note, note=note, description=text,
                   description_redacted=redacted, dishes=[i for i in items if i.safe_for_user or not only_safe])
