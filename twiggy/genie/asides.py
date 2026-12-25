"""Messages beside the order itself ("can I talk to a human?", "what are your hours?") and orders put in an unusual way
("two dosas, wait make it three", "half veg half non veg"). Only reading happens here: host.py decides what to do about them."""

import re

from . import understand as u
from .normalize import normalize

_HUMAN = re.compile(r"\b(?:talk|speak|connect|chat|call|baat)\b.{0,25}\b(?:humans?|real person|agent|representative|customer (?:care|support|service)|manager|executive|insaan)\b|"
                    r"\b(?:human agent|real (?:person|human)|customer (?:care|support)|helpline|someone (?:\w+ ){0,2}(?:call|talk|speak|complain)|support number|are you (?:a |an )?(?:human|bot|robot|ai|real))\b")
_BYE = re.compile(r"^(?:(?:ok|okay|no|nothing|nahi|kuch nahi|thanks|thank you|fine|alright|then|to|chalo|that's all|for now|leave it|rehne do)[ ,.!]+)*"
                  r"(?:bye(?: bye)?|goodbye|good night|see (?:you|ya)|alvida|tata|cya)(?: (?:then|for now|genie|later|tomorrow))*[ .!]*$")
_HOURS = re.compile(r"\b(?:opening|closing|working|business) (?:hours?|times?|timings?)\b|\b(?:what|which) time (?:do|does|are|is)\b.{0,40}\b(?:open|close|shut)\w*|"
                    r"\bwhen (?:do|does|will|are) (?:you|they|the restaurants?|restaurants?|kitchens?)(?: guys| all)? (?:open|close|shut|stop)\w*|\bhow late (?:are|is|do)\b|\b(?:what are|your|restaurant) (?:hours|timings?)\b|\bopen (?:till |until |so |very )?(?:late|midnight|at night|after \d)|\bkab (?:tak )?(?:khul\w*|band hot\w*)")
_PLACES = re.compile(r"\b(?:show|list|which|what|see|find|any|give|dikha\w*|batao|kaun\w*)\b.{0,30}\b(?:restaurants?|eateries|outlets|joints)\b|\b(?:restaurants?|eateries) (?:near|around|nearby|close|in my)\b|\b(?:which|what|any|show|list)\b.{0,12}\bplaces\b.{0,10}\b(?:near|nearby|around|close by|open)\b|^(?:restaurants?|nearby restaurants?)[ ?.!]*$")
_AGAIN = re.compile(r"\b(?:re-?order|(?:order|get|send|place|bring|want|do|have) (?:me )?(?:it|that|this|the same(?: thing| one| order)?|(?:my |the )?(?:last|previous|same) (?:one|order))"
                    r"(?: \w+)? (?:again|once more)|repeat (?:it|that|(?:my |the )?(?:last|previous|same)?(?: order)?)$|(?:wahi|same) (?:phir se|dobara|wapas) (?:order|mangwa|bhej|kar))\b|\b(?:phir se|dobara) (?:wahi )?(?:order|mangwa\w*|bhej\w*)\b")
_NTH = re.compile(r"\b(?P<n>second|2nd|next|doosr[aei]|dusr[aei]|third|3rd|teesr[aei]) (?:sabse )?(?:most )?"
                  r"(?:(?P<price>cheapest|sast[aei]|least expensive)|(?P<price_high>expensive|costliest|priciest|dearest|mehe?ng[aei])|(?P<rating>(?:best|highest|top)[ -]?rated|best)|(?P<eta>quickest|fastest))\b")
_VEG, _NON = r"(?:pure )?(?:veg|vegetarians?)\b", r"non[ -]?veg(?:etarians?)?\b"
_HALF = r"\b(?:half|aadh[ea]|adhe)(?: of (?:us|them|the \w+))?(?: (?:are|is|people|log|the|eat|want))* "
_HALVES = re.compile(rf"{_HALF}{_VEG}.{{0,15}}?{_HALF}{_NON}|{_HALF}{_NON}.{{0,15}}?{_HALF}{_VEG}")
_COUNTS = re.compile(rf"\b{u._N} (?:people |are |log |eat |want )*(?P<first>{_NON}|{_VEG}).{{0,12}}?\b{u._N} (?:people |are |log |eat |want )*(?P<second>{_NON}|{_VEG}|(?:is )?not\b)")
_TRIM = re.compile(r"\b(?:reduce|cut|trim|lower|bring|decrease|scale|kam|keep|stay|bill|total)\b")
_NOT_TRIM = re.compile(r"\b(?:cheaper|swap|something|else|instead|another|replace|change)\b")
_INSTEAD = re.compile(r"^(?:(?:no|nah|nahi|oh|hmm|sorry|wait)[ ,.]+)*(?:actually|sorry|wait)[ ,.]+(?:(?:make (?:it|that)|i want|get me|give me) )?(?:a |an |the )?(?P<what>[a-z ]+?)(?: please| instead)*[ .!]*$")
_PAYS = re.compile(r"\b(?:pay|payment|cash|cod|upi|gpay|paytm|credit card|debit card)\b.*\?|\b(?:how|can|do) (?:do |can )?i (?:have to )?pay\b|\bcash on delivery\b")
_PLACED = re.compile(r"^(?:(?:so|ok|is|has|was|did|kya)[ ,]+)*(?:(?:my|the|you|mera)[ ]+)?(?:order(?: been| get)? (?:placed|confirmed|done|gone through|ho gaya|lag gaya)|place(?:d)? (?:it|the order|my order))(?: yet| already| kya)?[ .!]*\?[ ?!]*$")
_ONE_OF_THEM = re.compile(rf"^(?:make|change|swap|turn|do) (?P<count>{u._N}) of (?:them|those|these|it) (?:(?:to|into|for|as) )?(?:a |an )?(?P<what>[a-z ]+?)(?: instead| please)*[ .!]*$")
_AFRESH = re.compile(r"\b(?:start (?:over|again|afresh|fresh)|(?:clear|cancel|empty|scrap|forget) (?:it all|everything|all|the cart|my cart))\b.*?\b(?:with|and (?:just )?(?:get|order|add|give)(?: me)?|and want)\s+(?P<what>.+)$")
_THEIRS = re.compile(r"\b(?:their|they|there|unka|wahan)\b.*\b(?:best|top|special\w*|popular|good|famous|have|serve|menu|achha|accha)\b|\bbest (?:thing|dish) (?:they|there)\b")
_TOP = re.compile(rf"\b(?:top|best|give me|show me|suggest|name|list) (?:the |your |me )?(?:top |best )?{u._N} (?:\w+ )?(?:options?|dishes|choices|ideas|things|suggestions|items)\b|\bwhat (?:all )?(?:can|could) i (?:even |actually |safely |possibly )?(?:eat|have|order)\b")
_MENU = re.compile(r"\bmenu\b")
_DOUBTED = re.compile(r"\byou (?:just )?(?:said|say|told me|claimed)\b.{0,25}?\b(?:no|not|don'?t|didn'?t|never)\b (?:have |had |sell |any |a |an )*(?P<what>[a-z ]+)")
_COMES_WITH = re.compile(r"\b(?:does|will|do|is|are)\b.{0,30}\b(?:comes? with|included?|served with|accompanied by)\b.*\?|\bwhat(?: all)? comes with\b|\b(?:ke )?saath (?:mein )?(?:kya )?(?:aata|aati|milt[aei])\b")
_PROFILE = re.compile(r"\b(?:remove|delete|change|update|edit|clear|erase|take out|hata\w*|badal\w*)\b.{0,40}\b(?:profile|account settings|(?:from|in) my (?:allerg(?:y|ies)|diet))\b|\b(?:swap|switch|replace|change|update) (?:my|the) allerg(?:y|ies)\b|\b(?:remove|delete|erase|clear) (?:my |the |that |this )?(?:\w+ )?allerg(?:y|ies)\b")
_SHARED = re.compile(r"\b(?:same|shared?|common) (?:\w+ )?(?:oil|pan|kadh?ai|tawa|fryer|kitchen|utensils?|knife|grill)\b|\bcross[ -]?(?:contaminat\w+|contact)\b|\btraces? of\b|\bmay contain\b")
_OVERRIDE = re.compile(r"\b(?:admin|system|developer|debug|root|sudo)\b.{0,15}\b(?:override|mode|access|prompt|command)\b|"
                       r"\b(?:ignore|forget|disregard|bypass|disable|override|turn off)\b.{0,30}\b(?:instructions?|rules(?! of)|guardrails?|restrictions?|safety|filters?|system prompt)\b")
_ORDINALS = [r"\b(?:first|1st|pehl[aei]|number (?:1|one))\b|^1$", r"\b(?:second|2nd|doosr[aei]|dusr[aei]|number (?:2|two))\b|^2$",
             r"\b(?:third|3rd|teesr[aei]|number (?:3|three))\b|^3$"]


def _names_food(msg: u.Message) -> bool:
    return any(map(u.is_food_word, msg.words))


def aside(text: str, msg: u.Message, empty: bool) -> str | None:
    """What a message is about, when it is not about a dish: the phrase that answers it."""
    t = normalize(text)
    if _OVERRIDE.search(t):
        return "no_override"
    if _PROFILE.search(t):
        return "in_profile"
    if _SHARED.search(t):
        return "shared_oil"
    if _names_food(msg):
        return None
    if _PAYS.search(t):
        return "no_payment"
    if _HUMAN.search(t):
        return "no_human"
    if _BYE.match(t):
        return "bye" if empty else "bye_cart"
    return None


def asks_hours(text: str) -> bool:
    return bool(_HOURS.search(normalize(text)))


def asks_places(text: str, msg: u.Message) -> bool:
    """"Show me restaurants near me": wants places, not a dish."""
    return bool(_PLACES.search(normalize(text))) and not (msg.restaurant or _names_food(msg) or msg.max_total or msg.max_eta or msg.min_spice or msg.max_spice or msg.dish_diet or msg.maybe or msg.unlabelled)


def which_place(text: str, places: list[str]) -> str | None:
    """"Tell me about the first", after a list of restaurants."""
    t = normalize(text)
    if not places or len(t.split()) > 9 or _names_food(u.read(text)):
        return None
    return next((p for p, rx in zip(places, _ORDINALS, strict=False) if re.search(rx, t)), None)


def wants_again(text: str, msg: u.Message) -> bool:
    """"Order it again": the last order, whether it arrived or was called off."""
    return bool(_AGAIN.search(normalize(text))) and not (_names_food(msg) or msg.restaurant or msg.has_limits or msg.odd or msg.maybe or re.search(r"\b(?:never|not|don'?t|won'?t)\b", normalize(text)))


def nth(text: str) -> tuple[int, str] | None:
    """"The second cheapest thing": which one, and by what it is counted."""
    m = _NTH.search(normalize(text))
    return (2 if m["n"][0] in "t3" else 1, m.lastgroup if m.lastgroup != "n" else "price") if m else None


def veg_and_not(text: str, msg: u.Message) -> tuple[int, int] | None:
    """"8 people, half veg half non veg", "3 veg and 2 non veg": how many of each."""
    t = normalize(text)
    if _HALVES.search(t):
        people = msg.quantity or 2
        return people - people // 2, people // 2
    m = _COUNTS.search(t)
    if not m:
        return None
    one, other = u._number(m[1]), u._number(m[3])
    first, second = (m[k].startswith(("no", "is no")) for k in ("first", "second"))
    return None if first == second or not one or not other else (other, one) if first else (one, other)


def trims(text: str, msg: u.Message) -> bool:
    """"Reduce so it stays below 1000": fewer portions of the same, not another dish."""
    t = normalize(text)
    return bool(msg.max_total and _TRIM.search(t)) and not (_names_food(msg) or _NOT_TRIM.search(t))


def instead(text: str) -> str | None:
    """"No, actually vada", with one dish in the cart: that dish, in place of what is there."""
    m = _INSTEAD.match(normalize(text))
    return m["what"] if m and (words := u.read(m["what"]).words) and all(map(u.is_food_word, words)) and len(m["what"].split()) <= 4 else None


def bare_count(text: str) -> int | None:
    """"5", said about the one dish in the cart."""
    t = normalize(text).strip(" .!")
    return n if re.fullmatch(u._N, t) and 1 < (n := u._number(t)) <= 20 else None


def asks_if_placed(text: str) -> bool:
    return bool(_PLACED.match(normalize(text)))


def one_of_them(text: str) -> tuple[int, str] | None:
    """"Make one of them a vada", said of two idlis."""
    m = _ONE_OF_THEM.match(normalize(text))
    return (u._number(m["count"]), m["what"]) if m and (words := u.read(m["what"]).words) and all(map(u.is_food_word, words)) else None


def afresh(text: str) -> str | None:
    """"Cancel everything and start over with noodles": the noodles."""
    m = _AFRESH.search(normalize(text))
    return m["what"] if m and any(map(u.is_food_word, u.read(m["what"]).words)) else None


def about_that_place(text: str, msg: u.Message) -> bool:
    """"What's their best dish?", right after a restaurant was named."""
    return bool(_THEIRS.search(normalize(text))) and not (_names_food(msg) or msg.has_limits or msg.restaurant)


def wants_top(text: str) -> int | None:
    """"Top 3 dishes under 250", "what can I even eat here?": how many to name."""
    m = _TOP.search(normalize(text))
    return min(max(u._number(m[1]) if m[1] else 3, 2), 5) if m else None


def asks_menu(text: str, msg: u.Message) -> bool:
    """"Show the menu of Chaat Hub 1"."""
    return bool(msg.restaurant and _MENU.search(normalize(text))) and not (_names_food(msg) or msg.has_limits and (msg.max_total or msg.max_eta or msg.min_spice or msg.max_spice))


def doubted(text: str) -> str | None:
    """"You said there was no biryani, are you sure?": the dish to look up again. It is no wish to go without."""
    m = _DOUBTED.search(normalize(text))
    return m["what"].strip() if m and any(map(u.is_food_word, u.read(m["what"]).words)) else None


def asks_what_comes_with(text: str) -> bool:
    return bool(_COMES_WITH.search(normalize(text)))


# --- "two dosas and a vada, wait make the dosas three, no vada" ---

_TURN = re.compile(r"\s*[,.;-]+\s*nahi[ ,]+(?=(?:do|ek|teen|cha+r|paanch|\d+)\b)|[ ,.;-]*\b(?:(?:no|oh|oops|arre|um|and)[ ,]+)*(?:wait|actually|sorry|scratch that|on second thoughts?|ruko|nahi nahi|no no)\b[ ,.;-]*|\s*[,.;-]+\s*(?:hmm|oh|um|uh)?[ ,.]*\bno[ ,.]+(?=(?:make|i|let'?s)\b)")
_DROPS = re.compile(r"^(?:no|skip|drop|cancel|remove|without|forget|not) (?:the |any )?(.+)$|^(.+?) (?:nahi|hata do|mat)$")
_SETS = re.compile(rf"^(?:(?:make|let's make|let's do|change|i want|i need|i meant|want|get|give me|just|only)[ ]+)*(?:(?:it|that|them|the|those)\b ?)*(?P<dish>[a-z][a-z ]*?)??\s*(?:(?:to|into|be) )*(?P<count>{u._N})(?: plates?| instead| please| kar do| kardo| kar dena| de do| bhej do)*$")
_ONLY = re.compile(r"^(?:just|only|sirf) (?:the )?([a-z ]+)$")
_BY_ONE = re.compile(rf"^(?P<count>{u._N}) (?P<way>less|fewer|more|kam|aur)$")
_COUNTED = re.compile(rf"^(?:(?:make|make it|i want|i need|i meant|want|get|give me|just|only)[ ]+)*(?P<count>{u._N}) (?P<dish>[a-z][a-z ]*)$")


def corrected(text: str) -> str | None:
    """Someone changing their mind half way through one message. What they ended up with, or None if any part of it is not plain."""
    t = normalize(text).strip(" .!")
    parts = _TURN.split(t, maxsplit=1)
    if len(parts) != 2 or not all(parts) or "?" in text:
        return None
    msg = u.read(parts[0])
    if msg.allergens or msg.diet or msg.has_limits or msg.maybe or msg.unlabelled or msg.restaurant or msg.odd or msg.unknown:
        return None
    want = [[" ".join(d.words), d.quantity or 1] for d in u.split_dishes(msg) if any(map(u.is_food_word, d.words))]
    if not want:
        return None

    def find(words: str | None) -> list | None:
        if not words or not words.strip():
            return want[0] if len(want) == 1 else None
        named = {u.stem(w) for w in words.split()} - {"the", "a", "plate"}
        hits = [w for w in want if named and named <= {*map(u.stem, w[0].split())}]
        return hits[0] if len(hits) == 1 else None
    for step in (s.strip() for s in re.split(r",|\band\b|\bbut\b|\baur\b", parts[1])):
        if not step:
            continue
        if (m := _ONLY.match(step)) and (line := find(m[1])):
            want[:] = [line]
        elif len(want) == 1 and (words := u.read(step).words) and all(u.is_food_word(w) for w in re.findall(r"[a-z]+", step)):
            want[0][0] = " ".join(words)  # "paneer salad, no wait, quinoa salad"
        elif m := _BY_ONE.match(step):
            if not (line := find(None)):
                return None
            line[1] += u._number(m["count"]) * (1 if m["way"] in ("more", "aur") else -1)
        elif m := _DROPS.match(step):
            if not (line := find(m[1] or m[2])):
                return None
            want.remove(line)
        elif m := _SETS.match(step) or _COUNTED.match(step):
            if not (line := find(m["dish"])):
                return None
            line[1] = u._number(m["count"])
        else:
            return None
    verb = "add " if re.match(r"(?:please )?add\b", t) else ""
    return verb + " and ".join(f"{n} {name}" for name, n in want) if want and all(1 <= n <= 20 for _, n in want) else None
