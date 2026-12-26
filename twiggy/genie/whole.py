"""Reading a whole message, or none of it.

Most of what people type about an order is dish names, numbers, one of a few verbs, and words that only make it sound
friendly. Here every word is put into one of those classes. If a single word is left over, nothing is concluded and the message
goes on to the other readers and the models. So this can miss a wish, but it cannot act on half of one.

What comes out is either how many of each dish there should be, or the same wish in words the other code is sure about.
"""

import functools
import re
from dataclasses import dataclass, field
from difflib import SequenceMatcher, get_close_matches

from ..services.catalog import dish_kind, dish_names, is_food_word, sounds_like_food, stem, veg_types
from .normalize import normalize

_NUMBERS = {w: n for n, words in enumerate(["", "one ek", "two", "three teen", "four char chaar", "five paanch", "six", "seven", "eight", "nine", "ten das"]) for w in words.split()}

# Said around a wish without changing it. No negation, no "or", no "if": those do change it.
_FRIENDLY = set("""um err erm uh umm uhh hmm hm er like so well ok okay oh ah hey hi hello actually please kindly thanks thank you your ya yaar yar yr bhai bhaiya bro dude beta beti
    boss sir madam maam ma'am ji dear man fr tho though lol i i'd i'll i'm we we'd we'll us me my mine can could would will do does did want wanna need get got getting give giving have having take bring
    send order ordering like love the a an of to on in into from for with and at is are be was it's that's there here now right quickly quick fast asap jaldi abhi today tonight cart basket bag
    plate plates portion portions packet packets piece pieces serving servings order orders bowl bowls dish dishes food item items khana na hi toh to bhi ka ki ke ko se mein me main mujhe mere mera meri
    hume humein apna apne wala wali wale kar karo karna kardo kijiye dijiye dena dedo de do lo lena lagao laga mangwa mangwao mangao mangana bhej bhejo bhejna chahiye hai hain ho aap up go ahead
    going think guess maybe just simply really also too then phir if possible let's lets let sounds good great perfect still existing current already pack packs hoping hope dekh dekho sun suno listen look was were been has had matlab yani phir zara thoda alright alrighty lunch dinner breakfast meal meals snack evening morning afternoon help bet arrange possible chance fine okayy bahut ye yeh woh wo abhi usme isme unme inme usmein ismein uh huh dearie list err real sakte sakti sakta lagana lagwa lagwao lagade laga kind kindness favour mil milega milegi milao favor pleased lemme gimme gonna gotta wanna rn fr ngl tbh lowkey highkey fam bruh bestie bruv omg tysm ty asap honestly basically literally
    kinda craving hungry starving wondering quite bit little moment pray try grab hook whip sort shall may might could've total's yo sup fella mate pal buddy arre arey accha acha achha haan yes yep yeah yup sure""".split()) - {"if", "maybe"}

_SIGNS = [(sign, re.compile(rf"(?<![\w@#])(?:{rx})(?![\w@#])")) for sign, rx in [
    # agreeing to order: the order is shown again, never placed from here
    ("PLACE", r"(?:and )?(?:just |then |please |go ahead (?:and )?)*(?:place|confirm|finali[sz]e|complete) (?:the |my |this |that )?(?:whole )?(?:order|it)(?: placed)?|(?:have|get) (?:the |my |this )?order placed|lock (?:it|that|this|the order|my order|this order)(?: in)?|(?:send|ship|book|punch) it(?: in)?|make it happen|(?:place|laga|confirm) (?:kar )?(?:do|de|dena|dijiye) (?:order|ise)|order (?:ko )?(?:place|confirm|lock|final|book|done) (?:kar|karo|kardo)(?: (?:do|de|dena|dijiye))?|check ?out(?: now)?"),
    ("SAME", r"(?:keep(?:ing)?|leave|leaving|let|with) (?:everything|all|the rest|the others?|other things|baaki)(?: else)?(?: (?:in|on) (?:the |my )?(?:cart|order))?(?: (?:stay|be|remain))?(?: (?:as (?:it )?is|as they are|the same|same|unchanged|alone))?|(?:don'?t|do not|no need to|without) (?:change|changing|touch|touching|alter\w*|remov\w*) (?:anything|any(?: of the)? items?|the rest|the others?)(?: else)?(?: in (?:the |my )?(?:cart|order))?|(?:rest|baaki|everything else)(?: sab)? (?:is |stays |waisa |vaisa |same )*(?:fine|same|hi|unchanged|rehne do|rakho|rakhna)"),
    ("REST", r"(?:(?:remove|drop|delete|cancel|lose|skip|scrap|take out|get rid of|without|hatao|not) (?:all )?(?:the )?(?:rest|others?|everything else|all else|anything else|other (?:one|dish|item|thing)s?)|(?:the )?(?:rest|others?|everything else|baa?ki|other (?:one|dish|item|thing)s?)(?: (?:sab|sabhi|saara|ka|wala|kuch|can|should|dish))* (?:hata\w*|nikal\w*|cancel|remove|delete|go|be removed|nahi chahiye|mat)(?: (?:do|dena|de|dijiye|kar do|karo|kar dena))?)"),
    ("DROP", r"(?:please )?(?:don'?t|do not|dont|no longer|not) (?:need|want|feel like|require)|nahi chahiye|(?:hata|nikal|cancel|remove|delete|hatwa) (?:hi )?(?:do|de|dena|dijiye|dijiyega|dijie|kar do|kar dena|kar dijiye|lo)|hatao|hatana|nikalo|nikaal do|remov(?:e|ing)|delet(?:e|ing)|drop(?:ping)?|ditch|scrap|skip|scratch|lose|cancel|without|get(?:ting)? rid of|take (?:out|off|away)|taken? out|leave out|minus|ditching"),
    ("OUT", r"(?:out|off|away)(?: of (?:the |my )?(?:cart|order|basket))?|any ?more|any longer|no more|ab"),
    ("KEEP", r"(?:keep|keeping|leave|leaving|rakhna|rakho|rakh(?: (?:do|dena|dijiye|lo|de))?|rakhiy\w*|rehne (?:do|de|dena|dijiye)|stays?|remains?|hold on to|stick with)(?: just| only)?"),
    ("ASIS", r"(?:just |exactly |precisely )?(?:as (?:it )?is|as they are|as it was|the same as (?:before|it is)|unchanged|untouched|alone|waisa hi|waise hi|vaisa hi|jaisa hai|same rakhna|same rehne do)"),
    ("ONLY", r"only|just|sirf|bas|solely|nothing but"),
    ("TOTAL", r"(?:in total|total|altogether|overall|kul|make (?:it|that|them|this)|make|set|change (?:it|that)? ?to|change|update|adjust|bump(?: up)?|bump(?: it)?(?: up)? to|increase(?: it)? to|to be|total mein)"),
    ("LESS", r"(?:less|fewer|kam)(?: kar (?:do|dena|dijiye)| karo)?|reduced?(?: (?:it|that|this))? by|(?:cut|reduce) (?:it )?(?:down )?by"),
    ("MORE", r"more|another|extra|additional|aur|badha (?:do|dena|dijiye)|badhao|increase(?: it)? by"),
    ("ADD", r"mila (?:do|dena|dijiye)|add(?:ing|ed)?|include|throw in|put(?: in)?|daal(?: do| dena| dijiye)?|jod(?:o| do| dena| dijiye)|along with|plus"),
    ("SAMEDISH", r"(?:of )?(?:the |that )?(?:very )?same(?: (?:dish|thing|one|item|order|cheez|wala))?|(?:of )?(?:it|that|this|them|those|these)(?: (?:one|dish|thing|item))?|(?:isko|ise|usko|use|isse|isme|yeh?|woh?|wahi|wohi|yahi|vahi)"),
]]
# Whole phrases that change nothing either. Taken out before the words are looked at.
_ASIDE = re.compile(r"\b(?:i meant to|(?:please )?(?:put|pack|send|keep|deliver) (?:them|both|it all|these)(?: all| both)? together|i was meaning to|(?:that|this|it) (?:sounds|looks) (?:great|good|perfect|nice|lovely|delicious|amazing|fine)|(?:i(?:'ve| have)? )?(?:just )?changed my mind|never ?mind|nvm|would it be (?:alright|all right|ok|okay|possible|fine)(?: if (?:we|you|i))?|change of plans?(?: after [a-z ]{3,30}(?= *[,.—–-]))?|on second thoughts?|you know what|my bad|oops|sorry(?: about that)?|no worries|thank you(?: so much| very much)?|thanks(?: a lot| so much)?|by the way|btw|"
                    r"(?:can|could|will) you (?:please )?(?:help me(?: out)?(?: with (?:that|this|it))?|do that|arrange (?:that|this|it)|manage (?:that|it))(?: for me)? *(?:\?|(?=[.!]|$))|(?:ek )?(?:saath|sath)(?: (?:mein|me|hi))?|"
                    r"if (?:that'?s |it'?s |it is |that is )?(?:ok|okay|fine|possible|alright|not (?:too much|a) (?:trouble|bother|problem))(?: with you)?|if you (?:can|could|may|don'?t mind|please)|if you(?: guys)? (?:have|got) (?:it|that|them|any)|(?:i )?hope (?:this|it|you|the)(?: \w+)? (?:deliver\w*|comes?|gets? here|arrives?) (?:fast|quick|quickly|soon)|if i (?:may|could|can)|for now|as soon as possible|"
                    r"(?:and )?bas (?:yeh?i|yahi|itna)(?: hi)?(?: (?:final|sab|chahiye|hai))*|(?:and )?(?:that'?s|that is|that will be|that'll be) (?:it|all|final|everything)|nothing else|(?:to|at) my (?:add?ress|home|house|place|usual address|saved address)|(?:thodi |ek )?galti (?:ho gayi|ho gyi|se)|(?:i )?made a mistake|agar (?:ho sake|possible ho|aap)(?: toh?)?|ho sake toh?|would you mind|do you mind|be so kind(?: as)?|when you (?:can|get a chance)|"
                    r"let'?s (?:do|go with|have|get)|i (?:think|guess|suppose|feel like)|i was (?:thinking|wondering)|dil (?:kar|badal) (?:raha|gaya) (?:hai)?)\b")
_ADDRESSED = re.compile(r"^(?:[^?.!]{3,50}[,.!] )?(?:[\w']+[ ,.!]+){0,4}?(?:(?:can|could|would|will|may) (?:you|u|i|we|it be)\b|is it possible|any chance|possible to|(?:kya )?(?:aap|tum)\b).*\?")
_LEAD = re.compile(r"^(?:(?:nah|na|nope|no|wait|oh wait|hold on|arre|arey)[ ,.!]+)+(?=\S)")


@dataclass
class Change:
    counts: dict[str, int] = field(default_factory=dict)  # dish id -> how many there should be, for every dish in the cart
    text: str = ""  # a wish for the menu, in words the other code is sure about


@functools.cache
def _name_words() -> frozenset[str]:
    return frozenset(stem(w) for name in dish_names() for w in name.lower().split())


_NOT_DISHES = {"friend", "friends", "price", "prices", "place", "please", "plate", "plates", "change", "charge", "spice", "spicy", "special", "regular", "total", "make", "making", "more", "kitna", "kitne", "mera", "mere", "bill"}


@functools.lru_cache(8192)
def meant(word: str) -> str:
    """The word of a dish name this is, typos forgiven, or the word itself."""
    if (w := stem(word)) in _name_words() or len(w) < 4 or word in _NOT_DISHES or word in _FRIENDLY or not w.isalpha() or word.endswith("ing"):
        return w
    near = get_close_matches(w, _name_words(), 5, 0.75)
    return next((n for n in near if n[0] == w[0] and (sorted(n) == sorted(w) or SequenceMatcher(None, w, n).ratio() >= 0.8)), w)


def base(name: str) -> str:
    return name.split(" (")[0].lower()


def _find(words: list[str], name: list[str]) -> int:
    """Where these words of a name stand next to each other."""
    size, first = len(name), name[0]
    return next((i for i, w in enumerate(words) if w == first and words[i:i + size] == name), -1)


@functools.cache
def _names() -> list[tuple[str, list[str]]]:
    return [(name.lower(), [stem(w) for w in name.lower().split()]) for name in dish_names()]


def mark(text: str, items: list[dict]) -> str:
    """The message with "@0" for the first dish in the cart and "#Masala Dosa" for one that is not in it."""
    words = re.findall(r"[@#]?[\w'-]+|[^\w\s]", text)
    plain = [meant(w) for w in words]

    def put(at: int, size: int, sign: str) -> None:
        words[at:at + size] = plain[at:at + size] = [sign]
    shared = [set(base(i["name"]).split()) for i in items]
    for name, parts in _names():  # the longest first
        while (at := _find(plain, parts)) >= 0:
            here = [n for n, i in enumerate(items) if base(i["name"]) == name]
            put(at, len(parts), f"@{here[0]}" if here else "#" + name.replace(" ", "_"))
    for n, i in enumerate(items):  # "the dosa", when only one of them is a dosa
        own = base(i["name"]).split()
        for size in range(len(own) - 1, 0, -1):
            for start in range(len(own) - size + 1):
                part = own[start:start + size]
                if any({*part} <= other for k, other in enumerate(shared) if k != n) or size == 1 and len(part[0]) < 4:
                    continue
                while (at := _find(plain, [stem(w) for w in part])) >= 0:
                    put(at, size, f"@{n}")
    return re.sub(r"(@\d+)(?: \1)+", r"\1", " ".join(words))


def _kinds(t: str, items: list[dict]) -> str:
    """"The veg one", when exactly one of them is."""
    def one(m: re.Match) -> str:
        kind, of = "nonveg" if m[1].startswith("non") else "veg", veg_types([i["dish_id"] for i in items])
        fits = [n for n, i in enumerate(items) if of.get(i["dish_id"]) == kind]
        return f"@{fits[0]}" if len(fits) == 1 else m[0]
    return re.sub(r"\b(non[ -]?veg|vegetarian|veg)(?: (?:one|dish|item|thing|wala|wali|option|food|stuff))?(?! ?[@#])\b", one, t)


def _signs(text: str, items: list[dict]) -> str | None:
    """Every word as what it stands for, or None if one of them stands for nothing we know."""
    t = _kinds(mark(text, items), items)
    if "?" not in t or _ADDRESSED.match(t):
        t = _without_chatter(t)
    t = re.sub(r"\bdo (?=(?:plates?|packets?|portions?) |[@#])", "2 ", t) if re.search(r"(?:^|, )(?:\w+ ){0,2}do (?:plate|packet|portion|[@#])", t) else t
    for sign, rx in _SIGNS:
        t = rx.sub(f" {sign} ", t)
    out = []
    for w in t.split():
        if w in "?!." or w in ",;:-–—" or w == "but" or w in ("while", "lekin", "par", "magar", "&", "and", "then", "aur"):
            out.append("|" if w != "?" else "?")
        elif w[0] in "@#" or w.isupper():
            out.append(w)
        elif w.isdigit() or w in _NUMBERS:
            out.append(str(_NUMBERS.get(w, w)))
        elif w not in _FRIENDLY:
            return None
    signs = re.sub(r"\s*\|[\s|]*", " | ", " ".join(_apart(out))).strip(" |?")
    return re.sub(r"(^|\| )(@\d+) SAMEDISH(?= \||$)", r"\1\2 ASIS", signs) if "|" in signs else signs  # "make the rice 3, medu vada same"


def _apart(words: list[str]) -> list[str]:
    """"Remove rogan josh keep aloo paratha", with nothing in between: two things to do."""
    verbs, others, out, seen = {"DROP", "KEEP", "ASIS", "REST"}, {"TOTAL", "MORE", "LESS", "ADD"}, [], ""
    for k, w in enumerate(words):
        kind = "|" if w == "|" else "V" if w in verbs else "v" if w in others else "@" if w[0] == "@" else ""
        later = words[k:words.index("|", k)] if "|" in words[k:] else words[k:]
        if w == "REST" and seen or kind == "v" and "V@" in seen or kind == "V" and re.search("V@|@.*v|v.*@", seen) and not (w == "ASIS" and "@" not in {x[0] for x in later}) or kind == "@" and "@V" in seen and verbs & {*later}:
            out.append("|")
            seen = ""
        seen = "" if kind == "|" else seen + kind
        out.append(w)
    return out


_PLACE = next(rx for sign, rx in _SIGNS if sign == "PLACE")


# Friendly around a dish, but not in a yes: a time, a doubt or something more to buy.
_NOT_IN_A_YES = set("""food item items dish dishes khana add bring evening morning afternoon tonight lunch dinner breakfast snack meal meals moment little bit quite still might may could
    guess think thinking wondering hoping hope help chance shall current existing piece pieces pack packs plate plates portion portions packet packets serving servings bowl bowls craving
    kinda possible arrange list""".split())


def agrees(text: str) -> bool:
    """"Yes that is correct please place it": a yes and the order to go ahead, and not one word besides."""
    t = normalize(text)
    placed, n = _PLACE.subn(" ", t)
    words = re.findall(r"[\w']+", placed)
    return bool(n) and "?" not in t and len(words) <= 14 and bool(re.search(r"\b(?:yes|yep|yeah|yup|haan|sure|ok|okay|correct|perfect|confirmed|absolutely|theek|sounds good|looks good|all good|go ahead)\b", t)) and (
        all(w in _FRIENDLY - _NOT_IN_A_YES or w in ("that", "this", "bilkul", "sahi", "pakka", "thik", "correct", "confirmed", "absolutely", "theek", "good", "all", "everything", "looks", "fine", "set") for w in words))


_IN_PLACE = re.compile(r"(?<!\w)(?:(?:swap|replace|change|switch|exchange|trade|badal\w*)(?: out)? (?P<a>[@#\w ]*?[@#]\S+|it|that|this) (?:for|with|to|into|by|se)|(?P<b>[@#]\S+|iski|uski|is|us) (?:ki jagah|ke badle|ke bajaye|ki bajaye))\b (?P<n>[^@#]*)(?P<new>#\S+)"
                       r"|(?P<n2>[^@#]*)(?P<new2>#\S+) (?:[a-z]+ )*(?:instead of|rather than|in place of|ki jagah|and not) (?:the |my )?(?P<c>@\d+|it|that)"
                       r"|(?P<n3>[^@#]*)(?P<new3>#\S+) (?:[a-z]+ )*instead\b")


def _swap(t: str, items: list[dict]) -> Change | None:
    if len(re.findall(r"#", t)) != 1 or not (m := _IN_PLACE.search(t)):
        return None
    old = re.search(r"@(\d+)", m["a"] or m["b"] or m["c"] or "")
    if not old and len(here := set(re.findall(r"@\d+", t))) == 1:  # "change that to a masala dosa instead of the jeera rice"
        old = re.search(r"@(\d+)", here.pop())
    rest = f"{t[:m.start()]} {t[m.end():]} {re.sub('[@#].*', '', m['a'] or '')} {m['n'] or m['n2'] or m['n3'] or ''}"
    left = [w for w in re.findall(r"[@#]?[\w']+", rest) if w not in _FRIENDLY and w not in ("instead", "swap", "switch", "exchange", "trade", "change", "replace", "make", "it", "that", "this") and w not in _NUMBERS and not w.startswith("@")]
    if left or not old and len(items) != 1:
        return None
    line = items[int(old[1]) if old else 0]
    new = (m["new"] or m["new2"] or m["new3"])[1:].replace("_", " ")
    n = re.search(r"(?<![@#\w])(\d+|" + "|".join(set(_NUMBERS) - {"one", "ek"}) + r")\b", rest)
    if n and int(_NUMBERS.get(n[1], n[1])) != line["quantity"]:
        return None
    return Change(text=f"replace {base(line['name'])} with {new}")


def _by_their_name(text: str, items: list[dict]) -> str | None:
    """They asked for a Masala Dosa and the cart holds a Mysore Masala Dosa: "take the masala dosa out" means that one."""
    t = normalize(text)
    if not re.search(r"\b(?:take|remove|without|drop|delete|cancel|keep|make|cut|leave|hata\w*|nikal\w*|rakh\w*|kar do|kar de)\b", t) or re.search(r"\b(?:add|another|extra|more|also|swap|replace)\b", t):
        return None
    out = t
    for name in {n.replace("_", " ") for n in re.findall(r"#(\S+)", mark(t, items))}:
        close = [i for i in items if {*name.split()} < {*base(i["name"]).split()}]
        if len(close) != 1 or not re.search(rf"\b{re.escape(name)}\b", out):
            return None
        out = re.sub(rf"\b{re.escape(name)}\b", base(close[0]["name"]), out)
    return out if out != t else None


_N = r"(\d+|one|two|three|four|five|six|ek|do|teen|char)"
_OUT_WITH = r"(?:(?:remove|delete|clear|cancel|drop|empty|get rid of|take out|lose|scrap|ditch|throw out|hata do|hatao) )?"
_AT = r"@(\d+)"
_ONE_EDIT = [(what, re.compile(rx)) for what, rx in [
    ("only", rf"{_OUT_WITH}(?:everything|all|all of it|anything|sab|sab kuch)(?: else)? (?:except|but|apart from|other than|besides|bar)(?: for)? {_AT}(?: (?:and|aur) {_AT})?(?: (?:can|should|must|has to|needs to))?(?: (?:go|goes|out|be removed|hata do|hatao))?"),
    ("only", rf"{_AT}(?: (?:and|aur) {_AT})? (?:ke alawa|ke siva\w*|chhod ke|chhodkar|chod ke|chhod kar) (?:baaki )?(?:sab|sab kuch|sabhi|baaki)(?: (?:hata|nikal|cancel|remove|delete)\w*)(?: (?:do|de|dena|dijiye|kar do))?"),
    ("none", rf"(?:no|not) (?:more )?{_AT}|{_AT} mat (?:bhej\w*|de\w*|do|la\w*|daal\w*|dal\w*|rakh\w*|chahiye)(?: do| dena)?|(?:i |i've |i have |ive )?(?:changed|changing) mind (?:about|on) {_AT}|{_AT} (?:rehne (?:do|de|dijiye)|jaane do|out|ki (?:koi )?zaroo?rat nahi(?: hai)?)|(?:there'?s |there is )?no (?:more )?need (?:for|of) {_AT}(?: any ?more| now)?|(?:don'?t|do not|won'?t) (?:be )?need(?:ing)? {_AT}(?: any ?more| now)?"),
    ("same", rf"(?:just |please )*(?:keep|leave) {_AT} (?:the )?(?:same|as (?:it|they) (?:is|are)|unchanged)(?: please)?"),  # not "keep only"
    ("same", rf"(?:please )?(?:deliver|send|bring) (?:me )?(?:(?:both|all)(?: of)?(?: the| my| those| these)?|the|my|those|these) {_AT}(?: please)?"),
    ("same", rf"(?:bas |sirf |just |only )*{_AT} (?:wahi|wohi|same|same to same)(?: (?:hi|order|rah\w*|rehne|rakh\w*|do|hai|hoga))*"),
    ("less", rf"(?:reduce|decrease|lower|cut|drop|bring)(?: down)? {_AT}(?: down)? by {_N}"),
    ("more", rf"(?:increase|raise|bump|up)(?: up)? {_AT}(?: up)? by {_N}"),
    ("make", rf"(?:just |only |make it |i want |i need )*{_N} {_AT} (?:instead|not {_N})|{_AT} (?:should|must|has to|have to|needs? to|ought to) be (?:just |only )?{_N}|{_N} {_AT} (?:is|are|will be|would be|hi) (?:enough|plenty|fine|all i need|kaafi|kafi)(?: hai)?"),
]]


def _one_edit(text: str, items: list[dict]) -> Change | None:
    """One edit and nothing else, in the shapes that sign by sign mean the opposite: "everything except the idli", "reduce idli by one", "idli rehne do"."""
    t = re.sub(r"\b(?:please|plz|actually|ok|okay|wait|hey|bhai|yaar|bro|thanks|thank you|the|my|can you|could you|quantity of|number of|kindly|just now|from (?:the |my )?(?:cart|order))\b", " ", _kinds(mark(normalize(text), items), items))
    t = re.sub(r"\s+", " ", re.sub(r"[,.!;–—]", " ", t)).strip()
    now = {i["dish_id"]: i["quantity"] for i in items}
    for what, rx in _ONE_EDIT:
        if rx.fullmatch(t):
            here = [items[int(n)]["dish_id"] for n in re.findall(_AT, t)]
            if what == "same":
                return Change(counts=now)
            if what == "only":
                return Change(counts={k: n if k in here else 0 for k, n in now.items()})
            said = [number_of(w) for w in re.findall(rf"(?<!@)\b{_N}\b", t)]
            to = 0 if what == "none" else said[0] if what == "make" else now[here[0]] + (said[0] if what == "more" else -said[0])
            return Change(counts=now | {here[0]: to}) if to >= 0 else None
    return None


def change(text: str, items: list[dict]) -> Change | None:
    """What a message does to a cart, if all of it is understood."""
    text = re.sub(r"(?i)^((?:actually|wait|no|oh|hey|ok)[ ,]+)*(?:scratch|strike|forget) that[ ,.;–—-]+(?=\w+ \w)", "", text.strip())  # "scratch that, cancel the veg one"
    text = re.sub(r"(?i)^(?:(?:actually|wait|no|oh|hey|ok|sorry)[ ,]+)*(?:i've |i’ve |i have |i )?(?:just )?changed my mind(?! (?:about|on)\b)[^,.;–—-]{0,50}[ ,.;–—-]+(?=\w+ \w)", "", text)  # "I have changed my mind entirely, please remove …"
    if items and "@" in mark(normalize(text), items) and re.search(r"(?i)\b(?:remove|take|drop|delete|cancel|hata\w*|nikal\w*)\b", text):  # why it goes changes nothing
        text = re.sub(r"(?i)(?<=\w)[ ,.;–—-]+(?:because |cause |coz |cuz |since |as )?i(?:'|’)?m (?:just |really )*not (?:really )?(?:feeling|in the mood for) (?:it|them|that)(?: (?:today|anymore|any more|now|tonight))?[ .!]*$", "", text)
    text = re.sub(r"(?i)\b((?:one|1|two|2|ek) (?:less|fewer)) than (?:that|now|before|this|it is|what(?:'|’)?s there(?: now)?)\b", r"\1", text)
    text = re.sub(r"(?i)\b((?:one|1|two|2|ek) (?:less|fewer|more))\?(?= so \w)", r"\1,", text)  # "could you make it one less? So 3"
    if len(items or []) == 1:
        t = re.sub(r"^(?:(?:actually|ok|okay|hey|no|wait|please|sorry|hmm)[ ,]+)*(?:(?:can|could|would|will) you (?:please )?)?", "", mark(normalize(text), items))
        if m := re.fullmatch(r"(?:please )?(?:change|switch|swap) (?:it|that|this) (?:to|for|into|with) (?:(?:one|1|an?) )?#(\S+) instead(?: of (?:the |my |this |that )?@0)?(?: please)?[ .!?]*", t):
            return change(f"replace {base(items[0]['name'])} with {m[1].replace('_', ' ')}", items)
        more = r"(?P<n>ek|do|teen|\d) aur (?:bana|kar|de|bhej|daal|dal|rakh|add kar) (?:do|dena|dijiye|lo)(?:[ ,]*(?:aur )?(?:total|kul|matlab) (?P<all>do|teen|char|chaar|paanch|\d+))?(?:[ ,]*(?:aur |and )?(?:order )?(?:place|confirm)(?: kar)?(?: (?:do|dena|dijiye|it))?)?[ .!]*"
        if m := re.fullmatch(more, t):  # "ek aur bana do, total teen, aur order place kar do"
            sum_ = items[0]["quantity"] + number_of(m["n"])
            return Change(counts={items[0]["dish_id"]: sum_}) if not m["all"] or number_of(m["all"]) == sum_ else None
    text = re.sub(r"(?i)(?<=[a-z]) (?=keep (?:the |my )?[a-z ]{3,40} (?:the )?same[ .!]*$)(?<! and )(?<!, )", ", ", text) if items else text  # "make it 2 prawn curry keep fish fry same"
    if items and (found := _one_edit(text, items)):
        return found
    if found := _change(text, items):
        return found
    theirs = _by_their_name(text, items) if items else None
    found = _change(theirs, items) if theirs else None
    return found if found and not found.text else None


def _change(text: str, items: list[dict]) -> Change | None:
    t = _LEAD.sub("", re.sub(r"\s+", " ", _ASIDE.sub(" ", normalize(text))).strip(" ,.;-"))
    if not items or len(t.split()) > 45 or "?" in t and not (_ADDRESSED.match(t) or _ADDRESSED.match(normalize(text))):
        return None
    t = re.sub(r"\btake (.{2,40}?) (?:out|off)\b", r"remove \1", re.sub(r"\bwithout (that|this|it|them)\b", r"remove \1", t))
    t = re.sub(r"\b\d+ (?:ki|ke) (?:jagah|badle|bajaye) (?:sirf |bas )?(\d+|ek|one|two|teen|three|four|char)\b(?! kam)", r"\1 total", t)  # "2 ki jagah 3"
    t = re.sub(r"[ ,]*\b\d+ (?:ki|ke) (?:jagah|badle|bajaye)(?= *(?:[.,!]|$))", " total", t)  # "4 kar de, 2 ki jagah"
    t = re.sub(r"\b(?:instead of|rather than|not) (?:the )?(?:just |only )?(?:\d+|one|two|three|four|five)\b(?! [@#a-z])", " total ", t)
    t = re.sub(r"(^|[,.] |\b(?:bhai|haan|yaar|ok|okay|please) )do aur\b", r"\g<1>2 more", t)  # "do aur rogan josh add kar do"
    t = re.sub(r"\b(?:and |but )?(?:just |only )?(?:still |keep )(?:just |only )?the (?:one|1|two|2|three|3) (?=[a-z@])", ", keep the ", t)  # "still just the one idli sambar"
    number = r"(\d+|one|two|three|four|five|six|ek|do|teen|char)"
    t = re.sub(rf"\b(?:reduce|cut|lower|bring|drop|increase|raise|bump|change|set|make) (?:down |up )?(?:the )?(?:quantity|number|count|amount) (?:of|for) (?:the |my )?([a-z ]+?) (?:down |up )?to {number}\b", r"make \1 \2 total", t)
    t = re.sub(rf"\b(?:reduce|cut|lower|bring|raise|increase|change) (?:the |my )?([a-z ]+?) (?:down |up )?to {number}\b(?! [a-z]+ (?:dosa|biryani|rice|curry|naan))", r"make \1 \2 total", t)
    t = re.sub(rf"\b(?:reduce|cut|lower|bring|drop|take|get) (?:it|that|this|them|those|these) (?:back )?(?:down )?to (?:just |only )?{number}\b(?! [@#a-z])", r"make it \1 total", t)
    if m := re.search(rf"\b{number} (less|fewer|more|kam)\b[ ,]*(?:so|which is|matlab|yaani)(?: (?:just|only|that'?s|it'?s|total))* {number}\b", t):  # "one less, so 2": if that adds up
        by, end = number_of(m[1]), number_of(m[3])
        if any(i["quantity"] + (by if m[2] == "more" else -by) == end for i in items):
            t = f"{t[:m.start()]}{m[3]} total{t[m.end():]}"
    if len(items) == 1:  # "five portions in total instead of four egg biryani"
        t = re.sub(rf"\b(?:instead of|rather than) {number} (?={re.escape(base(items[0]['name']))}\W*$)", " total ", t)
    marked = re.sub(r"(@\d+) (?:nahi|mat|hatao|hata do|rehne do)(?: chahiye)?[ ,]*(?:aur |balki )?(?:uski|iski|us ki|is ki) jagah", r"\1 ki jagah", _kinds(mark(t, items), items))
    if swapped := _swap(_without_chatter(marked), items):
        return swapped
    if not (signs := _signs(re.sub(r"\binstead\b", " ", t) if not re.search(r"\binstead of\b", t) else t, items)):
        return None
    if (m := re.fullmatch(r"(?:ONLY )?(\d+) @(\d+)(?: ONLY)?", signs)) and re.search(r"\b(?:now|only|just)\b", t) and 0 < int(m[1]) < items[int(m[2])]["quantity"]:
        return Change(counts={i["dish_id"]: int(m[1]) if n == int(m[2]) else i["quantity"] for n, i in enumerate(items)})  # "one pani puri now", with two in the cart
    if re.search(r"KEEP|ASIS", signs):  # "I need two lemon rice, keep the dosa the same": two of them, not two more
        signs = re.sub(r"(^|\| )(\d+ @\d+|@\d+ \d+)(?= \||$)", r"\1TOTAL \2", signs)
    now, only, verb, added, kept, did, last = [i["quantity"] for i in items], False, "", [], set(), False, 0 if len(items) == 1 else None
    then = now[:]
    for clause in signs.split("|"):
        words = clause.split()
        numbers = [int(w) for w in words if w.isdigit()]
        here = [int(w[1:]) for w in words if w[0] == "@"]
        new = [w[1:].replace("_", " ") for w in words if w[0] == "#"]
        has = {w for w in words if w.isupper() and w.isalpha()}
        if not words or has <= {"PLACE", "SAME"} and not (here or new or numbers):
            continue
        if has <= {"ONLY", "TOTAL"} and has and len(numbers) == 1 and not here and not new and did and last is not None and then[last] == numbers[0]:
            continue  # "one less, so just 2": the same said twice
        if "REST" in has:
            if here or new or numbers:
                return None
            only = True
            continue
        if not (has & {"DROP", "KEEP", "ASIS", "ADD", "MORE", "LESS", "TOTAL"}):
            if has & {"ONLY"} and here and not new and not numbers:
                has.add("KEEP")
            elif has & {"ONLY"} and verb == "DROP" and len(here) == len(numbers) == 1 and not new:  # "the vada out, only 3 lemon rice": those stay
                has.add("KEEP" if numbers[0] == items[here[0]]["quantity"] else "TOTAL")
            elif verb == "DROP" and len(new) == 1 and not here:
                has.add("ADD")  # "quinoa salad out, a grilled chicken bowl": that one in its place
            elif verb and (here or new):
                has.add(verb)  # "remove the dosa and the idli"
            elif here and not numbers and re.search(r"\| *$|^", clause) and "DROP" in signs and "OUT" not in has:
                return None
            else:
                return None
        if "SAMEDISH" in has and not here and not new:
            if last is None:
                return None
            here = [last]
        if len(numbers) > 1 or numbers and len(here) + len(new) > 1:
            return None
        n = numbers[0] if numbers else None
        if "DROP" in has:
            if "MORE" in has and n and not here and last is not None and not new and len(has) == 2:  # "drop 1 more"
                here, has = [last], has - {"MORE"}
            if has & {"KEEP", "ASIS", "ADD", "TOTAL", "LESS"} or new or not here or "MORE" in has and n:
                return None
            if "MORE" in words and re.search(r"\bdrop\b", t) and (n >= now[here[0]] or "PLACE" in signs):
                then[here[0]], did, verb = now[here[0]] + n, True, "ADD"  # "drop 1 more and send it": put one in
                continue
            for i in here:
                then[i] = 0 if n is None or n >= now[i] else now[i] - n
            verb, did = "DROP", True
        elif has & {"KEEP", "ASIS"}:
            if n and len(here) == 1 and n == now[here[0]]:
                n = None  # "just keep the two rava upma", of the two there are
            elif n and len(here) == 1 and only | ("ONLY" in has):
                now[here[0]] = then[here[0]] = n  # "only 2 of the fried rice, and the rest out"
                n, did = None, True
            if new or n and not (len(here) == 1 and n == now[here[0]]) or not here or has & {"MORE", "LESS", "TOTAL", "ADD"}:
                return None
            kept |= {*here}
            only |= "ONLY" in has
            verb = "KEEP"
        elif "LESS" in has:
            here = here or ([last] if last is not None else [])
            if new or len(here) != 1 or "MORE" in has:
                return None
            then[here[0]], did, verb = max(0, now[here[0]] - (n or 1)), True, "LESS"
        elif new:
            if len(new) > 1 or has & {"TOTAL"}:
                return None
            added.append((n or 1, new[0]))
            verb = "ADD"
        else:
            here = here or ([last] if last is not None else [])
            if len(here) != 1 or not n and "MORE" not in has:
                return None
            total = "TOTAL" in has and "MORE" not in has
            then[here[0]], did = n if total else now[here[0]] + (n or 1), True
            verb = "TOTAL" if total else "ADD"
        last = here[0] if len(here) == 1 else last
    if any(then[i] != now[i] for i in kept):
        return None  # "drop the dosa, keep the dosa"
    out = [i for i, k in enumerate(then) if not k]
    if len(added) == 1 and len(out) == 1 and then == [0 if i == out[0] else k for i, k in enumerate(now)] and added[0][0] in (1, now[out[0]]) and not only:
        return Change(text=f"replace {base(items[out[0]]['name'])} with {added[0][1]}")
    if added:
        return Change(text=f"add {added[0][0]} {added[0][1]}") if len(added) == 1 and not did and not only else None
    if only and not kept:
        return None
    if kept and (only or not did):  # "keep the biryani" alone, with two dishes there, means the other goes
        if len(kept) == len(items) or not only and not did and "ASIS" in signs:
            return Change(counts={i["dish_id"]: i["quantity"] for i in items})
        then = [n if k in kept else 0 for k, n in enumerate(then)]
        did = True
    return Change(counts={i["dish_id"]: n for i, n in zip(items, then, strict=True)}) if did or "SAME" in signs else None


# --- before there is a cart -------------------------------------------------------------------------------------------

_PRICE = re.compile(r"\b(?:[kq](?:i|ee?)mat|how much|price|prices|priced|cost|costs|costing|rate|charges?|kitn[aei] (?:ka|ki|ke|me|mein|hai|ho\w*|pad\w*|lag\w*|rupa\w*|paise)|kitn[ei]|kitna (?:h|he)\b|kitna(?= *[?.!]*$)|daam|kya (?:rate|bhaav|bhav))\b")
_CHEAPER_OF = re.compile(r"\b(?:cheaper|cheapest|sasta|sasti|saste|less expensive|costs? less|lower price|lower in price|easier on (?:the|my) (?:wallet|pocket)|kam (?:daam|price|paise)|(?:more )?affordable|budget[- ]friendly)\b")
_ASKING = re.compile(r"\?|\b(?:which|what|tell me|let me know|wondering|check|know|kaun\w*|batao|bata\w*|between|compare|curious|konsa|konsi|kya (?:rate|bhaav|bhav|price|daam))\b")
_WITHOUT_ORDERING = re.compile(r"(?:,| but| and)? *\b(?:(?:i'm |i am |main )?(?:not|don't|do not|no need to|without)\b[^.,!?]{0,25}\b(?:order\w*|buy\w*|mangwa\w*|manga\w*)|(?:abhi )?order (?:nahi|mat|not)\b[^.,!?]*|just (?:asking|curious|checking|wondering)|(?:just|sirf|bas) (?:pooch|puch)\w*[^.,!?]*)(?: (?:it|anything|yet|now|right|just|abhi|kuch|karna|hai))*")
_FOR_THEM = "wife husband mother mom mum mummy maa dad father papa brother sister friend dost doston flatmate roommate roomie roomy ma mata mataji pitaji partner patni pati girlfriend boyfriend colleague cousin son daughter gf bf biwi bestie buddy mummy papa bhabhi didi aunty uncle nani dadi granny grandma grandpa wive hubby spouse saas sasur nana dada bhabi bhaiya fiance fiancee buddy neighbour neighbor boss".split()


def asks_price(text: str) -> str | None:
    """"Just wanted to check what a Veg Manchurian costs": the question alone, so that nothing lands in a cart."""
    t = _WITHOUT_ORDERING.sub(" ", _ASIDE.sub(" ", normalize(text)))
    names = list(dict.fromkeys(re.findall(r"#(\S+)", mark(t, []))))
    names = [n.replace("_", " ") for n in names]
    if len(names) == 2 and _CHEAPER_OF.search(t) and _ASKING.search(t):
        return f"which is cheaper, {names[0]} or {names[1]}?"
    if len(names) == 1 and _PRICE.search(t) and (_ASKING.search(t) or re.search(r"\bhow much\b|\bcosts?\b|\bkitn", t)) and not re.search(r"\b(?:lowest|best|cheapest|good (?:price|rate|deal|value)|reasonable|under|below|within|less than|max|budget|upto|up to|if)\b|\d", t):
        return f"how much is {names[0]}?"
    return None


_LEAVE_REST = re.compile(r"[ ,.;-]*\b(?:and |but )?no (?:other |more )?changes?(?: (?:needed|required|to (?:the|my) order|otherwise|please|at all))*[ .!]*$|[ ,.;-]*(?:\b(?:and|but|just|please|also|lekin|bas)[ ,]+)*\b(?:(?:i (?:really )?)?(?:don'?t|do not) (?:want|need|wish|mean) (?:you )?to (?:change|touch|alter|modify)|(?:without|not) (?:changing|touching|altering|modifying)|(?:don'?t|do not|no need to) (?:change|touch|alter|modify)|keep(?:ing)?|leave|leaving) "
                         r"(?:anything|everything|any (?:of the )?items?|the (?:order|cart|items|rest)|my (?:order|cart|items))(?: else)?(?: (?:in|on|about) (?:the |my )?(?:cart|order|it))?(?: (?:the same|same|unchanged|as (?:it )?is|as they are|alone|though|tho|please|yet|now))*[ .!]*"
                         r"|[ ,.;-]*\b(?:kuch (?:bhi )?(?:change|badal\w*) (?:mat|nahi|na) ?(?:kar\w*|karo|karna)?|baaki sab (?:same|waisa hi|waise hi) ?(?:rakho|rakhna|rehne do|hi)?)\b[ .!]*")
_HEAT = re.compile(r"\bhow (?:spicy|hot)\b(?! can| do you)|\bkitn[aei] (?:teekh\w*|tikh\w*|spicy|mirch\w*|hot)\b|\bspic(?:e|iness) (?:level|rating)\b|\b(?:is|are) (?:it|they|this|that|these) (?:going to be |gonna be )?(?:very |too |really |super |that |quite |a bit |kinda )*(?:spicy|hot)\b")
_SUM = re.compile(r"\b(?:grand |final |full |whole )?(?:total|bill)\b(?! (?:se|kam|zyada|too|under))|\bhow much (?:is|does|will|would) (?:it|this|that|everything|all(?: of (?:it|this|that))?|the (?:whole )?(?:order|thing|lot|cart)|my (?:order|cart))\b|\bhow much (?:do i|will i|am i) (?:owe|pay\w*|need to pay)\b|\bkitn[aei] (?:hua|hue|huye|ban\w*|paisa|paise|dena)\b")
_CHANGES = re.compile(r"\b(?:make|less|more|not|no|mild\w*|add|remove|under|below|within|over|split|half|cheaper|reduce|instead|change|if|order (?:it|me|a|one)|place|confirm|yes|spicier|something|any|which|without|jain|veg)\b|\d")


def asks_about_it(text: str) -> str | None:
    """"I was wondering how spicy it is, without changing anything else": "how spicy is it?". Of a dish they name, or of the order."""
    t = _WITHOUT_ORDERING.sub(" ", _LEAVE_REST.sub(" ", _ASIDE.sub(" ", normalize(text))))
    if len(foods := {w for w in re.findall(r"[a-z]+", re.sub(r"\bspicy\b", " ", t)) if is_food_word(stem(w))}) == 1 and "#" not in mark(t, []):
        t = re.sub(rf"\b(?:this|that|the|my) {foods.pop()}\b", "it", t)  # "how spicy this dosa is"
    if _SUM.search(t) or _HEAT.search(t):  # "what does the total come to for the two dal makhani": they are in the cart
        t = re.sub(r"\b(?:for|of) (?:the|my|these|those) (?:(?:\d+|one|two|three|four|five|six) )?#\S+(?: (?:and|aur) (?:(?:\d+|one|two|three|four|five|six) )?#\S+)*", " ", mark(t, []))
    if len(t.split()) > 30 or _CHANGES.search(t) or re.search(r"\bhow (?:much|spicy|hot)\b", t) is None and not (_ASKING.search(t) or re.search(r"\bkitn", t)):
        return None
    names = [n.replace("_", " ") for n in dict.fromkeys(re.findall(r"#(\S+)", mark(t, [])))]
    heat, total = _HEAT.search(t), _SUM.search(t)
    if bool(heat) == bool(total) or len(names) > 1 or total and names:
        return None
    if not names and any(map(is_food_word, re.findall(r"[a-z]+", re.sub(r"\b(?:spicy|hot|food|masaledar)\b", " ", t)))):
        return None
    return (f"how spicy is {names[0]}?" if names else "how spicy is it?") if heat else "what's my total?"


_POLITE = re.compile(r"[ ,]*\bif (?:that'?s |it'?s |it is |that is )(?:ok|okay|fine|possible|alright|not (?:too much|a) (?:of a )?(?:trouble|bother|problem|hassle))(?: with you)?\b,?|\bif you (?:don'?t mind|do not mind|please)\b,?")


def said_alone(text: str) -> str:
    """The message without "keep everything else the same", which is what happens anyway."""
    rest = _LEAVE_REST.sub(" ", _POLITE.sub(" ", normalize(text))).strip(" ,;-")
    return rest if len(rest.split()) >= 3 and rest != normalize(text).strip(" ,;-") else text


_TOO_DEAR = re.compile(r"\b(?:cheaper|sasta|sasti|saste|budget[- ]?friendly|affordable|(?:too|so|bit|very|quite|kaafi|bahut|itna) (?:\w+ )?(?:costly|expensive|pricey|mehe?nga|dear)|less expensive|less costly|more affordable|lower price\w*|kam (?:daam|price|paise))\b")


def wants_cheaper(text: str, items: list[dict] | None = None) -> bool:
    """"Too costly, give cheaper thing instead": something cheaper, and nothing else is said, no limit either."""
    from . import understand  # which itself reads with this module

    t = normalize(text)
    if items and len(items) == 1:  # "something cheaper instead of the rasmalai", the only dish there
        t = re.sub(r"\b(?:instead|in place) of (?:the |this |that |my |these |those )?@0", " ", mark(t, items)).strip()
    t = re.sub(r"\bwhat(?:'s| is| else is)? (?=cheaper instead\b)", "something ", t)
    return bool(_TOO_DEAR.search(t)) and not understand.read(t).has_limits and len(t.split()) <= 25 and "#" not in mark(t, []) and not (
        re.search(r"\d|\b(?:or|not|no|if|under|below|than|faster|quicker|spicy|mild|veg|without|half|what|which|place|restaurant|elsewhere|allerg\w*|else)\b", t) or any(map(is_food_word, re.findall(r"[a-z]+", t))))


_ILL = re.compile(r"\b(?:allerg\w*|react\w*|sick|ill|doctor|hospital\w*|pregnan\w*|diabet\w*|fasting|vrat|not|no|never|without|hate|avoid|can't|don't|won't|nahi|mat|unless|if|or|under|below|less|more|spicy|mild|cheap\w*)\b")


_A_WISH = re.compile(r"[?]|\b(?:can|could|will|would|please|you|u|we|us|our|they|them|people|everyone|guests?|family|kids?|eat\w*|with|need|ask\w*|tell|make sure|include|extra|deliver\w*|gift|wrap\w*|pack\w*|"
                     r"kar|karo|kardo|do|dena|dijiye|chahiye|bhej\w*|usual|last|same|surprise|anything|something|whatever|cheers?|coupon|discount|offer|tip|cash|card|upi)\b")


_A_STORY = re.compile(r"\b(?:coming up|ahead of me|(?:busy|hectic|long|rough|crazy) (?:day|morning|evening|night|week)|getting|late|tired|exhausted|change of plans?|i'm|i am|i've|i have|i just|it's|it is|is|was|are|were|been|had|has|got home|feeling|hoon|hun|hu|raha|rahi|hai|tha|thi|gaya|gayi)\b")


def _without_chatter(t: str) -> str:
    """Without what they say about their day: a part with no dish, food, number or limit in it, nothing that rules anything out, and nothing asked of anybody."""
    parts = re.split(r"((?<=[.!?])\s+|\s*,\s+|\s*[—–]\s*|\s+(?:so(?! far\b)|but|because|since)\s+)", t)
    parts[::2] = [re.sub(r"\bjust (?=(?:got|reached|came|finished|woke) )", "", p) for p in parts[::2]]
    keep = [p for p in parts[::2] if not re.fullmatch(r"(?:i |hey |so )*(?:got|reached|came|back)(?: back)? (?:home |back )?(?:from|to|at)? ?(?:college|work|office|school|the gym|gym|class|tuition|home|a trip)", p.strip()) and (not _A_STORY.search(p) or re.search(r"[@#\d]|\b(?:ek|one) (?:aur|more)\b", p) or _ILL.search(p) or _A_WISH.search(p) or _somebody(p) or any(rx.search(p) for sign, rx in _SIGNS if sign not in ("SAMEDISH", "OUT", "ONLY", "MORE")) or any(
        is_food_word(stem(w)) or sounds_like_food(stem(w)) for w in re.findall(r"[a-z]+", p) if w not in _FRIENDLY and not w.endswith("ing")))]
    return " , ".join(p.strip() for p in keep if p.strip())


_MONEY = r"(?:₹|rs\.? ?|inr |rupees )?(\d{2,5}) ?(?:rs|rupees|rupaye|rupee|bucks|inr)?\b\.?"
_LIMIT = re.compile(rf"[ ,]*\b(?:(?:and|but|also|please|dekhna|just|make sure|ensure|bas) )*(?:(?:keep|keeping) (?:it|the total|the bill|everything|that) )?(?:it |that )?(?:(?:the )?(?:total|altogether|overall|bill|sab|kul) )?(?:is |it's |should be |must be |has to be |stays? |comes? )?"
                    rf"(?:(?:under|below|within|at most|at max|max(?:imum)?(?: of)?|up ?to|(?:not|no) more than|less than) {_MONEY}(?: (?:altogether|in total|total|overall|max|tops|for (?:all|everything|both)|or less))*"
                    rf"|{_MONEY} (?:se (?:zyada|jyada|upar) (?:na|nahi|mat)(?: (?:ho|hona|chahiye|jaye|kisi|tarah|bas))*|ke (?:andar|under|neeche|ander)(?: (?:hi|mein|me|ho|hona|rakhna|chahiye))*|se (?:kam|neeche)(?: (?:mein|me|ho|hona|chahiye))*))")
_MILD = re.compile(r"[ ,]*\b(?:(?:and |but |please )*(?:could |can |would |will )(?:you|u) (?:please )?(?:keep|make) (?:it|that|them) (?:mild|less spicy|not (?:too )?spicy)(?:,? please)?\s*\??|(?:and |but |also |please )*(?:make sure |ensure )?(?:(?:it|they|it's|that|they're)(?: is| are| should be|'s)? )?(?:must |should )?(?:be )?(?:not|na|less|kam|non|no)[ -]?(?:too |so |very |that |at all )?(?:spicy|teekh?[ai]|tikh[ai]|spice|hot)(?: (?:at all|please|ho|hona|chahiye|wala|wali))*|mild(?:ly spiced| wala| wali| one)?|(?:(?:bas |par |lekin )?(?:yeh hai ki |itna ki )?(?:mujhe |mereko )?)(?:spicy|mirchi?|teekh?[ai]) (?:bilkul |zyada )?(?:nahi|na|mat|kam)(?: (?:ho|hona|chahiye|karna|pasand|khat\w*))*)\b")


_TAKEN_BACK = re.compile(r"[ .,;–—-]*\b(?:(?<=[.,;–—-] )no(?= ?,)|(?:oh |no |oops |actually )*(?:wait|sorry|i mean|i meant|scratch that|correction|oops)(?:[ ,.;-]+(?:no|sorry|wait|actually|i mean|i meant))*)\b[ .,;–—-]*(?:make (?:that|it) |that'?s |let'?s make (?:that|it) )?")


def _second_go(t: str) -> str:
    """"1 pani puri... wait, make that a pani puri": the order is what they said last, if that names all they named before."""
    parts = _TAKEN_BACK.split(t)
    if len(parts) != 2 or "#" not in parts[1]:
        return t
    kept = t if "#" not in parts[0] or re.match(r"(?:\W|and|aur)*(?:also|add|plus|bhi)\b", parts[1]) else ""  # "2 rogan josh, sorry 1 dal makhani": not for this code to settle
    before, after = parts
    names = [{*re.findall(r"#[a-z_]+", p)} for p in parts]
    counted = [len(re.findall(r"\b(?:\d+|" + "|".join(_NUMBERS) + r"|a)\b", re.sub(r"#\S+", " ", p))) for p in parts]
    if len(names[1]) == 1 and len(names[0]) < 2 and not counted[1] and counted[0] == 1 and (n := re.search(r"(?<![\w#])(?:\d+|" + "|".join(_NUMBERS) + r")\b", before)) and not re.search(r"\b(?:and|aur|plus)\b", before) and (
            names[0] or len([w for w in re.findall(r"[a-z]+", before) if w not in _FRIENDLY and w not in _NUMBERS]) < 3):
        return f"{n[0]} {after.strip()}"  # "2 fruit salad... I mean fruit custard": two of those
    if not names[0] <= names[1] or counted[1] < len(names[1]) or counted[0] > counted[1]:
        return kept
    wrong = [w for w in re.findall(r"[a-z]+", re.sub(r"#\S+", " ", before)) if w not in _FRIENDLY and w not in _NUMBERS]
    right = {w for n in names[1] for w in n[1:].split("_")}
    if len(wrong) > 3 or not names[0] and not any(SequenceMatcher(None, w, r).ratio() >= 0.7 for w in wrong for r in right):
        return kept
    return re.sub(r"\ba (?=#)", "1 ", after)


_MEANT = re.compile(r"(#\S+)[ .,;–—-]*\b(?:i mean|i meant)\b[ ,]*([a-z]+(?: [a-z]+)??)(?= (?:and|aur|plus|please)\b| *[.,!]| *$)")


_MEATY = "(?:chicken|mutton|egg|fish|prawn|crab|keema)"


def opening(text: str) -> str | None:
    """"Need 2 aloo paratha 2 rogan josh fast" -> "2 aloo paratha and 2 rogan josh". Only dishes that are sold, and every word accounted for."""
    t = _MEANT.sub(lambda m: m[1] if {*map(meant, m[2].split())} - {"the", "a"} <= {*map(meant, m[1][1:].split("_"))} else m[0], mark(_ASIDE.sub(" ", _second_go(mark(normalize(text), []))), []))
    if "#" not in t and _OTHERS_VEG.search(t):  # "one chicken biryani for me": no menu calls it just that
        t = re.sub(rf"\b({_MEATY}) (biryani|curry|masala|fry|rice|roll|noodles?|tikka)\b", r"#\1_\2", t)
    t = re.sub(rf"(#\S+) ?, ?({'|'.join(w for w in _NUMBERS if len(w) > 2)}|\d{{1,2}})(?= *(?:,|\.|$))", r"\2 \1", t)  # "peanut chikki, four, no spice"
    if t.count("#") < 1 or len(t.split()) > 60:
        return None
    t = re.sub(r"(^|[,.] |\b(?:bhai|haan|yaar|ok|okay|please) )do aur (?=#)", r"\g<1>2 also ", t)
    if re.fullmatch(r"(?:just |only )?(?:\d+|one|two|three|ek) #\S+ now(?: (?:thanks|please|yaar|bro))*[ .!]*", t):
        return None  # "one pani puri now", with three in the cart, is one: not to be cut down to "1 pani puri"
    t = re.sub(r"\bplace (?:an?|my) (?:new |fresh )?order (?:for|of)\b", "order", t)
    t = re.sub(r"^((?:[a-z']+ ){0,3})(#\S+) do (?=(?:order|chahiye|chahie|mangwa\w*|manga\w*|lena|leni)\b)", r"\g<1>2 \2 ", t)  # "dabeli do order karna hai"
    if (m := re.fullmatch(r"(?:[a-z']+ ){0,4}(?:1|one|ek) (#\S+) (?:and|aur|plus|&) (?:(?:a|one|1|ek|some) )?(?:veg|vegetarian|veggie) (?:dish|item|thing|one|option|main)(?: please)?[ .!]*", t)) and dish_kind(m[1][1:].replace("_", " ")) == "nonveg":
        return f"one {m[1][1:].replace('_', ' ')} for me and something veg for my wife"  # "one chettinad chicken and a veg dish"
    if _OTHERS_VEG.search(t) and (theirs := _for_two(t)):
        return theirs
    mild = ""
    if _MILD.search(t):  # "4 mild butter chicken": four, whatever stands between
        t, mild = _MILD.sub(" ", t), ", not spicy"
    if (m := _LIMIT.search(t)) and len(_LIMIT.findall(t)) == 1:
        t, mild = _LIMIT.sub(" ", t), f"{mild}, under {m[1] or m[2]} rupees"
    t = re.sub(r"(#\S+)[ ,]+(\d+|two|three|four) of (?:them|those|it|these)\b", r"\2 \1", t)
    t = re.sub(r"\bdo (?=(?:plates?|packets?|portions?) |#)", "2 ", _without_chatter(t))
    if _somebody(t):
        return None
    if re.search(r"\d", t):  # "the same order as last time, 1 aloo paratha and 1 jeera rice": they say what it was
        t = re.sub(r"\b(?:wahi|wohi|purana|pehle|pichhl\w*|dobara|same|again|as|previous|last|time|baar|jaisa|jaise|before|earlier)\b", " ", t)
    said, n, got = [], None, []
    for w in re.findall(r"#\S+|[\w'-]+|[^\w\s]", t):
        if w[0] == "#":
            got.append([n or 1, w[1:].replace("_", " ")])
            n = None
        elif w.isdigit() or w in _NUMBERS and w not in ("one", "ek"):
            if n:
                return None
            n = int(_NUMBERS.get(w, w))
        elif w in ("one", "ek"):
            n = n or 1
        elif w not in _FRIENDLY and w not in ",.!;&:-–—?" and w not in ("add", "aur", "plus", "together", "both", "saath", "ek", "along", "also", "some", "just"):
            said.append(w)
    if len({name for _, name in got}) == 1 and len(got) == 2 and {*said} <= {"wait", "mean", "normal", "actually"}:  # "4 peanut chikki, oh wait, I mean normal peanut chikki"
        got, said = [[got[1][0] if got[1][0] > 1 else got[0][0], got[0][1]]], []
        t = re.sub(r"\bjust\b", " ", t)
    if said or n and n > 1 or re.search(r"\bjust (?!get|order|want|send|need|give)|\bonly\b", t) or len({name for _, name in got}) != len(got) or "?" in t and not (_ADDRESSED.match(t.strip()) or re.match(r"(?:\W|hey|hi|hello|um+|uh+|so|ok|okay|yo)*i(?:'ll| will|'d like| would like| want| need)\b", normalize(text))):
        return None
    more = "add " if re.search(r"\b(?:add|also|too|bhi|as well|along)\b", t) else ""
    if mild and len(got) != 1:
        return None
    return more + " and ".join(f"{k} {name}" for k, name in got) + mild


_OTHERS_VEG = re.compile(r"\b(?:veg|vegetarian|veggie|vegetarians|vegan|s?hakaa?haa?ri|sh?aa?kaa?haa?ri|pure veg|strict veg|eats? only veg|(?:does ?n[o']t|don'?t|do not|never) (?:eat |have |touch )(?:any )?(?:meat|non[ -]?veg)|meat[- ]free)\b")


def _somebody(t: str) -> bool:
    """Is another person spoken of? The dishes are left out of it: "paneer" is not a "partner"."""
    return any(_a_person(w) for w in re.findall(r"[a-z]+", re.sub(r"[#@]\S+", " ", t)))


def _a_person(word: str) -> bool:
    return any(w == word or len(w) > 4 and len(word) > 4 and w[0] == word[0] and SequenceMatcher(None, w, word).ratio() >= 0.75 for w in _FOR_THEM) or word in ("wief", "her", "him")


def _for_two(t: str) -> str | None:
    """"One Kung Pao Chicken for me and some veg food for my flatmate": one dish each. The dish they name has meat in it, so the diet is the other one's."""
    names = [n.replace("_", " ") for n in dict.fromkeys(re.findall(r"#(\S+)", t))]
    if not 0 < len(names) < 3 or not _somebody(t):
        return None
    if re.search(r"\b(?:allerg\w*|jain|under|below|within|without|both of us|we are|we're|i am (?:a )?(?:pure )?veg\w*|i'm (?:a )?(?:pure )?veg\w*|instead|or|(?:[2-9]|two|three|four) )\b", t):
        return None
    meat = [n for n in names if dish_kind(n) in ("nonveg", "egg") or re.match(_MEATY, n)]
    if len(meat) != 1:
        return None
    if len(names) == 2:
        return f"1 {names[0]} and 1 {names[1]}"
    return f"one {names[0]} for me and something {'vegan' if re.search(r'\bvegan\b', t) else 'veg'} for my wife"


def without_dishes(marked: str) -> str:
    """"Cancel the 2 #dal_makhani order", without the dishes."""
    return re.sub(r"\s+", " ", re.sub(rf"(?: (?:for|of|with))?(?: (?:the|my|that))?(?: (?:{_N}|a|an))? #\S+(?: ?(?:,|and|aur|&)(?: (?:the|my))?(?: (?:{_N}|a|an))? #\S+)*", " ", marked))


def number_of(word: str) -> int:
    return int(word) if word.isdigit() else 2 if word == "do" else _NUMBERS[word]


_EATS_VEG, _EATS_MEAT = {"veg", "vegetarian", "vegetarians", "veggie", "shakahari", "paneer"}, {"nonveg", "meat", "chicken", "mutton", "meaty", "carnivores"}


def veg_and_meat(text: str) -> tuple[int, int] | None:
    """"4 biryani, 2 veg and the other 2 chicken": how many of each. The number of a kind stands before it, or is what is left of all."""
    t = re.sub(r"\bnon[ -]?veg\w*", "nonveg", normalize(text))
    t = re.sub(r"\bdo (?=(?:log |plates? )?(?:sirf |only |pure )?(?:veg|vegetarian|nonveg|meat|chicken|mutton)\b)", "2 ", t)
    t = re.sub(r"\b(?:sirf|only|just|pure|strictly|bas) (?=(?:veg|vegetarian|vegetarians|nonveg|meat)\b)", "", t)  # "do sirf vegetarian"
    t = re.sub(r"\b(?:one|1) (?:plate )?each[ ,.;]+(?=(?:\d|two|three|four|five) )", "", t)  # "for four, one plate each, two veg and two meat"
    t = re.sub(r"\b(biryanis?|fried rice) for (?:two|2)(?: people)?[ ,]+(?:one|1) (?:plate )?each[ ,]+(?:of )?(?=(?:veg|nonveg|meat|chicken|mutton) (?:and|aur|&) )", r"one \1 each ", t)
    if m := re.fullmatch(r"(?:\w+ ){0,4}?(1|one|ek|2|two|do|3|three|teen) (?:plates? (?:of )?)?(?:biryanis?|fried rice) (?:each|of each|har ek)[ ,:-]*(?:of |for )?(?:veg|nonveg|meat|chicken|mutton) (?:and|aur|&) (?:veg|nonveg|meat|chicken|mutton)(?: please| ones?)?[ .!]*", t):
        kinds = {("veg" if w == "veg" else "meat") for w in re.findall(r"\b(?:veg|nonveg|meat|chicken|mutton)\b", t)}  # "one biryani each, veg and meat"
        return (number_of(m[1]),) * 2 if len(kinds) == 2 else None
    words = re.findall(r"[a-z']+|\d+|[,.;]", re.sub(r"\b(?:eats?|eating|does ?n[o']t eat|don'?t eat|do not eat) (?=meat)", lambda m: "nonveg " if "n" not in m[0] else "veg ", t))
    number = lambda w: int(w) if w.isdigit() else _NUMBERS.get(w)  # noqa: E731
    total, near, found = None, None, {}
    for k, w in enumerate(words):
        if n := number(w):
            after = words[k + 1:k + 4]
            if after[:1] and after[0] in ("people", "log", "logon", "persons", "friends", "plates", "plate", "of", "biryani", "biryanis", "fried") and not {*after} & (_EATS_VEG | _EATS_MEAT):
                total = max(total or 0, n)
            near = n if w not in ("do",) or after[:1] and after[0] in _EATS_VEG | _EATS_MEAT | {"plate", "log"} else near
        elif w in _EATS_VEG or w in _EATS_MEAT:
            kind = "veg" if w in _EATS_VEG else "meat"
            if near and kind not in found:
                found[kind], near = near, None
        elif w in ".;":
            near = None
    if len(found) == 1 and total and re.search(r"\b(?:rest|others?|remaining|baa?ki|everyone else)\b", t) and {*words} & _EATS_VEG and {*words} & _EATS_MEAT:
        have = next(iter(found))
        found["meat" if have == "veg" else "veg"] = total - found[have]
    if len(found) != 2 or min(found.values()) < 1 or sum(found.values()) > 20 or total and total not in (sum(found.values()), *found.values()):
        return None
    return found["veg"], found["meat"]


def fresh_start(before: str, after: str) -> str:
    """"Order veg biryani no wait, make it one veg biryani and one chicken biryani": the second half says it all again, so it is the order."""
    foods = lambda t: {stem(w) for w in re.findall(r"[a-z]+", t) if is_food_word(stem(w))}  # noqa: E731
    first, second = foods(before), foods(after)
    if not first or not first <= second or len(re.findall(r"\d|\b(?:one|two|three|four|ek)\b", after)) < 2:
        return ""
    return re.sub(r"^(?:(?:make (?:it|that|them)|i want|i mean|i'?ll have|get me|give me|just)\s+)+", "", after.strip())
