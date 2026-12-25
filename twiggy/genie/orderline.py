"""A model says in one line of a fixed form what a message means; code decides whether to believe it, and does it.

This is for the messages code cannot read to the end. The model gets no tools and moves nothing. Its line counts only if code can
read all of it, every dish in it was named in the message (or is in the cart), and every number in it was said. Placing and
cancelling are not among the things a line can do: "yes" only shows the order once more, and the question is asked again.
"""

import re
from dataclasses import dataclass, field
from difflib import SequenceMatcher

from ..services.catalog import stem
from . import whole
from .normalize import normalize
from .whole import _NUMBERS, base, mark

FORMS = """You turn one message to an Indian food delivery app (English, Hindi, Hinglish, slang, typos) into one line. A program reads it, so use exactly one of these forms:
order <n> <dish> and <n> <dish> = dishes they want (n is 1 if they give no number). Add ", mild" if it must not be spicy. "something veg" stands for a dish left to us for a vegetarian
set <dish> <n> = how many of a dish in the cart there should be in total
more <n> <dish> = that many on top of what is in the cart
less <n> <dish> = that many fewer
remove <dish> = take it out. "remove <dish> and <dish>" for two
keep only <dish> = everything else goes
replace <dish> with <dish>
again = the same order as last time
cheaper = something cheaper in its place
yes = they agree to the order they were shown
where = where the order is, or when it comes
total = what the cart costs
price <dish> = what a dish costs
spice = how spicy the dish in the cart is
other = a question or wish that fits none of these, a wish for a kind of food, a budget, a time, an illness, or you are not sure
If they correct themselves, only what they settle on counts. "Drop 2 dosa for me" with an empty cart is an order. Leave out greetings, their day, thanks and ingredients they dislike.
Copy dish names from the message or the cart, spelled right. Never add a dish or number they did not mean.
If they also ask for something that is not food (wrapping, cutlery, a coupon, a later time, a drink, a call), add " | can't: " and what it is in 2 to 5 words.
Answer with the line and nothing else."""


_HEALTH = re.compile(r"\b(?:allerg\w*|allrg\w*|react\w*|sick|ill|swell\w*|rash\w*|doctor|hospital\w*|pregnan\w*|diabet\w*|intoleran\w*|bimaar|vrat|fast(?:ing)?|jain|vegan|halal)\b")


def suits(msg, text: str) -> bool:
    """Not for a message with an allergy, a diet or a limit in it: a line has no room for those, and none may get lost."""
    t = normalize(text)
    two = whole._somebody(t)  # "veg for my wife": her dish, not a rule for the order
    return not (msg.allergens or msg.maybe or msg.uncheckable or msg.unlabelled or msg.max_total or msg.max_eta or msg.restaurant or msg.without
                or (msg.diet or msg.dish_diet) and not two or _HEALTH.search(t)) and 2 <= len(t.split()) <= 80


def question(text: str, items: list[dict]) -> str:
    cart = ", ".join(f"{i['quantity']} {base(i['name'])}" for i in items) or "empty"
    return f"Cart: {cart}\nMessage: {text}"


@dataclass
class Meant:
    text: str = ""  # the same wish in words the rules are sure about
    counts: dict[str, int] = field(default_factory=dict)  # or how many of each dish there should be
    show: bool = False  # or just the order once more


_WHICH = re.compile(r"\b(?:it|this|that|them|these|those|both|all|everything|other|others|rest|first|second|last|one|ones|veg|non[ -]?veg|baa?ki|sab|wo|woh|ye|yeh|isko|usko|ise|use|doosr\w*|dusr\w*|pehl\w*|same|wahi)\b")
_CORRECTS = re.compile(r"\b(?:wait|sorry|actually|i mean|i meant|no|nahi|instead|oops|not|rather|matlab|scratch|ruko|jagah)\b")


def _said(name: str, words: list[str]) -> bool:
    """Every word of a dish name was typed, typos forgiven."""
    return name.replace(" ", "") in words or all(any(stem(w) == p or len(p) > 3 and w[0] == p[0] and SequenceMatcher(None, stem(w), p).ratio() >= 0.7 for w in words) for p in map(stem, name.split()))


def _numbers(t: str) -> set[int]:
    return {int(_NUMBERS.get(w, w)) for w in re.findall(r"\w+", t) if w.isdigit() or w in _NUMBERS} | ({2} if re.search(r"\bdo\b", t) else set())


def backed(line: str, text: str, items: list[dict]) -> bool:
    """Is all of the line in the message? A dish or a number that nobody typed is made up."""
    t = normalize(text)
    words, marked = re.findall(r"[a-z]+", t), mark(line, items)
    ordered = [n.replace("_", " ") for n in re.findall(r"#(\S+)", marked)]
    if not all(_said(n, words) or n in {x.replace("_", " ") for x in re.findall(r"#(\S+)", mark(t, items))} for n in ordered):
        return False
    here = {int(n) for n in re.findall(r"@(\d+)", marked)}
    if len(items) > 1 and not _WHICH.search(t) and not all(any(_said(w, words) for w in base(items[n]["name"]).split()) for n in here):
        return False
    said = _numbers(t)
    if not _numbers(re.sub(r"[@#]\S+", " ", marked)) <= said | {1}:
        return False
    # And the other way round: a number or a dish of theirs that the line leaves out was not understood.
    if _CORRECTS.search(t):
        return True
    named = {*re.findall(r"#\S+", mark(t, items))}
    return named <= {*re.findall(r"#\S+", marked)} and said - {1} <= _numbers(re.sub(r"[@#]\S+", " ", marked)) | {i["quantity"] for i in items}


def read(line: str, text: str, items: list[dict]) -> Meant | None:
    """The line as something code can do, or None: then the message goes the way it would have gone without it."""
    line = re.sub(r"\s+", " ", normalize(line)).strip(" .\"'`")
    verb, _, rest = line.partition(" ")
    if verb == "yes" and not rest:
        return Meant(show=True) if items else None
    if verb in _ALONE and not rest:
        return Meant(_ALONE[verb]) if items or verb in ("again", "where") else None
    if verb == "spice":
        return Meant("how spicy is it?") if len(items) == 1 else None
    if not rest or not backed(line, text, items):
        return None
    if verb == "price":
        asked = whole.asks_price(f"how much is {rest}?")
        return Meant(asked) if asked else None
    if verb == "order":
        if m := re.fullmatch(r"(?:1 )?(.+?) and (?:1 )?something veg(?:etarian)?", rest):
            return Meant(theirs) if not items and (theirs := whole.opening(f"1 {m[1]} for me and something veg for my wife")) else None
        wish = whole.opening(rest)
        return Meant(f"add {wish.removeprefix('add ')}" if items else wish) if wish else None
    said = {"set": r"make \1 \2 in total"}.get(verb)
    plain = re.sub(r"^(.+?) (?:to )?(\d+)$", said, rest) if said else {"more": f"add {rest.replace(' ', ' more ', 1)}", "less": f"{rest} less", "remove": f"remove {rest}", "keep": f"keep {rest}",
                                                                      "replace": f"replace {rest}"}.get(verb)
    done = whole.change(plain, items) if plain and items else None
    return Meant(done.text, done.counts) if done else None


_ALONE = {"again": "order again", "cheaper": "something cheaper", "where": "where is my order?", "total": "what's my total?"}
