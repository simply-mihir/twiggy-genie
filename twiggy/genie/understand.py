"""Deterministic reading of a chat message (English, Hinglish and Hindi).

This is the safety-relevant half of understanding: limits, allergies and yes/no must not depend on a
model's mood. Free-form food wishes are left to the planner.
"""

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from difflib import get_close_matches

from ..guardrails import ALLERGEN_ALIASES
from ..services.catalog import is_food_word, sounds_like_food, stem
from .normalize import normalize

_NUM = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
        "ten": 10, "dozen": 12, "couple": 2, "ek": 1, "do": 2, "teen": 3, "char": 4, "chaar": 4, "paanch": 5, "das": 10}
_N = r"(\d{1,2}|" + "|".join(w for w in _NUM if w != "do") + r"|do(?=\s+(?:plate|log|logon|kar|chahiye|bana)))"

# --- yes / no ---------------------------------------------------------------------------------

_YES_CORE = set("yes yep yeah yup yess ya y ok okay okey sure confirm confirmed proceed absolutely definitely "
                "haan han haa ha haanji hanji ji theek thik sahi pakka done alright fine correct perfect bilkul kardo certainly".split())
_YES_FILL = set("please pls thanks thank you go ahead place it the this my order do now kar karo do de dena hai h na "
                "looks good great i am sir bhai yaar all with that and that's thats let's lets dijiye dijie kijiye right".split())
_YES_PHRASE = re.compile(r"\b(go ahead|place (it|the order|my order|order|this order)|do it|order it|(order )?kar do|"
                         r"looks good|order karo|sounds good|go for it|of course|kar (?:dijiye|dijie)|why not)\b")
_NO = re.compile(r"^(no|nope|nah|nahi|nahin|mat|don'?t|do not|stop|wait|not now|later|never ?mind|rehne do|cancel( it| that)?)\b")


def is_yes(text: str) -> bool:
    """True only when the whole message is agreement. 'yes but make it two' is an edit, not a yes."""
    words = re.findall(r"[^\W\d_]+(?:'[a-z]+)?|\d+", normalize(text))
    if not words or len(words) > 8 or "?" in text:
        return False
    phrase = _YES_PHRASE.search(" ".join(words))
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


def is_no(text: str) -> bool:
    """'no thanks' declines. 'no, make it two' and 'no peanuts' are instructions, not answers."""
    if not _NO.match(normalize(text)) or len(text.split()) > 6:
        return False
    msg = read(text)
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
    re.compile(rf"\ballerg\w*\s+(?:to|from|hai|h|se)?\s*{_LIST}"),
    re.compile(rf"\b{_LIST}\s*-?\s*(?:free|less|allerg\w*|(?:se|ki|ka|ke)\s+allerg\w*|(?:se|ki|ka)\s+(?:problem|dikkat|reaction)|intoleran\w*|"
               rf"nahi|nahin|mat|na (?:ho|daal\w*|dal\w*)|ke (?:bina|bagair)|(?:makes?|made|kills?|gives?|hurts?)\s+(?:me|my|him|her|us|them))\b"),
]
_NEGATIVE = re.compile(r"\b(?:no|not|nothing|none|never|without|don'?t|can'?t|cannot|won'?t|doesn'?t|isn'?t|avoid|away|out|allerg\w*|sick|ill|react\w*|"
                       r"nahi|nahin|mat|bina)\b")
_NOT_ALLERGIC = re.compile(r"\b(?:not|never|no longer|isn'?t|aren'?t|ain'?t)\s+(?:really\s+)?(?:allergic|intolerant)\b(?:\s+to\s+[a-z ]+)?|"
                           r"\b[a-z]+ (?:se |ki )?allerg(?:y|ic) nahi\b")
_CELIAC = re.compile(r"\bc(?:o)?eliac(?:s|'s)?(?: disease)?\b")
# "allergic to mustard and peanuts": read the whole list, so an allergy we cannot check is noticed, not dropped.
_ALLERGY_LIST = re.compile(r"\b(?:allerg\w*|intoleran\w*|anaphyla\w*)\s+(?:to|from|of)\s+(.+?)(?=[.;!?]|$|\b(?:but|so|please|pls|under|within|"
                           r"want|order|for|in \d+|(?:and|,)\s*(?:i|we|get|order|want|show|find|give|need|suggest|something))\b)")
# "mustard and groundnut oil allergy", "sarson se allergy hai": the list comes first.
_ALLERGY_AFTER = re.compile(r"((?:[a-z]+(?:\s*[,/&]\s*|\s+)){0,6}[a-z]+)\s+(?:se\s+|ki\s+|ka\s+|ke\s+)?(?:allergy|allergies|allergic|intoleran\w*)\b")
_LIST_STARTS = re.compile(r".*\b(?:have|has|had|having|with|my|a|an|the|is|am|are|i|i'm|got|severe|serious|bad|mild|known|food|mujhe|mereko|humein|main|"
                          r"unko|usko|bete|beti|ko|hai|get|me|want|need|please|due|because|of)\b")
_NOT_AN_ALLERGEN = set("any the other food foods have has had with severe serious bad mild known and are not her his their this that "
                       "about some also being anything nothing everything all most kind kinds stuff things lactose tree your our "
                       "se ki ka ke hai oil powder products product items son daughter wife husband mom dad kid".split())
_DIET = [
    ("jain", re.compile(r"\bjain\b|\b(?:no|without|bina)\s+onions?\s*(?:,|and|or|&|aur|ya|nor)?\s*(?:no\s+|without\s+)?garlic\b|"
                        r"\b(?:no|without|bina)\s+garlic\s*(?:,|and|or|&|aur|ya|nor)?\s*(?:no\s+|without\s+)?onions?\b|\bonion garlic (?:nahi|free)\b")),
    ("eggetarian", re.compile(r"\b(eggetarian|eggitarian)\b")),
    ("veg", re.compile(r"\b(vegetarian|pure veg|shudh|shakahari|vegan|(?:only|strictly) veg|veg only|"
                       r"(i'?m|i am|we are|we're|main|hum) (a )?(pure )?veg)\b(?! or non)|"
                       r"\b(?:i|we) (?:don'?t|do not|never) (?:eat|have|take) (?:any )?(?:meat|non[ -]?veg)|\bmain (?:non[ -]?veg|meat) nahi\b")),
]
_NOT_DIET = re.compile(r"\bnot (a )?(vegetarian|vegan|jain|veg)\b|(?<!eat )(?<!have )(?<!take )\bnon[ -]?veg\w*")
# "veg biryani" and "no meat today" describe this dish. "I am vegetarian" describes the person, and lasts.
_VEG_DISH = re.compile(r"(?<!non )(?<!non-)\bveg(?:gie|ges)?\b(?! or non)|\bmeat[ -]?(?:less|free)\b|"
                       r"\b(?:no|not|without|avoid|skip|bina|don'?t want)\s+(?:any\s+)?(?:meat|non[ -]?veg\w*)\b")
_DISH_WORDS = {"paneer", "butter", "prawn", "crab", "fish", "egg"}
_MEAT = set("chicken mutton prawn crab fish egg rogan josh meat".split())
_NOT_FOODS = re.compile(r"\b(?:no|not|without|avoid|skip|minus|bina|bagair|except(?: for)?|anything but|everything but|other than|apart from|"
                        r"excluding|instead of|(?:is|are|was) not|(?:bored|sick|tired) of|don'?t (?:want|like|eat|give me|add|include)|do not (?:want|like|eat)|hate|no more)\s+"
                        r"(?:(?:any|the|a|more)\s+)?((?:[a-z]+)(?:(?:\s+|\s*,\s*)(?:or\s+|and\s+|nor\s+|no\s+)?[a-z]+){0,3})")
_FOODS_NOT = re.compile(r"\b([a-z]+)\s+(?:nahi|nahin|mat|ke (?:bina|bagair|alawa|siva)|chhod ke|chhodkar)\b")
# Wishes no menu can confirm. They do not stop an order; they are named on every preview.
_UNCHECKABLE = [(re.compile(rf"\b(?:{rx})\b"), name) for rx, name in [
    (r"halal", "halal"), (r"kosher", "kosher"), (r"diabetic|sugar[ -]?free|(?:no|without|less) (?:added )?sugar", "sugar"),
    (r"vrat|upvas|upwas|fasting", "fasting food"), (r"organic", "organic"), (r"msg[ -]free|no msg", "MSG"),
    (r"(?:no|without|skip the|bina) onions?", "onion"), (r"(?:no|without|skip the|bina) garlic", "garlic"),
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
_AT_LEAST = re.compile(r"\b(?:rated|rating)\s*(?:of|is|:)?\s*(?:above|over|at least|minimum|more than)\s*(\d(?:\.\d)?)(?:\s*stars?)?\b|"
                       r"\b(?:above|over|at least|minimum|more than)\s*(\d(?:\.\d)?)\s*(?:stars?|rat\w+)\b|"
                       r"\b(\d(?:\.\d)?)\s*(?:\+\s*(?:stars?|rat\w+)|stars?\s*(?:and|or) (?:above|up|more|higher))")
_STARS = re.compile(r"\b\d(?:\.\d)?[ -]?stars?(?:[ -]rat(?:ed|ing))?\b")
_HOURS = r"(half an?|half|an|one|ek|aadhe|adhe|\d+(?:\.\d+)?)\s*(?:hours?|hrs?|ghante|ghanta)(\s+and a half)?\b"
_MAX_ETA = [
    re.compile(r"\b(?:in|within|under|less than|before|max|maximum)\s*(?:\d{1,3}\s*(?:-|–|to)\s*)?(\d{1,3})\s*(?:min|mins|minutes?)\b"),
    re.compile(r"(?<!after )\b(\d{1,3})\s*(?:min|mins|minutes?)\b(?! (?:ago|late|later|baad))"),
    re.compile(rf"\b(?:in|within|under|less than|max(?:imum)?)\s*{_HOURS}"),
    re.compile(rf"\b{_HOURS}\s*(?:mein|me|ke andar|max|tak)\b"),
    re.compile(rf"^{_HOURS}$"),
]
_BY_CLOCK = re.compile(r"\b(?:by|before)\s+(\d{1,2})(?::(\d{2}))?\s*(am|pm|o'?clock|baje)\b|\b(\d{1,2})\s*(baje) (?:tak|se pehle)\b")
_EACH = re.compile(r"\b(?:each|apiece|per (?:person|head|plate|dish|piece|portion)|a (?:plate|head))\b")
_LESS_SPICY = re.compile(r"\b((?:don'?t|do not|can'?t|cannot) (?:like |want |eat |have |handle |do )?(?:it )?(?:too |very |so )?(?:spicy|spice)|(?:no|zero|without|bina|less|kam) (?:chill?i(?:es)?|mirchi?|masale)|(?:not at all|kam|zero) spic[ey]|(?:mirchi?|teekha|masala|spice) (?:nahi|mat|kam|thoda kam)|less spicy|not (?:too |so |very |that |really )?spicy|non[- ]spicy|milder|mild|no spice|kam (?:teekha|mirch|spicy)|"
                         r"light)\b")
_MORE_SPICY = re.compile(r"\b(spicier|more spicy|spicy|teekha|tikha|hot and|masaledar|extra hot)\b")
_QTY = [
    re.compile(rf"\bmake (?:it|that|them)\s+(?:for\s+)?{_N}\b"),
    re.compile(rf"\b{_N}\s+(?:kar do|kardo|bana do)\b"),
    re.compile(rf"\b{_N} of (?:those|these|them|that|it)\b"),
    re.compile(rf"\bfor\s+{_N}(?:\s+(?:people|persons?|of us|friends))?\b(?!\s*(?:rs|rupees|min))"),
    re.compile(rf"\b(?:family|group|party|team|table|gang) of\s+{_N}\b"),
    re.compile(rf"\b{_N}\s+(?:plates?|portions?|servings?|log|logon|people|persons|friends|kids|guests|of (?:us|them))\b"),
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
    "yes yeah yep yup ok okay sure haan ji theek thik haina no nah nahi nahin mat na nope mein tak se hoon hu tha the wo woh yeh ye ek "
    "bas aaj abhi zara thoda bahut zyada bhaiya dijiye kijiye milega milegi milta bucks each everyone everybody everything "
    "star stars rated rating ratings above over least dinner's could've i'll i'd i've you're we're there's let's can't "
    "won't isn't they're gonna wanna gimme lemme ordered delivering hungry starving sir madam meat first second third last one's ones "
    "bit someone maximum minimum hours hrs ghante ghanta baje clock tonight's tomorrow already still again please want's looking "
    "only severe serious mild half jaldi contain contains containing son daughter wife husband mom dad mother father kid kids child children monday tuesday "
    "wednesday thursday friday saturday sunday holiday birthday anniversary guests guest colleague colleagues roommate since because "
    "feeling sick unwell doctor said says told tell yahan wahan bolo batao dikhao lao laao le lo lena daal dal-do bade bada chhota "
    # Everyday words that say nothing about food. A dish nobody has heard of is still noticed: see catalog.sounds_like_food.
    "about after again ago almost alone along always any anyone around ask asked away back because become been before began begin behind being "
    "believe better between big bored both bring brought call came cannot check come coming consider continue cook cooked cool could couple "
    "course cute day days decide did different difficult dinner does doing done down during early easy either else end enjoy enough even ever "
    "every exactly except expect explain extra eyes face fact family far feed feeding few fill filling final finally first fix folks follow forget "
    "forgot friendly full fun further gave gift given glad goes going gone got grab grandma grandmother grandfather grandpa aunt uncle brother "
    "sister boss team happen happened happy hate haven't having hear heard heavy help her here hers him his home hope hour house however "
    "huge hurry if important inside into isn't its job joining keep keeping kept kind knew known large last late later learn least leave left "
    "life listen live long look looks lots loved low made make many matter mean means meet meeting mention might mind mine minute miss moment "
    "money month more most mostly move much must myself name near nearby need needs never next nobody none normal nothing notice "
    "often oh old once ones only onto open other others ought ourselves outside over own paid part party past pay people perhaps person "
    "place plan planning play point possible prefer preferably pretty price probably problem put quite rather ready real reason remember "
    "rest right run said same saw say see seem seems seen self send sent serious serve served serving set several shall share she short "
    "should side simple since sit size sleep slow small somebody somehow sometimes somewhere soon sort sound sounds spend stay stop "
    "stuff such suggest sure swear take takes taken talk taste tastes tell ten than their them themselves then these thing things think this "
    "those though thought through time times tired together told too took top toward treat true trust turn type under understand until up "
    "upon use used usually very via visit wait waiting walk warm was wasn't watch watching way week weekend weeks well went were while "
    "whole whose why wife willing wish without wonder word work working world worry worth would wow wrong year yet young yours yourself yum "
    "um uh hmm hm oh ooh actually alright basically honestly literally seriously btw ok lol pata mann karta karti khila khilao khilaao "
    "khilado mangao manga mangwana peena pilao dekho dekhna sunna suno chaho chahte chahiye thik hoga hogi hain the tha thi kaun kaunsa "
    "konsa kitna kitne kaisa kaise kab kyun kyon agar lekin magar warna matlab waise wahi yahi isse usse unke inke uske iske apna apni "
    "total altogether par pe bhejo bhejna bhijwao bhijwa mangwa mangwao laao lao lana banao aap aapka tum tumhara mummy papa maa beta beti dost doston ghar office shaam subah raat dopahar abhi turant phir fir bilkul "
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
    min_rating: float | None = None
    dish_diet: str | None = None  # "veg biryani": this dish only, not the person
    without: list[str] = field(default_factory=list)  # "biryani but no chicken"
    uncheckable: list[str] = field(default_factory=list)  # wishes no menu can confirm, such as halal
    min_spice: int | None = None
    max_spice: int | None = None
    restaurant: str | None = None
    words: list[str] = field(default_factory=list)  # what is left: the food wish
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


def _allergen(word: str) -> tuple[str, ...]:
    """What an allergy word stands for, forgiving a typo: 'penuts' is peanut."""
    key = re.sub(r"[ -]", "_", word).replace("shell_fish", "shellfish").replace("sea_food", "seafood")
    if key not in ALLERGEN_ALIASES and len(key) > 4 and stem(word) not in _FILLER | _POSTPOSITIONS and (near := get_close_matches(key, ALLERGEN_ALIASES, 1, 0.84)):
        key = near[0]
    return ALLERGEN_ALIASES.get(key, ())


_ALLERGY_WORDS = r"tree[ _-]nuts?|shell[ _-]fish|sea[ _-]food|[a-z]+"


def _allergy_list(text: str) -> tuple[set[str], list[str], int]:
    """'mustard, peanuts and soy, dosa please' -> ({peanut, soy}, ['mustard'], where the list stops)."""
    known, unknown, end = set(), [], len(text)
    start = 0
    for n, sep in enumerate([*re.finditer(r"[,&/]|\b(?:and|or|aur|ya)\b", text), None]):
        part, begins = text[start:sep.start() if sep else end], start
        start = sep.end() if sep else end
        words = re.findall(_ALLERGY_WORDS, part)
        hits = [h for w in words if (h := _allergen(w))]
        rest = [w for w in words if stem(w) not in _FILLER and w not in _NOT_AN_ALLERGEN]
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
        rest = [w for w in words if stem(w) not in _FILLER and w not in _NOT_AN_ALLERGEN]
        if hits:
            known.update(a for h in hits for a in h)
        elif n and any(is_food_word(stem(w)) for w in rest):
            break  # "masala dosa, peanut allergy": this part is the order
        elif rest:
            unknown.append(" ".join(rest[-3:]))
        end = begins
    return known, unknown[::-1], end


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
        if not is_food_word(stem(w)) or stem(w) == "veg":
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
    while (m := _FOODS_NOT.search(rest)) and _foods([m[1]]):
        found.append(stem(m[1]))
        rest = _cut(rest, m)
        before = re.search(r"([a-z]+)\s*$", rest[:m.start()])
        others = _foods(re.findall(r"[a-z]+", rest[m.start():]))
        if before and others and _foods([before[1]]):  # "butter chicken nahi, paneer": the whole name is off
            found[-1] = f"{stem(before[1])} {found[-1]}"
            rest = f"{rest[:before.start()]}{rest[m.start():]}"
    return list(dict.fromkeys(found)), rest


def read(text: str) -> Message:
    msg = Message(text=text)
    rest = _NOT_ALLERGIC.sub(" . ", normalize(text))
    rest = re.sub(rf"\b({_ALLERGEN})less\b", r"no \1 , ", rest)  # eggless

    # Limits come first: "300 ke andar, moongfali se allergy" must not lose its "ke andar" to the list of allergies.
    if m := _BY_CLOCK.search(rest):
        msg.max_eta = _minutes_until(int(m[1] or m[4]), int(m[2] or 0), m[3] or m[5])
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

    found: set[str] = set()
    unlabelled: list[str] = []
    if _CELIAC.search(rest):
        found.add("gluten")
        rest = _CELIAC.sub(" . ", rest)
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
    for clause in re.split(r"[,.;!?]|\bbut\b", rest):
        if _NEGATIVE.search(clause):
            for w in re.findall(_ALLERGY_WORDS, clause):
                if stem(w) not in _DISH_WORDS and (known := _allergen(w)):
                    found.update(known)
                    rest = re.sub(rf"\b{re.escape(w)}\b", " ", rest)
    if re.search(r"\bvegan\b", rest) and not re.search(r"\bnot (?:a )?vegan\b", rest):
        found.update(("dairy", "egg"))
    msg.allergens, msg.unlabelled = sorted(found), list(dict.fromkeys(unlabelled))

    diet_text = _NOT_DIET.sub(" ", rest)
    msg.diet = next((d for d, rx in _DIET if rx.search(diet_text)), None)
    for d, rx in _DIET:
        if d == "jain":
            rest = rx.sub(" . ", rest)
    veg_dish = bool(_VEG_DISH.search(rest))
    msg.uncheckable = [name for rx, name in _UNCHECKABLE if rx.search(rest)]
    for rx, _ in _UNCHECKABLE:
        rest = rx.sub(" . ", rest)

    if m := _AT_LEAST.search(rest):
        msg.min_rating = min(float(m[1] or m[2] or m[3]), 5)
        rest = _cut(rest, m)
    rest = _STARS.sub(" . ", rest)
    each = _EACH.search(rest) if msg.max_total else None
    if each:
        rest = _cut(rest, each)

    if m := _LESS_SPICY.search(rest):
        msg.max_spice = 2
        rest = _cut(rest, m)
    elif m := _MORE_SPICY.search(rest):
        msg.min_spice = 3
        rest = _cut(rest, m)

    if m := re.search(r"\bfrom\s+(?!(?:my|our|your|his|her|their|this|that)\b)(?:the\s+)?([a-z][\w' ]*?)(?=\s*(?:[,.;!?]|$|\b(?:whatever|under|for|with|please|and)\b))", rest):
        if m.group(1) not in ("there", "here", "them", "home", "anywhere", "somewhere", "same place", "it"):
            msg.restaurant = m.group(1).strip()
            rest = _cut(rest, m)

    msg.without, rest = _left_out(rest)
    # "anything but peanuts" is about an ingredient; "anything but paneer" may only be about the dish.
    for w in [w for w in msg.without if w not in _DISH_WORDS and w in ALLERGEN_ALIASES]:
        msg.without.remove(w)
        msg.allergens = sorted({*msg.allergens, *ALLERGEN_ALIASES[w]})

    for rx in _QTY:
        if m := rx.search(rest):
            msg.quantity = _number(m.group(1))
            rest = _cut(rest, m)
            break
    else:
        # "can I get 3 masala dosas", "mujhe do dosa": a number right in front of a dish.
        for m in re.finditer(r"(?<![\w₹.,])(?<!kar )(?<!de )(?<!bhej )(?<!bana )(?<!la )(\d{1,2}|do|" + "|".join(w for w in _NUM if w != "do")
                             + r")\s+(?:x\s+)?([a-z]+)", rest):
            if is_food_word(stem(m.group(2))) and _number(m.group(1)):
                msg.quantity = _number(m.group(1))
                rest = f"{rest[:m.start()]} {rest[m.start(2):]}"
                break
    if msg.quantity == 0:
        msg.quantity = None

    if each and msg.quantity:
        msg.max_total *= msg.quantity

    words = [stem(w.strip("'")) for w in re.findall(r"[a-z][a-z']*|\d+", rest)]
    msg.words = list(dict.fromkeys(w for w in words if w not in _FILLER and not w.isdigit() and len(w) > 1))
    if any(map(sounds_like_food, msg.words)) or msg.has_limits:
        # "chicken lasagna under 300": lasagna next to a dish may well be one. Said apart from any, it is probably not.
        msg.unknown = [w for w in msg.words if not sounds_like_food(w)]
    if veg_dish and not _MEAT & set(msg.words):  # "one veg and one chicken biryani" is not a rule about either
        msg.dish_diet = "veg"
    return msg


def split_dishes(msg: Message) -> list[Message]:
    """'2 mutton biryani and 1 prawn curry' -> one message per dish, each with its own words and quantity."""
    parts = [read(p) for p in re.split(r"\s*(?:,|&|\+|\band\b|\baur\b|\bplus\b)\s*", normalize(msg.text)) if p.strip()]
    for p in parts:
        p.words = [w for w in p.words if is_food_word(w)]
    return [p for p in parts if p.words]


def wants_checkout(text: str, msg: Message) -> bool:
    """'checkout' or a yes with no live preview: show the current preview rather than order blindly."""
    return is_yes(text) or bool(CHECKOUT.search(normalize(text))) and not set(msg.words) - {"checkout", "check", "confirm"}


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

EDIT_QTY = re.compile(rf"\b(make (it|that|them)\s+(for\s+)?{_N}|{_N} of (?:those|these|them|that|it)|{_N}\s+(kar do|kardo)|double it)\b")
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
TRACK = re.compile(r"\b(track|where('?s| is) (my|the|it|our)|kab (?:tak )?(?:aayega|aaega|pahunchega)|order status|status of|kahan|kaha hai|how long|when will|arriv(e|ing) when)\b")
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
    t = normalize(text)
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
    """Ask or act? Returns the phrase to ask with. Ask only when acting would be a guess, and only once in a row.

    Two cases: an edit with nothing to edit, and a wish with no dish, cuisine, restaurant or limit.
    """
    t = normalize(msg.text)
    if msg.words:
        t = t.replace("instead", "")  # "get me fish instead", after calling off the first idea: a new wish, not an edit
    if cart_empty and (EDIT_QTY.search(t) or SWAP.search(t) or REMOVE.search(t)):
        return "ask_empty"
    specific = msg.words or msg.has_limits or msg.restaurant
    known = any(rx.search(t) for rx in (TRACK, VIEW, CLEAR, USUAL, CHECKOUT, CANCEL_ORDER, GROUP, WEATHER, DELEGATES, SWAP, REMOVE,
                                        EDIT_QTY, CHEAPER, CHEAPEST, FASTEST, ADD, SECOND_PERSON_QUESTION))
    if not specific and not known and not already_asked:
        return "ask_mood"
    return None
