"""A small model of our own that says what kind of message it is. It runs in the process: no key, no quota, under a millisecond.

It is a linear classifier over words and letter groups, trained by evals/train_intent.py on messages other models wrote, and it only
sorts: "they want more of it", "they ask for the price", "something else". Which dish and how many is read by code, and code
turns the two into a plain sentence the rules are sure about ("add 2 more rasmalai"). If a dish or a number does not add up, nothing
is said and the message goes the way it would have gone. A cancellation is never taken from here, and a yes only if every word in it is
one that yeses are made of (`agrees`).
"""

import functools
import gzip
import json
import math
import re
from difflib import SequenceMatcher
from pathlib import Path

from . import loosely, whole
from . import understand as u
from .loosely import _N, _PORTION, _numbers, _same, _taken_back
from .normalize import normalize
from .whole import base, mark, number_of

WEIGHTS = Path(__file__).with_name("intent.json.gz")
SURE, ENOUGH = 0.8, 0.6  # for a yes, and for what is only shown again
_NUM = re.compile(r"\b(?:\d{1,2}|one|two|three|four|five|six|seven|eight|nine|ten|ek|teen|char|chaar|paanch|panch|chhe)\b")


def masked(text: str, items: list[dict]) -> str:
    return mark(normalize(loosely.spelled(text)), items)


def _shape(t: str, items: list[dict], placed: bool) -> str:
    """The message with its dishes and numbers left blank, but for whether a number is more or less than what is there."""
    has = items[0]["quantity"] if len(items) == 1 else 0

    def number(m: re.Match) -> str:
        n = number_of(_same(m[0])) or 0
        return "NUM" if not has or n > 12 else "NUMSAME" if n == has else "NUMLESS" if n < has else "NUMMORE"
    t = re.sub(r"#\S+", " NEWDISH ", re.sub(r"@\d+", " CARTDISH ", t))
    t = _NUM.sub(number, re.sub(r"₹? ?\b\d{3,}\b", " MONEY ", t))
    return f"{'PLACED' if placed else f'CART{min(len(items), 2)}'} {t}"


def features(t: str, items: list[dict], placed: bool) -> dict[str, float]:
    words = re.findall(r"\w+|\?", _shape(t, items, placed))
    where, rest = words[0], words[1:]
    found = {f"{where}|{w}" for w in rest} | {where}
    for n in (1, 2, 3):
        found |= {" ".join(rest[k:k + n]) for k in range(len(rest) - n + 1)}
    for w in rest:
        if w.islower():
            for n in (3, 4):
                found |= {f"~{f'<{w}>'[k:k + n]}" for k in range(len(w) + 3 - n)}
    size = 1 / math.sqrt(len(found))
    return dict.fromkeys(found, size)


@functools.cache
def _model() -> tuple[list[str], list[float], dict[str, list[list[float]]]]:
    d = json.loads(gzip.decompress(WEIGHTS.read_bytes()))
    return d["kinds"], d["bias"], d["weights"]


def warm_up() -> None:
    """Read the weights at the start, so that the first message does not wait for it."""
    if WEIGHTS.exists():
        _model()


def shares(kinds: list[str], score: list[float]) -> tuple[str, float]:
    top = max(score)
    total, best = sum(math.exp(s - top) for s in score), kinds[score.index(top)]
    alike = next((g for g in _TOGETHER if best in g), {best})
    return best, sum(math.exp(s - top) for k, s in zip(kinds, score, strict=True) if k in alike) / total


def kind(t: str, items: list[dict], placed: bool) -> tuple[str, float]:
    """What kind of message this is, and how sure that is."""
    kinds, bias, weights = _model()
    score = list(bias)
    for f, x in features(t, items, placed).items():
        for k, w in weights.get(f, ()):
            score[int(k)] += w * x
    return shares(kinds, score)


_TOGETHER = [{"only", "drop one", "drop veg"}, {"set", "less", "set one"}, {"more", "more of one"}, {"price", "compare"}]  # code tells these apart by the dishes and the numbers
_ONE_WAY = {"total": "what's my total?", "time": "how long will it take?", "track": "where is my order?", "again": "order again", "cheaper": "something cheaper"}
# What such a message cannot do without. The model has only seen so many kinds: "which is lighter, dal makhani or rogan josh?" looked like a price to it.
_NEEDS = {k: re.compile(rf"\b(?:{rx})") for k, rx in {
    "price": r"cost|cst|pric|rate|charg|pay|how much|damage|kitn|daam|bha+v|worth|rupe|set me back|keemat|kimat|expens|going for|run me",
    "compare": r"mah[ae]?ng|cheap|cost|pric|expens|sast|mehe?ng|budget|wallet|pocket|afford|econom|money|rate|less for|kam (?:daam|paise)|paise|charg",
    "spicy": r"te+z\b|spic|hot\b|heat|mirch|teekh|tikh|mild|fier|chill?i|kick\b",
    "total": r"tot[ae]?l|bill|pay|cost|damage|how much|amount|kitn|pric|owe|sum\b|altogether|come to|paise",
    "time": r"waqt|samay|time|long|min|when|kab\b|eta\b|arriv|reach|soon|der\b|deri|fast|quick",
    "track": r"where|whre|track|status|kahan|kaha\b|kidhar|updat|locat|far\b|rider|reach|deliver|pahunch",
    "again": r"again|same|repeat|phir|fir se|dobara|wahi|vahi|another|last|reorder|re-order|once more|one more time|usual|previous|pichl",
    "cheaper": r"mah[ae]?ng|costly|cheap|sast|budget|expens|pric|cost|mehe?ng|afford|wallet|steep|econom|pocket|too much|kam (?:daam|paise|price)|lower|rate|paisa",
    "address": r"addre?s|adress|office|pat[ae]\b|work\b|workplace|offic|oiffce|home|ghar|place|desk|location",
    "kitchen": r"oil|tel\b|greas|ghee|butter|chikn",
}.items()}
# And what makes it more than that kind of message: a second question, or a wish about one of several.
_AN_EDIT = re.compile(r"\b(?:spic\w*|teekh\w*|mild\w*|mirch\w*|again|usual|kuch (?:aur )?nahi|nothing|double|twice|triple|half|aadha|adha|of (?:them|these|those) (?:to|with|without|less|be)|if|unless|\?.*\bor\b)\b")
_BUT_NOT = {k: _AN_EDIT for k in ("set", "set one", "more", "more of one", "less", "only", "drop one", "drop", "add", "swap")} | {
    "again": re.compile(r"\b(?:what|kya|which|when|kab|repeat that|say (?:that|it)|every|daily|roz|did i|week|tomorrow|cancel\w*)\b"),
    "cheaper": re.compile(r"\b(?:restaurant|place|elsewhere|where|kahan|faster|spic\w*|mild\w*)\b|\bor\b|\d{2,}"),
    "kitchen": re.compile(r"^(?:is|are|was|how|what|which)\b|\bor\b"),
    "total": re.compile(r"\b(?:spic\w*|how long|time|minutes)\b"),
    "time": re.compile(r"\b(?:spic\w*|open|close[sd]?|total|bill|cost)\b"),
    "price": re.compile(r"\b(?:how long|time|minutes|spic\w*|teekh\w*|available|milega|healthy|calorie\w*)\b"),
    "compare": re.compile(r"\b(?:how long|faster|quick\w*|spic\w*|teekh\w*|light\w*(?! on (?:the|my) (?:wallet|pocket))|health\w*|tast\w*|better|best|rating|rated)\b"),
}
_GOES = r"(?:remov\w*|remoo?v\w*|delet\w*|drop\w*|cancel\w*|ditch|scrap|scratch|forget|skip|lose|toss|take|taking|out|off|hata\w*|nika+l\w*|without|no|not|don't|nahi|mat|minus|rid|cut|leave out)"
_REST = r"(?:rest|others?|other (?:one|dish|item)|everything else|ba+ki|dusr[aei]|doosr[aei])"
_KEPT = r"(?:keep\w*|only|just|sirf|bas|rakh\w*|rehn\w*|stay\w*|remain\w*|stick|fine|enough|kaafi|same|untouched|unchanged|leav\w*|chod|as (?:it|they)|alone|waise|waisa|waisi|hold on to|want|chahiye|as is|alone|still)"
# All that a yes is made of. One word from outside and it is not a yes for this check: "yes, reject the order", "yes, order sunday".
_YES_WORDS = frozenset("""
    yes yeah yep yup yea yaa ya ywa yess haan han haa haanji hanji ji ok okay okey sure perfect perfectly great wonderful theek thik sahi bilkul pakka alright right
    correct fine good cool nice awesome lovely excellent absolutely definitely certainly acceptable sounds sound looks look seems works that that's this it it's is all
    and so then the my an order place placing confirm confirmed confirming proceed go ahead finalize finalise book lock please pls plz kindly now rn abhi ab just you may
    can i i'm we us me to for in with be am happy ready let's hai hain hi ho kar karo kardo do de dena dijiye dijiyega dein bhej bhejo bhejdo send laga mangwa yeh ye yahi
    yehi wahi isko ise beta bhai bhaiya yaar bro sir madam didi boss dear um uh oh hmm well thank thanks you've got away exactly immediately asap quickly thts ths thnx
    thx much very really final finally finish sorted cheers fr bet totally completely quite super through thru as shown set agree agreed vibe vibes bestie aunty auntie
    uncle auntyji uncleji sahib man dude buddy mate fam chalo chaliye toh hoon lag raha rahi lagao lagwao lagayein karein karna kro le lo lelo dete deti aage badho badhao
    badhaiye badhte kripya jaldi fatafat turant initiate needful displayed excited accha acha achha badhiya mast everything fire lit dope solid neat clean valid legit
    gucci superb brilliant fantastic terrific amazing ideal spot accurate precise those these item items homie pal hon charge put chief genie twiggy bhaiyya bhayya bruh straight dis
    once pronto approve approved confirmation acknowledged process submit finalizing on karwa karwao kardijiye kardena kijiye krdo kr krna krdijiye dedo bhijwa bhijwao
    manzoor ekdum zaroor zarur thaak chalega jaye jaaye kariye of course obviously indeed working decided going gonna quick""".split())
_WORDS_OF_THEIR_OWN = frozenset("placed places look looked goods read reads already grate roads ahed conform conforms finally lately booked books locks loan sent bend supper palace".split()) - {"look", "ahed"}
_NEAR_YES = [w for w in _YES_WORDS if len(w) >= 5]
_NOT_THESE = re.compile(r"\b(?:is (?:it|this|that) (?:ok\w*|fine|right|good|correct|ready)|(?:can|may|should|shall|will|do|am|are) (?:i|we)|i (?:order|place|send)|order (?:ready|hi|is|an|all|me|to|for(?! me\b))|(?:an|for|to|in) order|do order|send (?:me|the|my|all|that(?! (?:thru|through|over|please|now)))|confirm (?:me|my|all|if|for))\b")  # words of a yes, in another sentence
# Words of another sort, which in a yes change nothing: "that's the one", "do not stop".
_IDLE = re.compile(r"\b(?:exactly|just|precisely|is|that's|it's|all) what (?:i|we) (?:want(?:ed)?|need(?:ed)?|ordered|asked for|had in mind|was after|am after)\b|"
                   r"\b(?:with(?:out)? )?(?:no|any|zero) (?:more |other |further )?changes?(?: (?:needed|required|from me|at all))?\b|\bnothing (?:else|more)(?: (?:to (?:add|change)|needed|from me))?\b|"
                   r"\b(?:i'm|i am|we're|we are) (?:so |very |really |super |quite )?(?:hungry|starving|in a (?:rush|hurry))\b|\b(?:as it appears |as seen )?on (?:the )?screen\b|\bthis one\b|"
                   r"(?<=\bkaro )na\b|(?<=\bdo )na\b|(?<=\bkardo )na\b|(?<=\bbhejo )na\b|(?<=\blagao )na\b|(?<=\blagwao )na\b|(?<=\blagayein )na\b|"
                   r"\bbas (?=(?:yehi|yahi|ye|yeh|order|place|confirm|ab)\b)|\bmujhe (?=(?:bhi )?(?:yehi|yahi|ye|yeh)\b)|(?<=\bchahiye )(?:tha|thi)\b|\baise hi\b|\bsame (?=(?:hi |to )?(?:order|place kar\w*|chalega|as shown)\b)|(?<=\border )same(?= (?:place kar\w*|confirm\w*|please|ok)\b| ?[.,!]| ?$)|"
                   r"\bwith the cart\b|\bthe cart (?=(?:is|looks) (?:good|fine|right|correct|perfect|great)\b)|(?<=\bkar )(?:leti|leta|dete) (?=hoon\b)|(?<=\bplace )karte (?=hain?\b)|(?<=\border )karte (?=hain?\b)|\bno cap\b|\bas (?:described|listed|discussed|(?:you )?suggested|per (?:your|the) (?:suggestion|list|summary))\b|\badd (?=(?:this|the) order\b)|(?<=\bconfirm )karte (?=hain?\b)|\b(?:that'?s|this is|that is|it'?s) (?:exactly )?the one\b|\b(?:i(?:'?d| would)|and would) like (?:you )?to (?=confirm|place|go|proceed)|\bat once\b|\brukna mat\b|\bmat rukna\b|\baur (?=order (?:final|place|confirm)|(?:final|place|confirm))")
_SAYS_YES = re.compile(r"\b(?:yes|yeah|yep|yup|yea|yaa+|ya|ywa|yess+|haan|han|haa|hanji|ji|ok|okay|okey|sure|perfect|great|theek|thik|sahi|bilkul|pakka|done|go ahead|confirm\w*|proceed|place|lock|bet|right|correct|exactly|agree\w*)\b")
_DO_IT = re.compile(r"\b(?:place|plce|confirm\w*|go ahead|proceed|order|send|bhej\w*|kar do|kardo|kar dijiye|book|lock|finali[sz]e|laga do|mangwa\w*|dispatch|submit|good to go|do it|final kar)\b")


@functools.lru_cache(4096)
def _typo(word: str) -> bool:
    """"plce", "ahread": one letter off a word of a yes, and no word of its own. "Ordrr": the consonants of one of its main words."""
    bones = re.sub(r"(.)\1+", r"\1", word[0] + re.sub(r"[aeiou]", "", word[1:]))
    if word not in _WORDS_OF_THEIR_OWN and bones in ("ordr", "cnfrm", "prcd"):
        return True
    return not u.is_food_word(word) and word not in _WORDS_OF_THEIR_OWN and any(abs(len(w) - len(word)) <= 1 and SequenceMatcher(None, w, word).ratio() >= 0.85 for w in _NEAR_YES)


def sounds_like_yes(text: str, items: list[dict]) -> bool:
    """Very likely a yes, in words we do not know: worth showing the order again, never worth placing it, nor looking for a "bet lock fam"."""
    t = masked(text, items)
    what, sure = kind(t, items, False)
    return bool(items) and what == "yes" and sure >= 0.7 and bool(_SAYS_YES.search(t)) and not re.search(r"[@#\d₹]", t) and not _AN_EDIT.search(t) and not _other_food(t, items)


def agrees(text: str, items: list[dict]) -> bool:
    """"That sounds acceptable, so yes, please place this order now." It takes both: our model is sure that it is a yes to the order shown, and
    every word in it is one that a yes is made of. Either alone is not enough to spend somebody's money."""
    if not items or not 1 < len(text.split()) <= 16 or re.search(r"[?₹]", text):
        return False
    t = masked(text, items)
    t = re.sub(rf"(?<!@)\b({_N}) (?:{_PORTION} )?(?:of )?(?=@(\d+))", lambda m: "" if number_of(_same(m[1])) == items[int(m[2])]["quantity"] else m[0], t)  # "for three pav bhaji", and three it is
    if re.search(r"(?<!@)\b\d", t):
        return False
    if len(set(re.findall(r"@\d+", t))) == len(items):  # "place the order for the veg thali", which is all there is in the cart
        t = re.sub(r"(?:for |of |with )?(?:the |my |this |that |those )?@\d+(?: ?(?:and|aur|,|plus|&) *(?:the |my )?@\d+)*", " ", t)
    words = re.findall(r"[^\W\d_]+(?:'[a-z]+)?", _IDLE.sub(" ", t))  # "do not stop"
    if re.search(r"[@#]", t) or not all(w in _YES_WORDS or len(w) >= 4 and _typo(w) for w in words):
        return False
    t = _IDLE.sub(" ", t)
    if re.search(r"\b(?:to|in|on|with) (?:my|the)\b(?! (?:order|items|cart))", t):  # "send it to my place"
        return False
    if _NOT_THESE.search(t) or not _SAYS_YES.search(t) or not _DO_IT.search(t):
        return False
    what, sure = kind(t, items, False)
    return what == "yes" and sure >= SURE and not _other_food(t, items)


_SETTLED = re.compile(r"\b(?:instead|just|only|maybe|perhaps|go with|yehi|yahi|sirf|bas|yes|yeah|haan|theek|ok|okay|actually|rather|settle for|stick (?:with|to)|enough|will do|can do)\b")
_NOT_SETTLED = re.compile(r"\b(?:more|another|add\w*|extra|aur|plus|additional\w*|also|too|bhi|as well|double|twice|half|remov\w*|delet\w*|cancel\w*|drop|take|out|hata\w*|nikal\w*|no|not|don't|nahi|mat|without|less|fewer|kam|"
                          r"never ?mind|nevermind|keep|forget|skip|scrap|ditch|leave|rest|other|deliver\w*|time|long|estimate\w*|how|what|which|why|when|where|kitn\w*|kya|price|cost\w*|total|spic\w*|teekh\w*|mild|if|unless|or|ya|of (?:them|the|these|those)|last time|again|phir|later|tomorrow|each|every|everyone|under|below|within|max\w*|budget|rupees|rs)\b")


def _surely_set(t: str, items: list[dict]) -> bool:
    what, sure = kind(t, items, False)
    return what in ("set", "less") and sure >= 0.9 and len(items) == 1


def as_many(text: str, items: list[dict]) -> tuple[str, list[str]] | None:
    """"Maybe just 1 butter chicken?", "yes, let's go with three rasmalai", of a dish that is in the cart: so many, and not so many more."""
    t = masked(text, items)
    if re.fullmatch(r"(?:(?:yes|yeah|ok|okay|sure|please|haan|great|perfect)[ ,.!]*)*(?:add|put) (?:this|that|it|them|these) (?:to|in|into) (?:the|my) (?:cart|order|bag|basket)[ .!]*", t):
        return "what's my total?", []  # it is in there already
    pairs = re.findall(rf"(?<!@)\b({_N}) (?:{_PORTION} )?(?:of )?(?:the |my )?@(\d+)", t)
    if len(items) > 1 and len({k for _, k in pairs}) == len(items) == len(re.findall(r"@\d+", t)) and "#" not in t and all(number_of(_same(n)) == items[int(k)]["quantity"] for n, k in pairs) and not _NOT_SETTLED.search(
            re.sub(r"\b(?:and|aur|plus)\b|\bno cap\b", " ", t)) and not _other_food(t, items):
        return "what's my total?", []  # "confirm 1 salad and 2 bowls", which is what is there: no second helping
    if len({*re.findall(r"@\d+", t)}) != 1 or "#" in t or len(t.split()) > 18 or not (_SETTLED.search(t) or _surely_set(t, items)) or _NOT_SETTLED.search(t) or len(_numbers(re.sub(r"@\d+", "@", t))) != 1 or _other_food(t, items):
        return None
    if not (m := re.search(rf"(?<!@)\b({_N}) (?:{_PORTION} )?(?:of )?(?:the |my )?@(\d+)", t)):
        return None
    if len(items) > 1 and re.search(r"\b(?:just|only|sirf|bas|enough)\b", t):
        return None  # "only one vada", beside an upma: is it the upma that goes?
    line, n = items[int(m[2])], number_of(_same(m[1]))
    return ("what's my total?" if n == line["quantity"] else f"make the {base(line['name'])} {n} in total"), []


_JUST_ASKING = re.compile(r"\b(?:nahi order kar|order nahi kar)\w*\b.*\b(?:puch|pooch|poochh?)\w*\b|\b(?:just|only) (?:asking|wondering|checking|curious)\b.*\b(?:not order\w*|don't order)\b|\bnot ordering\b.*\b(?:just|only) (?:asking|wondering|checking|curious)\b")


_ASKS_WHAT_IT_COSTS = re.compile(r"\bwhat(?:'s| is| would be| will be) the (?:total |final |full )?(?:price|cost|amount)\b|\bhow much (?:is|are|for|does|would|will)\b")


def _by_a_shorter_name(t: str, items: list[dict]) -> str:
    """"Never mind the masala dosa", with a mysore masala dosa in the cart and no other: that is the one they mean."""
    def here(m: re.Match) -> str:
        words = {*m[1].split("_")}
        fits = [k for k, i in enumerate(items) if words < {*base(i["name"]).split()}]
        return f"@{fits[0]}" if len(fits) == 1 and f"@{fits[0]}" not in t else m[0]
    return re.sub(r"#(\S+)", here, t)


_NO_CHANGE = re.compile(r"\b(?:(?:samne wala|order mein|order me|cart mein|baaki) )?(?:kuch|kuchh)(?: bhi| aur)? (?:change|badal\w*|chhed\w*) (?:nahi|mat|na)\b(?: \w+)?|\b(?:don't|do not|without|no need to|not) chang\w* (?:anything|a thing|the order|it|my order)\b|\b(?:nothing|no) (?:else )?(?:to )?changes?\b")


def _numbered(t: str, items: list[dict]) -> int | None:
    """Of two dishes, the one with a new number right beside it: "1 aur @0 chahiye, lekin @1 wahi rahega", "@1 to 3, still have 1 @0"."""
    found = set()
    for m in re.finditer(rf"\b(?P<a>{_N}) (?P<more>(?:more|aur|extra|additional|another) )?(?:{_PORTION} )?(?:of )?(?:the |my |that )?@(?P<k>\d+)|@(?P<k2>\d+) (?:ko |to |total |ki )+(?P<b>{_N})\b(?! @)|\banother (?:{_PORTION} )?(?:of )?(?:the )?@(?P<k3>\d+)", t):
        k = int(m["k"] or m["k2"] or m["k3"])
        n = number_of(_same(m["a"] or m["b"])) if m["a"] or m["b"] else None
        if n is None or m["more"] or n != items[k]["quantity"]:
            found.add(k)
    return found.pop() if len(found) == 1 else None


def _target(t: str, what: str) -> tuple[int, bool] | None:
    """Of two dishes, the one it is about, and whether it goes (or is changed) rather than stays."""
    said: dict[int, set[bool]] = {}
    t = re.sub(r"\b(rehne|rahne|rakh|kar|de|hata|nikal|bhej|laga|daal|dal|bana|mila|jod) (?:do|dena|de)\b", r"\1", t)  # "do" is no two here
    if what == "goes" and (m := re.search(r"\b(?:everything|all|every (?:thing|dish|item)|the rest|sab|sab kuch|baaki sab)\b[^@]*\b(?:except|but|apart from|other than|besides|excluding|save for)\b[^@]*@(\d+)|@(\d+) (?:ke |ko )?(?:chhod\w*|chod\w*|alawa|siva\w*)\b", t)):
        return int(m[1] or m[2]), False  # "remove everything except 2 @1"
    if what == "goes" and len({*re.findall(r"@\d+", t)}) == 1:  # "keep the @1, forget the rest": what goes is not the dish they name
        t, others = re.subn(rf"\b{_GOES} (?:all )?(?:the |of the )*{_REST}\b|\b{_REST} (?:\w+ ){{0,2}}?{_GOES}(?: (?:do|de|dena|kar do|kardo))?\b", " ", t)
        if others:
            return int(re.search(r"@(\d+)", t)[1]), False
    t = re.sub(r"\bsame (?=order|cart|list|bill|one\b)", "", t)  # "add one more @0 to that same order": nothing stays the same there
    for part in re.split(r"[.,;!?]|\b(?:and|but|aur|par|lekin|while|toh)\b|(?=\b(?:just|only|sirf|bas|keep\w*|leav\w*)\b)", t):
        marks = {int(n) for n in re.findall(r"@(\d+)", part)}
        if len(marks) != 1:
            if len(marks) > 1:
                return None
            continue
        part = re.sub(r"@\d+", "@", part)
        moved = re.search(rf"\b{_GOES}\b", part) if what == "goes" else re.search(rf"\b(?:{_N}|more|another|extra|make|bump|add|increase|badha\w*|jod\w*|mila|daal|total)\b", part)
        kept = re.search(rf"\b{_KEPT}\b", part)
        if moved and kept and what == "changes" and re.search(r"\b(?:keep\w*|leav\w*|rehn\w*|same|untouched|unchanged|as (?:it|they|is)|wais[aei]|utn[aei])\b", part):
            moved = None  # "but keep the 2 chicken bowls as they are"
        if moved and kept and what == "goes":
            moved = None if re.search(r"\bnot? (?:remov|cancel|drop)|\bdon't\b|\bonly\b.*\bkeep", part) else moved
            kept = None if moved else kept
        if bool(moved) or bool(kept):
            said.setdefault(marks.pop(), set()).add(bool(moved))
    if any(len(v) > 1 for v in said.values()):
        return None
    goes, stays = [k for k, v in said.items() if v == {True}], [k for k, v in said.items() if v == {False}]
    if len(goes) == 1:
        return goes[0], True
    return (stays[0], False) if len(stays) == 1 and not goes else None


def read(text: str, items: list[dict], placed: bool = False) -> tuple[str, list[str]] | None:
    """The same wish in words the rules are sure about, and what was asked for that nobody here can do. None if it is not plain."""
    if not 1 < len(text.split()) <= 60 or not WEIGHTS.exists():
        return None
    t = masked(text, items)
    if len(items) == 1 and "#" not in t and re.search(r"\b(?:spicy|teekha|teekhi|hot) (?:hai|hota|hoti) (?:kya|ya (?:nahi|nhi|na))\b|\b(?:heat|spice|teekha\w*) (?:level|kitn[aei]) ?(?:bata\w*|kya|hai|please|\?|$)", t) and not re.search(r"\b(?:make|swap|badal|kam|less|add|remove|hata\w*|order kar)\b", _NO_CHANGE.sub(" ", t)):
        return "how spicy is it?", []  # "utna teekha hai ya nahi? order mein kuch change nahi karunga"
    if not items and _JUST_ASKING.search(t) and 1 <= len(named := [n.replace("_", " ") for n in dict.fromkeys(re.findall(r"#(\S+)", t))]) <= 2 and not re.search(r"\b(?:spic\w*|teekh\w*|time|long|der)\b", t):
        return f"which is cheaper, {named[0]} or {named[1]}?" if len(named) == 2 else f"how much is {named[0]}?", []
    if not items and _ASKS_WHAT_IT_COSTS.search(t) and len(named := {*re.findall(r"#(\S+)", t)}) == 1 and not re.search(r"\b(?:and|aur|also|order|add|get me|send|allerg\w*)\b", t):
        return f"how much is {[*named][0].replace('_', ' ')}?", []  # "what is the total price for the one veg thali", with nothing in the cart
    what, sure = kind(t, items, placed)
    if (short := _by_a_shorter_name(t, items)) != t and (k := kind(short, items, placed))[1] >= SURE and k[0] in ("only", "drop one", "drop", "less", "set one"):
        t, (what, sure) = short, k
    if sure < (ENOUGH if what not in _NEEDS else 0.5) or what in ("other", "yes", "stop", "cancel"):
        return None
    if what == "kitchen":  # less of it is no allergy to it
        t = re.sub(r"\b(?:less|kam|light on|easy on|low|thoda|thodi|halka|halki)(?: the)? (?:ghee|butter|cream|malai)\b|\b(?:ghee|butter|cream|malai) (?:\w+ )?(?:kam|thoda|less|low)\b", "less oil", t)
    if what in _NEEDS and not _NEEDS[what].search(t) or what in _BUT_NOT and _BUT_NOT[what].search(t):
        return None
    new = [n.replace("_", " ") for n in dict.fromkeys(re.findall(r"#(\S+)", t))]
    here = [int(n) for n in dict.fromkeys(re.findall(r"@(\d+)", t))]
    if what == "order":
        return loosely.order(text, sure=True) if not items else None
    if what == "diets":
        return _with_a_guest(t, new) if not items else None
    said = u.read(re.sub(r"[@#]\S+", " ", t))
    if said.allergens or said.maybe or said.unlabelled or said.max_total or said.max_eta or said.min_rating or said.restaurant or said.diet and what not in ("drop one", "only", "drop veg"):
        return None
    if what in ("price", "compare"):
        t = re.sub(r"\bcosts? (?:me )?less\b|\bless (?:costly|expensive|pricey)\b", "cheaper", t)
        if not new or re.search(r"\b(?:or|vs|versus|between|ya)\b", t):
            new = [n.replace("_", " ") for n in dict.fromkeys(re.findall(r"#(\S+)", loosely._short_names(t)))]
        new += [base(items[n]["name"]) for n in here]
        if len(new) == 2:
            return f"which is cheaper, {new[0]} or {new[1]}?", []
        return (f"how much is {new[0]}?", []) if len(new) == 1 and what == "price" else None
    if _other_food(t, items):
        return None
    if what == "spicy":
        t = _NO_CHANGE.sub(" ", t)
        if re.search(r"\b(?:make|less|kam|instead|swap|change|without|add|remove)\b", t):
            return None
        return ("how spicy is it?", []) if items and not new else (f"how spicy is {new[0]}?", []) if len(new) == 1 else None
    if what == "again":
        return ("order again", []) if not new and not here and not _numbers(t) else None
    if what in _ONE_WAY:
        return (_ONE_WAY[what], []) if not new and (items or what == "track") and (what != "cheaper" or len(items) == 1) else None
    if not items:
        return None
    if what in ("address", "kitchen"):
        return ("", ["address" if what == "address" else "as_listed"]) if not new else None
    if what in ("more", "more of one") and loosely._names_another(re.sub(r"#\S+", "@0", _DRESSING.sub("", t))):
        return None  # "add 2 pizzas": whatever that is, it is not two more of these
    if what in ("set", "less", "more") and len(items) == 1 and (m := [*re.finditer(r"\b(?:i mean|i meant|no wait|wait|sorry|oops|matlab)\b", t)]) and _numbers(t[:m[-1].start()]) and _numbers(t[m[-1].end():]):
        off = re.search(r"\b(?:remov\w*|tak(?:e|ing)|cut|drop|less|fewer|hata\w*|nikal\w*|kam)\b", t[:m[-1].start()])
        t = t[m[-1].end():]  # "change the 4 to 2, I mean make it one less": the last word counts
        what = "less" if re.search(r"\b(?:less|fewer|kam)\b", t) or off and not re.search(r"\b(?:make|total|keep|bana\w*)\b", t) else what
    t, before = _taken_back(t)
    if what in ("add", "swap") and not (what == "swap" and not new and len(items) == len(here) == 1):
        t = re.sub(rf",? (?:so )?(?:in )?total(?: of| is)?(?: (?:and |, )?{_N} [@#]\S+)+ ?$", "", t) if what == "add" else t  # "add 1 rice, total 3 idli 1 rice"
        here = [int(n) for n in dict.fromkeys(re.findall(r"@(\d+)", t))]
        ns = _numbers(re.sub(r"#\S+", "@", t))
        if len(new) != 1 or len(ns) > 1 or what == "swap" and len(items) > 1 and len(here) != 1:
            return None
        if what == "add":
            return (f"add {ns[0] if ns else 1} {new[0]}", []) if not here else None
        old = items[here[0] if here else 0]
        return (f"replace {base(old['name'])} with {new[0]}", []) if not ns or ns == [old["quantity"]] else None
    if new or len(items) > 2:
        return None
    if what in ("only", "drop one", "drop veg"):
        if len(items) != 2 or not (found := _target(t, "goes")):
            return None
        gone = items[found[0] if found[1] else 1 - found[0]]
        if found[1] and (part := re.search(rf"\b({_N}) (?:of (?:the |my )?)?@{found[0]}", t)) and number_of(_same(part[1])) != gone["quantity"]:
            return None  # "remove one chicken", with two of them there
        return f"remove the {base(gone['name'])}", []
    if what == "swap":  # "switch that back to 2 kathi rolls": the dish that is there, another number
        what = "set"
    if len(items) == 2:
        if what not in ("set one", "more of one", "set", "more"):
            return None
        beside = _numbered(t, items)
        if (found := (beside, True) if beside is not None else _target(t, "changes")) is None:
            return None
        k = found[0] if found[1] else 1 - found[0]
        t = re.sub(rf"\b({_N}) aur (?=@)", r"\1 more ", t)
        t = " ".join(p for p in re.split(r"[.,;!?]|\b(?:and|but|aur|par|lekin|while|still)\b|(?=\b(?:just|only|keep\w*|leav\w*)\b)", t) if f"@{1 - k}" not in p)
        what = {"set one": "set", "more of one": "more"}.get(what, what)
    else:
        k = 0
    line, ns = items[k], _numbers(re.sub(r"\bdo (?=(?:aur|or) (?:@|add|bhej|plate|chahiye|daal|de\b|laga))", "2 ", t))  # "do aur @0 add kar do": two more
    name, has = base(line["name"]), line["quantity"]
    if m := re.search(rf"(?<!@)\b({_N}) (?:{_PORTION} )?(?:se (?:badha\w* ke |kam kar ke )?|to |into )({_N})\b", t):
        before, ns = number_of(_same(m[1])), [number_of(_same(m[2]))]
    if len(ns) == 2 and has in ns and what in ("set", "set one", "less"):  # "3 in total, change the order of 2"
        ns = [x for x in ns if x != has]
    if len(ns) == 2 and what in ("less", "more") and (m := re.search(rf"\b({_N}) (?:{_PORTION} )?(?:less+|fewer|kam|more|aur|extra)\b|\badd ({_N})\b", t)):
        by = number_of(_same(m[1] or m[2]))  # "one less, so 3": the number beside "less" is the step, and the other one has to agree
        end = has - by if what == "less" else has + by
        return (f"make the {name} {end} in total", []) if end > 0 and sorted(ns) == sorted([by, end]) else None
    if before not in (None, has) or len(ns) > 1:
        return None
    n = ns[0] if ns else None
    if what == "drop":
        return (f"remove the {name}", []) if n in (None, has) else None
    by = re.search(rf"\b{_N} (?:{_PORTION} )?(?:less+|fewer|kam)\b|\b(?:by|remove|hata\w*|nikal\w*) {_N}\b|\b(?:drop|cut|reduce|take) (?:off |out |away )?{_N}\b", t)
    if what in ("set", "set one", "less") and n and n != has and not (what == "less" and by):
        return f"make the {name} {n} in total", []
    if what == "less":
        return (f"make the {name} {has - (n or 1)} in total", []) if has > (n or 1) else None
    if what == "more" and n and n > has and (re.search(r"\b(?:total|altogether)\b", t) or re.search(rf"\bmake (?:it|that|them|this) {_N}\b(?! more)", t) or not re.search(r"\b(?:more|another|extra|add\w*|aur|plus|additional|badha\w*)\b", t)):
        return f"make the {name} {n} in total", []  # "make it 6": the number is where it ends, not what is added
    if what == "more" and not (n and re.search(r"\b(?:total|altogether)\b", t)):
        return f"make the {name} {has + (n or 1)} in total", []
    return None


_DRESSING = re.compile(r"\b(?:wal[aei]|sweet|tasty|yummy|nice|big|whole|entire|lovely|particular|final|existing|current|previous|single)\b ?")


def _with_a_guest(t: str, new: list[str]) -> tuple[str, list[str]] | None:
    """"Chettinad Chicken plus veg, mate's pick": the dish they name for them, and something without meat for the other one."""
    if len(new) != 1 or whole.dish_kind(new[0]) not in ("nonveg", "egg") or set(_numbers(re.sub(r"#\S+", "@", t))) - {1, 2} or not re.search(r"\b(?:veg\w*|s?hakaa?haa?ri|meatless|meat[- ]free|jain)\b", t):
        return None
    t = re.sub(r"\bor (?:whatever|something|anything|so|such)\b", " ", t)
    if re.search(r"\b(?:allerg\w*|under|below|within|max|budget|rupees|rs|not veg|instead|or|jain)\b|₹|\d{3}", t):
        return None
    return f"one {new[0]} for me and something {'vegan' if 'vegan' in t else 'veg'} for my wife", []


def _other_food(t: str, items: list[dict]) -> bool:
    """A food we do not sell, or a word of a dish that is not in the cart."""
    ours = {w for i in items for w in base(i["name"]).split()}
    return any(w not in ours and u.stem(w) not in ours and w not in loosely._QUIET and (u.is_food_word(w) or u.is_food_word(u.stem(w)) or whole.sounds_like_food(w) or whole.sounds_like_food(u.stem(w))) for w in re.findall(r"[a-z]{3,}", re.sub(r"[@#]\S+", " ", t)))
