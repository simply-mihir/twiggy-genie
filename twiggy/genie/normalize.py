"""Puts a message into one form before anything reads it: lower case, Latin letters, digits for amounts.

'₹1.5k' and 'dedh hazaar' become 1500, and 'मूंगफली से एलर्जी' becomes 'moongfali se allergy', so that every rule
in understand.py is written once and holds for all of them.
"""

import functools
import re
import unicodedata

# Words whose meaning matters. Anything else in Devanagari is spelled out letter by letter, so an allergy we
# have no word for is still noticed.
_HINDI_WORDS = """
हाँ haan|हां haan|हा haan|हाँजी haanji|हांजी haanji|जी ji|ठीक theek|सही sahi|पक्का pakka|बिल्कुल bilkul|नहीं nahi|नही nahi|ना na|न na|मत mat
कर kar|करो karo|करदो kardo|दो do|दे de|देना dena|दीजिए dijiye|दीजिये dijiye|कीजिए kijiye|कीजिये kijiye|भेज bhej|बना bana|रहने rehne
ऑर्डर order|आर्डर order|ओर्डर order|रद्द cancel|कैंसल cancel|कैंसिल cancel|कन्फर्म confirm|कार्ट cart|दिखाओ show|दिखाइए show|हटाओ hata|हटा hata|बदलो badal|बदल badal
बिरयानी biryani|बिरियानी biryani|चिकन chicken|मुर्गा chicken|मुर्ग chicken|मटन mutton|पनीर paneer|अंडा anda|अंडे anda|अण्डा anda|मछली machli|झींगा jhinga|झींगे jhinga
केकड़ा crab|चावल rice|राइस rice|फ्राइड fried|दाल dal|मखनी makhani|डोसा dosa|दोसा dosa|इडली idli|सांभर sambar|सांबर sambar|वड़ा vada|बड़ा vada|पाव pav|भाजी bhaji
थाली thali|खिचड़ी khichdi|पराठा paratha|परांठा paratha|पूरी puri|पुरी puri|पानी pani|छोले chole|भटूरे bhature|नूडल्स noodles|नूडल noodles|मंचूरियन manchurian
सलाद salad|मिठाई dessert|मीठा dessert|डेजर्ट dessert|गुलाब gulab|जामुन jamun|रसमलाई rasmalai|मसाला masala|करी curry|चाट chaat|भेल bhel|ब्राउनी brownie|बटर butter|रोल roll
मूंगफली moongfali|मूँगफली moongfali|दूध doodh|डेयरी dairy|नट्स nuts|मेवे nuts|काजू kaju|बादाम badam|पिस्ता pistachio|अखरोट walnut|गेहूं wheat|गेहूँ wheat|मैदा maida
आटा atta|ग्लूटेन gluten|सोया soya|मक्खन butter|घी ghee|दही curd|सीफूड seafood|तिल sesame|सरसों mustard|प्याज onion|लहसुन garlic|मशरूम mushroom
एलर्जी allergy|अलर्जी allergy|ऐलर्जी allergy|एलर्जिक allergic|शाकाहारी vegetarian|शुद्ध shudh|वेज veg|वेजिटेरियन vegetarian|जैन jain|मांसाहारी non-veg|नॉनवेज non-veg|मांस meat
के ke|का ka|की ki|को ko|से se|में mein|है hai|हूँ hoon|हूं hoon|और aur|या ya|भी bhi|अंदर andar|कम kam|बजट budget|रुपये rupees|रुपए rupees|रुपया rupees|रूपये rupees
मिनट minute|घंटा ghanta|घंटे ghante|सौ sau|हजार hazaar|एक ek|तीन teen|चार chaar|पांच paanch|पाँच paanch|छह chhe|छः chhe|सात saat|आठ aath|नौ nau|दस das|डेढ़ dedh|ढाई dhai
मुझे mujhe|मेरा mera|मेरी meri|मेरे mere|हमें humein|चाहिए chahiye|चाहिये chahiye|कुछ kuch|तीखा teekha|तीखी teekhi|मसालेदार masaledar|मिर्च mirch|बिना bina|बगैर bagair
लिए liye|अच्छा accha|अच्छी acchi|खाना khana|सस्ता sasta|जल्दी jaldi|कहाँ kahan|कहां kahan|पहला first|पहली first|पहले first|दूसरा second|दूसरी second|तीसरा third|तीसरी third
अभी abhi|बाद baad|सब sab|सिर्फ sirf|बस bas|आज aaj|कल kal|रात raat|शाम shaam|सुबह subah|दोपहर dopahar|भूख bhook|लगी lagi|लगा laga|रही rahi|रहा raha|खाता khata|खाती khati|खाते khate
चलेगा chalega|चलेगी chalegi|ज्यादा zyada|ज़्यादा zyada|थोड़ा thoda|बहुत bahut|फिर phir|वही wahi|पिछली pichli|पिछला pichla|बार baar|जगह jagah|कितना kitna|कितने kitne|कब kab|क्या kya|कौन kaun
रुको ruko|मंगवा mangwa|मँगवा mangwa|खिला khila|खिलाओ khila|पिला pila|परिवार family|बच्चे bachche|बच्चों bachchon|बेटे bete|बेटी beti|पत्नी wife|पति husband|दोस्त dost|साथ saath|तक tak|पास paas|पर par|इस is|उस us
वाला wala|वाली wali|मौसम mausam|बारिश baarish|लोग log|लोगों logon|प्लेट plate|हल्का light|मैं main|यह yeh|ये yeh
"""


def _bare(word: str) -> str:
    return unicodedata.normalize("NFKC", word).replace("\u093c", "")  # the dot below, which people leave out


_HINDI = {_bare(k): v for k, v in (pair.split() for pair in re.split(r"[|\n]+", _HINDI_WORDS.strip()))}
_CONSONANTS = dict(zip("कखगघङचछजझञटठडढणतथदधनपफबभमयरलवशषसहळ", (
    "k kh g gh n ch chh j jh n t th d dh n t th d dh n p ph b bh m y r l v sh sh s h l").split(), strict=True))
_VOWELS = dict(zip("अआइईउऊऋएऐओऔऑऍ", "a aa i ee u oo ri e ai o au o a".split(), strict=True))
_SIGNS = dict(zip("ािीुूृेैोौॉॅ", "aa i ee u oo ri e ai o au o a".split(), strict=True)) | {"ं": "n", "ँ": "n", "ः": "h", "्": ""}


def _spell(word: str) -> str:
    out = ""
    for i, c in enumerate(word):
        after = word[i + 1:i + 2]
        if c in _CONSONANTS:
            out += _CONSONANTS[c] + ("a" if after and (after in _CONSONANTS or after in "ंँ") else "")
        else:
            out += _VOWELS.get(c) or _SIGNS.get(c, "")
    return out


_GIVE = r"(कर|दे|भेज|बना|ला|हटा|मंगवा|मँगवा|मंगा|रख|बता|दिखा|बदल)"  # 'कर दो' is a request, 'दो डोसा' is two


def _hindi(text: str) -> str:
    if not re.search(r"[\u0900-\u097f]", text):
        return text
    text = _bare(text).replace("।", ". ")
    text = re.sub(rf"(?<![\u0900-\u097f]){_GIVE}\s*दो(?![\u0900-\u097f])", r"\1 do ", text)
    text = re.sub(r"(?<![\u0900-\u097f])दो(?![\u0900-\u097f])", " 2 ", text)
    return re.sub(r"[\u0900-\u0965\u0970-\u097f]+", lambda m: f" {_HINDI.get(m.group(0)) or _known(_spell(m.group(0)))} ", text)


def _known(spelled: str) -> str:
    return _BY_CONSONANTS.get(re.sub(r"(?<!^)a", "", _sound(spelled)), spelled)


_UNITS = dict(one=1, two=2, three=3, four=4, five=5, six=6, seven=7, eight=8, nine=9, ten=10, eleven=11, twelve=12, thirteen=13, fourteen=14, fifteen=15, sixteen=16, seventeen=17, eighteen=18, nineteen=19,
              quatro=4, cuatro=4, gyarah=11, gyaarah=11, barah=12, baarah=12, terah=13, chaudah=14, pandrah=15, pandhra=15, solah=16, sola=16, satrah=17, satarah=17, atharah=18, unnis=19, ek=1, do=2, teen=3, char=4, chaar=4, paanch=5, panch=5, chhe=6, saat=7, aath=8, nau=9, das=10, dedh=1.5, dhai=2.5) | {"a": 1}
_TENS = dict(twenty=20, thirty=30, forty=40, fourty=40, fifty=50, sixty=60, seventy=70, eighty=80, ninety=90,
             bees=20, pachees=25, pachis=25, ikkis=21, baais=22, sattar=70, assi=80, nabbe=90, pachpan=55, pachattar=75, pichattar=75, tees=30, paintees=35, chalis=40, chaalis=40, paintalis=45, pachas=50, pachaas=50)
_SCALE = {"hundred": 100, "sau": 100, "thousand": 1000, "hazaar": 1000, "hazar": 1000, "hajar": 1000, "k": 1000}
_U, _T = "|".join(_UNITS), "|".join(_TENS)
_SMALL = rf"(?:(?:{_T})(?:[ -](?:one|two|three|four|five|six|seven|eight|nine))?|\d{{1,2}})"
_BIG = re.compile(rf"(?<![\w.])(?:(\d+(?:\.\d+)?)\s*(k|hundred|sau|thousand|hazaar|hazar|hajar)|(?:({_U}|{_T})\s+)?(hundred|sau|thousand|hazaar|hazar|hajar))"
                  rf"(?:\s+(?:and\s+)?({_SMALL})(?=\s*(?:$|[.,;!?]|rs\b|(?:rupees?|rupa[iy]e?s?|rupay|rupiya|rupiye)\b|bucks\b|ke\b|se\b|for\b|please\b)))?(?![\w])")


def _small(word: str) -> int:
    if word.isdigit():
        return int(word)
    return sum(_TENS.get(w) or _UNITS[w] for w in re.split(r"[ -]", word))


def _amount(m: re.Match) -> str:
    count = float(m[1]) if m[1] else (_UNITS | _TENS).get(m[3], 1)
    return str(round(count * _SCALE[m[2] or m[4]]) + (_small(m[5]) if m[5] else 0))


_HUNDREDS = "one|two|three|four|five|six|seven|eight|nine"


def _numbers(text: str) -> str:
    # "three fifty" is 350, "saadhe teen sau" too, "sava do sau" is 225.
    text = re.sub(rf"\b({_HUNDREDS})[ -](twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety)\b(?! ?-?(?:{_HUNDREDS}|min|hour))",
                  lambda m: str(_UNITS[m[1]] * 100 + _TENS[m[2]]), text)
    text = re.sub(rf"\b(saa?dh?e|sava|savaa|paune) ({_U}|\d+) (sau|hazaa?r|hajaa?r)\b", lambda m: str(round(
        ((float(m[2]) if m[2].isdigit() else _UNITS[m[2]]) + (0.5 if m[1][1:3] in ("ad", "aa") and "d" in m[1] else -0.25 if m[1] == "paune" else 0.25))
        * (100 if m[3] == "sau" else 1000))), text)
    text = re.sub(r"\b(\d{1,2}) ?x\b", r"\1 x", text)
    text = re.sub(r"\b(?:a |one )?pair of\b", "2", text)
    text = re.sub(r"\bhalf (?:a )?dozen\b", "6", text)
    text = re.sub(r"\b(\d{1,2}|two|three|four) dozen\b", lambda m: str(12 * _small(m[1])), text)
    text = re.sub(r"\b(?:an? |one |ek )?(?:dozen|darjan)\b", "12", text)
    text = re.sub(r"\ba couple(?: of)?\b", "2", text)
    text = re.sub(r"\b(?:three|3) quarters? of an hour\b|\bpaune? ghant[ae]\b", "45 minutes", text)
    text = re.sub(r"\b(?:a )?quarter of an hour\b", "15 minutes", text)
    text = re.sub(rf"\b({_U})(?=[ -]?(?:min|mins|minutes?|minat)\b)", lambda m: str(round(_UNITS[m[1]])), text)
    text = re.sub(rf"\b(at|by|before) ({_HUNDREDS}|ten|eleven|twelve)(?=\s*(?:[,.;!?]|$|am\b|pm\b|sharp\b|tonight\b|o'?clock\b))", lambda m: f"{m[1]} {_UNITS[m[2]]}", text)
    text = re.sub(r"\b(ten|eleven|twelve) (twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety)(?= (?:rs|rupees|rupaye|bucks))", lambda m: str(_UNITS[m[1]] * 100 + _TENS[m[2]]), text)  # "under ten fifty rupees"
    text = _BIG.sub(_amount, text)
    return re.sub(rf"\b(?:{_T})(?:[ -](?:one|two|three|four|five|six|seven|eight|nine))?\b", lambda m: str(_small(m[0])), text)


# Chat spelling, and words people misspell so often that a rule must not depend on them.
_CHAT = [(re.compile(rf"\b(?:{rx})(?![\w'])"), word) for rx, word in [
    (r"pl+[sz]+|plse|pleas", "please"), (r"im", "i'm"), (r"ive", "i've"), (r"u", "you"), (r"ur", "your"), (r"n|nd", "and"), (r"(?:moo|cow)[ -]?juice", "milk"), (r"(?:anything |things |stuff )?with (?:gills|fins|scales)(?: (?:or|and) (?:gills|fins|scales))?", "fish"),
    (r"(?:hen|chicken)'?s? (?:fruit|unhatched \w+)", "egg"), (r"shuddh", "shudh"), (r"aadha?|adha", "aadhe"), (r"thx|tnx|ty", "thanks"), (r"(?<!['’])d(?= [a-z]{3})", "the"), (r"(?:of )?(?:whatever|which(?:ever)?) (?:is|comes)(?= (?:the )?(?:quickest|fastest|cheapest)\b)", "of the"), (r"ugh+|argh+|uff+|oof+", ""), (r"(?<=hate )potato(?:e?s)?|(?<=no )potato(?:e?s)?|(?<=without )potato(?:e?s)?", "aloo"), (r"(?:that'?s|it'?s|that is|it is) (?:a |way )?(?:lot|too much) (?:of )?(?:money|cash)", "that's too expensive"), (r"(?<=\d )(?:pieces?|pcs?|nos)", "plates"), (r"order (?:it )?for both(?: of us)?", "order for 2 people"), (r"wat", "what"), (r"thng|thing+", "thing"), (r"d(?= (?:best|fastest|cheapest|quickest|spiciest|same|thing|first|second|last))", "the"),
    (r"ek ?dum(?! (?:biryani|aloo|ka\b))", "bahut"), (r"(bhel|pani|sev|dahi)puri", r"\1 puri"), (r"[vw]adapa[ov]", "vada pav"), (r"pa[ov]bhaji", "pav bhaji"), (r"chol[ea]bhatur[ea]", "chole bhature"),
    (r"gulabjamuns?", "gulab jamun"), (r"(masala|mysore|rava)dosa", r"\1 dosa"), (r"(aloo|gobi)paratha", r"\1 paratha"), (r"(butter|chettinad)chicken", r"\1 chicken"), (r"(chicken|mutton|egg|veg|paneer)biryani", r"\1 biryani"),
    (r"(lemon|jeera|fried)rice", r"\1 rice"), (r"(kadai|palak|shahi)paneer", r"\1 paneer"), (r"paneertikka", "paneer tikka"), (r"dalmakhani", "dal makhani"), (r"(?:gol ?gapp[ae]s?|puchkas?|phuchkas?)", "pani puri"),
    (r"whatever (?:you (?:have|got|'ve got)|you've got|is there|there is|they have) (?:in|with|of)", "something with"), (r"nvm|nm|nvmd", "never mind"), (r"(?:lo+l+|lmao|rofl|ha(?:ha)+h?|he(?:he)+|xd)", ""),
    (r"(?:half|not) as (?:spicy|hot)(?: as (?:that|this|it))?", "less spicy"), (r"nah+h", "nah"), (r"abort", "cancel"), (r"stop (?:the |my )?order", "cancel order"),
    (r"bho+t|bhu+t|bht|boho+t|bahot", "bahut"), (r"yr|yar", "yaar"), (r"kr", "kar"), (r"krdo|krdijiye", "kar do"), (r"karde|krde", "kar de"), (r"k(?= (?:jagah|badle|andar|liye|bina|saath|sath))", "ke"),
    (r"call(?:ing)? off", "cancel"), (r"cncel|cancle|cansel|cancal|canel|cancell|cncl", "cancel"), (r"oyl|oill", "oil"), (r"h8|hatte", "hate"), (r"tht|thta|taht", "that"), (r"mak|mkae|maek", "make"), (r"totl|toatl|ttl|totel", "total"), (r"hydarabi|hydarabadi|hydrabadi|hyderbadi|hydrabadhi|hyderabaadi|haidrabadi|hyderabadhi|hydrabdi", "hyderabadi"), (r"chikin|chikn|chickn|chiken|chikken|chicen|chikan", "chicken"), (r"vegetarion|vegitarion|vegeterion|vegtarian|vegetarin|veggetarian|veggitarian|vegetrian|vegitarian|vegatarian|vegiterian|vegeterian|vegetarain", "vegetarian"), (r"daiy|daiyr|dariy|dairi|dary|diary|dair|dairry", "dairy"), (r"wehat|wheta|whaet|whet|wheatt", "wheat"), (r"glutten|gluetn|glutin|gluton|gultén|gulten|glten", "gluten"), (r"tree unts|tree nust", "tree nuts"), (r"dodh|dooh|doohd|dhoodh|dudh", "doodh"), (r"nad|adn|annd", "and"), (r"chicken chettinad", "chettinad chicken"), (r"frnd|freind|frend|firend", "friend"), (r"frnds|freinds|frends", "friends"), (r"so?me?thn?g|somethng|somthing|sumthing|somethin", "something"), (r"pric", "price"), (r"frfr", "fr"), (r"mutch|mcuh|muhc", "much"), (r"ordring|odering|orderng", "ordering"), (r"yea", "yeah"), (r"none spicy", "not spicy"), (r"dose(?= (?:a|an|the|it|this|that) )", "does"), (r"wnat|watn|wnt|wantt|wannt", "want"), (r"extre|exra|extr|exta|exrta", "extra"), (r"deliv[ea]?r|delvier|dilver|delivar|deliever", "deliver"), (r"of+[iy]?ce|offcie|offic", "office"), (r"t[ou]?ge?ther|togehter|togather", "together"), (r"iz", "is"), (r"priec|prise|prcie|pirce|pryce", "price"), (r"fired(?= rice)", "fried"), (r"cst", "cost"), (r"ordr|odr|oder|ordere|orrder|orderr", "order"), (r"(?<=eats )(?:met|meet)|(?<=eat )(?:met|meet)", "meat"), (r"coupe?[ao]?n+|cupon|coupen|cuopon", "coupon"), (r"call (it|that|this) off", r"cancel \1"), (r"call (?:the|my) order off", "cancel my order"), (r"che+pe+r|chea?pp?er|cheapr", "cheaper"), (r"qty|quantities", "quantity"), (r"gh?aa?s+[ -]?ph?(?:oo|uu|u|o)s+", "ghaas phoos"), (r"saa?v?w?an", "sawan"), (r"pheek[ai]|feeki", "feeka"),
    (r"(spicy|teekha|tikha|masaledar|kadak|chatpata) banana", "spicy bana"),  # Hinglish for "make it spicy"; no fruit involved
    (r"smth|sth|smthng|somthing", "something"), (r"dont|dnt", "don't"), (r"cant|cnt", "can't"), (r"wont", "won't"), (r"doesnt", "doesn't"), (r"didnt", "didn't"),
    (r"w/o", "without"), (r"budget's", "budget is"), (r"limit's", "limit is"), (r"spic(?:ey|i|yy+)|spicc+[yi]e?|spciy|sipcy|spiy|spixy|spcy", "spicy"), (r"veg[aeiou]?t\w{0,3}r[iae]{1,2}ns?", "vegetarian"),
    (r"al{1,2}[ea]?r+[gj](?:y|ys|ies|ee|ie)", "allergy"), (r"al{1,2}[ea]?r+[gj]i[ck]+", "allergic"), (r"plant[ -]?based", "vegan"), (r"veggies", "veg"),
    (r"pyaa?[zj]|pyaa?a[zj]|kaa?nda", "onion"), (r"l[ae]h?ss?[ua]n", "garlic"), (r"nhi|nai|nahii+|nahee", "nahi"), (r"h[au]n?ji", "haanji"), (r"cha+h?iy+e+n?|chah?ie+n?|chaheye", "chahiye"),
]]

# Hinglish has no fixed spelling: "zyada", "jyada" and "zyaada" are one word. These are matched by sound.
_HINGLISH_WORDS = """nahi chahiye zyada thoda accha andar mirch mirchi teekha teekhi rupees rupaye khana khaana kharcha chalega chalegi chalta daalna daalo
karna karo kijiye dijiye bhejo bhej milega allergy bilkul jaldi sasta mehenga hatao hata badlo badal pehla pehli doosra doosri teesra moongfali doodh
machli jhinga badam kaju shakahari masaledar chatpata halka phulka ghante minute sirf jagah kitna kitne kitni dikhao batao mangwa mangwao pahuncha
pahunchega aayega lagega lagegi rehne theek khaate khaati khaata peeta hajam takleef dikkat bimaar tabiyat kharab""".split()


def _sound(word: str) -> str:
    for a, b in (("aa", "a"), ("ee", "i"), ("oo", "u"), ("ou", "o"), ("ay", "e"), ("ai", "e"), ("ph", "f"), ("z", "j"), ("w", "v"), ("y", "i")):
        word = word.replace(a, b)
    return re.sub(r"(.)\1+", r"\1", word)


_BY_SOUND = {_sound(w): w for w in reversed(_HINGLISH_WORDS)}
_BY_CONSONANTS = {re.sub(r"(?<!^)a", "", k): w for k, w in _BY_SOUND.items() if len(k) > 5}  # for Devanagari spelled out


def _one_spelling(text: str) -> str:
    for rx, word in _CHAT:
        text = rx.sub(word, text)
    return re.sub(r"(?<![\w'])[a-z]{4,}(?![\w'])", lambda m: _BY_SOUND.get(_sound(m[0]), m[0]), text)


_FOOD_SIGNS = {"🍕": "pizza", "🍔": "burger", "🍜": "noodles", "🍝": "pasta", "🍛": "curry", "🍗": "chicken", "🍤": "prawns", "🦐": "prawns", "🐟": "fish", "🦀": "crab", "🥗": "salad",
               "🍰": "dessert", "🍨": "dessert", "🍮": "dessert", "🍚": "rice", "🌶": "spicy", "🥟": "momos", "🌯": "roll", "🥚": "egg"}
# A dish told by what it is made of, by someone who has lost its name.
_DESCRIBED = [(re.compile(rf"\b(?:(?:the|a|an|that|some) )?(?:(?:thing|dish|one|stuff) (?:with|of|made of) )?(?:the |some )?(?:{rx})\b"), dish) for rx, dish in [
    (r"(?:chickpeas?|chana|chole|chickpea curry) (?:and|with|on) (?:the |a |some )?(?:(?:big|deep|puffy|puffed|fluffy) ?)*(?:fried|puffed|puffy)[ -]?(?:bread|puri|roti)|(?:fried|puffy|puffed) bread (?:and|with) (?:chickpeas?|chana|chole)", "chole bhature"),
    (r"(?:steamed|soft|fluffy|white) (?:rice|white) cakes?(?: (?:and|with) (?:lentil soup|sambar))?", "idli"),
    (r"(?:savou?ry |fried |crispy |lentil )+(?:donuts?|doughnuts?)", "medu vada"),
    (r"(?:fried |spicy |mashed )*potato (?:patty|fritter|ball|dumpling)s? (?:in|inside) (?:a |the )?(?:bun|bread|pav)|indian burger", "vada pav"),
    (r"(?:hollow |crispy |crunchy |little |small )+(?:balls?|puris?|shells?) (?:with|filled with) (?:the )?(?:spicy |tangy |mint |flavou?red )*water", "pani puri"),
    (r"(?:mashed |spicy )+(?:veg|vegetables?|vegetable curry) (?:with|and|on) (?:the |a )?(?:buttery |buttered |soft |toasted )*(?:buns?|bread|pav)", "pav bhaji"),
    (r"(?:fried |milk |sweet )+(?:balls?|dumplings?) in (?:the |a )?(?:sugar |sweet |rose )*syrup", "gulab jamun"),
]]
_COUNT = r"\d+|a|an|one|two|three|four|five|six|ek|do|teen|char|chaar|paanch"
_THUMBS = {"👍": " yes ", "👌": " yes ", "✅": " yes ", "🆗": " ok ", "💯": " yes ", "👎": " no ", "❌": " no ", "🚫": " no "}


_MEAT = re.compile(r"\b(?:chicken|mutton|fish|prawns?|crab|lamb|egg)\b")
_BUT_VEG = re.compile(r"^(?:(?:i want|get me|give me|i'd like|can i get|order|a|the|some)[ ,]+)*(?:(?P<dish>(?:[a-z]+ ){0,2}(?:chicken|mutton|fish|prawns?|crab|lamb|egg)(?: [a-z]+){0,2}?),? (?:but (?:make it )?|in )(?:veg|vegetarian)(?: version| style)?"
                      r"|(?:veg|vegetarian) (?:version|equivalent|alternative) (?:of|to|for) (?P<dish2>(?:[a-z]+ ){0,2}(?:chicken|mutton|fish|prawns?|crab|lamb|egg)(?: [a-z]+){0,2}))(?: please)?[ .!?]*$")


@functools.lru_cache(2048)  # one turn asks for the same few texts some thirty times
def normalize(text: str) -> str:
    t = unicodedata.normalize("NFKC", text).lower().replace("’", "'").replace("‘", "'")
    t = re.sub("[\u200b-\u200f\u2060\ufe0f\U0001f3fb-\U0001f3ff]", "", t)  # invisible marks and skin tones
    t = re.sub(r"\b(is|are|was)n'?t\b", r"\1 not", t)
    t = re.sub(r"\b(?:skip (?:all )?(?:the |your )?questions?|(?:with )?no questions?(?: asked)?|(?:don'?t|do not|stop) ask(?:ing)?(?: me)? (?:anything|(?:any |more |so many )*questions?))\b(?: and| just|,)*", " ", t)
    t = re.sub(r"\b(?:my )?(?:mom|mum|mommy|mummy|mother|maa|ma|grandma|nani|dadi)'?s? (?:cooking|home cooking|ke haath ka(?: khana)?)\b", "home food", t)
    t = re.sub(r"\b(?:plase|plce|palce|plaace|plac) (?=(?:this|the|my|it|that|order)\b)", "place ", re.sub(r"\bhaa+ (?=ji\b)", "haan ", t))
    t = re.sub(r"\b([a-z]{2,})\s*[—–-]+\s*(?:(?:uh+|um+|er+m?|hmm+)\b[ ,]*)?(?=\1[a-z])", "", t)  # "paneer tikka sal—uh, salad"
    t = re.sub(r"\b(how much) dose\b(?=.*\b(?:cost|price)\b)", r"\1 does", t)
    t = re.sub(r"\ban d(?=\d)", "and ", t)  # "2 bhel puri an d1 vada pav"
    # "3 veg hakka noodles wait i mean 3 veg hakka noodles", "three dosa pl-ease wait no plus wait no plus... please, three dosa": once
    t = re.sub(rf"\b(?:{_COUNT}) ((?:[a-z]+ ){{0,3}}?[a-z]+)[ ,.;—–-]+(?=(?:[a-z-]+[ ,.;—–-]+)*(?:wait|sorry|oops|i mean|i meant)\b)(?:(?:oh|no|wait|sorry|oops|actually|i mean|i meant|plus|and|uh+|um+|please|pl-ease|pls)[ ,.;—–-]+)+((?:{_COUNT}) \1)\b", r"\2", t)
    t = re.sub(r"(\bnahi kha\w*(?: \w+)?)[ ,.]+(?:to |toh |please |usko |ise |isko |woh )*(?:hata|nikal|nikaal) (?:do|de|dena|dijiye|dijiyega)\b", r"\1", t)  # "main tomato nahi kha sakta, hata dena": of the dish, not of the cart
    # the number after the dish: "idli sambar - 2", "idli sambar (three)", "idli sambar, 3 nos", "i'm craving idli sambar, get me three"
    few = r"(\d{1,2}|one|two|three|four|five|six|teen|char|chaar|paanch)"
    t = re.sub(rf"(?<=[a-z]{{3}}) (?:[-–—:=] ?{few}|\( ?(?:x ?)?{few} ?\))(?= *(?:$|[,.;\n]|and\b|aur\b|please\b))", lambda m: f" x {m[1] or m[2]}", t)
    t = re.sub(rf"(?<=[a-z]{{3}})[ ,]+{few} (?:nos|pcs|qty|units|number)\b\.?(?= *(?:$|[,.;]|and\b|aur\b|please\b))", r" x \1", t)
    t = re.sub(rf"\b((?:craving|want|feel like|in the mood for|love) [a-z ]{{3,40}})[,.;] *(?:so )?(?:please )?(?:get|give|send|bring|order) (?:me |us )?{few}(?: of (?:them|it|those|that))?(?= *(?:$|[,.!]|please\b))", r"\1 x \2", t)
    t = re.sub(r"\bi hat (?=[a-z]{3})", "i hate ", re.sub(r"(\bhate [a-z]+)[ ,]*(?:so |and )?(?:none|not any) of (?:those|that|them|it)\b", r"\1", re.sub(r"\bi hat (?=[a-z]{3})", "i hate ", t)))
    # "I'm craving something spicy, so I want to order 2 kung pao chicken": they know what they want, and it is one dish
    t = re.sub(r"\b(?:i am |i'm |am )?(?:(?:really|just|so|totally) )*(?:craving|in the mood for) something (?:really |very )?(?:spicy|nice|good|tasty|hot|yummy|different)(?: (?:today|tonight|right now|now))?[ ,.]*(?:and )?so (?=.{0,40}?\b(?:\d{1,2}|a|one|two|three|four|five|six) [a-z]{3})", "", t)
    t = re.sub(r"(?<![\d.,])(\d{1,2}),(\d{3})(?![\d,])", r"\1\2", t)  # "spicy 1,200 max"
    t = re.sub(r"\bchahiye nahi\b", "nahi chahiye", re.sub(r"^(?:yse|yess+|yas)\b", "yes", t))
    t = re.sub(rf"\b(?:{_COUNT}) ((?:[a-z]+ ){{0,3}}[a-z]+)[ ,.;—–-]+(?:(?:oh|no|wait|sorry|oops|actually|i mean|i meant)[ ,.;—–-]+)+(?:(?:please )?(?:let me )?(?:make|change) (?:that|it) (?:to )?(?:order )?)?((?:{_COUNT}) \1)\b", r"\2", t)
    # "four egg fried rice, sorry, egg fried rice portions? actually, four egg fried rice"
    t = re.sub(rf"\b((?:{_COUNT}) ((?:[a-z]+ ){{0,3}}[a-z]+))[ ,.;?—–-]+(?:(?:oh|no|wait|sorry|oops|actually|i mean|i meant)[ ,.;—–-]+)+\2(?: (?:portions?|plates?))?(?=[ ]*(?:[,.?!]|$))", r"\1", t)
    t = re.sub(rf"\b(?:{_COUNT}) ((?:[a-z]+ ){{0,3}}[a-z]+)[ ,.;?—–-]+(?:(?:oh|no|wait|sorry|oops|actually)[ ,.;—–-]+)+((?:{_COUNT}) \1)\b", r"\2", t)
    t = re.sub(r"\b(one|a|1) (plate|bowl|portion|serving) of ([a-z ]+?)[ ,.?!;]+(?:(?:oh|no|wait|sorry|oops|actually)[ ,.;—–-]+)+make (?:that|it) (?:one|a|1) (?:plate|bowl|portion|serving)\b", r"\1 \2 of \3", t)
    t = re.sub(r"\bhatwa (?=do\b|de|dijiye|dena)", "hata ", t)
    t = re.sub(r"\bchillin[g']?(?= |$|[,.!])", "relaxing", re.sub(r"\b(pretty|so|super|all|really|very|kinda) chill\b", r"\1 calm", t))  # no chilli
    t = re.sub(r"\b(kitn[aei]|zyada|jyada|bahut|bohot|thoda|thodi|kam) teekh?\b", r"\1 teekha", t)  # else "teek" is "theek"
    t = re.sub(r"\b([a-z]{3,}\d{2,}) (?:coupon |promo )?code\b", r"coupon code \1", t)
    t = re.sub(r"(?<!coupon )(?<!promo )\bcode (?=[a-z]+\d)", "coupon code ", t)
    t = re.sub(r"\bdrop (?=(?:me|us) (?:\d|an? |one|two|three|some)|(?:\d+|an?|one|two|three|four|some) [a-z ]{3,40} (?:(?:for|to) (?:me|us)|(?:in|into) (?:the |my )?(?:cart|basket|order))\b)", "send ", re.sub(r"\bkitn(?:ey|ay|ee)\b", "kitne", t))
    t = re.sub(r"\bion (?=want|need|like)", "i don't ", re.sub(r"\bno cap\b", "", t))
    t = re.sub(r"\bfrom the (?:sea|ocean)\b", "seafood", t)
    t = re.sub(r"^(?:(?:haan|ok|okay|theek hai|acha|accha)[ ,]+)?(do|teen|char|chaar|paanch) (?:kar|bhej|de|laga|mangwa|mangva|daal) (?:do|de|dena|dijiye|dijiyega)[ .!]*$",
               lambda m: f"make it {dict(do=2, teen=3, char=4, chaar=4, paanch=5)[m[1]]}", t)  # "do kar do" is two, not "do it"
    if m := _BUT_VEG.search(t):  # "butter chicken but veg", "veg version of chicken biryani"
        t = f"veg {re.sub(r'  +', ' ', _MEAT.sub(' ', m['dish'] or m['dish2'])).strip()}"
    t = re.sub(r"^(?:hi+|he+y+|hello+|namaste|oye?|yo)[ ,]+(?:(?:bhai(?:ya|yya)?|yaar|bro|genie|dost|boss|there)[ ,]+)?(?=[a-z]+ [a-z]+)", "", t)  # "hii bhaiya, ..."
    t = re.sub(r"^kuch (?:bhi )?(?:accha|acha|badhiya|mast)(?: sa)? (?:khila|bhej|de|mangwa|kha) ?(?:do|de|dena|dijiye|lo)?(?: (?:na|yaar|bhai|please))*[ .!]*$", "kuch bhi", t)
    for sign, word in _FOOD_SIGNS.items():
        t = t.replace(sign, f" {word} ")
    for rx, dish in _DESCRIBED:
        t = rx.sub(dish, t)
    t = re.sub(r"\b(?:whatever|whichever|anything that|jo bhi) (?:is |has )?(?:the )?(?:rated (?:the )?(?:highest|best)|(?:highest|best|top)[ -]?rat(?:ed|ing))\b", "something", t)
    t = re.sub(r"\b(?:take|leave|keep) (?:the |any |all )?([a-z]+) out\b(?! of)", r"without \1", t)  # "but take the egg out"
    t = re.sub(r"\bnot (?:with )?(?!that|this|it|the|again|you|me|now)([a-z]+) again\b", r"anything but \1", t)  # "surprise me, but not paneer again": tired of it, not allergic
    t = re.sub(r"^(?:i |we )?(?:just |already )?(?:had|ate) ([a-z ]+?) (?:for (?:breakfast|lunch|dinner)|yesterday|today|last night|this morning)[ ,]*(?:so |and |but )*(?:not that|no more of that|something else|anything else)\b",
               r"something, not \1", t)
    t = re.sub(r"\b(?:(?:crispy|thin|savou?ry|south indian|rice|fermented)[ ,]+(?:and )?)+(?:pancakes?|crepes?)(?:(?: thing)? (?:with|and) (?:the )?(?:spiced |mashed )?potato(?:es)?(?: filling)?(?: inside| in it)?)?\b", "masala dosa", t)
    t = re.sub(r"\b(?:mother|father|brother|sister|son|daughter)s?[ -]in[ -]laws?\b", "guest", t)
    for sign, word in _THUMBS.items():
        t = t.replace(sign, word)
    t = "".join(str(unicodedata.digit(c)) if c.isdigit() and not c.isascii() and unicodedata.digit(c, None) is not None else c for c in t)
    t = re.sub(r"\s+", " ", _numbers(re.sub(r"\s+", " ", _one_spelling(_hindi(t))))).strip()
    n = r"(?:\d{1,2}|one|two|three|four|five|six|seven|eight|nine|ten|ek|teen|char|paanch)"
    return re.sub(rf"\b{n}[ ,.]+(?:no|nahi|sorry|wait|i mean)[ ,.]+(?:wait[ ,]+)?({n}[ .!]*)$", r"\1", t)  # "make it five, no, four"
