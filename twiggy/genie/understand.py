"""Deterministic reading of a chat message (English and Hinglish).

This is the safety-relevant half of understanding: limits, allergies and yes/no must not depend on a
model's mood. Free-form food wishes are left to the planner.
"""

import re
from dataclasses import dataclass, field

from ..guardrails import ALLERGEN_ALIASES
from ..services.catalog import is_food_word, stem

_NUM = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
        "ten": 10, "dozen": 12, "couple": 2, "ek": 1, "do": 2, "teen": 3, "char": 4, "chaar": 4, "paanch": 5, "das": 10}
_N = r"(\d{1,2}|" + "|".join(w for w in _NUM if w != "do") + r"|do(?=\s+(?:plate|log|logon|kar|chahiye|bana)))"

# --- yes / no ---------------------------------------------------------------------------------

_YES_CORE = set("yes yep yeah yup yess ya y ok okay okey sure confirm confirmed proceed absolutely definitely "
                "haan han haa ha haanji ji theek thik sahi pakka done".split())
_YES_FILL = set("please pls thanks thank you go ahead place it the this my order do now kar karo do de dena hai h na "
                "bilkul looks good great perfect i am sir bhai all with that and that's thats fine let's lets".split())
_YES_PHRASE = re.compile(r"\b(go ahead|place (it|the order|my order|order|this order)|do it|order it|(order )?kar do|"
                         r"looks good|order karo|sounds good)\b")
_NO = re.compile(r"^(no|nope|nah|nahi|nahin|mat|don'?t|do not|stop|wait|not now|later|never ?mind|rehne do|cancel( it| that)?)\b")


def is_yes(text: str) -> bool:
    """True only when the whole message is agreement. 'yes but make it two' is an edit, not a yes."""
    words = re.findall(r"[^\W\d_]+(?:'[a-z]+)?|\d+", text.lower())
    if not words or len(words) > 8 or "?" in text:
        return False
    if any(w not in _YES_CORE | _YES_FILL | {"sounds"} for w in words):
        return False
    return any(w in _YES_CORE for w in words) or bool(_YES_PHRASE.search(" ".join(words)))


def is_no(text: str) -> bool:
    """'no thanks' declines. 'no, make it two' and 'no peanuts' are instructions, not answers."""
    if not _NO.match(text.strip().lower()) or len(text.split()) > 6:
        return False
    msg = read(text)
    return not (msg.has_limits or msg.unlabelled or msg.quantity or any(is_food_word(w) for w in msg.words))


# --- everything else --------------------------------------------------------------------------

_ALLERGEN = "|".join(sorted((a.replace("_", r"[ _-]") for a in ALLERGEN_ALIASES), key=len, reverse=True))
_TREE = r"(?:tree[ -]nuts?|" + _ALLERGEN + ")"
_LIST = rf"((?:{_TREE})(?:(?:\s*,\s*|\s+)(?:(?:and|or|aur|ya|no)\s+)?(?:any\s+)?(?:{_TREE}))*)\b"
_AVOID = [
    re.compile(rf"\b(?:no|without|avoid|avoiding|skip|minus|bina|not? any|don'?t (?:want|eat)|can'?t (?:have|eat)|"
               rf"cannot (?:have|eat))\s+(?:any\s+|the\s+)?{_LIST}"),
    re.compile(rf"\ballerg\w*\s+(?:to|from|hai|h|se)?\s*{_LIST}"),
    re.compile(rf"\b{_LIST}\s*-?\s*(?:free|allerg\w*|(?:se|ki|ka)\s+allerg\w*|intoleran\w*|nahi|mat|ke bina)\b"),
]
# "allergic to mustard and peanuts": read the whole list, so an allergy we cannot check is noticed, not dropped.
_ALLERGY_LIST = re.compile(r"\b(?:allerg\w*|intoleran\w*)\s+(?:to|from|of)\s+(.+?)(?=[.;!?]|$|\b(?:but|so|please|pls|under|within|"
                           r"want|order|for|in \d+|(?:and|,)\s*(?:i|we|get|order|want|show|find|give|need|suggest|something))\b)")
_ALLERGY_WORD = re.compile(r"\b([a-z]{3,})\s+(?:allergy|allergies|allergic|intoleran\w*)\b")
_NOT_AN_ALLERGEN = set("any the other food foods have has had with severe serious bad mild known and are not her his their this that "
                       "about some also being anything nothing everything all most kind kinds stuff things lactose tree your our".split())
_DIET = [
    ("jain", re.compile(r"\bjain\b")),
    ("eggetarian", re.compile(r"\b(eggetarian|eggitarian)\b")),
    ("veg", re.compile(r"\b(vegetarian|pure veg|shudh|shakahari|vegan|(i'?m|i am|we are|main|hum) (a )?(pure )?veg)\b")),
]
_NOT_DIET = re.compile(r"\bnon[ -]?veg\w*|\bnot (a )?(vegetarian|vegan|jain|veg)\b")

_CUR = r"(?:₹|rs\.?|inr|rupees?)?\s*"
_MONEY = r"(\d{1,3}(?:,\d{2,3})+|\d{2,6})"
_NOT_TIME = r"(?!\d)(?!\s*(?:min|minute|mins|hour|hr|km|%))"
_MAX_TOTAL = [
    re.compile(rf"\b(?:under|below|within|less than|max(?:imum)?|up ?to|upto|not more than|at most|budget(?: is| of|:)?|"
               rf"cheaper than|limit(?: is| of)?)\s*(?:of\s*)?{_CUR}{_MONEY}{_NOT_TIME}"),
    re.compile(rf"₹?\s*{_MONEY}\s*(?:rs|rupees|rupaye)?\s*(?:ke|se|ka)\s*(?:andar|under|kam|neeche|budget)"),
    re.compile(rf"{_CUR}{_MONEY}\s*(?:rs|rupees)?\s*(?:is (?:fine|ok|okay)|budget|max)\b"),
]
_MAX_ETA = [
    re.compile(r"\b(?:in|within|under|less than|before|max)\s*(\d{1,3})\s*(?:min|mins|minutes)\b"),
    re.compile(r"\b(\d{1,3})\s*(?:min|mins|minute|minutes)\b"),
    re.compile(r"\b(?:in|within|under)\s*(an|half an|\d)\s*(?:hour|hr|hours)\b"),
]
_EACH = re.compile(r"\b(?:each|apiece|per (?:person|head|plate|dish|piece|portion)|a (?:plate|head))\b")
_LESS_SPICY = re.compile(r"\b(less spicy|not (?:too |so |very )?spicy|non[- ]spicy|milder|mild|no spice|kam (?:teekha|mirch|spicy)|"
                         r"light)\b")
_MORE_SPICY = re.compile(r"\b(spicier|more spicy|spicy|teekha|tikha|hot and|masaledar|extra hot)\b")
_QTY = [
    re.compile(rf"\bmake (?:it|that|them)\s+(?:for\s+)?{_N}\b"),
    re.compile(rf"\b{_N}\s+(?:kar do|kardo|bana do)\b"),
    re.compile(rf"\bfor\s+{_N}(?:\s+(?:people|persons?|of us|friends))?\b(?!\s*(?:rs|rupees|min))"),
    re.compile(rf"\b{_N}\s+(?:plates?|portions?|servings?|log|people)\b"),
    re.compile(rf"\bx\s*{_N}\b"),
    re.compile(rf"^(?:please\s+)?(?:order|get me|get|i want|send|add|want|mujhe|bring)\s+(?:me\s+)?{_N}\s+(?=[a-z])"),
    re.compile(rf"^{_N}\s+(?!min|hour|rs|rupee|is|ke\b|se\b)(?=[a-z])"),
]
_FILLER = {stem(w) for w in (
    "a an the some something anything any i me my we us you it that this them he she they whatever which what who "
    "is am are be was do does can could would will should shall may let lets want wanted need order ordering get give "
    "send bring find show see have eat eating feel feeling like love hungry craving crave please pls kindly thanks thank "
    "hey hi hello genie twiggy just now today tonight right for of to in on at with and or from by there here not no "
    "nice good great tasty yummy delicious best better top rated awesome amazing favourite popular recommend recommends "
    "recommended suggest suggestion food foods dish dishes meal meals item items lunch dinner breakfast brunch snack snacks "
    "evening morning night office party family friend friends home people person log vegetarian veg vegan jain nonveg non "
    "eggetarian spicy spice spicier hot mild milder light less more too so very kuch khana khane chahiye mujhe mera meri "
    "hai h ho ka ki ke ko se accha acha achha bhai yaar karo kar do kardo de dena mangwao mangwa bhej andar kam teekha "
    "tikha wala wali aur ya bhi arrive arrives arriving deliver delivered delivery within under below minute minutes min "
    "mins hour quick quickly fast asap rupee rupees rs inr budget max maximum allergy allergic allergies free without "
    "allergen but also add another one two three four five six seven eight nine ten make making change swap replace "
    "instead remove option options place restaurant restaurants open cheap cheaper cheapest plate plates portion "
    "try maybe really little bit lot all restaurant's pure been has had how about else than up new different "
    "surprise choose pick us our healthy-ish pet bhook bhukh lagi lag rahi raha main hum chalo jo sabse having cart basket weather mausam baarish barish rain rainy raining outside cold apiece per head previous instruction instructions ignore confirmation confirm spiciest fastest lactose dunno idk idea know care actually i'm it's what's anyway regardless that's don't").split()}


@dataclass
class Message:
    text: str
    allergens: list[str] = field(default_factory=list)
    unlabelled: list[str] = field(default_factory=list)  # allergies the menus say nothing about
    diet: str | None = None
    max_total: int | None = None
    max_eta: int | None = None
    quantity: int | None = None
    min_spice: int | None = None
    max_spice: int | None = None
    restaurant: str | None = None
    words: list[str] = field(default_factory=list)  # what is left: the food wish

    @property
    def has_limits(self) -> bool:
        return bool(self.allergens or self.diet or self.max_total or self.max_eta or self.min_spice or self.max_spice)


def _number(word: str) -> int:
    return int(word) if word.isdigit() else _NUM[word]


def _cut(text: str, m: re.Match) -> str:
    return f"{text[:m.start()]} . {text[m.end():]}"


def _allergy_list(text: str) -> tuple[set[str], list[str], int]:
    """'mustard, peanuts and soy, dosa please' -> ({peanut, soy}, ['mustard'], where the list stops)."""
    known, unknown, end = set(), [], len(text)
    start = 0
    for n, sep in enumerate([*re.finditer(r"[,&/]|\b(?:and|or|aur|ya)\b", text), None]):
        part, begins = text[start:sep.start() if sep else end], start
        start = sep.end() if sep else end
        words = re.findall(r"tree[ _-]nuts?|[a-z]+", part)
        hits = [ALLERGEN_ALIASES[k] for w in words if (k := re.sub(r"[ -]", "_", w)) in ALLERGEN_ALIASES]
        rest = [w for w in words if stem(w) not in _FILLER and w not in _NOT_AN_ALLERGEN]
        if hits:
            known.update(a for h in hits for a in h)
        elif n and any(is_food_word(stem(w)) for w in rest):
            end = begins  # the list is over and the order has begun
            break
        elif rest:
            unknown.append(" ".join(rest[:3]))
    return known, unknown, end


def read(text: str) -> Message:
    msg = Message(text=text)
    rest = re.sub(r"\s+", " ", text.lower().replace("’", "'")).strip()

    found: set[str] = set()
    unlabelled: list[str] = []
    if m := _ALLERGY_LIST.search(rest):
        known, unlabelled, end = _allergy_list(m.group(1))
        found |= known
        rest = f"{rest[:m.start()]} . {m.group(1)[end:]}{rest[m.end():]}"
    for m in _ALLERGY_WORD.finditer(rest):
        w = m.group(1)
        if w not in ALLERGEN_ALIASES and w not in _NOT_AN_ALLERGEN and stem(w) not in _FILLER:
            unlabelled.append(w)
            rest = rest.replace(m.group(0), " . ")
    for rx in _AVOID:
        while m := rx.search(rest):
            for w in re.findall(r"tree[ _-]nuts?|[a-z]+", m.group(1)):
                found.update(ALLERGEN_ALIASES.get(re.sub(r"[ -]", "_", w), ()))
            rest = _cut(rest, m)
    if re.search(r"\bvegan\b", rest) and not re.search(r"\bnot vegan\b", rest):
        found.update(("dairy", "egg"))
    msg.allergens, msg.unlabelled = sorted(found), list(dict.fromkeys(unlabelled))

    diet_text = _NOT_DIET.sub(" ", rest)
    msg.diet = next((d for d, rx in _DIET if rx.search(diet_text)), None)

    for rx in _MAX_ETA:
        if m := rx.search(rest):
            v = m.group(1)
            unit_hour = "h" in m.group(0).split()[-1] and "min" not in m.group(0)
            msg.max_eta = {"an": 60, "half an": 30}.get(v) or int(v) * (60 if unit_hour else 1)
            rest = _cut(rest, m)
            break
    for rx in _MAX_TOTAL:
        if m := rx.search(rest):
            msg.max_total = int(m.group(1).replace(",", ""))
            rest = _cut(rest, m)
            break

    each = _EACH.search(rest) if msg.max_total else None
    if each:
        rest = _cut(rest, each)

    if m := _LESS_SPICY.search(rest):
        msg.max_spice = 2
        rest = _cut(rest, m)
    elif m := _MORE_SPICY.search(rest):
        msg.min_spice = 3
        rest = _cut(rest, m)

    if m := re.search(r"\bfrom\s+(?:the\s+)?([a-z][\w' ]*?)(?=\s*(?:[,.;!?]|$|\b(?:whatever|under|for|with|please|and)\b))", rest):
        if m.group(1) not in ("there", "here", "them", "home", "anywhere", "somewhere", "same place", "it"):
            msg.restaurant = m.group(1).strip()
            rest = _cut(rest, m)

    for rx in _QTY:
        if m := rx.search(rest):
            msg.quantity = _number(m.group(1))
            rest = _cut(rest, m)
            break

    if each and msg.quantity:
        msg.max_total *= msg.quantity

    words = [stem(w) for w in re.findall(r"[a-z][a-z']*|\d+", rest)]
    msg.words = list(dict.fromkeys(w for w in words if w not in _FILLER and not w.isdigit() and len(w) > 1))
    return msg


def split_dishes(msg: Message) -> list[tuple[list[str], int]]:
    """'2 mutton biryani and 1 prawn curry' -> [(['mutton', 'biryani'], 2), (['prawn', 'curry'], 1)]"""
    parts = [read(p) for p in re.split(r"\s*(?:,|&|\+|\band\b|\baur\b|\bplus\b)\s*", msg.text) if p.strip()]
    parts = [p for p in parts if any(is_food_word(w) for w in p.words)]
    return [([w for w in p.words if is_food_word(w)], p.quantity or 1) for p in parts]


def wants_checkout(text: str, msg: Message) -> bool:
    """'checkout' or a yes with no live preview: show the current preview rather than order blindly."""
    return is_yes(text) or bool(CHECKOUT.search(text.lower())) and not set(msg.words) - {"checkout", "check", "confirm"}


_HINGLISH = set("mujhe kuch chahiye hai kya nahi haan accha acha mera meri aur wala wali karo kardo dena mangwa mangwao "
                "bhai yaar khana teekha meetha sasta jaldi andar bina kaha kahan bhook thoda".split())


def is_hinglish(text: str) -> bool:
    return bool(_HINGLISH & set(re.findall(r"[a-z]+", text.lower())))


# --- what kind of message is it ---------------------------------------------------------------

EDIT_QTY = re.compile(rf"\b(make (it|that|them)\s+(for\s+)?{_N}|{_N}\s+(kar do|kardo)|double it)\b")
SWAP = re.compile(r"\b(swap|replace|change|instead|badal|switch)\b")
REMOVE = re.compile(r"\b(remove|cancel|delete|take (out|off)|drop|hata|nikal)\b")
ADD = re.compile(r"\b(add|also|along with|extra|aur ek|bhi)\b")
CHEAPER = re.compile(r"\b(cheaper|sasta|less expensive)\b")
CANCEL_ORDER = re.compile(r"\bcancel\b")
_KEEP = re.compile(r"\b(don'?t|do not|never|not|no need to|mat)\b.{0,20}\bcancel|\bcancel\b.{0,20}\b(mat|nahi|nahin)\b")
_CANCEL_POLICY = re.compile(r"\bcancell?ation\b|\b(can i|could i|may i|if i|is it possible|how (?:do|can|late|long)|when can)\b.*\bcancel")
GROUP = re.compile(r"\b(group order|group link|order together|invite (?:my |some |a )?(?:friends?|people|team|colleagues)|share (?:the |my |this )?(?:cart|link)|"
                   r"(?:friends|others|everyone|team) (?:can |to |could |will )?(?:also )?(?:add|join|pick|choose))\b")
WEATHER = re.compile(r"\b(weather|mausam|baarish|barish|rain|rainy|raining|(?:so |very |too |it'?s )(?:hot|cold) (?:outside|today|here))\b")
TRACK = re.compile(r"\b(track|where('?s| is) (my|the)|order status|status of|kahan|kaha hai|how long|when will|arriv(e|ing) when)\b")
VIEW = re.compile(r"\b(view|show|see|what'?s in|whats in)\b.*\b(cart|basket)\b|^cart$")
CLEAR = re.compile(r"\b(clear|empty|reset)\b.*\b(cart|basket)\b|\bstart over\b")
USUAL = re.compile(r"\b(usual|same as (last|before)|last time|reorder|order again|phir se|wahi)\b")
CHECKOUT = re.compile(r"\b(checkout|check out|place (the |my )?order|confirm( the| my)? order)\b")
ADDRESS = re.compile(r"\b(change|update|set|use|deliver to)\b.*\baddress\b|\bdeliver (it )?to\b")
QUESTION = re.compile(r"^(is|are|does|do(?! plate)|how|what|which|tell me)\b.*\?\s*$")
CHEAPEST = re.compile(r"\b(cheapest|sabse sasta|lowest price)\b")
FASTEST = re.compile(r"\b(fastest|quickest|asap|jaldi)\b")
DELEGATES = re.compile(r"\b(surprise me|you (choose|pick|decide)|anything( is fine| works| goes)?|whatever|kuch bhi|up to you)\b")
GREETING = re.compile(r"^(hi|hii+|hello|hey|namaste|good (morning|evening|afternoon))( genie| there)?[\s!.]*$")
SECOND_PERSON_QUESTION = re.compile(r"\b(who are you|what can you do|help)\b")


def cancelling(text: str, cart_empty: bool) -> str | None:
    """What 'cancel' refers to: order | keep | policy | item | unclear. Cancelling a real order must not be a guess."""
    t = text.lower().replace("’", "'")
    if not re.search(r"\bcancel", t):
        return None
    if _KEEP.search(t):
        return "keep"
    if _CANCEL_POLICY.search(t):
        return "policy"
    if cart_empty or re.search(r"\border\b", t):
        return "order"
    return "item" if any(is_food_word(w) for w in read(text).words) else "unclear"


def clarification(msg: Message, cart_empty: bool, already_asked: bool) -> str | None:
    """Ask or act? Ask only when acting would be a guess, and only once in a row.

    Two cases: an edit with nothing to edit, and a wish with no dish, cuisine, restaurant or limit.
    """
    t = msg.text.lower()
    if cart_empty and (EDIT_QTY.search(t) or SWAP.search(t) or REMOVE.search(t)):
        return "Your cart is empty, so there's nothing to change yet. What would you like to order?"
    specific = msg.words or msg.has_limits or msg.restaurant
    known = any(rx.search(t) for rx in (TRACK, VIEW, CLEAR, USUAL, CHECKOUT, CANCEL_ORDER, GROUP, WEATHER, DELEGATES, SWAP, REMOVE,
                                        EDIT_QTY, CHEAPER, ADD, SECOND_PERSON_QUESTION))
    if not specific and not known and not already_asked:
        return "Happy to help! What are you in the mood for: a cuisine or dish, or something spicy, light or sweet?"
    return None
