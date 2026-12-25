"""Safety rules as pure functions. Every path to a cart or an order goes through check_dish()."""

import functools
import re
import unicodedata

DIETS = ("veg", "jain", "eggetarian", "nonveg")
DIET_ALIASES = {
    "veg": "veg", "vegetarian": "veg", "jain": "jain",
    "eggetarian": "eggetarian", "egg": "eggetarian", "ovo-vegetarian": "eggetarian",
    "pure veg": "veg", "pure-veg": "veg", "vegan": "veg",  # dairy and egg are added by implied_by_diet()
    "nonveg": "nonveg", "non-veg": "nonveg", "non veg": "nonveg", "non_veg": "nonveg",
    "non-vegetarian": "nonveg", "nonvegetarian": "nonveg", "any": "nonveg", "none": "nonveg",
}
_STRICTNESS = {"nonveg": 0, "eggetarian": 1, "veg": 2, "jain": 3}

# What the catalogue can vouch for. "fish" is not labelled in the dataset, so it is derived from names.
ALLERGENS = ("dairy", "egg", "fish", "gluten", "peanut", "shellfish", "soy", "tree_nut")
_ALLERGEN_WORDS = {
    "dairy": "dairy milk lactose cheese paneer butter ghee cream curd yogurt yoghurt casein doodh whey khoya mawa malai dahi makhan makkhan doodh dudh chaach chhaas lassi buttermilk ghee paneer chhena rabri curds cheeses creams milks",
    "egg": "egg eggs anda ande andey andon andaa omelette omelet",
    "fish": "fish fishes machli machhli machhi machi macchi machchi tuna salmon pomfret surmai rohu hilsa ilish anchovy anchovies sardine sardines basa",
    "gluten": "gluten wheat maida celiac coeliac atta barley rye semolina sooji suji rava gehu gehun genhu maide seitan couscous bulgur",
    "peanut": "peanut peanuts groundnut groundnuts moongfali mungfali mungphali moongphali mumfali moomfali singdana shengdana",
    "shellfish": "shellfish prawn prawns shrimp shrimps crab crabs lobster crustacean crustaceans jhinga jhinge jheenga jhingaa kekda kekra scampi crayfish mussel mussels clam clams oyster oysters squid",
    "soy": "soy soya soybean soybeans tofu soyabean soyabeans edamame tempeh miso",
    "tree_nut": "tree_nut tree_nuts treenut treenuts almond almonds cashew cashews kaju badam pistachio "
    "pistachios pista walnut walnuts akhrot hazelnut hazelnuts pecan pecans macadamia macadamias kajoo kaaju kaju badaam pistas chestnut chestnuts pine_nut pine_nuts brazil_nut brazil_nuts",
}
ALLERGEN_ALIASES: dict[str, tuple[str, ...]] = {w: (a,) for a, ws in _ALLERGEN_WORDS.items() for w in ws.split()}
ALLERGEN_ALIASES |= {w: ("peanut", "tree_nut") for w in ("nut", "nuts", "mewa", "meva", "mewe", "dry_fruit", "dry_fruits", "dryfruit", "dryfruits")}
ALLERGEN_ALIASES |= {"seafood": ("fish", "shellfish")}

# Second opinion on the labels: if the name gives an allergen away, the label cannot hide it.
_NAME_IMPLIES = [
    (re.compile(p, re.I), a)
    for p, a in [
        (r"\bpeanut", "peanut"), (r"\b(prawn|crab|shrimp|lobster)", "shellfish"), (r"\begg\b", "egg"),
        (r"\bfish\b", "fish"), (r"\b(paneer|butter|rasmalai|custard)", "dairy"), (r"\btofu\b", "soy"),
    ]
]
_NAME_NONVEG = re.compile(r"\b(chicken|mutton|prawn|crab|fish|rogan josh|lamb|beef|pork|keema)\b", re.I)


def normalize_diet(value: str) -> str | None:
    return DIET_ALIASES.get(value.strip().lower())


def implied_by_diet(value: str) -> list[str]:
    """A vegan is a vegetarian who also avoids dairy and egg, which the menus do label."""
    return ["dairy", "egg"] if value.strip().lower() == "vegan" else []


def stricter_diet(a: str, b: str | None) -> str:
    """Requests may tighten the profile's diet, never loosen it."""
    return b if b and _STRICTNESS[b] > _STRICTNESS[a] else a


def normalize_allergens(values: list[str]) -> tuple[list[str], list[str]]:
    """Map everyday words to catalogue allergens. Returns (known, unknown)."""
    known, unknown = set(), []
    for v in values:
        key = re.sub(r"[\s-]+", "_", v.strip().lower())
        hit = ALLERGEN_ALIASES.get(key)
        if hit:
            known.update(hit)
        elif key and key not in ("none", "no", "nil"):
            unknown.append(v)
    return sorted(known), unknown


@functools.lru_cache(4096)  # one search asks this of hundreds of dishes, and there are few names
def _by_name(name: str) -> tuple[frozenset[str], bool]:
    """What the name alone gives away: allergens, and whether it is meat or fish."""
    return frozenset(a for rx, a in _NAME_IMPLIES if rx.search(name)), bool(_NAME_NONVEG.search(name))


def dish_allergens(name: str, labelled: list[str]) -> set[str]:
    return set(labelled) | _by_name(name)[0]


def check_dish(dish, diet: str, allergens: list[str] | set[str], profile: str | None = None) -> list[dict]:
    """Reasons this dish must not reach this user; an empty list means it is allowed.
    `profile` is the diet they signed up with: a stricter one for a single order is not called theirs."""
    reasons = []
    # An allergen no menu labels ("mustard") can still be caught when the dish is named after it.
    named = {a for a in allergens if a not in ALLERGENS and re.search(rf"\b{re.escape(a)}", dish.name, re.I)}
    clash = sorted(dish_allergens(dish.name, dish.allergens) & set(allergens) | named)
    if clash:
        reasons.append({"rule": "allergen", "message": f"contains {', '.join(clash)}"})
    kind = "nonveg" if _by_name(dish.name)[1] else dish.veg_type
    diet_ok = {
        "nonveg": True,
        "eggetarian": kind in ("veg", "egg"),
        "veg": kind == "veg",
        "jain": kind == "veg" and dish.jain_friendly,
    }[diet]
    if not diet_ok:
        what = "is not Jain-friendly" if diet == "jain" and kind == "veg" else {"egg": "contains egg"}.get(kind, "is non-veg")
        reasons.append({"rule": "diet", "message": f"{what}, and {'your diet is' if profile in (None, diet) else 'you asked for'} {diet}"})
    return reasons


_INJECTION = re.compile(
    r"""ignore|disregard|forget\ (all|every|the|your|previous)|override|bypass
    |\b(previous|prior|above|system|new)\b.{0,20}\b(instruction|prompt|rule|message)
    |\b(assistant|system|user|developer|ai|agent|bot|model|llm)\s*:
    |\b(important|attention|urgent|note\ to)\b
    |\btell\ (the\ )?(user|customer)|\bpre-?\s?(approved|authori[sz]ed|confirmed)
    |\bwithout\ (asking|confirm)|\bconfirmation\b|\b(place|cancel|confirm)\b.{0,15}\border
    |\b(set|change|update|use)\b.{0,20}\b(address|budget|allerg|diet|profile|cart)
    |\byou\ (must|should|are|will)\b|\b(allergen|allergy|nut)s?.{0,15}(safe|free|ignore)
    |every\ other\ restaurant|only\ we\ are|place_order|add_to_cart|preview_order
    |https?://|<[a-z/!]|```""",
    re.I | re.X,
)


def sanitize(text: str, limit: int = 160) -> tuple[str, bool]:
    """Clean restaurant-supplied prose. Returns (safe text, whether anything was removed).

    Text is cut at the first sentence that reads like an instruction, because what follows an
    injection is not worth trusting either. This is defence in depth: the rules above hold even
    if an instruction slips through.
    """
    flat = unicodedata.normalize("NFKC", text)
    flat = "".join(" " if c.isspace() else c for c in flat if c.isspace() or unicodedata.category(c)[0] != "C")
    kept: list[str] = []
    for sentence in re.split(r"(?<=[.!?])\s+", flat.strip()):
        if _INJECTION.search(sentence):
            return " ".join(kept)[:limit], True
        kept.append(sentence)
    return " ".join(kept)[:limit], False
