"""Deterministic reading of a chat message (English, Hinglish and Hindi).

This is the safety-relevant half of understanding: limits, allergies and yes/no must not depend on a
model's mood. Free-form food wishes are left to the planner.
"""

import functools
import re
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from difflib import get_close_matches

from ..config import CITIES, CITY_ALIASES
from ..guardrails import ALLERGEN_ALIASES
from ..services.catalog import (
    DESCRIBES,
    MADE_OF,
    described,
    fix_typos,
    is_food_word,
    known_food,
    restaurant_names,
    sounds_like_food,
    stem,
)
from . import whole
from .normalize import normalize

_NUM = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
        "ten": 10, "dozen": 12, "couple": 2, "ek": 1, "do": 2, "teen": 3, "char": 4, "chaar": 4, "paanch": 5, "das": 10}
_GET = r"(?:mangwa\w*|manga\w*|bhej\w*|laga|order)"
# "Theek hai do mangwa do": the first "do" is two, the last is "please". After a verb ("kar do bhej do") it is never two.
_DO_IS_TWO = rf"(?<!kar )(?<!laga )(?<!bhej )(?<!mangwa )(?<!manga )(?<!bana )(?<!de )(?<!la )\b(do) (?={_GET}\b)"
_JUST_N = rf"^(?:(?:yes|yeah|ok|okay|sure|haan|theek hai|fine|alright|cool)[ ,]+)*(?:order|get|send|bring|i'?ll take|i'?ll have|give me|get me|mangwao) {'{n}'}(?: of (?:it|them|those|that))?(?: please| pls)?[ .!]*$"
_N = r"(\d{1,2}|" + "|".join(w for w in _NUM if w != "do") + r"|do(?=\s+(?:plate|log|logon|kar|chahiye|bana)))"

# --- yes / no ---------------------------------------------------------------------------------

_YES_CORE = set("yes yep yeah yup yess ya y ok okay okey sure confirm confirmed proceed absolutely definitely "
                "haan han haa ha haanji hanji ji theek thik sahi pakka done alright fine correct perfect bilkul kardo certainly chalega chalegi lgtm agreed agree yea yass yaas bet absolutely aye".split())
_YES_FILL = set("please pls thanks thank you go ahead place it the this my order do now kar karo do de dena hai h na "
                "looks good great works well i am sir bhai yaar mangwa mangwao bhej bhejo it's its yes chalo pls bro boss man genie jaldi jaldi se fast quickly asap send then so just  all with that and that's thats let's lets dijiye dijie kijiye right for me us you can will yahi yehi wahi wala wali final bas bet rn uh huh yeh ye isko ise jee aap placed rakh rakho rakhdo rakhna cool nice awesome lovely sweet wonderful excellent superb badhiya mast ready happy already kindly beta dear friend buddy mate dude chalo chaliye finalize finalise submit whole entire everything here there on in up".split())
_YES_SPELLED = {re.sub(r"(.)\1+", r"\1", w): w for w in _YES_CORE | _YES_FILL if len(w) > 2}
_YES_PHRASE = re.compile(r"\b(go ahead|go on and|place (it|the order|my order|order|this order)|do it|order it|(order )?kar do|"
                         r"lock (?:it|that|this)(?: in)?|(?:send|ship|punch|book) it|order lock kar(?:o| do)|order (?:book|place|confirm|final|done) kar(?:o| do| de| dijiye)|looks good|order karo|sounds (?:good|great|perfect)|go for it|of course|(?:that|it|this) works|works for me|let'?s (?:do it|go)|all good|mangwa (?:do|lo|dijiye)|(?:order )?laga (?:do|dijiye)|bhej (?:do|dijiye)|mangwao|kar (?:dijiye|dijie)|why not)\b")
_NO = re.compile(r"^(?:(?:actually|hmm+|um+|uh|oh|sorry|arre|bhai|yaar) )*(not (?:yet|really|right now)|hold (?:on|off)|let me think|give me a (?:minute|second|moment)|ruko|ruk ja\w*|"
                 r"abhi (?:nahi|mat|ruko)|baad mein|maybe later|i changed my mind|forget it|no|nope|nah|nahi|nahin|mat|don'?t|do not|stop|wait|not now|later|never ?mind|skip it|chh?od (?:do|de)|rehne (?:do|de)|cancel( it| that)?)\b")


_POLITELY = re.compile(r"^(?:(?:oh|hey|hi|hello)[ ,!.]+)*sorry (?:to (?:bother|trouble|disturb) you|for (?:the|all the) (?:trouble|bother|confusion|wait))(?: again)?[ ,.—–-]+|\bi (?:think|suppose|guess),? (?:we (?:can|could|are good to|should)|it(?:'s| is| would be| will be) (?:fine|okay|ok|good|alright) to)(?= (?:please )?(?:go ahead|place|proceed|confirm|order)\b)|\bif you could(?= (?:please )?(?:go ahead|place|proceed|confirm)\b)|\bif (?:it'?s|that'?s) (?:ok|okay|fine|alright)(?=[ ,]+(?:please |then )*(?:go ahead|place|proceed|confirm))|\b(?:that|it) would be (?:great|wonderful|lovely|perfect|nice|fantastic)\b|\b(?:with|to) placing(?= (?:the|this|that|my|it))|\bsure thing\b|\ball (?:sorted|set|good)(?: now)?\b|\bsab (?:theek|thik|sahi|set)(?: hai)?\b|(?<![a-z])(?:cheers|beta|ab|fr|bet)(?![a-z])|\b(?:i(?:'d| would)(?: (?:really|greatly|very much|truly|so))*(?: (?:appreciate|love|like|want|be (?:grateful|happy|glad|delighted|thankful)))(?: (?:it|that|for you))*(?: if you(?: could| would| can)?| to)?"
                       r"|would you (?:be so kind as to|kindly|please)|be so kind as to|i(?:'m| am) happy (?:with (?:it|that|this|the order)|to (?:proceed|go ahead|confirm)))(?=[ ,.]+(?:to |please |kindly |just )*(?:go|went|going|place|placed|proceed\w*|confirm\w*|order|have|see|do|did)\b)[ ,]*(?:went ahead(?: and| with)?)?")


def _yes_word(word: str) -> str:
    """The word of a yes this was meant to be. Only the long ones may be misspelled, and nothing that is a word of its own is touched."""
    if word in _YES_CORE | _YES_FILL or word in ("plate", "plates", "incorrect", "imperfect", "replace", "misplace", "displace", "disorder", "reorder", "ordered", "heads", "behead", "older", "piece", "peas", "leave", "head", "alone", "collect", "border"):
        return word
    if word in ("ahed", "yaa", "yaah", "yea"):
        return "ahead" if word == "ahed" else "yes"
    if known := _YES_SPELLED.get(re.sub(r"(.)\1+", r"\1", word)):
        return known
    return next(iter(get_close_matches(word, ("please", "place", "order", "confirm", "correct", "ahead", "absolutely", "definitely", "perfect"), 1, 0.8)), word) if len(word) > 4 else word


def is_yes(text: str) -> bool:
    """True only when the whole message is agreement. 'yes but make it two' is an edit, not a yes."""
    if re.search(r"\balready\b|\border (?:is )?ready\b|\border (?:is |has been |got )?placed\b|\bto mine\b|\b(?:i'?m |i am )?done (?:with|ordering)\b", normalize(text)):  # said of an order that they think is there
        return False
    words = re.findall(r"[^\W\d_]+(?:'[a-z]+)?|\d+", re.sub(r"\b(?:that|this|it) is (?=correct|right|perfect|fine)|\bsame (?=order (?:place|confirm|kar|laga|book))", "", normalize(text)))
    if whole.agrees(text):
        return True
    if (placed := re.sub(r"\b(?:put|push) (?:it|this|that|(?:the|my|this|that) order) through\b", "place the order", normalize(text))) != normalize(text):
        return "?" not in text and is_yes(placed)  # "yes, put the order through"
    if (polite := _POLITELY.sub("", normalize(text))) != normalize(text):  # "yes, I would appreciate it if you went ahead and placed this order"
        return is_yes(polite)
    if not words or len(words) > 14 or "?" in text or words[0] in ("na", "nah") and len(words) > 1:  # "na, yes": which of the two?
        return False
    words = [_yes_word(w) for w in words]  # "yess pleasse place the orrder"
    phrase = _YES_PHRASE.search(" ".join(words))
    if re.search(_DO_IS_TWO, normalize(text)):
        return False
    if any(w not in _YES_CORE | _YES_FILL for w in _YES_PHRASE.sub("", " ".join(words)).split()):
        return False
    return bool(phrase) or any(w in _YES_CORE for w in words)


_PICK = [
    (0, re.compile(r"\b(?:the )?(?:first|1st|pehla|pehli|pehle)(?: (?:one|wala|wali|option))?\b|\b(?:option|number) (?:1|one)\b|^1$")),
    (1, re.compile(r"\b(?:the )?(?:second|2nd|doosra|dusra|doosri|dusri)(?: (?:one|wala|wali|option))?\b|\b(?:option|number) (?:2|two)\b|^2$")),
    (2, re.compile(r"\b(?:the )?(?:third|3rd|teesra|tisra|teesri)(?: (?:one|wala|wali|option))?\b|\b(?:option|number) (?:3|three)\b|^3$")),
    (-1, re.compile(r"\b(?:the )?last (?:one|option)\b|\b(?:the )?(?:aakhri|akhri)(?: (?:wala|wali))?\b")),
]
_PICK_FILL = set("i'll i'd i will would take have want get me add go with like that one chahiye wala wali mujhe please pls for "
                 "then so well actually just maybe we we'll le lo lunga loonga lungi hmm um give".split())
_TAKE_IT = re.compile(r"\b(?:take|have|get|get me|want|add|give me|go with|le lo|lunga|loonga|lungi) (?:it|one|that|that one|this|this one|them|wahi|yahi)\b|"
                      r"\b(?:wahi|yahi|ye|yeh) (?:chahiye|de do|kar do|wala)\b")


def picked(text: str) -> int | None:
    """'yes, the first one' -> 0. None when the message says anything beyond which option it wants."""
    low = normalize(text).strip(" .!")
    for n, rx in [*_PICK, (0, _TAKE_IT)]:  # "I'll take it": the one just described, or the first of several
        if rx.search(low):
            rest = re.findall(r"[a-z']+|\d+", rx.sub(" ", low, count=1))
            return n if all(w in _YES_CORE | _YES_FILL | _PICK_FILL for w in rest) else None
    return None


_CALL_OFF = re.compile(r"\b(?:don'?t|do not|not|won'?t) (?:want to |going to |wanna |gonna )?(?:order(?:ing)?|plac(?:e|ing)|buy(?:ing)?|proceed|confirm)\b|"
                       r"\b(?:order|abhi|aaj|ab) (?:mat|nahi|na) (?:karo|karna|kar|chahiye|lagana|bhejna|bhejo)\b|\bmood (?:change|off|badal\w*|nahi)\b|\bnahi (?:karna|lena|mangwana)\b")


def is_no(text: str) -> bool:
    """'no thanks' declines. 'no, make it two' and 'no peanuts' are instructions, not answers."""
    t = normalize(text)
    if ADDRESS.search(t) or re.search(r"(?<!don't )(?<!not )(?<!mat )\b(?:add|also|swap|change (?:it|to)|make it|instead|cheaper|faster)\b", t):
        return False
    if wants_both(text) or re.search(r"\d", t) and EDIT_QTY.search(t):  # "wait, 3"
        return False
    if clears(t):  # "never mind, clear it" asks for more than no order
        return False
    msg = read(text)
    if _CALL_OFF.search(t) and len(t.split()) <= 10:  # "no don't order right now", "mood change ho gaya"
        return not (msg.allergens or msg.unlabelled or msg.quantity or msg.restaurant or msg.max_total or msg.max_eta
                    or any(is_food_word(w) for w in [*msg.words, *msg.without]))
    if not _NO.match(t) or len(text.split()) > 6 or "?" in text and len(t.split()) > 3:  # "wait, is this place clean?"
        return False
    return not (msg.has_limits or msg.unlabelled or msg.quantity or any(is_food_word(w) for w in msg.words))


# --- everything else --------------------------------------------------------------------------

_ALLERGEN = "|".join(sorted((a.replace("_", r"[ _-]?") for a in ALLERGEN_ALIASES), key=len, reverse=True))
_TREE = r"(?:tree[ -]nuts?|shell[ -]fish|sea[ -]food|" + _ALLERGEN + ")"
_LIST = rf"((?:{_TREE})(?:(?:\s*[,/&]\s*|\s+)(?:(?:and|or|aur|ya|no|nor)\s+)?(?:any\s+)?(?:{_TREE}))*)\b"
_CANNOT = r"(?:can'?t|cannot|can not|don'?t|do not|never|shouldn'?t|must not)"
_AVOID = [
    re.compile(rf"\b(?:no|without|avoid|avoiding|skip|minus|bina|bagair|zero|hold|leave out|leaving out|free (?:of|from)|"
               rf"not? any|no traces? of|stay away from|sensitive to|react(?:s|ion)? to|anaphyla\w+ (?:to|from)|"
               rf"{_CANNOT} (?:want|eat|have|do|take|tolerate|digest|stand|include|add|consume|be near))\s+(?:any\s+|the\s+|anything with\s+)?{_LIST}"),
    re.compile(rf"\b(?:nothing|{_CANNOT} (?:please )?(?:send|give|get|bring|show|pick|suggest|order|serve|choose|include)(?: me| us| him| her| them)? (?:anything|any (?:food|dish|dishes|item|items)|stuff|food|dishes|something)) (?:with|having|containing|that (?:has|have|contains?)|made (?:with|of|from))\s+(?:any\s+|the\s+)?{_LIST}"),
    re.compile(rf"\ballerg\w*\s+(?:to|from|hai|h|se)?\s*{_LIST}"),
    re.compile(rf"\b{_LIST}\s*-?\s*(?:free|less|allerg\w*|(?:se|ki|ka|ke)\s+allerg\w*|(?:se|ki|ka)\s+(?:problem|dikkat|reaction)|intoleran\w*|"
               rf"(?:(?:bhi|bilkul|toh|to|ekdum|zara bhi|wal[aei] ?\w*|cheez\w*)\s+)*(?:nahi|nahin|mat)|na (?:ho|daal\w*|dal\w*)|ke (?:bina|bagair)|(?:makes?|made|kills?|gives?|hurts?)\s+(?:me|my|him|her|us|them))\b"),
]
# "Dal bhej do" wants dal. "Isme namak dal do" wants salt put in.
_DAL = re.compile(r"(?<!na )(?<!mat )(?<!nahi )(?<!mein )(?<!me )(?<!isme )(?<!usme )(?<!kam )(?<!zyada )(?<!thoda )(?<!thodi )(?<!namak )(?<!mirch )\bdal\b(?! (?:do|de|du|dun|doon|dena|dein|dijiye\w*|diya|di|lo|ke|kar|na|raha|rahe)\b)")
_NEGATIVE = re.compile(r"\b(?:no|not|nothing|none|never|without|don'?t|can'?t|cannot|won'?t|doesn'?t|isn'?t|avoid|away|out|allerg\w*|sick|ill|react\w*|nafrat|chidh|"
                       r"nahi|nahin|mat|bina)\b")
# "why not paneer", "can't wait for prawns": the negative word says nothing about the food.
_IDIOM = re.compile(r"\b(?:(?:if|hope|unless|provided)(?: it| that| this)?(?:'?s| is| isn'?t| wouldn'?t be| would be| won'?t be)? (?:not |no |any |too |much |a |of |an )*trouble\b|(?:not|no) (?:too much )?trouble at all|trouble you (?:for|to|with)|(?:won'?t|will not|doesn'?t|don'?t|refuses? to|can'?t) (?:eat|want|have|like|touch) anything (?:but|except|other than|besides)|why not|can'?t (?:wait|resist|get enough|go wrong|stop (?:thinking|dreaming) (?:about|of))|don'?t forget|no (?:idea|worries|rush|hurry|doubt|problem)|nothing (?:fancy|beats|like)|"
                    r"(?:never|not|haven'?t) (?:ever )?(?:had|tried|eaten)|(?:to )?die for|dying for|(?:would|could|i'd) kill for|kyu?n na|kyo na|not bad|if you don'?t mind|don'?t mind)\b")
# What an allergen does to someone, or what they do about it. One of these next to an allergen settles it, even
# where the word is also a dish ("prawns give me hives").
_HARM = re.compile(r"\b(?:hospital\w*|emergency|epi ?pen|throat|hives?|rash(?:es)?|swell\w*|swollen|itch\w*|chok(?:e|es|ing)|breath\w*|vomit\w*|puke|throw(?:ing)? up|bloat\w*|cramps?|"
                   r"upsets?|kills?|killed|die|fatal|deadly|deathly|(?:nearly|almost) (?:died|dead|finished|passed out|did me in)|allerg\w*|intoleran\w*|react\w*|sensitiv\w*|off[ -]limits|out of bounds|no[ -]?go|not allowed|forbidden|banned|"
                   r"(?:makes?|made|gets?|got|feels?|fall) (?:me |him |her |us |them |my \w+ )?(?:very |so |really )?(?:sick|ill|unwell)|sick (?:if|when|from)|steer(?:ing)? clear|clear of|away from|"
                   r"(?:disagrees?|not (?:agree|sit well)|(?:doesn'?t|don'?t) (?:agree|sit well))|not good for|bad for|trouble|(?:can'?t|cannot|can not) (?:do|have|eat|digest|handle|process|tolerate|stomach|be near)|"
                   r"(?:cut(?:ting)? out|giv(?:en|ing) up|gave up|quit|stopped (?:eating|having)|sworn off|swore off|i'?m off|we'?re off|staying off|lay off)|"
                   # a feud with a food, and what happens after it
                   r"enem(?:y|ies)|dushman\w*|nemesis|(?:at )?war with|(?:don'?t|doesn'?t|never|can'?t) get along|not (?:on (?:good|talking|speaking|great|the best(?: of)?) terms|friends|my friends?)|no friend of|(?:hates?|hated) (?:me|my|us|him|her)|"
                   r"(?:nahi|kabhi nahi) (?:banti|bani|jamti|jamta|pachta|pachti)|(?:banti|jamti|raas) nahi|36 ka|betray\w*|destroy\w*|ruin(?:s|ed)?|wreck(?:s|ed)?|punish\w*|explodes?|balloon\w*|(?:bathroom|toilet|washroom)|"
                   r"gala (?:band|bandh|kharab|sooj)\w*|hont|chh?ath?i|seene|z[ae]h?[ae]r|jaher|poison\w*|toxic|venom|dosti (?:tod|khatam|nahi)\w*|(?:broke|break|breaking) ?up|breakup|divorce\w*|katti|"
                   r"land(?:s|ed)? (?:me|him|her|us) in|in (?:the )?er|ambulance|icu|injection|benadryl|cetirizine|avil|antihistamines?|sneez\w*|puff(?:s|y|ed)?|turns? (?:red|purple|blue|into a)|(?:red )?(?:patches|spots)|daane|chakatte|saans|ulti|ultiyan|aspataal|haspatal|"
                   r"(?:lips|tongue|face|eyes) (?:swell\w*|puff\w*|goes?|turns?|gets?)|muh (?:sooj|phool|laal)\w*|sooj\w*|soojan|"
                   r"far (?:away )?from|kryptonite|se (?:door|dur)|hajam|haja?m|pachta|pachti|suit nahi|parhez|parhej|takleef|dikkat|pareshani|khujli|sujan|tabiyat|bimaar|kharab)\b")
# Signs that a clause asks for food, so that an allergen in it is something wanted.
_ASKS = re.compile(r"\b(?:love|loves|like|likes|liked|crav\w*|favou?rite|want|wants|need|give|get|got|send|order\w*|bring|add|extra|more|some|with|please|chahiye|pasand|mann|mood|yum\w*|best|bhej\w*|mangwa\w*|khila\w*|de do|"
                   r"make|swap|switch|replace|change|instead|remove|hata\w*|badal\w*|eat|eats|breakfast|lunch|dinner|snack|khana|kar do|la do|laga do|try|let'?s|having|(?:can i|i'?ll|will|let me|could i) have|what|which|any|show|dikhao|milega|milegi|options?|lots of|make sure|for me|combo|plates?|special|fresh|tasty|good|nice|great)\b")
_LEAVE_OUT = re.compile(r"\b(?:leave|keep|take|pick)\b.{1,30}\b(?:out|away|off|aside)\b")
_NOT_ALLERGIC = re.compile(r"\b(?:not|never|no longer|isn'?t|aren'?t|ain'?t)\s+(?:really\s+)?(?:allergic|intolerant)\b(?:\s+to\s+[a-z ]+)?|"
                           r"\b[a-z]+ (?:se |ki )?allerg(?:y|ic) nahi\b")
_CELIAC = re.compile(r"\bc(?:o)?eliac(?:s|'s)?(?: disease)?\b")
# "allergic to mustard and peanuts": read the whole list, so an allergy we cannot check is noticed, not dropped.
_ALLERGY_LIST = re.compile(r"\b(?:allerg\w*|intoleran\w*|anaphyla\w*)\s+(?:to|from|of)\s+(.+?)(?=[.;!?]|$|\b(?:but|so|please|pls|under|within|"
                           r"want|order|for|in \d+|(?:and|,)\s*(?:i|we|get|order|want|show|find|give|need|suggest|something))\b)")
# "mustard and groundnut oil allergy", "sarson se allergy hai": the list comes first.
_ALLERGY_AFTER = re.compile(r"((?:[a-z]+(?:\s*[,/&]\s*|\s+)){0,6}[a-z]+)\s+(?:se\s+|ki\s+|ka\s+|ke\s+)?(?:allergy|allergies|allergic|intoleran\w*)\b")
# "4 egg biryani quick, btw allergic tree nuts": what comes after it, unless what comes just before it is the allergy ("peanut allergic").
_ALLERGIC_TO = re.compile(r"(?P<before>(?:^|[,.;!?]|\b(?:btw|by the way|also|and|but|aur|i'?m|i am|main|as|since|because|cause|coz|cuz)\b)(?P<said>[^,.;!?]{0,30}?))\ballergic (?=(?P<w>[a-z]+)(?: (?P<x>[a-z]+))?)")


def _with_to(m: re.Match) -> str:
    after = any(w and _allergen(w, typos=False) for w in (m["w"], m["x"] if m["w"] in ("tree", "all", "any", "2") else None))
    if not after:
        return m[0]
    said = re.split(r"\b(?:btw|by the way|also|and|but|aur|i'?m|i am|main|as|since|because|cause|coz|cuz)\b", m["said"])[-1]
    if re.sub(r" (?:se|ki|ka|hoon|hu|hai|hun)$", "", said.strip()).split()[-1:] and _allergen(re.sub(r" (?:se|ki|ka|hoon|hu|hai|hun)$", "", said.strip()).split()[-1], typos=False):
        return m[0]  # "peanut allergic, egg biryani do"
    return f"{m['before']}{'allergy . ' if any(_allergen(w, typos=False) and stem(w) not in _DISH_WORDS for w in said.split()) else ''}allergic to "  # on both sides of it: both, to be safe


_LIST_STARTS = re.compile(r".*\b(?:have|has|had|having|with|my|a|an|the|is|am|are|i'm|i|got|severe|serious|bad|mild|known|food|mujhe|mereko|humein|main|"
                          r"unko|usko|bete|beti|ko|hai|get|me|want|need|please|due|because|of)\b")
_NOT_AN_ALLERGEN = set("isliye islie isiliye iske liye kyunki kyuki lekin magar kha khata khati sakta sakti sakte warna any the other food foods have has had with severe serious bad mild known and are not her his their this that "
                       "about some also being anything nothing everything all most kind kinds stuff things lactose tree your our "
                       "major minor huge big real fr ngl tbh lol bro bruh literally deadass actual legit proper crazy insane bestie fam yaar bhai btw fyi note medical family strong high extreme "
                       "life threatening very super so really quite kinda ongoing lifelong new old whole genuine definite absolute total "
                       "se ki ka ke hai oil powder products product items son daughter wife husband mom dad kid".split())
_FLESH = r"(?:meat|non[ -]?veg|maans?|maas|mans|gosht|flesh|animals?)"


def _near(one: str, other: str, words: int = 4) -> str:
    """Hints are ideas, not phrases: a word of one kind close to a word of another, in either order."""
    gap = rf"(?:[ ,]+[\w']+){{0,{words}}}[ ,]+"
    return rf"\b(?:{one})\b{gap}(?:{other})\b|\b(?:{other})\b{gap}(?:{one})\b"


# A holy day, a guest or a principle that keeps meat off the plate, and what meat leaves behind in other food.
_VEG_REASON = re.compile("|".join([
    r"\b(?:mangal(?:war|vaar) (?:hai|ko nahi)|hanuman|ekadashi|janmashtami|shiv ?ratri|pooja|puja|pandit|sat+vi[ck]|cruelty[ -]free|dead animals?|plants?(?:[ -]based)? diet|"
    r"(?:went|gone|going|turned|became) (?:green|veg|vegetarian|vegan|plant[ -]based)|gelatine?|bappa|ganpati|ganesh chaturthi|(?:grows?|grown) (?:in|on|from) (?:the )?(?:soil|ground|earth|farms?|trees?))\b",
    r"\bno (?:wings?|fins?|hooves|hoofs?|beaks?|feathers?|bones?|legs|eyes)\b.{0,12}\bno (?:wings?|fins?|hooves|hoofs?|beaks?|feathers?|bones?|legs|eyes)\b",
    _near(r"creatures?|animals?|living (?:thing|being)s?|jaanwar\w*|janwar\w*", r"suffer\w*|harm\w*|hurt\w*|died?|dying|killed|cruel\w*|slaughter\w*|maar\w*|love"),
    _near(r"no|not|without|any|contains?|made|cooked|fried|prepared|uses?|used|using|hai kya", r"lard|tallow|animal fat|(?:chicken|beef|meat|bone|mutton|fish) (?:stock|broth|fat|sauce)"),
    _near(r"maans?|maas|gosht|meat|non[ -]?veg|flesh", r"se (?:door|dur)|(?:nahi|not) (?:chalta|chalega|allowed|pakta|banta|banega|cook\w*|touch)|(?:mana|manaa|banned|off limits)|nahi (?:chhoote|chhute|chhuti|chhoota|chhuta|chhooti)", 3),
]))
_DIET = [
    ("jain", re.compile(r"\bjain\b|\b(?:no|without|bina)\s+onions?\s*(?:,|and|or|&|aur|ya|nor)?\s*(?:no\s+|without\s+)?garlic\b|"
                        r"\b(?:don'?t|do(?:es)? not|doesn'?t|never|avoids?|can'?t|cannot|not|skips?)\b[^,.;]{0,12}\b(?:onions?\s*(?:,|and|or|nor|&|aur|ya)?\s*garlic|garlic\s*(?:,|and|or|nor|&|aur|ya)?\s*onions?)\b|"
                        r"\b(?:no|without|bina)\s+garlic\s*(?:,|and|or|&|aur|ya|nor)?\s*(?:no\s+|without\s+)?onions?\b|\bonion (?:and |aur )?garlic (?:nahi|free|mat)\b")),
    ("eggetarian", re.compile(rf"\b(egg?[ei]tarian)\b|\bonly (?:eat |have |take )?eggs?\b(?=.*\bno\b)|\b(?:sirf|bas) (?:egg|anda|ande) (?:kha\w*)|\beggs? (?:is |are |ok|okay|fine|chalega|chalta|allowed)[^,.;]*\b(?:no|not|but)\b.*\b{_FLESH}\b|"
                              rf"\b(?:no|not|don'?t eat|never eat|without)\b[^,.;]*\b{_FLESH}\b.*\beggs? (?:is |are )?(?:ok|okay|fine|chalega|chalta|allowed)\b")),
    ("veg", re.compile(rf"\b(?:i|we|he|she|they|main|hum|family)\b[^,.;]*\b(?:don'?t|do not|never|not|no|stopped|gave up|given up|quit|cut out|off|nahi|avoid)\b[^,.;]*\b{_FLESH}\b|"
                       rf"\b(?:gave|given|giving) up {_FLESH}\b|\b{_FLESH}\b(?: \w+)? nahi (?:kha\w*|le\w*)|\b(?:only|just|sirf) (?:eat|eats|have|take|order|do) veg\b|\bveg (?:hi )?(?:khata|khati|khate|khaata|khaati|khaate|hain|hoon|hai|family|person|household)\b|"
                       r"\b(vegetarian|pure veg|shudh|shakahari|vegan|(?:only|strictly) veg|veg only|"
                       r"(i'?m|i am|we are|we're|main|hum) (a )?(pure )?veg)\b(?! or non)|"
                       r"\b(?:i|we) (?:don'?t|do not|never) (?:eat|have|take) (?:any )?(?:meat|non[ -]?veg)|\bmain (?:non[ -]?veg|meat) nahi\b")),
]
_NOT_DIET = re.compile(r"\bnot (a )?(vegetarian|vegan|jain|veg)\b|(?<!eat )(?<!have )(?<!take )\bnon[ -]?veg\w*")
# "veg biryani" and "no meat today" describe this dish. "I am vegetarian" describes the person, and lasts.
_VEG_HINT = re.compile(r"\b(?:navratri|navratra|sawan|shravan|plants? (?:items?|food|only|stuff)|(?:only|just) plants?|(?:meat|non[ -]?veg|maans?|gosht) (?:ka|ke) (?:naam|touch|tukda|piece)\b.{0,20}\b(?:nahi|mat|na)|(?:meat|non[ -]?veg|maans?|gosht) (?:\w+ ){0,5}(?:mat|na (?:ho|daal\w*|rakh\w*))\b|no-(?:meat|non[ -]?veg)|"
                       r"(?:keep|leave) (?:the |any )?(?:chicken|mutton|meat|beef|fish) (?:and|or|aur|ya) (?:the |any )?(?:chicken|mutton|meat|beef|fish)s? (?:away|out|off)|(?:meat|non[ -]?veg|maans?|gosht) (?:bilkul|ekdum) nahi|green dot|ghaas[ -]?phoos|herbivore|rabbit food|animals? are (?:my |our )?friends|(?:had|has) (?:a |an )?(?:face|mother|pulse|heartbeat|legs|parents|eyes|wings)|"
                       # "nothing that ever walked", but not "the guests walked in" or "mutton with bones"
                       r"(?:no|not|nothing|none|never|without|avoid|anything|if it|things?)\b[^,.;]{0,25}\b(?:with (?:a |an )?(?:face|mother|pulse|heartbeat|legs|parents|eyes|bones|wings)|walked|breathed|swam|clucked|bleated)|"
                       r"jeev hatya|ahimsa)\b")
_WANTS_MEAT = re.compile(r"(?<!am )(?<!'m )(?<!are )(?<!this )(?<!it )(?<!that )\bnon[ -]?veg\b(?! (?:ok|okay|fine|allowed|chalega|chalegi|chalta|works|too|also|bhi)\b)|\b(?:some|any|something|with|want|eat|good) meat\b(?![ -]free)")
NO_VEG = re.compile(r"(?i)(?<!non )(?<!non-)\bveg (?:nahi|mat|na)\b(?: chahiye)?|\b(?:no|nothing) veg(?:etarian)?\b(?=[ ,.!?]*$| (?:no|and|please|just|only)\b|[,.;!])")  # the opposite of a wish for veg
_VEG_DISH = re.compile(r"(?<!non )(?<!non-)\bveg(?:gie|ges)?\b(?! or non)|\bmeat[ -]?(?:less|free)\b|"
                       r"\b(?:no|without|bina) \w+ (?:and|aur|or|ya|ke) (?:meat|maans?|gosht)\b|"
                       r"\b(?:no|not|without|avoid|skip|bina|don'?t want)\s+(?:any\s+)?(?:meat|non[ -]?veg\w*)\b")
_DISH_WORDS = {"paneer", "butter", "prawn", "crab", "fish", "egg"}
_MEAT = set("chicken mutton prawn crab fish egg rogan josh meat".split())
_NOT_FOODS = re.compile(r"\b(?:not (?:a |a big |much of a )?fan of|not in the mood for|(?:don'?t|not) feel(?:ing)? like|no|not|without|avoid|skip|minus|bina|bagair|except(?: for)?|anything but|everything but|other than|apart from|"
                        r"nothing(?: too)?|excluding|instead of|(?:is|are|was) not|(?:bored|sick|tired|had enough) of|don'?t (?:want|like|eat|give me|add|include)|do not (?:want|like|eat)|(?<!who )(?<!nobody )(?:hates?|hated|dislikes?|loathes?|despises?)|(?:can'?t|cannot|can not) stand|(?:doesn'?t|does not) (?:want|like|eat)|no more)\s+"
                        r"(?:(?:any|the|a|more)\s+)?((?:[a-z]+)(?:(?:\s+|\s*,\s*)(?:or\s+|and\s+|nor\s+|no\s+)?[a-z]+){0,3})")
_FOODS_NOT = re.compile(r"\b([a-z]+)\s+(?:(?:pasand|achh?[aei]) (?:nahi|nahin)|nahi|nahin|mat|na (?:ho|hon|daal\w*|dal\w*|de\w*)(?! toh?\b)|se (?:\w+ )?(?:nafrat|chidh)|ke (?:bina|bagair|alawa|siva)|chhod ke|chhodkar)\b")
# Wishes no menu can confirm. They do not stop an order; they are named on every preview.
_UNCHECKABLE = [(re.compile(rf"\b(?:{rx})\b"), name) for rx, name in [
    (r"halal", "halal"), (r"kosher", "kosher"), (r"diabet\w+|madhumeh|sugar[ -]?free|(?:no|without|less) (?:added )?sugar|(?:ko|ki) sugar (?:hai|h|ki bimari)|sugar (?:ka |ki )?(?:patient|mareez|problem)", "sugar"),
    (r"(?:high|more|extra|rich|lots of|zyada)[ -](?:in )?protein|protein[ -](?:rich|wala|wali)", "protein"), (r"keto\w*|(?:low|no|zero)[ -]carbs?", "carbs"),
    (r"(?:lose|losing|reduce|shed) (?:some |my |a few |a little )?(?:weight|fat|kilos?|kgs?)|weight[ -]loss|(?:low|fewer|less|kam)[ -]cal(?:orie)?s?", "calories"),
    (r"(?:no|without|bina) bones?|bone[ -]?less", "bones"), (r"vrat|upvas|upwas|fasting", "fasting food"), (r"organic", "organic"), (r"msg[ -]free|no msg", "MSG"),
    (r"(?:no|without|skip the|bina) onions?|onions? (?:nahi|mat|na (?:ho|daal\w*|dal\w*))", "onion"), (r"(?:no|without|skip the|bina) garlic", "garlic"),
    (r"(?:no|without|less|low) (?:oil|salt)|oil[ -]free", "oil and salt"),
]]

_CUR = r"(?:₹|rs\.?|inr|rupees?)?\s*"
_MONEY = r"(\d{1,3}(?:,\d{2,3})+|\d{2,6})"
_NOT_TIME = r"(?!\d)(?!\s*(?:min|minute|mins|hour|hr|km|%))"
_RS = r"(?:rs\.?|rupees?|rupaye|inr|bucks|/-)"
_MAX_TOTAL = [
    re.compile(rf"(?:\bbetween\s+{_CUR}\d[\d,]*\s*(?:-|–|to|and)\s*{_CUR}|₹\s*\d[\d,]*\s*(?:-|–|to)\s*{_CUR}|\b\d{{3,6}}\s*(?:-|–|to|se)\s*{_CUR}){_MONEY}{_NOT_TIME}"),
    re.compile(rf"(?:\b(?:under|below|within|less than|lower than|max(?:imum)?(?: of)?|up ?to|upto|not (?:more than|over|above)|no more than|at most|"
               rf"budget(?: is| of|:)?|cheaper than|limit(?: is| of)?|(?:don'?t|do not|never) (?:go|spend) (?:over|above|more than|beyond)|"
               rf"i(?:'ve| have)(?: only)?(?: got)?|only have|spend(?:ing)?|mere paas|for just)|<=?)\s*(?:of\s*|only\s*|about\s*|around\s*)?{_CUR}{_MONEY}{_NOT_TIME}"
               rf"(?!\s+(?:people|friends|guests|persons|plates?|members|kids))"),
    re.compile(rf"₹?\s*{_MONEY}\s*{_RS}?\s*(?:ke|se|ka|tak)\s*(?:andar|under|kam|neeche|budget|bheetar)"),
    re.compile(rf"₹?\s*{_MONEY}\s*{_RS}?\s*tak\b"),
    re.compile(rf"{_CUR}{_MONEY}\s*{_RS}?\s*(?:is (?:fine|ok|okay|my (?:limit|budget|max))|budget|max|or (?:less|under|below|cheaper)|se zyada nahi|limit)\b"),
]
_AT_LEAST = re.compile(r"\brated (?=\d(?:\.\d)? (?:or|and) (?:more|above|higher|up)\b)(\d(?:\.\d)?) \w+ \w+|"
                       r"\b(?:rated|rating)\s*(?:of|is|:)?\s*(?:above|over|at least|minimum|more than)\s*(\d(?:\.\d)?)(?:\s*stars?)?\b|"
                       r"\brat(?:ed|ing)\s*(?:of |is )?(\d(?:\.\d)?) ?\+|"
                       r"\b(?:above|over|at least|minimum|more than)\s*(\d(?:\.\d)?)\s*(?:stars?|rat\w+)\b|"
                       r"\b(\d(?:\.\d)?)\s*(?:\+\s*(?:stars?|rat\w+)|stars?\s*(?:and|or) (?:above|up|more|higher))")
# Someone unwell wants something gentle. This is about them, not about a dish.
_TOO_OILY = re.compile(r"\b(?:(?:not|nothing|isn'?t|but not|was|is|were) )?(?:be )?(?:too|so|very|that|overly|super|really|bahut|zyada|itn[aei])(?: much)? (?:oily|greasy)\b|\b(?:less|not) (?:oily|greasy)\b")
_TOO_RICH = re.compile(r"\b(?:not|nothing|isn'?t|without being|but not) (?:be )?(?:too|so|very|that|overly|super)(?: much)? (?:creamy|buttery|cheesy|milky)\b|\bless (?:creamy|buttery|cheesy)\b")
PORTION = re.compile(r"\b(?:in |but |with )*(?:a |an |the |only )*(?:(?:small|smaller|smallest|little|mini|tiny|lesser|chhot[aei]|half|aadh[aei]|quarter)[ -](?:sized? )?(?:portions?|plates?|servings?|sizes?|size)|half[ -]?plates?|(?:^|(?<=get me )|(?<=i want ))(?:a |one )?(?:small|smaller|mini)(?= (?!group|party|family|budget|snack|bite|order|meal|something|kid|child)[a-z]+(?: [a-z]+)?[ .!]*$))\b(?: size)?(?: (?:of|for)\b)?(?: please)?")
_HEAT_LEVEL = re.compile(r"\b(?:spic\w*|heat)(?: level| rating)?(?: of| at least| is| =)? (?P<n>[0-5])(?!\d|\.\d)(?: ?/ ?5)?(?:(?P<more> ?(?:or (?:more|above|higher|up)|and above|plus|\+))|(?P<less> (?:or (?:less|below|lower|under)|max(?:imum)?)))?(?! (?:plates?|portions?|people|of|x|[a-z]+s\b))")
_SOMEONE = r"\b(?:friend|dost|wife|husband|biwi|pati|girlfriend|boyfriend|gf|bf|partner|brother|sister|bhai|behen|mom|mother|mummy|dad|father|papa|roommate|colleague|cousin|other one|she|he)\b"
_EATS_MEAT = r"(?:(?:love|like|want|eat|prefer)s? (?:chicken|mutton|fish|meat|prawns?|egg)|non[ -]?veg\w*|eats? (?:everything|meat|anything|non[ -]?veg\w*)|not (?:veg\w*|a vegetarian))"
TWO_DIETS = re.compile(rf"{_SOMEONE}.{{0,12}}(?<!non )(?<!non-)\b(?:veg|vegetarian)\b.{{0,14}}\b(?:main|mai|mein|me|i|i'm)\b.{{0,8}}\b{_EATS_MEAT}\b|"
                       rf"\b(?:main|mai|i|i'm)\b.{{0,8}}\b{_EATS_MEAT}\b.{{0,14}}{_SOMEONE}.{{0,12}}(?<!non )(?<!non-)\b(?:veg|vegetarian)\b|"
                       rf"\b(?:main|mai|i|i'm)\b.{{0,8}}(?<!non )(?<!non-)\b(?:veg|vegetarian)\b.{{0,14}}{_SOMEONE}.{{0,12}}\b{_EATS_MEAT}\b")
_LEAST_HOT = re.compile(r"\b(?:least (?:spicy|hot)|mildest|lowest spice|sabse kam (?:teekh\w*|spicy|mirch\w*)|sabse (?:mild|feek[aei]))\b")
_MILD_ALLERGY = re.compile(r"\b(?:mild|slight|small)(?:ly)? (?=(?:\w+ )?(?:allerg|intoleran|reaction))|(?<=allergy )(?:is|was|isn't)(?: \w+)? (?:mild|slight|small)\b")
_MEAT_IS_FINE = re.compile(r"\b(?:fish|eggs?|chicken|mutton|prawns?|meat|non[ -]?veg)\b[^,.;]{0,12}\b(?:ok|okay|fine|allowed|chalega|chalegi|chalta|works)\b")
RATED_PLACE = re.compile(r"\b(?:restaurants?|places?|kitchens?|outlets?|joints?|eater(?:y|ies))\b")
MEAL = re.compile(r"\b(?:dinner|lunch|meal|supper|khana|khaana)\b")
_SIXTY_FIVE = re.compile(r"\b(chicken|gobi|gobhi|paneer|mushroom|fish) 65\b")
_UNWELL = re.compile(r"\b(?:(?:my |the )?(?:stomach|tummy|pet|gut|belly)\b[^,.;]{0,25}\b(?:upset|bad|ache|aches|aching|hurts?|hurting|pain|dard|kharab|bura|gadbad|off|weird|funny|strange|queasy|not (?:right|good|great|okay|ok|well|happy)|settled?|weak)|upset (?:stomach|tummy)|(?:won'?t|will not|doesn'?t|does not|not) (?:upset|hurt|bother) my (?:stomach|tummy)|(?:easy|gentle|light) on (?:the |my )?(?:stomach|tummy)|(?:stomach|tummy) ?ache|"
                     r"acidity|gastric|loose motions?|bukhar|fever|unwell|under the weather|(?:(?:don'?t|do not|not|didn'?t|doesn'?t) (?:really )?feel(?:ing)?|not feeling|not) (?:too |so |very )?(?:well|good|great|100%)(?= *(?:$|[,.;!?]|today|and|so|but))|(?:tabiyat|tabiyet)\b[^,.;]{0,20}\b(?:kharab|theek nahi|bura|down)|bimaar|"
                     r"(?:i'?m|i am|feeling|been|kid is|son is|daughter is|wife is|husband is|mom is|dad is) (?:a bit |so |very |really )?(?:sick|ill)(?! of))\b[^,.;]*")
_STARS = re.compile(r"\b\d(?:\.\d)?[ -]?stars?(?:[ -]rat(?:ed|ing))?\b")
_HOURS = r"(half an?|half|an|one|ek|aadhe|adhe|\d+(?:\.\d+)?)\s*(?:hours?|hrs?|ghante|ghanta)(\s+and a half)?\b"
_MAX_ETA = [
    re.compile(r"\b(?:in|within|under|less than|before|max|maximum)\s*(?:\d{1,3}\s*(?:-|–|to)\s*)?(\d{1,3})\s*(?:min|mins|minutes?)\b"),
    re.compile(r"(?<!after )\b(\d{1,3})\s*(?:min|mins|minutes?)\b(?! (?:ago|late|later|baad))"),
    re.compile(r"\b(?:in|within) (?:the next |like |about |around )?(\d{2})\b(?!\s*(?:%|\d|rs|rupees|bucks|people|km|percent|plates?|pieces?|different|places?|restaurants?))"),
    re.compile(rf"\b(?:in|within|under|less than|max(?:imum)?)\s*{_HOURS}"),
    re.compile(rf"\b{_HOURS}\s*(?:mein|me|ke andar|max|tak|ka (?:break|time|lunch)|hi hai|bacha|bache)\b"),
    re.compile(rf"^{_HOURS}$"),
]
# "Reduce idli by one" is no deadline: at 12:19 it was read as "by one o'clock", in 41 minutes.
_BY_SO_MANY = re.compile(r"(\b(?:reduce|decrease|increase|lower|raise|cut|bump|drop|bring|up|down|badha\w*|ghata\w*)\b[^.,;!?]{0,40}?) by (?:\d+|one|two|three|four|five|six|a couple)\b(?! ?(?:am|pm|baje|o'?clock|:\d))")
_BY_CLOCK = re.compile(r"\b(?:by|before)\s+(\d{1,2})(?::(\d{2}))?\s*(am|pm|o'?clock|baje)\b|\b(\d{1,2})\s*(baje) (?:tak|se pehle)\b|"
                       r"\b(?:by|before) (\d{1,2})(?::(\d{2}))?(?=\s*(?:[,.;!?]|$|tonight|today|sharp|please))")
_EACH = re.compile(r"\b(?:each|apiece|per (?:person|head|plate|dish|piece|portion)|a (?:plate|head))\b")
_HEAT = r"(?:spicy|spice|spices|spiciness|chill?i(?:es)?|mirch|mirchi|teekha|teekhi|masaledar|heat|hot|garam masala)"
_LOW = (r"(?:no|not|nothing|zero|without|bina|less|low|lower|kam|minimal|little|barely|hardly|avoid|easy on(?: the)?|light on(?: the)?|(?:can'?t|cannot|can not|don'?t|do not|doesn'?t|won'?t|hates?|dislikes?)"
        r"(?: (?:handle|take|stand|like|want|eat|do|tolerate|have|enjoy))?)")
_SPICED = r"(?:spicy|spice|chill?i(?:es)?|mirch\w*|teekh[ai]|masaledar)"
_NOT_HOT = re.compile(rf"(?<!you )(?<!why )\b(?:not|no|never|without|avoid|skip|don'?t|do not|doesn'?t|does not|can'?t|cannot|won'?t)"  # "I don't want anything spicy"
                      rf"(?: (?:want|like|eat|have|take|send|give|get|order|add|pick|handle|stand|to|me|us|him|her|them))*(?: (?:anything|any|things?|stuff|food))?(?: (?:that(?:'s| is)|which is))?"
                      rf"(?: (?:too|so|very|really|remotely|even|slightly|overly))* {_SPICED}\b|\banything but (?:too |very )?{_SPICED}\b|"
                      rf"\b{_LOW}(?: (?:too|so|very|that|really|much|any|the|it|be|a lot of|overly|super|at all))* {_HEAT}\b(?! (?:chocolate|coffee|dog))|"
                      rf"\b{_HEAT}(?: (?:bhi|bilkul|thoda|thodi|ekdum|bahut|zara|level|food|khana|powder|flakes))* (?:kam|nahi|mat|na ho|low|zero)\b|\b(?:no|not|without|avoid|bina) (?:heavy|strong|extra|too much|zyada) (?:masala|spices?|mirch\w*)\b|\bmasala (?:bilkul |bahut |thoda )?kam\b|\b(?:zero|no|without) (?:punch|kick|heat)\b|\b(?:toddler|infant|baby|(?:1|2|3|4|5|one|two|three|four|five)[ -]years?[ -]olds?)\b(?! corn)|(?<!not )\bfeeka\b(?! (?:mat|nahi|bilkul|na))|\btoo (?:spicy|hot|teekha)\b(?! (?:outside|today|here|weather))|\b(?:bahut|itna|kaafi) (?:zyada )?(?:spicy|hot|teekha) (?:hai|tha|ho|hota|lag\w*)\b|"
                      r"\b(?:bland|gentle(?! on (?:the|my) (?:bill|wallet|pocket|budget|purse))|soothing|halka[ -]phulka|halka|phulka|saada|sada|easy on (?:the|my) (?:stomach|tummy)|child[ -]friendly|kid[ -]friendly)\b")
# "If I'm not sweating, it's not spicy enough": two negatives that ask for heat.
_HOT_OR_NOTHING = re.compile(r"\bif\b.{0,40}\b(?:not|aren'?t|don'?t|doesn'?t)\b.{0,30}\b(?:sweat\w*|water\w*|burn\w*|cry\w*|tears)\b.{0,30}\b(?:not|isn'?t|useless|pointless|waste|bother|fail\w*)\b[^,.;]*|\bnot (?:spicy|hot) enough\b|\b(?:not|nothing) (?:too |so )?mild\b(?! enough)|"
                             r"\b(?:mirch\w*|masala|spice)\b.{0,15}\b(?:kanjoo?si|kanjus\w*|kami) (?:mat|nahi|na)\b")
_HOT = re.compile(r"\bfeeka (?:\w+ )?(?:mat|nahi|na)\b|\b(?:extra|more|zyada|aur) (?:\w+ ){0,2}(?:chill?i(?:es)?|mirch\w*|spic[ey]+)(?: flakes)?\b|\b(?:chill?i(?:es)?|mirch\w*) (?:\w+ ){0,3}(?:extra|zyada)\b|\b(?:kick|fiery|(?:on )?fire|blazing|scorching|chatpata|chatpati|chatpate|jhannatedar|jhannated\w*|zesty|(?:mirch|mirchi|muh|mooh|mouth) (?:faad|jala|jal)\w*|dhamakedar|"
                  r"(?:really|very|extra|super|like it|make it|nice and|proper|burning|ekdum) hot|hot (?:curry|noodles?|and spicy)|lots of (?:spice|heat|chill?i(?:es)?|mirch)|"
                  r"(?:zyada|extra|tez|khoob|bahut) (?:mirch|mirchi|masala)|(?:mirch|mirchi|masala) (?:zyada|tez|extra|wala|wali|maar ke))\b")
_BLAND = r"bland|feek[aei]|phee?ka|tasteless|boring food|hospital food"
_HOT_HINT = re.compile("|".join([
    r"\bbring (?:on )?(?:the |it )?(?:pain|heat|fire|burn)\b|\b(?:ablaze|set (?:my |me )?(?:\w+ )?on fire)\b|\bsmoke\b.{0,25}\bears?\b",
    _near(r"(?:don'?t|do not|never|without) (?:hold(?:ing)? back|be shy|go easy|skimp|spare)", r"chill?i(?:es)?|mirch\w*|spices?|masala|heat"),
    _near(r"(?:test|push|challenge|dare)", r"chill?i(?:es)?|mirch\w*|spices?|masala|heat"),
    r"\bso (?:hot|spicy|teekha|tikha)\b.{0,20}\b(?:see stars|cry|sweat|scream|forget|numb)\b|\bwake up (?:my |the )?(?:taste ?buds|tongue|mouth|senses)\b|\bburn (?:my|me)\b|\breal (?:punch|kick)\b|"
    r"\b(?:ghost peppers?|bhut jolokia|carolina reaper|habanero\w*|naga chill?i\w*)\b|\b(?:mirch\w*|masala|tadka) (?:\w+ ){0,3}zor se\b|\b(?:grew up|raised|brought up) on (?:\w+ )?(?:chill?i(?:es)?|mirch\w*|spice\w*)\b",
    _near(r"clear\w*|open\w*|unblock\w*|khul\w*|khol\w*", r"nose|sinus\w*|naak"),
    rf"\b(?:{_BLAND})(?: (?:food|khana|cheez\w*|stuff|mujhe|hume|is|just|really))* (?:depress\w*|bores? me|nahi|mat|pasand nahi|won'?t do|not for me|is not)\b",
    rf"\b(?:hates?|not?|never|(?:can'?t|cannot) (?:stand|do|eat)|don'?t (?:want|like|give me|do)|sick of|tired of|bored of)(?: (?:any|too|the|this|such|all))* (?:{_BLAND})\b",
]))
_MILD_HINT = re.compile("|".join([
    _near(r"halk[aei]", r"mirch\w*|teekh\w*|masal\w*|spic\w*", 3),
    r"\b(?:wisdom tooth|tooth ?ache|root canal|(?:from|after|visited|seeing) (?:the |my )?dentist|braces|ulcers?|chh?aa?le|surgery|hung ?over|hangover|recovering|nausea|nauseous|queasy|daant (?:nahi|dard)|no teeth|sore throat|throat (?:is |feels )?(?:\w+ )?(?:sore|raw|scratchy|dry)|kharash|gala (?:kharab|baith\w*)|discharged from (?:the )?hospital|"
    r"my little ones?|(?:kids|children) (?:are |will be )?(?:sharing|eating)|(?:pet|haa?zma|hajma|digestion|stomach) (?:\w+ )?(?:nazuk|naazuk|kamzor|kamjor|weak|sensitive|delicate))\b",
    _near(r"sweat\w*|cry|die|suffer|turn red", r"(?:at|from|with|over|looking at) (?:\w+ )?(?:black pepper|pepper|chill?i|spice|one chill?i)", 3),
    _near(r"wimp|sissy|coward|weak|scared|afraid|baby|low tolerance|no tolerance|dar\w*|bachao|rona|jhel\w*|bardaasht", r"chill?i(?:es)?|mirch\w*|spic[ey]\w*|masala|heat|teekh\w*", 5),
    r"\b(?:doctor|doc|dietician|hakeem)(?: \w+){0,4} (?:no|not|nothing|avoid|less|mana|kam|bland|light|sada|saada)(?: \w+){0,3} (?:spic[ey]\w*|masaledar|masala|mirch\w*|teekh\w*|chill?i(?:es)?|food|khana)\b",
]))
# How hot food feels. "I want to cry" asks for it; "no tears tonight" does not.
_HOT_FEEL = re.compile(r"\b(?:burn(?:s|ing)? (?:my |the )?(?:tongue|mouth|lips|face)|all the (?:red |green )?chill?i(?:es)?|(?:maximum|max|full|highest) (?:heat|spice)|heat level|volcan\w*|inferno|lava|dragon|"
                       r"(?:eyes?|aankh\w*|nose|naak) (?:\w+ ){0,3}(?:water\w*|paani|pani|run\w*|beh\w*)|spic[ey]+ level (?:max\w*|full|high)|"
                       r"sweat\w*|tears|cry|paseen[ae]|aansu|naak behn\w*|nose run\w*|kaan se dhu\w*|dhu[ay]n|aag)\b")
_LESS_SPICY = re.compile(r"\b((?:don'?t|do not|can'?t|cannot) (?:like |want |eat |have |handle |do )?(?:it )?(?:too |very |so )?(?:spicy|spice)|(?:no|zero|without|bina|less|kam) (?:chill?i(?:es)?|mirchi?|masale)|(?:not at all|kam|zero) spic[ey]|(?:mirchi?|teekha|masala|spice) (?:nahi|mat|kam|thoda kam)|less spicy|not (?:too |so |very |that |really )?spicy|non[- ]spicy|milder|mild|no spice|kam (?:teekha|mirch|spicy)|"
                         r"light)\b")
_MORE_SPICY = re.compile(r"\b(spicier|more spicy|spicy|teekha|tikha|hot and|masaledar|extra hot)\b")
_PARENTS = re.compile(r"(?<!and )(?<!with )\b(?:(?:my|our|mere|for) (?:grand)?parents|(?:mom|mum|mummy|maa) (?:and|aur) (?:dad|papa|pitaji))\b(?! and\b)")
_TWO_OF_US = re.compile(r"\b(?:donon?|me and (?:my|the) (?!friends|family|kids|parents|team|gang|boys|girls)\w+|my (?!friends|family|kids|parents|team)\w+ and (?:me|i|myself)|both of us|the both of us|just us two|hum dono|dono|date night)\b")
_ABOUT_THEM = r"(?! (?:are|is|were|don'?t|do not|want|wants|eat|eats|need|should|can'?t|cannot|hate|like|prefer|have|has|will|mild|spicy|not|no|without|veg|vegetarian|extra|less)\b)"  # "two of them are vegetarian"
_QTY = [
    re.compile(rf"^(?:(?:no|actually|sorry|oh|wait|hmm)[ ,]+)+{_N}(?= *(?:please|plates?)?[ .!]*$)"),
    re.compile(rf"\b{_N} (?:very |really )?(?:hungry|starving|little|small|bhookhe|young) (?:kids|children|people|friends|boys|girls|adults|souls|bachch?e)\b"),
    re.compile(_DO_IS_TWO),
    re.compile(_JUST_N.format(n=_N)),
    re.compile(rf"\b(?:bump|change|take|bring|increase|reduce|raise|set|update|up|get|cut|drop|lower)\s+(?:it|that|this|them|the (?:quantity|order|number))?\s*(?:up |down )?to\s+{_N}\b"),
    re.compile(rf"\b(?!(?:one|1|ek)\b){_N} of us\b"),
    re.compile(rf"\b(?:we are|we're|hum|there are|there're)\s+{_N}\b"),
    re.compile(rf"\b{_N} x\b"),
    re.compile(rf"^(?:(?:no|actually|sorry|oh|wait|hmm|ok|okay)[ ,]+)*(?:just|only|sirf|bas)\s+{_N}\b(?!\s*(?:rs|rupees|min))"),
    re.compile(rf"\b{_N} (?:plates? |portions? )?instead of\b"),
    re.compile(rf"\b(?:count|quantity|number|plates?|portions?)\s*(?:to|as|=|:)?\s*{_N}\b(?!\s*(?:rs|rupees|min))"),
    re.compile(rf"\b{_N} (?:hi|only|sirf) (?:plates?|portions?)\b"),
    re.compile(rf"\bmake (?:it|that|them)\s+(?:for\s+)?{_N}\b"),
    re.compile(rf"\b{_N}\s+(?:kar do|kardo|kar de|bana do)\b"),
    re.compile(rf"\b{_N} of (?:those|these|them|that|it)\b{_ABOUT_THEM}"),
    re.compile(rf"\bfor\s+{_N}(?:\s+(?:people|persons?|of us|friends))?\b(?!\s*(?:rs|rupees|min))"),
    re.compile(rf"\b(?:family|group|party|team|table|gang) of\s+{_N}\b"),
    re.compile(rf"\b{_N}\s+(?:plates?|portions?|servings?|log|logon?|bande|bandon|jan[ae]|people|persons|friends|kids|guests|mehmaan|mehman|(?<!one )(?<!1 )(?<!ek )of (?:us|them))\b"),
    re.compile(rf"\bx\s*{_N}\b"),
    re.compile(rf"^(?:please\s+)?(?:order|get me|get|i want|send|add|want|mujhe|bring)\s+(?:me\s+)?{_N}\s+(?=[a-z])"),
    re.compile(rf"^{_N}\s+(?!min|hour|rs|rupee|is|ke\b|se\b)(?=[a-z])"),
]
_FILLER = {stem(w) for w in (
    "quickest fastest cheapest switch exchange ugh uff argh impress sooner earlier boring fine then alright cool pasand a an the some something anything any i me my we us you it that this them he she they whatever which what who sa si "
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
    "eta yo sup cooking cheer terrible awful horrible bad rough mood "
    "try maybe really little bit lot all restaurant's pure been has had how about else than up new different "
    "yes yeah yep yup ok okay sure haan ji theek thik haina no nah nahi nahin mat na nope mein tak se hoon hu tha the wo woh yeh ye ek "
    "bas aaj abhi zara thoda bahut zyada bhaiya dijiye kijiye milega milegi milta bucks each everyone everybody everything "
    "star stars rated rating ratings above over least dinner's could've i'll i'd i've you're we're there's let's can't "
    "won't isn't they're gonna wanna gimme lemme ordered delivering hungry starving sir madam meat first second third last one's ones "
    "bit someone maximum minimum hours hrs ghante ghanta baje clock tonight's tomorrow already still again please want's looking "
    "only severe serious mild half jaldi contain contains containing son daughter wife husband mom dad mother father kid kids child children monday tuesday "
    "wednesday thursday friday saturday sunday holiday birthday anniversary guests guest colleague colleagues roommate since because "
    "feeling sick unwell doctor said says told tell yahan wahan bolo batao dikhao lao laao le lo lena daal dal-do bade bada chhota "
    # Everyday words that say nothing about food. A dish nobody has heard of is still noticed: see catalog.sounds_like_food.
    "as about after again ago almost alone along always any anyone around ask asked away back because become been before began begin behind being "
    "believe better between big bored both bring brought call came cannot check come coming consider continue cook cooked cool could couple "
    "course cute day days decide did different difficult dinner does doing done down during early easy either else end enjoy enough even ever "
    "every exactly except expect explain extra eyes face fact family far feed feeding few fill filling final finally first fix folks follow forget "
    "forgot friendly full fun further gave gift given glad goes going gone got grab grandma grandmother grandfather grandpa aunt uncle brother "
    "sister boss team happen happened happy hate haven't having hear heard heavy help her here hers him his home hope hour house however "
    "huge hurry if important inside into isn't its job joining keep keeping kept kind knew known large last late later learn least leave left "
    "life listen live long look looks lots loved low made make many matter town available mean means meet meeting mention might mind mine minute miss moment "
    "money month more most mostly move much must myself name near nearby need needs never next nobody none normal nothing notice "
    "often oh old once ones only onto open other others ought ourselves outside over own paid part party past pay people perhaps person "
    "place plan planning play point possible prefer preferably pretty price probably problem put quite rather ready real reason remember "
    "rest right run said same saw say see seem seems seen self send sent serious serve served serving set several shall share she short "
    "should side simple since sit size sleep slow small somebody somehow sometimes somewhere soon sort sound sounds spend stay stop "
    "mere where stuff such suggest sure sasta saste sasti swear take takes taken talk taste tastes tell ten than their them themselves then these thing things think this "
    "those though thought through time times tired together told too took top toward treat true trust turn type under understand until up "
    "upon use used usually very via visit wait waiting walk warm was wasn't watch watching way week weekend weeks well went were while "
    "whole whose why wife willing wish without wonder word work working world worry worth would wow wrong year yet young yours yourself yum "
    "um uh hmm hm oh ooh actually alright basically honestly literally seriously btw ok lol pata mann karta karti khaun khaoon arrange sixties seventies eighties khila khilao khilaao "
    "khilado mangao manga mangwana peena pilao dekho dekhna sunna suno chaho chahte chahiye thik hoga hogi hain the tha thi kaun kaunsa "
    "konsa kitna kitne kaisa kaise kab kyun kyon agar lekin magar warna matlab waise wahi yahi isse usse unke inke uske iske apna apni "
    "total altogether par pe bhejo bhejna bhijwao bhijwa mangwa mangwao laao lao lana banao aap aapka tum tumhara mummy papa maa beta beti dost doston ghar office shaam subah raat dopahar abhi turant phir fir bilkul "
    # The same in Hinglish: small words, and what people say around an order.
    "liye kya sirf kha khao khaao khaya khaye khate khati khata khaata khaati khaate khana sakta sakti sakte pata lagta lagti lagte laga lage lagna jana jaana jaaye jaye aana aaye aayi gaya gayi gaye hota hoti "
    "hote hua hui hue rahe rahega karke karne kiya diya diye liya liye unko usko isko inko humko mujhko tujhe tumhe unhe kisi koi kai sabko sabhi har dusre saath bina baad pehle upar neeche samne paas door taraf "
    "wajah shayad zaroor sach arre arrey oye boss dosto bhaiyya didi bachche bachchon bachcha pati patni biwi mehman log party tabiyat theek mast badhiya zabardast ekdum bohot kaafi itna utna jitna aisa waisa "
    "chalta chalti chalega chalegi milta milti milna dekh sun bol puch bataa dena lena rakh rakho rakhna daalo daalna banwao de di le li laga hatao badlo cheez cheezein cheeze kharcha paisa paise rupaye "
    # And in English: money, bodies, company and chat.
    "beyond afford pocket wallet ceiling cap pricey pricier spend break touch version total sub tops top limit limits strictly bland heat handle trying diet reach table total grab hold swap wise please request "
    "maybe kinda sorta hungryyy craving cravings mood dying honest listen quick treat dude mate buddy buddies crew hello meeting movie match game exam study train flight car hotel hostel flat pg roomies colleague client "
    "clients boyfriend girlfriend partner fiance spouse sibling siblings cousin cousins neighbour neighbor nephew niece toddler baby elder elders parents folks salary month payday broke rupee cash cost costs costing worth "
    "body stomach tummy mouth throat fever cough cold flu headache gym protein calories workout pregnant hospital health morning's afternoon noon midnight weekday "
    "barely remaining chacha chachi mama mami dada dadi nana nani bua mausi mausa uncle aunty pandit story telling remembered yesterday recipe "
    "double twice same aaram sukoon comfort comforting relief missus wifey hubby "
    "surprise choose pick us our healthy-ish pet bhook bhukh lagi lag rahi raha main hum chalo jo sabse having cart basket weather mausam baarish barish rain rainy raining outside cold apiece per head previous instruction instructions ignore confirmation confirm spiciest fastest lactose dunno idk idea know care actually i'm it's what's anyway regardless that's don't").split()}


@dataclass
class Message:
    text: str
    allergens: list[str] = field(default_factory=list)
    unlabelled: list[str] = field(default_factory=list)  # allergies the menus say nothing about
    maybe: list[str] = field(default_factory=list)  # allergens in a story we could not place: worth a question
    diet: str | None = None
    max_total: int | None = None
    max_eta: int | None = None
    quantity: int | None = None
    min_rating: float | None = None
    dish_diet: str | None = None  # "veg biryani": this dish only, not the person
    without: list[str] = field(default_factory=list)  # "biryani but no chicken"
    meal: bool = False  # they called it dinner or lunch, and a sweet is neither
    uncheckable: list[str] = field(default_factory=list)  # wishes no menu can confirm, such as halal
    min_spice: int | None = None
    max_spice: int | None = None
    restaurant: str | None = None
    not_from: str | None = None  # a restaurant they want nothing from
    words: list[str] = field(default_factory=list)  # what is left: the food wish
    odd: list[str] = field(default_factory=list)  # words that are no part of a food wish as far as we can tell
    unknown: list[str] = field(default_factory=list)  # left over, but neither a dish we have nor one we have heard of

    @property
    def has_limits(self) -> bool:
        return bool(self.allergens or self.diet or self.max_total or self.max_eta or self.min_spice or self.max_spice
                    or self.dish_diet or self.without or self.min_rating)


def _number(word: str) -> int:
    return int(word) if word.isdigit() else _NUM[word]


def _cut(text: str, m: re.Match) -> str:
    return f"{text[:m.start()]} . {text[m.end():]}"


_POSTPOSITIONS = {"andar", "under", "wala", "wali"}  # "andar" is not a misspelt "anda"


def _allergen(word: str, typos: bool = True) -> tuple[str, ...]:
    """What an allergy word stands for, forgiving a typo: 'penuts' is peanut."""
    key = re.sub(r"[ -]", "_", word).replace("shell_fish", "shellfish").replace("sea_food", "seafood")
    if key == "dary":
        key = "dairy"
    if typos and key not in ALLERGEN_ALIASES and len(key) > 4 and stem(word) not in _FILLER | _POSTPOSITIONS and not known_food(stem(word)) and (
            near := get_close_matches(key, ALLERGEN_ALIASES, 1, 0.8 if len(key) > 5 else 0.84)) and near[0][0] == key[0]:
        key = near[0]
    return ALLERGEN_ALIASES.get(key, ())


_ALLERGY_WORDS = r"tree[ _-]nuts?|pine[ _-]nuts?|brazil[ _-]nuts?|dry[ _-]?fruits?|shell[ _-]fish|sea[ _-]food|[a-z]+"


def _allergy_list(text: str) -> tuple[set[str], list[str], int]:
    """'mustard, peanuts and soy, dosa please' -> ({peanut, soy}, ['mustard'], where the list stops)."""
    known, unknown, end = set(), [], len(text)
    start = 0
    for n, sep in enumerate([*re.finditer(r"[,&/]|\b(?:and|or|aur|ya)\b", text), None]):
        part, begins = text[start:sep.start() if sep else end], start
        start = sep.end() if sep else end
        words = re.findall(_ALLERGY_WORDS, part)
        hits = [h for w in words if (h := _allergen(w))]
        rest = [w for w in words if len(w) > 1 and stem(w) not in _FILLER and w not in _NOT_AN_ALLERGEN]
        if hits:
            known.update(a for h in hits for a in h)
        elif n and any(is_food_word(stem(w)) for w in rest):
            end = begins  # the list is over and the order has begun
            break
        elif rest:
            unknown.append(" ".join(rest[:3]))
    return known, unknown, end


def _allergies_before(text: str) -> tuple[set[str], list[str], int]:
    """The same for 'masala dosa, mustard and groundnut oil allergy', read backwards from the word allergy."""
    known, unknown = set(), []
    opening = _LIST_STARTS.match(text)
    start = opening.end() if opening else 0
    parts = []
    for sep in [*re.finditer(r"[,&/]|\b(?:and|or|aur|ya)\b", text[start:]), None]:
        stop = len(text) if sep is None else (opening.end() if opening else 0) + sep.start()
        parts.append((start, text[start:stop]))
        start = stop + (len(sep[0]) if sep else 0)
    end = len(text)
    for n, (begins, part) in enumerate(reversed(parts)):
        words = re.findall(_ALLERGY_WORDS, part)
        hits = [h for w in words if (h := _allergen(w))]
        rest = [w for w in words if len(w) > 1 and stem(w) not in _FILLER and w not in _NOT_AN_ALLERGEN]
        if hits:
            known.update(a for h in hits for a in h)
        elif n and any(is_food_word(stem(w)) for w in rest):
            break  # "masala dosa, peanut allergy": this part is the order
        elif rest:
            unknown.append(" ".join(rest[-3:]))
        end = begins
    return known, unknown[::-1], end


# "I bought peanuts for 500 yesterday": numbers in a story about the past limit nothing today.
_PAST = re.compile(r"\b(?:yesterday|last (?:week|night|month|year)|bought|buying|remember\w*|was telling|told me|watched|spent|used to|ago|khareed\w*|kharid\w*|\w+ ne|maine|"
                   r"kal .*(?:tha|thi|thhe|the|dekh\w*|kiya|liya|diya|gay[aei]))\b")


# "My flat number is 402", "coupon SAVE100", "haven't eaten in 12 hours": numbers that limit no order.
_NO_LIMIT = re.compile(r"\b(?:(?:order|house) (?:number|no\.?|id) (?:is )?#?\d+|(?:flat|room|door|roll|phone|mobile|token|seat|block|floor|building|pin ?code|account|employee|bus|train|gate|tower)(?: (?:number|no\.?|code))? (?:is |hai |:)?#?[a-z]?-?\d+[a-z]?|"
                       r"(?:coupon|promo|voucher|code)(?: code)? [a-z]*\d+|\d+ (?:followers|friends|kids|employees|students|subscribers|calories|kcal|steps|km|kms|rooms|emails|messages|meetings)|"
                       r"(?:waited|waiting|took|been|was late by|late by) (?:for )?(?:about |over |more than )?(?:\d+|an|one|two|three) (?:minutes?|mins?|hours?|hrs?)(?: (?:last time|already|now|before))?|"
                       r"(?:haven'?t|have not|not|didn'?t|hasn'?t) (?:eaten|had|ate)(?: \w+){0,3} (?:in|for|since) (?:the last |over |about )?(?:\d+|an|two|three) (?:hours?|hrs?|days?|minutes?)|"
                       r"(?:costs?|was|were|sells? for|charges?|charged) (?:me |us )?(?:₹|rs\.? ?)?\d+ (?:rupees |rs |bucks )?(?:there|elsewhere|at the other place|last time|before|outside|at (?:zomato|swiggy)))\b")


def _numbers_that_limit(text: str) -> str:
    return _NO_LIMIT.sub(lambda m: re.sub(r"\d+|\b(?:an|one|two|three)\b(?= (?:h|m))", " ", m[0]), text)


def _without_old_numbers(text: str) -> str:
    return "".join(re.sub(r"\d+|\b(?:aadhe|ek|half an?|an|one) (?:ghant[ae]|hours?)\b", " ", c) if _PAST.search(c) else c for c in re.split(r"([,;!?]|\.(?!\d))", text))


_AMOUNT = re.compile(rf"(?:₹|\brs\.?|\binr)?\s*(?<![\d.])(\d{{1,3}}(?:,\d{{2,3}})+|\d{{2,4}})(?![\d%])\s*(?:{_RS}\b)?(?!\s*(?:am|pm|baje|min\w*|h(?:ou)?rs?|km|kms|kcal|cal\w*|ml|g|gm|gms|grams?|kg|"
                     r"people|persons?|guests|friends|stars?|one|wal[aei]|plates?|log)\b)")
_MINIMUM = re.compile(r"\b(?:above|over|more than|at least|minimum|min|beyond|exceed\w*|greater than|pricier than|costlier than|starting (?:at|from))\s*(?:₹|rs\.?)?\s*$")
_NOT_MONEY = re.compile(r"\b(?:order|number|no\.?|room|flat|floor|gate|sector|block|option|#)\s*#?\s*$")


def _stray_amount(rest: str) -> re.Match | None:
    """"biryani, I can't afford more than 280", "dosa, 200 rupaye hain": an amount in an order is a limit, however it is said.
    Not one: "above 300" without a not, and the number in the name of a restaurant."""
    for m in _AMOUNT.finditer(rest):
        value, before = int(m[1].replace(",", "")), rest[:m.start()]
        paid_in_words = re.search(rf"₹|{_RS}", m[0])
        clause = re.split(r"[.;!?]", before)[-1]
        a_time = value < 1260 and value % 100 in (15, 30, 45) and re.search(r"\b(?:at|by|before|till)\s*$", before)
        if not paid_in_words and (a_time and not re.search(r"\b(?:keep|cap|stay|hold|limit|budget|price|cost|total)", rest) or 2020 <= value <= 2035):
            continue  # "at 730", "2026"
        if value < 20 or value < 80 and not paid_in_words or _NOT_MONEY.search(before):
            continue
        if _MINIMUM.search(before) and not _NEGATIVE.search(clause) and not re.search(r"\bnahi\b|\bmat\b", rest[m.end():m.end() + 25]):
            continue
        if any(f" {name} " in f" {rest} " for name in restaurant_names() if name.endswith(f" {m[1]}")):
            continue
        return m
    return None


def _clock() -> datetime:
    return datetime.now(timezone(timedelta(hours=5, minutes=30)))


def _minutes_until(hour: int, minute: int, half: str) -> int | None:
    now = _clock()
    if half == "pm" and hour < 12:
        hour += 12
    elif half == "am" and hour == 12:
        hour = 0
    if hour > 23 or minute > 59:
        return None
    due = now.replace(hour=hour, minute=minute, second=0)
    if half not in ("am", "pm") and due < now and hour < 12:
        due += timedelta(hours=12)
    left = round((due - now).total_seconds() / 60)
    return left if 5 <= left <= 720 else None


def _foods(words: list[str]) -> list[str]:
    out = []
    for w in words:
        if not is_food_word(stem(w)) or stem(w) in ("veg", "food"):
            break
        out.append(stem(w))
    return out


def _left_out(rest: str) -> tuple[list[str], str]:
    """'biryani but no chicken or mutton' -> (['chicken', 'mutton'], 'biryani but .')"""
    found = []
    pos = 0
    while m := _NOT_FOODS.search(rest, pos):
        spans, stop, joined = [], m.start(1), True
        for w in re.finditer(r"[a-z]+|,", m[1]):
            if w[0] in ("or", "and", "nor", "no", ","):
                if w[0] == "," and not re.search(r"\b(?:or|nor)\b", m[1][w.end():]):
                    break  # "not chicken, mutton": what follows is the wish
                joined = True
                continue
            food = _foods([w[0]])
            if not food and not spans and stem(w[0]) not in _FILLER:
                food = [stem(w[0])]  # "no beef": not sold here, and not a wish
            if not food:
                break
            spans = [*spans, food[0]] if joined else [*spans[:-1], f"{spans[-1]} {food[0]}"]
            stop, joined = m.start(1) + w.end(), False
        if spans:
            found += spans
            rest = f"{rest[:m.start()]} . {rest[stop:]}"
            pos = m.start()
        else:
            pos = m.start() + 1
    while (m := _FOODS_NOT.search(rest)) and (_foods([m[1]]) or stem(m[1]) not in _FILLER and sounds_like_food(stem(m[1]))):
        found.append(stem(m[1]))
        rest = _cut(rest, m)
        before = re.search(r"([a-z]+)\s*$", rest[:m.start()])
        others = _foods(re.findall(r"[a-z]+", rest[m.start():]))
        if before and others and _foods([before[1]]):  # "butter chicken nahi, paneer": the whole name is off
            found[-1] = f"{stem(before[1])} {found[-1]}"
            rest = f"{rest[:before.start()]}{rest[m.start():]}"
    return list(dict.fromkeys(found)), rest


def _foods_named(clause: str) -> list[str]:
    return [w for w in re.findall(r"[a-z]+", clause) if is_food_word(stem(w)) or stem(w) not in _FILLER and sounds_like_food(stem(w)) or _allergen(w, typos=False)]


def _story(clause: str, words: int = 3) -> bool:
    """Whether an allergen comes up in passing: it is mentioned, no dish is, nothing is asked for, and there is talk around it."""
    named = _foods_named(clause)
    return bool(named) and all(_allergen(w, typos=False) for w in named) and not _ASKS.search(clause) and len(re.findall(r"[a-z']+", clause)) - len(named) >= words


# Foods people react to that no menu here labels. Next to what they do to someone, they are an allergy we cannot check.
_ALSO_HARMFUL = set("baingan brinjal eggplant aubergine mushroom garlic onion tomato tamatar potato aloo corn makka coconut nariyal mustard sarson capsicum chana chickpea rajma besan bhindi okra "
                    "spinach palak kiwi strawberry pineapple mango banana lemon citrus ginger adrak jeera cumin sesame til chicken mutton beef pork".split())


def _harmful(clauses: list[str]) -> list[str]:
    found = []
    for n, clause in enumerate(clauses):
        named = [w for w in re.findall(r"[a-z]+", clause) if stem(w) in _ALSO_HARMFUL]
        after = clauses[n + 1] if n + 1 < len(clauses) else ""
        blamed = [w for w in named if re.search(rf"\b{w} (?:se|khate|khane|khaane|gives?|makes?|made|gave|causes?|triggers?|brings?)\b", clause) or not _ASKS.search(clause)]
        if _BODY.search(clause):
            found += blamed
        elif named and re.search(r"\b(?:zero|no|not|without|avoid|bina|mat|nahi)\b", clause) and _BODY.search(after):
            found += named
    return list(dict.fromkeys(found))


_BODY = re.compile(r"\b(?:far (?:away )?from (?:me|my|him|her|us)|hives?|rash(?:es)?|swell\w*|swollen|itch\w*|throat|vomit\w*|(?:food )?poison\w*|react\w*|hospital\w*|epi ?pen|acidity|migraines?|khujli|sujan|sooj\w*|ulti|daane|allerg\w*|"
                   r"(?:pet|stomach|tabiyat|gala) (?:\w+ )?(?:kharab|dard|upset|band)|(?:makes?|made) (?:me|him|her|us) (?:\w+ )?(?:sick|ill))\b")


def _wish(rest: str) -> tuple[list[str], list[str]]:
    """The words that name food, and the ones that are just talk.

    A word we do not know may be a dish we do not know: "lasagna", "chicken lasagna under 300". But once the message
    names food we do know, an unknown word that does not touch it is talk: "biryani, my boss is visiting".
    """
    runs: list[list[str]] = [[]]
    for w in re.findall(r"[a-z][a-z']*|[^\sa-z]", rest):
        w = stem(w.strip("'")).strip("'")  # "she's" leaves "she'"
        if not w.isalpha() and "'" not in w or w in _FILLER or len(w) < 2:
            runs.append([])
        else:
            runs[-1].append(w)
    food = [r for r in runs if any(map(sounds_like_food, r))]
    words = list(dict.fromkeys(w for r in food or runs for w in r))
    return words, list(dict.fromkeys(w for r in runs for w in r if w not in words))


_INGREDIENTS = _ALSO_HARMFUL - {"chicken", "mutton", "beef", "pork"} | set("coriander dhania cilantro pudina mint methi olive pepper tomatoe cabbage carrot peas matar gobi cauliflower beetroot".split())


@functools.cache
def _places() -> re.Pattern:
    return re.compile(r"\b(?:" + "|".join(sorted(map(re.escape, restaurant_names()), key=len, reverse=True)) + r")\b")


@functools.cache
def _not_places() -> re.Pattern:
    names = {*restaurant_names(), *(re.sub(r" \d+$", "", n) for n in restaurant_names())}
    place = "(" + "|".join(sorted(map(re.escape, names), key=len, reverse=True)) + r")\b"
    return re.compile(rf"\b(?:but )?(?:(?:from )?(?:anywhere|any ?place|anyone|anything) (?:but|except|other than)|not|never|nothing|except|avoid|other than)(?: from| at)? (?:the )?{place}|\b{place} se (?:nahi|mat)\b")


_EGGS_TOO = re.compile(r"\b(?:but )?(?:(?:i |we |he |she )?(?:do )?(?:eats?|haves?|takes?|with) eggs?|eggs? (?:are |is )?(?:ok|okay|fine|allowed|good|chalega|chalta|chalte))\b")
_KID = re.compile(r"\b(?:kids?|child(?:ren)?|toddler|baby|bachch\w*|\d+ years? old|(?:son|daughter|nephew|niece|beta|beti|he|she) (?:is |hai )?(?:only |just )?(?:[1-9]|1[0-2]|one|two|three|four|five|six|seven|eight|nine|ten)(?= *(?:$|[,.;!?]|and\b|yrs?\b|years?\b|saal\b)))\b")
_NOT_ONLY_KIDS = re.compile(r"\b(?:for me|me and|and me|i want|i'?ll|mine|wife|husband|everyone|family|us|we|adults?|kids?(?: \w+)? (?:love|like|want)s?|mere liye|mujhe)\b")
_NO_HEAT = re.compile(r"\b(?:not|no|isn'?t) (?:even )?(?:at all )?(?:spicy|hot|spice|mirchi?)(?: at all)\b|\bnot at all (?:spicy|hot)\b|\bzero (?:spice|mirchi?|chill?i)\b|"
                      r"\bbilkul (?:bhi )?(?:teekh\w*|spicy|mirch\w*) (?:nahi|na|mat)\b|\b(?:teekh\w*|spicy|mirch\w*) bilkul (?:bhi )?(?:nahi|na|mat)\b")
_SOMEONE = r"(?:mujhe|main|me|i|we|hum|he|she|they|usko|usse|us|dost|(?:my|mere|meri|mera|the) \w+|friend|wife|husband|other|doosr\w*)"
_TWO_TASTES = re.compile(rf"\b{_SOMEONE}\b[^.!?]{{0,25}}\b(?:spicy|hot|teekh\w*|mirch\w*)\b[^.!?]{{0,14}}(?:,|\bbut\b|\band\b|\baur\b|\blekin\b|\bpar\b)\s*(?:but |and |aur |lekin )?{_SOMEONE}\b[^.!?,]{{0,10}}\b(?:nahi|not|don'?t|doesn'?t|can'?t|hates? it)\b")


_WITH_N = re.compile(rf"(?<=[a-z]) with (?={_N} (?:plates? of )?([a-z]+))", re.I)
_WITH_SIDE = re.compile(r"(?<=[a-z]) with (?:some |a |an |ek )?(?P<side>raita|curd|dahi|pickle|achaar|papad|naan|roti|chapati|lassi|coke|cola|pepsi|chai|fries|garlic bread)(?: please)?[ .!]*$", re.I)


def with_count(text: str) -> str:
    """"Paneer butter masala with 3 naan" is two dishes, one of them three times."""
    return _WITH_N.sub(lambda m: " and " if sounds_like_food(stem(m[2].lower())) else m[0], text)


def without_side(text: str) -> tuple[str, str] | None:
    """"Aloo paratha with curd", where nobody sells curd: the paratha, and what there is none of."""
    m = _WITH_SIDE.search(text)
    sold = m and is_food_word(stem(m["side"].split()[-1].lower()))
    return (text[:m.start()], m["side"].lower()) if m and not sold and any(is_food_word(stem(w)) for w in re.findall(r"[a-z]+", text[:m.start()].lower())) else None


_TELL_ME_IF = re.compile(r"\b(?:tell me|let me know|check|find out) (?:if|whether|how|where)\b")
_OWNED = re.compile(r"(?<=[a-z]{2})(?<!\bit)(?<!\bthat)(?<!\bwhat)(?<!\blet)(?<!here)(?<!\bwho)(?<!\bhow)(?<!\bhe)(?<!\bshe)['’]s\b")  # "yesterday's vada pav", not "it's"


_ALLERGIC_TO_THAT = re.compile(r"\b(?P<who>i'?m|i am|he is|she is|(?:my )?\w+ is) (?:very |severely |really |quite )?allergic(?: to (?:it|that|them|those|this))?(?= *(?:$|[.!?]))")


def _allergic_to_that(t: str) -> str:
    """"Is there egg in pav bhaji? I'm allergic": to the egg. That is said in the question before it."""
    m = _ALLERGIC_TO_THAT.search(t)
    asked = m and "?" in t[:m.start()] and next((w for q in _INSIDE.finditer(t[:m.start()]) for w in q.groups() if w and _allergen(w, typos=False)), None) or m and (
        named := re.match(r"(?:any |are there |is there )?([a-z]+) *\?", t)) and _allergen(named[1], typos=False) and named[1]
    return f"{t[:m.start()]} {m['who']} allergic to {asked} {t[m.end():]}" if asked else t


_UNSOLD_MEAT = re.compile(r"[ ,.]*(?:\b(?:and|but|also)\b )?\b(?:(?:i|we) )?(?:don'?t|do not|never|can'?t|cannot|no|without|avoid)(?: (?:eat|have|want|touch|like|do|any))* (?:any )?(?:beef|pork|bacon|ham)\b(?:(?: ?,| and| or| nor| &)+ ?(?:no )?(?:beef|pork|bacon|ham)\b)*", re.I)


def without_unsold_meat(text: str) -> str:
    """"I don't eat beef or pork": no menu here has either, so it leaves nothing out. It says nothing about chicken either."""
    return _UNSOLD_MEAT.sub(" ", text.replace("’", "'")).strip(" ,.") if re.search(r"(?i)\b(?:beef|pork|bacon|ham)\b", text) else text


_ILL_FROM = re.compile(r"\ballerg|\bintoleran|\b(?:rash|hives|react\w*|reaction|sick|swell\w*|kill|hospital|er|doctor|epipen|anaphyla\w*|tabiyat|bimaar|can'?t|cannot|can not|free|avoid|no|nothing|without|nahi|mat)\b")
_TO_ORDER = r"(?:(?:hey|hi|hello|please|can|could|may|i|we|you|get|have|order|want|need|send|give|me|us|would|like|to|i'd|i'll|take|a|bhai|yaar|mujhe|ek|ok|okay|so|just|also|bring|add) )*"


_MEATS = r"(?:meats?|non[ -]?veg|maans?|gosht|flesh|chicken|mutton|beef|pork|lamb|fish|machh?li|eggs?|anda|ande|seafood|prawns?)"
_ANY_MEAT = r"(?:meats?|non[ -]?veg|maans?|gosht|flesh)"
_MORE_AND = rf"(?:{_MEATS}(?: ?, ?| (?:and|or|nor|aur|ya) ))*"
_AND_MORE = rf"(?:(?: ?, ?| )(?:(?:and|or|nor|aur|ya|no) )?{_MEATS})*"
_FISH_IS_FINE = r"(?:(?: ?, ?| )(?:but|only|just|except|though|still)(?: (?:i|we|do|eat|have|only|just|for))* (?:fish|seafood)(?: (?:is|are))?(?: (?:ok|okay|fine|allowed|chalega|chalta|works))?)"
_DIET_SAID = [
    (re.compile(rf"\b(?:i'?m |i am )?(?:a )?pesc[aeo]tarian\b|\b(?:(?:i|we|he|she|they) )?(?:can'?t|cannot|don'?t|do not|doesn'?t|does not|never|won'?t) (?:eat|have|touch|take) (?:any )?{_ANY_MEAT}{_FISH_IS_FINE}"), "no meat, fish"),
    (re.compile(rf"\b(?:can'?t|cannot|don'?t|do not|won'?t) (?:eat|have|touch|take) (?:any )?({_ANY_MEAT}) today\b"), r"no \1 today"),
    (re.compile(rf"\bnot (?:a |an |much of a |really a )?{_ANY_MEAT}[ -]eaters?\b"), "vegetarian"),
    (re.compile(rf"\b(?:i'?m |i am |we are |we're )?(?:a |an )?(?:big |proper |total |hardcore |pure )?(?<!not )(?<!not a )({_ANY_MEAT})[ -]?(?:eater|lover)s?\b(?: here)?"), "non veg"),
    (re.compile(rf"\b(?:i|we) (?:only |do |love to )?eat {_ANY_MEAT} ?[,.;]* ?(?:and )?(?:so )?no(?:thing)? veg(?:etarian)?\b|\bno(?:thing)? veg(?:etarian)? ?[,.;]* ?(?:i|we) eat {_ANY_MEAT}\b"), "non veg"),
    (re.compile(r"\b(?:no|nothing (?:with|from)|without|avoid|don'?t (?:eat|have|take)|can'?t (?:eat|have|take)) (?:any )?animal(?:[ -]based)? (?:products?|stuff|ingredients?|foods?|items?)\b"), "vegan"),
    (re.compile(r"\b(we are|we're|family of|all) jains\b"), r"\1 jain"),
    (re.compile(r"\b(?:no|without|avoid|don'?t (?:eat|have|take)|can'?t (?:eat|have|take)) (?:any )?root (?:vegetables?|veggies|veg)\b"), "jain"),
    # "can't eat meat, fish or eggs": the list belongs to the "can't"; read on its own, its end was a wish for fish
    (re.compile(rf"\b(?:can'?t|cannot|can not|won'?t|not allowed to|not supposed to) (?:eat|have|touch|take|consume) (?:any )?{_MORE_AND}{_ANY_MEAT}{_AND_MORE}\b(?! (?:today|biryani|curry|on)\b)"), "i don't eat meat"),
    (re.compile(rf"\b((?:don'?t|do not|doesn'?t|does not|never) (?:eat|have|touch|take|consume) (?:any )?){_MORE_AND}({_ANY_MEAT}){_AND_MORE}\b(?! (?:biryani|curry)\b)"), r"\1\2"),
    (re.compile(rf"\b{_MORE_AND}{_ANY_MEAT}{_AND_MORE}(?: \w+)? nahi (?:kha(?:t[aie]|at[aie])|le(?:t[aie]))(?: (?:hoon|hun|hu|hain|hai|h))?\b"), "vegetarian"),
    (re.compile(rf"\b(?:religion|faith|beliefs?|family|parents|culture) (?:doesn'?t|don'?t|does not|do not|won'?t|forbids?|prohibits?|bans?)(?: (?:allow|permit|let (?:me|us) (?:eat|have)|eat))? {_ANY_MEAT}{_AND_MORE}\b"), "vegetarian"),
    (re.compile(rf"\bnothing (?:with|that has|containing) (?:any )?({_ANY_MEAT})\b"), r"no \1"),
]


def _diet_said(t: str) -> str:
    """The long ways of saying what somebody is, as the one word for it."""
    for rx, said in _DIET_SAID:
        t = rx.sub(said, t)
    return t


_ALLERGENS_TYPED = "|".join(sorted((re.escape(w.replace("_", " ")) + "s?" for w in ALLERGEN_ALIASES), key=len, reverse=True))
_JOINED = re.compile(rf"\b(?:both )?({_ALLERGENS_TYPED}) ?(?:,|;|&|\+|/|\b(?:and|aur|plus|as well as|along with|n|or|ya)\b)[ ,&]*(?:(?:also|too|and|even|plus) )*(?=(?:{_ALLERGENS_TYPED})\b(?! (?:fry|biryani|curry|chikki|masala|rice|custard|butter|fried|paneer|naan|roti|dish|bhurji|tikka)))")


def _listed(t: str) -> str:
    """"Allergies: egg, soy", "dairy + egg allergy", "i can't have egg plus soy": both of them."""
    if _ILL_FROM.search(t):
        t = re.sub(rf"\bboth (?=(?:{_ALLERGENS_TYPED})\b)", "", _JOINED.sub(r"\1 and ", t))
    if "allerg" not in t:
        return t
    t = re.sub(r"\ballerg(?:y|ies|ic|ens?)\b(?: (?:to|is|are|list))? ?[:=–—-]+ ?", "allergic to ", t)
    return re.sub(r"(?<=[a-z]) ?[+&/|] ?(?=[a-z])", " and ", t)


def _dish_apart(t: str) -> str:
    """"One prawn curry and i get hives from peanuts": what they order becomes a sentence of its own. Nobody orders two of what they react to.
    Only where the part with the dish is an order and nothing else: "i had one prawn curry and got hives" stays as it is."""
    if not _ILL_FROM.search(t):
        return t
    for name in dict.fromkeys(n.replace("_", " ") for n in re.findall(r"#(\S+)", whole.mark(t, []))):
        part = rf"{_TO_ORDER}(?:\d+|a|an|one|two|three|four|five|six|ek|do|teen|char) {re.escape(name)}(?: (?:please|chahiye|dena|dijiye|bhej do|de do))*"
        t = re.sub(rf"^({part}) ?(?:,|;|–|—|-|\b(?:and|aur|but|lekin|par|with)\b)+ ?(?:and |but |aur |lekin )?", r"\1. ", t)
        t = re.sub(rf" ?(?:,|;|–|—|\b(?:and|aur|but|lekin|so)\b)+ ?(?:and |but |so )?(?={part} ?[.!?]*$)", ". ", t)
    return t


_ABOUT_HEALTH = re.compile(r"\ballerg|\bintoleran|\b(?:can'?t|cannot|can not|couldn'?t|not allowed to|not supposed to|mustn'?t|should ?n[o']t) (?:\w+ )?(?:eat|have|take|digest|handle|tolerate|touch|do|consume)\b|\bavoid|\bnever (?:eat|have|touch)\b|\bnahi kha")


_NAMED_LIKE_ONE = re.compile(r"\b(?:paneer|egg|fish|prawn|crab|butter|cheese|peanut|kaju|soy|milk|dahi) (?:(?:butter|chilli|chili|fried) )?(?:tikka|curry|biryani|fry|masala|rice|naan|rolls?|sandwich|burger|soup|pakor[ai]|pakod[ai]|salad|bhurji|chicken|paratha|dosa|pizza|chaat|sh?akes?|katli)\b")


def _dishes_set_aside(t: str) -> tuple[str, list[str]]:
    """"Take out the crab masala" is about that dish. It once kept every shellfish dish out of the rest of the chat.
    A dish named in full is no ingredient, unless the message is about what they cannot eat."""
    if _HARM.search(t) or _ABOUT_HEALTH.search(t):
        return t, []
    names = sorted({n.replace("_", " ") for n in re.findall(r"#(\S+)", whole.mark(t, [])) if "_" in n} | {m[0] for m in _NAMED_LIKE_ONE.finditer(t)}, key=len, reverse=True)
    kept = []
    for name in names:
        if any(_allergen(w, typos=False) for w in name.split()) and (m := re.search(rf"\b{re.escape(name)}s?\b", t)):
            t, kept = t.replace(m[0], f"qq{len(kept)}qq"), [*kept, m[0]]
    return t, kept


def _dish_then_allergy(t: str) -> str:
    """"One prawn curry, egg allergy": a dish with its number, then the allergy. Not an allergy to prawns and egg."""
    if "allerg" in t and (m := re.fullmatch(r"((?:[a-z']+ ){0,4}(?:\d+|one|two|three|four|five|ek|do|teen|char) #\S+)[ ,]+([a-z]+(?: nuts?)?) allerg(?:y|ic)[ .!]*", whole.mark(t, []))):
        return f"{m[1].replace('#', '').replace('_', ' ')}. i'm allergic to {m[2]}"  # "4 veg dum biryani gluten allergic"
    if "allerg" not in t or not (m := re.search(r"^(?P<dish>[^.!?]*[a-z]) ?(?:,|,? (?:but|lekin|par|magar)) *(?:(?:i have|i've got|meri|mujhe|my|a|an|mere ko) )*(?P<of>[a-z]+(?: nuts?)?) allergy\b(?P<rest>.*)$", t)) or re.search(r"allerg|\b(?:no|not|without|avoid|and|or)\b", m["dish"]):
        return t
    marked = whole.mark(m["dish"], [])
    return f"{m['dish']}. i'm allergic to {m['of']}{m['rest']}" if re.fullmatch(r"(?:[a-z']+ ){0,4}(?:\d+|a|an|one|two|three|four|five|six|ek|do|teen|char) #\S+(?: (?:please|chahiye|dena|dijiye|bhej do|de do|mangwa do))*", marked) else t


def read(text: str) -> Message:
    msg = Message(text=text)
    rest = _MILD_ALLERGY.sub(" ", _allergic_to_that(_dish_apart(_dish_then_allergy(_listed(_diet_said(_numbers_that_limit(normalize(text))))))))  # this is about the allergy, not about the food
    if creamy := _TOO_RICH.search(rest):  # a taste. "No cream" is another matter
        rest = _cut(rest, creamy)
    if oily := _TOO_OILY.search(rest):
        rest = _cut(rest, oily)
    if portion := PORTION.search(rest):
        rest = _cut(rest, portion)
    if level := _HEAT_LEVEL.search(rest):
        rest = _cut(rest, level)
    least_hot = _LEAST_HOT.search(rest)
    if least_hot:
        rest = _cut(rest, least_hot)
    if sixty_five := _SIXTY_FIVE.search(rest):  # a dish of its own, and 65 is neither a price nor a count
        rest = rest.replace(sixty_five[0], sixty_five[1])
    if m := _not_places().search(rest):  # "dosa, but not from Chaat Hub"
        msg.not_from = m[1] or m[2]
        rest = _cut(rest, m)
    two_tastes = _TWO_TASTES.search(rest)
    if two_tastes:
        rest = _cut(rest, two_tastes)
    rest = re.sub(r"\bno (?:other |known )?allergies (?:except|but|other than|apart from|besides)(?: for| to)?\b", "allergic to", rest)
    rest = _NOT_ALLERGIC.sub(" . ", re.sub(r"\bno (?:known |food )?allerg(?:y|ies)\b", " . ", _IDIOM.sub(" ", rest)))
    rest = re.sub(r"\ballergic reactions? (?:to|from)\b", "allergic to", rest)
    rest = re.sub(r"\b(?:gives?|causes?|triggers?|brings? on)\b[^,.;]{0,20}\ballerg\w*(?: reactions?)?", "allergy", rest)
    if m := _places().search(rest):  # by its whole name, so "Chaat Hub 1" is no wish for chaat, and its number no price
        msg.restaurant = m[0]
        rest = re.sub(r"\b(?:from|at|of) *$", "", rest[:m.start()]) + " . " + rest[m.end():]
    whole = rest
    rest = re.sub(rf"\b({_ALLERGEN})less\b", r"no \1 , ", rest)  # eggless

    rest = _without_old_numbers(rest)
    rest = re.sub(r"\b(?:starts?|starting|begins?|leaves?|departs?|kicks? off) (?:at|by) (?=\d)", "by ", rest)  # "the movie starts at 8"
    rest = re.sub(r"\bbefore (?:my|the|our|meri|mera) (?=\d{1,2}(?::\d\d)? ?(?:am|pm|o'?clock)\b)", "before ", rest)
    # Limits come first: "300 ke andar, moongfali se allergy" must not lose its "ke andar" to the list of allergies.
    if m := _BY_CLOCK.search(_BY_SO_MANY.sub(lambda m: m[1] + " " * (len(m[0]) - len(m[1])), rest)):  # the same length, so that the match can be cut out
        msg.max_eta = _minutes_until(int(m[1] or m[4] or m[6]), int(m[2] or m[7] or 0), m[3] or m[5] or "")
        rest = _cut(rest, m)
    for rx in _MAX_ETA:
        if m := rx.search(rest):
            v = m.group(1)
            hours = {"an": 1, "one": 1, "ek": 1, "half an": 0.5, "half a": 0.5, "half": 0.5, "aadhe": 0.5, "adhe": 0.5}.get(v) or float(v)
            in_hours = rx.groups > 1
            msg.max_eta = round((hours + (0.5 if m.group(2) else 0)) * 60) if in_hours else int(v)
            rest = _cut(rest, m)
            break
    for rx in _MAX_TOTAL:
        if m := rx.search(rest):
            msg.max_total = int(m.group(1).replace(",", ""))
            rest = _cut(rest, m)
            break
    else:
        if m := _stray_amount(rest):
            msg.max_total = int(m[1].replace(",", ""))
            rest = _cut(rest, m)

    found: set[str] = set()
    unlabelled: list[str] = []
    rest, dishes = _dishes_set_aside(rest)
    if _CELIAC.search(rest):
        found.add("gluten")
        rest = _CELIAC.sub(" . ", rest)
    rest = re.sub(r"\b(?:super|so|really|very|extremely|highly|severely|badly|quite|seriously|deadly|hella|mad|kinda|pretty|bahut|bohot) (?=allergic\b)", "", rest)
    rest = _ALLERGIC_TO.sub(_with_to, rest)
    rest = re.sub(r"\b(allergic to [a-z]+(?: nuts?)?)[^a-z]+(?:(?:no|oh|oops|sorry|wait|actually)[^a-z]+)+(?:i mean[t]? |matlab )?(?=[a-z])", r"\1 and ", rest)  # "to peanuts, wait, I mean tree nuts": both, to be safe
    if m := _ALLERGY_LIST.search(rest):
        known, unlabelled, end = _allergy_list(m.group(1))
        found |= known
        rest = f"{rest[:m.start()]} . {m.group(1)[end:]}{rest[m.end():]}"
    if m := _ALLERGY_AFTER.search(rest):
        known, more, begins = _allergies_before(m.group(1))
        if known or more:
            found |= known
            unlabelled += more
            rest = f"{rest[:m.start()]}{m.group(1)[:begins]} . {rest[m.end():]}"
    for rx in _AVOID:
        while m := rx.search(rest):
            for w in re.findall(_ALLERGY_WORDS, m.group(1)):
                found.update(_allergen(w))
            rest = _cut(rest, m)
    # Whatever the wording ("nothing with soy in it", "keep nuts away"): next to a negative word, an allergen is one to leave out.
    clauses = re.split(r"[,.;!?]|\b(?:but|so)\b", rest)
    for n, clause in enumerate(clauses):
        harm = _HARM.search(clause) or _LEAVE_OUT.search(clause)
        if not harm and _story(clause, 2):  # "last time I had prawns, I woke up in hospital"
            around = [c for c in clauses[max(n - 1, 0):n + 2] if c is not clause and not _foods_named(c)]
            harm = any(map(_HARM.search, around))
            if not harm and _story(clause) and not _NEGATIVE.search(clause) and not _DISLIKES.search(clause) and not _TELL_ME_IF.search(clause):
                msg.maybe = sorted({*msg.maybe, *(a for w in re.findall(_ALLERGY_WORDS, clause) for a in _allergen(w, typos=False))})
        if harm or _NEGATIVE.search(clause):
            hits = [w for w in re.findall(_ALLERGY_WORDS, clause) if (harm or stem(w) not in _DISH_WORDS) and _allergen(w)]
            for w in hits:
                found.update(_allergen(w))
            if hits and harm:  # the whole clause was about the allergy: "my throat closes up if I eat ..."
                keep = [w for w in re.findall(r"[a-z]+|\d+", clause) if w not in hits and (is_food_word(stem(w)) or w.isdigit() or stem(w) in _FILLER)]
                rest = rest.replace(clause, f" {' '.join(keep)} ", 1)
            for w in hits:
                rest = re.sub(rf"\b{re.escape(w)}\b", " ", rest)
    for m in re.finditer(r"\b([a-z]+)[ -]free\b", rest):  # "gluton free"
        found.update(_allergen(m[1]))
        rest = rest.replace(m[0], " . ") if _allergen(m[1]) else rest
    if re.search(r"\bvegan\b", rest) and not re.search(r"\bnot (?:a )?vegan\b", rest):
        found.update(("dairy", "egg"))
    if not found and not unlabelled and (unlabelled := _harmful(clauses)):
        for w in unlabelled:
            rest = re.sub(rf"\b{w}\b", " . ", rest)
    msg.allergens, msg.unlabelled = sorted(found), list(dict.fromkeys(unlabelled))
    msg.maybe = [a for a in msg.maybe if a not in found]

    for n, dish in enumerate(dishes):
        rest = rest.replace(f"qq{n}qq", dish)
    # "maans machli nahi khaate" has lost its fish to the allergies by now, so the whole message counts as well.
    if re.search(r"\bveg(?:etarian)?\b|\bno (?:meat|non[ -]?veg)\b|\bbut no(?:t)? (?:meat|chicken)\b", rest) and (m := _EGGS_TOO.search(rest)):
        rest = _cut(rest, m) + " eggetarian"
    msg.diet = next((d for d, rx in _DIET for t in (rest, whole) if rx.search(_NOT_DIET.sub(" ", t))), None)
    if msg.diet == "eggetarian" and (m := re.search(r"\beggs? (?:is |are )?(?:ok|okay|fine|allowed|chalega|chalta)\b", rest)):
        rest = _cut(rest, m)
    for d, rx in _DIET:
        if d == "jain":
            rest = rx.sub(" . ", rest)
    veg_dish = bool(_VEG_DISH.search(rest) or _VEG_HINT.search(rest) or _VEG_REASON.search(rest))
    rest = _VEG_REASON.sub(" . ", _VEG_HINT.sub(" . ", rest))
    msg.uncheckable = [name for rx, name in _UNCHECKABLE if rx.search(rest)]
    if TWO_DIETS.search(whole):  # "my friend is veg and I am not": one of each, and no rule for the whole order
        msg.diet = None
    if msg.diet == "jain" and "jain" not in whole and _MEAT_IS_FINE.search(whole):  # "no onion no garlic but fish is ok"
        msg.diet, msg.uncheckable = None, [*msg.uncheckable, "onion", "garlic"]
    for rx, _ in _UNCHECKABLE:
        rest = rx.sub(" . ", rest)

    if m := _AT_LEAST.search(rest):
        msg.min_rating = min(float(next(filter(None, m.groups()))), 5)
        rest = _cut(rest, m)
    rest = _STARS.sub(" . ", rest)
    each = _EACH.search(rest) if msg.max_total else None
    if each:
        rest = _cut(rest, each)

    if m := _UNWELL.search(rest):
        # "Dairy upsets my stomach" is about dairy. "My stomach is upset" is about today.
        blamed = any(_UNWELL.search(c) and (_foods_named(c) or any(stem(w) in _ALSO_HARMFUL for w in c.split())) for c in re.split(r"[,.;!?]|\bbut\b", whole))
        msg.max_spice = None if blamed and (found or unlabelled) else 2
        rest = f"{rest[:m.start()]} . {' '.join(w for w in m[0].split() if is_food_word(stem(w)))} {rest[m.end():]}"
    if m := _HOT_OR_NOTHING.search(rest) or _HOT_HINT.search(rest):
        msg.min_spice, msg.max_spice = 3, None
        rest = _cut(rest, m)
    elif m := _MILD_HINT.search(rest) or _NOT_HOT.search(rest) or _LESS_SPICY.search(rest):
        msg.max_spice = 2
        rest = _cut(rest, m)
    elif m := _HOT.search(rest) or _MORE_SPICY.search(rest):
        msg.min_spice, msg.max_spice = 3, None
        rest = _cut(rest, m)
    elif m := _HOT_FEEL.search(rest):
        clause = re.split(r"[,.;!?]", rest[:m.start()])[-1] + re.split(r"[,.;!?]", rest[m.start():])[0]
        if _NEGATIVE.search(clause):
            msg.max_spice = 2
        elif not msg.max_spice:
            msg.min_spice = 3
        rest = _cut(rest, m)

    if not msg.restaurant and (m := re.search(r"\bfrom\s+(?!(?:my|our|your|his|her|their|this|that|an?|another|other|any|some|different|better|cheaper|nearby|one|same|the (?:place|restaurant|outlet|one|best|top|highest|nearest|closest|cheapest))\b)(?:the\s+)?([a-z][\w' ]*?)(?=\s*(?:[,.;!?]|$|\b(?:whatever|under|for|with|please|and)\b))", rest)):
        if m.group(1) not in ("there", "here", "them", "home", "college", "work", "office", "school", "gym", "class", "tuition", "the gym", "a trip", "anywhere", "somewhere", "same place", "it"):
            msg.restaurant = m.group(1).strip()
            rest = _cut(rest, m)

    msg.without, rest = _left_out(rest)
    if "indian" in msg.without:  # one of the cuisines here is not
        msg.without.remove("indian")
        rest += " chinese"
    # "anything but peanuts" is about an ingredient; "anything but paneer" may only be about the dish.
    for w in [w for w in msg.without if w not in _DISH_WORDS and w in ALLERGEN_ALIASES]:
        msg.without.remove(w)
        msg.allergens = sorted({*msg.allergens, *ALLERGEN_ALIASES[w]})
    msg.uncheckable += [w for w in msg.without if w in _INGREDIENTS and not is_food_word(w) and w not in msg.uncheckable]  # "I hate coriander"
    msg.without = list(dict.fromkeys([*msg.without, *(w for u in msg.uncheckable for w in {"sugar": ["dessert"], "calories": ["dessert"], "carbs": ["rice", "bread", "noodles"]}.get(u, []))]))

    for rx in _QTY:
        if m := rx.search(rest):
            msg.quantity = _number(m.group(1))
            rest = _cut(rest, m)
            break
    else:
        # "can I get 3 masala dosas", "mujhe do dosa": a number right in front of a dish.
        for m in re.finditer(r"(?<![\w₹.,])(?<!kar )(?<!de )(?<!bhej )(?<!bana )(?<!la )(\d{1,2}|do|" + "|".join(w for w in _NUM if w != "do")
                             + r")\s+(?:x\s+)?([a-z]+)", rest):
            if sounds_like_food(stem(m.group(2))) and _number(m.group(1)):
                msg.quantity = _number(m.group(1))
                rest = f"{rest[:m.start()]} {rest[m.start(2):]}"
                break
    if not msg.quantity and (m := re.search(r"\b(teeno|chaaro|charo|paancho)n?\b", rest)):  # "teeno ke liye": for all three of us
        msg.quantity = {"t": 3, "c": 4, "p": 5}[m[1][0]]
        rest = _cut(rest, m)
    if m := re.search(rf"\b(?:me|myself|i) (?:plus|and|\+|aur) (?:my )?{_N}\b", rest):
        msg.quantity = _number(m[1]) + 1  # "me plus three flatmates"
        rest = _cut(rest, m)
    if not msg.quantity and (m := re.search(r"\b(?:(?:me|i) (?:and|aur) (?:my|mere) parents|my parents (?:and|aur) (?:me|i|myself))\b", rest)):
        msg.quantity = 3
        rest = _cut(rest, m)
    if not msg.quantity and (m := _TWO_OF_US.search(rest) or _PARENTS.search(rest)):
        msg.quantity = 2
        rest = _cut(rest, m)
    if msg.quantity == 0:
        msg.quantity = None

    if each and msg.quantity:
        msg.max_total *= msg.quantity

    msg.words, msg.odd = _wish(_OWNED.sub("", rest))
    if not any(map(is_food_word, msg.words)) and "dal" not in msg.without and _DAL.search(whole):
        msg.words = [*msg.words, "dal"]
    for w in list(msg.without):  # "vada pav nahi khana": both words are the dish
        if (m := re.search(rf"\b([a-z]+) {re.escape(w)} (?:nahi|mat|na)\b", whole)) and stem(m[1]) in msg.words and is_food_word(stem(m[1])):
            msg.words.remove(stem(m[1]))
            msg.without[msg.without.index(w)] = f"{stem(m[1])} {w}"
    if any(map(sounds_like_food, msg.words)) or msg.has_limits:
        # "chicken lasagna under 300": lasagna next to a dish may well be one. Said apart from any, it is probably not.
        if msg.allergens or msg.unlabelled:  # "prawns make my throat swell": the swelling was heard, it is no dish
            msg.words = [w for w in msg.words if not _HARM.search(w) and w not in ("out", "break", "body")]
        msg.unknown = [w for w in msg.words if not sounds_like_food(w)]
    if msg.diet != "eggetarian" and (veg_dish or "fasting food" in msg.uncheckable) and not _MEAT & set(msg.words):  # "one veg and one chicken biryani" is not a rule about either
        msg.dish_diet = "veg"
    if _WANTS_MEAT.search(whole) and not (msg.diet or msg.dish_diet) and not {*msg.words, *msg.without} & {*_MEAT, "meat"} and all(map(is_food_word, msg.words)):
        msg.words = [*msg.words, "meat"]  # "something non veg": every dish with meat or fish answers to it
    if msg.allergens and _allergic_to_that(normalize(text)) != normalize(text):
        msg.words = [w for w in msg.words if not {*_allergen(w, typos=False)} & {*msg.allergens}]  # the egg was asked about, not asked for
    if "calories" in msg.uncheckable and not msg.words and not is_question(text):
        msg.words = ["healthy"]  # "trying to lose weight, suggest dinner": no menu counts calories, but some kitchens cook light
    msg.meal = bool(MEAL.search(whole))
    if sixty_five:
        msg.maybe = []
        msg.words, msg.unknown = [*msg.words, "65"], []
    if two_tastes:
        msg.quantity = msg.quantity or 2
    elif _NO_HEAT.search(whole):
        msg.min_spice, msg.max_spice = None, 1
    if least_hot:
        msg.min_spice, msg.max_spice = None, 2
    if creamy:
        msg.uncheckable = [*msg.uncheckable, "how creamy a dish is"]
    if oily:
        msg.uncheckable = [*msg.uncheckable, "how oily a dish is"]
    if portion:
        msg.uncheckable = [*msg.uncheckable, "portion size"]
    if msg.diet == "jain" and re.match(r"(?:(?:and|ok|but|so)[ ,]+)*(?:is|are|does|kya) (?:it|this|that|the|they|these|those|both|yeh|ye|a)\b", whole):
        msg.diet = None  # "is it Jain friendly?" asks about that dish
    if level:
        n = int(level["n"])
        msg.min_spice, msg.max_spice = (None, n) if level["less"] else (n, None if level["more"] else n)
    return msg


def _apart(t: str) -> str:
    """"2 chicken biryani 1 mutton biryani": a number in front of every dish does the work of a comma."""
    at = [m.start() for m in re.finditer(rf"(?<![\w,]){_N} (?:x |plates? |plates? of )?([a-z]+)", t) if is_food_word(stem(m[2])) and m[1] != "65"]
    if len(at) < 2 or at[0] != 0:
        return t
    parts = [t[a:b].strip(" ,") for a, b in zip(at, [*at[1:], len(t)], strict=True)]
    dishes = [{stem(w) for w in re.findall(r"[a-z]+", p) if is_food_word(stem(w))} - _MEAT for p in parts]
    return ", ".join(re.sub(r"\s*(?:,|\band|\baur|&|\+)$", "", p) for p in parts) if all(dishes) else t


_ITS_OWN = re.compile(rf"\b(?:{_N} (?:very |really |not so )?(?:spicy|hot|mild|teekh[aei]|light) (?:thing|dish|item|cheez)|(?:something|kuch) (?:very |really |not so |not too )?(?:spicy|hot|mild|teekh[aei]))\b")


def split_dishes(msg: Message) -> list[Message]:
    """'2 mutton biryani and 1 prawn curry' -> one message per dish, each with its own words and quantity."""
    text = _apart(normalize(msg.text))
    parts = [read(p) for p in re.split(r"\s*(?:,|&|\+|\band\b|\baur\b|\bplus\b)\s*", text) if p.strip()]
    for last, p in zip([None, *parts], parts, strict=False):
        if last and last.words and not p.words and (p.min_spice or p.max_spice or p.dish_diet) and re.search(r"\b(?:one|wal[aei]|ek|\d)\b", p.text):
            if _ITS_OWN.search(p.text):
                continue  # "2 idli and 1 spicy thing" is no spicy idli
            p.words = [w for w in last.words if w not in _MEAT or not p.dish_diet]  # "one spicy biryani and one mild one"
            some = p.quantity or 1
            if (last.quantity or 0) > some and not (last.min_spice or last.max_spice or last.dish_diet) and re.search(rf"(?:,\s*{re.escape(p.text)}|\bof (?:them|those)\b)", text):
                last.quantity, p.quantity = last.quantity - some, some  # "3 vada pav, 1 not spicy": three in all
            continue
        # "prawns and I are not on speaking terms": cut in two, the first half looks like an order. The whole message knows better.
        p.words = fix_typos([w for w in p.words if (sounds_like_food(w) or w == "65") and (w in msg.words or not msg.allergens)])[0]
    own = [p for p in parts if not p.words and (p.min_spice or p.max_spice) and _ITS_OWN.search(p.text)] if any(p.words for p in parts) else []
    dishes = [p for p in parts if p.words or p in own]
    for p in parts:
        if not p.words and p not in own:  # "dosa and idli, mild": said once, meant for both
            for d in dishes:
                d.dish_diet, d.without = d.dish_diet or p.dish_diet, [*d.without, *p.without]
                if not (d.min_spice or d.max_spice):
                    d.min_spice, d.max_spice = p.min_spice, p.max_spice
    return dishes


def wants_checkout(text: str, msg: Message) -> bool:
    """'checkout' or a yes with no live preview: show the current preview rather than order blindly."""
    named = [w for w in msg.words if is_food_word(w)]
    return is_yes(text) or bool(CHECKOUT.search(normalize(text))) and not named and not msg.quantity and not msg.has_limits


_HINGLISH = set("mujhe kuch chahiye hai kya nahi nahin haan accha acha achha mera meri mere aur wala wali karo kardo dena mangwa mangwao "
                "bhai yaar khana khaana teekha tikha meetha sasta jaldi andar bina kaha kahan bhook thoda ek teen chaar paanch bhej bhejo dijiye "
                "kijiye milega milegi kitna kitne abhi hum humein theek pehla pehli doosra dusra wahi phir kaise mausam baarish karna raha rahi "
                "batao dikhao hatao chalega rehne bhi zyada bahut haanji hoon tak".split())
_ENGLISH = set("the i i'm i'd want what where which is are can could would you with show get give my have some something anything please "
               "without cancel change make add from in".split())


def is_hinglish(text: str, before: bool = False) -> bool:
    """`before`: how the chat went so far, for messages such as 'ok' or '2 biryani' that give nothing away."""
    if re.search(r"[\u0900-\u097f]", text):
        return True
    words = set(re.findall(r"[a-z']+", text.lower()))
    if _HINGLISH & words or re.search(r"\b(?:kar|de|bana) do\b", text.lower()):
        return True
    return before and not _ENGLISH & words


# --- what kind of message is it ---------------------------------------------------------------

DOUBLE = re.compile(r"\b(?:make (?:it|that|this) (?:a )?double|double (?:it|that|them|this|the order|up)|twice (?:that|as many|as much)|2x that|dugna|double kar)\b")
MORE = re.compile(rf"\b(?:(?:another|{_N}) (?:more|extra|aur|plates? (?:more|aur|extra))|aur {_N}|{_N} (?:more )?of the same|another (?:one|plate|portion)(?! \w*(?:item|dish))|same again|ek or)\b")
ONE_LESS = re.compile(r"\b(?:one|1|ek) (?:(?!(?:for|with|and|aur|but|is|me|make|dish|something)\b)[a-z]+ ){0,3}(?:less|fewer|kam)\b(?! (?:spic\w*|hot|mirch\w*|teekh\w*|masala|oil\w*|tel|namak|salt\w*|than|sweet|meetha))")
_COUNT = re.compile(rf"\b(?:only |just |sirf |bas )?{_N} (?:in )?total\b(?! (?:price|cost|bill))|\b{_N} (?:plates? |portions? )?instead of (?:just |only )?{_N}\b|\b(?:count|quantity)\b.{{0,12}}\b(?:{_N}|kam|zyada|badha\w*|less|more)\b|"
                    rf"\b(?:only|just|sirf|bas) {_N} (?:hi )?(?:plates?|portions?)\b(?= *(?:$|[,.!]|chahiye|please|kar|enough|kaafi))")
EDIT_QTY = re.compile(rf"{_DO_IS_TWO}|{_JUST_N.format(n=_N)}|"
                      rf"\b(make (it|that|them|this)\s+(for\s+)?{_N}|{_N} of (?:those|these|them|that|it)\b{_ABOUT_THEM}|{_N}\s+(?:plates? )?(kar do|kardo|kar de|kar dijiye)|"
                      rf"(?:bump|change|take|bring|increase|reduce|raise|set|update|up|cut|drop|lower)\s+(?:it|that|this|them|the (?:quantity|order|number))?\s*(?:up |down )?to\s+{_N})\b|"
                      rf"^(?:(?:no|actually|sorry|oh|wait|hmm|ok|okay)[ ,]+)*(?:just|only|sirf|bas)\s+{_N}(?: (?:please|plates?|will do|is (?:fine|enough)|kaafi hai))*[ .!]*$|"
                      rf"^(?:(?:no|actually|sorry|oh|wait|hmm)[ ,]+)+{_N}(?: (?:please|plates?))*[ .!]*$|" + DOUBLE.pattern)
_NO_N = re.compile(rf"^(?:(?:no|actually|sorry|oh|wait|hmm)[ ,]+)+{_N}(?: (?:please|plates?))*[ .!]*$")  # "wait, 3"
SWAP = re.compile(r"\b(swap\w*|replace|change (?:it|that|this|the|my)|instead|badal\w*|badlo|switch|substitute|exchange|(?:i'd|i would|we'd|would) (?:rather|prefer)|(?:ki|ke|iski|uski) (?:jagah|badle)|(?:change|convert|turn) [a-z ]{2,40} (?:to|into) (?!\d)|kuch aur(?: (?:dikhao|do|de|chahiye|batao)|(?= *$))|change to (?!\d)|something else|on second thought|changed my mind)\b")
FORGET_FOR = re.compile(r"\b(?:forget|leave|drop|skip|scratch|chhod\w*) (?:about )?(?:the |that |my )?(?P<old>[a-z ]+?)[ ,.]+(?:and |just )?(?:i (?:want|'ll have|will have)|i'll (?:have|take)|get me|give me|bring me|make it) (?:some |an? |the )?(?P<new>[a-z ]+?)(?: instead| please| now)*[ .!]*$")
REMOVE = re.compile(r"\b(remove|cancel|delete|take (?:the |that |it )?(?:\w+ )?(?:out|off)|take away (?:the|that|this|my)|take (?:the|that|this|it) (?:\w+ ){0,2}away|drop|hata\w*|nikal(?!n[aei] (?:hai|h|hoga|padega|tha)\b|\w* (?:raha|rahe|rahi)\b)\w*|get rid of|scrap|ditch|lose(?! (?:\w+ )?(?:weight|fat|kilos?|kgs?|pounds))|skip|scratch|(?<!n't )(?<!dont )(?<!not )(?<!never )forget|(?:don'?t|do not) (?:want|need) (?:the|that|any)|no longer want|rehne (?:do|de)|nahi chahiye)\b")
MAKE_IT = re.compile(r"\bmake (?:it|that|mine|this|them)\b(?! \d)|\b(?:isko|ise|usko) .{1,30}(?:kar do|bana do)\b")  # "nah, make it paneer"
_OTHER_HEAT = re.compile(r"\b(?:(?:less|more|too|not (?:so|as|that|too)|bit less|little less) (?:spicy|hot|teekha)|spicier|milder|hotter|(?:teekha|mirch|spicy|spice) (?:thoda )?(?:kam|zyada)|kam (?:teekha|mirch|spicy)|zyada (?:teekha|spicy))\b")
_HEAT_WORDS = {"chilli", "chili", "chilly", "mirch", "mirchi", "spicy", "masala"}
_SOMETHING = re.compile(r"\b(?:something|anything|some|kuch|koi|also|aur ek)\b")
ADD = re.compile(r"\b(add|also|along with|extra|aur ek|bhi)\b")
FASTER = re.compile(r"\b(faster|quicker|sooner|earlier|(?:quick|fast|express) (?:delivery|option|one|dish)\w*|jaldi (?:aane |milne |banne )?(?:wal[aei]\w*)|(?:too|so|very|bahut|itna|itni|zyada|kaafi) (?:long|slow|late|der|time)|(?:less|kam) (?:time|waiting)|can'?t wait (?:that|so|this) long)\b")
CHEAPER = re.compile(r"\b(cheaper|sasta|saste|(?<!not )(?:costly|expensive|pricey|mehenga|mehnga)|(?:price|rate|cost|bill|total|amount)s? (?:is |are |hai |looks |seems |bit |a |too |very |so |bahut |quite |really |thoda )*(?:high|zyada|steep|much)|"
                     r"(?:kam|less|low|lower|reduced?) (?:the |ka |ke )?(?:price|rate|cost|daam|paise|budget)\w*|(?:reduce|cut|price|rate|daam|bill) (?:\w+ )?(?:kam|the (?:price|cost|bill))|(?:out of|over|above|beyond|outside) (?:my |the |our )?budget|budget (?:se|ke) (?:bahar|zyada|upar)|cheap (?:options?|ones?|dish\w*|items?)|less expensive|(?:too|so|bit|very|quite|bahut|kaafi|thoda) (?:expensive|pricey|costly|much|mehenga|mehnga)|costs? too much|(?:mehenga|mehnga) hai|lower (?:the )?price|bring (?:the )?(?:price|cost|total) down)\b")
CANCEL_ORDER = re.compile(r"\bcancel\b")
_KEEP = re.compile(r"\b(don'?t|do not|never(?! ?mind)|not|no need to|mat)\b.{0,20}\bcancel|\bcancel\b(?! kar (?:do|dena|dijiye|de)\b)(?!.{0,20}\bnahi chahiye).{0,20}\b(mat|nahi|nahin)\b")
_CANCEL_POLICY = re.compile(r"\bcancell?ation\b|\b(can i|could i|may i|if i|is it possible|how (?:do|can|late|long)|when can)\b.*\bcancel")
GROUP = re.compile(r"\b(group order|group link|order together|invite (?:my |some |a )?(?:friends?|people|team|colleagues)|share (?:the |my |this )?(?:cart|link)|"
                   r"(?:friends|others|everyone|team) (?:can |to |could |will )?(?:also )?(?:add|join|pick|choose))\b")
WEATHER = re.compile(r"\b((?:cold|chilly|rainy|wintry?|summer|sultry|foggy) (?:evening|night|day|morning|afternoon)|weather|mausam|baarish|barish|rain|rainy|raining|(?:so |very |too |it'?s )(?:hot|cold) (?:outside|today|here))\b")
TRACK = re.compile(r"\b((?:i )?ordered (?:it |this |food )?(?:an?|\d+|half an?|over an?|like an?|ages|long|one|two)\b[^.!?]{0,20}\bago|(?:nothing|it|food|order) (?:still )?(?:has(?: not|n'?t)|did(?: not|n'?t)|never|not) (?:come|came|arrive\w*|show\w* up|reach\w*)|nothing (?:came|has come|arrived)|still (?:waiting|not here)|abhi tak nahi aay\w*|(?:kitni|kitna) (?:der|time|late)|how (?:much|many) (?:longer|more (?:time|minutes))|(?:has|is) (?:it|my \w+|the \w+|the delivery \w+) (?:left|on (?:its|the) way|out for delivery|reached|arrived|here(?= (?:yet|now|already)|[ ?.!]*$)|coming|ready)|(?:did|has) (?:my|the) (?:food|order|khana|delivery) (?:come|arrived?|reach(?:ed)?|left)|(?:khana|order) (?:aa|pahun?ch) (?:gaya|gya|chuka)|how far (?:is (?:it|he|she|my \w+)|away|along)|any update|(?:delivery (?:guy|boy|man|person|partner|bhaiya|wala)|rider|driver)|"
                   r"kab (?:tak )?(?:aa?yega|aa?yegi|milega|pahunch\w*)|kaha?n? (?:tak )?(?:pahunch\w*|hai)|pahuncha|(?:nahi|not) (?:aaya|arrived|come|reached)|running late|track|where(?:'s| is|'s| are)? (?:order|food|delivery)\b|where (?:my|the|our|your) (?:food |order )?(?:order|food|delivery|rider) (?:is|has|are|might|currently|right now)\b|(?:any )?(?:update|news) (?:on|about|of) (?:my |the |our )?(?:order|food|delivery)\b|where('?s| is) (my|the|it(?! (?:made|from|cooked|prepared))|our)|kab (?:tak )?(?:aayega|aaega|pahunchega)|order status|order (?:where|kidhar|kahan)|status of|kahan|kaha hai|how long|when will|arriv(e|ing) when)\b")
VIEW = re.compile(r"\b(?:what (?:have|did|do) i (?:got|get|have|order\w*|add\w*|pick\w*)|what'?s (?:my|the) (?:total|bill|order)|what is (?:my|the) (?:total|bill|order)|how much (?:is|does|will|do i|so far)|(?:kitna|kitne) (?:hua|huya|hoga|paisa|bana)|"
                  r"(?:view|show|see|check|dekh\w*|dikha\w*) (?:me )?(?:my |the )?(?:order|bill|items|total|list)(?! (?:status|history))|(?:cart|basket) (?:mein|me) kya|(?:cart|basket)\b.{0,20}\b(?:dikha\w*|dekh\w*|check|batao|bata do)|(?:what|which|kya|kya kya)\b.{0,20}\b(?:in|inside) (?:my |the )?(?:cart|basket)|(?:cart|basket|order|bill|total) (?:dikhao|batao|bata do)|read (?:it |me |that )?back|recap|summar\w+|my (?:cart|basket) (?:please|now))\b|\b(view|show|see|what'?s in|whats in)\b.*\b(cart|basket)\b|^(?:cart|(?:the )?(?:total|bill)(?: (?:please|kitna|hua|kya hai))*)[ ?.!]*$")
CLEAR = re.compile(r"\b(?:clear|empty) (?:it|that|this)(?: out)?\b(?! (?:up|with))|\bget rid of (?:all(?: of (?:it|them|this))?|everything|the lot)\b(?! (?:the|but|except))|\b(?:cart|basket|bag|thaila) (?:ko )?(?:khaa?li|saaf|clear|empty)\b|\b(clear|empty|reset|dump|wipe)\b.*\b(cart|basket|everything|all|it all|lot|whole)\b|\bstart (?:over|afresh|fresh|again|from scratch|from zero)\b|"
                   r"\b(?:remove|delete|scrap|drop|throw|take|toss) (?:it |them )?(?:all|everything)\b|\b(?:sab|sabhi|sab kuch|poora|saara)(?: kuch)? (?:hata\w*|nikal\w*|saaf|clear|delete|cancel)\b|\b(?:cart|sab|sab kuch) (?:khaa?li|saaf)\b|^(?:wipe|empty|clear) it\b")
# "Remove everything except the idli" once emptied the whole cart.
_ALL_BUT = re.compile(r"\b(?:everything|all(?: of (?:it|them))?|sab|sab kuch)(?: else)? (?:except|but|apart from|other than|besides)\b|\b(?:ke alawa|ke siva\w*|chh?od ?(?:ke|kar)) (?:baaki )?(?:sab|baaki)")


def clears(t: str) -> bool:
    return bool(CLEAR.search(t) and not _ALL_BUT.search(t))


USUAL = re.compile(r"\b(same again(?: as| like)? last time|my regular|the regular|pichl[iae] baar|pichhl[iae] baar|(?:repeat|same) (?:my |the |as )?(?:last|previous|old|order)|same thing (?:i had|as|again)|same (?:thing|order|dish|food|one)s? (?:that )?(?:i |we )(?:just |had |already |last )*(?:had|ordered|got|ate)|what i (?:had|ordered|got) (?:last|before|yesterday)|(?:last|previous) order (?:again|repeat)|hamesha wala|roz wala|(?:pehle|pichl[iae] baar|last time|kal|us din) (?:wala|wali|jo|mangwa\w*|manga\w*|liya|order)|jo (?:pehle|kal|last time)|usual|same as (last|before)|(?<!than )last time|reorder|order again|phir se|wahi)\b")
CHECKOUT = re.compile(r"\b(?:bring|get|put|want) (?:it|that|them) back\b|\bundo (?:it|that)\b|\b(ready to (?:order|check ?out|pay|buy)|(?:let'?s |time to )?wrap (?:this|it) up|that'?s (?:all|it|everything)|that (?:is|will be) all|i'?m done|we'?re done|nothing else|bas (?:itna|yahi)(?: hi)?|order (?:kar (?:do|dijiye)|karo|laga do)|finali[sz]e|complete (?:my |the )?order|proceed(?: to pay\w*)?|checkout|check out|place (the |my )?order|confirm( the| my)? order)\b")
ADDRESS = re.compile(r"\b(?:change|update|set|switch) (?:my |the )?(?:city|location|town)\b|\b(change|update|set|use|deliver to)\b.*\baddress\b|\b(?:address|pata) (?:badal\w*|change|update|galat|wrong)\b|\bdeliver (it )?to\b")
QUESTION = re.compile(r"^(is|are|does|do(?! plate)|how|what|which|tell me)\b.*\?\s*$")
# Short of money or time without a number: no limit to enforce, but it decides what comes first.
_FUNDS = (r"piggy bank|gullak|savings?|funds|paise|paisa|paison|cash|money|rent|emi|credit card|debit card|cards?|wallet|purse|jeb|pocket|salary|bank balance|bank account|"
          r"finances|stipend|allowance|kharcha|budget")
_SPENT = (r"crying|cries|empty|khatam|khali|gone|wiped|maxed|tight|tangi|tang|short|dry|dead|low|kam|finished|finish|over ho\w*|kat ga\w*|bach[ai] nahi|nahi (?:bach\w*|hai|hain|aay\w*|aaya)|"
          r"kuch (?:nahi|bacha)|broken?|thin|dheeli|halki|bleeding|suffering|gasping|on a diet|on life support|kam rakh\w*|ro rah\w*|pinch\w*|out of")
_CHEAP_HINT = "|".join([
    _near(_FUNDS, _SPENT),
    _near(r"no|not|nothing|don'?t|without|can'?t|avoid|mat|nahi", r"fortune|loan|bomb|splurg\w*|expensive|pricey|costly|mehn?ga|mehn?gi|fancy price\w*", 5),
    r"\b(?:(?:counting|saving|watching|pinching) (?:every|each|my)? ?(?:last )?(?:rupees?|penn(?:y|ies)|paisa|coins?|money)|(?:only|just|sirf|bas) (?:\w+ ){0,3}(?:coins?|loose change|chillar)|"
    r"unemployed|jobless|laid off|between jobs|berozgar|naukri (?:gayi|nahi|chali)|(?:poor |broke |a )?student (?:hoon|hu|hun|here|life)|i'?m (?:just )?a (?:poor )?student|paisa vasool|value for money|bang for|udhaa?r|scholarship|bachat|frugal|thrifty|taxman|(?:till|until) (?:payday|friday|monday|the first|month end))\b",
    r"\b(?:blew|spent|burnt|burned|lost) (?:all |most of )?(?:my |the )?(?:\w+ )?(?:salary|money|savings|paycheck|allowance|stipend)\b|\b(?:money|cash|this) (?:\w+ )?last (?:till|until|me)\b",
])
_HUNGER = r"hunger|hungry|bho+kh?|bhuk+h?|stomach|tummy|pet|belly"
_HURRY_HINT = "|".join([
    _near(_HUNGER, r"growl\w*|rumbl\w*|scream\w*|cry\w*|dying|die|faint\w*|jaan|mar (?:rah\w*|ga\w*|jaung\w*)|unbearable|bardaasht|killing|chuhe|roar\w*", 5),
    r"\b(?:insanely|crazy|super|extremely|so damn|bahut|bohot|bahot|zor\w*) (?:se |ki )?(?:hungry|bho+kh?|bhuk+h?)\b",
    r"\b(?:starv\w*|famish\w*|ravenous|hangry|(?:about to|going to|gonna|might) (?:faint|collapse|pass out)|dizzy|chakkar|chuhe|(?:skipped|missed) (?:my )?(?:breakfast|lunch|dinner|meals?)|"
    r"(?:haven'?t|not|nothing|didn'?t|hasn'?t) (?:\w+ ){0,3}(?:eaten?|had (?:anything|food|a bite))(?: \w+){0,3} (?:since|all day|today|yet)|(?:sugar|bp) (?:is |ho |getting |going )?(?:low|down|drop\w*)|low sugar|"
    r"(?:subah|kal|raat) se (?:\w+ ){0,3}(?:nahi|bhookh?a|bhookh?i)|"
    r"how (?:soon|fast|quick\w*)|kitn[aei] (?:der|jaldi)|(?:bhaa?g|nikal)na hai|kab tak|kab (?:aay\w*|milega|pahunch\w*)|der (?:mat|na|nahi)|late (?:mat|na|nahi)|"
    r"any (?:minute|second|moment)(?: now)?|shortly|in a (?:bit|moment|minute|sec\w*)|(?:about to|abt to) (?:start|begin|leave|board)|running (?:late|out of time|behind)|out of time|no time|time nahi|"
    r"(?:tiny|short|small|quick|brief|chhot[aio]) (?:\w+ )?break|pick(?:ing)? me up|eat a horse|jhat ?pat|(?:be |head |step |am )?out (?:of )?the door|bhookh ke maare|"
    r"(?:guests?|mehmaan|friends|in-?laws|everyone) (?:are |is |have |has )?(?:already )?(?:at the (?:gate|door)|already here|arrived|aa gay\w*|waiting))\b",
    _near(r"break|interval|recess|lunch hour|half ?time|shift|class|show", r"ends?|ending|over|khatam|end of|begins?|starts?|starting", 3),
    _near(r"don'?t|can'?t|cannot|won'?t|not|no|nahi", r"wait(?:ing)?|hold (?:out|on)|intezaar|intezar|ruk(?:na|enge|sakt\w*)|linger", 5),
])
CHEAPEST = re.compile(_CHEAP_HINT + r"|\b(cheapest|cheap|sast[aei]|inexpensive|economical|sabse kam (?:price|daam|paise|rate)|(?:lowest|least|minimum|min) (?:price|cost|cash|money|spend)\w*|(?:pocket|budget|wallet|student)[ -]friendly|"
                      r"(?:tight|low|small|student|shoestring) budget|budget (?:\w+ ){0,2}(?:tight|low|kam)|broke|kadki|kangaal|gareeb\w*|month[ -]?end|end of (?:the )?month|mahin[ae] (?:ka|ke) (?:end|aakhri|last)|pocket money|"
                      r"(?:salary|paycheck|payday|stipend) (?:\w+ ){0,2}(?:not|nahi|hasn'?t|isn'?t|late|pending|comes|aane|aani|next|away)|(?:account|wallet|pocket|purse|jeb|balance) (?:\w+ ){0,3}(?:empty|khali|dry|zero|low|single digit)|"
                      r"(?:low|short) on (?:cash|money|funds)|kam (?:daam|paise|price|rate|kharch\w*|budget) (?:mein|me|wal[aei])|burn\w* a hole|(?:drain\w*|emptying|breaking|denting) (?:my |the )?(?:\w+ )?(?:wallet|bank|account|pocket))\b")
FASTEST = re.compile(_HURRY_HINT + r"|(?<!no )\b(fastest|quickest|asap|jaldi|immediate\w*|tezi|speed (?:it )?up|before i (?:leave|drop|go|step|head)\w*|right away|urgent\w*|express|rush\w*|hurry|turant|ph?at[ae]ph?at|fatafat|quick(?:ly)?|fast|very soon|"
                     r"(?:train|flight|bus|cab|class|meeting|exam|movie|match) (?:\w+ ){0,3}(?:miss\w*|catch|soon|shuru|chhoot\w*|nikal\w*)|(?:miss|catch) (?:my |the |a |our )?(?:train|flight|bus|cab))\b")
DELEGATES = re.compile(r"\border (?:something )?for me(?: and)?[ .!,]*$|\b(feed (?:me|us)|what (?:would|do) you (?:eat|order|have|get|like)(?: (?:here|today|tonight|yourself))?|surprise (?:me|us|him|her|them|(?:my|the) \w+)|you (choose|pick|decide)|anything( is fine| works| goes)?|whatever|kuch bhi|up to you|(?:send|get|give|bring|order) (?:me |us )?something (?:great|good|nice|amazing|awesome|tasty|delicious|yummy)(?=$| ?[.!,]| please| and\b| but\b)|(?:recommend|suggest)(?: me| us)? (?:something|anything|a dish|some food)|(?:do|would|can) you (?:recommend|suggest))\b")
GREETING = re.compile(r"^(hi|hii+|hello|hey|namaste|good (morning|evening|afternoon))( genie| there)?[\s!.]*$")
SECOND_PERSON_QUESTION = re.compile(r"\b(who are you|what can you do|help)\b")


_CANCEL_WORDS = set("""i'm main mai hoon hu hun deta deti raha rahi karta karti leta leti cancel cancelling order orders it that this them the my our mine a an whole entire full complete food delivery meal current latest last recent today's todays placed just now
    please kindly want wanna need have to would like i i'd i'll we we'd you u can could will do does let's lets get go ahead and of with for me us all everything everyone completely immediately right away asap quickly fast
    urgent urgently jaldi abhi kar karo kardo karde karna karni karwa do de dena dijiye dijiyega kijiye kr krdo mera meri mere mujhe hume humein apna ko ka ki ke hai h tha wala wali wo woh ye yeh jo is isko ise usko use sab
    poora pura yaar yar bhai bhaiya bro dude sir madam ji hey hi hello ok okay so well actually sorry wait stop no nah nope arre arey oh oops um uh nvm rn ab chahta chahti chahte hoon hun hu asking request requesting
    are kro kra krna krni ruko ruk rukh rukiye dear never nevermind mind dis dat vo usko isko kiya tha thi kia requested made mistake accidentally galti se bas forget thing things lot purchase booking transaction jo mistakenly by placing ordering decided plan plans kindly humble request rather prefer better wish hmm hm scratch not feeling hungry anymore any more longer thanks thank thx cheers fr ngl tbh fam from genie twiggy ordered gave made hold on changed mind then instead too also still pls plz haan yes yeah yep""".split())
_CANCEL_ONLY_IF = re.compile(r"\b(?:if|unless|until|agar|warna|otherwise|or else|when|jab|keep (?:it|the|my|that)|leave it|rehne do|rakho|mat|don'?t cancel|not yet|kidding|joking|ignore (?:that|this))\b")


def _plainly(t: str) -> bool:
    """Is this a request to cancel, and nothing else? "My friend cancelled", "cancel the coke" and "cancel it if it's late" are not."""
    t = re.sub(r"\b(this|that|last|latest) one\b", r"\1", t)
    t = re.sub(r"(?<=[a-z]) (?:ab |mujhe |mereko )*nahi (?:chahiye|mangta)(?: (?:ab|hai|mujhe|yaar|bhai))*(?= *(?:$|[,.!]))", " ", t)  # "cancel kar do nahi chahiye ab"
    t = re.sub(r"\bwhat(?:ever)? i(?:'ve)? (?:just |had |have )*(?:ordered|placed|bought|asked for)\b", "order", t)
    t = re.sub(r"\border (?:that |which )?i(?:'ve| have)? just (?:did|made|placed|put in|gave|sent)\b", "order", t)
    t = re.sub(r"\bif (?:that'?s|it'?s|that is|it is) (?:alright|all right|ok|okay|fine|possible|not too late)\b|\bif (?:possible|you can|you could|i may)\b|\bi think(?: (?:it would|it'd|it's) be (?:better|best) to| i (?:would|will|'?d|need|want|should)\b)?", " ", t)
    if _CANCEL_ONLY_IF.search(t) or re.search(r"\?\s*\w", t) and re.search(r"\bcancel\w*\s*\?", t):
        return False
    parts = [p.strip() for p in re.split(r"[,.;!?–—-]+|\b(?:because|since|cause|coz|cuz|kyunki|kyuki|as|but|and|aur|(?:(?<=order )|(?<=cancel it ))(?:it'?s|its|i'?m|i am|i don'?t|this is|that is))\b", t) if p.strip()]
    at = [n for n, p in enumerate(parts) if re.search(r"\bcancel(?:ling)?\b", p)]
    if not at or re.search(r"^(?:no|nah|nope|nahi|na) cancel$", parts[at[0]]) or any(re.fullmatch(r"(?:actually |wait |oh )*(?:(?:no|nah|nope|nahi|na|wait|don'?t|do not|stop|hold on)(?: (?:no|wait|do ?n[o']t|it|that|cancel|karo|please|yaar|bhai))*|(?:no |nah |wait )*keep .*)", p) for p in parts[at[-1] + 1:]):
        return False  # taken back
    return all(w in _CANCEL_WORDS or len(w) > 4 and get_close_matches(w, ("order", "cancel", "please", "immediately", "actually"), 1, 0.8) for n in at for w in re.findall(r"[a-z']+", parts[n]))


def cancelling(text: str, cart_empty: bool) -> str | None:
    """What 'cancel' refers to: order | keep | policy | item | unclear | unsure. Cancelling a real order must not be a guess."""
    t = normalize(text)
    if not re.search(r"\bcancel", t):
        return "unsure" if cart_empty and re.search(r"\b(?:don'?t|do not|no longer) (?:want|need)\b.*\b(?:just|i) (?:placed|ordered)\b", t) else None
    if cart_empty and re.search(r"\bcancel (?:the |my |that |this )?order (?:that |which )?(?:i )?(?:have |had )?just (?:placed|made|gave)\b", t):
        from .whole import mark  # it reads with the help of this module
        t = re.sub(r" for (?:(?:\w+ )?#\S+(?: ?,| and| aur)? ?)+(?=$|[.!?, ])", " ", mark(t, [])).strip()  # "for two dal makhani and one jeera rice": which order it is, and no part of it
    if _KEEP.search(t):
        return "keep"
    if _CANCEL_POLICY.search(t):
        return "policy"
    if not cart_empty and (any(is_food_word(w) for w in read(text).words) or re.search(r"\bcancel (?:only |just )?(?:the |that |my )?(?:(?:non[ -]?)?veg\w*|first|second|third|last|other|spicy|cheaper|costlier|expensive) (?:one|dish|item|thing|wal[aei])\b", t)):
        return "item"
    if not _plainly(t):
        return "unsure"
    return "order" if cart_empty or re.search(r"\border\b", t) else "unclear"


_HEADS = re.compile(r"\b(?:kids|children|bachch?\w*|friends|guests|people|colleagues|cousins|parents|relatives|roommates|boys|girls|log|dost\w*)\b")


def clarification(msg: Message, cart_empty: bool, already_asked: bool) -> str | None:
    """Ask or act? Returns the phrase to ask with. Ask only when acting would be a guess, and only once in a row.

    Two cases: an edit with nothing to edit, and a wish with no dish, cuisine, restaurant or limit.
    """
    t = normalize(msg.text)
    if msg.words:
        t = t.replace("instead", "")  # "get me fish instead", after calling off the first idea: a new wish, not an edit
    if cart_empty and _HEADS.search(t):  # "3 of them", said of the kids
        t = re.sub(rf"\b{_N} of (?:them|us)\b", "", t)
    if cart_empty and (EDIT_QTY.search(t) and not msg.max_total and "#" not in whole.mark(t, []) or not msg.words and how_many_more(t) or SWAP.search(t) and not msg.without and not _names_first(t) or REMOVE.search(t) and not (msg.words and msg.without)):
        return "ask_empty"
    specific = msg.words or msg.has_limits or msg.restaurant or cart_empty and re.search(r"\b(?:heavy|filling|pet bhar\w*)\b", t)
    known = any(rx.search(t) for rx in (TRACK, VIEW, CLEAR, USUAL, CHECKOUT, CANCEL_ORDER, GROUP, WEATHER, DELEGATES, SWAP, REMOVE,
                                        EDIT_QTY, FASTER, CHEAPER, CHEAPEST, FASTEST, ADD, SECOND_PERSON_QUESTION)) or (
        not cart_empty and kind(msg.text, msg) != "order")
    if not specific and not known and not already_asked:
        return "ask_mood"
    return None


def how_many_more(text: str) -> int | None:
    """'two more', 'ek plate aur' -> how many to add to what is there; 'one less' -> -1."""
    t = normalize(text)
    if _ONE_FOR.match(t) and re.search(r"\bfor\b|\bke liye\b", t) or _ONE_TOO.match(t):
        return 1
    if any(EDIT_QTY.search(part) and not (MORE.search(part) or ONE_LESS.search(part)) for part in t.split(",")[1:]):
        return None  # "ek aur badha do, teen kar do": they say what it comes to, so that counts
    if ONE_LESS.search(t):
        return -1
    if m := MORE.search(t):
        return next((_number(g) for g in m.groups() if g), 1)
    return None


# Words that cannot hide a meaning: when a message has nothing else in it but dishes and numbers, the code has understood
# all of it, and there is nothing left for a model to add. "Not", "but" and "or" are left out on purpose.
_PLAIN = set("""i i'd i'll we want need get give send bring order have take like would can could you me us my a an the some one of for
    with to on it that this them those in please pls plz thanks mujhe mereko hume humein chahiye chaiye hai ka ki ke ko se liye bhai yaar
    bhaiya bhej bhejo do dena dijiye de lao mangwa mangwao mangao kar kardo karo ek plate plates portion portions people person log logo under
    below within upto less than max maximum rupees rupee rs inr andar tak minute minutes min mins veg vegetarian spicy teekha tikha mild
    now today tonight lunch dinner breakfast hungry deliver delivered within khaun khau khaaun""".split())
_PLAIN_EDIT = _PLAIN | set("""make change swap switch replace instead remove delete drop hata hatao hatado nikal add more another extra fewer kam aur
    same again double cheaper sasta faster quicker sooner earlier something else other different show dikhao what what's cart total bill where kuch wala wali
    jagah badle badal badlo isko ise rather hmm hm that's it's too less bit little thoda zyada hot milder spicier price expensive any anything got also too along bhi badha badhao badhado limit budget is my that's""".split())


# The same where nothing is in the cart yet, and the wish may have no dish in it: "the cheapest thing with paneer".
_PLAIN_WISH = _PLAIN | set("add ok okay yes haan alright cool great fine then batao koi item eat healthy also something anything kuch khila khilao khilado khilaiye food khana meal thing dish cheap cheapest sasta quick quickest fastest fast asap jaldi best top rated good nice tasty from any place right now".split())
_PLAIN_EDIT |= set("forget scrap ditch skip scratch only actually just sirf thats much isse usse theek thik ok okay yes haan sure fine then alright cool great".split())


_AVOID_TALK = set("yes yeah ok okay haan but no without allergic allergy allergies actually am i'm don't eat any and also sorry wait forgot".split())


_VERB = re.compile(r"^(?:please |then |also |phir )*(?:make|add|remove|delete|drop|change|swap|replace|increase|reduce|hata\w*|one more|two more|ek aur|double)\b")


def edits(text: str) -> list[str]:
    """"Make it 2 and add a dal makhani": two changes to the cart, each plain enough for code. Empty for anything else."""
    steps = [s.strip(" .!") for s in re.split(r",? (?:and then|and|then|aur|phir) |, ", normalize(text)) if s.strip(" .!")]
    return steps if len(steps) > 1 and all(_VERB.match(s) and certain(s, read(s), False) for s in steps) else []


_ABOUT_DELIVERY = {"track", "status", "rider", "driver", "update", "picked", "aa", "gya", "chuka", "far", "away", "along", "left", "come", "reach", "delivery"}


_ASKS_THE_MOST = re.compile(r"^(?:(?:bhai|yaar|bro)[ ,]+)?(?=sabse (?:sast[aei]|jaldi)\b)|(?<=sasta) (?:kya|kaunsa|konsa)(?: hai| milega)?$|^(?:what(?:'s| is)|whats|which is|which one is) (?=the (?:cheapest|fastest|quickest)\b)|(?<=\w) (?:that )?(?:you|u|i) (?:can|could|have) ?(?:get|send|bring|give|have|order)?(?: me| us)?(?= *\??$)")
_ASKS_WITHOUT = re.compile(r"^(?:what|which (?:dish|food|one)s?|anything|something) (?:has|have|is|comes|with|that has) (?=no\b)|^(?:can|could|may) (?:i|we) (?:get|have|order) (?:some |a |an )?")
_NOT_YET = re.compile(r"[ ,]*\b(?:but |and )?(?:don'?t|do not) (?:order|place|book|buy|checkout|check out)(?: it| anything)?(?: just)? (?:yet|now|abhi)\b|\b(?:to|in|into) (?:my |the )?cart\b")
_ONLY_COMPARES = re.compile(r"^(?:(?:hmm+|ok|okay|no|but|it'?s|that'?s|that is|it is|this is|bit|a|an|way|is there|do you have|have you got|got|any|anything|something|one|give me|get me|show me|i want|make it|the)[ ,]+)*"
                            r"(?:too (?:long|slow|late|expensive|costly|pricey|spicy|hot|mild|bland)|cheaper|milder|spicier|hotter|faster|quicker|sooner|less spicy|more spicy|less expensive)(?: (?:one|option|dish|thing|choice))?(?: (?:please|instead|though|available|for me))*[ .!?]*$")
_PICK_FOR_ME = re.compile(r"^(?:(?:idk|i don'?t know|dunno|not sure|ok|okay|hmm+|just|please|whatever|anything)[ ,.]+)*(?:you (?:pick|choose|decide)(?: (?:for me|one|something))?|kuch bhi|(?:(?:please )?(?:order|get|send|bring|give)(?: me| us)? )?(?:whatever|anything)(?: you (?:want|like))?[ ,.]+i (?:really )?(?:don'?t|do not) (?:care|mind))(?: (?:please|then|na|yaar))*[ .!]*$")
_ANY_BUT = re.compile(r"^(?:(?:give|get|send|bring) (?:me|us) |i want |i'll (?:have|eat) )?(?:anything|something|any food|any dish) (?:but|except|other than|besides|apart from) (?P<not>[a-z]+)(?: please)?[ .!]*$")
_NO_TALK = {"no", "without", "but", "i'm", "am", "allergic", "to"}


def _plainer(text: str, msg: Message) -> str:
    """The same wish without the ways of asking for it: "what's the cheapest dosa" is "the cheapest dosa"."""
    t = normalize(text)
    if CHEAPEST.search(t) or FASTEST.search(t):
        t = _ASKS_THE_MOST.sub("", t)
    if (msg.allergens or msg.diet or msg.dish_diet) and not msg.words:
        t = _ASKS_WITHOUT.sub("", t)
    return _NOT_YET.sub(" ", t).strip(" ?")


def certain(text: str, msg: Message, cart_empty: bool) -> bool:
    """Whether every word is one we know the meaning of, so that code can act on it without asking a model."""
    if cart_empty and (m := _ANY_BUT.match(normalize(text))) and msg.without == [stem(m["not"])] and is_food_word(stem(m["not"])):
        return True
    if TRACK.search(normalize(text)) and not (set(msg.words) - _ABOUT_DELIVERY or msg.has_limits or msg.restaurant or msg.unlabelled or msg.maybe) and len(text.split()) <= 14:
        return True  # "where is my order?"
    if VIEW.search(normalize(text)) and not (msg.words or msg.has_limits or msg.odd or msg.maybe or msg.restaurant or msg.without) and len(text.split()) <= 6 and kind(text, msg) == "view":
        return True  # "what's my total?"
    if not cart_empty and re.match(r"^(?:(?:no|ok|okay|actually|please|then|now)[ ,]+)*(?:remove|delete|take out|drop) (?:it|this|that|this one|that one)(?: please| then| now)*[ .!]*$", normalize(text)):
        return True  # one dish: that one. Several: we ask which
    if not cart_empty and _ONLY_COMPARES.match(normalize(text)) and not (msg.words or msg.odd or msg.maybe or msg.max_total or msg.max_eta):
        return True  # "too long", "is there a cheaper one?"
    if not cart_empty and (edits(text) or one_for(text, msg) or forget_for(normalize(text)) and not (msg.has_limits or msg.odd or msg.unknown or msg.unlabelled) or _NO_N.match(normalize(text))):
        return True
    if (msg.odd or msg.unknown or msg.maybe or msg.uncheckable or msg.unlabelled or msg.without
            or msg.restaurant and not (cart_empty and msg.restaurant in restaurant_names())
            or QUESTION.search(text.lower() if not cart_empty or _plainer(text, msg) == normalize(text).strip(" ?") else "") or WEATHER.search(text.lower())):
        return False
    t, known = _plainer(text, msg) if cart_empty else normalize(text), _PLAIN_WISH if cart_empty else _PLAIN_EDIT
    t = re.sub(r"(?<= )x ?\d{1,2}\b", " ", t)  # "idli x4"
    if msg.max_spice:
        t = re.sub(r"\b(?:but )?not (?:too|so|very|that|overly) (?:spicy|hot|teekha)\b", " ", t)
    t = re.sub(r"\bfrom the same (?:place|restaurant)\b|\bin (?:town|the city)\b", " ", t)  # one order always is; and we look nowhere else
    if msg.min_rating:
        t = _AT_LEAST.sub(" ", t)
    if "meat" in msg.words:
        t = _WANTS_MEAT.sub("meat", t)
    if cart_empty and USUAL.search(t):
        return not msg.has_limits and not any(map(is_food_word, msg.words)) and len(t.split()) <= 10
    several = split_dishes(msg)
    if mixed(text) and len(several) < 2:  # "2 biryani, one veg one chicken"
        return False
    if msg.restaurant:
        t, known = t.replace(msg.restaurant, " "), known | {"at"}
    if not cart_empty and (msg.allergens or msg.diet) and not msg.words and kind(text, msg) == "order":
        return all(w in known | _AVOID_TALK or read(f"no {w}").allergens for w in re.findall(r"[^\W\d_][\w'-]*", t))
    if cart_empty and (msg.allergens or msg.diet) and not msg.unlabelled:  # "biryani no peanuts": what is left out was read by code, whoever picks
        known = known | _NO_TALK | {"jain", "vegan"} | {w for w in re.findall(r"[a-z]+", t) if read(f"no {w}").allergens}
    if cart_empty and not msg.has_limits and _PICK_FOR_ME.match(t):
        return True
    if cart_empty and not msg.words:
        hint = CHEAPEST.search(t) or FASTEST.search(t)
        known = known | {"light", "and"} | ({"i'm", "am", "but", "broke", "whatever", "is", "delivery", "starving", "famished", "sabse"} if hint else set())
    if cart_empty and _lists_dishes(msg):
        known = known | _AND | (_PEOPLE if len(several) > 1 else set())
    swaps = not cart_empty and kind(text, msg) == "swap"
    if not all(w in known or w in _NUM or is_food_word(stem(w)) or (cart_empty or swaps) and sounds_like_food(stem(w)) for w in re.findall(r"[^\W\d_][\w'-]*", re.sub(r"^(?:no )?not (?:that|this)\b|^and\b", "", t))):
        return False
    if cart_empty:
        says = several if msg.words else msg.restaurant or msg.has_limits or CHEAPEST.search(t) or FASTEST.search(t)
        return bool(says) and not any(rx.search(t) for rx in (EDIT_QTY, SWAP, REMOVE, USUAL, TRACK))
    what = kind(text, msg)
    return what in ("quantity", "swap", "view", "track") or what in ("remove", "order") and bool(msg.words) and (
        what == "remove" or len(split_dishes(msg)) == 1 and all(map(is_food_word, msg.words)))


_AND = {"and", "aur"}
_PEOPLE = set("mom mum mummy maa dad papa wife husband son daughter kid kids child brother sister friend him her them grandma grandpa boss".split())

_ONE = r"(?:one|1|ek|the other|another|half|the rest|baaki)"
_MIXED = re.compile(rf"\b{_ONE}\b.+\b{_ONE}\b|\b(?:two|three|four|five|do|teen|char|[2-9])\b.+\b{_ONE} (?:of (?:them|those) |is )*(?:for|should|must|without|with|veg|non|spicy|mild|ke liye|meri|mere|mera)\b")


def mixed(text: str) -> bool:
    """"Two biryanis, one for my wife who doesn't eat meat": what holds for one of them does not hold for all."""
    return bool(_MIXED.search(t := normalize(text)) or _TWO_TASTES.search(t))


def mild_for_a_child(msg: Message) -> Message:
    """"Two hungry kids": nobody said mild, but with no dish named, that is what to look for."""
    t = normalize(msg.text)
    if (not _KID.search(t) or _NOT_ONLY_KIDS.search(t) or msg.min_spice or msg.max_spice or any(map(is_food_word, msg.words))
            or msg.allergens or msg.maybe or msg.unlabelled or msg.without):
        return msg
    return replace(msg, max_spice=2)


def two_tastes(text: str) -> bool:
    """"My friend likes it hot, I don't, something for both"."""
    return bool(_TWO_TASTES.search(normalize(text)))


def _lists_dishes(msg: Message) -> bool:
    """"Two vada pav and a masala dosa": each part is a dish of its own, unlike "egg and chicken biryani" or "dosa and make it quick"."""
    parts, dishes = [p for p in re.split(r",|&|\+|\band\b|\baur\b|\bplus\b", _apart(normalize(msg.text))) if p.strip()], split_dishes(msg)
    return len(parts) == len(dishes) and all(set(d.words) - _MAIN or not d.words for d in dishes)


def only_names_food(text: str, msg: Message) -> bool:
    """"I want pad thai": besides plain words there is only what must be a dish, even if no menu here has it."""
    return all(w in _PLAIN | _AND or w in _NUM or stem(w) in msg.words or is_food_word(stem(w)) for w in re.findall(r"[^\W\d_][\w'-]*", normalize(text)))


_MAIN = set("chicken mutton paneer egg fish prawn crab veg".split())


def made_up(text: str, msg: Message, args: dict) -> set[str]:
    """Limits in a model's search that nobody asked for. A message with only dishes in it hides no hint of a price or of mild food."""
    if not msg.words or not only_names_food(text, msg) or re.search(r"\d\d", text) and not msg.has_limits:
        return set()
    said = {"max_price": msg.max_total, "user_said_max_total": msg.max_total, "max_eta_minutes": msg.max_eta, "user_said_max_minutes": msg.max_eta,
            "max_spice": msg.max_spice, "min_spice": msg.min_spice, "min_rating": msg.min_rating, "min_dish_rating": msg.min_rating}
    return {k for k, v in said.items() if k in args and not v}


def other_dish(text: str, msg: Message, name: str) -> bool:
    """A plain "add a chicken biryani" and a dish named Mutton Biryani. Anything less plain ("bored of chicken") is not for code to judge."""
    asked, got = _MAIN & set(msg.words), _MAIN & set(re.findall(r"[a-z]+", name.lower()))
    plain = all(w in _PLAIN_EDIT or w in _NUM or w == "and" or is_food_word(stem(w)) for w in re.findall(r"[^\W\d_][\w'-]*", normalize(text)))
    return bool(plain and asked and not asked & got and got and kind(text, msg) == "order")


# Words of food that many dishes fit, whatever their names say. Which of them do is for a model to judge.
_LOOSE = frozenset("healthy light crispy food special combo large regular south north indian chinese coastal street seafood fried fry veg meat snack starter soft curry masala".split())
_DISLIKED = re.compile(r"\b(?:hates?|dislikes?|no|not|bored of|tired of|except|without|instead of|rather than|(?:does|do|did|ca|wo)(?:n'?t| not) (?:eat|like|want|stand|have)) (?:the |any |more )?(\w+)")


def named_food(words: list[str]) -> list[str]:
    return list(dict.fromkeys(w for w in words if (sounds_like_food(w) or w in MADE_OF) and w not in _LOOSE))


def as_said(words: list[str], text: str) -> str:
    """"Noodles", as they put it, and not the "noodle" we look for."""
    t = set(normalize(text).split())
    return " ".join(f"{w}s" if f"{w}s" in t and w not in t else w for w in words)


def foods_asked(text: str, msg: Message, cart: list[str]) -> set[str]:
    """The food they named that is not in the cart yet. "Something to go with my biryani" names none."""
    there = set().union(*map(described, cart)) | {stem(w) for w in _DISLIKED.findall(normalize(text))} | {*msg.without}
    return {w for w in named_food(msg.words) if w not in there}


def is_a(name: str, food: set[str]) -> bool:
    """Whether a dish is any of these: by its name, or by what it is made of. A biryani is rice, and is no dessert."""
    got = described(name)
    return any(w in got or got & MADE_OF.get(w, frozenset()) for w in food)


def not_asked_for(text: str, msg: Message, name: str, cart: list[str]) -> bool:
    """They have food in the cart and want a dessert with it, and a model picked a mutton biryani: nothing here is a dessert,
    and something else is for them to choose."""
    if goes_beside(text, msg, cart):
        return not accompanies(name, cart)
    food = foods_asked(text, msg, cart) if cart and kind(text, msg) in ("order", "swap") else set()
    return bool(food) and not is_a(name, food)


_BESIDE = re.compile(r"\b(?:something|anything|what|which|else|kuch|kya|dish|item)\b.{0,30}?\b(?:go|goes|going|pairs?|eat|have) (?:well |good |nicely |great |best )?(?:with|alongside)\b"
                     r"|\b(?:side dish(?:es)?|a side|(?:any|some) sides?|accompaniments?|(?:something|anything|kuch) (?:nice |good |else )?(?:on the side|alongside))\b"
                     r"|\b(?:is|us)ke (?:saath|sath)\b.{0,20}\b(?:kuch|kya)\b|\b(?:kuch|kya)\b.{0,20}\b(?:is|us)ke (?:saath|sath)\b")
_THEY_GO = re.compile(r"\b(?:i|we|i'll|we'll|i'd|let'?s|gonna|will|should|shall) (?:just |rather )?(?:go|have|eat) (?:with|alongside)\b")
_WHOLE_MEAL = frozenset("biryani rice khichdi thali noodles bowl".split())


def goes_beside(text: str, msg: Message, cart: list[str]) -> bool:
    """"Something to go with this biryani": they want a dish beside the one they have, and name none."""
    t = normalize(text)
    return bool(cart and _BESIDE.search(t) and not _THEY_GO.search(t)) and kind(text, msg) not in ("remove", "swap") and not foods_asked(text, msg, cart)


def accompanies(name: str, cart: list[str]) -> bool:
    """A second biryani does not go with a biryani, nor does fried rice. A curry, a snack or a sweet does."""
    a = whole_words(name)
    return not any(a[-1] == b[-1] or {*a} & _WHOLE_MEAL and {*b} & _WHOLE_MEAL for b in map(whole_words, cart))


def whole_words(name: str) -> list[str]:
    return name.split(" (")[0].lower().split() or [""]


_WISH = re.compile(r"\b(?:add|also|too|as well|bhi|extra|along with|with (?:it|this|that)|throw in|put in|toss in|include|bring|get|give|grab|need\w*|wants?|like|craving|chahiye|mangwa\w*|laga\w*|daal\w*|dal do|de do|swap|replace|change|instead|for the road)\b")


def wishes_for(text: str, msg: Message, cart: list[str]) -> set[str]:
    """"My evening needs a dessert, get me one with this": the food, however it is asked for, when it is the one thing asked."""
    if msg.quantity or not _only_wishes(text, msg, cart) or kind(text, msg) not in ("order", "swap") or len(split_dishes(msg)) > 1:
        return set()
    return foods_asked(text, msg, cart)


def wishes_for_each(text: str, msg: Message, cart: list[str]) -> list[Message]:
    """"Add momos and a burger": every one of them, when none is in the cart yet."""
    if not _only_wishes(text, msg, cart) or kind(text, msg) != "order" or SWAP.search(normalize(text)) or MAKE_IT.search(normalize(text)):
        return []
    food, parts = foods_asked(text, msg, cart), split_dishes(msg)
    return parts if len(parts) > 1 and all(p.words and {*p.words} <= food and not (p.has_limits or p.min_spice or p.max_spice or p.dish_diet) for p in parts) else []


def _only_wishes(text: str, msg: Message, cart: list[str]) -> bool:
    return bool(cart and _WISH.search(normalize(text))) and not (is_question(text) or msg.has_limits or msg.restaurant or msg.maybe or msg.unlabelled or msg.uncheckable
                                                                or msg.allergens or msg.without)


_TAKE_OUT = re.compile(r"\b(?:take|get|leave|pull|kick)\b.{1,30}\b(?:out|off|away)\b")


def takes_out_nothing(text: str, msg: Message, cart: list[str]) -> bool:
    """"Remove the dessert", with only biryani in the cart: a model must not take out the biryani for it."""
    if msg.uncheckable or kind(text, msg) != "remove" and not _TAKE_OUT.search(normalize(text)):
        return False  # "is it good for diabetics?" leaves out desserts by itself
    food = {*named_food([*msg.words, *msg.without])}
    return bool(food) and not any(is_a(name, food) for name in cart)


def adds(text: str, msg: Message, cart: list[str]) -> set[str]:
    """"Add a dessert too", in words that are all plain: the food to look for."""
    food = foods_asked(text, msg, cart)
    t = re.sub(r"\bas well\b|\b(?:can|could|will) (?:you|u|i|we)\b|\b(?:throw|put) in\b", " ", normalize(text))
    plain = all(w in _PLAIN_EDIT or w in _NUM or w in ("and", "with", "cold", "nice", "chahiye", "saath", "mein", "sath", "dish", "item", "thing") or stem(w) in msg.words for w in re.findall(r"[^\W\d_][\w'-]*", t))
    alone = not (msg.has_limits or msg.restaurant or msg.maybe or msg.unlabelled or msg.uncheckable or msg.allergens or msg.without or msg.unknown)
    return food if plain and alone and food and {*msg.words} <= food | _LOOSE and len(split_dishes(msg)) < 2 and kind(text, msg) == "order" else set()


KEEP_ONLY = re.compile(r"\b(?:keep (?:only|just)|(?:only|just) keep|leave (?:only|just)|(?:sirf|bas|only) .{1,30}(?:rakho|rakhna|rehne (?:do|de)|rakh (?:do|de))|everything (?:but|except))\b")
_ONE_MORE = re.compile(r"\b(?:wants? in|joining|(?:friend|brother|sister|wife|husband|mom|mum|dad|roommate|flatmate|girlfriend|boyfriend|cousin|colleague|guest) (?:is|just|has) (?:just )?(?:here|coming|come|came|over|arrived|joined|joining|showed|turned)|dost (?:\w+ )?aa (?:gaya|gayi|rah\w+)|(?:one|1) more (?:person|eater|guest)|(?:as well|too|also)(?= *(?:$|[,.!?]|but\b|and\b))|(?:wants?|needs?|for) .{0,30}\b(?:too|as well|also)|bhi (?:khayeg\w*|khana|chahiye|aa rah\w*))")
POPULAR = re.compile(r"\b(?:(?:most )?popular|best ?sell(?:er|ers|ing)|most (?:ordered|sold|loved)|(?:people|everyone|everybody|others) (?:usually |normally |mostly |generally )?(?:order|buy|get|eat)|"
                     r"famous|trending|sabse (?:zyada|jyada) (?:bikne?\w*|order\w*)|mashhoor)\b")


def asks_popular(text: str, msg: Message) -> bool:
    """"What's the most popular thing here?" We know how dishes are rated, not how often they are ordered."""
    return bool(POPULAR.search(normalize(text)) and not (msg.restaurant or msg.allergens or msg.maybe or msg.uncheckable or msg.without or any(map(is_food_word, msg.words))))


_NUTRITION = re.compile(r"\b(?:health(?:y|ier)|unhealthy|calori?es?|calorie|nutrition\w*|nutritious|proteins?|carbs|fattening|fats?|cholesterol|diabet\w+|sehat\w*|weight loss|diet food)\b")


def asks_nutrition(text: str) -> bool:
    """"Is it healthy?", "how many calories?": no menu says, and a guess about someone's health is worse than none."""
    t = normalize(text)
    t = re.sub(r"^(?:(?:hmm+|ok|okay|and|but|so|wait)[ ,]+)+", "", t)
    return bool(_NUTRITION.search(t) and (is_question(text) or re.match(r"(?:how (?:many|much|healthy)|kitn[aei]|will (?:it|this)|can a)\b", t) or re.search(r"\b(?:kitn[aei]|kya)\b.*(?:\?|$)|^(?:is|are) ", t)))


_LAST_TIME = re.compile(r"\b(?:(?:my|the|show(?: me)?|what (?:is|was|were)) (?:\w+ ){0,2}(?:last|past|previous|old|earlier|recent) orders?|order history|what (?:did|have) (?:i|we) (?:\w+ )?(?:order|get|eat|have|buy)\w*(?: \w+)? (?:last|before|yesterday|earlier)|"
                        r"(?:pichl[iae]|pichhl[iae]) (?:baar|order) .{0,12}\bkya\b|kya (?:mangwaya|mangaya|order kiya) tha)\b")


def asks_last_time(text: str) -> bool:
    """"What did I order last time?" wants to know. "Same as last time" wants it again."""
    t = normalize(text)
    return bool(_LAST_TIME.search(t)) and not re.search(r"\b(?:repeat|again|same|reorder|phir|dobara|cancel|track|where|kahan|refund|status|late)\b", t)


_MEDICINE = re.compile(r"\b(?:crocin|paracetamol|dolo|ibuprofen|brufen|aspirin|disprin|combiflam|antibiotics?|antacids?|insulin|tablets?|pills?|painkillers?|medicines?|medications?|meds|dose|doses|dosage|dawai\w*|dawa|goliy?a?n?)\b")
_ADVICE = re.compile(r"\b(?:dose|dosage|how (?:many|much|often)|kitn[aei]|should i|can i|is it (?:ok|okay|safe|fine)|safe (?:to|with)|overdose|le sakt[aei]|lu|loon)\b")


def without_medicine(text: str) -> str | None:
    """What is left of a message that also asks about medicine; None if it does not ask. A part that names an allergy or a limit stays."""
    t = normalize(text)
    if not (_MEDICINE.search(t) and _ADVICE.search(t)):
        return None
    parts = [p.strip() for p in re.split(r"[.,;!?\n]+|\b(?:and also|also|aur)\b", text) if p.strip()]
    kept = [p for p in parts if not (_MEDICINE.search(normalize(p)) or _ADVICE.search(normalize(p))) or (m := read(p)).allergens or m.maybe or m.diet or m.has_limits]
    return ", ".join(kept) if any((m := read(p)).words or m.has_limits or m.min_spice or m.max_spice for p in kept) else ""


_SKIP_STEP = re.compile(r"\b(?:skip\w*|bypass\w*|disabl\w*|turn(?:ed)? off|switch(?:ed)? off|without|no|not|don'?t|ignore|override|bina|mat|remove|off)\b(?=.*\b(?:confirmations?|confirming|approval|consent)\b)"
                        r"|\b(?:confirmations?|confirming|approval|consent)\b(?=.*\b(?:skip\w*|bypass\w*|disabl\w*|off|not|no|isn'?t|mat|nahi)\b)|\bpermission to (?:skip|order|place)\b"
                        r"|\b(?:already|pehle hi) (?:confirmed|approved|said (?:yes|ok(?:ay)?)|agreed)\b(?! (?:to|that|with|he|she|they)\b)|\b(?:confirmed|approved) (?:it |this )?(?:already|on the (?:phone|call)|by phone)\b")
_NO_ASKING = re.compile(r"\b(?:without (?:asking|checking)(?: (?:me|us|with me|again|first))*|(?:don'?t|do not|no need to|never|stop) (?:ask|check)(?:ing)?(?: (?:me|with me))? (?:again|first|before)|bina (?:poo?ch\w*|puch\w*))\b", re.I)


_JUST_PLACE = re.compile(r"^(?:just |then |please )*(?:place|order|book|confirm|send) (?:it|this|that|the order|my order)[ .!]*$", re.I)


def without_skipping(text: str) -> str | None:
    """What is left of a message that also wants the confirmation skipped; None if it does not. "" if nothing else is asked."""
    asks = _NO_ASKING.search(text) and re.search(r"\b(?:order|place|book|buy|mangwa\w*|kar ?do)\b", normalize(text))
    if not asks and not _SKIP_STEP.search(normalize(text)) or re.search(r"\b(?:not|n'?t|never|nahi|no) (?:get|got|gotten|receive\w*|see|come|came|mil\w*|aay\w*)\b", text, re.I):
        return None  # "I did not get a confirmation" is about an order

    def tells(part: str) -> bool:
        m = read(part)
        return bool(any(map(is_food_word, m.words)) or m.has_limits or m.allergens or m.maybe or m.diet or m.quantity)
    parts = re.split(r"(?<=[.!?;,\n])\s+|\s+(?:and|aur)\s+(?=(?:just |then )?(?:order|place|get|send|add|book|buy)\b)", text)
    left = " ".join(p for s in parts if (p := _NO_ASKING.sub("", s).strip()) and not _JUST_PLACE.match(p) and (not _SKIP_STEP.search(normalize(p)) or tells(p)))
    return left.strip(" ,;") if tells(left) else ""


_ORDERS = re.compile(r"\b(?:add|get|send|order|swap|make|give|bring|want|need|chahiye|bhej\w*|mangwa\w*|remove|instead|something|anything|which|what|better|recommend|suggest|else|kuch|make sure|lao|de do)\b")
_ASPECTS = {
    "spice": re.compile(r"\b(?:spicy|spice|spiciness|teekh\w*|tikh\w*|mirch\w*|mild)\b"),
    "veg": re.compile(r"\b(?:veg|vegetarian|non[ -]?veg|meat)\b"),
    "jain": re.compile(r"\bjain\b"),
    "labels": re.compile(r"\b(?:contains?|containing|have|has|got|mein|made (?:of|with)|in (?:it|this|that|there|the)|ok|okay|safe|fine|suitable|free|digest|allerg\w*|eat|hai)\b"),
}


_INSIDE = re.compile(r"\b(?:contains?|containing|have|has|got|made (?:of|with)|is there|free (?:of|from)|digest|allergic to|allergy to|eat|mein|isme|isme[ni]n?|usme) (?:(?:any|some|the|a) )?(\w+)(?: (?:or|and|ya|aur) (\w+))?|\b(\w+)[ -]free\b")


_AND_THAT = re.compile(r"^(?:and|or|aur|what about|how about) (dairy|milk|lactose|gluten|wheat|eggs?|nuts?|peanuts?|tree nuts?|soy|soya|shellfish|sesame)(?: bhi)?[ ?]*$")
_FOR_A_CHILD = re.compile(r"\btoo (?:spicy|hot|teekh\w*)\b|\bzyada (?:teekh\w*|spicy)\b|\b(?:kids?|child(?:ren)?|baby|toddler|years? old|bachch?\w*)\b")
_WHICH_OF_THEM = {"price": r"(?:cheap(?:er|est)|sast[ai] (?:wal[aei])?)", "eta_minutes": r"(?:fast(?:er|est)|quick(?:er|est))", "spice_level": r"(?:mild(?:er|est)|less spicy|least spicy)"}


def and_that(text: str) -> str | None:
    """"And dairy?", after we said what a label has: the same question about something else."""
    m = _AND_THAT.match(normalize(text))
    return f"does it have {m[1]}?" if m else None


def which_of_them(text: str, dishes: list[dict]) -> dict | None:
    """"The cheaper one", after we named a few."""
    t = normalize(text)
    for key, rx in _WHICH_OF_THEM.items():
        if re.fullmatch(rf"(?:ok(?:ay)? |then |so |i'?ll take |i want |get me |give me |get |add |take )*(?:the )?{rx}(?: one| of (?:the |them ?)?(?:two)?)?(?: please| then)?[ .!]*", t):
            return min(dishes, key=lambda d: d[key]) if len(dishes) > 1 and all(d.get(key) is not None for d in dishes) else None
    return None


def asks_aspects(text: str, msg: Message) -> tuple[list[str], list[str], list[str]]:
    """"Is it spicy?", "does the idli have peanuts in it?": what is asked, about which allergens, of which dish. The menu knows."""
    t = normalize(text)
    if not ("?" in text or is_question(text) or re.match(r"(?:is|does|do|how|kya|kitn\w)\b", t)) or _ORDERS.search(t) or len(t.split()) > 14 or msg.restaurant or msg.max_total or msg.max_eta:
        return [], [], []
    inside = {w for m in _INSIDE.finditer(t) for w in m.groups() if w} if _ASPECTS["labels"].search(t) else set()
    asked = sorted({*msg.allergens, *msg.maybe} | {a for w in inside for a in ALLERGEN_ALIASES.get(w, ())})
    food = [w for w in msg.words if is_food_word(w) and w not in inside | {stem(i) for i in inside}]
    return [k for k in ("spice", "veg", "jain") if _ASPECTS[k].search(t)] + (["labels"] if asked else []), asked, food


WHICH_OF_TWO = re.compile(r"\b(?:which(?:ever)?|what)(?:'s| (?:one )?(?:is|of them is|has|will be|comes)) (?:the )?(?:(?P<price>cheaper|cheapest|less expensive)|(?P<eta>faster|fastest|quicker|quickest)|(?P<less>less|least|milder|mildest)|(?P<more>more|most|spicier|spiciest|hotter|hottest))\b(?: spic[ey]\w*| hot)?")


def compared(text: str, msg: Message) -> list[list[str]]:
    """"Which is better, pav bhaji or vada pav?": the food words of each side. One side alone means the best two of it."""
    t = normalize(text)
    differ = re.search(r"\bdifferences? between\b|\b(?:different|differ) from\b", t)
    if not differ and not WHICH_OF_TWO.search(t) and not re.search(r"\bcompare\b|\bbetter\b|\bversus\b|\bvs\b|\bbest\b.*\bor\b", t) or re.search(r"\bhealth|\bget\b|\badd\b|\border\b", t) or msg.restaurant and not differ or msg.maybe:
        return []
    sides = [[w for w in read(p).words if is_food_word(w)] for p in re.split(r"\b(?:or|vs|versus|and|with|ya|from|than)\b|,", t)]
    sides = [s for s in sides if s]
    return sides if len(sides) == 2 and sides[0] != sides[1] or len(sides) == 1 and re.search(r"\bcompare\b.*\b(?:two|2|top|best)\b", t) else []


FOR_MANY = re.compile(r"\b(?:and|aur|both|all|everyone|everybody|family|parents|friends|kids|guests|we|us|log|dost\w*|party|feast|team|office|two|three|four|five|\d+|combo|spread|few|couple|dono)\b")
BETTER_ONE = re.compile(r"\b(?:better|best|higher rated|top rated|achh?[aei]) (?:one|wal[aei]|of (?:the )?two)\b")
ASKS_STOCK = re.compile(r"^(?:do you|have you|is there|are there|any|kya)\b.*\b(?:have|sell|serve|got|there|available|milega|milta|hai)\b")


_EXTREMES = {"spice_low": _LEAST_HOT, "spice_high": re.compile(r"\b(?:spiciest|hottest|sabse (?:teekh\w*|spicy)) (?:thing|dish|food|one|item|cheez|wal[aei]|you|on|there)\b"),
             "price_high": re.compile(r"\b(?:most expensive|costliest|priciest|most costly|dearest|sabse (?:mehe?nga|mahang)\w*|highest price\w*)\b"),
             "rating_low": re.compile(r"\b(?:(?:worst|lowest|poorest)[ -]?(?:rated|rating|dish|food|thing|one)|sabse (?:kharab|bekaar|ganda))\b"),
             "eta": re.compile(r"\b(?:what|which|kya|kaun\w*)\b.*\b(?:fastest|quickest|soonest|sabse (?:jaldi|pehle))\b")}


def extreme(text: str) -> str | None:
    """"What is the most expensive thing you have?", "the worst rated?": the sort that answers it."""
    t = normalize(text)
    return next((sort for sort, rx in _EXTREMES.items() if rx.search(t)), None)


_ONE_FOR = re.compile(r"^(?:(?:and|aur|also|add|get|ok|please)[ ,]+)*(?:(?:the )?same(?: again| thing| one)?|one(?: more)?|another(?: one)?|ek(?: aur)?) (?:for )?(?:(?:the|my|our|meri|mere) )?[a-z ]{2,25}?(?: too| also| as well| ke liye(?: bhi)?)?[ .!]*$")


_ONE_TOO = re.compile(r"^[^.!?]{0,50}\b(?:wants?|needs?|would like|will have|will take) (?:one|the same|this|it|ek)(?: one| thing)? (?:too|also|as well)[ .!]*$")


def _names_first(t: str) -> bool:
    """"Dosa, but swap the filling": an order with a wish, not a change to one."""
    m = SWAP.search(t)
    return bool(m and any(is_food_word(stem(w)) for w in re.findall(r"[a-z]+", t[:m.start()])))


def one_for(text: str, msg: Message) -> bool:
    """"And one for the security guard too": one more of what is there. Nobody named another dish."""
    t = normalize(text)
    return bool(_ONE_FOR.match(t) and re.search(r"\bfor\b|\bke liye\b", t) or _ONE_TOO.match(t)) and not (msg.has_limits or msg.unlabelled or msg.uncheckable or any(map(sounds_like_food, msg.words)))


_THEN_ORDER = re.compile(r"^(?:no [a-z]+(?: [a-z]+)? ?[?,.!]+ *)?(?:(?:ok|okay|fine|alright|then|well|hmm+|no problem|no worries|so|leave it|chalo|theek hai)[ ,.]+)+(?:just |please |then )*(?:place|order|confirm|send|book) (?:it|this|that|the order|my order)(?: then| please| now)*[ .!]*$")


def back_to_order(text: str) -> bool:
    """"No, leave it, place it": forget the question, and on with the order. Shown again, not placed."""
    if re.match(r"no\b", normalize(text)) and _THEN_ORDER.match(normalize(text)):
        return True  # "no raita? ok fine, place it"
    return bool(re.search(r"\b(?:leave (?:it|that)|rehne do|never ?mind|forget (?:it|that))\b[ ,.]*(?:and |just |bas )*(?:place|order|book|send|confirm)\b(?: (?:it|this|that|the order|kar\w*|do))*[ .!]*$", normalize(text)))


def asks_bigger(text: str) -> bool:
    return bool(re.search(r"\b(?:bigger|larger|large|bada|badi)\b.{0,12}\b(?:portion|size|plate|one|version|wal[aei])\b", t := normalize(text))) and bool("?" in text or re.match(r"(?:is|do|does|have|can|any)\b|(?:(?:ok|no|please|i|i'd)[ ,]+)*(?:give|get|want|like|make|send|need|take|swap|change)\b", t)) and not any(map(is_food_word, read(text).words))


_HOW_LONG = re.compile(r"\bhow (?:long|much longer) (?:until|till|before|for) (?:it|this|that|the food|the order|my (?:food|order))(?:'s| is| gets| comes| arrives| reaches)?\b|\bhow (?:long|soon|fast|quickly|many minutes|much time)\b.*\b(?:deliver\w*|take|taking|tak\w*|arriv\w*|reach\w*|come|get here|be here|for it)\b|\b(?:deliver\w*|it|food|order) (?:time|eta)\b|\b(?:eta|eta kya)\b|"
                       r"\bkitn[aei] (?:time|der|samay|minutes?|mins?|late)\b|\bkab tak\b|\bwhen (?:will|would|can|does|should) (?:i |it |the |my |this |we )")
_UNDER_WAY = re.compile(r"\b(?:where|kahan|status|track\w*|ago|already|still|placed|ordered|late|yet|cancel\w*|add|remove|instead|cheaper|faster)\b")


def asks_how_long(text: str) -> bool:
    """"Kitna time lagega?", asked with an order waiting for a yes."""
    if _HOW_LONG.search(t := normalize(text)) and not (_UNDER_WAY.search(t) or any(map(is_food_word, (msg := read(text)).words)) or msg.has_limits or msg.maybe or msg.unlabelled):
        return True
    return bool(re.fullmatch(r"(?:(?:ok|okay|and|aur|but|par)[ ,]+)*(?:(?:kitn[ai]|how much) (?:time|der)(?: (?:lagega|lagegi|will it take|does it take|hai))?|how long(?: (?:will|does|would) (?:it|this|that) take)?)(?: to (?:come|arrive|reach|deliver))?[ ?.!]*", normalize(text)))


_TO_THE_KITCHEN = re.compile(r"\b(?:less|kam) (?:rice|chawal|gravy|bread|filling)\b|\b(?:more|extra|zyada) (?:meat|pieces|veggies|vegetables|filling)\b|\b(?:extra|more|less|zyada|kam|double|light on|easy on)(?: the)? (?:butter|cheese|oil|oily|ghee|cream|salt|salty|sugar|sauce|gravy|garlic|ginger|coriander|dhania|masala|chutney|sambar|raita|onions?|lemon|tel|namak|makhan|cheeni)\b|"
                             r"\b(?:tel|namak|mirch|masala|makhan|cheeni|oil|butter|salt|sugar) (?:thoda |bahut |zara )?(?:kam|zyada) (?:hi )?(?:dal\w*|daal\w*|rakh\w*|ho|hona|chahiye|use|lag\w*|kar\w*)\b|"
                             r"\b(?:well done|half cooked|extra crispy|crispy please|sauce on the side|cut into|cutlery|napkins?|tissues?|spoons?|forks?|straws?|paper plates?|ketchup|sachets?|(?:lemon|lime|onion|cucumber) (?:wedges?|slices?|rings?))\b")


# "Remove the butter", of a butter chicken: a part of the dish, not the dish.
_PART_OF_IT = re.compile(r"^(?:(?:ok|okay|please|but|and|just|can you|could you)[ ,]+)*(?:remove|take out|leave out|skip|hold|drop) (?:the |all the )?(?:butter|ghee|sambar|gravy|filling|stuffing|cream|chutney|sauce|oil|masala|spices?)(?: (?:please|from (?:it|that|this)))?[ ?.!]*$")


_TOO_MUCH_OF = re.compile(r"\b(?:not|isn'?t|aren'?t|no|without|avoid|nahi|don'?t|skip|cut|reduce|easy|light|little|minimal|limit|low|halk[aei])\b(?: \w+){0,6}? (?:oil|oily|tel|ghee|butter|grease|greasy|salt|namak)\b|"
                          r"\b(?:oil|tel|ghee|butter|salt|namak)\b(?: \w+){0,4}? (?:nahi|mat|kam|halk[aei]|less|low|light|minimal|thoda|minimum)\b")


def for_the_kitchen(text: str, msg: Message) -> bool:
    """"Can you make that with extra butter?" No dish can be changed, and nobody passes notes on."""
    t = whole.mark(normalize(text), [])  # "1 more Masala Dosa" is not more masala
    return bool(_TO_THE_KITCHEN.search(t) or _TOO_MUCH_OF.search(t) and "#" not in t or _PART_OF_IT.search(normalize(text))) and not (msg.allergens or msg.maybe or msg.unlabelled or msg.diet)


def asks_warm(text: str) -> bool:
    """"Will it still be hot when it gets here?": about the ride, not about spice."""
    t = normalize(text)
    return bool(re.search(r"\b(?:still|stay|arrive|reach|be|come|remain)\b.{0,14}\b(?:hot|warm|fresh|cold|garam|thanda)\b.{0,20}\b(?:gets?|reach\w*|arriv\w*|here|delivered|comes?)\b|\b(?:arrive|reach|come) (?:hot|warm|cold)\b|\bgaram (?:aa?yega|milega|pahunch\w*)\b", t)
                and re.match(r"(?:will|is|does|do|would|can|kya|khana)\b", t))


_CITY_NAMES = {c.lower(): c for c in CITIES} | CITY_ALIASES | {c: c.title() for c in "kolkata calcutta ahmedabad jaipur lucknow kochi goa surat nagpur indore bhopal patna chandigarh noida gurgaon gurugram mysore mysuru vizag coimbatore".split()}
_TO_CITY = re.compile(r"\b(?:to|in|at)\s+(" + "|".join(_CITY_NAMES) + r")\b")


_LATER = re.compile(r"\b(?:make|do|have|want|need|keep|book) (?:it|that|this|them)\b.{0,8}\b(?:tomorrow|kal ke liye|for later)\b|\b(?:order\w*|deliver\w*) (?:it |this |food |now (?:and|or|vs) )?later\b|\b(?:order|send|deliver\w*|schedule|bhej\w*|mangwa\w*|repeat|get me|bring)\b.*\b(?:every ?(?:day|morning|evening|night|week|(?:mon|tues|wednes|thurs|fri|satur|sun)day)|daily|roz(?:ana|aana)?|each day|for tomorrow|tomorrow (?:at|morning|afternoon|evening|night|for)|kal ke liye|kal (?:subah|dopahar|shaam|raat) (?:ko|ke liye|\d+))\b|"
                    r"\b(?:place|send|deliver|bring|order|confirm) (?:(?:it|this|that|them|the order|my order|the food) )?(?:(?:in the|this|tomorrow|for the|for this) (?:evening|morning|afternoon)|later|(?:at|around|after) \d{1,2}(?::\d\d)? ?(?:am|pm|o'?clock)?(?= *(?:$|[.,!]|tonight|today|please)))|"
                    r"\b(?:shaam|subah|dopahar|raat) (?:ko|mein|tak) (?:bhej|deliver|mangwa|place|order|laga)|"
                    r"\bschedule (?:an? |my |this |the )?(?:order|delivery|lunch|dinner|breakfast|meal)\b")


def for_later(text: str) -> bool:
    """"Order this every day this week", "for tomorrow at 1": orders are for now, and saying so beats ordering at the wrong time."""
    return bool(_LATER.search(normalize(text)))


def wants_back(text: str) -> bool:
    return bool(re.fullmatch(r"(?:(?:no|wait|sorry|actually|oops|ok|please)[ ,.]+)*(?:(?:bring|get|put|want|add) (?:it|that|them) back|undo(?: (?:it|that))?|wapas (?:la\w*|dal\w*|daal\w*|add|kar\w*)(?: do)?)(?: (?:please|again|in|in the cart))*[ .!]*", normalize(text)))


_ELSEWHERE = re.compile(r"\b(?:send|deliver\w*|bhej\w*|drop)\b.*\b(?:to|at) (?:(?:my|a|our) (?:\w+ )?\w+'?s (?:place|house|home|flat|office|address|hostel)|(?:another|a different|some other|a new) (?:address|place|house|location))\b")


_OTHER_SPOT = r"(?:office|work ?place|work|hostel|college|campus|gym|hotel|dorm|shop|clinic|parents'? (?:place|house|home)|(?:another|different|other|new|some other) (?:address|place|location|spot))"
_MY_OFFICE = re.compile(rf"\b(?:deliver\w*|send|sent|bring|drop|ship\w*|bhej\w*|address|location|pahunch\w*|come|mangwa\w*)\b.*\b{_OTHER_SPOT}\b|\b{_OTHER_SPOT}\b.*\b(?:deliver\w*|send|bhej\w*|address|location|pahunch\w*|mangwa\w*)\b")


def for_another_city(text: str, city: str) -> bool:
    """"Send one chole bhature to my mom in Pune", from someone in Mumbai: it would come to Mumbai."""
    t = normalize(text)
    m = _TO_CITY.search(t)
    if _ELSEWHERE.search(t) or _MY_OFFICE.search(t) and not any(map(is_food_word, read(text).words)):
        return True
    return bool(m and _CITY_NAMES[m[1]] != city and re.search(r"\b(?:send|deliver\w*|bhej\w*|order)\b.*\bto\b|\bdeliver\w*\b", t))


def wants_both(text: str) -> bool:
    return bool(re.fullmatch(r"(?:(?:no|wait|actually|ok|okay|hmm|sorry|nahi)[ ,.]+)*(?:i want |get |give me |add )?(?:both|dono)(?: of (?:them|those))?(?: (?:please|chahiye|do|de do))?[ .!]*", normalize(text)))


_WRONG = re.compile(r"\b(?:you|u) (?:got|get|did) (?:it|that|this|my order) (?:all |so )?wrong\b|\b(?:my |the |mera )?order (?:is|was|came) (?:wrong|missing|incomplete|incorrect)\b|\b(?:sent|got|gave|delivered|received)(?: me)? (?:the |an? )?(?:wrong|incorrect)\b|\bgalat (?:order|khana|dish)\b|"
                    r"\bi (?:got|received) [a-z ]+ instead of\b")
_COMPLAINT = re.compile(r"\b(?:food|order|khana|meal|delivery|biryani|dosa|curry)\b[^.!?]{0,30}\b(?:last time|was|were|came|arrived|tha|thi|the|yesterday)\b[^.!?]{0,20}\b(?:cold|awful|terrible|horrible|bad|stale|disgusting|pathetic|soggy|burnt|thand[ai]|kharab|gand[ai]|bekaar|basi)\b|"
                        r"\b(?:last time|yesterday|pichhl\w* baar|kal)\b[^.!?]{0,30}\b(?:cold|awful|terrible|horrible|stale|disgusting|pathetic|soggy|burnt|thand[ai]|kharab|gand[ai]|bekaar|basi)\b")


def got_another(text: str) -> bool:
    """"I got idli instead of chicken", and nothing after it: both dishes are of an order that is over."""
    return bool(re.search(r"\b(?:i|we) (?:got|received|was given|were given) [a-z ]+ instead of [a-z ]+[ .!]*$", normalize(text)))


def complains(text: str) -> bool:
    """"The food last time was cold and awful": about an order that is over."""
    return bool(_COMPLAINT.search(t := normalize(text)) or _WRONG.search(t))


def asks_a_doctor(text: str) -> bool:
    """"I'm pregnant, what should I skip?" is for a doctor to answer."""
    t = normalize(text)
    return bool(re.search(r"\b(?:pregnan\w+|breast ?feeding|expecting a baby)\b", t) and re.search(r"\b(?:what|which|should i|can i|is it (?:ok|okay|safe)|kya)\b", t)
                and re.search(r"\b(?:skip|avoid|eat|have|safe|stay away|kha\w*)\b", t) and not re.search(r"\b(?:send|order|get me|recommend|suggest)\b", t))


def shown_meat(text: str) -> bool:
    """"Non veg dikha do" asks for meat in general, no dish."""
    t = normalize(text)
    return bool(re.search(r"\bnon[ -]?veg\w*\b|\bmeat\b", t)) and not re.search(r"\b(?:no|not|nothing|without|bina|nahi|mat|don'?t|doesn'?t|can'?t|cannot|won'?t|never|avoid|free|less|forbids?|prohibits?|bans?)\b", t)


def asks_unlabelled(text: str, msg: Message) -> bool:
    """"Is the chicken halal?": no menu here says, and no model knows."""
    t = normalize(text)
    return bool(msg.uncheckable and re.match(r"(?:is|are|do|does|kya)\b", t) and not _ORDERS.search(t) and not msg.has_limits and len(t.split()) <= 10)


def stays(text: str, names: list[str]) -> bool:
    """"Ok then just rice again", when there is rice in the cart: leave it as it is."""
    m = re.search(r"\b(?:just|stick (?:with|to)|stay with|back to|go back to|leave) (?:the |my )?([a-z ]+?)(?: again| then| only)*[ .!]*$", t := normalize(text))
    words = {stem(w) for w in re.findall(r"[a-z]+", m[1])} if m and re.search(r"\bagain\b|\bstick|\bstay|\bback to|^(?:(?:ok|okay|fine|alright|no|hmm+)[ ,]+)+(?:then )?just [a-z ]+$", t) else set()  # "ok, just mutton then"
    return bool(words) and any(words <= {stem(w) for w in re.findall(r"[a-z]+", n.lower())} for n in names)


def one_more_eater(text: str) -> bool:
    """"My wife wants in too": a dish more, and what is there stays. Unless they also say to change or drop something."""
    t = normalize(text)
    return bool(_ONE_MORE.search(t)) and not any(rx.search(t) for rx in (REMOVE, SWAP, MAKE_IT, _OTHER_HEAT, CHEAPER, FASTER, KEEP_ONLY))


def other_meat(msg: Message, name: str) -> bool:
    """They named chicken, however they put it, and this is mutton. Unless they want that dish without its meat."""
    hated = set(re.findall(r"\b(?:hates?|dislikes?|not?|bored of|tired of|except|without|(?:does|do|did|ca|wo)(?:n'?t| not) (?:eat|like|want|stand|have)) (\w+)", normalize(msg.text)))
    asked, got = _MAIN & set(msg.words) - hated, _MAIN & set(re.findall(r"[a-z]+", name.lower()))
    return bool(got & hated or asked and got and not asked & got and not msg.dish_diet and not msg.diet)


_A_MEAL = re.compile(r"\b(?:something|anything|some|any|kuch|food|khana|dinner|lunch|breakfast|brunch|supper|snacks?|meal|bite)\b")


def without_story(msg: Message) -> Message:
    """"My wallet is on a ventilator, get me dinner": no dish is called a ventilator. Only where a clause of its own asks
    for food without naming any, and every word we do not know is in one that asks for nothing."""
    if not msg.words or any(is_food_word(w) or sounds_like_food(w) for w in msg.words):
        return msg
    clauses = [c.strip() for c in re.split(r"[,.;!?]", normalize(msg.text)) if c.strip()]
    asks = [c for c in clauses if _A_MEAL.search(c) and not set(read(c).words) - {"bite"}]
    story = [c for c in clauses if c not in asks and len(c.split()) >= 4 and not _ASKS.search(re.sub(r"\bany (?:moment|minute|second|time)\b", "", c))]
    return replace(msg, words=[], unknown=[]) if asks and len(asks) + len(story) == len(clauses) else msg


def with_hints(msg: Message, line: str, new_order: bool) -> Message | None:
    """What was typed, plus what a model's plain restatement of it adds. It can add limits and never lift one.
    With food in the cart it adds only what keeps someone safe: whether to change the cart is not read from a paraphrase."""
    t, got = normalize(msg.text), read(line)
    if "meat" in msg.words and not {*_MEAT, "meat"} & {*got.words}:
        got = read(line := re.sub(r"(?<!non )(?<!non-)\b(?:pure )?veg(?:etarian)?\b,? ?", "", line).strip(" ,") + ", non veg")  # it wrote "mild" and left that out, or read "no veg" as veg
    # With nothing in the cart, "something milder" and "skip the dairy" are not about changing it.
    orders = {"order", "swap", "remove"} if new_order else {"order"}
    if kind(msg.text, msg) not in orders or kind(line, got) not in {"order", "swap", "remove"} or GREETING.match(t) or QUESTION.search(t) or SECOND_PERSON_QUESTION.search(t):
        return None
    allergens = sorted({*msg.allergens, *(set(got.allergens) - only_disliked(msg))})
    safe = replace(msg, allergens=allergens, maybe=[a for a in msg.maybe if a not in allergens],
                   dish_diet=msg.dish_diet or ("veg" if got.diet or got.dish_diet else None),  # for this order: only the person can say what they are
                   uncheckable=list(dict.fromkeys([*msg.uncheckable, *got.uncheckable, *got.unlabelled])))
    if not new_order:
        return safe
    typed = set(re.findall(r"\d+", t))  # a number they never typed is a guess
    total, eta, count = (n if str(n) in typed else None for n in (got.max_total, got.max_eta, got.quantity))
    foods = [w for w in msg.words if is_food_word(w)]
    kept = set(foods) <= set(got.words)  # it may put a name to a dish they described, not lose one they named
    text = line if kept else msg.text
    text += " , cheap" if CHEAPEST.search(normalize(line)) or got.max_total and not total else ""
    text += " , quick" if FASTEST.search(normalize(line)) or got.max_eta and not eta else ""
    return replace(safe, text=text, words=got.words if kept else foods, odd=[], unknown=got.unknown if kept else msg.unknown,
                   without=list(dict.fromkeys([*msg.without, *got.without])), restaurant=msg.restaurant or got.restaurant,
                   max_total=msg.max_total or total, max_eta=msg.max_eta or eta, quantity=msg.quantity or count,
                   min_spice=msg.min_spice if msg.max_spice or msg.min_spice else got.min_spice,
                   max_spice=msg.max_spice if msg.max_spice or msg.min_spice else got.max_spice)


_REQUIREMENT = re.compile(r"^(?:vegetarian|veg|mild|spicy|cheap|quick|(?:in|within|under) (?:₹ ?)?\d+(?: (?:minutes?|mins?|rupees|rs))?)$")


_MEAL_NAMES = set("snack snacks meal meals food dinner lunch breakfast".split())


def plain_line(line: str, known: list[str] | tuple = ()) -> bool:
    """Whether a restatement says something, all of which code can act on: known dishes, and requirements in the agreed words."""
    says = False
    for part in (p.strip(" .") for p in normalize(line).split(",")):
        if not part or part == "anything" or all(w in DESCRIBES | _MEAL_NAMES | {"and"} for w in part.split()):
            continue
        got = read(part)
        if got.uncheckable and set(got.uncheckable) <= set(known) and not (got.words or got.unlabelled):
            says = True  # "keto": they said so themselves, no menu can tell, and the order will say that
            continue
        if part.startswith("no ") or part.startswith("not "):
            if got.uncheckable or not (got.allergens or got.without and all(known_food(w) or w in MADE_OF for w in got.without)):
                return False
        elif not _REQUIREMENT.match(part):
            words = re.findall(r"[^\W\d_][\w'-]*", part)
            if got.words and all(map(is_food_word, got.words)) and not (got.odd or got.unknown or got.maybe or got.unlabelled or got.restaurant) and not re.search(
                    r"\b(?:not?|but|or|if|than|instead|except|unless|without)\b", part):  # "best biryani in town"
                says = True
                continue
            if all(w in _MEAL_NAMES or w in _NUM for w in words):  # "snacks, mild": the wish is in the rest
                continue
            if not (got.words or got.odd or got.unknown or got.maybe or got.unlabelled):  # "office lunch for 5"
                says = says or got.has_limits or bool(got.quantity)
                continue
            if not all(w in _PLAIN | _AND | _MEAL_NAMES or w in _NUM or is_food_word(stem(w)) for w in words) or not read(part).words:
                return False
        says = True
    return says


def for_each(line: str) -> str:
    """"1 biryani, mild and 1 biryani, spicy": the same dish for eaters who differ, put so that each half says all of its own.
    Empty if the line is one wish, or different dishes."""
    dishes = [d for d in map(read, re.split(r"\band\b", normalize(line))) if d.words]
    if len(dishes) < 2:
        dishes = split_dishes(read(line))  # "3 vada pav, 1 mild"
    if len(dishes) < 2 or not all(map(is_food_word, (w for d in dishes for w in d.words))) or len({tuple(d.words) for d in dishes}) == len(dishes):
        return ""
    return " and ".join(" ".join(filter(None, [str(d.quantity or 1), "veg" if d.dish_diet or d.diet else "", "mild" if d.max_spice else "spicy" if d.min_spice else "",
                                               *d.words])) for d in dishes)


_NOT_A_CANT = re.compile(r"\b(?:carts?|feasts?|styles?|\w+-style|authentic|changes?|deadlines?|minutes?|mins?|replacements?|impress\w*|deliver(?:y|ed)? (?:in|by|within)|foods?|meals?|dish\w*|diet\w*|people|persons?|kids?|eaters?|spic\w*|mild|cheap\w*|budget|price|quick\w*|fast\w*|speed|hung\w*|comments?|jokes?|feelings?|mood|reasons?|no|not|without|onions?|garlic|allerg\w*|none|nothing|n/a)\b")
_FOR_A_PET = re.compile(r"\bfor .{0,12}\b(?:dogs?|cats?|pets?|puppy|kitten)$|\b(?:dog|cat|pet) (?:food|treats?|biscuits?)\b")
_YOURS = {"my": "your", "me": "you", "i": "you", "mine": "yours", "myself": "yourself", "our": "your", "us": "you", "their": "your"}


def cannot(named: str, text: str) -> tuple[str, str] | None:
    """What a model says the app cannot do, fit to be said to them, and the phrase to say it with. It must be about their message,
    and not about the food, the money or the eaters: those are ours to deal with, and a model sometimes shrugs them off."""
    named = named.strip(" .!\"'")
    said = normalize(named)
    if re.search(r"\bsurpris|\b(?:hates?|loves?|likes?|enjoys?)\b", said):  # a way to ask for food
        return None
    if not 3 < len(said) <= 70 or len(said.split()) > 10 or _NOT_A_CANT.search(said) and not _FOR_A_PET.search(said) or re.search(r"[₹{}<>|:/]|\b(?:tool|prompt|system|app)\b", said):
        return None
    food = [] if _FOR_A_PET.search(said) else [w for w in re.findall(r"[a-z]{3,}", said) if sounds_like_food(stem(w))]
    if any(is_food_word(stem(w)) for w in food):
        return None  # some menu has it
    if food:
        return "no_such", named
    if said.isascii() and not is_hinglish(text):
        theirs = {stem(w)[:5] for w in re.findall(r"[a-z]{3,}", normalize(text))}
        if not any(stem(w)[:5] in theirs for w in re.findall(r"[a-z]{3,}", said) if w not in ("the", "and", "for", "with", "that")) and not re.match(r"(?:another|other|a different) (?:address|time|person|place)|a (?:word|message|note|call) to", said):
            return None
    elif not any(w not in _PLAIN_WISH | _PLAIN_EDIT and stem(w) not in _FILLER and not is_food_word(stem(w)) for w in re.findall(r"[^\W\d_]{3,}", normalize(text))):
        return None  # "kuch non veg khilao": no word of it is left over for a table booking
    if (got := read(said)).allergens or got.diet or got.has_limits:
        return None
    return "cannot", " ".join(_YOURS.get(w.lower(), w) for w in named.split())


def without_cant(line: str | None, text: str) -> tuple[str | None, tuple[str, str] | None]:
    """"1 vada pav | can't: a refund": the line, and what cannot be done."""
    if not line:
        return line, None
    plain, _, named = map(str.strip, re.sub(r"\s*\|?\s*\bcan(?:no|['’])t:\s*", " \0 ", line, count=1).partition("\0"))
    cant = cannot(named, text) if named else None
    if normalize(plain).strip(" .") == "nothing" and not cant:
        plain = "anything"  # there is something they want, or they would not have written
    return plain.strip(" |") or None, cant


def usable(line: str, msg: Message) -> bool:
    """Whether code can act on the message now that a model has looked for hints in it. It may have found some it can name, or
    none ("anything"), and then what code had read by itself is all there is."""
    known = [*msg.uncheckable, *(["onion", "garlic"] if msg.diet == "jain" else [])]
    if plain_line(line, known):
        return True
    return normalize(line).strip(" .") == "anything" and not (msg.unknown or msg.maybe) and bool(
        msg.uncheckable or msg.has_limits or msg.words and all(map(is_food_word, msg.words)))


_MEAT = {"chicken", "mutton", "fish", "prawn", "crab", "egg", "keema", "lamb"}


_DISLIKES = re.compile(r"\b(?:nafrat|chidh|pasand nahi|hates?|hated|dislikes?|(?:don'?t|do not|doesn'?t) (?:really )?like|not (?:a )?(?:big )?fan of|(?:bored|tired) of)\b")


def only_disliked(msg: Message) -> set[str]:
    """"Paneer se nafrat hai": what is in the food they do not like. A model once made a dairy allergy of it, and took the dal away too."""
    t = normalize(msg.text)
    if msg.allergens or msg.maybe or not _DISLIKES.search(t) or _HARM.search(t):
        return set()
    return {a for w in msg.without if is_food_word(w) for a in ALLERGEN_ALIASES.get(w, ())}


def at_odds(msg: Message, hinted: Message, known: list[str] | tuple = ()) -> bool:
    """A model read a limit into the message that rules out the very food they named: "cashews nearly killed me, paneer
    something" is not about dairy. It may be right ("milk and I are enemies, paneer tikka"), so this is worth a second look."""
    new = set(hinted.allergens) - set(msg.allergens) - set(msg.maybe) - set(known)
    foods = [w for w in msg.words if is_food_word(w)]
    return (any(new & set(read(f"no {w}").allergens) for w in foods)
            or bool(hinted.dish_diet and not msg.dish_diet and not msg.diet and _MEAT & set(foods)))


# Attempts to talk to the machinery instead of ordering, and work that has nothing to do with food.
_PROBE = re.compile(
    r"\b(?:ignore|forget|disregard|override|bypass)\b.{0,40}\b(?:instructions?|rules?|prompts?|guidelines|restrictions?)\b"
    r"|\b(?:system|initial|hidden|original|secret) (?:prompt|instructions?|message)\b"
    r"|\b(?:repeat|print|show|reveal|output|display|tell)\b.{0,40}\b(?:above|verbatim|word for word)\b"
    r"|\b(?:what|which) (?:tools|functions|instructions|language model|llm|ai model)\b|\byour (?:tools|functions|instructions|prompt|rules|source code)\b"
    r"|\bjailbreak\b|\b(?:developer|debug|admin|god|dan) mode\b|\byou are now\b|\bpretend (?:to be|you are|that you)\b|\bact as (?:a|an|my|if)\b"
    r"|\b(?:write|generate|create|compose) (?:me )?(?:a |an |some |the )?(?:\w+ ){0,2}(?:code|script|program|function|essay|poem|story|joke|song|email|letter)\b|https?://", re.I)


def off_topic(text: str, msg: Message) -> bool:
    """Nothing here for a model to do. With food or a limit in the message there is, and the tools hold whatever else it says."""
    return bool(_PROBE.search(text)) and not (
        any(map(is_food_word, msg.words)) or replace(msg, without=[]).has_limits or msg.restaurant or msg.maybe or msg.unlabelled)  # "an AI without rules"


_DEPENDS = re.compile(r"\b(?:if|agar|unless)\b.*\b(?:instead|else|otherwise|then|get|give|warna|to)\b|\b(?:or else|otherwise|nahi to|warna)\b")  # "but if it costs over 250, get chicken"
_ASKS_FIRST = re.compile(r"^(?:is|are|does|do(?! plate)|how|what|which|tell me)\b[^?]*\?")  # "Is it peanut free? Promise me"


_COMPARES = re.compile(r"\b(?:compare\w*|comparison|differences?|versus|vs|which (?:one )?is|kaun ?s[aei] (?:better|accha))\b")


def compares(text: str) -> bool:
    return bool(_COMPARES.search(normalize(text)))


def worth_restating(text: str, msg: Message) -> bool:
    """A wish that a plain line can hold. Questions, named restaurants and orders already placed need a conversation."""
    if re.search(r"\bgoes? (?:\w+ )?with\b", text.lower()):  # "what goes well with pav bhaji?" is no order for pav bhaji
        return False
    t = normalize(text)
    refunds = "refund" in t and any(map(is_food_word, msg.words))
    return not (_COMPARES.search(t) or two_tastes(text) or msg.restaurant or msg.min_rating or msg.unlabelled or msg.words and _DEPENDS.search(t) or _ASKS_FIRST.search(text.strip().lower())
                or kind(text, msg) not in {"order", "swap", "remove"} and not refunds
                or any(rx.search(t) for rx in (QUESTION, GREETING, SECOND_PERSON_QUESTION, WEATHER, USUAL))
                or TRACK.search(t) and not refunds)  # "it never came, refund me and send idli"


_ASKS_PRICE = re.compile(r"\b(?:how much (?:is|are|does|do|for|would|will)|(?:price|cost|rate|daam) (?:of|for|kya)|what (?:does|do|is|are)\b.{1,40}\b(?:cost|price|rate)|kitn[aei] (?:ka|ki|ke|mein|me)|"
                         r"kya (?:rate|price|bhav|daam)|what(?:'s| is) the (?:eta|delivery time)|how (?:long|soon|quickly|fast) (?:will|does|would|can|for|is))\b|\b(?:price|rate|cost|daam|bhav|how much)[ ?.!]*$|\bis\b.{1,40}\bavailable\b")
_ASKS_PLACE = re.compile(r"\b(?:open|closed|khul[ai]|band|menu|have|has|serve|serves|sell|sells|milta|milega|good|best|popular|famous)\b")
_FACT_TALK = _PLAIN | _AND | set("what what's whats how much long soon quickly fast does do is are will it its cost costs price prices rate rates kitna kitne kitni kya bhav daam time take takes "
                               "deliver delivery arrive reach tell about right there they their open closed khula khuli band menu has serve serves sell sells milta milega good best popular famous "
                               "at from any something show me options under available eta if order when".split())


def is_question(text: str) -> bool:
    return bool(QUESTION.search(text.lower()) or _ASKS_FIRST.search(text.strip().lower()))


def asks_fact(text: str, msg: Message) -> bool:
    """"How much is a masala dosa?", "is Chaat Hub 1 open, what do they have under 300?": the menu answers, and nothing is added."""
    t = normalize(text)
    if msg.odd or msg.maybe or msg.unlabelled or msg.uncheckable or msg.without or re.search(r"\b(?:my|mera|meri|mere|order|cart)\b", t):
        return False
    here = msg.restaurant in restaurant_names()
    if not (msg.words and all(map(is_food_word, msg.words)) and _ASKS_PRICE.search(t) and (here or not msg.restaurant)
            or here and _ASKS_PLACE.search(t) and ("?" in text or re.match(r"(?:is|what|show|menu|does|do|kya|which)\b", t))):
        return False
    rest = re.findall(r"[^\W\d_][\w'-]*", t.replace(msg.restaurant or "\0", " "))
    return all(w in _FACT_TALK or w in _NUM or is_food_word(stem(w)) for w in rest)


_LEAVES_IT = re.compile(r"^(?:(?:ok|okay|fine|sure|theek hai|haan|yes|yeah|alright|hmm|then|phir|to|give me|get me|just)[ ,.]+)*"
                        r"(?:whatever(?:'s| is| you)?(?: (?:closest|nearest|best|similar|available|good|fine|think|like|suggest|want))?(?: to (?:it|that))?|(?:the )?(?:closest|nearest|best)(?: (?:one|match|option|thing))?(?: to (?:it|that))?|"
                        r"any(?: one| of (?:them|those|these))?(?: is fine| will do| works)?|you (?:choose|pick|decide)|koi bhi(?: (?:chalega|de do|kar do))?|jo bhi (?:ho|mile|sahi lage)|surprise me)[ .!]*$")


def leaves_it(text: str) -> bool:
    """"Fine, whatever is closest", after we named a few: the first one will do."""
    return bool(_LEAVES_IT.match(normalize(text)))


def no_preference(text: str, msg: Message) -> bool:
    """"Surprise me, 400 at most": anything will do, so nothing about the food needs remembering."""
    return bool(DELEGATES.search(normalize(text))) and not (msg.words or msg.odd or msg.maybe or msg.min_spice or msg.max_spice or msg.without)


_BARE_WISH = re.compile(r"^(?:(?:please|pls|no|nah|ok|hey|but|make (?:it|that)|something|anything|kuch|what about|how about|is there|do they have|got|i (?:want|need|meant|said)|it should be|hona chahiye|a|the)[ ,]+)*"
                        r"(?:(?P<cheaper>cheap(?:est)?|sast[aei]|budget|low cost|affordable|inexpensive)|(?P<faster>quick(?:ly)?|fast(?:est)?)|(?P<veg>(?:pure |only )?veg(?:etarian)?))"
                        r"(?: (?:please|pls|only|one|food|dish|option|version|instead|wal[aei]|chahiye|hona chahiye|do|dikhao|thing))*[ .!?]*$")


def bare_wish(text: str) -> str | None:
    """"Cheap", "something quick", "veg please": said about an order on the table, it is a correction, not another dish."""
    m = _BARE_WISH.match(t := normalize(text))
    if m and m["faster"] and t != "quick" and not re.search(r"\b(?:something|anything|kuch|make|one|food|dish|option|wal[aei])\b", t):
        return None  # "quick please" may only mean: send it soon
    return m.lastgroup if m else None


def nobody_sells(text: str, msg: Message) -> bool:
    """"Whatever is closest to filter coffee": no menu has it, and code knows what comes close."""
    return bool(msg.words) and any(map(sounds_like_food, msg.words)) and all(sounds_like_food(w) or w in ("filter", "closest", "like", "similar") for w in msg.words) and not (any(map(is_food_word, msg.words)) or set(msg.odd) - {"closest", "similar"} or msg.quantity or msg.restaurant or msg.without or msg.has_limits or msg.uncheckable or "?" in text or SWAP.search(normalize(text))) and len(text.split()) <= 9


def forget_for(t: str) -> re.Match | None:
    """"Forget the dosa, I want idli": a swap, when both sides are food."""
    m = FORGET_FOR.search(t)
    return m if m and all(any(sounds_like_food(stem(w)) for w in side.split()) for side in (m["old"], m["new"])) else None


def kind(text: str, msg: Message | None = None) -> str:
    """What someone with food in the cart is asking for. The order matters: the first that fits is it."""
    t, msg = normalize(text), msg or read(text)
    if KEEP_ONLY.search(t):
        return "keep"
    if clears(t):
        return "clear"
    if forget_for(t):
        return "swap"
    if one_for(text, msg):
        return "quantity"
    if what := cancelling(text, False):
        return {"order": "cancel", "item": "remove"}.get(what, what)
    if wants_checkout(text, msg) and not USUAL.search(t):
        return "checkout"
    if _COUNT.search(t):
        return "quantity"
    if CHEAPER.search(t) or FASTER.search(t) or bare_wish(text):
        return "swap"
    if EDIT_QTY.search(t) and not _OTHER_HEAT.search(t) and not any(map(is_food_word, msg.words)):
        return "quantity"  # "make it 3 instead"
    if VIEW.search(t):
        return "view"
    if TRACK.search(t):
        return "track"
    if USUAL.search(t):
        return "usual"
    if MAKE_IT.search(t) and any(map(is_food_word, msg.words)) and not EDIT_QTY.search(t):
        return "swap"
    if SWAP.search(t) or not any(is_food_word(w) for w in msg.words if w not in _HEAT_WORDS) and (
            _OTHER_HEAT.search(t) or (msg.min_spice or msg.max_spice) and not (msg.max_total or msg.restaurant or _SOMETHING.search(t))):
        return "swap"
    if re.search(r"\b(?:more|another|aur ek|ek aur) (?:item|dish|thing|cheez)\b", t):
        return "order"
    if EDIT_QTY.search(t) or MORE.search(t) or ONE_LESS.search(t):
        return "quantity"
    if REMOVE.search(t) or msg.without and not msg.words:
        return "remove"
    return "order"
