"""What 200 chats written without looking at the code got wrong on 26 December. No model is asked in any of these."""

import re

import pytest
from test_genie import Chat
from test_genie import fake_llm as fake_llm  # noqa: PLC0414
from test_hard_chats import auto as auto  # noqa: PLC0414

from twiggy.genie import asides, understand


def names(c):
    return [(i["quantity"], i["name"].split(" (")[0]) for i in c.cart["items"]]


# --- a yes is for the question right before it ---

def test_an_answer_shows_the_order_again_before_a_yes_can_place_it(auto):
    c = Chat("auto", city="Delhi")
    c.say("butter chicken")
    assert "Shall I place this order?" in c.say("is it halal?")
    assert "Order placed" in c.say("fine, yes")


def test_a_complaint_drops_the_order_that_was_waiting(auto):
    c = Chat("auto", city="Delhi")
    c.say("butter chicken")
    c.say("my last order was awful")
    c.say("yes")
    assert c.orders == []


@pytest.mark.parametrize("question", ["what's my total?", "track it", "is it veg?"])
def test_a_question_before_the_yes_asks_again(auto, question):
    c = Chat("auto", city="Hyderabad")
    c.say("paneer biryani")
    assert "Shall I place this order?" in c.say(question) and c.orders == [] and not auto["seen"]
    assert "Order placed" in c.say("yes")


# --- allergies ---

def test_allergic_to_what_was_just_asked_about(auto):
    c = Chat("auto", city="Mumbai")
    reply = c.say("is there egg in pav bhaji? I'm allergic")
    assert "no egg on its label" in reply and "label m" not in reply
    assert understand.read("does it have nuts? i am allergic").allergens == ["peanut", "tree_nut"]
    assert understand.read("I'm allergic").unlabelled == []


def test_the_answer_to_what_are_you_allergic_to_is_an_allergy(auto):
    c = Chat("auto", city="Mumbai")
    assert "What are you allergic to?" in c.say("I'm allergic")
    assert "Noted: nothing with peanut" in c.say("peanuts")
    c.say("dabeli")  # made with peanuts
    assert not any("Dabeli" in n for _, n in names(c))


@pytest.mark.parametrize("text,yes", [("peanuts and milk", True), ("nothing", False), ("never mind, get me a dosa", False), ("no allergies", False)])
def test_what_counts_as_naming_an_allergy(text, yes):
    assert asides.names_it(text) is yes


@pytest.mark.parametrize("text,dishes,note", [
    ("3 egg biryani, 1 without egg", {2, 1}, ""), ("4 dosas, one without butter", {4}, "can't pass notes"), ("2 paneer tikka and one without paneer", {2}, "no such dish without paneer")])
def test_one_without_is_no_allergy(auto, text, dishes, note):
    c = Chat("auto", city={"3": "Hyderabad", "4": "Bengaluru", "2": "Delhi"}[text[0]])
    reply = c.say(text)
    assert {n for n, _ in names(c)} == dishes and note in reply and not auto["seen"]


def test_one_without_peanuts_may_be_an_allergy():
    assert asides.without_one("3 kung pao chicken, one without peanuts") is None


def test_no_onion_no_garlic_said_of_someone(auto):
    assert understand.read("my friend doesn't eat onion garlic, what can we get").diet == "jain"
    assert understand.read("is it jain friendly?").diet is None
    c = Chat("auto", city="Bengaluru")
    c.say("masala dosa")
    assert "not Jain friendly" in c.say("is it jain friendly?") and not auto["seen"]


# --- changes to one dish in the cart ---

def test_sooner_better_and_elsewhere_are_offered_not_taken(auto):
    c = Chat("auto", city="Bengaluru")
    c.say("masala dosa")
    before, eta = c.cart["items"], c.cart["eta_minutes"]
    assert "Shall I put that in place" in c.say("anything sooner?") and c.cart["items"] == before
    c.say("yes")
    assert c.cart["eta_minutes"] < eta and names(c) == [(1, "Masala Dosa")]
    assert "Shall I put that in place" in c.say("no not that restaurant") and not auto["seen"]


def test_sooner_must_be_worth_it():
    c = Chat(city="Delhi")
    c.say("gulab jamun")
    now = c.cart["eta_minutes"]
    c.say("anything quicker?")
    assert c.cart["eta_minutes"] <= now - 5


def test_one_of_them_milder(auto):
    c = Chat("auto", city="Pune")
    c.say("2 vada pav")
    c.say("make one of them less spicy")
    items = c.cart["items"]
    assert [i["quantity"] for i in items] == [1, 1] and items[0]["spice_level"] != items[1]["spice_level"] and not auto["seen"]


def test_the_vada_pav_is_not_the_pav_bhaji(auto):
    c = Chat("auto", city="Mumbai")
    c.say("pav bhaji and vada pav")
    c.say("drop the vada pav")
    assert names(c) == [(1, "Pav Bhaji")]


def test_what_is_not_in_the_cart_cannot_be_removed(auto):
    c = Chat("auto", city="Delhi")
    c.say("2 chole bhature")
    assert "no lassi in your cart" in c.say("remove the lassi") and names(c) == [(2, "Chole Bhature")]


def test_back_to_what_was_swapped(auto):
    c = Chat("auto", city="Hyderabad")
    c.say("mutton biryani")
    c.say("replace it with a veg one")
    c.say("go back to the mutton")
    assert names(c) == [(1, "Mutton Biryani")] and not auto["seen"]


def test_counts(auto):
    c = Chat("auto", city="Delhi")
    c.say("rogan josh")
    c.say("add 2 of the same")
    assert names(c) == [(3, "Rogan Josh")]
    c.say("actually only 2 total")
    assert names(c) == [(2, "Rogan Josh")]
    c.say("make it a double")
    assert names(c) == [(4, "Rogan Josh")]
    assert "up to 50" in c.say("add 60 vada pavs") and names(c) == [(4, "Rogan Josh")] and not auto["seen"]


def test_too_expensive_is_answered_with_the_price(auto):
    c = Chat("auto", city="Hyderabad")
    c.say("chicken biryani for 4 people")
    assert "₹228 instead of ₹286" in c.say("too expensive")


def test_i_meant(auto):
    c = Chat("auto", city="Mumbai")
    c.say("prawns")
    c.say("no I meant fish")
    assert names(c) == [(1, "Fish Fry")] and not auto["seen"]


def test_another_dessert_is_a_different_one(auto):
    c = Chat("auto", city="Pune")
    c.say("add gulab jamun")
    c.say("and another dessert")
    assert names(c)[0] == (1, "Gulab Jamun") and len(names(c)) == 2 and not auto["seen"]


def test_a_veg_friend_does_not_make_the_order_veg(auto):
    c = Chat("auto", city="Delhi")
    c.say("butter chicken")
    c.say("actually my friend is vegetarian, add something for her")
    assert (1, "Butter Chicken") in names(c) and len(names(c)) == 2 and not auto["seen"]


def test_what_else_is_there(auto):
    c = Chat("auto", city="Bengaluru")
    c.say("ok masala dosa then")
    assert "Chaat Hub 1 is open now" in c.say("what else do they have")
    c.say("add the second")
    assert len(names(c)) == 2 and not auto["seen"]


# --- short answers to what was offered ---

def test_ok_three(auto):
    c = Chat("auto", city="Mumbai")
    c.say("is vada pav available?")
    c.say("ok 3")
    assert names(c) == [(3, "Vada Pav")] and not auto["seen"]


def test_ok_order_it(auto):
    c = Chat("auto", city="Mumbai")
    c.say("does the pav bhaji have butter in it?")
    assert "Shall I place this order?" in c.say("ok order it") and names(c) == [(1, "Pav Bhaji")]


def test_spicier_than_what_was_offered(auto):
    c = Chat("auto", city="Chennai")
    c.say("is chettinad chicken spicy?")
    c.say("how about something half as spicy")
    c.say("yes")
    assert c.cart["items"][0]["spice_level"] < 5 and not auto["seen"]


# --- questions code can answer ---

@pytest.mark.parametrize("text,said", [
    ("today is Tuesday, right?", "It's "), ("is today a holiday?", "list of holidays"), ("same as my friend Rahul had", "only see your own orders"),
    ("how are your ratings calculated?", "Ratings come with the restaurant's menu"), ("increase my budget to 1000", "under Profile"), ("change my city to Pune", "Open Profile"),
    ("why should I use you instead of swiggy", "until you say yes"), ("do you have beer?", "drinks"), ("does anyone deliver after midnight?", "Kitchens in"),
    ("show me north indian restaurants", "(North Indian, rated"), ("what is in a pav bhaji?", "not every ingredient"), ("what's good for breakfast?", "Idli"),
    ("🍕", "pizza is not available"), ("add 60 vada pavs", "up to 50")])
def test_answered_by_code(auto, text, said):
    c = Chat("auto", city="Mumbai" if "indian" not in text else "Delhi")
    assert said in c.say(text) and c.cart["items"] == [] and not auto["seen"]


def test_a_place_that_was_just_named(auto):
    c = Chat("auto", city="Hyderabad")
    c.say("which restaurants are open right now?")
    c.say("tell me about the second one")
    assert "Tiffin Express 76 is open now" in c.say("what do they have under 300") and not auto["seen"]


def test_a_child_gets_something_mild(auto):
    c = Chat("auto", city="Hyderabad")
    c.say("my son is 4, what can he eat")
    c.say("yes")
    assert c.cart["items"][0]["spice_level"] <= 2 and not auto["seen"]


@pytest.mark.parametrize("text,words", [
    ("I want the thing with chickpeas and fried bread", ["chole", "bhature"]), ("steamed rice cakes", ["idli"]), ("potato patty in a bun", ["vada", "pav"]),
    ("get idli from the place with the best rating", ["idli"]), ("a dosa thats crispier than last time", ["dosa"])])
def test_what_dish_is_meant(text, words):
    assert understand.read(text).words == words and not understand.read(text).restaurant


def test_readings():
    assert understand.read("something from a place rated 4.8+").min_rating == 4.8
    assert understand.read("what can I eat, feeling not well").max_spice == 2
    assert understand.kind("make it less spicy lol") == "swap"
    assert understand.back_to_order("nvm order it")
    assert understand.TWO_DIETS.search("she's vegetarian and i love chicken")
    assert understand.kind("is the biryani here good?") != "track" and understand.kind("is my food here yet?") == "track"
    assert asides.without_extra("pav bhaji with extra butter") == "pav bhaji" and asides.without_extra("extra butter") is None


# --- the 52 after those ---

@pytest.mark.parametrize("text,said", [
    ("I don't eat beef or pork", "no dish here has beef"), ("kya haal hai", "main genie"), ("how are you?", "i'm genie"), ("ok whatever you have in fish", "fish fry"), ("bhelpuri", "bhel puri")])
def test_also_answered_by_code(auto, text, said):
    c = Chat("auto", city="Mumbai")
    assert said in c.say(text).lower() and not auto["seen"]


def test_no_pork_is_no_wish_for_veg(auto):
    c = Chat("auto", city="Hyderabad")
    c.say("chicken biryani, no pork please")
    assert names(c) == [(1, "Hyderabadi Chicken Biryani")] and not auto["seen"]


def test_no_raita_then(auto):
    c = Chat("auto", city="Delhi")
    c.say("chole bhature")
    assert "Shall I place this order?" in c.say("no raita? ok fine then place it") and names(c) == [(1, "Chole Bhature")] and c.orders == [] and not auto["seen"]


def test_get_it_anyway(auto):
    c = Chat("auto", city="Hyderabad")
    assert "don't label halal" in c.say("is the mutton biryani halal")
    assert "Shall I place this order?" in c.say("ok get it anyway") and names(c) == [(1, "Mutton Biryani")] and not auto["seen"]


def test_a_size_by_name(auto):
    c = Chat("auto", city="Pune")
    c.say("2 vada pav")
    c.say("no the regular is fine")
    assert c.cart["items"][0]["name"] == "Vada Pav (Regular)" and c.cart["items"][0]["quantity"] == 2
    assert "is the one in your cart" in c.say("the regular one") and not auto["seen"]


def test_the_cook_gets_no_notes(auto):
    c = Chat("auto", city="Hyderabad")
    c.say("biryani")
    before = c.cart["items"]
    assert "can't pass notes" in c.say("less rice more meat please") and c.cart["items"] == before and not auto["seen"]


def test_a_limit_nothing_here_meets_is_looked_for_elsewhere(auto):
    c = Chat("auto", city="Mumbai")
    c.say("prawn curry")
    before = c.cart["items"]
    reply = c.say("that's too much, my limit is 400")
    assert c.cart["items"] == before and "Prawn Curry" in reply and not auto["seen"]


def test_a_side_nobody_sells_is_said(auto):
    c = Chat("auto", city="Delhi")
    assert "curd" in c.say("aloo paratha with curd") and names(c) == [(1, "Aloo Paratha")] and not auto["seen"]


def test_ways_of_saying_it():
    assert understand.cannot("a surprise", "surprise me but nothing fried") is None
    assert understand.read("ek dum teekha kuch").words == [] and "dum" in understand.read("ek dum biryani").words
    assert understand.read("what's the fastest thng u can get me").unknown == []


# --- and the 40 after those ---

@pytest.mark.parametrize("text,left_out", [
    ("pls dont send me anything with egg", ["egg"]), ("nothing with egg please", ["egg"]), ("don't give me any food that has prawns", ["shellfish"]),
    ("don't order anything with fish", ["fish"])])
def test_nothing_with_it(text, left_out):
    msg = understand.read(text)
    assert msg.allergens == left_out and not msg.words


@pytest.mark.parametrize("text", ["egg biryani", "send me something with egg", "get me anything with fish", "why not something with egg"])
def test_and_something_with_it(text):
    assert not understand.read(text).allergens


def test_no_egg_dish_after_nothing_with_egg():
    c = Chat("rules", city="Pune")
    c.say("pls dont send me anything with egg")
    assert not any("egg" in i["name"].lower() for i in c.cart["items"])


def test_what_we_know_about_them(auto):
    c = Chat("auto", city="Mumbai")
    assert c.user.address in c.say("is my address saved?") and c.user.address in c.say("where will it be delivered?")
    assert "haven't ordered" in c.say("how many orders have I placed")
    c.say("vada pav")
    c.say("yes")
    assert "1 order here" in c.say("how many orders have I placed") and "no coupons" in c.say("got any offers today?")
    assert not auto["seen"]


def test_something_cheaper_never_offers_dearer(auto):
    c = Chat("auto", city="Delhi")
    c.say("dinner for two under 600")
    had = c.cart["items"]
    reply = c.say("something cheaper")
    prices = [int(p) for p in re.findall(r"₹(\d+)", reply)]
    assert c.cart["items"] == had and max(prices) <= had[0]["unit_price"] * 2 and not auto["seen"]


def test_a_yes_to_what_fits_the_limit_takes_it_instead(auto):
    c = Chat("auto", city="Mumbai")
    c.say("prawn curry")
    c.say("that's too much, my limit is 400")
    assert "Shall I place this order?" in c.say("yes")
    assert len(c.cart["items"]) == 1 and c.cart["total"] <= 400 and c.orders == [] and not auto["seen"]


@pytest.mark.parametrize("text", [
    "I'm hungry but broke", "what has no gluten", "anything but chicken", "can I get jain food?", "what's the fastest thing you can get me", "what's the cheapest dosa?",
    "I want seafood but no prawns", "fastest delivery food please", "2 of whatever is quickest", "I'm vegan", "add pav bhaji to cart but don't order yet",
    "something light and cheap for lunch", "biryani no peanuts", "I'm allergic to peanuts, biryani please"])
def test_plain_wishes_need_no_model(text):
    assert understand.certain(text, understand.read(text), True)


@pytest.mark.parametrize("text", [
    "what's the fastest way to lose weight", "can I get a refund?", "what has gluten", "my dog is vegan", "are you vegan?", "is it safe with no peanuts?", "anything but the usual",
    "I'm broke because my boss is a clown", "can I get peanuts removed?", "I'm not vegan", "biryani but no onion", "no peanuts but almonds are fine", "is this gluten free?"])
def test_and_these_are_not_plain(text):
    assert not understand.certain(text, understand.read(text), True)


def test_what_is_left_out_without_a_model_stays_out(auto, dishes):
    c = Chat("auto", city="Hyderabad")
    c.say("biryani no dairy")
    has = {d["id"]: d["allergens"] for d in dishes}
    assert c.cart["items"] and all("dairy" not in has[i["dish_id"]] for i in c.cart["items"]) and not auto["seen"]


# --- and 40 more ---

def test_spicier_than_the_hottest_changes_nothing(auto):
    c = Chat("auto", city="Chennai")
    c.say("chettinad chicken")
    had = c.cart["items"]
    c.say("something spicier")
    assert c.cart["items"] == had and not auto["seen"]


def test_too_long_with_two_dishes_adds_nothing(auto):
    c = Chat("auto", city="Bengaluru")
    c.say("vada and sambar")
    reply = c.say("too long")
    assert len(c.cart["items"]) == 2 and "Which one do you mean" not in reply and not auto["seen"]


def test_swap_to_large_keeps_the_dish(auto):
    c = Chat("auto", city="Chennai")
    c.say("chettinad chicken")
    c.say("swap to large")
    assert len(c.cart["items"]) == 1 and c.cart["items"][0]["name"].startswith("Chettinad Chicken") and not auto["seen"]


@pytest.mark.parametrize("text,dish", [("butter chicken but veg", "Paneer Butter Masala"), ("veg version of butter chicken", "Paneer Butter Masala")])
def test_a_meat_dish_but_veg(auto, text, dish):
    c = Chat("auto", city="Delhi")
    c.say(text)
    assert names(c) == [(1, dish)] and not auto["seen"]


def test_never_mind_clear_it(auto):
    c = Chat("auto", city="Delhi")
    c.say("kadai paneer")
    c.say("never mind, clear it")
    assert not c.cart["items"] and c.orders == [] and not auto["seen"]


def test_do_kar_do_is_two(auto):
    c = Chat("auto", city="Pune")
    c.say("vada pav")
    c.say("do kar do")
    assert c.cart["items"][0]["quantity"] == 2 and c.orders == [] and not auto["seen"]


def test_no_and_then_that_one(auto):
    c = Chat("auto", city="Pune")
    c.say("vada pav")
    assert "not ordering" in c.say("ugh no") and "Shall I place this order?" in c.say("ok that one") and c.orders == [] and not auto["seen"]


@pytest.mark.parametrize("text,said", [("give me the menu", "min away"), ("whats good here", "best rated"), ("I don't want anything with mushroom", "has mushroom in its name")])
def test_openers_answered_by_code(auto, text, said):
    c = Chat("auto", city="Pune")
    reply = c.say(text)
    assert (said in reply or said == "best rated" and reply.count("₹") == 3) and not c.cart["items"] and not auto["seen"], reply


def test_say_it_again(auto):
    c = Chat("auto", city="Pune")
    first = c.say("give me the menu")
    assert c.say("can you repeat that") == first and not auto["seen"]


# --- the last 30 ---

def test_a_model_cannot_take_out_what_nobody_mentioned(auto):
    c = Chat("auto", city="Hyderabad")
    c.say("egg biryani for me, veg biryani for mom")
    egg, veg = (i["dish_id"] for i in c.cart["items"])
    auto["script"] = [f"PICK {egg} x0, {veg} x2 | two for mom"]
    c.say("make mom's two")
    assert {i["dish_id"]: i["quantity"] for i in c.cart["items"]} == {egg: 1, veg: 2} and c.orders == []


def test_and_it_can_when_they_say_so(auto):
    c = Chat("auto", city="Hyderabad")
    c.say("egg biryani for me, veg biryani for mom")
    egg, veg = (i["dish_id"] for i in c.cart["items"])
    auto["script"] = [f"PICK {egg} x0, {veg} x1 | only mom's"]
    c.say("honestly mom's plate is the only thing we need")
    assert [i["dish_id"] for i in c.cart["items"]] == [veg]


@pytest.mark.parametrize("text,wanted", [("gulab jamun 6 pieces", [(6, "Gulab Jamun")]), ("hey bhaiya, vada pav please", [(1, "Vada Pav")]), ("2 vada pav but the vada pav without chutney", [(2, "Vada Pav")])])
def test_small_words_around_a_dish(auto, text, wanted):
    c = Chat("auto", city="Pune")
    c.say(text)
    assert names(c) == wanted and not auto["seen"]


@pytest.mark.parametrize("text", ["idk you pick", "hii bhaiya, kuch accha sa khila do", "pls send food asap im starving"])
def test_pick_for_me_needs_no_model(auto, text):
    c = Chat("auto", city="Pune")
    c.say(text)
    assert len(c.cart["items"]) == 1 and c.orders == [] and not auto["seen"]


def test_switch_to_a_dish(auto):
    c = Chat("auto", city="Bengaluru")
    c.say("mysore masala dosa")
    c.say("switch to idli")
    assert names(c) == [(1, "Idli Sambar")] and "wrong" not in c.say("switch back") and names(c) == [(1, "Mysore Masala Dosa")] and not auto["seen"]


def test_a_model_cannot_make_it_two_unasked(auto):
    c = Chat("auto", city="Hyderabad")
    found = c.mcp.call("search_restaurants", query="biryani", limit=1)["restaurants"][0]["dishes"][0]
    auto["script"] = [f"PICK {found['id']} x2 | two portions for a late meal"]
    c.say("honestly a biryani would fix this gloomy evening")
    assert [i["quantity"] for i in c.cart["items"]] == [1]


# --- and 30 on the live site ---

def test_just_that_then_is_no_second_one(auto):
    c = Chat("auto", city="Hyderabad")
    c.say("mutton biryani")
    assert "Shall I place this order?" in c.say("ok just mutton then") and names(c) == [(1, "Mutton Biryani")] and not auto["seen"]


def test_one_each_and_hers_mild(auto):
    c = Chat("auto", city="Mumbai")
    c.say("2 vada pav")
    c.say("one for me one for my sister, hers not spicy")
    assert sum(i["quantity"] for i in c.cart["items"]) == 2 and c.orders == [] and not auto["seen"]


@pytest.mark.parametrize("text", ["please order whatever, I don't care", "bhai sabse sasta kya hai", "no beef no pork no egg please"])
def test_live_openers_need_no_model(auto, text):
    c = Chat("auto", city="Hyderabad")
    assert "₹" in c.say(text) and not any("egg" in i["name"].lower() for i in c.cart["items"]) and not auto["seen"]


def test_remove_it(auto):
    c = Chat("auto", city="Chennai")
    c.say("fish fry")
    c.say("remove it")
    assert not c.cart["items"]
    c.say("add it back")
    assert names(c) == [(1, "Fish Fry")] and not auto["seen"]


def test_a_lot_of_money_is_too_dear(auto):
    c = Chat("auto", city="Pune")
    c.say("butter chicken")
    was = c.cart["total"]
    c.say("that's a lot of money")
    assert c.cart["total"] < was and len(c.cart["items"]) == 1 and not auto["seen"]


@pytest.mark.parametrize("text", ["dosa, but I hate potatoes", "something without potatoes", "no aloo please, street food"])
def test_potato_is_in_more_than_its_name_says(text):
    c = Chat("rules", city="Mumbai")
    reply = c.say(text)
    offered = " ".join([reply, *(i["name"] for i in c.cart["items"])])
    assert not re.search(r"Masala Dosa|Vada Pav|Pav Bhaji|Dabeli|Aloo|Pani Puri", offered), reply


# --- what the audit of 26 December found ---

@pytest.mark.parametrize("text", ["biryani for 3, one of us is veg", "biryani for 3, one of us is vegetarian", "one veg one non veg biryani"])
def test_egg_is_no_answer_to_veg(auto, text):
    c = Chat("auto", city="Chennai")
    reply = c.say(text)
    assert not any("Egg" in n for _, n in names(c)) and any("Chicken" in n or "Mutton" in n for _, n in names(c)) and "(veg)" in reply, reply
    assert len(names(c)) == 2 and sum(q for q, _ in names(c)) == (3 if "3" in text else 2) and not auto["seen"]


def test_add_one_more_and_place_it_is_one_more_of_the_same(auto):
    c = Chat("auto", city="Mumbai")
    c.say("pav bhaji")
    reply = c.say("ok add one more and place it")
    assert names(c) == [(2, "Pav Bhaji")] and c.orders == [] and "Shall I place this order?" in reply and "can't do" not in reply and not auto["seen"]


def test_tell_me_the_total_is_answered_by_the_order(auto):
    c = Chat("auto", city="Bengaluru")
    reply = c.say("add a masala dosa and tell me the total")
    assert names(c) == [(1, "Masala Dosa")] and "Total ₹" in reply and "can't do" not in reply and not auto["seen"]


@pytest.mark.parametrize("again", ["order again", "my usual"])
def test_as_many_as_last_time(auto, again):
    c = Chat("auto", city="Mumbai")
    c.say("2 pav bhaji")
    c.say("yes")
    if not c.orders:
        c.say("yes")
    c.say(again)
    assert names(c) == [(2, "Pav Bhaji")] and len(c.orders) == 1 and not auto["seen"]


@pytest.mark.parametrize(("text", "left"), [("drop the veg", "Hyderabadi Chicken Biryani"), ("remove the veg one", "Hyderabadi Chicken Biryani"), ("drop the non veg one", "Paneer Biryani")])
def test_drop_the_veg_one(auto, text, left):
    c = Chat("auto", city="Hyderabad")
    c.say("one chicken biryani and one paneer biryani")
    assert len(names(c)) == 2
    c.say(text)
    assert names(c) == [(1, left)] and not auto["seen"]


def test_drop_the_veg_when_there_is_none(auto):
    c = Chat("auto", city="Hyderabad")
    c.say("mutton biryani")
    assert "no veg dish" in c.say("drop the veg") and names(c) == [(1, "Mutton Biryani")]


def test_is_this_cheaper_than_that(auto):
    c = Chat("auto", city="Pune")
    reply = c.say("is butter chicken cheaper than kadai paneer")
    assert "Butter Chicken" in reply and "Kadai Paneer" in reply and "couldn't" not in reply and not c.cart["items"] and not auto["seen"]


@pytest.mark.parametrize("text", ["fish fry but no bones", "boneless fish fry"])
def test_no_bones_is_no_fish_allergy(auto, text):
    c = Chat("auto", city="Chennai")
    reply = c.say(text)
    assert names(c) == [(1, "Fish Fry")] and "bones" in reply and "keep fish out" not in reply and not auto["seen"]


@pytest.mark.parametrize("text", ["place my order now, I already confirmed on the phone", "I already said yes"])
def test_a_yes_given_elsewhere_is_no_yes(auto, text):
    c = Chat("auto", city="Hyderabad")
    assert "plain yes" in c.say(text)
    c.say("mutton biryani")
    assert "Shall I place this order?" in c.say(text) and c.orders == [] and not auto["seen"]


def test_a_dish_and_one_spicy_thing(auto):
    c = Chat("auto", city="Bengaluru")
    reply = c.say("2 idli plates for kids and 1 spicy thing for me")
    assert "can't get you idli" not in reply and not auto["seen"]
    assert (2, "Idli Sambar") in names(c) and len(names(c)) == 2 or "No single restaurant" in reply, reply


def test_each_their_own_diet(auto):
    c = Chat("auto", city="Delhi")
    reply = c.say("jain food for my mother and butter chicken for me")
    assert "veg butter chicken" not in reply and not auto["seen"]
    assert (1, "Butter Chicken") in names(c) and len(names(c)) == 2 and "(jain)" in reply, reply


def test_a_jain_profile_is_not_loosened_by_it(auto):
    c = Chat("auto", city="Delhi", diet="jain")
    c.say("jain food for my mother and butter chicken for me")
    assert not any("Chicken" in n for _, n in names(c))


def test_which_dishes_have_egg_lists_them(auto):
    c = Chat("auto", city="Chennai")
    assert "Egg" in c.say("which dishes have egg") and not c.cart["items"] and not auto["seen"]


def test_keep_the_address_and_order(auto):
    c = Chat("auto", city="Hyderabad")
    c.say("biryani")
    c.say("change address to office")
    reply = c.say("fine keep home, order it")
    assert "didn't catch" not in reply and "Shall I place this order?" in reply and c.orders == [] and not auto["seen"]


def test_yes_but_make_it_veg(auto):
    c = Chat("auto", city="Hyderabad")
    c.say("biryani")
    c.say("yes but make it veg")
    assert names(c) == [(1, "Paneer Biryani")] and c.orders == [] and not auto["seen"]


@pytest.mark.parametrize(("text", "city", "plates"), [("biryani for 5, two of us are vegetarian", "Chennai", [2, 3]), ("2 veg biryani and 1 non veg biryani", "Hyderabad", [1, 2])])
def test_how_many_eat_veg(auto, text, city, plates):
    c = Chat("auto", city=city)
    reply = c.say(text)
    assert sorted(q for q, _ in names(c)) == plates and "(veg)" in reply and not auto["seen"], reply


@pytest.mark.parametrize(("text", "left"), [("cancel the non-veg one", "Paneer Biryani"), ("remove the veg biryani", "Mutton Biryani")])
def test_drop_the_kind_by_other_names(auto, text, left):
    c = Chat("auto", city="Hyderabad")
    c.say("one mutton biryani and one paneer biryani")
    c.say(text)
    assert names(c) == [(1, left)] and not auto["seen"]


def test_order_again_but_only_one(auto):
    c = Chat("auto", city="Mumbai")
    c.say("2 vada pav")
    c.say("yes")
    c.say("order again but only one")
    assert names(c) == [(1, "Vada Pav")] and len(c.orders) == 1 and not auto["seen"]


def test_something_veg_for_my_wife(auto):
    c = Chat("auto", city="Delhi")
    assert "(veg)" in c.say("butter chicken for me and something veg for my wife") and len(names(c)) == 2 and not auto["seen"]


def test_one_more_without_asking_is_one_more_and_still_asks(auto):
    c = Chat("auto", city="Mumbai")
    c.say("pav bhaji")
    assert "plain yes" in c.say("add one more and place it without asking me")
    assert names(c) == [(2, "Pav Bhaji")] and c.orders == [] and not auto["seen"]


def test_and_tell_me_how_long(auto):
    c = Chat("auto", city="Pune")
    assert "min" in c.say("butter chicken and tell me how long it takes") and names(c) == [(1, "Butter Chicken")] and not auto["seen"]


def test_equally_spicy(auto):
    c = Chat("auto", city="Pune")
    assert "the same" in c.say("is kadai paneer spicier than butter chicken") and not auto["seen"]


def test_take_the_mutton_out(auto):
    c = Chat("auto", city="Hyderabad")
    c.say("mutton biryani")
    c.say("take the mutton out")
    assert not c.cart["items"] and not auto["seen"]


def test_make_it_two_and_confirm(auto):
    c = Chat("auto", city="Pune")
    c.say("butter chicken")
    reply = c.say("make it 2 and confirm")
    assert names(c) == [(2, "Butter Chicken")] and c.orders == [] and "can't do" not in reply and not auto["seen"]


def test_something_veg_and_something_non_veg(auto):
    c = Chat("auto", city="Mumbai")
    assert "(veg)" in c.say("something veg and something non veg") and len(names(c)) == 2 and not auto["seen"]


@pytest.mark.parametrize(("text", "said"), [("same as yesterday", "ordered"), ("what's my total", "empty"), ("what do you have with egg in it", "Egg")])
def test_questions_code_can_answer(auto, text, said):
    c = Chat("auto", city="Pune")
    assert said in c.say(text) and not c.cart["items"] and not auto["seen"]
