"""An allergy or a diet must be heard however it is said, and must not be made out of the dish somebody orders. Thousands of wordings, read in seconds."""

import itertools

import pytest
from test_genie import Chat

from twiggy.genie import understand as u

ALLERGENS = {"peanut": "peanuts", "dairy": "milk", "gluten": "gluten", "egg": "eggs", "shellfish": "prawns", "soy": "soy", "tree_nut": "cashews", "fish": "fish"}
SAID = ["i'm allergic to {}", "allergic to {}", "{} allergy", "my son is allergic to {}", "mujhe {} se allergy hai", "{} makes my throat swell", "i can't have {}", "i get hives from {}", "{} could kill me",
        "no {} please, allergy", "{} will send me to hospital", "nothing with {}", "{} khane se rash ho jata hai", "{} mat dalna, allergy hai", "allergy: {}", "alergic to {}", "avoid {} at all costs"]
FRAMES = ["{t}", "one {d} and {t}", "one {d}, {t}", "one {d}. {t}", "{t}, one {d} please", "can i get 2 {d}, {t}"]
DISHES = {"prawn curry": "shellfish", "egg biryani": "egg", "fish fry": "fish", "butter chicken": "dairy"}
LISTS = ["{a} and {b}", "{a}, {b}", "{a} + {b}", "{a}/{b}", "{a} aur {b}", "both {a} and {b}", "{a} as well as {b}", "{a}, also {b}", "{a} plus {b}"]


def heard(text: str) -> set[str]:
    msg = u.read(text)
    return {*msg.allergens, *msg.maybe}


@pytest.mark.parametrize("dish", DISHES)
def test_an_allergy_is_heard_and_the_dish_beside_it_is_not_one(dish):
    wrong = []
    for (allergen, word), said, frame in itertools.product(ALLERGENS.items(), SAID, FRAMES):
        if allergen != DISHES[dish]:
            got = heard(text := frame.format(d=dish, t=said.format(word)))
            if allergen not in got or DISHES[dish] in got:
                wrong.append((text, sorted(got)))
    assert wrong == []


def test_two_allergies_are_both_heard():
    pairs = itertools.product(itertools.permutations(ALLERGENS, 2), LISTS, ["i'm allergic to {}", "{} allergy", "allergies: {}", "i can't have {}", "no {} please, i'm allergic", "2 masala dosa, {} allergy"])
    texts = {t.format(joined.format(a=ALLERGENS[x], b=ALLERGENS[y])): {x, y} for (x, y), joined, t in pairs}
    assert [t for t, both in texts.items() if not both <= heard(t)] == []


@pytest.mark.parametrize("text", ["i love peanuts", "extra cheese please", "i'm not allergic to anything", "no allergies", "i'm not allergic to nuts", "peanut chikki", "my friend is allergic to work", "i hate eggs"])
def test_no_allergy_is_made_up(text):
    assert heard(text) == set()


VEG = ["i'm vegetarian", "pure veg", "i don't eat meat", "can't eat meat, fish or eggs", "non veg nahi khata", "meat nahi khati", "not a meat eater", "my religion doesn't allow meat", "no animal products", "nothing with meat",
       "i'm vegan", "shakahari hoon", "veggetarian", "vegiterian", "meat-free please", "without meat", "it's navratri so no non veg"]


@pytest.mark.parametrize("frame", ["{}", "{}, dinner for two", "biryani, {}", "i'm hungry, {}, under 300"])
def test_a_diet_is_heard(frame):
    for text in VEG:
        msg = u.read(frame.format(text))
        assert "veg" in (msg.diet, msg.dish_diet) and not {"meat", "fish", "egg"} & {*msg.words}, text
    for text in ("i'm jain", "we are jains", "no onion no garlic", "no root vegetables"):
        assert u.read(frame.format(text)).diet == "jain", text


@pytest.mark.parametrize("text,words", [("i eat meat, no veg", ["meat"]), ("i'm a meat eater", ["meat"]), ("i can't eat meat but fish is fine", ["fish"]), ("i'm pescatarian", ["fish"])])
def test_who_eats_meat_or_fish_is_not_made_a_vegetarian(text, words):
    msg = u.read(text)
    assert (msg.diet, msg.dish_diet, msg.words) == (None, None, words)


@pytest.mark.parametrize("first,then", [
    ("one prawn curry", "prawns make my throat swell"), ("one prawn curry", "make it two, i'm allergic to prawns"), ("one egg biryani", "add one masala dosa, allergy: eggs"),
    ("one fish fry", "mujhe fish se allergy hai"), ("one chicken biryani", "i don't eat meat"), ("one chicken biryani", "my religion doesn't allow meat"), ("one chicken biryani", "add one masala dosa, can't eat meat, fish or eggs"),
])
def test_what_no_longer_fits_leaves_the_cart_at_once(first, then):
    c = Chat(city="Hyderabad")
    c.say(first)
    before = c.cart["items"][0]["name"]
    assert before.split(" (")[0] in (reply := c.say(then)) and ("I took out" in reply or "hata diya" in reply)
    assert before not in [i["name"] for i in c.cart["items"]]


def test_a_question_about_the_cart_is_answered_and_nothing_is_ordered():
    c = Chat(city="Hyderabad")
    c.say("one prawn curry")
    assert "shellfish" in c.say("i'm allergic to prawns, is this ok?")
    c.say("yes")
    assert c.orders == [] and "Prawn Curry" not in [i["name"].split(" (")[0] for i in c.cart["items"]]


EDITS = ["take out the {}", "take the {} off", "no {}", "without the {}", "i don't want the {} anymore", "skip the {}", "minus the {}", "no more {}, thanks", "remove the {}", "{} nahi chahiye", "take out the veg thali and just keep the {}",
         "i can't decide between naan and {}", "i can't afford {}", "{} without onions"]


@pytest.mark.parametrize("dish", ["crab masala", "prawn curry", "egg biryani", "fish fry", "butter chicken", "paneer tikka", "peanut chikki"])
def test_dropping_a_dish_is_no_allergy(dish):
    """"Take out the crab masala" once kept every shellfish dish out of the rest of the chat."""
    assert [t for e in EDITS if u.read(t := e.format(dish)).allergens] == []


@pytest.mark.parametrize("text,allergen", [("can't have prawn curry", "shellfish"), ("no prawn curry, i'm allergic", "shellfish"), ("no fish", "fish"), ("butter chicken no butter", "dairy"), ("peanut chikki without peanuts", "peanut"),
                                           ("no egg fried rice, no eggs at all", "egg")])
def test_an_ingredient_or_a_reason_still_counts(text, allergen):
    assert allergen in heard(text)


def test_the_veg_one_goes_and_the_crab_stays():
    c = Chat(city="Mumbai", budget=5000)
    c.say("2 crab masala and 2 veg thali")
    c.say("I've changed my mind, though—could you take out the veg one and just keep the Crab Masalas?")
    assert [(i["name"].split(" (")[0], i["quantity"]) for i in c.cart["items"]] == [("Crab Masala", 2)]
    c.say("add a prawn curry")
    assert "shellfish" not in c.say("what is in my cart?")
