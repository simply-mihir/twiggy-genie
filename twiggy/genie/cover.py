"""The last look at a reply: is everything they asked for either done or spoken about?

A cart can be right and the answer still poor, because it passes over "and I can't stand mushrooms" as if nobody had said it.
Code goes through the message once more, piece by piece, and whatever neither the cart nor the reply accounts for is named.
Nothing here changes what is ordered, except for a number that was said in so many words next to its dish.
"""

import re
from difflib import get_close_matches

from ..services.catalog import is_food_word, sounds_like_food, stem
from . import whole
from .normalize import normalize
from .understand import _INGREDIENTS, SWAP, Message, edits, split_dishes
from .whole import _NUMBERS, base, mark

_MORE_INGREDIENTS = set("""mushroom coriander cilantro dhaniya dhania capsicum ginger adrak tomato tamatar raisin kishmish onion pyaz garlic lehsun brinjal baingan eggplant
    coconut nariyal beetroot carrot gajar pea matar cabbage corn olive celery cumin jeera cardamom elaichi clove cinnamon saffron kesar mint pudina bean cauliflower
    lauki karela methi fenugreek pumpkin radish spinach cucumber broccoli zucchini jalapeno bell-pepper turmeric mustard asafoetida hing tamarind imli jaggery""".split())
_CANNOT_STAND = re.compile(r"\b(?:hate\w*|can(?:'t|not| not) (?:stand|do|eat|bear|tolerate|handle)|(?:don'?t|do not|doesn'?t|does not|never) (?:like|eat|want|enjoy|touch|do)|dislike\w*|detest\w*|despise\w*|not (?:a |a big |much of a |too |very |really |so )?(?:fan|into|fond|keen)|"
                           r"no|not|zero|without|avoid\w*|(?:hard time|struggle\w*|trouble) with|bugs? me|bothers? me|annoys? me|puts? me off|ruins?|skip|minus|allergic|nafrat|pasand (?:nahi|nhi)|(?:nahi|nhi) (?:khat\w*|pasand|chahiye|chalega|daal\w*)|bilkul nahi|mat (?:daal\w*|dal\w*)|gross|yuck|ew+|disgust\w*|bardasht)\b")


def disliked(text: str) -> list[str]:
    """What they would rather not find in the food, of the things no menu tells: "I can't stand raisins"."""
    out = []
    for clause in re.split(r"[.!?;]+", re.sub(r"\bshimla mirchi?\b", "capsicum", normalize(text))):
        if _CANNOT_STAND.search(clause):
            for w in re.findall(r"[a-z]+", clause):
                if len(w) > 4 and stem(w) not in _MORE_INGREDIENTS and not sounds_like_food(stem(w)) and (
                        near := get_close_matches(stem(w), [m for m in _MORE_INGREDIENTS if len(m) > 4], 1, 0.75) or [m for m in _MORE_INGREDIENTS if sorted(m) == sorted(stem(w))]) and near[0][0] == w[0]:
                    w = near[0]  # "gringer"
                if (stem(w) in _MORE_INGREDIENTS or stem(w) in _INGREDIENTS) and not is_food_word(stem(w)):
                    out.append(w)
    return list(dict.fromkeys(out))


def opening(text: str) -> str | None:
    """whole.opening, also of "2 quinoa salad, and I can't stand raisins": the raisins are spoken of at the end."""
    if order := whole.opening(text):
        return order
    if disliked(text) and not re.search(r"\b(?:allerg\w*|react\w*|sick|ill|swell\w*|rash\w*|doctor|hospital)\b", normalize(text)):
        parts = re.split(r"([.!?;,]+\s*|\s+(?:but|aur dekh|and|aur|because|since)\s+)", normalize(text))
        kept = [(before, part) for before, part in zip(["", *parts[1::2]], parts[::2], strict=True) if not disliked(part)]
        return whole.opening("".join(before + part for before, part in kept))
    return None


def dishes(text: str) -> list[tuple[int | None, str]]:
    """The dishes a message names, each with the number said right before it."""
    words, out = mark(normalize(text), []).split(), []
    for k, w in enumerate(words):
        if w[0] == "#":
            near = next((x for x in reversed(words[max(0, k - 3):k]) if x.isdigit() or x in _NUMBERS), None)
            between = words[k - words[:k][::-1].index(near):k] if near else []
            if any(b not in ("plate", "plates", "portion", "portions", "packet", "packets", "piece", "pieces", "serving", "servings", "of", "the", "bowls", "orders", "mild", "spicy", "hot", "medium", "hearty", "nice", "warm", "fresh", "plain", "your") for b in between):
                near = None
            out.append((int(_NUMBERS.get(near, near)) if near else None, w[1:].replace("_", " ")))
    return out


_NOT_WANTED = re.compile(r"\b(?:no|not|without|remove|drop|don'?t|never|instead of|rather than|anything but|except|had|ate|last|yesterday|hate|or|ya|like|than|allergic|than|if|unless|nahi|hata\w*|mat)\b")


def miscounted(text: str, before: list[dict], cart: list[dict]) -> dict[str, int]:
    """A new order of "3 mysore masala dosa" is three of them, whoever filled the cart. Only where nothing else can be meant by the number."""
    named = dishes(text)
    t = normalize(text)
    if before and named and not re.search(r"\b(?:add\w*|more|another|extra|also|too|again|aur|bhi|plus|one more|double|twice|ek aur|additional|same|repeat|make|made|total|set|change\w*|increase|reduce|instead|swap|to)\b", t):
        had, count = {i["dish_id"]: i["quantity"] for i in before}, {d: n for n, d in named if n}
        return {i["dish_id"]: had[i["dish_id"]] for i in cart  # "the spice level for those 4 aloo paratha": the four that are there, not four more
                if (n := count.get(base(i["name"]))) and had.get(i["dish_id"]) == n and i["quantity"] == 2 * n}
    if before or not named or any(n is None for n, _ in named) or len({d for _, d in named}) != len(named) or len(re.findall(r"\d+", mark(t, []))) > len(named):
        return {}
    if re.search(r"\b(?:each|people|persons?|of (?:us|them)|half|double|twice|instead|not|no|or|if|wait|sorry|actually|log|logon|minutes?|mins?|rs|rupees)\b|₹", t):
        return {}
    said = {d: n for n, d in named}
    return {i["dish_id"]: said[base(i["name"])] for i in cart if base(i["name"]) in said and said[base(i["name"])] != i["quantity"] and sum(base(j["name"]) == base(i["name"]) for j in cart) == 1}


_WRONG = re.compile(r"(?:(?:no|nope|nah|hey|um+|uh+|sorry|wait|but|oh|this|that|it|it's|that's|is|are|was|the|my|order|cart|yeh?|ye|woh?|toh?|bhai|yaar|all|totally|completely|you|got|have|something|looks|seems|bilkul|sab)[ ,.!]+)*"
                    r"(?:incorrect|wrong|not (?:right|correct|what i (?:asked for|ordered|wanted|said|meant))|isn't (?:right|correct)|(?:a )?mistake|galat|sahi nahi)(?: (?:order|cart|hai|h|though|bro|bhai|yaar|please|it|this|that))*[ .!]*")
_WANTS_MORE = re.compile(r"\b(?:\d+|more|another|extra|add(?:ed|ing|on)?|again|also|too|plus|and|aur|bhi|double|twice|thrice|both|same|repeat|one|two|three|four|five|six|ek|do|teen|char|chaar|paanch|each|everyone|all|us|join\w*|coming|party|hungry|bigger|increase|bring|get|order|yes|ok|okay|sure|haan)\b")


def only_wrong(text: str) -> bool:
    """"Incorrect", "that's not what I asked for": something is, and only they know what."""
    return bool(_WRONG.fullmatch(normalize(text)))


# Words that look like a number or a wish for more, and are neither.
_NO_COUNT = re.compile(r"\b(?:(?:the|that|this|veg|wrong|right|which|no|any|every|other|last|first) one|(?:everything|every thing|all|the) (?:else|rest)\b.{0,25}\bsame|"
                       r"(?:kar|karwa|kara|de|bhej|hata|rakh|rehne|laga|badal|chhod|nikal|bata|dilwa|pahuncha) do|(?:not|no|don'?t|do not|didn'?t|nahi|mat) (?:\w+ ){0,2}(?:want|need|order|ask\w*|more|extra|add(?:ing)?|double|another)|(?:nahi|mat) chahiye|chahiye nahi|no more|"
                       r"(?:under|below|within|in|upto|up to|max\w*|than|₹|rs\.?) ?(?:rs\.? ?|₹ ?)?\d+|\d+ ?(?:min\w*|rs|rupees|bucks|hours?|am|pm|baje))\b")
_ASKS_FOR_MORE = re.compile(r"\b(?:\d+|more|another|extra|add(?:ed|ing|on)?|again|also|too|as well|plus|aur|bhi|double|twice|thrice|triple|repeat|one|two|three|four|five|six|ek|do|teen|char|chaar|paanch|each|everyone|both of us|all of us|join\w*|coming|party|increase|badha\w*|zyada|"
                            r"for (?:my|me|him|her|them|us)|same for|(?:i|we) (?:want|need|would like|will have)|i'll have|(?:get|give) (?:me|us)|can (?:i|we) (?:get|have)|chahiye|mangwa\w*)\b")


def grew(text: str, before: list[dict], cart: list[dict]) -> dict[str, int]:
    """What there is more of, though they asked for no more of anything, whoever filled the cart. A model once doubled the order over
    "incorrect", and once over "deliver to my office, everything else the same"."""
    had = {i["dish_id"]: i["quantity"] for i in before}
    more = {i["dish_id"]: had[i["dish_id"]] for i in cart if i["quantity"] > had.get(i["dish_id"], i["quantity"])}
    if not more:
        return {}
    t = normalize(text)
    if len(t.split()) > 6:
        return {} if _ASKS_FOR_MORE.search(_NO_COUNT.sub(" ", t)) else more
    if _WANTS_MORE.search(t) or dishes(text) or any(sounds_like_food(stem(w)) or is_food_word(stem(w)) for w in re.findall(r"[a-z]+", t)):
        return {}
    return more


# A choice left to us, or an answer to something we showed: then a dish they did not name may be right.
_OPEN = re.compile(r"\b(?:some|something|anything|kuch|koi|else|dessert|sweet|meetha|drinks?|sides?|starters?|snacks?|breads?|surprise|suggest\w*|recommend\w*|choose|pick|whatever|instead|swap\w*|change|replace|switch|combo|meal|usual|last|same|again|friends?|wife|"
                   r"husband|brother|sister|mom|dad|mother|father|people|veg|vegetarian|vegan|spicy|mild|cheap\w*|popular|best|good|nice|light|heavy|healthy|yes|yeah|yep|ok|okay|sure|haan|han|ji|it|this|that|those|them|these|first|second|third|both|all|option)\b")


def uninvited(text: str, before: list[dict], cart: list[dict]) -> dict[str, int]:
    """Dishes that joined an order though nobody named one or left the choice open. "One more, three in total, and place it" once
    brought two desserts. Only where all they had is still there: otherwise it is a swap."""
    had = {i["dish_id"] for i in before}
    new = [i["dish_id"] for i in cart if i["dish_id"] not in had]
    if not had or not new or not had <= {i["dish_id"] for i in cart}:
        return {}
    t = normalize(text)
    if _OPEN.search(t) or dishes(text) or any(sounds_like_food(stem(w)) or is_food_word(stem(w)) for w in re.findall(r"[a-z]+", t)):
        return {}
    return dict.fromkeys(new, 0)


def missed(text: str, msg: Message, reply: str, before: list[dict], cart: list[dict]) -> list[str]:
    """Dishes they asked for by name that are neither in the cart nor in the reply."""
    t, said = normalize(text), reply.lower()
    if _NOT_WANTED.search(t) or SWAP.search(t) or edits(text) or "?" in text:
        return []
    have = {base(i["name"]) for i in [*before, *cart]}
    known = [d for _, d in dishes(text)]
    out = [d for d in known if d not in have and d not in said and not all(w in said for w in d.split())]
    parts = split_dishes(msg) if len(re.findall(r"\b(?:one|two|three|four|ek|do|teen|\d+)\b", t)) > 1 else []
    got = " ".join([*have, said])
    if len(parts) > 1 and not msg.has_limits:  # "one mutton biryani, one dal tadka", and nobody sells the dal
        out += [" ".join(p.words) for p in parts if p.words and any(sounds_like_food(w) and stem(w) not in got for w in p.words) and not any({*p.words} <= {*map(stem, d.split())} for d in known)]
    return list(dict.fromkeys(out))


def unspoken(text: str, reply: str) -> list[str]:
    said = reply.lower()
    return [w for w in disliked(text) if stem(w) not in said and w not in said]
