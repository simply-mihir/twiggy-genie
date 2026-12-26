"""Messages beside the order itself ("can I talk to a human?", "what are your hours?") and orders put in an unusual way
("two dosas, wait make it three", "half veg half non veg"). Only reading happens here: host.py decides what to do about them."""

import functools
import re
from difflib import get_close_matches

from ..guardrails import ALLERGEN_ALIASES
from ..services.catalog import MADE_OF
from . import loosely, whole
from . import understand as u
from .normalize import normalize

_HUMAN = re.compile(r"\b(?:talk|speak|connect|chat|call|baat)\b.{0,25}\b(?:humans?|real person|agent|representative|customer (?:care|support|service)|manager|executive|insaan)\b|"
                    r"\b(?:human agent|real (?:person|human)|customer (?:care|support)|helpline|someone (?:\w+ ){0,2}(?:call|talk|speak|complain)|support number|are you (?:a |an )?(?:human|bot|robot|ai|real))\b")
_BYE = re.compile(r"^(?:(?:ok|okay|no|nothing|nahi|kuch nahi|thanks|thank you|fine|alright|then|to|chalo|that's all|for now|leave it|rehne do)[ ,.!]+)*"
                  r"(?:bye(?: bye)?|goodbye|good night|see (?:you|ya)|alvida|tata|cya)(?: (?:then|for now|genie|later|tomorrow))*[ .!]*$")
_HOURS = re.compile(r"\b(?:opening|closing|working|business) (?:hours?|times?|timings?)\b|\b(?:what|which) time (?:do|does|are|is)\b.{0,40}\b(?:open|close|shut)\w*|"
                    r"\bwhen (?:do|does|will|are) (?:you|they|the restaurants?|restaurants?|kitchens?)(?: guys| all)? (?:open|close|shut|stop)\w*|\bhow late (?:are|is|do)\b|\b(?:what are|your|restaurant) (?:hours|timings?)\b|\b(?:deliver\w*|open|serve|order)\b.{0,20}\b(?:after|past|till|until|at) (?:midnight|late|night)\b|\bopen (?:till |until |so |very )?(?:late|midnight|at night|after \d)|\bkab (?:tak )?(?:khul\w*|band hot\w*)")
_PLACES = re.compile(r"\b(?:show|list|which|what|see|find|any|give|dikha\w*|batao|kaun\w*)\b.{0,30}\b(?:restaurants?|eateries|outlets|joints)\b|\b(?:restaurants?|eateries) (?:near|around|nearby|close|in my)\b|\b(?:which|what|any|show|list)\b.{0,12}\bplaces\b.{0,10}\b(?:near|nearby|around|close by|open)\b|^(?:restaurants?|nearby restaurants?)[ ?.!]*$|"
                     r"^(?:(?:so|and|ok|hey|hi)[ ,]+)*what(?: ?'?s| is| all is|ever is)? open(?: right)?(?: now| today| tonight| at this hour)?(?: near(?:by| me)?| around(?: me| here)?)?[ ?.!]*$")
_AGAIN = re.compile(r"\bsame (?:exact )?(?:thing|order|food|one|dish|items?)\b[a-z ]{0,25}\b(?:again|(?:as|like) (?:my |the )?(?:last|previous) (?:order|time|one))\b|^(?:the )?same (?:thing |order |food )?(?:as|like) (?:yesterday|last (?:time|night|week)|before|earlier)[ .!]*$|^(?:please |can you |just )?(?:re)?order (?:once )?(?:again|more)(?: please)?[ .!?]*$|\b(?:re-?order|(?:order|get|send|place|bring|want|do|have) (?:me )?(?:it|that|this|the same(?: thing| one| order)?(?: (?:that )?i (?:just |last |had |have )*(?:ordered|got|had|ate))?|(?:my |the )?(?:last|previous|same) (?:one|order))"
                    r"(?: \w+)? (?:again|once more)|repeat (?:it|that|(?:my |the )?(?:last|previous|same)?(?: order)?)$|(?:wahi|same) (?:phir se|dobara|wapas) (?:order|mangwa|bhej|kar))\b|\b(?:phir se|dobara) (?:wahi )?(?:order|mangwa\w*|bhej\w*)\b")
_NTH = re.compile(r"\b(?P<n>second|2nd|next|doosr[aei]|dusr[aei]|third|3rd|teesr[aei]) (?:sabse )?(?:most )?"
                  r"(?:(?P<price>cheapest|sast[aei]|least expensive)|(?P<price_high>expensive|costliest|priciest|dearest|mehe?ng[aei])|(?P<rating>(?:best|highest|top)[ -]?rated|best)|(?P<eta>quickest|fastest))\b")
_VEG, _NON = r"(?:pure )?(?:veg|vegetarians?)\b", r"non[ -]?veg(?:etarians?)?\b"
_HALF = r"\b(?:half|aadh[ea]|adhe)(?: of (?:us|them|the \w+))?(?: (?:are|is|people|log|the|eat|want))* "
_HALVES = re.compile(rf"{_HALF}{_VEG}.{{0,15}}?{_HALF}{_NON}|{_HALF}{_NON}.{{0,15}}?{_HALF}{_VEG}")
_COUNTS = re.compile(rf"\b{u._N} (?:people |are |log |eat |want )*(?P<first>{_NON}|{_VEG}).{{0,28}}?\b{u._N} (?:people |are |log |eat |want )*(?P<second>{_NON}|{_VEG}|(?:is )?not\b)")
_ONE_OF_EACH = re.compile(rf"\b(?:something|some|kuch) (?:{_VEG} (?:and|aur) (?:something |some |kuch )?{_NON}|{_NON} (?:and|aur) (?:something |some |kuch )?{_VEG})")
_SOME_OF_THEM = re.compile(rf"\b{u._N} (?:of (?:them|us|whom) )?(?:are|is|eat|eats) (?:only |pure |strictly )?(?P<what>{_NON}|{_VEG})(?! ?(?:biryani|dish|food|items?)\b)")
_TRIM = re.compile(r"\b(?:reduce|cut|trim|lower|bring|decrease|scale|kam|keep|stay|bill|total)\b")
_NOT_TRIM = re.compile(r"\b(?:cheaper|swap|something|else|instead|another|replace|change)\b")
_INSTEAD = re.compile(r"^(?:(?:no|nah|nahi|oh|hmm|sorry|wait)[ ,.]+)*(?:actually|sorry|wait)[ ,.]+(?:(?:make (?:it|that)|i want|get me|give me) )?(?:a |an |the )?(?P<what>[a-z ]+?)(?: please| instead)*[ .!]*$")
_PAYS = re.compile(r"\b(?:pay|payment|cash|cod|upi|gpay|paytm|credit card|debit card)\b.*\?|\b(?:how|can|do) (?:do |can )?i (?:have to )?pay\b|\bcash on delivery\b")
_PLACED = re.compile(r"^(?:(?:so|ok|is|has|was|did|kya)[ ,]+)*(?:(?:my|the|you|mera)[ ]+)?(?:order(?: been| get)? (?:placed|confirmed|done|gone through|ho gaya|lag gaya)|place(?:d)? (?:it|the order|my order))(?: yet| already| kya)?[ .!]*\?[ ?!]*$")
_ONE_OF_THEM = re.compile(rf"^(?:make|change|swap|turn|do|replace|switch) (?P<count>{u._N})(?: of (?:them|those|these|it)(?: (?:to|into|for|as|with|by))?| (?:to|into|with|by|for)) (?:a |an )?(?P<what>[a-z ]+?)(?: instead| please)*[ .!]*$")
_AFRESH = re.compile(r"\b(?:start (?:over|again|afresh|fresh)|(?:clear|cancel|empty|scrap|forget) (?:it all|everything|all|the cart|my cart))\b.*?\b(?:with|and (?:just )?(?:get|order|add|give)(?: me)?|and want)\s+(?P<what>.+)$")
_THEIRS = re.compile(r"\b(?:their|they|there|unka|wahan)\b.*\b(?:best|top|special\w*|popular|good|famous|have|serve|menu|achha|accha)\b|\bbest (?:thing|dish) (?:they|there)\b")
_KEEPS = re.compile(r"^(?:(?:no|ok|okay|actually|sorry|wait|hmm|make it|i want|get|give me)[ ,]+)*(?:only|just|sirf|bas) (?:the |that |an? )?(?P<what>[a-z ]+?)(?: actually| please| then| now| chahiye| instead)*[ .!]*$")
_ELSEWHERE = re.compile(r"\b(?:cheaper|less|lower|sast[aei]|kam)\b.{0,20}\b(?:restaurants?|places?|elsewhere|somewhere(?: else)?|kahin aur|other (?:restaurant|place))\b|\b(?:restaurants?|places?|elsewhere|somewhere(?: else)?|kahin aur)\b.{0,20}\b(?:cheaper|for less|lower price|sast[aei])\b")
_BEST_PLACE = re.compile(r"\b(?:which|what|best|top|highest)\b.{0,20}\b(?:restaurants?|places?|outlets?)\b.{0,20}\b(?:best|highest|top)\b.{0,8}\b(?:rat\w+|review\w*)\b|\b(?:best|top|highest)[ -]?(?:rated)? (?:restaurants?|places?|outlets?)\b")
_UNLISTED = re.compile(r"\b(?:bones?|boneless|bone[ -]in|fresh|freshly|frozen|reheated|leftover|stale|organic|msg|ajinomoto|preservatives?|palm oil|oily|greasy|farm|artificial colou?rs?)\b")
_TWO_PLACES = re.compile(r"\b(?:from|at|se) (?:(?:two|2|do|three|3) )?(?:different|separate|alag(?: alag)?|multiple|two|2|do) (?:restaurants?|places?|outlets?|jagah)\b")
_MORE_BUT = re.compile(r"^(?:(?:and|ok|okay|also|aur|please|add|get)[ ,]+)*(?:one|1|ek|another)(?: (?:more|aur|extra|one))*[ ,]+(?:but|par|lekin|magar|that is|that's|which is|jo)?[ ,]*(?:make it |a )?(?:mild|milder|not (?:so |too )?spicy|less spicy|spicy|spicier|kam (?:teekha|spicy)|teekha)(?: one| wala| please)*[ .!]*$")
_DRINK = re.compile(r"\b(?:something|anything|kuch|what) (?:\w+ )?(?:to drink|pee?ne (?:ko|ka|ke liye))\b|\b(?:drinks?|beverages?|soft drinks?|mocktails?|pee?ne ko)\b")
_AND_DRINK = re.compile(r"[ ,.!?]*\b(?:and |but )?(?:i(?:'d| would|'ll| will)? )(?:also |really |love to )*(?:like|love|appreciate|want|need|have|take) (?:to have )?(?:a |an |some |one |1 |two |2 )?(?:(?:cold|chilled|glass of|can of|bottle of) )*(?:coke|coca[ -]?cola|cola|pepsi|sprite|fanta|thums? up|limca|soda|soft drink|cold drink|iced tea|lemonade)s?\b(?: (?:on the side|to go with (?:it|that)|with (?:it|that)|too|also|as well))*(?:,? please)?|[ ,.!?]*\b(?:can|could|may) (?:i|we|you) (?:please )?(?:also |please )*(?:get|have|add|bring|send|order)(?: me| us)? (?:a |an |some |one |1 |two |2 )?(?:(?:cold|chilled|glass of|can of|bottle of) )*(?:coke|coca[ -]?cola|cola|pepsi|sprite|fanta|thums? up|limca|soda|soft drink|cold drink|iced tea|lemonade)s?\b(?: (?:to go with (?:it|that)|with (?:it|that)|too|also))*(?:,? please)? *\??|[ ,]*\b(?:and|with|plus|aur|also|along with|saath mein|ke saath)\b (?:also )?(?:a |an |some |one |ek |1 |two |2 )?(?:(?:cold|chilled|thanda|thandi|glass of|can of|bottle of) )*(?:coke|coca[ -]?cola|cola|pepsi|sprite|fanta|thums? up|limca|soda|soft drink|cold drink|iced tea|lemonade)s?\b(?: (?:with (?:it|that)|too|also|bhi|please))*|[ ,]*\b(?:and|with|plus|aur|also)\b (?:something|anything|some|any|a|kuch|get me)? ?(?:cold |hot |soft )?(?:to drink|drinks?|beverages?|pee?ne (?:ko|ka|ke liye))\b")
_NO_DRINK = re.compile(r"\b(?:no|not|without|don'?t) (?:\w+ ){0,2}(?:drinks?|beverages?)\b|\bi (?:don'?t )?drink\b")
_PRICEY = re.compile(r"\b(?:prices?|rates?|costs?|it|this|that|everything|all|sab|food|you|yeh|itna)\b.{0,25}\b(?:crazy|insane|ridiculous|outrageous|(?:so|too|very|that|super|really|quite) (?:high|expensive|costly|pricey|much)|expensive|costly|pricey|mehe?ng[aei]|overpriced|rip ?off|daylight robbery)\b")
_NOT_PRICEY = re.compile(r"\b(?:not|nothing|isn'?t|aren'?t|don'?t|without|less|most|something|anything|kuch|give|get|order|want|swap|make)\b")
_EXACT = re.compile(r"\b(?:exactly|exact|precisely|bang on|poore|poora)\b.{0,12}?(?:₹|rs\.?|inr)? ?\d{2,5}\b(?! ?(?:min|plates?|people|portions?|dishes))|\b\d{2,5} ?(?:rs|rupees|bucks)? (?:exactly|exact|on the dot)\b")
_BOTH_ENDS = re.compile(r"\b(?:cheapest|sast[aei])\b.{0,25}\b(?:and|aur|&|,)\b.{0,20}\b(?:most expensive|costliest|priciest|dearest|sabse mehe?ng[aei])\b|\b(?:most expensive|costliest|priciest|dearest|sabse mehe?ng[aei])\b.{0,25}\b(?:and|aur|&|,)\b.{0,20}\b(?:cheapest|sast[aei])\b")
_HAD = re.compile(r"\b(?:what|whatever|the one|the thing|jo) i (?:had|ordered|got|ate)\b(?! in mind)")
_NEXT = re.compile(r"\bnext\b")
_KINDS = re.compile(r"\b(?:what|which)(?: all)?(?: kinds?| types?| sorts?)?(?: of)? (?P<what>[a-z]+(?: [a-z]+)?) (?:do (?:you|they) (?:have|serve|sell|offer|got)|are (?:there|available)|can i (?:get|order|have))\b")
_SMALLER = re.compile(r"\b(?:smaller|small|half|mini|chhot[aei]|less) (?:portion|size|plate|serving|one|version|wal[aei])\b")
_DROP_KIND = re.compile(r"^(?:(?:please|ok|okay|now|and|actually|no|wait|hmm|sorry|oh)[ ,]+)*(?:remove|delete|drop|take out|get rid of) (?:the |that )?(?:sweet|dessert|meetha)(?: (?:one|dish|thing|item|wal[aei]))?[ .!]*$")
_TOP = re.compile(rf"\bwhat(?:'?s| is) (?:all )?good(?: (?:here|today|tonight|now|right now))?[ ?.!]*$|\bwhat (?:do|would) you (?:think|say|suggest|recommend) (?:i|we) (?:should )?(?:order|eat|get|have)\b|\b(?:show|give|suggest|list|name|find|recommend|want|see)\b(?: me| us)? (?:[a-z-]+ ){{0,4}}(?:options|choices|dishes|ideas|suggestions)\b|\b(?:top|best|give me|show me|suggest|name|list) (?:the |your |me )?(?:top |best )?{u._N} (?:\w+ )?(?:options?|dishes|choices|ideas|things|suggestions|items)\b|\bwhat (?:all )?(?:can|could|should|do) (?:i|we|he|she|they) (?:even |actually |safely |possibly )?(?:eat|have|order)\b")
_MENU = re.compile(r"\bmenu\b")
_RATINGS = re.compile(r"\b(?:how|who|where|why|are|can i trust)\b.{0,30}\b(?:ratings?|stars|reviews?)\b.{0,20}\b(?:calculated|worked out|decided|come from|given|gives?|real|fake|computed|work|genuine|trust\w*|made)\b|\bwho (?:rates|reviews|gives)\b")
_DOUBTED = re.compile(r"\byou (?:just )?(?:said|say|told me|claimed)\b.{0,25}?\b(?:no|not|don'?t|didn'?t|never)\b (?:have |had |sell |any |a |an )*(?P<what>[a-z ]+)")
_COMES_WITH = re.compile(r"\b(?:does|will|do|is|are)\b.{0,30}\b(?:comes? with|included?|served with|accompanied by)\b.*\?|\bwhat(?: all)? comes with\b|\b(?:ke )?saath (?:mein )?(?:kya )?(?:aata|aati|milt[aei])\b")
_PROFILE = re.compile(r"\b(?:increase|raise|change|set|update|lower|reduce|edit|bump up) (?:my|the) (?:\w+ )?budget\b|\b(?:remove|delete|change|update|edit|clear|erase|take out|hata\w*|badal\w*)\b.{0,40}\b(?:profile|account settings|(?:from|in) my (?:allerg(?:y|ies)|diet))\b|\b(?:swap|switch|replace|change|update) (?:my|the) allerg(?:y|ies)\b|\b(?:remove|delete|erase|clear) (?:my |the |that |this )?(?:\w+ )?allerg(?:y|ies)\b")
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
    if _RATINGS.search(t):
        return "ratings"
    if _HOW_ARE_YOU.match(t):
        return "hello"
    if _OFFERS.search(t) and not _names_food(msg):
        return "no_extras"
    if u.without_unsold_meat(text) != text and not re.search(r"[a-z]", u.without_unsold_meat(text).lower()):
        return "no_beef"
    if _NO_OBJECT.match(t) and not (msg.allergens or msg.unlabelled):
        return "allergic_to_what"
    if _WHY_YOU.search(t) and not _names_food(msg):
        return "why_me"
    if _ALCOHOL.search(t) and not _names_food(msg) and not re.search(r"\ballerg|\bno\b|\bnot\b|\bwithout\b", t):
        return "no_drinks"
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


# "Another round of the exact same thing", "pichle waala order dobara": once more, and of what they had.
_ONCE_MORE = re.compile(r"\b(?:again|repeat\w*|dobara|dubara|dobaara|duba?ra|phir se|fir se|firse|phirse|once more|one more time|another round|wapas|re-?order\w*|encore|same)\b")
_WHAT_THEY_HAD = re.compile(r"\b(?:same|last|previous|earlier|before|pichh?l\w*|exact|wahi|wohi|vahi|pehle|as is|jo (?:maine |humne )?order)\b")
_ANOTHER_WISH = re.compile(r"\b(?:never|not|don'?t|won'?t|nahi|mat|different|instead|but|except|usual\w*|regular|hamesha|always|address|restaurant|place(?! (?:the|my|an?|it|that|this|order)\b)|refund|late|missing|wrong|cold|how|why|when|where|which|cancel\w*|remove|add|cheaper|more of)\b|\d")


def wants_again(text: str, msg: u.Message) -> bool:
    """"Order it again": the last order, whether it arrived or was called off."""
    t = normalize(text)
    if len(t.split()) <= 18 and len({m[0] for rx in (_ONCE_MORE, _WHAT_THEY_HAD) for m in rx.finditer(t)}) > 1 and not (_ANOTHER_WISH.search(t) or _names_food(msg) or msg.restaurant or msg.has_limits or msg.maybe):
        return True
    return bool(_AGAIN.search(normalize(text))) and not (_names_food(msg) or msg.restaurant or msg.has_limits or msg.odd or msg.maybe or re.search(r"\b(?:never|not|don'?t|won'?t)\b", normalize(text)))


_AGAIN_BUT = re.compile(rf"^(?P<again>.*\bagain)[ ,]+(?:but |and )?(?:this time )?(?:with |only |just |make it )*{u._N}(?: plates?)?(?: only| this time| please)*[ .!]*$")


def again_but(text: str) -> int | None:
    """"Order again but only one": the last order, that many of it."""
    m = _AGAIN_BUT.match(normalize(text))
    return u._number(m[2]) if m and _AGAIN.search(m["again"]) else None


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
    if (m := _SOME_OF_THEM.search(t)) and (people := u.read(t.replace(m[0], " ")).quantity) and 0 < (some := u._number(m[1]) or 0) < people:  # "6 people, two are veg"
        rest = people - some
        return (rest, some) if re.match(_NON, m["what"]) else (some, rest)
    if u.TWO_DIETS.search(t) or _ONE_OF_EACH.search(t):
        return 1, 1
    if both := whole.veg_and_meat(text) or loosely.halves(text):
        return both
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


_HEAT_OF_ONE = re.compile(rf"^(?:(?:ok|please|can you|could you|and)[ ,]+)*(?:make|do|get|give me|want|change|swap|keep) (?P<count>{u._N})(?: plates?)?(?: of (?:them|those|these|it))? (?:to |into |for |as )?(?:be |a |an |something )?(?:(?:less|more|not|so|too|bit|a bit|extra) )*(?:spicy|spicier|mild|milder|hot|hotter|teekha)(?: one)?(?: please| instead)*[ .!]*$")


_ONE_EACH = re.compile(r"^(?:one (?:is )?for (?:me|us|my \w+|him|her|them)[ ,]+(?:and )?)+(?:hers|his|theirs|(?:her|his|their|my \w+'?s?) one|the (?:second|other) one)(?:'s| is| should be| must be| has to be)? (?:less|not|no|mild)\b[a-z ]*[ .!]*$")


_THAN = re.compile(r"^(?:is|are|does|do) (?:the |a )?(?P<a>[a-z ]+?) (?:be |come |any |much |usually )*(?P<how>cheaper|less expensive|faster|quicker|less spicy|milder|spicier|hotter|more spicy|better)(?: rated)? than (?:the |a )?(?P<b>[a-z ]+?)[ ?.!]*$")


def as_which(text: str) -> str | None:
    """"Is butter chicken cheaper than kadai paneer?" as the question `compared` knows: which is cheaper of the two."""
    m = _THAN.match(normalize(text))
    if not m or not all(any(map(u.is_food_word, u.read(m[k]).words)) for k in "ab"):
        return None
    how = {"spicier": "more spicy", "hotter": "more spicy", "milder": "less spicy", "quicker": "faster", "less expensive": "cheaper"}.get(m["how"], m["how"])
    return f"which is {how}, {m['a']} or {m['b']}?"


_THEN_ORDER = re.compile(r"(?:[ ,]+(?:and|aur|then|phir)|,)+ (?:then |phir |just |please )*(?:(?:place|confirm|book|finali[sz]e) (?:it|this|that|the order|my order|order)|order (?:it|this|that|them|kar ?do|karo)|check ?out|confirm(?= *[ .!]*$))(?: (?:now|please|for me|right away))*[ .!]*$")
_THEN_TOTAL = re.compile(r"(?:[ ,]+(?:and|aur|then|phir)|,)+ (?:then |please |also )*(?:(?:tell|show|give) me|let me know|what(?:'s| is| will be)|batao) (?:the |my )?(?:total|bill|final|whole|full|eta|delivery time|how long (?:it|that|this)(?: will| would)? takes?|how much (?:it|that|this) (?:is|costs?|comes to)|when (?:it|that) (?:comes|arrives|will come))(?: (?:price|cost|amount|bill|kya hai))?(?: (?:please|too|is|be|then))*[ ?.!]*$")


def before_the_order(text: str) -> str | None:
    """"Add one more and place it", "... and tell me the total": what comes first. The order is shown next either way, with its total, and waits for a yes."""
    t = normalize(text)
    rest = _THEN_TOTAL.sub("", _THEN_ORDER.sub("", t)).strip(" ,")
    if rest == t.strip(" ,") or not rest or "?" in rest or u.is_yes(rest) or u.is_no(rest):
        return None
    m = u.read(rest)
    return rest if any(map(u.is_food_word, m.words)) or m.has_limits or m.quantity or u.kind(rest, m) in ("quantity", "swap", "remove") else None


_YES_BUT = re.compile(r"^(?:(?:yes|yeah|yep|haan|ha|ok|okay|sure|fine|theek hai)[ ,]+)+(?:but|par|lekin|magar)[ ,]+(?P<rest>.+)$")


def yes_but(text: str) -> str | None:
    """"Yes but make it veg": the change. The yes was not for the order as it stands."""
    m = _YES_BUT.match(normalize(text))
    return m["rest"] if m and (u.edits(m["rest"]) or u.bare_wish(m["rest"]) or u.EDIT_QTY.search(m["rest"])) and u.certain(m["rest"], u.read(m["rest"]), False) else None


_BONES = re.compile(r"[ ,]*\b(?:but |and |with )?(?:no|without|bina)(?: any)? bones?\b(?: please| in it)*|\bbone[ -]?less\b ?")


def without_bones(text: str) -> str | None:
    """"Fish fry but no bones": the fish fry. No menu says which dish has any."""
    rest = _BONES.sub(" ", t := normalize(text)).strip(" ,.")
    return rest if rest != t.strip(" ,.") and not u.is_question(text) and any(map(u.is_food_word, u.read(rest).words)) else None


_SAME_ADDRESS = re.compile(r"^(?:(?:ok|okay|fine|no|alright|theek hai|then|just|please|haan)[ ,]+)*(?:(?:keep|leave|use|send (?:it )?to|deliver (?:it )?to)(?: it)?(?: at| to| as)? (?:the |my )?(?:home|same|current|old|saved|usual)(?: address| one)?|(?:the )?(?:home|same|current|old|saved) address(?: is (?:fine|ok|okay))?)(?: only| then| please| is fine)*(?:[ ,]+(?:and )?(?:order it|place it|go ahead|order|send it|confirm(?: it)?))?[ .!]*$")


def same_address(text: str) -> bool:
    """"Fine, keep home, order it", after hearing that the address cannot be changed from here."""
    return bool(_SAME_ADDRESS.match(normalize(text)))


_WHICH_HAVE = re.compile(r"^(?:what do you have (?:with|containing)|(?:which|what|kaun ?s[aei]|konsi)(?: all)? (?:dish(?:es)?|items?|foods?|things?|food items) (?:here |do you have |are there )?(?:have|has|contain|contains|with|include|are made (?:of|with|from)|come with|mein)) (?:an? |some )?(?P<what>[a-z ]+?)(?: (?:in (?:it|them)|hai|hota hai))?[ ?.!]*$")


def which_have(text: str, msg: u.Message) -> str | None:
    """"Which dishes have egg?": a question, not an order for one."""
    m = _WHICH_HAVE.match(normalize(text))
    words = [u.stem(w) for w in m["what"].split()] if m else []
    return " ".join(words) if words and all(map(u.is_food_word, words)) and not (msg.has_limits or msg.restaurant) else None


_DROP_KIND_OF = re.compile(r"^(?:the |that |my )?(?:pure )?(?P<kind>veg|vegetarian|non[ -]?veg|nonveg)(?: (?:one|wal[aei]|dish|item|thing|(?P<food>[a-z ]+)))?$")


def drops_kind(text: str, names: list[str]) -> str | None:
    """"Drop the veg", of a chicken biryani and a paneer one. A dish with that very word in its name goes by its name."""
    m = _DROP_THE.match(normalize(text))
    kind = _DROP_KIND_OF.match(m["what"]) if m else None
    if not kind or kind["food"] and not (all(map(u.is_food_word, kind["food"].split())) and all(set(kind["food"].split()) <= set(n.lower().split()) for n in names)) or any("veg" in n.lower().split() for n in names):
        return None  # "drop the veg biryani", of a mutton biryani and a paneer one, too
    return "nonveg" if kind["kind"].startswith("non") else "veg"


_FOR = r"(?:my \w+|him|her|them|\w+ ji)"
_DIET_FOR = re.compile(rf"^(?:(?:i want|i need|get|order|send|please|can i get)[ ,]+)*(?:(?:something )?(?P<diet>jain|vegan|veg|vegetarian|pure veg)(?: (?:food|khana|something|dish|meal|item|thali))? for {_FOR}(?:[ ,]+and|,)+ (?P<food>[a-z ]+?) for (?:me|myself)|(?P<food2>[a-z ]+?) for (?:me|myself)(?:[ ,]+and|,)+ (?:something )?(?P<diet2>jain|vegan|veg|vegetarian|pure veg)(?: (?:food|khana|something|dish|meal|item))? for {_FOR})[ .!]*$")


def diet_for_another(text: str) -> tuple[str, str] | None:
    """"Jain food for my mother and butter chicken for me": whose diet it is, and what the other one eats."""
    m = _DIET_FOR.match(normalize(text))
    if not m:
        return None
    food = m["food"] or m["food2"]
    kind = m["diet"] or m["diet2"]
    return (kind if kind in ("jain", "vegan") else "veg", food) if any(map(u.is_food_word, u.read(food).words)) else None


def heat_of_one(text: str, msg: u.Message) -> int | None:
    """"Make one of them less spicy", said of two vada pavs: one stays as it is."""
    m = _HEAT_OF_ONE.match(normalize(text))
    if _ONE_EACH.match(normalize(text)) and msg.max_spice is not None and not _names_food(msg):
        return 1  # "one for me, one for my sister, hers not spicy"
    return u._number(m["count"]) if m and (msg.min_spice or msg.max_spice) and not _names_food(msg) else None


_ANOTHER_PLACE = re.compile(r"\b(?:another|other|different|elsewhere|somewhere else|some other|kahin aur|dusr\w*|doosr\w*)\b")


def sooner(text: str, msg: u.Message) -> bool:
    """"Anything sooner?", "can I get it quicker from another place?", with a dish in the cart."""
    t = normalize(text)
    return bool(u.FASTER.search(t)) and not (u.CHEAPER.search(t) or _names_food(msg) or msg.has_limits or msg.min_spice or msg.max_spice or msg.restaurant or msg.unlabelled or msg.maybe) and len(t.split()) <= 14


def another_place(text: str) -> bool:
    return bool(_ANOTHER_PLACE.search(normalize(text)))


_BETTER_PLACE = re.compile(r"\b(?:better|higher|best|top)[ -]?(?:rated|ratings?|reviewed|reviews?)\b.{0,20}\b(?:place|restaurant|outlet|one)\b|\b(?:place|restaurant|outlet)\b.{0,20}\b(?:better|higher) (?:rated|ratings?|reviews?)\b")


def better_place(text: str, msg: u.Message) -> bool:
    return bool(_BETTER_PLACE.search(normalize(text))) and not (_names_food(msg) or msg.restaurant)


_DAY = re.compile(r"^(?:(?:so|hey|hi|wait|btw|genie|um|kya)[ ,]+)*(?:(?:is )?(?:today|it|aaj)(?:'?s| is| hai)? (?:a |an )?(?P<day>(?:mon|tues|wednes|thurs|fri|satur|sun)day|(?:public |bank )?holiday|weekend)(?: today| hai)?(?:[ ,]+(?:right|na|no|isn'?t it|correct|ya))?"
                  r"|(?:what(?:'?s| is)?|which|tell me|aaj kaun\w*) (?:the )?(?:day|date|time|din)(?: (?:is it today|of the week|right now|is it|it is|today|hai|now|it))*|(?:abhi )?(?:kitne baje|time kya)(?: hain?| hua)*)[ ?.!]*$")


def asks_day(text: str) -> str | None:
    """"Today is Tuesday, right?": the day they named, "holiday", or "" if they ask which it is."""
    m = _DAY.match(normalize(text))
    return (m["day"] or "") if m else None


_FRIENDS_ORDER = re.compile(r"\b(?:same|whatever|what|wahi|jo)\b.{0,12}\b(?:my |mere |meri )?(?:friend|colleague|brother|sister|roommate|neighbou?r|boss|wife|husband|mom|dad|dost|bhai)\b(?: \w+)?(?:'s)? (?:had|ordered|got|ate|gets?|orders?|usually|always|ne)\b")


def someone_elses(text: str, msg: u.Message) -> bool:
    """"Same as my friend Rahul had": nobody sees another's orders."""
    return bool(_FRIENDS_ORDER.search(normalize(text))) and not _names_food(msg)


_ORDER_IT = re.compile(r"^(?:(?:ok|okay|fine|great|cool|good|nice|sure|alright|yes|yeah|haan|theek hai|then|so|in that case|no problem|perfect)[ ,.!]+)*(?:please )?(?:(?:i'?ll|i will|let'?s|lets) (?:have|take|get|order|do)|get|order|add|send|give|bring|i want|want)(?: me| us)? (?:it|that|this|one|that one|this one|the same)(?: then| please| anyway| for me| now| too)*[ .!]*$")


def orders_it(text: str) -> bool:
    """"Ok order it", after we said something about one dish without asking whether to add it."""
    return bool(_ORDER_IT.match(normalize(text)))


_WITHOUT_ONE = re.compile(rf"^(?:(?:i want|get me|give me|order|send|add|get|please|can i get|i'?d like|mujhe|bhai)[ ,]+)*(?P<n>{u._N}) (?:plates? (?:of )?)?(?P<dish>[a-z ]+?)(?P<of>[ ,]+(?:(?:but|with|and|aur) )*)(?P<some>{u._N})(?P<them> of (?:them|those|these))? (?:(?:should be|must be|made|plate|wala) )*(?:without|with no|minus|no|bina) (?:any |the )?(?P<what>[a-z]+)(?: (?:please|in it|one))*[ .!]*$")


def without_one(text: str) -> tuple[str, str, str] | None:
    """"3 egg biryani, 1 without egg": two of them and one veg biryani. That is no allergy to egg. And "4 dosas, one without butter":
    four dosas, and the butter is up to the kitchen. What to order, the phrase for what cannot be left out, and that."""
    m = _WITHOUT_ONE.match(normalize(text))
    words = [w for w in m["dish"].split() if w not in ("and", "aur")] if m else []
    if not m or len(words) < len(m["dish"].split()) or not any(u.is_food_word(u.stem(w)) for w in words):
        return None
    n, some, what = u._number(m["n"]), u._number(m["some"]), u.stem(m["what"])
    if not n or not some:
        return None
    within = bool(m["them"]) or not re.search(r"\b(?:and|aur)\b", m["of"])  # "3, one without" is three in all. "2 and one without" is one more
    everyone, others = n if within else n + some, n - some if within else n
    rest = [w for w in words if u.stem(w) != what]
    if len(rest) == len(words):  # peanuts may well make that eater ill, and then none of them should have any
        return None if what in ALLERGEN_ALIASES and what not in ("butter", "cheese", "cream", "ghee") else (f"{everyone} {' '.join(words)}", "as_listed", m["what"])
    if others < 1:
        return None
    if what in u._MEAT and any(u.is_food_word(u.stem(w)) for w in rest):
        return f"{others} {' '.join(words)} and {some} veg {' '.join(rest)}", "", ""
    return f"{others} {' '.join(words)}", "always_has", m["what"]


_TAKE_THE_OUT = re.compile(r"\btake (?:the |that |my )?([a-z ]+?) out(?= please|[ .!]*$)")
_DROP_THE = re.compile(r"^(?:(?:ok|okay|please|actually|and|also|no|can you|could you)[ ,]+)*(?:remove|drop|delete|cancel|take out|skip|take off) (?:the |that |my |one )*(?P<what>[a-z -]+?)(?: (?:please|from (?:the |my )?(?:cart|order)|too|also|now))*[ .!]*$")


def takes_the_out(text: str) -> str | None:
    """"Take the mutton out": remove it."""
    t = text.strip().lower()  # as typed: `normalize` makes it "without mutton"
    m = _TAKE_THE_OUT.search(t)
    return _TAKE_THE_OUT.sub(r"remove the \1", t) if m and any(u.is_food_word(u.stem(w)) for w in m[1].split()) else None


def absent(text: str, msg: u.Message, names: list[str]) -> str | None:
    """"Remove the lassi", when there is none in the cart. What is there stays."""
    m = _DROP_THE.match(normalize(text))
    words = [u.stem(w) for w in m["what"].split()] if m else []
    have = {u.stem(w) for n in names for w in re.findall(r"[a-z]+", n.lower())}
    return m["what"] if words and all(map(u.sounds_like_food, words)) and not have & {*words} and not {*words} & {*MADE_OF, "dessert", "drink"} and not msg.allergens else None


def drops(text: str, msg: u.Message, names: list[str]) -> list[str]:
    """"Drop the vada pav", of a pav bhaji and a vada pav: the words, when they name one line in full and no other."""
    m = _DROP_THE.match(normalize(text))
    words = {u.stem(w) for w in m["what"].split()} if m else set()
    return [*words] if words and sum(words <= {u.stem(w) for w in re.findall(r"[a-z]+", n.lower())} for n in names) == 1 and not (msg.allergens or msg.quantity) else []


_BACK_TO = re.compile(r"^(?:(?:no|wait|sorry|actually|oops|ok|okay|please|hmm|let'?s|can we|i want to)[ ,.]+)*(?:(?:go|switch|change|swap|get) back(?: to (?P<what>[a-z ]+?))?|undo (?:that|the) (?:swap|change)|(?:i )?(?:prefer|liked?|want) the (?P<old>(?:old|first|previous|earlier|original)(?: one)?)(?: (?:better|back))?)(?: (?:please|again|then|instead))*[ .!]*$")


def goes_back(text: str, names: list[str]) -> bool:
    """"Go back to the mutton", right after it was swapped for something else."""
    if not (m := _BACK_TO.match(normalize(text))):
        return False
    said = {u.stem(w) for w in (m["what"] or "").split()} - {"the", "my", "one", "old", "first", "previous", "original", "earlier", "last", "it", "that", "what", "i", "had"}
    return said <= {u.stem(w) for n in names for w in re.findall(r"[a-z]+", n.lower())}


_NOT_THERE = re.compile(r"\b(?:not|don'?t (?:want|like)|hate|change|different|another|other|some other|new) (?:from )?(?:that |this |the |it from )?(?:restaurant|place|outlet)\b|\b(?:somewhere|anywhere) else\b|\b(?:dusr[aei]|doosr[aei]|kisi aur) (?:restaurant|jagah|dukaan)\b")


def not_there(text: str, msg: u.Message) -> bool:
    """"No, not that restaurant": the same dish, from another one."""
    return bool(_NOT_THERE.search(normalize(text))) and not (_names_food(msg) or msg.restaurant or msg.has_limits) and len(text.split()) <= 10


_HOTTER = re.compile(r"^(?:(?:ok|okay|no|but|and|hmm|please|can you|how about|what about|i want|give me|show me|get me)[ ,]+)*(?:make (?:it|that|them) |something |anything |a |one )*(?:(?:a bit|a little|bit|much|way|thoda|zyada) )*(?P<how>spicier|hotter|more spicy|less spicy|milder|less hot|kam (?:teekha|spicy)|zyada (?:teekha|spicy)|teekha)(?: (?:one|option|please|instead|then|dish|wala|chahiye))*[ ?.!]*$")


def other_heat(text: str) -> int:
    """"Make it spicier", of a dish that was only offered so far: 1 for hotter, -1 for milder, 0 for neither."""
    m = _HOTTER.match(normalize(text))
    return 0 if not m else -1 if re.search(r"less|mild|kam", m["how"]) else 1


_ONLY_ALLERGY = re.compile(r"^(?:(?:hi|hey|hello|btw|by the way|so|just so you know|fyi|also|note that|remember)[ ,]+)*(?:i(?:'m| am| have| have got|'ve got)|my \w+ (?:is|has)|mujhe)\b[^,.;?]*\b(?:allergy|allergic|allergies|intoleran\w+)\b[^,.;?]{0,40}[ .!]*$")


def only_allergy(text: str, msg: u.Message) -> bool:
    """"I have a peanut allergy", and nothing they want yet."""
    return bool(msg.allergens and _ONLY_ALLERGY.match(normalize(text))) and not (msg.words or msg.restaurant or msg.unlabelled or msg.maybe or msg.odd or msg.max_total or msg.max_eta or msg.quantity)


_INGREDIENTS = re.compile(r"\b(?:what(?:'?s| is| all is| goes) (?:in|inside|into)\b|ingredients?\b|what (?:is|are) .{2,40} made (?:of|with|from)\b|how is .{2,40} made\b)")


def asks_ingredients(text: str, msg: u.Message) -> bool:
    return bool(_INGREDIENTS.search(normalize(text))) and _names_food(msg) and not (msg.restaurant or msg.without or msg.allergens) and not re.search(r"\b(?:cart|order|basket|menu)\b", normalize(text))


_CUISINES = ("south indian", "north indian", "chinese", "biryani", "street food", "seafood", "healthy", "dessert")


def places_of(text: str) -> str | None:
    """"Show me north indian restaurants": places again, of one cuisine."""
    t = normalize(text)
    kind = next((k for k in _CUISINES if k in t), None)
    return kind if kind and _PLACES.search(t) and len(t.split()) <= 10 and not re.search(r"\d|\bunder\b|\ballerg", t) else None


_FOR_GUEST = re.compile(r"\b(?:friend|wife|husband|girlfriend|boyfriend|partner|brother|sister|mom|mother|dad|father|roommate|colleague|cousin|she|he|dost|bhai|behen)\b.{0,12}\b(?:is|'s|hai)?\b.{0,8}\b(?:veg|vegetarian)\b.{0,30}\b(?:add|get|order|include)\b.{0,25}\b(?:something|anything|one|a dish|kuch)\b.{0,20}\b(?:her|him|them|too|also)\b")


def for_a_guest(text: str) -> bool:
    """"My friend is vegetarian, add something for her": one veg dish more. What is there is not hers."""
    return bool(_FOR_GUEST.search(normalize(text)))


_ANOTHER_KIND = re.compile(r"^(?:(?:and|ok|okay|also|please|add|get me|i want|aur)[ ,]+)*(?:another|one more|a different|a second|aur ek|ek aur) (?P<what>dessert|sweet|starter|snack|curry|rice|biryani|dosa)(?: (?:dish|item|too|also|please|as well))*[ .!]*$")


def another_kind(text: str, names: list[str]) -> str | None:
    """"And another dessert", with a gulab jamun in the cart: a different one, not a second plate."""
    m = _ANOTHER_KIND.match(normalize(text))
    return m["what"].replace("sweet", "dessert") if m and not any(m["what"] in n.lower() for n in names) else None


_WHAT_ELSE = re.compile(r"\bwhat (?:else|other (?:dishes|things|food|items))\b.{0,20}\b(?:they|there|this (?:place|restaurant)|here|menu|have|got)\b|\b(?:aur|anything else) (?:kya|on the menu)\b.{0,12}(?:hai|wahan|$)")


def what_else(text: str, msg: u.Message) -> bool:
    return bool(_WHAT_ELSE.search(normalize(text))) and not (_names_food(msg) or msg.restaurant)


_MEANT = re.compile(r"^(?:(?:no|nah|sorry|oh|wait|oops|actually)[ ,.]+)*i (?:meant|said|wanted|asked for) (?:a |an |the |some )?(?P<what>[a-z ]+?)(?: not [a-z ]+)?[ .!]*$")


def meant(text: str) -> str | None:
    """"No, I meant fish", with one dish in the cart."""
    m = _MEANT.match(normalize(text))
    return m["what"] if m and (words := u.read(m["what"]).words) and all(map(u.is_food_word, words)) else None


_WHY_YOU = re.compile(r"\b(?:why|how)\b.{0,30}\b(?:you|genie|this)\b.{0,30}\b(?:swiggy|zomato|uber ?eats|others?|better|different|instead)\b|\bbetter than (?:swiggy|zomato)\b")
_NO_OBJECT = re.compile(r"^(?:(?:hi|hey|hello|btw|also|and|but|wait)[ ,]+)*(?:i'?m|i am|i have|my \w+ (?:is|has)|mujhe) (?:very |severely |some |an? |food |bad |severe )*(?:allerg(?:ic|y|ies))(?: hai)?[ .!]*$")
_OFFERS = re.compile(r"\b(?:any|got|have|current|today'?s|what|koi|show me|there) (?:\w+ )?(?:offers?|deals?|discounts?|promos?|promotions?|cashback)\b|\b(?:offers?|deals?|discounts?|promos?|cashback) (?:today|now|running|available|hai|milega|on)\b")
_HOW_MANY_ORDERS = re.compile(r"\bhow many (?:orders?|times) (?:have|did|do) (?:i|we) (?:have )?(?:placed?|ordered|made|order|make|had)?|\bkitne orders? (?:kiye|kiya|diye|hue)\b")
_MY_ADDRESS = re.compile(r"\b(?:is|do you (?:have|know)|what(?:'s| is)|which|show|tell me|check|see) (?:my |the )(?:saved |delivery |current |home )*address\b|\bwhich address\b|\bwhere (?:will|would|are|is) (?:you|it|this|the (?:food|order))(?: be)? (?:deliver\w*|going|coming to|sent)\b|\bmera (?:pata|address) (?:kya|pata)\b")


def asks_my_orders(text: str) -> bool:
    return bool(_HOW_MANY_ORDERS.search(normalize(text)))


def asks_my_address(text: str) -> bool:
    return bool(_MY_ADDRESS.search(normalize(text))) and not u.ADDRESS.search(normalize(text))


_HOW_ARE_YOU = re.compile(r"^(?:(?:hi|hey|hello|yo|namaste|bhai|yaar)[ ,!]+)*(?:kya haal(?: hai| chaal\w*)*|kais[ae] (?:ho|hain|hai)(?: aap| tum)?|(?:aap |tum )?kaise ho|how are you(?: doing)?(?: today)?|how'?s it going|what'?s (?:up|new|good)|sup|wass?up)(?: (?:genie|bhai|yaar|today))*[ ?.!]*$")
_ALCOHOL = re.compile(r"\b(?:beers?|alcohol\w*|wines?|whisk(?:e)?y|rum|vodka|daa?ru|liquor|cocktails?|sharab)\b")
_YES_N = re.compile(rf"^(?:(?:ok|okay|yes|yeah|sure|haan|fine|great|perfect)[ ,]+)+(?:give me |get me |make it |order |send )?(?P<n>{u._N})(?: (?:plates?|of (?:them|those|it|that)|please|pls))*[ .!]*$")


def yes_and(text: str) -> int | None:
    """"Ok, 3", after "shall I go with the first one?"."""
    m = _YES_N.match(normalize(text))
    return u._number(m["n"]) if m else None


_EXTRA = re.compile(r"[ ,]*(?:\b(?:with|and|aur|plus)\b )?\bextra (?:butter|cheese|gravy|masala|chutney|ghee|cream|sauce|sambar|raita|onions?|spice|makhan|pav|crispy)\b(?: (?:ke saath|ke sath|on (?:it|top|the side)|wala|dal\w*|daal\w*|maar ke|in it))*", re.I)


_NO_SIDE = re.compile(r"[ ,]*(?:\bbut (?:the |my )?(?:[a-z]+ ){1,3})?\b(?:without|no) (?:the |any )?(?:chutney|sambar|sauce|gravy|raita|papad|pickle|salad|coriander|dhaniya)\b(?: (?:please|on (?:it|the side)))*(?=[ .!]*$)", re.I)


def without_extra(text: str) -> str | None:
    """"Pav bhaji with extra butter": the pav bhaji. The butter is up to the kitchen."""
    rest = _NO_SIDE.sub("", _EXTRA.sub("", text)).strip(" ,.")
    return rest if rest != text.strip(" ,.") and _names_food(u.read(rest)) else None


def names_it(text: str) -> bool:
    """"Peanuts and milk", when asked what they are allergic to."""
    t = normalize(text)
    return len(t.split()) <= 8 and not re.search(r"\b(?:nothing|none|no|not|never ?mind|allerg\w*|order|get|want)\b", t) and bool((m := u.read(f"i'm allergic to {text}")).allergens or m.unlabelled)


_SIZE = re.compile(r"^(?:(?:no|ok|okay|hmm+|actually|wait|please|just|i want|give me|get me|make it|i'?ll take|can i get|is there|(?:can you )?(?:swap|switch|change|upgrade)(?: it| this| that)?(?: to| for| with)?|in)[ ,.]+)*(?:the |a )?(?P<size>regular|large|combo|special)(?: (?:one|size|version|plate|portion))?(?: (?:is|will be|would be) (?:fine|ok|okay|good|enough))?(?: (?:please|instead|then))*[ .!?]*$")


_REPEAT = re.compile(r"^(?:(?:sorry|can|could|pls|please|you)[ ,]+)*(?:repeat|say) (?:that|it|this)?(?: again)?(?: please)?[ .!?]*$|^(?:sorry )?(?:come again|what did you say|phir se bolo|dobara bolo)[ .!?]*$")
_ANY_MENU = re.compile(r"^(?:(?:please|can|could|i|you|see|give|show|me|us|send|get|what'?s|what is|on|your|the|full|whole|entire|a|have|want|to)[ ,]+)*menu(?: (?:please|card|dikhao|batao|today|here))*[ .!?]*$")
_THAT_ONE = re.compile(r"^(?:(?:ok|okay|fine|yes|yeah|alright|then|actually)[ ,]+)*(?:that|this|the same) one(?: (?:then|please|is fine|works|is ok|is good))*[ .!]*$")
_NOTHING_WITH = re.compile(r"^(?:please )?(?:(?:i )?(?:don'?t|do not) (?:want|like|eat|send me|give me)|nothing|no) (?:anything |any food |food |dishes )?(?:with|that has|containing) (?P<what>[a-z]{4,})(?: in it)?(?: please)?[ .!]*$")


def asks_repeat(text: str) -> bool:
    return bool(_REPEAT.match(normalize(text)))


def asks_any_menu(text: str) -> bool:
    return bool(_ANY_MENU.match(normalize(text)))


def that_one(text: str) -> bool:
    return bool(_THAT_ONE.match(normalize(text)))


def nothing_with(text: str, msg: u.Message) -> str | None:
    """"Nothing with mushroom": no dish has it in its name and no label mentions it, so there is nothing to look for."""
    m = _NOTHING_WITH.match(normalize(text))
    known = msg.allergens or msg.maybe or msg.unlabelled or msg.uncheckable or msg.diet
    return m["what"] if m and not known and not u.is_food_word(u.stem(m["what"])) else None


def names_size(text: str) -> str | None:
    """"The regular is fine", with one dish in the cart: that dish, in the size its name gives."""
    m = _SIZE.match(normalize(text))
    return m["size"].title() if m else None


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
    return bool(_THEIRS.search(normalize(text))) and not (_names_food(msg) or msg.allergens or msg.max_eta or msg.restaurant)


def wants_top(text: str) -> int | None:
    """"Top 3 dishes under 250", "what can I even eat here?": how many to name."""
    m = _TOP.search(normalize(text))
    return min(max(u._number(m[1]) if m[1] else 3, 2), 5) if m else None


_BREAKFAST = re.compile(r"\b(?:good|nice|best|ideas?|options?|suggest\w*|recommend\w*|what|something|kuch|kya|need|want)\b.*\b(?:breakfast|nashta|nashte)\b|\b(?:breakfast|nashta|nashte)\b.*\b(?:ideas?|options?|kya|suggest\w*|batao)\b")


def asks_breakfast(text: str, msg: u.Message) -> bool:
    """"What's good for breakfast?": the hour does not say, but everyone knows what is eaten then."""
    return bool(_BREAKFAST.search(normalize(text))) and not (_names_food(msg) or msg.restaurant or msg.quantity or msg.odd)


def asks_drink(text: str, msg: u.Message) -> bool:
    t = normalize(text)
    return bool(_DRINK.search(t)) and not (_names_food(msg) or msg.restaurant or _NO_DRINK.search(t))


def asks_unlisted(text: str, msg: u.Message) -> bool:
    """"Does it have bones?", "is it fresh?": no menu says, and a model once made it up."""
    t = normalize(text)
    return bool(_UNLISTED.search(t) and (re.match(r"(?:is|are|do|does|will|kya|how)\b", t) or "?" in text)) and not (msg.has_limits or msg.restaurant)


def two_places(text: str) -> bool:
    return bool(_TWO_PLACES.search(normalize(text)))


def more_but(text: str) -> bool:
    """"One more but mild", with food in the cart: a second dish, not another in its place."""
    return bool(_MORE_BUT.match(normalize(text)))


def asks_for_unsold(text: str, msg: u.Message) -> bool:
    """"Will I get raita with it?": food by the sound of it, and on no menu."""
    return bool(msg.words) and all(u.sounds_like_food(w) and not u.is_food_word(w) for w in msg.words) and bool(re.search(r"\b(?:do you|have|is there|any|milega|milegi|hai|available|got)\b", t := normalize(text)) or u.WHICH_OF_TWO.search(t)) and not (
        msg.has_limits or msg.maybe or msg.unlabelled or msg.uncheckable or msg.restaurant)


def keeps(text: str, names: list[str], here: bool = True) -> str | None:
    """"Only the vada actually", of an upma and a vada: that one stays, and no second vada is wanted.
    With `here` off: a dish that is not in the cart, so it takes the place of the one that is."""
    m = _KEEPS.match(normalize(text))
    words = u.read(m["what"]).words if m else []
    if len(names) < 2 and here or not words or not all(map(u.is_food_word, words)):
        return None
    return m["what"] if here is any(set(words) <= {u.stem(w) for w in re.findall(r"[a-z]+", n.lower())} for n in names) else None


def cheaper_place(text: str, msg: u.Message) -> bool:
    """"Is there a cheaper restaurant for the same?", with one dish in the cart."""
    return bool(_ELSEWHERE.search(normalize(text))) and not (_names_food(msg) or msg.restaurant or msg.max_total)


def best_places(text: str, msg: u.Message) -> bool:
    return bool(_BEST_PLACE.search(normalize(text))) and not (_names_food(msg) or msg.restaurant or msg.has_limits)


def without_drink(text: str) -> str | None:
    """"Noodles and something to drink": the noodles."""
    t = normalize(text)
    rest = re.sub(r" +on the side\b", " ", _AND_DRINK.sub(" ", t)).strip(" ,.") if _AND_DRINK.search(t) else t.strip(" ,.")
    return rest if rest != t.strip(" ,.") and not _NO_DRINK.search(t) and (_names_food(u.read(rest)) or u.is_yes(rest)) else None


def ranked_food(text: str) -> list[str] | None:
    """The food in "the cheapest crab dish", [] for "the cheapest thing", None if the message ranks nothing."""
    t = normalize(text)
    return [w for w in u.read(text).words if u.is_food_word(w)] if nth(text) or u.CHEAPEST.search(t) or u.extreme(text) else None


def says_pricey(text: str, msg: u.Message) -> bool:
    """"Your prices are crazy", with nothing in the cart: a grumble, not an order for the cheapest thing."""
    t = normalize(text)
    return bool(_PRICEY.search(t)) and not (_NOT_PRICEY.search(t) or _names_food(msg) or msg.max_total or msg.restaurant)


def wants_exactly(text: str, msg: u.Message) -> bool:
    return bool(msg.max_total and _EXACT.search(normalize(text)))


def both_ends(text: str) -> bool:
    """"The cheapest and the most expensive dosa"."""
    return bool(_BOTH_ENDS.search(normalize(text)))


def had_before(text: str) -> bool:
    return bool(_HAD.search(normalize(text)))


def next_by(text: str, msg: u.Message) -> str | None:
    """"And the next cheapest?", with the cheapest in the cart: by what it is counted."""
    found = nth(text)
    return found[1] if found and found[1].startswith("price") and _NEXT.search(normalize(text)) and not _names_food(msg) else None


def asks_kinds(text: str, msg: u.Message) -> str | None:
    """"What breads do you have?": the kind of food, when that is all they ask."""
    m = _KINDS.search(normalize(text))
    words = [u.stem(w) for w in m["what"].split()] if m else []
    return " ".join(words) if words and all(u.is_food_word(w) or w in MADE_OF for w in words) and not (msg.has_limits or msg.restaurant or msg.uncheckable) else None


def asks_smaller(text: str) -> bool:
    t = normalize(text)
    return bool(_SMALLER.search(t)) and not _names_food(u.read(text)) and not re.search(r"\b(?:bill|total|price|budget)\b", t)


def drops_sweet(text: str) -> bool:
    return bool(_DROP_KIND.match(normalize(text)))


def no_portion(text: str) -> str:
    """The message without "in a smaller portion"."""
    return re.sub(r"\s*\b(?:milega|milegi|mil jayega|mil sakt[aei] hai)\b[ ?]*$", "", u.PORTION.sub(" ", normalize(text)).strip())


_LAST_TIME = re.compile(r"\b(?:(?:that |which )?(?:you|u) (?:suggested|recommended|sent|picked|gave|chose)(?: me| us)?|(?:that |which )?(?:i|we) (?:had|ordered|got|ate)|(?:the )?last time|yesterday|earlier|before|pichhl\w* baar|(?:was|were|is) (?=but\b|$))\b", re.I)


def no_feel(text: str) -> str:
    """The message without "was too oily last time" or "not too creamy", which no menu tells."""
    parts = [p for p in re.split(r"[.,;!]+\s*|\s+(?:so|but)\s+", text) if p.strip()]
    wanted = [p for p in parts if not (u._TOO_OILY.search(t := normalize(p)) and _LAST_TIME.search(t))]
    if len(wanted) < len(parts) and any(_names_food(u.read(p)) for p in wanted):  # "it was too oily, get me a dosa"
        text = ", ".join(wanted)
    plain = u._TOO_RICH.sub(" ", u._TOO_OILY.sub(" ", normalize(text)))
    return re.sub(r"\s+", " ", _LAST_TIME.sub(" ", plain)).strip(" ,.")


_FELT = (r"(?:lighter|heavier|oilier|greasier|creamier|cheesier|crispier|crunchier|softer|juicier|fresher|(?:less|more|not (?:so |too |as )?) ?(?:light|heavy|oily|greasy|creamy|buttery|cheesy|crispy|juicy|fresh)"
         r"|(?:zyada |kam )?(?:halk[aei]|bhaari|oily))")
_WHICH_FEELS = re.compile(rf"^(?:so |and |ok(?:ay)? |tell me )*(?:(?:which|what|kaun\w*)\b.{{0,25}}?\b{_FELT}\b[ ,:?-]*(?P<two>.*\b(?:or|ya|vs|versus|and|aur)\b.*)|(?:is|are) (?P<a>.+?) {_FELT} than (?P<b>.+)|(?P<front>.+\b(?:or|ya|vs|versus|aur)\b.+?)[ ,:-]+(?:which|kaun\w*)\b.*\b{_FELT}\b.*)$")


def which_feels(text: str) -> str | None:
    """"Which is lighter, dal makhani or rogan josh?": no menu tells, but it does tell the rest of the two."""
    m = _WHICH_FEELS.match(normalize(text).strip(" ?.!"))
    if not m:
        return None
    asked = f"compare {m['two'] or m['front'] or m['a'] + ' or ' + m['b']}"
    return asked if _names_food(u.read(asked)) else None


_ELSE = re.compile(r"^(?:so |then |please |pls |can you |could you |now )*(?:(?:suggest|recommend|get|give|show|find|try|pick|order|want|i want|i need|i would like|i'?d like)(?: me| us)? )?(?:something|anything) (?:else|different|new|other)(?: please| today| instead| this time| now)*$"
                   r"|^(?:to |ab |please )*(?:kuch|koi) (?:aur|alag|naya|dusra)(?: cheez)?(?: (?:batao|bata do|dikhao|dikha do|suggest karo|do|de do|chahiye))?(?: please)?$")
_SAT_BADLY = re.compile(r"\b(?:was|were|is|felt|feels|sat|tasted|tha|thi|laga|lagi)\b.*?\b(heavy|oily|greasy|creamy)\b|\b(bhaari|heavy|oily)\b (?:tha|thi|laga|lagi)\b")


def something_else(text: str, msg: u.Message) -> tuple[list[str], str] | None:
    """"My last biryani felt heavy, suggest something else": what they have had enough of, and what about it no menu tells."""
    parts = [p for p in re.split(r"[.,;!?]+\s*|\s+(?:so|but|to)\s+", normalize(text)) if p.strip()]
    if len(parts) < 2 or not _ELSE.match(parts[-1].strip()) or msg.restaurant or msg.maybe or msg.quantity:
        return None
    had = [w for w in [*msg.words, *msg.without] if u.is_food_word(w)]
    felt = _SAT_BADLY.search(" ".join(parts[:-1]))
    return (list(dict.fromkeys(had)), {"greasy": "oily", "bhaari": "heavy"}.get(w := felt[1] or felt[2], w) if felt else "") if had or msg.allergens else None


_RIDER = r"(?:rider|driver|delivery (?:guy|boy|person|partner|man|agent))"
# What they ask for beside food that nobody here can do. Passed over in silence, they would count on it.
_REST = r"(?:(?!,? ?\b(?:and|aur|then|also|plus)\b,? (?:please )?(?:add|send|get|give|order|make|bring|i want|remove)\b|, ?(?:add|send|get|give|order|make|bring|i want|remove)\b)[^.!?;]){0,150}"  # up to the next thing they ask for
_BEYOND = [(key, re.compile(rf"\b(?:{rx})", re.I)) for key, rx in [
    ("no_split", rf"(?:split|divide|halve) (?:the |my |our |this )?(?:bill|cost|payment|amount|total|price)\b{_REST}|(?:go|going) dutch\b{_REST}"),
    ("no_extras", r"(?:(?:do you|have you|is there|are there|there is|i have|give me|give|apply|use|add|leave|include|send me|i (?:need|want)|koi|any|got) )+(?:(?:got|have|my|the|a|an|any|some|proper|gst|tax) )*"
                  r"(?:(?:coupons?|promo ?codes?|vouchers?|invoice)\b(?: (?!(?:and|aur|plus|also)\b)\w+){0,6}|(?:₹ ?|rs )?(?:\d+ (?:rs |rupees? )?)?tip\b(?! top)(?: of)?(?: ₹ ?\d+| rs \d+| \d+(?: rupees?| rs)?)?(?: (?:for|to) (?:the |my )?(?:rider|driver|delivery \w+|him|her|them))?)|(?:coupons?|promo ?codes?) (?:hai|milega|laga\w*)\b"),
    ("no_extras", r"(?:(?:please |also |can you |could you |you can ){0,4}(?:apply|use|add|put in|enter|redeem|lagao|laga do) )?(?:the |a |this |my |any |with ){0,3}(?:(?:cou?pon|cupon|promo|discount|voucher|offer) (?:code|coupon)s?|cou?pons?|cupons?|vouchers?)\b(?: (?!(?:and|aur|plus|also)\b)\w+){0,6}"),
    ("address", rf"(?:(?:and |please |also |can you |could you ){{0,4}}(?:(?:have |get )?(?:it|them|this) )?(?:deliver(?:ed)?|sent?|bring|drop) (?:it |them |this )?(?:to|at)|to) (?:my |our |the )?{u._OTHER_SPOT}\b(?:,? (?:address|instead(?! of)|please|not home|rather than home|instead of (?:my |the )?(?:home|house|(?:saved|home|usual|old) address)|not (?:to )?(?:my |the )?(?:home|house|saved|usual|old)(?: (?:address|one|place))?))*"),
    ("address", rf"(?:(?:(?:is|iss|us|mere|meri|saved|usual|purane|purani|ghar|home)(?: (?:wale|wala|ke|ka))?(?: (?:address|pate|pata))? ki jagah(?: pe| par)?) )?(?:(?:mere|meri|apne|apni|hamare) )?{u._OTHER_SPOT}(?: (?:pe|par|mein|me))? (?:hi )?(?:deliver|bhej|send|mangwa)\w*(?: (?:karwa|karwana|kara|kar|do|dena|de|lo|dijiye|kijiye|kariye|karna|hai))*(?:[ ,]*(?:(?:is|iss|us|mere|meri|saved|usual|purane|purani|ghar|home)(?: (?:wale|wala|ke|ka))?(?: (?:address|pate|pata))? ki jagah(?: pe| par)?))?(?:[ ,]*(?:saved|ghar|home|purane?)(?: (?:wale|wala|ka|ke))?(?: address)?(?: (?:pe|par))? (?:nahi|mat|na)\b)?"),
    ("no_wrap", r"(?:(?:please |also |can you |could you |would you |if you could ){0,4}(?:do|get|have|make|add|arrange|want|need|send|pack|with|and) )?(?:it |them |this |the order |some |the |a |as ){0,3}(?:gift[ -]?(?:wrap\w*|pack\w*)|wrap\w* (?:it |them |this )?(?:up )?(?:as a gift|nicely|for a gift|like a gift))\b(?: (?:for it|please|too|also|kar do|kar dena|karwa do|bhi|on it|it))*"),
    ("no_side_things", r"(?:(?:please |also |can you |could you |and |with |send |add |include |give me |get me |throw in |i need |need |put in ){0,4})?(?:(?:some|a few|few|extra|more|lots of|plenty of|zyada|thode|the|\d) ){1,3}(?:paper )?(?:napkins?|tissues?|cutlery|spoons?|forks?|sachets?|ketchup|straws?)\b(?: (?:bhi|too|also|please|bhej\w*|daal\w*|rakh\w*|do|dena|dijiye|with it|with that|in the bag|along))*"),
    ("no_cab", r"(?:(?:please |also |can you |could you |and |i need |need |book |get |call |arrange ){0,4})(?:me )?(?:a |an |the )?(?:cab|taxi|uber|ola|auto|ride)\b(?: (?:for|at|by|to|around)? ?(?:me|\d{1,2}(?::\d\d)?(?: ?(?:am|pm|baje))?|tonight|home))*(?: (?:book|bula|mangwa|bhi|kar) ?(?:do|dena|de|lo)?)*"),
    ("only_now", r"(?:(?:and|but|also|please) )*(?:can|could|will|would|may) (?:the |my )?(?:delivery|order|food|it|that|this) (?:be|come|arrive|reach|get here|be delivered|be sent)(?: here| delivered)?(?: (?:at|for|around))? \d{1,2}(?::\d\d)? ?(?:am|pm|baje|o'?clock)\b(?: (?:tonight|today|tomorrow|instead(?: of (?:right )?now)?|not (?:right )?now|please))*"),
    # "can you schedule the delivery for 9 pm instead of now?", said beside a dish
    ("only_now", r"(?:(?:and|but|also|please|can you|could you|will you|would you|can i|i'd like to|i want to) )*(?:schedule|set|book|time|plan) (?:the |my |an? |this |it |that |them )?(?:order |delivery |drop-?off )?(?:to (?:arrive|come|be delivered) )?(?:for|at|around|by|to) (?:tomorrow |tonight )?(?:at )?\d{1,2}(?::\d\d)? ?(?:am|pm|baje|o'?clock)\b(?: (?:tonight|today|tomorrow|instead(?: of (?:right )?now)?|not (?:right )?now|please))*"),
    ("only_now", r"(?<=, )(?:and |but |please )?(?:bring|deliver|send|bhej\w*)(?: (?:it|that|them|this|do|dena))? at \d{1,2}(?::\d\d)?(?= ?(?:$|[,.!?]))"),
    ("only_now", r"(?:(?:and |but |make (?:that|it) |have (?:it|them|that) |please |i want |can you |could you ){0,3})(?<!schedule a )(?<!schedule my )(?<!schedule the )(?:deliver\w*|send|sent|bring|delivery|bhej\w*)(?: (?:it|that|them|this|karna|do|dena))?(?: scheduled| set)?(?: (?:for|at|around|after|exactly|by))+ \d{1,2}(?::\d\d)? ?(?:am|pm|baje|o'?clock)\b(?: (?:tonight|today|instead(?: of (?:right )?now)?|not (?:right )?now|please|tak))*|\d{1,2} ?(?:pm|am|baje) (?:ko |tak |pe )?(?:bhej\w*|deliver\w*|chahiye)(?: (?:do|dena|dijiye|karna|abhi nahi))*"),
    ("only_now", r"[a-z ]{2,30}? (?:tomorrow|kal)(?= (?:and|aur)\b.{1,40}\b(?:now|abhi)\b)|(?<=now )(?:and|aur) [a-z ]{2,30} (?:tomorrow|kal)\b|(?:the )?(?:(?:half|one|some|\d|a few) (?:right )?now(?: and|,)? (?:the )?)?(?:half|rest|other(?: half| one)?|remaining|one|\d) (?:later|at \d{1,2}(?::\d\d)?(?: ?(?:am|pm))?(?! (?:rs|rupees))|after \d+ (?:hours?|hrs?)|tomorrow|tonight at \d+)\b"),
    ("no_reminder", rf"(?:remind (?:me|us)(?! (?:what|which|how|of|again))|set (?:a |an |me a )?(?:reminder|alarm)|(?:mujhe )?yaad (?:dila|kara)\w*)\b{_REST}"),
    ("no_rider", rf"(?:please )?(?:call|ring|phone|text|message|msg|ping) me (?:when|once|before|after|as soon as|if)\b{_REST}|(?:tell|ask|message|call|text|inform|contact) (?:the |my |your )?{_RIDER}\b{_REST}|(?:give me |what is |share )?(?:the |my )?{_RIDER}(?:'?s)? (?:ka |ki )?(?:phone |mobile |contact )?(?:number|details)\b{_REST}|(?:(?:can|could) you )?(?:please )?(?:make sure |see that )?(?:(?:it is|it's|its|i get|there is|send|with|get|want) )?(?:a |an )?(?:different|another|other|new|better|same|female|lady) {_RIDER}{_REST}|(?:can|could|will|would) (?:the |my |your )?{_RIDER} (?!still\b|be\b|reach|arrive|come$){_REST}|{_RIDER} ko (?:bol|bata|call|phone|msg|keh)\w*{_REST}"),
    ("only_yours", rf"(?:to|for) (?:my |our |the |a )?(?:(?:next[ -]door|upstairs|downstairs) )?neighbou?r(?:s|'s)?\b|as a (?:surprise|gift)\b|anonymously|(?:but )?(?:don'?t|do not|without) tell(?:ing)? (?:them|him|her|anyone)\b{_REST}|(?:with a (?:note|card) saying)\b{_REST}"),
]]


_AT_HOME = r"(?:(?:my|the|our|usual|saved|home|old|regular|registered|default|current|existing|same|purane?|ghar|mere|wale|wala|house|ke|ki) )*(?:addresses|address|addy|adress|addres|one|home|house|place|location|pate|pata|ghar)"
_SAVED_ADDRESS = re.compile(rf"\b(?:instead of|rather than|and not|not) (?:to |at )?{_AT_HOME}\b|\b{_AT_HOME} (?:ki jagah|ke badle|ke bajaye|se alag|se alway|nahi|pe nahi|par nahi)\b"
                            r"|\b(?:while |and |but |just )*(?:keep\w*|leav\w*) (?:everything|all|the rest|rest|the order)(?: else)?(?: (?:the |exactly |just )*(?:same|as (?:it )?is|as they are|unchanged))?\b|\b(?:everything|all|the rest) else (?:is |stays |remains |should be |can )*(?:the )?(?:same|fine|ok|okay|good|stay|remain)(?: the same| as (?:it )?is)?\b"
                            r"|\bnothing else(?: (?:changes|needs to change|to change|should change|is changing))?\b|\b(?:no|without) (?:other )?chang(?:es?|ing) (?:to |in )?(?:anything|the order|else)?(?: else)?\b|\b(?:baaki|baki|aur|kuch)(?: (?:sab|kuch|aur|order))* (?:same|waisa hi|wahi|theek|nahi badal\w*|mat badal\w*|change mat\w*|nahi change)(?: (?:rakhna|rehne do|hai|karna|rahe))?\b")
_LED_TO = re.compile(r"(?:\b(?:and|aur|also|please|then|or|can you|could you|actually|wait|oh|make that|make it)[ ,]{1,2}){0,4}\|")  # what joined it to the rest


_SIDE_WORDS = ("wrapping", "wrapped", "napkins", "tissues", "cutlery", "coupon", "discount", "straws", "spoons", "office", "chutney", "ketchup", "candles")


@functools.lru_cache(4096)
def _side_word(word: str) -> str:
    """"Napcins", "wrpping": what they ask for beside the food, typos forgiven."""
    if word in _SIDE_WORDS or u.is_food_word(word) or u.stem(word) in {u.stem(w) for w in _SIDE_WORDS}:
        return word
    return next((w for w in get_close_matches(word, _SIDE_WORDS, 1, 0.82) if w[0] == word[0]), word)


_DISH_THEN_TIME = re.compile(r" (?:please )?(?:(?:for|at|around) \d{1,2}(?::\d\d)? ?(?:am|pm|baje|o'?clock)(?: (?:tonight|today|tomorrow|instead(?: of (?:right )?now)?))*|(?:for )?tomorrow(?: (?:morning|afternoon|evening|night))?(?: (?:at|around) \d{1,2}(?::\d\d)?(?: ?(?:am|pm|baje|o'?clock))?)?)(?: please)?(?= *(?:$|[,.;!?]))")
_NOT_THE_ORDER = re.compile(r"\b(?:open\w*|clos\w*|available|had|ate|ordered|was|were|coming|come|party|match|meeting|did|yesterday|kal|half|now|later)\b")


def beyond(text: str) -> tuple[list[str], str]:
    """"One dosa, and remind me to order dinner at 8": what cannot be done, and the rest of the message."""
    rest, keys = re.sub(r"[a-z]{6,}", lambda m: _side_word(m[0]), normalize(text)), []
    if m := _DISH_THEN_TIME.search(rest):  # "one chettinad chicken for 9 pm" was ordered for now, without a word about nine
        before = re.split(r"[,.;!?]", rest[:m.start()])[-1]
        if "#" in whole.mark(before, []) and not _NOT_THE_ORDER.search(before):
            rest, keys = (rest[:m.start()] + rest[m.end():]).strip(), ["only_now"]
    for key, rx in _BEYOND:
        rest, n = rx.subn("|", rest)
        keys += [key] * bool(n)
    if "address" in keys:  # "to my office instead of the saved one, nothing else changes": all of it was about the address
        rest = _SAVED_ADDRESS.sub(" ", rest)
    rest = re.sub(r"^[ ,.;]*(?:and|aur|then|also|plus)\b", " ", _LED_TO.sub(" ", rest)) if keys else rest
    return keys, re.sub(r"\s+", " ", rest).strip(" ,.;!?") if keys else text


_CLAUSE = re.compile(r"\s*[.!?;]+\s*|\s*,\s*(?:(?:and|aur|but|so|then|anyways?) )*|\s+(?:and|aur|but|so|then|anyways?)\s+(?=(?:please |pls )?(?:send|get|give|order|add|bring|i want|i need)\b)")
_OTHER_APP = re.compile(r"\bcancel\b.*\b(?:swiggy|zomato|uber ?eats|eatsure|dominos?|other app)\b")


def two_things(text: str, city: str, has_order: bool) -> tuple[list[str], str]:
    """"Can you deliver to the station? Misal pav": what code has a set answer to, and the food, which must not be lost over it.
    A part that says anything about what they can or cannot eat stays where it is."""
    parts = [p for p in _CLAUSE.split(normalize(text)) if p and p.strip()]
    if len(parts) < 2:
        return [], text
    keys, kept = [], []
    for p in parts:
        if u._TELL_ME_IF.search(p) and _UNKNOWN_TO_US.search(p):
            keys.append("not_listed")
            continue
        key = ("address" if u.ADDRESS.search(p) or u.for_another_city(p, city) else "sorry_only" if u.complains(p) or _MISSING.search(p) or not has_order and _NEVER_CAME.search(p) else
               "no_cancel" if _OTHER_APP.search(p) or not has_order and re.search(r"\bcancel (?:my|the|that) (?:\w+ )?order\b", p) else "")
        got = u.read(p)
        if key and not (got.allergens or got.maybe or got.unlabelled or got.uncheckable or got.diet or got.has_limits or key == "address" and _names_food(got)):
            keys.append(key)
        else:
            kept.append(p)
    rest = ", ".join(kept)
    return (list(dict.fromkeys(keys)), rest) if keys and _names_food(u.read(rest)) else ([], text)


_MISSING = re.compile(r"\b(?:last|previous|yesterday'?s?|pichh?l[ai]) (?:order|time|delivery)\b.*\b(?:missing|forgot\w*|without|short|late|spilled|spilt|leaked)\b")
_NEVER_CAME = re.compile(r"\brefund\b|\border\b.*\b(?:never|didn'?t|did not|hasn'?t|not) (?:arrived?|came?|reach(?:ed)?|show(?:ed)? up)\b")
_UNKNOWN_TO_US = re.compile(r"\b(?:local|fresh|frozen|farmed|imported|authentic|genuine|home ?made|hygienic|clean|organic|wild|real)\b")
_UNTOLD = re.compile(r"^(?:(?:wait|hmm+|ok|okay|so|but|and|btw)[ ,]+)*(?:is|are|was|will|does|do they|who|which|whose|what kind of)\b.*(?:\b(?:authentic|genuine|home ?made|hand ?made|hygienic|(?:place|kitchen|restaurant|it) (?:\w+ )?clean|frozen|farmed|imported|staff|chef)\b|\b(?:river|sea|lake|farm|freshwater)\b.*\bor\b|\b(?:goat or lamb|lamb or goat|bone ?less or)\b"
                     r"|\b(?:cutlery|spoons?|forks?|napkins?|packaging|chutney|sauce|pickle|papad)\b.*\b(?:included?|come|comes|with it|provided)\b)|\bwhere(?:'s| is| are) (?:it|this|that|they|the (?:dish|food|meat|chicken|fish)) (?:made|from|cooked|prepared|sourced)\b|^who (?:cooks|cooked|makes|made)\b")


def asks_untold(text: str, msg: u.Message, empty: bool) -> bool:
    """"Is it river fish or sea fish?", "is the biryani authentic?": nothing on a menu says so."""
    return bool(_UNTOLD.search(normalize(text))) and (not empty or _names_food(msg)) and not (msg.allergens or msg.has_limits or msg.unlabelled)


_AT_TIME = re.compile(r"\b(?:available|open|milega|milegi|milta|serve[ds]?|can i (?:get|order|have))\b.*\b(?:(?:after|till|until|past|before|at|by) (?:\d{1,2}(?::\d\d)? ?(?:am|pm|baje)?|midnight|night)|late(?: at)? night|raat (?:ko|mein))\b")


def asks_dish_hours(text: str, msg: u.Message) -> bool:
    """"Is vada pav available after 11 pm?": the hours of the places that sell it."""
    t = normalize(text)
    return bool(_AT_TIME.search(t)) and ("?" in text or re.match(r"(?:is|are|can|will|do|does|kya)\b", t) is not None) and _names_food(msg) and not msg.restaurant


_PICTURE = re.compile(r"\b(?:see|show|send|have|share|is there|any|dikhao|dikha)\b.{0,20}\b(?:pictures?|photos?|pics?|images?|video)\b|\bwhat does .{2,40} look like\b")
_HALF_OF_THAT = re.compile(r"^(?:(?:no|actually|oh|wait|hmm|ok|sorry|make it|just|only|give me)[ ,]+)*(?:half (?:of )?(?:that|it|as many|them)|(?:make it )?half|aadha (?:kar do|kardo))[ .!]*$")


def asks_picture(text: str) -> bool:
    return bool(_PICTURE.search(normalize(text)))


def halve(text: str) -> bool:
    """"Double it", then "actually half of that": the number of plates."""
    return bool(_HALF_OF_THAT.match(normalize(text)))


_AFTER_YES = re.compile(r"\b(?:can|could|may) i (?:still |also |even )?(?:change my mind|cancel|change it|change the order|back out|take it back)\b.{0,20}\b(?:after|later|once|when)\b|\border ke baad cancel\b.*\b(?:sakta|sakti|sakte|hoga)\b")


_IF_EXACT = re.compile(r"\b(?:\d+ ?min\w*|time|eta)\b.{0,30}\b(?:real|exact|accurate|guarantee\w*|guess|estimate\w*|promise[ds]?|for sure|pakka)\b|\b(?:real|exact|accurate|guaranteed?|estimated?) (?:time|eta)\b")


def asks_if_exact(text: str) -> bool:
    """"Is 60 minutes the real time or a guess?\""""
    return "?" in text and bool(_IF_EXACT.search(normalize(text)))


def asks_after_yes(text: str) -> bool:
    """"Can I change my mind after I say yes?\""""
    return bool(_AFTER_YES.search(normalize(text)))


_HALF_PRICE = re.compile(r"\b(?:half|aadh[ei]) (?:of )?(?:the |that |this |its )?(?:price|cost|amount|money|daam|rate|paise)\b|\bhalf (?:of )?(?:that|as much)\b")


def half_price(text: str, msg: u.Message) -> bool:
    return bool(_HALF_PRICE.search(normalize(text))) and not (_names_food(msg) or msg.restaurant or msg.max_total)


_SERVES = re.compile(rf"\b(?:enough|sufficient|kaafi|kafi|serves?|feeds?)\b.{{0,20}}?\b(?P<n>{u._N})\b(?: (?:people|persons?|of us|log|logo\w*|adults|kids|guests))?|\b(?P<n2>{u._N}) (?:people|persons?|log|logo\w*) (?:ke liye )?(?:kaafi|kafi|enough)\b|\bhow many (?:people|persons?)\b.{{0,45}}\b(?:serve|feed|for|enough)\w*")


def asks_serves(text: str) -> int | None:
    """"Is that enough for 2 people?": for how many, or 0. No menu tells how many a dish serves."""
    t = normalize(text)
    m = _SERVES.search(t)
    if not m or not ("?" in text or re.match(r"(?:is|are|will|would|does|do|how|kya)\b", t)):
        return None
    return u._number(n) if (n := m["n"] or m["n2"]) else 0


_COLOUR = re.compile(r"\b(?:refuses?|hates?|dislikes?|avoids?|won'?t (?:eat|touch)|doesn'?t (?:eat|like)|don'?t (?:eat|like)|no|nothing|without)\b.{0,12}\b(?:green|red|yellow|orange|colou?r\w*)\b(?! (?:chill?i|chutney|sauce|curry|peas?))")


def minds_colour(text: str, msg: u.Message) -> bool:
    """"My kid refuses anything green": no menu tells the colour."""
    return bool(_COLOUR.search(normalize(text))) and not (_names_food(msg) or msg.restaurant or msg.maybe)


_TAKE_OUT = re.compile(r"^(?:(?:no|ok|okay|please|and|but)[ ,]+)*(?:remove|drop|delete|without|skip|take out|leave out|no) (?:the |any |that )?(?P<what>[a-z ]+?)(?: please)*[ .!]*$")


def takes_out(text: str) -> list[str]:
    """"Remove the fish", with nothing in the cart yet but dishes with fish on offer."""
    m = _TAKE_OUT.match(normalize(text))
    words = u.read(m["what"]).words if m else []
    return words if words and all(map(u.is_food_word, words)) else []


def dislikes_and_wants(text: str, msg: u.Message) -> str | None:
    """"I hate paneer, send dal": the order in it. What they do not like stays in `msg.without`."""
    if not u.only_disliked(msg):
        return None
    parts = [p for p in re.split(r"\s*[,.;!]+\s*|\s+(?:so|to|but)\s+", normalize(text)) if p.strip()]
    wants = [re.sub(r"\bhi\b", "", p).strip() for p in parts if not u._DISLIKES.search(p)]  # "dal hi": dal, then
    return ", ".join(wants) if len(wants) < len(parts) and wants and _names_food(u.read(", ".join(wants))) else None


def beside(text: str) -> tuple[str, str] | None:
    """"When does the kitchen close, and send a dabeli": the question beside the order, and the order."""
    parts = [p.strip() for p in re.split(r"[.?!;]+\s+|\s*,\s*(?:and|aur|also)\s+|\s+(?:and|aur|also)\s+", text.strip()) if p.strip(" .?!")]
    if len(parts) != 2:
        return None
    for asked, order in (parts, parts[::-1]):
        a, o = u.read(asked), u.read(order)
        if not _names_food(a) and _names_food(o) and (asks_hours(asked) or aside(asked + "?", a, True) in ("no_payment", "no_human")) and u.certain(order, o, True):
            return asked + "?", order
    return None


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

_TURN = re.compile(r"\s*[,.;-]+\s*nahi[ ,]+(?=(?:do|ek|teen|cha+r|paanch|\d+)\b)|[ ,.;-]*\b(?:(?:no|oh|ah|uh|er|oops|arre|um|and)[ ,]+)*(?:wait|actually|sorry|scratch that|on second thoughts?|ruko|nahi nahi|no no|i mean|i meant)\b(?:[ ,.;-]+(?:wait|no(?=[ ,.;-]+(?:i mean|wait|\d|make))|i mean|i meant|sorry|actually)\b)*[ ,.;-]*(?:no[ ,.]+(?=\d))?|\s*[,.;-]+\s*(?:hmm|oh|um|uh)?[ ,.]*\bno[ ,.]+(?=(?:make|i|let'?s)\b)")
_DROPS = re.compile(r"^(?:no|skip|drop|cancel|remove|without|forget|not) (?:the |any )?(.+)$|^(.+?) (?:nahi|hata do|mat)$")
_SETS = re.compile(rf"^(?:(?:make|let's make|let's do|change|i want|i need|i meant|want|get|give me|just|only)[ ]+)*(?:(?:it|that|them|the|those)\b ?)*(?P<dish>[a-z][a-z ]*?)??\s*(?:(?:to|into|be) )*(?P<count>{u._N})(?: plates?| instead| please| kar do| kardo| kar dena| de do| bhej do)*$")
_ONLY = re.compile(r"^(?:just|only|sirf) (?:the )?([a-z ]+)$")
_BY_ONE = re.compile(rf"^(?P<count>{u._N}) (?P<way>less|fewer|more|kam|aur)$")
_COUNTED = re.compile(rf"^(?:(?:make|make it|i want|i need|i meant|want|get|give me|just|only)[ ]+)*(?P<count>{u._N}) (?P<dish>[a-z][a-z ]*)$")


def corrected(text: str) -> str | None:
    """Someone changing their mind half way through one message. What they ended up with, or None if any part of it is not plain."""
    t = normalize(text).strip(" .!")
    t = re.sub(r"\s*[—–]\s*", " - ", re.sub(r"\b(?:plates?|portions?|packets?|packs?|servings?|orders?) of\b ?", "", t))
    parts = _TURN.split(t, maxsplit=1)
    if len(parts) != 2 or not all(parts) or "?" in text:
        return None
    msg = u.read(parts[0])
    if len(tail := whole.fresh_start(parts[0], parts[1])) > 0:
        return tail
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
    for step in (re.sub(r" (?:total|in total|only|altogether)$", "", s.strip()) for s in re.split(r",|\band\b|\bbut\b|\baur\b", parts[1])):
        if not step:
            continue
        if (m := _ONLY.match(step)) and (line := find(m[1])):
            want[:] = [line]
        elif len(want) == 1 and re.sub(r"\d+|\b(?:one|two|three|four|the|a)\b", " ", step).strip() and not re.search(r"\d", step) and {*map(whole.meant, step.split())} - {"the", "a"} <= {*map(whole.meant, want[0][0].split())}:
            continue  # "4 grilled chicken bowls, i mean chicken bowls": the same thing again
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
