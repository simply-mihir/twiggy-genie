"""A second reading of an edit to the cart, for words nobody listed.

`whole.change` acts only when it knows every word. Most of what it gives up on is still plain: "drop it by one bestie", "I'll pass on
it, could you take it out". Here a message is read by its evidence: one dish it can be about, one thing to do to it, and at most one
number that is not taken back. Anything else in it (another dish, a price, an allergy, a question) and this steps aside.
Nothing is ever ordered from here: the cart is shown again and waits for its yes.
"""

import functools
import re
from dataclasses import replace
from difflib import SequenceMatcher, get_close_matches

from twiggy.genie import understand as u
from twiggy.genie import whole
from twiggy.genie.normalize import normalize
from twiggy.genie.whole import _PLACE, Change, _kinds, _name_words, base, mark, number_of

_N = r"(?:\d{1,2}|one|two|three|four|five|six|seven|eight|nine|ten|ek|do|teen|char|chaar|paanch|panch|che|chhe)"
_PORTION = r"(?:portions?|plates?|servings?|bowls?|packets?|pieces?)"
_TYPOS = [(re.compile(rf"\b(?:{rx})\b"), word) for rx, word in [
    (r"re?mu?o?ve?|remuve|remov|rmove|reomve|remvoe", "remove"), (r"ke+p|kep", "keep"), (r"lea?v(?:i?n?g|eing)|leavng", "leaving"), (r"frm|form(?= (?:my|the|cart))", "from"),
    (r"outta", "out of"), (r"act+u?a?l+y", "actually"), (r"mke", "make"), (r"les+", "less"), (r"inste?a?d", "instead"), (r"anyy+", "any"), (r"ch[an]*ge", "change"), (r"without (?=(?:it|that|this|them)\b)", "remove "), (r"nika+l\w*", "nikalo"), (r"mor", "more"), (r"totl|totle", "total"), (r"(?<=\w)in'?(?= it\b)", "ing"), (r"panch", "paanch"), (r"chh?e(?= portion| plate)", "6"),
]]

# What makes this somebody else's message to read.
_NOT_AN_EDIT = re.compile(r"[₹]|\b(?:if|or|unless|until|allerg\w*|spic\w*|teekh\w*|mild|under|below|budget|rupees|rs|cheap\w*|sast\w*|price|cost\w*|deliver\w*|address|office|coupon|code|refund|policy|fee|track|status|where|when|why|how|which|what|who"
                          r"|kitn\w*|kab|kahan|kyun|kaun\w*|kya|usual|yesterday|recommend|suggest|different|better (?:one|option|place|dish)|similar|something|anything|kuch|ya|don'?t (?:remove|cancel|drop|take|delete)|not (?:remove|cancel)|half|people|serves?|oil\w*|tel|namak|salt\w*|masala kam|ghee|butter kam|sugar|cheeni|crispy|gravy|sauce|smaller|larger|bigger|(?:mat|don'?t|not to) order|order (?:mat|nahi) kar\w*|do not order|(?:ye|yeh|isko) mat (?:kar\w*|lena))\b")
# Said to be polite, or to explain: none of it changes what is wanted.
_POLITE = re.compile(r"\bif (?:that|it|this)(?: is|'s)(?: not)? (?:(?:too|much|no|a|any|of|an) )*(?:al+ ?right|ok(?:ay)?|fine|possible|trouble|bother|issue|problem|inconvenience)\b(?: (?:for|with) you)?|\b(?:better|nice|great|good|best|lovely|wonderful|awesome|amazing|perfect|helpful|kind|appreciated?|appreciate it|love it|glad|happy|grateful) if\b|\bif (?=(?:you|we|i) (?:could|can|may|might|had|have|made|make|get|got|do|did|add|added|remove|removed|want\w*|need)\b)|\bkyu?n na\b"
                     r"|\bkuch (?:aur |bhi )?(?:change |badal\w* )?(?:nahi|mat)(?: (?:karna|badalna|chahiye|chahiye ab))?\b|\b(?:than|as) (?:that|now|before|what(?:'s| is) (?:there|in (?:the|my) cart)(?: now)?|there (?:is|are) now)\b|\bi(?:'m| am) craving something(?: else)?\b")
_ADDRESSED = re.compile(r"\b(?:can|could|would|will|may|might) (?:you|we|i|it)\b|\b(?:you|we|i) (?:can|could|may|might)\b|\bwould it be\b|\bmind\b|\bpossible\b|\bsakt[aei]\b")
_DROP = re.compile(r"\b(?:remove|removing|delete|drop|cancel|ditch|scrap|scratch|get rid of|hata\w*|nika+l\w*|take (?:[@\w' ]{1,30}? )?(?:out|off|away)|taken? out|toss|yeet|pass on|(?:don'?t|do not|no longer|won'?t|not) (?:actually |really )?(?:want|need|be needing|needing|feel\w*)"
                   r"|(?:nahi|mat) (?:chahiye|lena|chaiye|mangta)|deading)\b")
_NOT_WANTED = r"\b(?:don'?t|do not|no longer|won'?t) (?:actually |really )?(?:want|need|feel)|nahi (?:chahiye|lena)|not feel\w*|\bcame up\b"
_TAKE_OUT = re.compile(r"\b(?:remove|removing|delete|drop|cancel|ditch|scrap|get rid of|hata\w*|nika+l\w*|take (?:[@\w' ]{1,30}? )?(?:out|off|away)|taken? out|toss|pass on)\b")
_KEEP = r"(?:keep|keeping|leave|leaving|rakh\w*|rehne|stick with|stays?|hold on to)"
_STAYS = re.compile(rf"\b(?:{_KEEP}) (?:(?:just|only|the|my|it|bhi) )*(?:{_N} )?(@\d+)(?: (?:count|number|quantity|order|portions?|part))?(?: (?:just |exactly )?(?:(?:the )?same|as (?:it|they) (?:is|are|was)|as is|(?:how|the way) (?:it|they) (?:is|are|was)|unchanged|alone|untouched|at {_N}|where it is))?"
                    rf"|(@\d+)(?: (?:ko|count|quantity|order|can|should|must|to))*(?: (?:stays?|remains?|untouched|unchanged|is fine|can stay|should stay|(?:{_N} )?(?:utna|utni|utne|waisa|waise|waisi|vaisa|vaise|wahi|wohi|same|jaisa hai|hi)))(?: (?:hi|as (?:it )?is|as they are|same|the same|rah\w*|rehne|rakh\w*|do|dena|de|dijiye|unchanged|hai|{_N}))*")
_ONLY = re.compile(rf"\b(?:only|just|sirf|bas|keep only|nothing but) (?:(?:keep|want|need|have|go with|going with|stick with|sticking with|the|my|get|take|order) )*(?:{_N} )?(@\d+)|(@\d+) (?:only|hi) (?:chahiye|rakh\w*|please|now)")
_MORE = re.compile(r"\b(?:more|another|additional|extra|aur|add\w*|jod\w*|mila\w*|badha\w*|zyada|increase|plus)\b")
_LESS = re.compile(rf"\b(?:less|fewer|kam)\b|\b(?:by) {_N}\b")
_TOTAL = re.compile(r"\b(?:total|altogether|overall|kul|make|making|made|just|only|sirf|bas|change|set|update|need|want|meant|wanted|ho ja\w*|kar|chahiye|get|have|ho)\b")
_PLACED = re.compile(r"\b(?:proceed(?: to)?|go ahead(?: and)?|kindly|and|aur|then|just) (?=PLACE)|\border (?:ko )?(?:kar|laga|confirm|place|book|done)\w*(?: (?:do|de|dena|dijiye|kar\w*))*\b|\b(?:place|confirm)\w*(?: (?:the|my|this|full|whole|entire|complete|order|it|already|now))+\b")


_POINTING = set("it that this them those these one ones order cart basket everything all whole whole thing the my from out off away in of and aur please pls yaar bhai now abhi ab too also again saath isme usme isko usko ise use ye yeh wo woh wahi yahi "
                "total more less extra another same just only instead for to by with on kar do de dena dijiye karo sab ko se ka ki ke hi bhi na ji nahi portion portions plate plates karke anymore any thing things item items dish dishes completely entirely remaining meal dinner lunch other kiya jaye".split()) | whole._FRIENDLY


_NO_OBJECT = frozenset("""while whilst for in on at from by of with without the please pls thanks thank ok okay and but so now only just than that this it its is are was were be been being will would
    should could can may might my your our their me us you we they there here also too well very really not no yes order cart dish item items time today tonight instead plus bhai yaar bro karo kar de dena dijiye chahiye
    overall max maximum hai hain ho hona hone aur bas ab abhi ji sir madam mein ko se par pe hi toh to na nahi leave leaving keep keeping keeps rest everything else same if when once after before though however since thx""".split())


def _names_another(t: str) -> bool:
    """"Remove the lassi", "3 lassi": what they speak of is no dish of theirs, though we do not know the word either."""
    after = re.findall(r"\b(?:remove|delete|drop|cancel|ditch|scrap|get rid of|toss|add) (?:(?:the|my|that|this|a|an|some|just|only|all|any|\d+) )*([a-z]{3,})\b", t) + re.findall(rf"(?<!@)\b(?!do\b)(?:{_N} )?(?:another|less|more|extra|fewer) ([a-z]{{3,}})\b", t) + re.findall(rf"(?<!@)\b(?!do\b){_N} ([a-z]{{3,}})\b", t)
    before = re.findall(r"\b([a-z]{3,}) (?:ko )?(?:hata\w*|nikal\w*|nahi chahiye)\b", t)
    return any(w not in _POINTING and w not in _NO_OBJECT and not get_close_matches(w, ("portions", "total", "plates", "anymore"), 1, 0.75) and not re.fullmatch(rf"{_PORTION}|{_N}|don't|because|as|since|actually|wait|sorry|making|which|kam|zyada|fewer|additional|badha\w*|jod\w*|mila\w*|quantity|number|count|together|altogether|then", w) for w in after + before)


def _taken_back(t: str) -> tuple[str, int | None]:
    """"5 in total, not 4", "ek ke bajaye teen", "2 se badal ke": the number that no longer holds, and the message without it."""
    for rx in (rf"\b(?:instead of|rather than|not|nahi|and not|se zyada nahi)(?: (?:the|just|only|my|sirf|bas))* ({_N})\b(?: {_PORTION})?(?! ?(?:more|less|aur))", rf"(?<!kar )(?<!de )(?<!daal )(?<!nikalo )(?<!hata )\b({_N})(?: {_PORTION})? (?:nahi(?! (?:chahiye|lena|mangta))|ki jagah|ke badle|ke bajaye|ke bajay|se badal\w*(?: ke| kar)?)\b",
               rf"\bfrom ({_N})\b(?= to)"):
        if m := re.search(rx, t):
            return f"{t[:m.start()]} {t[m.end():]}", number_of(_same(m[1]))
    return t, None


def _same(n: str) -> str:
    return {"panch": "paanch", "che": "6", "chhe": "6"}.get(n, n)


def _numbers(t: str) -> list[int]:
    """The amounts in it. "One", "ek" and "do" are words as well, and only an amount beside something that is counted."""
    found: list[int] = []
    for m in re.finditer(rf"(?<![\w@#.])({_N})(?![\w.]*\d)\b", t):
        after, before = t[m.end():].strip(), t[:m.start()].strip()
        if m[1] == "do" and not (re.search(r"@\d+$", before) and after.startswith("kar")) and re.search(r"(?:kar|kardo|daal|dal|de|hata|nikal\w*|rakh|laga|bhej|jod|mila|rehne|bana|badha|mangwa|@\d+|just|let's|can|could|we|you|i|to)$", before):
            continue  # "kar do": do it, not two
        if m[1] in ("one", "ek", "do") and not (re.match(rf"(?:{_PORTION}|more|less|fewer|kam|zyada|aur|extra|additional|@|total|in total|kar\b|hi\b|(?:add|kam|jod)\w*)", after) or re.search(r"(?:by|just|only|another|aur|total|remove|minus)$" if m[1] != "do" else r"(?:by|aur|total|sirf|bas)$", before)):
            continue
        found += [n] if (n := number_of(_same(m[1]))) not in found else []
    return found


def _marked(text: str, items: list[dict]) -> str:
    t = normalize(text)
    for rx, word in _TYPOS:
        t = rx.sub(word, t)
    return re.sub(r"\s+", " ", re.sub(r"\b(?:the|my|that|this|those|these|please|pls|kindly) (?=@)", "", _kinds(mark(t, items), items)))


@functools.cache
def _names() -> tuple[tuple[str, ...], ...]:
    return tuple({tuple(n.lower().split()) for n in whole.dish_names() if len(n.split()) > 1})


@functools.lru_cache(2048)
def _dish_word(word: str, before: str, after: str) -> str:
    """"Bhl" before "puri" is bhel. The rest of the name has to be there, and the word must be no other word we know."""
    if len(word) < 3 or u.is_food_word(word) or u.stem(word) in _name_words() or word in _ORDINARY:
        return word
    near = {n[k] for n in _names() for k in range(len(n)) if (k and n[k - 1] == before) or (k + 1 < len(n) and n[k + 1] == after)}
    bare = lambda w: re.sub(r"[aeiouy]", "", w)  # noqa: E731  "bhutare": the same consonants
    close = [w for w in near if w[0] == word[0] and (len(word) > (2 if len(w) < 5 and len(word) <= len(w) and w != "fry" else 4) and bare(w) == bare(word) or {*w} == {*word} or SequenceMatcher(None, w, word).ratio() >= (0.75 if len(word) > 3 else 0.84))]
    return close[0] if len(close) == 1 else word


_ORDINARY = frozenset("make more making price plate please pack packet many much cheap chill check cost some send medium less large like rate rice free fresh first from back but place put for pe par pls "
                      "does des pour pure four far fair fire fir veggie "
                      "bhi bhai bada badi kar karo dal dalo mast most must very vary".split())


# "1 Prawn... arrey nahi nahi, 1 Veg Thali": what they broke off is not wanted, where a number and a dish come after it.
_HALF_SAID = re.compile(rf"(?i)\b(?:{_N}|a|an) (?P<w>[a-z]+) ?(?:\.{{2,}}|…|—|–|--) *(?:(?:arre?y?|oh|no|nahi|nah|wait|sorry|actually|i mean|matlab|nope|um+|uh+|yaar|ruko)[ ,.]+)+(?=(?:{_N}|a|an) [a-z])")
_FELL_THROUGH = re.compile(r"(?i)\b(?:my |the |our |a )?(?:guests?|friends?|plans?|meeting|party|date|dinner plans?|trip|match|class|flight|train|maid|cook) (?:(?:just|has|have|had|got|was|were|is|are|all|suddenly) )*cancel+ed\b(?: on (?:me|us))?(?: (?:so|and))?")


def spelled(text: str) -> str:
    """Dish names as the menu writes them: "bhl puri", "Vda Pav", "Chilli Pan... Paneer"."""
    text = re.sub(r"(?i)\b(\w{2,})(?:\.{2,}|…|-+) *(?=\1\w)", "", text)
    text = re.sub(r"(?i)\bv[aeg]*g[aeit]*t[aei]*r[aei]+[aon]+\b", "vegetarian", re.sub(r"(?i)\bkeep (?:it|things) (?:chill|easy|simple|cool)\b", " ", text))
    # Slang, and places nobody orders from: "that would be fire", "working from home so I could...", "keep it away from me fr".
    text = re.sub(r"(?i)\b(?:that(?:'s|’s| is| would be|'d be|’d be)|it'?s|this is) (?:so |pure |straight )?(?:fire|lit|dope|sick)\b|\b(?<=work )from home\b|\b(?<=working )from home\b|\bfrom (?:my |the |all this |all the |a |this )?(?:long |hard |busy |hectic |tiring |crazy )*(?:work|office|college|school|gym|class|classes|day|meetings?|travel\w*|shift|commute|yesterday|morning)\b(?: today| tonight| now)?|(?<=\baway )from (?:me|my (?:food|plate|order))\b", " ", text)
    text = _HALF_SAID.sub(lambda m: "" if u.is_food_word(m["w"].lower()) or u.stem(m["w"].lower()) in _name_words() else m[0], text)
    text = _FELL_THROUGH.sub(lambda m: " " if len(text[m.end():].split()) > 2 else m[0], text)
    text = re.sub(r"(?i)\bb(?:ir+|ri|r)(?:y|i|iy|ia|iya|yi)?[ao]*n+[iy]+\b", "biryani", text)
    text = re.sub(r"(?i)\b[qc]uatro\b", "4", re.sub(r"(?i)\bno(?=spic[ye]\b)", "no ", re.sub(r"(?i)\bcut (?=(?:one|1|ek|two|2|do)(?: (?:of (?:it|them|those|these)|please|plate|portion))?[ .!]*$)", "remove ", text)))
    text = re.sub(r"(?i)\b(?:a (?:bit|little) |so |very |really |extra |more )*(?:extra|more) (?=hungry|hunger|bhook\w*|bhukh\w*)", "", text)
    text = re.sub(r"(?i),? *\bek (?:saath|sath|saat) (?:mein |me )?(?:do|dena|de do|bhejo|bhej do)(?=[ .!]*$)", "", text)  # "together", with no number in it
    text = re.sub(r"(?i)\bdo do\b(?=[ ,.!]|$)", "2 do", text) if not re.search(r"\d ?\w* ?do do\b", text) else text
    parts = re.split(r"([A-Za-z]+)", text)
    for k in range(1, len(parts), 2):
        before = parts[k - 2].lower() if k > 1 and parts[k - 1] == " " else ""
        after = parts[k + 2].lower() if k + 2 < len(parts) and parts[k + 1] == " " else ""
        if (right := _dish_word(parts[k].lower(), before, after)) != parts[k].lower():
            parts[k] = right
        elif after and (both := _two_words(parts[k].lower(), after)):  # "Buter Chicen"
            parts[k], parts[k + 2] = both
    return "".join(parts)


@functools.lru_cache(2048)
def _two_words(a: str, b: str) -> tuple[str, str] | None:
    if min(len(a), len(b)) < 4 or {a, b} & _ORDINARY or any(u.is_food_word(w) or u.stem(w) in _name_words() for w in (a, b)):
        return None
    near = {n[k:k + 2] for n in _names() for k in range(len(n) - 1)}
    close = [p for p in near if (p[0][0], p[1][0]) == (a[0], b[0]) and min(SequenceMatcher(None, *x).ratio() for x in zip(p, (a, b), strict=True)) >= 0.75]
    return close[0] if len(close) == 1 else None


def nothing_left(rest: str, items: list[dict]) -> bool:
    """What remains of "send that fried rice to my office instead, everything else stays the same" once the address is answered: is it still a wish?"""
    t = _marked(rest, items)
    return not ("#" in t or "?" in _NOTHING_ELSE.sub(" ", t).rstrip(" ?") or u.is_yes(rest) or whole.change(rest, items) or change(rest, items) or question(rest) or asks_time(rest)
                or any(u.is_food_word(w) for w in re.findall(r"[a-z]+", re.sub(r"[@#]\S+", " ", t))) or u.read(rest).has_limits or re.search(
                    r"\b(?:cancel|stop|remove|add|more|less|cheap\w*|faster|spic\w*|mild|why|how|when|which|coupon|refund|track|status)\b", t))


def of_that_kind(text: str, items: list[dict]) -> bool:
    """"Remove the vegetarian dish", with one such dish in the cart."""
    t = mark(normalize(text), items)
    return "@" not in t and bool(_TAKE_OUT.search(t)) and "@" in _kinds(t, items) and bool(re.search(r"\bveg\w* (?:one|dish|item|thing|wal[aei]|option)\b", t)) and change(text, items) is not None


_VEG_ONE = rf"\b(?P<veg>{_N}|other|d(?:u|oo)sr[aie])(?: (?!{_N}\b)\w+){{0,4}}? (?:veg|vegetarian|shakahari)\b(?! \w*(?:biryani|thali|dum))"
_MEAT_ONE = rf"\b(?P<meat>{_N}|others?|d(?:u|oo)sr[aie])(?: (?!{_N}\b)\w+){{0,4}}? (?:non-?veg\w*|meat|chicken|mutton)\b"


def halves(text: str) -> tuple[int, int] | None:
    """"Two plates veg and two plates meat", "one of us only eats veg while the other wants meat": how many of each."""
    t = re.sub(r"\bvegetable (?=biryanis?|ones?|plates?|portions?|wal)", "veg ", re.sub(r"\bnon[ -]?veg\w*", "nonveg", normalize(text)))
    if m := re.search(rf"\b({_N}|a|an) (?P<x>veg|nonveg|meat) (?:biryani|thali)s?(?: {_PORTION})? (?:and|aur|&|plus) ({_N}|a|an) (?P<y>veg|nonveg|meat)\b", t):  # "a veg biryani plate and two meat biryani plates"
        a, b = (1 if x in ("a", "an") else number_of(_same(x)) for x in (m[1], m[3]))
        if (m["x"] == "veg") != (m["y"] == "veg") and "#" not in mark(re.sub(r"\bveg biryani\b", " ", t), []):
            return (a, b) if m["x"] == "veg" else (b, a)
    if (m := re.search(rf"\b({_N}) (?:veg )?(?:biryani|thali)s?(?: {_PORTION})?[ ,:(-]+({_N}) veg\w*(?:,| and| aur)* ({_N}) (?:nonveg|meat|chicken|mutton)\b", t)) and "#" not in mark(re.sub(r"\bveg biryani\b", " ", t), []):
        a, b, all_ = (number_of(_same(x)) for x in (m[2], m[3], m[1]))
        return (a, b) if a + b == all_ else None  # "5 veg biryani plates (2 veg, 3 meat)"
    if (m := re.search(rf"\bfor ({_N}) (?:people|persons?|of us|log)\b.*\bthe (?:person|one|guy|girl|friend) who(?:'s| is) (?:a )?(?:pure )?veg\w*\b", t)) and "#" not in mark(t, []) and 1 < number_of(_same(m[1])) <= 12:
        return 1, number_of(_same(m[1])) - 1  # "for three, and let the person who's vegetarian have their own"
    if (v := re.findall(rf"\bveg(?:etarian)? for ({_N})\b", t)) and (o := re.findall(rf"\b(?:nonveg|meat|chicken|mutton) for ({_N})\b", t)) and len(v) == len(o) == 1 and "#" not in mark(t, []):
        return number_of(_same(v[0])), number_of(_same(o[0]))  # "biryani, 4 plates, veg for 2, meat for 2"
    if re.search(rf"\bfor (?:two|2)\b.*\bone (?:{_PORTION} )?for (?:someone|somebody|a person|a friend|one) (?:who|that) (?:\w+ ){{0,3}}?(?:veg|vegetarian|nonveg|meat)\b.*\b(?:another|other|one)\b.*\b(?:veg|vegetarian|nonveg|meat)\b", t) and len(re.findall(r"\b(?:nonveg|meat)\b", t)) == 1 and "#" not in mark(t, []):
        return 1, 1  # "for two, with one plate for someone who only eats vegetarian and another for someone who eats meat"
    veg, meat = (re.findall(rx, t) for rx in (_VEG_ONE, _MEAT_ONE))
    if (m := re.search(rf"\b({_N}) (?:{_PORTION} )?(?:of )?(?:biryani|thali|roll|curry)s?\b", t)) and number_of(_same(m[1])) == 2 and len(re.findall(rf"\b{_N}\b", t)) == 1 and re.search(
            r"(?:^|[,:;(-] ?|\b(?:in|both) )(?:(?:pure )?veg(?:etarian)? (?:and|aur|&) (?:nonveg|meat)|(?:nonveg|meat) (?:and|aur|&) (?:pure )?veg(?:etarian)?)(?: (?:both|please|dono))?[ .!)]*$", t):
        return 1, 1  # "need two biryanis, veg and meat"
    # "Paanch plate biryani, jisme do plate veg aur baaki teen non-veg": the first number is all of them, if the two add up to it.
    if m := re.search(rf"\b({_N}) (?:{_PORTION} )?(?:of )?(?:biryani|thali|roll|curry)s?\b.*?\b({_N}) (?:{_PORTION} )?(?:\w+ )?veg\b.*?\b({_N}) (?:{_PORTION} )?(?:\w+ )?(?:nonveg|chicken|mutton|meat)\b", t):
        whole_, veg_, meat_ = (number_of(_same(x)) for x in m.groups())
        if "#" not in mark(t, []):
            return (veg_, meat_) if whole_ == (veg_ or 0) + (meat_ or 0) else None
    if any(u.is_food_word(w) for w in re.findall(r"\b(?:veg|vegetarian|chicken|mutton) (\w+)", t)) or len(veg) != 1 or len(meat) != 1 or "#" in mark(t, []) or re.search(r"\b(?:not|no|nahi|or|ya|instead)\b", t):
        return None
    n = [1 if re.match("other|du|doo", x) else number_of(x) for x in (veg[0], meat[0])]
    return (n[0], n[1]) if all(n) and sum(n) <= 12 else None


_DEAR = re.compile(r"\b(?:cheaper|sast[aie]|less expensive|less pricey|more affordable|lower price\w*|budget option|kam (?:daam|price|paise|mehe?nga)\w*)\b")


def cheaper(text: str, items: list[dict]) -> bool:
    """"I'm afraid 2 fish fry is too expensive; could you suggest something cheaper instead?": of the one dish there is, and nothing else is said."""
    t = re.sub(rf"\b(?:{_N} )?@0|\b(?:more|zyada) than (?=i|we|my)|\bis (?:there|this|that)\b", " ", _marked(text, items))
    return len(items) == 1 and bool(_DEAR.search(t)) and len(t.split()) <= 35 and not re.search(
        r"[#@\d]|\b(?:which|or|not|no|nahi|if|under|below|than|faster|quicker|spicy|mild|veg|without|half|what|place|restaurant|elsewhere|allerg\w*|else|add|also|cancel|remove|is it|how)\b", t) and not any(
        u.is_food_word(w) for w in re.findall(r"[a-z]+", t))


def _swap(t: str, items: list[dict]) -> Change | None:
    """One dish of the cart, one that is not in it, and a word that sets the second in the first one's place."""
    t = re.sub(r"\b(?:keep|leave) (?:the )?(?:rest|everything(?: else)?|others?)(?: the)?(?: (?:same|as (?:it )?is|as they are))?\b", " ", t) if len(items) == 1 else t
    placed = re.search(r"\b(?:uski|iski|us ki|is ki) jagah\b|\binstead\b", t)
    new, old = set(re.findall(r"#(\S+)", t)), set(re.findall(r"@(\d+)", t))
    if len(new) != 1 or len(old) > 1 or not old and len(items) > 1 or re.search(r"\b(?:also|bhi|along with|too|keep|leave|as well|more|another)\b" + ("" if placed else r"|\badd\b"), t):
        return None
    if not (re.search(r"\b(?:instead|rather than|in place of|ki jagah|ke badle|ke bajaye|ke bajay|swap\w*|replac\w*)\b|\b(?:switch|change|cancel karke)\b.*#", t) or old and re.search(r"@\d+[ ,]*(?:ko )?(?:nahi|rehne d\w+|cancel\w*|hata\w*|nika+l\w*)\b.*#|\b(?:no|not|cancel|scrap|forget) @\d+.*#|#.*\b(?:no|not|cancel|scrap) @\d+", t)):
        return None
    if re.search(r"#\S+[ ,]*(?:instead of|rather than|ki jagah|ke badle|ke bajaye|in place of) (?!.*@)", t) and old:
        return None
    line = items[int(old.pop()) if old else 0]
    if any(n != line["quantity"] for n in _numbers(re.sub(r"[@#]\S+", "@", t))):
        return None
    return Change(text=f"replace {base(line['name'])} with {new.pop().replace('_', ' ')}")


def _add(t: str) -> Change | None:
    """"I'd also like to add two medu vada to that order"."""
    new = re.findall(r"#(\S+)", t)
    if len(set(new)) != 1 or "@" in t or not re.search(r"\b(?:add\w*|also|include|throw in|bhi|mila\w*|jod\w*|along with|as well|too|plus)\b", t) or _TAKE_OUT.search(t) or re.search(r"\b(?:instead|rather|replace|swap|change|not|nahi|no|don't|make|set|total|keep|leave|only|less)\b", t):
        return None
    n = _numbers(re.sub(r"#\S+", "@", t))
    return Change(text=f"add {n[0] if n else 1} {new[0].replace('_', ' ')}") if len(n) < 2 else None


def change(text: str, items: list[dict]) -> Change | None:
    """What a message does to a cart, by its evidence."""
    if not items or len(text.split()) > 40:
        return None
    t = _POLITE.sub(" ", _marked(text, items))
    if _NOT_AN_EDIT.search(re.sub(r"\b(?:(?:how|the way|what) (?:it|they) (?:is|are|was)|you know what|what i (?:\w+ )?(?:want|need|have|got)|something (?:just )?came up)\b", " ", t)) or "?" in t and not _ADDRESSED.search(t):
        return None
    if "#" in t:
        return _swap(t, items) or _add(t)
    said = u.read(re.sub(r"@\d+", " ", t))
    if said.allergens or said.maybe or said.diet or replace(said, without=[]).has_limits or said.uncheckable or any(u.is_food_word(w) for w in [*said.words, *said.without]):
        return None
    if re.search(r"(?<!hi )(?<!hey )(?<!hello )\bagain\b", t) and not _MORE.search(t) and not _LESS.search(t) and not _numbers(t) or _names_another(t):
        return None
    now = {i["dish_id"]: i["quantity"] for i in items}
    t, place = _PLACED.subn(" ", _PLACE.sub(" PLACE ", t)) if not re.search(r"\bcancel\b", t) else (t, 0)
    t, before = _taken_back(t.replace("PLACE", " "))
    kept = {(m[1] or m[2])[1:] for m in _STAYS.finditer(t)} if len(items) > 1 else set()
    rest = _STAYS.sub(" | ", t) if kept else t
    here = set(re.findall(r"@(\d+)", rest)) - (kept if re.search(r"\bno |wait|sorry", t) else set())
    if re.search(r"\bcancel\b", rest) and not here and not _TAKE_OUT.search(rest.replace("cancel", " ")) and not re.search(r"\bcart\b|" + _NOT_WANTED, rest):
        return None  # "cancel": no to the order we showed, which code answers elsewhere
    only = {(m[1] or m[2])[1:] for m in _ONLY.finditer(t)} if len(items) > 1 else set()
    if only and _TAKE_OUT.search(t) and set(re.findall(r"@(\d+)", t)) == only and not re.search(r"\b(?:rest|others?|else|baaki|sab|keep\w*|leav\w*|rakh\w*)\b", t):
        only = set()  # "remove just the veg one"
    if len(only) == 1 and (not here - only or here - only and _TAKE_OUT.search(rest)) and not _MORE.search(t) and not _LESS.search(t):
        line = items[int([*only][0])]
        if all(n == line["quantity"] for n in _numbers(t)):
            return Change(counts={k: n if k == line["dish_id"] else 0 for k, n in now.items()})
        return None
    if kept & here or len(here) > 1:
        return None
    whole_cart = re.search(r"\b(?:order|cart|everything|all of it|sab|whole thing|it all)\b", t)
    if not here and len(items) - len(kept) == 1:
        here = {str(n) for n in range(len(items)) if str(n) not in kept}
    if not here:
        if whole_cart and _TAKE_OUT.search(rest) and re.search(r"\bcancel\b.*\border\b|\beverything|all of it|whole thing|it all", t) and not kept and not _numbers(rest) and not _MORE.search(rest):
            return Change(counts=dict.fromkeys(now, 0))
        return None
    line = items[int(here.pop())]
    k, has, ns = line["dish_id"], line["quantity"], _numbers(rest)
    more, less, drop = _MORE.search(rest), _LESS.search(rest), _DROP.search(rest)
    if (m := re.search(rf"\b(?:change|make|from|take|bump|switch|update|raise|cut|reduce|increase) (?:it |that |this |the |those |quantity )*(?:from )?({_N}) (?:@\d+ )?(?:to|into|se) (?:(?:be|a|total|of) )*({_N})\b(?! (?:more|less|fewer))", rest)) and len(ns) == 2:
        return Change(counts=now | {k: number_of(_same(m[2]))}) if number_of(_same(m[1])) == has else None
    if before is not None and before != has:
        return None
    if len(ns) == 1 and re.search(rf"\b(?:to|up to|se) {_N}\b", rest) and re.search(r"\b(?:increase|raise|bump|up|reduce|cut|lower|bring|decrease|change|down|quantity)\b", rest) and not re.search(r"\b(?:another|extra|additional|add)\b", rest):
        return Change(counts=now | {k: ns[0]})  # "increase the quantity to 2"
    if len(ns) == 1 and re.search(rf"\bbadha\w* (?:kar|ke) {_N}\b", rest):
        return Change(counts=now | {k: ns[0]})
    if more and drop and re.search(r"\b(?:any ?more|no more)\b", rest) and not re.search(r"\badd|another|extra", rest):
        more = None
    if len(ns) == 2 and (more or less):  # "another one, so two in total": if that adds up
        by = re.search(rf"\b({_N}) (?:less|fewer|kam|more|aur|additional|extra|zyada)\b|\b(?:by|another|aur) ({_N})\b", rest)
        by = number_of(_same(by[1] or by[2])) if by else None
        ends = {b for a, b in (ns, ns[::-1]) if has + (a if more else -a) == b and by in (None, a)}  # "just three, one less"
        return Change(counts=now | {k: ends.pop()}) if len(ends) == 1 else None
    if len(ns) == 1 and more and not less and re.search(r"\b(?:total|altogether)\b", rest) and re.search(r"\banother\b", rest):
        return Change(counts=now | {k: ns[0]}) if has + 1 == ns[0] else None
    if len(ns) > 1:
        return None
    n = ns[0] if ns else None
    if less and not more:
        to = has - (n or 1)
        return Change(counts=now | {k: to}) if to >= 0 else None
    if drop and not more and _TAKE_OUT.search(rest):
        if n is not None and n < has:
            return Change(counts=now | {k: has - n})
        return Change(counts=now | {k: 0}) if n in (None, has) else None
    if drop:
        return None
    if more and before is None and (not re.search(r"\b(?:total|altogether)\b", rest) or n and n <= has and re.search(r"\bmore\b", rest)):  # "1 more to the total"
        return Change(counts=now | {k: has + (n or 1)}) if n or re.search(r"\b(?:another|more|extra|additional)\b", rest) else None
    if n and n != has and (before is not None or _TOTAL.search(rest)):
        return Change(counts=now | {k: n})
    return None


def agrees_to(text: str, items: list[dict]) -> bool:
    """"Yes, go on and place this order of six egg fried rice": a yes that says the order over, just as it was shown. One number off, and it is none."""
    t = _marked(text, items)
    if not items or "#" in t or "?" in t or set(re.findall(r"@(\d+)", t)) != {str(k) for k in range(len(items))} or not re.search(r"\b(?:place|confirm|go ahead|order kar|proceed)\b", t):
        return False
    said = re.compile(rf"(?:\b(?:of|for|with|ka|ki|ke|yani|matlab) )?(?:the )?\b({_N}) (?:{_PORTION} (?:of )?)?@(\d+)")
    if any(number_of(_same(m[1])) != items[int(m[2])]["quantity"] for m in said.finditer(t)) or "@" in (rest := said.sub(" ", t)):
        return False
    return u.is_yes(re.sub(r"\s+(?:and|aur)\s*(?=$|[.,!])", " ", rest).strip(" ,.-")) and bool(re.search(r"\b(?:yes|yeah|yep|yup|haan|ok|okay|sure|theek|thik|correct|perfect|right)\b", rest))


# --- a first order ----------------------------------------------------------------------------------------------------

# Asked, compared, or about somebody else's plate: not for a reading that only counts dishes.
_NOT_AN_ORDER = re.compile(r"\b(?:how much|how many|how long|how spicy|price\w*|cost\w*|cst\w*|rate|rated|rating|kitn\w*|which|what(?:'s)?|cheap\w*|sast\w*|expensive|mehe?ng\w*|compare|or|instead|rather|except|besides|unless|if (?:they|there|not|you (?:have|don't))|else|same|again|usual|repeat|last"
                           r"|yesterday|dobara|phir se|wahi|people|persons?|log|logon|each|friend\w*|flat ?mate\w*|room ?mate\w*|wife|husband|mom|mum\w*|mamm\w*|mother|dad|papa|father|brother|sister|bhai ke|kids?|bach+\w*|guest\w*|colleague\w*|cousin\w*|girlfriend|boyfriend|partner|veg|vegetarian\w*|vegan|jain|halal"
                           r"|fast(?:er|est)|quick(?:er|est)|best|top|popular|something|anything|kuch bhi|cancel\w*|track\w*|refund|from|address|to (?:my |the |our )?office|smaller?|larger?|regular|combo|half|ingredients?|calories|protein|diabet\w*|pregnan\w*|healthy|better|suggest|recommend|between|milega|milegi|available|kab|where|when|why|open|clos\w*|band|kahan|do you|are you|have you)\b")
_STILL_NOT = re.compile(r"\b(?:kab|khul[aei]|closes?|closing|(?<!rubber )band ho\w*|every ?day|daily|roz|every (?:week|morning|evening|night)|of (?:them|these|those|which)|\d (?:without|with|less|not|extra)|(?:one|ek|two|do) (?:without|mild|spicy|less)|(?:to|for) (?:my |a |our )?(?:mom|mum|mother|dad|father|parents|friend|sister|brother|aunt|uncle|cousin|wife|husband)\w* (?:in|at|who lives)|delhi|mumbai|pune|chennai|bengaluru|bangalore|hyderabad|kolkata|gurgaon|noida|goa|jaipur|(?:another|other|different) city|or|except|besides|unless|if (?:they|there|not|you don't)|usual|repeat|logon|each|veg|vegetarian\w*|vegan|jain|halal|refund|smaller?|larger?|half|cheapest|fastest|diabet\w*|pregnan\w*)\b|#\S+ (?:combo|regular|special|large|small|mini)\b(?! (?:fr|bro|yaar))")
_ANY_FOOD = frozenset("healthy light fresh tasty yummy eat seafood wrap chill treats sweets meal combo combos south north indian chinese punjabi street desi style feast treat party snacks starter starters curry masala chat veggies carbs protein fried".split())
_OOPS = re.compile(r"\b(?:wait|sorry|oops|i mean|i meant|actually|scratch that|make that|no)\b")
_SIDE = [("no_drinks", r"\bco?u?ld (?:co?[ck]e?|drin?ks?)\b|\b(?:coke|coca ?cola|cola|pepsi|cold ?drinks?|soft drinks?|sprite|thums ?up)\b"), ("no_wrap", r"\bgi+f+t+[ -]?(?:wrap\w*|pack\w*)?\b|\bwrapping\b|\bwrap\w* (?:it|them|that|this|up)\b|\b(?:like|as) an? (?:\w+ )?(?:present|gift)\b"), ("no_extras", r"\b(?:coupons?|promo|voucher|discount) ?(?:code)?(?: \w*\d\w*)?\b|\b[a-z]{4,}\d\d\b"),
         ("no_side_things", r"\b(?:napkins?|tissues?|cutlery|spoons?)\b"), ("no_cab", r"\b(?:cab|taxi|uber|ola)\b"), ("only_now", r"(?<!since )(?<!from )(?<!till )(?<!until )\b\d{1,2}(?::\d\d)? ?(?:pm|am|baje|o'?clock)\b|\b(?:delivery|deliver\w*|delivrey|delivrd|at) (?:at |for |by )?\d{1,2}\b(?= (?:pe|baje|pm|ko|instead|not))|\btomorrow\b")]
_INGREDIENTS = {"mushroom": r"mushrooms?|khumb", "coriander": r"coriander|dhani?ya+|cilantro", "capsicum": r"capsicum|shimla(?: mirch)?|bell peppers?", "ginger": r"ginger|adrak", "tomato": r"tomato(?:e?s)?|tamatar", "raisin": r"raisins?|kishmish|kismis|kismish", "onion": r"onions?|pyaz", "garlic": r"garlic|lehsun"}
_CANNOT_STAND = re.compile(r"\b(?:no|not|without|hold|skip|hate\w*|can'?t|cannot|dislike\w*|despise|avoid\w*|hard time with|struggle with|bugs? me|bothers? me|annoys? me|puts? me off|ruins?|never|don'?t|away|minus|leave out|not a fan|nahi|mat|bina|na|nafrat|nfrat|bachna|bachke|pasand|allergic to none|gross|yuck|yucky|ew+|worst|stand|bear|remove|hata\w*|nikal\w*)\b")
_HOT = r"(?:spic\w*|teekh\w*|tikh\w*|mirchi?|masaledar|hot|masala)"
_COOL = re.compile(rf"\b(?:not|no|non|less|kam|without|don'?t|bina|na|nahi|mat|mild|zero|zyada nahi|low|halk[aei]|light|little|easy|thoda kam)\b[ -]*(?:\w+ ){{0,3}}?{_HOT}\b|\b{_HOT}(?: \w+){{0,2}}? (?:nahi|mat|na|kam|bilkul nahi|chahiye nahi|less|free|halk[aei]|light|low|minimal|thoda|mild)\b|\bmild\b|\b(?:without|no|not|minus|skip|hold|zero|less|don't want) (?:the |any |much |that )?(?:heat|chill?i(?:es|s)?|spiciness)\b(?! (?:paneer|chicken|gobi|potato))")
_AT_MOST = re.compile(r"\b(?:under|below|within|max\w*|at most|up ?to|not? (?:be |go |cross |cost )?(?:more|over|above|beyond)|more than|less than|exceed\w*|cross\w*|zyada|jyada|upar|andar|ander|neeche|kam|budget|limit|tak|or (?:less|below|under)|stays?)\b")


_WORDS = ("wrapping", "napkins", "coriander", "tomatoes", "ginger", "raisins", "capsicum", "mushrooms", "allergic", "allergy", "peanuts", "dairy", "gluten", "delivery", "coupon", "chahiye", "please", "order", "cheaper", "which", "costs", "total")


@functools.lru_cache(4096)
def _meant(word: str) -> str:
    """"Napcins", "gringer": a word that settles what is asked, typos forgiven. No dish is touched."""
    if word in _WORDS or u.is_food_word(word) or u.stem(word) in _name_words():
        return word
    return next((w for w in get_close_matches(word, _WORDS, 1, 0.76) if w[0] == word[0] and w[-1] in (word[-1], "s") or SequenceMatcher(None, w, word).ratio() > 0.84), word)


_A_PLACE = re.compile(r"(?i)\b(?:kitchen|cafe|hub|junction|house|express|corner|darbar|point|co|grill|dhaba|restaurant|hotel|palace|dragon|tadka|spice|tiffin|masala|sweet|chaat|dosa|biryani|desi|royal|green|coastal)\b")


_SLIP = re.compile(r"(?:\b(?:no|sorry|wait|i mean|i meant|oops|matlab|actually|nahi|uh|um)\b[^\w#]*)+(?=(?:(?P<n>\w+) )?#)")


def _slips(m: str) -> str:
    """"Four plates of lemon pulav, I mean, lemon rice": the first was a slip, if it is food and no dish of ours. A dish of ours said twice is counted below."""
    for x in reversed([*_SLIP.finditer(m)]):
        start = max((k.end() for k in re.finditer(r"[,;!?]|\band\b|\baur\b|\bplus\b", m[:x.start()].rstrip(" .,;!?—–-"))), default=0)
        said = m[start:x.start()]
        words = re.findall(r"[a-z]{3,}", said)
        if "#" in said or not any(u.is_food_word(w) or u.is_food_word(u.stem(w)) or u.sounds_like_food(w) or u.stem(w) in _name_words() for w in words):
            continue
        n = re.search(rf"\b({_N})\b", said)
        m = f"{m[:start]} {n[1] if n and not re.fullmatch(_N, x['n'] or '') else ''} {m[x.end():]}"
    return re.sub(r"\s+", " ", m)


def _known_to_order(said: u.Message, t: str) -> u.Message:
    """What was heard beside the dishes of an order and is none of it: "sitting at the desk" is no restaurant, and "tomatoes upset my stomach" is an
    ingredient to leave out, which the ingredients below see to. An allergy that no label covers stays one that has to be told."""
    if said.restaurant and not _A_PLACE.search(said.restaurant):
        said = replace(said, restaurant=None)
    if said.unlabelled and not said.allergens and not re.search(r"\ballerg", t) and all(re.fullmatch("|".join(_INGREDIENTS.values()), w) for w in said.unlabelled):
        said = replace(said, unlabelled=[])
    return said


def order(text: str, sure: bool = False) -> tuple[str, list[str]] | None:
    """"Sori 3 Lemon Rice an 1 Masala Dosa, togeth": the dishes sold here that it names, how many of each, and what goes with them, in words
    the rules are sure about; and what else was asked for that nobody here can do. None if anything in it could mean more. `sure` says
    that it is known to be an order, and then only words that change one are looked for."""
    t = normalize(spelled(text))
    for rx, word in _TYPOS[3:6]:
        t = rx.sub(word, t)
    t = re.sub(r"(?<=\d)(?=(?:rs|rupees|inr)\b)", " ", re.sub(r"(?<=[a-z]) x ?(\d{1,2})\b", r" \1", t))
    t = re.sub(r"[a-z]{5,}", lambda w: _meant(w[0]), t)
    if sure and re.search(rf"(?:,|and|aur|but|with) {_N} (?:of (?:them|these|those) )?(?:without|mild|spicy|less|not|non|no|extra)\b", t):
        return None  # "3 vada pav, 1 of them mild": they are not all alike
    t = re.sub(r"\b(?:(?:thoda|bahut|kaafi|bohot|a bit|very|quite|zyada) )*(?:spicy|teekha|teekhi) (?:hai|hota|hoti|hoga|hogi|right|isn't it)(?: (?:na|kya))? ?\?", " ", t)  # "a bit spicy, isn't it?": they like to know, and set no limit
    said, keys, extra = u.read(t), [], []
    if said.allergens and "#" in (bare := mark(t, [])):
        apart = u.read(re.sub(r"#\S+", " ", bare)).allergens  # "4 egg biryani ... allergic to nuts": the egg is what they order
        said = replace(said, allergens=apart) if apart or re.search("|".join(_INGREDIENTS.values()), t) else said
    if sure and "#" in mark(t, []):
        said = _known_to_order(said, t)
    for key, rx in _SIDE:
        t, n = re.subn(rx, " ", t)
        keys += [key] * bool(n)
    if said.maybe or said.unlabelled or said.diet or said.restaurant or said.max_eta or said.min_spice and not _COOL.search(mark(t, [])) or said.min_rating:
        return None
    if any(not re.fullmatch("|".join(_INGREDIENTS.values()), w) and not re.fullmatch("|".join(_INGREDIENTS.values()), w + "s") for w in said.uncheckable):
        return None
    for name, rx in _INGREDIENTS.items():
        if m := re.search(rf"\b(?:{rx})\b", t):
            if not _CANNOT_STAND.search(t) and not (sure and re.search(r"\b(?:zero|out|suits?|allerg\w*|issues?|problem)\b", t)):
                return None
            t, _ = re.subn(rf"\b(?:{rx})\b", " ", t), extra.append(f"no {name}")
            t = t[0]
    if said.allergens:
        extra.append("i'm allergic to " + " and ".join(a.replace("_", " ") for a in said.allergens))
        t = re.sub(r"\b(?:\w+ (?:se |ki |ka |wali )?)?(?:allerg\w*)\b(?: (?:to|from|of|se|hai|with))*(?: (?:the|any))?(?: \w+)?", " ", t)
    elif re.search(r"\ball?l?erg", t):
        return None
    m = mark(t, [])
    if _COOL.search(m):
        m, _ = _COOL.sub(" ", m), extra.append("not spicy")
    elif re.search(rf"\b{_HOT}\b", m):
        return None
    if money := re.findall(r"(?<![\w#])₹? ?(\d{3,4})\b", m):
        if len(money) == 2 and (last := re.search(r"\d{3,4}\b[^\d#]*?\b(?:oops|sorry|wait|no|i mean|actually|matlab)\b[^\d#]*?(\d{3,4})\b", m)):
            money = [last[1]]  # "under 300, oops, 200"
        if len(money) > 1 or not _AT_MOST.search(m) and not (sure and not re.search(r"\b(?:at least|minimum|min|above|more than|order (?:no|number))\b", m)):
            return None
        m, _ = re.sub(r"₹? ?\b\d{3,4}\b", " ", m), extra.append(f"under {money[0]} rupees")
    elif "₹" in m or re.search(r"\b(?:rupees?|rs|budget)\b", m):
        return None
    m = re.sub(r"\b(?:craving|in the mood for|want|feel like) something (?:\w+ ){0,2}?(?:spicy|sweet|comforting|good|nice|warm|tasty|yummy|light|heavy|filling)?\b(?: now| today| tonight)?", " ", m)
    if "only_now" in keys:
        m = re.sub(r"\b(?:instead of|rather than|not|abhi|or|instead|nahi|mat)\b", " ", m)
    m = re.sub(r"\b(?:not|never)(?: \w+){0,3}? (?:familiar|used|good|great|sure|experienced)\b[^,.;?!#]*?(?=,|\bbut\b|\.|;|\bcan\b|\bcould\b|$)", " ", re.sub(r"\bback from \w+", " ", m))
    m = re.sub(r"\bnever used [\w ]{3,30}? before\b", " ", m)
    if said.allergens:
        m = re.sub(r"\b(?:no|any|without|zero|avoid\w*|skip) (?!#)\w+|\b\w+ (?:(?:ya|aur|or) \w+ )?(?:mat|nahi|na) d[ah]*l\w*", " ", m)
    if money:
        m = re.sub(r"\bor (?:less|below|under|lower)\b", " ", m)
        m = re.sub(r"\b(?:price|costs?|costing|bill|total)\b", " ", m)
    if re.search(rf"\b{_N}\b[^#]*#", m):
        m = re.sub(r"\bmil(?:ega|egi|enge| sakt\w+| skt\w+)\b", " ", m)
    if len(re.findall(rf"\b{_N} (?:{_PORTION} )?(?:of |the )*#", m)) == m.count("#"):  # "same as last time, 2 brownie and 1 rasmalai": they say what it was
        m = re.sub(r"\b(?:same|again|repeat|usual|last|yesterday|dobara|phir se|wahi|pichh?l\w*|order|baar|time|as)\b", " ", m)
    m = of_the_name(m)
    m = _slips(m) if sure else m
    m = re.sub(rf"(#\S+) ({_N}) aur (#\S+) ({_N})(?= (?:do|de|bhej\w*|chahiye|dena)\b|[ .!]*$)", r"\2 \1 and \4 \3", m)  # "khichdi ek aur salad do": here "ek aur" is no "one more"
    m = re.sub(r"\bor (?:so|two minutes|something like that)\b", " ", m) if sure else m
    if "#" not in m or (_STILL_NOT if sure else _NOT_AN_ORDER).search(m) or not sure and re.match(r"(?:\W|and|so|hey|ok|okay|hi)*(?:does|is|are|has|did|was)\b", m) or not sure and "?" in m and not (_ADDRESSED.search(m) or re.search(r"\b(?:get|want|have|order|chahiye|send|bring)\b", m)):
        return None
    got: list[list] = []  # [name, how many or None]
    n, back, allowed = None, False, 0
    words = re.findall(r"#\S+|[\w'-]+|[^\w\s]", m)
    for k, w in enumerate(words):
        rest = " ".join(words[k:k + 3])
        if w[0] == "#":
            name = w[1:].replace("_", " ")
            if back and got and got[-1][0] != name and not re.search(r"\b(?:too|also|as well|both|together|bhi)\b", m):
                n = n or (got[-1][1] if allowed > k - 4 else None)
                got.pop()  # "2 khichdi? Actually, I meant 2 chaat"
            if same := next((g for g in got if g[0] == name), None):
                same[1] = n or same[1]
            else:
                got.append([name, n])
            n, back = None, False
        elif re.match(r"(?:wait|sorry|oops|i mean|i meant|scratch that)\b", rest) or w == "actually" and got:
            since = " ".join(words[max((j for j in range(k) if words[j][0] == "#"), default=k) + 1:k])
            back, allowed = not re.search(r"\b(?:and|aur|plus|with|\d+|one|two|three|four|ek|teen|a)\b", since), k  # "one khichdi and one... no, wait, a salad": both
        elif re.fullmatch(_N, w) and w not in ("one", "ek", "do") or w == "a" and re.match(r"a (?:single )?#", rest):
            n = 1 if w == "a" else number_of(_same(w))
            if got and got[-1][1] is None and not back and not re.match(rf"\S+ (?:{_PORTION} )?(?:of |the |x )*#", " ".join(words[k:k + 5])) and "#" in " ".join(words[max(0, k - 2):k]):
                got[-1][1], n = n, None  # "chilli paneer char le lena"
        elif w in ("one", "ek"):
            n = n or 1
        elif w == "do" and got and got[-1][1] is None and re.match(rf"do {_PORTION}\b(?! (?:of )?#)", rest):
            got[-1][1] = 2  # "bhel puri lagana, do plate"
        elif w == "do" and not re.search(r"\b(?:kar|de|bhej|daal|dal|laga|bana|mangwa|la|add|just|can|could|you|i|we|to|let's|please)$", " ".join(words[max(0, k - 1):k])):
            if re.match(rf"do (?:{_PORTION} |pe )*(?:do )?#", " ".join(words[k:k + 5])):
                n = 2
            elif got and got[-1][1] is None and words[k - 1][0] == "#" and re.match(r"do (?:order|chahiye|lena|leni|dena|mangwa\w*|manga\w*|kar|bhej\w*|laga\w*)", rest):
                got[-1][1] = 2
        elif w in ("not", "don't", "nahi", "mat", "without", "never") or w == "no" and re.match(r"no [a-z#]", rest) and not re.match(r"no (?:wait|sorry|actually|i mean)", rest):
            if sure and w in ("no", "without") and not extra and re.match(r"\w+ [a-z]{3,}", rest) and not re.match(r"\w+ (?:problem\w*|issues?|trouble|bother|rush|hurry|cap|wait|thanks|thank|worries|changes?|need|other|more|doubt|joke|idea|time|one|energy|kidding|way|lie|offen[cs]e|pressure|stress|drama|fuss|delay\w*|sorry|actually|that|fail|any|the|sorry|further|make|i)\b", rest):
                return None  # "no gngier": something is to be left out, and it is not one we know
            if extra or keys or sure and not re.search(r"^[^,.;!?]*#", " ".join(words[k:k + 6])) and not re.search(r"#\S+ (?:\w+ )?$", " ".join(words[max(0, k - 2):k]) + " "):
                continue  # "leave it out", said of the ginger; "lovely today, isn't it?", with no dish beside it
            return None  # something is ruled out, and we do not know what
        elif w == "remove" and not extra:
            return None
        elif w not in _QUIET and not (sure and w in _ANY_FOOD) and w.isalpha() and (u.is_food_word(w) or u.sounds_like_food(w)) and not any(w in g[0] or u.stem(w) in g[0] for g in got) and not any(w in name for name in re.findall(r"#(\S+)", m)):
            return None
    if not got or n and n > 1 or len(got) > 3 or money and len(got) > 1:
        return None
    return " and ".join(f"{q or 1} {name}" for name, q in got) + "".join(f", {e}" for e in extra), keys


_QUIET = set("hungry starving food khana meal lunch dinner snack plate plates bowl bowls office home day tired long craving cravings meetha comfort sweet spicy something day din dinner lunch breakfast dessert desserts khana khane bahar".split())


# --- a question -------------------------------------------------------------------------------------------------------

_CHEAPER = re.compile(r"\b(?:cheaper|cheapest|sast\w*|affordable|pocket[- ]?friendly|wallet[- ]?friendly|budget[- ]?friendly|economical|less expensive|less costly|less pricey|cost\w* less|lower (?:price|cost)|priced (?:lower|less)|less (?:cost|price)|(?:lighter|easier|gentler)(?: option| one)? on|kam (?:ka|ki|ke|daam|price|paise|mehe?nga))\b")
_PRICE = re.compile(r"\b(?:price\w*|cost\w*|cst\w*|how much|rates?|daam|[kq](?:i|ee?)mat|bhaa?v|kitn[aei] (?:ka|ki|ke|me|mein|hai|ho\w*|pad\w*|lag\w*))\b")
_DOES = re.compile(r"\b(?:order(?! (?:nahi|mat|abhi|toh))|add|bhej\w*|bring|chahiye|under|below|within|max\w*|budget(?=.*\d)|instead|remove|cancel|if|something|anything|any|two|three|four|five|[2-9]|make|keep|place|confirm(?! the (?:total|bill|amount))|yes|less spicy|(?<!once )more(?! thing)|another|extra|cheap(?!er|est)\w*)\b|(?<!without )(?<!not )\b(?:send|get me|give me|i want(?! to know)|i need(?! to know))\b")
_NOTHING_ELSE = re.compile(r"\b(?:nothing else|no (?:other |more )?changes?|everything else|don'?t (?:change|add|order|remove|touch)|(?:without|not|no) (?:\w+ ){0,2}?(?:order\w*|buy\w*|chang\w*|add\w*|remov\w*)|keep\w* (?:everything|it all|all)|abhi order (?:nahi|mat)|order (?:toh |abhi )*(?:nahi|mat)|(?:kuch|koi)(?: aur| bhi)? (?:change|badlav|badal\w*) (?:nahi|mat)|order change nahi|keep the rest|still keeping)\b[^.?!,]*")
_HOT_Q = re.compile(r"\bhow much (?:chill?i |spice |masala )*(?:heat|spice|chill?i|kick)\b(?! (?:do|does|for|is the price))|\b(?:lot|bit|much|too much|any) (?:of )?(?:heat|kick)\b|\bon the (?:mild|milder|hot|hotter|spicy|spicier|fiery) side\b|\b(?:is|are|if|whether) (?:it|this|that|these|they|those)(?:'s| is| are)? (?:\w+ ){0,3}?(?:fiery|teekh\w*|spicy|mild|hot with chill?i\w*)\b.{0,40}(?:\bor\b|\?)|\bhow (?:spicy|hot|teekha)\b|\b(?:heat|spice|spiciness|mirch\w*) (?:level|meter|factor|quotient)\b|\blevel of (?:heat|spice)\b|\b(?:spic\w*|teekh\w*|tikh\w*) (?:or what|or not|hai kya|hai ya nahi|level|kitn\w*)\b|\bkitn\w* (?:zyada )?(?:spic\w*|teekh\w*|tikh\w*|mirch\w*)\b|\b(?:is|are) (?:it|this|that|these|they|the|my)\b.{0,40}\bspicy\b|\bspic\w* level\b|\bspic\w* kitn\w*|\b(?:spic\w*|teekh\w*|tikh\w*) (?:toh )?(?:nahi )?(?:hog[aei]|hai|h)(?: na| kya)?(?= *\?)|\bis it .{0,30}\b(?:is|are) (?:very |too |quite |really |that |so )*spic\w*|^\W*spicy *\?")
_HOW_LONG = re.compile(r"\bhow (?:long|soon|many minutes|much (?:longer|time))\b|\bkitn[aei] (?:time|der|minute\w*|samay|waqt|baje\w*)\b|\bkab (?:tak )?(?:aa\w*|pahunch\w*|mil\w*)\b|\b(?:eta|delivery time)\b|\bwhen (?:will|does|can|is) (?:it|this|that|the|my)\b.{0,40}\b(?:arriv\w*|reach\w*|com\w*|deliver\w*|here)\b")
_TOTAL_Q = re.compile(r"\b(?:total|bill|grand total|amount|milake|all ?together|damages?|owe|(?:come|comes|coming|add|adds|adding) (?:up )?to|(?:pay|paying|paisa|paise) (?:kitn\w*|total|dena)|how much (?:do|should|will|must) i (?:have to )?pay)\b")


@functools.cache
def _only_one() -> dict[str, str]:
    """"Thali", "khichdi": a word that only one dish has in its name."""
    has: dict[str, set[str]] = {}
    for name in whole.dish_names():
        for w in name.lower().split():
            has.setdefault(u.stem(w), set()).add(name.lower())
    return {w: [*names][0] for w, names in has.items() if len(names) == 1 and len(w) >= 4 and w not in ("bowl", "roll", "fruit", "peanut", "grilled", "chocolate", "lemon", "curry", "fish", "prawn", "crab", "mutton", "sambar", "chilli")}


def _short_names(m: str) -> str:
    """Only where it stands alone: "chole kulche" is no chole bhature."""
    words = m.split()
    alone = [k for k, w in enumerate(words) if (name := _only_one().get(u.stem(w))) and all(
        not n.isalpha() or n in _POINTING or re.fullmatch(_N, n) or n in ("or", "between", "is", "costs", "cost", "cheaper", "price", "than", "both") or u.stem(n) in name for n in words[max(0, k - 1):k] + words[k + 1:k + 2])]
    return re.sub(r"(#\S+)(?: \1)+", r"\1", " ".join(f"#{_only_one()[u.stem(w)].replace(' ', '_')}" if k in alone else w for k, w in enumerate(words)))


@functools.cache
def _begins() -> dict[str, str]:
    """"Veg hakka", "schezwan fried": two words that only one dish begins with."""
    has: dict[str, set[str]] = {}
    for name in whole.dish_names():
        if len(w := name.lower().split()) > 2:
            has.setdefault(" ".join(w[:2]), set()).add(name.lower())
    return {two: [*names][0] for two, names in has.items() if len(names) == 1}


def of_the_name(m: str) -> str:
    """"4 rava upna, oops I mean upma": a word of a dish already named is that dish. Else a word that only one dish has is that one."""
    named = {w for n in re.findall(r"#(\S+)", m) for w in n.split("_")}
    m = re.sub(r"\b[a-z]+ [a-z]+\b(?! [#a-z]*\b(?:pakoda|wrap)\b)", lambda w: "#" + full.replace(" ", "_") if (full := _begins().get(w[0])) else w[0], m)
    return m if any(w in named or u.stem(w) in named for w in re.findall(r"(?<![#@\w])[a-z]{4,}(?!\w)", m)) else _short_names(m)


def _as_asked(text: str) -> str:
    t = re.sub(r"[a-z]{5,}", lambda w: _meant(w[0]), normalize(spelled(text)))
    t = re.sub(r"\bhw much\b", "how much", t)
    t = re.sub(r"\b(?:do|did|would|will|does|can) (?:you|they|the (?:chef|cook|kitchen|restaurant))(?: guys)?(?: (?:actually|usually|normally|typically|really|generally))* (?:make|cook|prepare|serve) (?:it|this|that|them|these|those)\b", "is it", t)
    t = re.sub(r"\bmore (?=pocket|affordable|economical|budget|wallet)", "", re.sub(r"\b(?:tell me|let me know|know|wondering|check|see) if\b", "is it", t))
    return re.sub(r"\s+", " ", _NOTHING_ELSE.sub(" ", t))


def asks_time(text: str) -> bool:
    """"How long will the delivery take for the fried rice?", with a cart that waits for its yes."""
    t = _as_asked(text)
    return bool(_HOW_LONG.search(t)) and len(t.split()) <= 35 and not re.search(r"\b(?:where|status|track\w*|placed|ordered|faster|quicker|add|remove|under|within|instead|change|open|close\w*)\b", t)


def question(text: str) -> str | None:
    """"Whihc one is more pocket-friendly between A and B?": the same question in words the rules are sure about."""
    t = _as_asked(text)
    m = _short_names(mark(t, []))
    names = [n.replace("_", " ") for n in dict.fromkeys(re.findall(r"#(\S+)", m))]
    if len(t.split()) > 40 or len(names) > 2 or _DOES.search(re.sub(r"#\S+", " ", m)):
        return None
    if len(names) == 2:
        return f"which is cheaper, {names[0]} or {names[1]}?" if (_CHEAPER.search(m) or _PRICE.search(m) and not re.search(r"\b(?:spic\w*|total|bill|deliver\w*)\b", m)) and re.search(r"\b(?:or|ya|between|which|vs|versus|kaun\w*|and|aur)\b", m) else None
    hot = _HOT_Q.search(m)
    if names and not hot:
        return f"how much is {names[0]}?" if _PRICE.search(m) and not re.search(r"\b(?:or|ya|spic\w*|total|bill|deliver\w*)\b", m) else None
    if _PRICE.search(re.sub(r"\btotal\b.*", " ", m)) and hot or any(u.is_food_word(w) for w in re.findall(r"[a-z]+", re.sub(r"[#@]\S+|\b(?:spic\w*|hot|food|khana|meal)\b", " ", m))):
        return None
    if hot:
        return f"how spicy is {names[0]}?" if names else "how spicy is it?"
    if _TOTAL_Q.search(m) and not re.search(r"\d|\b(?:two|teen|chaa?r|paanch|five|six|portions?|plates?)\b|\b(?:the total to|total mein|split|half|kam|zyada|too)\b", m) and re.search(r"\b(?:what\w*|please|pls|plz|amount|kar do|milake|again|once more|tell|confirm|comes?|kitn\w*|know|check|show|bata\w*|repeat|remind|how)\b|\?", text.lower()):
        return "what's my total?"
    return None
