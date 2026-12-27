"""Asked to add what nobody sells, Genie says so. The live model used to bring a mutton biryani for "a dessert" and say "Done"."""

import pytest
from test_decide import auto as auto  # noqa: PLC0414
from test_genie import Chat
from test_genie import fake_llm as fake_llm  # noqa: PLC0414

from twiggy.genie import understand as u


def other(c: Chat) -> dict:
    """Another main dish of the restaurant the cart is from."""
    have = c.cart["items"][0]["name"].split(" (")[0]
    return next(d for d in c.mcp.call("get_menu", restaurant_id=c.cart["restaurant_id"])["dishes"] if d["name"].split(" (")[0] != have and not u.is_a(d["name"], {"dessert"}))


def names(c: Chat) -> list[str]:
    return [i["name"] for i in c.cart["items"]]


@pytest.mark.parametrize("city,first", [("Hyderabad", "biryani"), ("Chennai", "idli"), ("Mumbai", "idli")])
@pytest.mark.parametrize("text,what", [("add a dessert too", "dessert"), ("and something sweet", "dessert"), ("add some naan as well", "naan"), ("add a pizza", "pizza"),
                                       ("add an ice cream", "ice cream"), ("ek meetha bhi add karo", "dessert"), ("kuch meetha bhi chahiye saath mein", "dessert")])
def test_what_nobody_sells_is_not_replaced(auto, city, first, text, what):
    c = Chat("auto", city=city)
    c.say(first)
    before = names(c)
    reply = c.say(text)
    assert f"{what} is not available in {city} at the moment" in reply or f"{what} abhi {city} mein available nahi hai" in reply
    assert names(c) == before and c.orders == [] and auto["seen"] == []  # no model was needed to say so
    c.say("yes")
    assert len(c.orders) == 1  # the order shown again is the one a yes places


@pytest.mark.parametrize("text", ["honestly my evening needs a dessert with this", "yaar thoda garlic naan for the road"])
def test_a_model_cannot_double_the_dish_they_have_instead(auto, text):
    c = Chat("auto", city="Mumbai")
    c.say("idli")
    line = c.cart["items"][0]
    auto["script"] = [f"PICK {line['dish_id']} x2 | plenty", [("update_cart_item", {"dish_id": line["dish_id"], "quantity": 2})], "There is none here. Would you like something else?"]
    c.say(text)
    assert [(i["dish_id"], i["quantity"]) for i in c.cart["items"]] == [(line["dish_id"], 1)]


@pytest.mark.parametrize("text", ["honestly my evening needs a dessert, add one", "yaar throw in some garlic naan for the road", "swap it for a dessert"])
def test_a_model_cannot_slip_in_another_dish(auto, text):
    c = Chat("auto", city="Hyderabad")
    c.say("biryani")
    before, wrong = names(c), other(c)
    auto["script"] = [f"PICK {wrong['id']} x1 | goes well with it", [("add_to_cart", {"dish_id": wrong["id"]})], "There is none here. Would you like something else?"]
    c.say(text)
    assert wrong["name"] not in names(c) and names(c) == before


def test_a_model_cannot_take_out_what_was_not_named(auto):
    c = Chat("auto", city="Hyderabad")
    c.say("biryani")
    c.mcp.call("add_to_cart", dish_id=other(c)["id"])
    before = c.cart["items"]
    auto["script"] = [f"PICK {before[0]['dish_id']} x0 | gone", [("update_cart_item", {"dish_id": before[0]["dish_id"], "quantity": 0})], "There is no dessert in your cart."]
    c.say("on second thought take that dessert out of there")
    assert [i["dish_id"] for i in c.cart["items"]] == [i["dish_id"] for i in before]


@pytest.mark.parametrize("text", ["actually remove the dessert", "get the dessert out of my order", "take the dessert out", "I don't want the dessert anymore", "dessert hata do"])
def test_remove_the_dessert_when_there_is_none(auto, text):
    c = Chat("auto", city="Hyderabad")
    c.say("biryani")
    before = names(c)
    reply = c.say(text)
    assert ("no dessert in your cart" in reply or "dessert" in reply and "nahi" in reply) and names(c) == before


@pytest.mark.parametrize("city,first,text,kind", [("Chennai", "idli", "add rice", "rice"), ("Bengaluru", "masala dosa", "add a vada", "vada")])
def test_what_the_place_does_sell_is_still_added(auto, city, first, text, kind):
    c = Chat("auto", city=city)
    c.say(first)
    c.say(text)
    assert len(names(c)) == 2 and u.is_a(names(c)[1], {kind})


def test_sold_elsewhere_is_offered_and_not_denied(auto):
    c = Chat("auto", city="Bengaluru")
    c.say("masala dosa")
    assert "one order comes from one restaurant" in c.say("add a dessert too") and len(names(c)) == 1


@pytest.mark.parametrize("text,dish,wrong", [
    ("add a dessert too", "Mutton Biryani", True), ("add a dessert too", "Gulab Jamun", False), ("add rice", "Lemon Rice", False), ("add bread", "Aloo Paratha", False),
    ("add some naan", "Chettinad Chicken", True), ("add something to go with my biryani", "Chettinad Chicken", False), ("something to go with this biryani", "Paneer Biryani", True),
    ("something to go with this", "Lemon Rice", True), ("what goes well with this?", "Veg Manchurian", False), ("add something light", "Quinoa Salad", False),
    ("add a curry", "Chettinad Chicken", False), ("another biryani", "Mutton Biryani", False), ("I'm bored of dessert, add something else", "Mutton Biryani", False),
    ("swap the biryani for gulab jamun", "Mutton Biryani", True), ("something south indian as well", "Masala Dosa", False)])
def test_which_dish_is_not_what_they_asked_for(text, dish, wrong):
    assert u.not_asked_for(text, u.read(text), dish, ["Hyderabadi Chicken Biryani"]) == wrong


@pytest.mark.parametrize("text,cart,nothing", [
    ("take the dessert out", ["Mutton Biryani"], True), ("take the dessert out", ["Mutton Biryani", "Gulab Jamun"], False), ("actually no dessert", ["Mutton Biryani"], True),
    ("get the sweet thing off my order", ["Mutton Biryani"], True), ("remove the other one, I want the dosa", ["Masala Dosa", "Medu Vada"], False),
    ("drop the mutton one", ["Mutton Biryani", "Paneer Biryani"], False), ("remove it", ["Mutton Biryani"], False), ("remove the bread", ["Aloo Paratha"], False)])
def test_when_there_is_nothing_of_that_to_take_out(text, cart, nothing):
    assert u.takes_out_nothing(text, u.read(text), cart) == nothing


@pytest.mark.parametrize("text", ["something to go with this biryani", "what goes well with this?", "any side dish?", "iske saath kuch aur?"])
def test_nothing_there_goes_with_it(auto, text):
    """All that place sells is biryani: a second one is not what goes with the first."""
    c = Chat("auto", city="Hyderabad")
    c.say("biryani")
    before = names(c)
    reply = c.say(text)
    assert ("goes with it is available at" in reply and "at the moment" in reply or "abhi kuch available nahi hai" in reply) and names(c) == before and auto["seen"] == []


def test_a_model_sees_only_what_goes_with_it(auto):
    c = Chat("auto", city="Chennai")
    c.say("idli")
    fits = next(d for d in c.mcp.call("get_menu", restaurant_id=c.cart["restaurant_id"])["dishes"] if d["name"].startswith("Chettinad"))
    auto["script"] = [f"PICK {fits['id']} x1 | a good match"]
    c.say("something to go with this")
    assert len(names(c)) == 2 and names(c)[1].startswith("Chettinad")


@pytest.mark.parametrize("text,what", [("yaar throw in some garlic naan for the road", "naan abhi"), ("my evening needs a dessert, get me one with this", "dessert is"),
                                       ("my friend loves pizza, add something for her", "pizza is"), ("make it two and add a brownie", "brownie is"), ("swap it for a gulab jamun", "Gulab Jamun is")])
def test_it_only_says_so_and_offers_nothing_else(auto, text, what):
    c = Chat("auto", city="Hyderabad")
    c.say("biryani")
    before, reply = names(c), c.say(text)
    assert f"Sorry, {what}" in reply and "available" in reply and "instead" not in reply and names(c) == before and auto["seen"] == []


@pytest.mark.parametrize("name,cart,fits", [("Paneer Biryani", ["Egg Biryani (Combo)"], False), ("Egg Fried Rice", ["Mutton Biryani"], False), ("Butter Chicken", ["Jeera Rice"], True),
                                            ("Mysore Masala Dosa", ["Masala Dosa"], False), ("Medu Vada", ["Masala Dosa"], True), ("Gulab Jamun (Large)", ["Mutton Biryani"], True)])
def test_what_goes_with_what(name, cart, fits):
    assert u.accompanies(name, cart) == fits


@pytest.mark.parametrize("text", ["I'll go with the biryani", "let's go with this", "what if we go with this", "something with rice", "remove what goes with this"])
def test_going_with_a_dish_is_no_wish_for_another(text):
    assert not u.goes_beside(text, u.read(text), ["Mutton Biryani"])


@pytest.mark.parametrize("text", ["any side dish?", "what goes well with this?", "something to go with this", "iske saath kuch aur?"])
@pytest.mark.parametrize("answer", ["MORE", "hm", ""])
def test_code_offers_a_side_when_no_model_has_one(auto, text, answer):
    """Live, no model had a line for it, and the answer was "I didn't catch what to change"."""
    c = Chat("auto", city="Mumbai")
    c.say("idli")
    auto["script"] = [answer]
    reply = c.say(text)
    assert ("Shall I add" in reply or "add kar doon" in reply) and len(names(c)) == 1
    c.say("yes")
    assert len(names(c)) == 2 and u.accompanies(names(c)[1], names(c)[:1]) and c.orders == []


@pytest.mark.parametrize("text,what", [("add a burger and fries", "burger and fries are"), ("add momos and a burger", "momos and burger are"), ("get me ice cream and a pizza too", "ice cream and pizza are")])
def test_every_food_that_is_missing_is_named(auto, text, what):
    c = Chat("auto", city="Pune")
    c.say("vada pav")
    assert f"Sorry, {what} not available" in c.say(text) and len(names(c)) == 1 and auto["seen"] == []


def test_one_is_missing_and_the_other_is_added(auto):
    c = Chat("auto", city="Chennai")
    c.say("idli")
    reply = c.say("add 2 lemon rice and a burger")
    assert "burger is not available" in reply and [(i["quantity"], i["name"].split(" (")[0]) for i in c.cart["items"]] == [(1, "Idli Sambar"), (2, "Lemon Rice")] and auto["seen"] == []
