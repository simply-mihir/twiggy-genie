"""New wording: how much of it is read right, and that Genie acts on it. The phrases live in evals/phrases*.txt."""

import pytest
from test_genie import Chat
from test_genie import fake_llm as fake_llm  # noqa: PLC0414

from evals import phrases
from twiggy.genie import planner_llm, understand
from twiggy.genie.normalize import normalize


@pytest.mark.parametrize("name,part,all_right,limits_right", [
    ("ours", "seen", 0.95, 0.98), ("ours", "unseen", 0.88, 0.97), ("gemini", "seen", 0.95, 0.97), ("gemini", "unseen", 0.80, 0.90),
    ("indirect", "seen", 0.90, 0.90), ("indirect", "unseen", 0.55, 0.58),
])
def test_new_wording_is_read_right(name, part, all_right, limits_right):
    got = phrases.score([r for r in phrases.load(name) if phrases.half(r[0]) == part], name == "ours")
    assert got["all_right"] >= all_right * got["phrases"] and got["limits_right"] >= limits_right * got["phrases"], got


@pytest.mark.parametrize("text", [
    "butter chicken delivered to my door", "I'd kill for a prawn curry", "any problem with the prawn curry order?", "I quit my job, get me butter chicken",
    "so hungry I could die, egg biryani", "I'm feeling sick, get me khichdi with butter", "my kid won't eat anything but paneer", "don't be stingy with the butter, pav bhaji",
    "can't stop thinking about butter chicken", "don't take too long, prawn curry", "biryani from Masala Express 107", "something from Spice House 7",
    "dishes above 300 rupees", "my order number 4521", "flat 402, dosa", "dosa at 730", "call me on 9876543210, dosa", "2026 ka best biryani", "500 ml lassi",
])
def test_no_limit_or_allergy_is_made_up(text):
    msg = understand.read(text)
    assert not (msg.allergens or msg.unlabelled or msg.max_total or msg.max_eta)


@pytest.mark.parametrize("text,want", [
    ("three fifty", "350"), ("saadhe teen sau", "350"), ("sava do sau", "225"), ("bees minute", "20 minute"), ("jyada nhi chaiye", "zyada nahi chahiye"),
    ("dont want pyaaz lehsun", "don't want onion garlic"), ("अभी नहीं", "abhi nahi"), ("chai chahie", "chai chahiye"),
])
def test_one_spelling(text, want):
    assert normalize(text) == want


def quantity(c):
    return [i["quantity"] for i in c.cart["items"]]


def test_relative_quantities_change_the_cart():
    c = Chat()
    c.say("masala dosa")
    for text, want in [("one more", 2), ("ek plate aur add kar do", 3), ("double that", 6), ("ek kam kar do", 5), ("actually just two", 2), ("add two more dosas", 4)]:
        c.say(text)
        assert quantity(c) == [want], text


def test_too_expensive_finds_something_cheaper():
    c = Chat()
    c.say("butter chicken")
    before = c.cart["items"][0]["unit_price"]
    c.say("hmm that's too expensive")
    assert c.cart["items"][0]["unit_price"] < before


def test_harm_is_an_allergy_and_lasts():
    c = Chat()
    c.say("peanuts send me to the hospital, noodles please")
    c.say("something from the snacks side instead")
    c.say("peanut chaat")
    assert not any("Peanut" in i["name"] for i in c.cart["items"])


def test_only_a_yes_is_a_yes():
    others = [t for name in phrases.SETS for t, want in phrases.load(name) if want.get("do") not in ("yes", "checkout")]
    assert len(others) > 400 and not [t for t in others if understand.is_yes(t)]


def test_a_time_only_the_model_understood_holds_at_checkout(fake_llm):  # noqa: F811
    fake_llm["script"] = [[("add_to_cart", {"dish_id": "D0001", "user_said_max_minutes": 5})], "Picked the dosa.", "It takes longer than that."]
    c = Chat("llm")
    c.say("one dosa before my cab pulls up")
    assert c.called().count("preview_order") >= 1 and not any(e["type"] == "preview" for e in c.events)


def test_the_rules_keep_what_the_model_had_understood(fake_llm, monkeypatch):
    fake_llm["script"] = [[("search_restaurants", {"query": "biryani", "max_eta_minutes": 25})], 503, 503]  # and then the model is gone
    c = Chat("auto", city="Mumbai")
    c.say("cab lands soon, whatever biryani makes it before that")
    searches = [e["args"] for e in c.events if e["type"] == "tool" and e["name"] == "search_restaurants"]
    assert c.events[-1]["engine"] == "rules-fallback" and searches[-1]["max_eta_minutes"] == 25
    assert not c.cart["items"] or c.cart["eta_minutes"] <= 25


@pytest.mark.parametrize("text", ["pet ka haal bura hai, kuch aisa do jo aaram de", "stomach is a bit upset, khichdi", "I'm feeling sick, get me something", "tabiyat kharab hai"])
def test_unwell_means_gentle_food(text):
    msg = understand.read(text)
    assert msg.max_spice == 2 and not msg.allergens and set(msg.words) <= {"khichdi"}


def test_me_and_the_missus():
    assert understand.read("chicken biryani for me n the missus").quantity == 2
    assert understand.read("groundnuts nearly finished me off once. some street snack?").allergens == ["peanut"]
    assert understand.read("chicken biryani, me plus three hungry flatmates").quantity == 4


def test_make_it_something_else_is_a_swap():
    c = Chat(city="Mumbai")
    c.say("chicken biryani for two")
    c.say("nah make it paneer")
    assert [i["quantity"] for i in c.cart["items"]] == [2] and "Paneer" in c.cart["items"][0]["name"]


def test_a_yes_with_a_wish_shows_the_order_again():
    c = Chat(city="Mumbai")
    c.say("chicken biryani")
    reply = c.say("yes but no onions")
    assert c.orders == [] and "onion" in reply and "Shall I place this order?" in reply and "in the mood" not in reply
    assert "didn't catch" in c.say("hmm it is what it is") and c.orders == []
    c.say("yes")
    assert len(c.orders) == 1


def test_an_upset_stomach_is_not_searched_for():
    msg = understand.read("pet ka haal bura hai, kuch halka phulka")
    assert (msg.max_spice, msg.words) == (2, [])


def test_a_model_out_of_quota_is_left_alone(fake_llm):
    fake_llm["says"] = "You exceeded your current quota. Please retry in 12h11.6s."
    fake_llm["script"] = [429]
    c = Chat("auto")
    for text in ("masala dosa", "one more"):
        c.say(text)
        assert c.events[-1]["engine"] == "rules-fallback"
    assert len(fake_llm["seen"]) == 1 and [i["quantity"] for i in c.cart["items"]] == [2]
    planner_llm._resting["fake"] = (0, planner_llm._resting["fake"][1])  # its rest is over
    c.say("something else")
    assert len(fake_llm["seen"]) == 2


def test_a_short_limit_is_waited_out(fake_llm):
    object.__setattr__(planner_llm.settings, "llm_max_retries", 2)
    fake_llm["says"] = "Please retry in 1.2s."
    fake_llm["script"] = [429, "Which dish?"]
    assert "Which dish?" in Chat("llm").say("I want something from Chaat Hub 1")


@pytest.mark.parametrize("answer,avoids", [("yes", True), ("haan", True), ("no", False), ("noodles please", True)])
def test_an_allergen_in_a_story_gets_a_question(answer, avoids):
    c = Chat()
    reply = c.say("milk and I have a complicated history. noodles")
    assert "keep dairy out" in reply and c.cart["items"] == []
    c.say(answer)
    searches = [e["args"] for e in c.events if e["type"] == "tool" and e["name"] == "search_restaurants"]
    assert ("dairy" in searches[0].get("exclude_allergens", [])) == avoids and "Noodles" in c.cart["items"][0]["name"]
    assert "Shall I place this order?" in c.say("make it two") and c.orders == []


@pytest.mark.parametrize("text,allergens", [
    ("moo juice and me are sworn enemies lol, get me noodles", ["dairy"]), ("last time I had prawns, I woke up in an ambulance. biryani please", ["shellfish"]),
    ("meri aur moongfali ki kabhi nahi banti, noodles", ["peanut"]),
])
def test_a_feud_with_a_food_is_an_allergy(text, allergens):
    assert understand.read(text).allergens == allergens


def test_stories_that_ask_for_the_food_get_no_question():
    rows = [t for name in ("ours", "gemini") for t, want in phrases.load(name) if "a" not in want and phrases.half(t) == "seen"]
    assert not [t for t in [*rows, "ek aur badha do, teen kar do"] if understand.read(t).maybe]


def test_an_indirect_allergy_is_read_or_asked_about():
    """Written to be hard to spot, so a question is a fine answer. Missing one is not."""
    rows = [(understand.read(t), set(want["a"].split(","))) for t, want in phrases.load("indirect") if "a" in want]
    assert sum(avoid <= {*m.allergens, *m.maybe} for m, avoid in rows) >= 0.9 * len(rows)


@pytest.mark.parametrize("text,want", [
    ("I bought 500 peanuts at the fair yesterday, get me a mutton biryani", (None, [])), ("barely 350 bucks left, burgers", (350, [])),
    ("no pasta today, noodles", (None, [])), ("chacha aaye hain, thali", (None, [])), ("no penuts, nodles", (None, ["peanut"])),
])
def test_stories_and_lookalikes_set_no_limit(text, want):
    msg = understand.read(text)
    assert (msg.max_total, msg.allergens) == want
