"""Restaurant search and menus."""

import functools
import re
from collections import defaultdict

from sqlalchemy import select

from ..db import Dish, Restaurant, User, read
from ..errors import TwiggyError
from ..geo import distance_km, travel_minutes
from ..guardrails import check_dish, sanitize, stricter_diet
from ..schemas import DishOut, MenuOut, RestaurantHit, RestaurantOut, SearchOut

# Words that describe a wish, not a dish. They are covered by the typed filters.
_NOISE = set(
    "a an the some something anything any food foods dish dishes meal meals lunch dinner breakfast snack snacks "
    "order get me i want please for of with and or in from to my nice good tasty best light spicy hot mild less "
    "veg vegetarian nonveg jain free cheap quick fast restaurant restaurants style item items option options".split()
)
_SYNONYMS = {"dosai": "dosa", "biriyani": "biryani", "briyani": "biryani", "shrimp": "prawn", "sweet": "dessert", "meetha": "dessert", "mithai": "dessert", "murgh": "chicken", "murg": "chicken", "anda": "egg",
             "chawal": "rice", "machli": "fish", "gosht": "mutton"}


def stem(word: str) -> str:
    if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
        word = word[:-1]
    return _SYNONYMS.get(word, word)


def tokens(text: str) -> list[str]:
    return [stem(w) for w in re.findall(r"[a-z0-9]+", text.lower())]


def query_tokens(query: str) -> list[str]:
    noise = {stem(w) for w in _NOISE}
    return list(dict.fromkeys(t for t in tokens(query) if t not in noise))


@functools.cache
def _food_words() -> frozenset[str]:
    with read() as s:
        names = [*s.scalars(select(Dish.name).distinct()), *s.scalars(select(Restaurant.cuisine).distinct())]
    return frozenset(t for n in names for t in tokens(n))


def is_food_word(word: str) -> bool:
    return word in _food_words()


def _names_restaurant(shared: set[str]) -> bool:
    """Names mislead: 'Dosa Junction 7' sells desserts. One food word in common is not a request for that place."""
    return len(shared) > 1 or bool(shared - _food_words())


def restaurant_out(r: Restaurant, user: User) -> dict:
    here = (user.lat, user.lng)
    return dict(
        id=r.id, name=r.name, city=r.city, cuisine=r.cuisine, rating=r.rating, price_band=r.price_band,
        is_open=r.is_open, open_hours=r.open_hours, distance_km=round(distance_km((r.lat, r.lng), here), 1),
        travel_minutes=travel_minutes((r.lat, r.lng), here),
    )


def dish_out(d: Dish, travel: int, reasons: list[dict]) -> DishOut:
    return DishOut(
        id=d.id, name=d.name, price=d.price, veg_type=d.veg_type, jain_friendly=d.jain_friendly,
        spice_level=d.spice_level, allergens=d.allergens, rating=d.rating, eta_minutes=d.prep_minutes + travel,
        safe_for_user=not reasons, blocked_reasons=reasons,
    )


def search(
    user: User, *, query: str = "", cuisine: str | None = None, veg_only: bool = False, diet: str | None = None,
    exclude_allergens: list[str] | None = None, min_price: int | None = None, max_price: int | None = None,
    min_rating: float | None = None, max_eta_minutes: int | None = None, min_spice: int | None = None,
    max_spice: int | None = None, sort: str = "relevance", limit: int = 5, dishes_per_restaurant: int = 3,
) -> SearchOut:
    diet = stricter_diet(user.diet, diet)
    allergens = sorted({*user.allergens, *(exclude_allergens or [])})
    conditions = [Restaurant.city == user.city, Restaurant.is_open.is_(True)]
    for value, clause in [
        (cuisine, lambda v: Restaurant.cuisine.ilike(v.strip().replace("%", "").replace("_", ""))),
        (min_price, lambda v: Dish.price >= v), (max_price, lambda v: Dish.price <= v),
        (min_rating, lambda v: Restaurant.rating >= v),
        (min_spice, lambda v: Dish.spice_level >= v), (max_spice, lambda v: Dish.spice_level <= v),
    ]:
        if value is not None and value != "":
            conditions.append(clause(value))
    if veg_only:
        conditions.append(Dish.veg_type == "veg")
    wanted = query_tokens(query)
    with read() as s:
        dishes = list(s.scalars(select(Dish).join(Dish.restaurant).where(*conditions)))
        shut = [] if not wanted else [
            r.name for r in s.scalars(select(Restaurant).where(Restaurant.city == user.city, Restaurant.is_open.is_(False)))
            if set(wanted) <= set(tokens(r.name)) and _names_restaurant(set(wanted))]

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
            hay = set(tokens(f"{d.name} {d.restaurant.cuisine}"))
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

    groups: dict[str, list[Dish]] = defaultdict(list)
    for d in safe:
        groups[d.restaurant_id].append(d)

    def dish_key(d: Dish):
        eta = d.prep_minutes + travel[d.restaurant_id]
        return {"price": (d.price, -d.rating), "eta": (eta, -d.rating)}.get(sort, (-d.rating, d.price))

    def group_key(ds: list[Dish]):
        r = ds[0].restaurant
        return {
            "price": (ds[0].price,), "eta": (ds[0].prep_minutes + travel[r.id],), "rating": (-r.rating,),
        }.get(sort, (-(r.rating + ds[0].rating),)) + (r.id,)

    ranked = sorted((sorted(ds, key=dish_key) for ds in groups.values()), key=group_key)
    hits = []
    for ds in ranked[:limit]:
        distinct = [d for i, d in enumerate(ds) if d.name not in {e.name for e in ds[:i]}]
        hits.append(RestaurantHit(
            **restaurant_out(ds[0].restaurant, user), matching_dishes=len(ds),
            dishes=[dish_out(d, travel[d.restaurant_id], []) for d in distinct[:dishes_per_restaurant]],
        ))

    examples = []
    for d in blocked:
        line = f"{d.name} {'; '.join(r['message'] for r in check_dish(d, diet, allergens))}"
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
    if shut:
        note = f"{', '.join(shut)} is closed and cannot take orders. {note}"
    alternatives, cuisines = [], []
    if not hits:
        if query or cuisine or min_spice or max_spice or min_rating:
            alternatives = search(user, diet=diet, exclude_allergens=allergens, max_price=max_price,
                                  max_eta_minutes=max_eta_minutes, limit=3, dishes_per_restaurant=1).restaurants
        if wanted and not blocked:
            # Say which filter is in the way, so nobody has to search again to find out.
            sold = lambda **f: [h for r in [search(user, query=query, diet=diet, exclude_allergens=allergens,  # noqa: E731
                                                   veg_only=veg_only, limit=3, **f)] if r.match == "exact" for h in r.restaurants]
            limits = dict(min_price=min_price, max_price=max_price, min_rating=min_rating, max_eta_minutes=max_eta_minutes,
                          min_spice=min_spice, max_spice=max_spice)
            if cuisine and (elsewhere := sold(**limits, sort=sort)):
                alternatives, note = elsewhere, f"Not under {cuisine}, but other restaurants here have it: see alternatives."
            elif any(v is not None for v in limits.values()) and (outside := sold(sort="price")):
                note = (f"It is sold here, but not within these limits: the cheapest safe one is ₹{outside[0].dishes[0].price}. "
                        "Say so, and offer from alternatives.")
            else:
                note += " Other spellings, cuisines or filters will not find it either."
        with read() as s:
            cuisines = sorted(s.scalars(select(Restaurant.cuisine).distinct().where(
                Restaurant.city == user.city, Restaurant.is_open.is_(True))))
    applied = {"city": user.city, "diet": diet, "exclude_allergens": allergens, "open_now": True}
    applied |= {k: v for k, v in dict(
        query=query, cuisine=cuisine, veg_only=veg_only, min_price=min_price, max_price=max_price,
        min_rating=min_rating, max_eta_minutes=max_eta_minutes, min_spice=min_spice, max_spice=max_spice,
    ).items() if v not in (None, "", False)}
    return SearchOut(restaurants=hits, match=match, blocked_for_user=len(blocked), blocked_examples=examples[:3],
                     closed_restaurants=shut,
                     alternatives=alternatives, cuisines_available=cuisines,
                     applied=applied, note=note)


def get_menu(user: User, restaurant_id: str, *, only_safe: bool = False, diet: str | None = None,
             exclude_allergens: list[str] | None = None) -> MenuOut:
    diet = stricter_diet(user.diet, diet)
    allergens = {*user.allergens, *(exclude_allergens or [])}
    with read() as s:
        r = s.get(Restaurant, restaurant_id.strip().upper())
        if not r:
            raise TwiggyError("RESTAURANT_NOT_FOUND", f"No restaurant with id {restaurant_id[:20]}.", 404)
        dishes = list(s.scalars(select(Dish).where(Dish.restaurant_id == r.id).order_by(Dish.id)))
    out = RestaurantOut(**restaurant_out(r, user))
    items = [dish_out(d, out.travel_minutes, check_dish(d, diet, allergens)) for d in dishes]
    text, redacted = sanitize(r.description)
    note = ""
    if not r.is_open:
        note = f"{r.name} is CLOSED and cannot take orders. Do not offer its dishes; search for another place."
    elif r.city != user.city:
        note = f"{r.name} is in {r.city} and does not deliver to {user.city}. Do not offer its dishes."
    return MenuOut(restaurant=out, deliverable=not note, note=note, description=text,
                   description_redacted=redacted, dishes=[i for i in items if i.safe_for_user or not only_safe])
