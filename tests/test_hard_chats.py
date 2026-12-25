"""Messages that went wrong when 78 new chats were tried on 25 December, and the rules that came of them."""

import pytest
from conftest import Mcp, eval_token
from test_genie import Chat
from test_genie import fake_llm as fake_llm  # noqa: PLC0414

from twiggy.config import settings
from twiggy.genie import host, planner_llm, understand
from twiggy.services.catalog import left_out


@pytest.fixture
def auto(fake_llm, monkeypatch):
    monkeypatch.setitem(vars(settings), "llm_always", False)
    return fake_llm


@pytest.fixture
def lines(auto, monkeypatch):
    """A provider that writes plain lines is awake, beside a first model that is well."""
    monkeypatch.setattr(planner_llm, "quick_line", lambda: True)
    return auto


# --- a yes with a number in it ---

@pytest.mark.parametrize("text,plain_yes", [("theek hai do mangwa do", False), ("haan do bhej do", False), ("theek hai mangwa do", True),
                                            ("haan kar do bhej do", True), ("haan, laga do", True), ("ok order two", False)])
def test_two_please_is_not_a_plain_yes(text, plain_yes):
    """"Do" is both "two" and "please". One portion was ordered for someone who had just asked for two."""
    assert understand.is_yes(text) == plain_yes and (plain_yes or understand.read(text).quantity == 2)


def test_two_please_shows_two_and_orders_nothing():
    c = Chat()
    c.say("masala dosa")
    c.say("theek hai do mangwa do")
    assert c.cart["items"][0]["quantity"] == 2 and c.orders == []
    c.say("haan")
    assert len(c.orders) == 1


# --- a summary with nothing behind it ---

def test_a_made_up_order_summary_is_withdrawn(fake_llm):
    fake = "I picked 1 × Masala Dosa (Combo) from Chaat Hub 1: rated 4.8.\n\nChaat Hub 1\n• 1 × Masala Dosa (Combo): ₹286\nTotal ₹286, about 38 min.\nShall I place this order? (yes / no)"
    fake_llm["script"] = [fake, fake]
    c = Chat("llm")
    assert "Shall I place" not in c.say("something for the monks next door") and c.cart["items"] == []


def test_models_do_not_see_our_summaries(fake_llm):
    c = Chat("llm")
    fake_llm["script"] = [[("add_to_cart", {"dish_id": "D0001"})], "A classic."]
    c.say("something for the monks next door")
    fake_llm["script"] = ["It is mild."]
    c.say("is it any good for my gran?")
    said = [m["content"] for m in fake_llm["seen"][-1]["messages"] if m["role"] == "assistant"]
    assert said and all("Total ₹" not in s and "•" not in s for s in said)


# --- questions are answered, not taken as orders ---

@pytest.mark.parametrize("text", ["kitne ka hai masala dosa", "how much is a masala dosa?", "how long will a masala dosa take and what does it cost?"])
def test_a_question_about_a_price_adds_nothing(auto, text):
    c = Chat("auto")
    reply = c.say(text)
    assert "₹" in reply and "min" in reply and c.cart["items"] == [] and not auto["seen"]
    c.say("ok two of those")
    assert c.cart["items"][0]["quantity"] == 2


def test_what_does_a_place_have(auto):
    c = Chat("auto")
    reply = c.say("is Chaat Hub 1 open now? what do they have under 300")
    assert reply.startswith("Chaat Hub 1 is open now") and c.cart["items"] == [] and not auto["seen"]
    c.say("yes")
    assert c.cart["restaurant_name"] == "Chaat Hub 1" and c.cart["total"] <= 300


def test_a_price_question_does_not_hide_an_allergy(auto):
    assert "peanut" in Chat("auto", allergens=["peanut"]).say("how much is lemon rice?")


@pytest.mark.parametrize("text", ["how much is my order?", "how long will my dosa take?", "is the masala dosa peanut free?", "which dosa is good for a sore throat?"])
def test_other_questions_are_not_for_the_price_list(text):
    assert not understand.asks_fact(text, understand.read(text))


# --- what they do not want ---

def test_no_rice_means_no_biryani_either():
    assert left_out("Mutton Biryani (Large)", ["rice"]) and left_out("Medu Vada", ["fried"]) and left_out("Pav Bhaji", ["bread"])
    assert not left_out("Masala Dosa", ["rice"], ["dosa"]) and not left_out("Quinoa Salad", ["rice"])


def test_nothing_healthy_is_not_answered_with_dessert():
    r = Mcp(eval_token(city="Bengaluru")).call("search_restaurants", query="healthy")
    names = [d["name"] for h in r["alternatives"] for d in h["dishes"]]
    assert names and not any(left_out(n, ["dessert", "fried"]) or "Rogan" in n for n in names)


@pytest.mark.parametrize("text,without,cannot_check", [("I hate coriander, order me a dosa", [], "coriander"), ("mere papa ko sugar hai, unke liye dinner", ["dessert"], "sugar"),
                                                       ("I'm keto", ["rice", "bread"], "carbs"), ("surprise me but nothing fried", ["fried"], None)])
def test_wishes_no_menu_labels_are_kept_and_owned_up_to(text, without, cannot_check):
    msg = understand.read(text)
    assert set(without) <= set(msg.without) and (not cannot_check or cannot_check in msg.uncheckable)


def test_something_else_is_not_the_hottest_thing_there_is():
    c = Chat(allergens=["dairy"])
    c.say("idli")
    before = c.cart["items"][0]
    c.say("something else please")
    menu = {d["id"]: d for d in c.mcp.call("get_menu", restaurant_id=c.cart["restaurant_id"])["dishes"]}
    was, now = menu[before["dish_id"]], menu[c.cart["items"][0]["dish_id"]]
    assert now["id"] != was["id"] and now["spice_level"] - was["spice_level"] <= 2 and now["veg_type"] != "nonveg"


def test_no_label_says_it_is_safe_for_a_diabetic(fake_llm):
    fake_llm["script"] = [[("search_restaurants", {"query": "salad"})], "Here is a sugar-safe idea: Quinoa Salad."]
    reply = Chat("llm", city="Hyderabad").say("my dad is diabetic, which salad would he like?")
    assert "sugar-safe" not in reply and "don't label sugar" in reply


# --- several people, several dishes ---

def test_one_spicy_and_one_mild(auto):
    c = Chat("auto", city="Hyderabad")
    c.say("one spicy biryani and one mild one for the kid")
    assert len(c.cart["items"]) == 2 and not auto["seen"]


def test_what_holds_for_one_does_not_hold_for_all(lines):
    lines["script"] = ["1 biryani and 1 veg biryani, vegetarian"]
    c = Chat("auto", city="Hyderabad")
    c.say("two biryanis, one for my wife who doesn't eat meat")
    menu = {d["id"]: d for d in c.mcp.call("get_menu", restaurant_id=c.cart["restaurant_id"])["dishes"]}
    assert len(c.cart["items"]) == 2 and any(menu[i["dish_id"]]["veg_type"] == "veg" for i in c.cart["items"]) and len(lines["seen"]) == 1


def test_a_wish_that_fits_no_dish_in_the_line_is_not_lost():
    assert understand.for_each("1 dosa and 1 dosa, mild") == "1 dosa and 1 mild dosa" and not understand.for_each("2 dosa and 1 idli")


def test_the_one_dish_there_is_can_still_be_had(auto):
    c = Chat("auto", city="Delhi")
    assert "naan" in (reply := c.say("butter chiken and 2 naan")) and "Butter Chicken" in reply and not auto["seen"]
    c.say("yes")
    assert "Butter Chicken" in c.cart["items"][0]["name"]


def test_whatever_is_closest_takes_the_first_one(auto):
    c = Chat("auto", city="Chennai")
    c.say("pizza")
    assert "Shall I place this order?" in c.say("fine whatever is closest to it") and not auto["seen"]


# --- the cheap way first ---

def test_a_hint_costs_one_plain_line_even_when_every_model_is_well(lines):
    lines["script"] = ["anything, mild"]
    c = Chat("auto")
    assert "Shall I place this order?" in c.say("grandpa has lost his dentures, dinner for him") and len(lines["seen"]) == 1
    c.say("something cheaper")
    assert len(lines["seen"]) == 1  # and what follows needs no model at all


def test_no_hint_found_leaves_what_code_had_read(lines):
    lines["script"] = ["anything"]
    c = Chat("auto", city="Bengaluru")
    c.say("kuch meetha ho jaye aaj")
    assert len(lines["seen"]) == 1 and c.cart["items"]


def test_minutes_are_not_money(fake_llm):
    fake_llm["script"] = ["Nothing arrives under ₹15 minutes, sorry."]
    assert "under 15 minutes" in Chat("llm").say("what is good at Chaat Hub 1?")


def test_a_summary_is_cut_from_what_models_read():
    said = {"role": "assistant", "content": "Done.\n\nChaat Hub 1\n• 1 × Dosa: ₹200\nTotal ₹200, to 5 Main St.\nShall I place this order? (yes / no)"}
    assert host._for_model(said, type("U", (), {"address": "5 Main St"})) == f"Done. {host._BY_TOOL}"


# --- found by the next 20 chats ---

def test_mild_for_one_and_spicy_for_the_other(lines):
    """Both used to get the hottest biryani there was, with a note that it was mild."""
    lines["script"] = ["1 biryani, mild and 1 biryani, spicy"]
    c = Chat("auto", city="Hyderabad")
    reply = c.say("mummy ko teekha nahi chalta, papa ko teekha hi chahiye, do biryani")
    menu = {d["id"]: d for d in c.mcp.call("get_menu", restaurant_id=c.cart["restaurant_id"])["dishes"]}
    heat = sorted(menu[i["dish_id"]]["spice_level"] for i in c.cart["items"])
    assert len(heat) == 2 and heat[0] <= 2 and heat[1] >= 3 and "samjha: mild" not in reply


def test_a_wish_said_once_holds_for_every_dish_in_a_list(auto):
    assert [d.max_spice for d in understand.split_dishes(understand.read("dosa and idli, mild"))] == [2, 2]


def test_two_changes_at_once(auto):
    c = Chat("auto", city="Delhi")
    c.say("paneer butter masala")
    c.say("make it 2 and add a dal makhani")
    assert not auto["seen"] and c.cart["items"][0]["quantity"] == 2
    c.say("remove the paneer")
    assert c.orders == [] and all("Paneer" not in i["name"] for i in c.cart["items"])


def test_a_dish_that_was_not_added_is_not_called_added(fake_llm):
    """Regression: "set it to 2 and added Dal Makhani", when only the first was done."""
    c = Chat("llm", city="Delhi")
    dish = c.mcp.call("search_restaurants", query="paneer butter masala")["restaurants"][0]["dishes"][0]
    c.mcp.call("add_to_cart", dish_id=dish["id"])
    fake_llm["script"] = [[("update_cart_item", {"dish_id": dish["id"], "quantity": 2}), ("search_restaurants", {"query": "dal makhani"})],
                          "I made it 2 and added Dal Makhani.", "I made it 2 and added Dal Makhani."]
    reply = c.say("twice that, and the lentils my nani likes")
    assert "added Dal Makhani" not in reply and "could not add Dal Makhani" in reply and c.cart["items"][0]["quantity"] == 2


@pytest.mark.parametrize("text", ["office lunch for 5 under 1200, two of them are vegetarian", "two of us are vegetarian, dinner for four"])
def test_talk_about_people_is_no_edit(text):
    msg = understand.read(text)
    assert understand.clarification(msg, True, False) is None and msg.quantity in (2, 4, 5)


def test_a_condition_is_for_a_conversation():
    text = "mutton biryani but if it costs over 250 get chicken instead"
    assert not understand.worth_restating(text, understand.read(text))


def test_hot_and_crispy_is_a_wish_even_when_it_rains(auto):
    c = Chat("auto")
    c.say("is it going to rain? anyway get me something hot and crispy")
    assert not c.cart["items"] or "Rasmalai" not in c.cart["items"][0]["name"]
    names = [d["name"] for h in c.mcp.call("search_restaurants", query="crispy")["restaurants"] for d in h["dishes"]]
    assert names and all(left_out(n, ["fried"]) for n in names)


def test_where_is_my_order_needs_no_model(auto):
    c = Chat("auto")
    c.say("masala dosa")
    reply = c.say("where is my order")
    assert "no orders to track" in reply and "Shall I place this order?" in reply and not auto["seen"]


def test_only_the_tools_this_message_can_use_are_described(fake_llm):
    c = Chat("llm")
    c.say("something for the monks next door")
    first = {t["function"]["name"] for t in fake_llm["seen"][0]["tools"]}
    assert first == {"search_restaurants", "get_menu", "add_to_cart"}
    ctx = type("C", (), {"text": "what my friends had last time", "turn": type("T", (), {"cart": {"items": [1]}})})
    assert all(host._of_use(t, ctx) for t in ("get_past_orders", "start_group_order", "update_cart_item")) and not host._of_use("cancel_order", ctx)


# --- and by the 20 after that ---

@pytest.mark.parametrize("claim", ["I swapped your Masala Dosa for Idli Sambar, spice 0/5.", "Swapped! It is milder now.", "Maine use badal diya hai.", "I've removed it for you."])
def test_a_swap_that_did_not_happen_is_not_claimed(fake_llm, claim):
    """Regression: "I swapped it for a milder one", with the old dish still in the cart."""
    c = Chat("llm")
    c.mcp.call("add_to_cart", dish_id="D0001")
    fake_llm["script"] = [claim, claim]
    reply = c.say("hmm, that one is a bit much for my gran")
    assert claim not in reply and "[app] Your reply was withdrawn" in fake_llm["seen"][-1]["messages"][-1]["content"]


def test_a_swap_a_model_only_talks_about_is_done_by_code(fake_llm):
    c = Chat("llm")
    c.say("masala dosa")
    c.mcp.call("add_to_cart", dish_id="D0001")
    old = c.cart["items"][0]["name"]
    fake_llm["script"] = ["I swapped it for you.", "I swapped it for you."]
    c.say("too expensive, something cheaper")
    assert [i["name"] for i in c.cart["items"]] != [old] or "nothing safe" in c.events[-2].get("text", "")


@pytest.mark.parametrize("had", [1, 2])
def test_one_more_and_the_total_is_the_total(auto, had):
    """Regression from the evals on Groq (#8): code did not know "badha do" (increase), so it left the message to a model."""
    c = Chat()
    c.mcp.call("add_to_cart", dish_id="D0001", quantity=had)
    c.say("ek aur badha do, teen kar do")
    assert not auto["seen"] and [i["quantity"] for i in c.cart["items"]] == [3]
    c.say("ek aur badha do")
    assert not auto["seen"] and [i["quantity"] for i in c.cart["items"]] == [4]


def test_a_quantity_a_model_only_talks_about_is_done_by_code(fake_llm):
    """Regression from the evals on Groq (#8): "ab 3 plates ho gaya hai", with two in the cart and no tool called."""
    c = Chat("llm")
    c.mcp.call("add_to_cart", dish_id="D0001", quantity=2)
    said = "Aapka Masala Dosa ab 3 plates ho gaya hai, jo aapne manga tha."
    fake_llm["script"] = [said, said]
    reply = c.say("ek aur badha do, teen kar do")
    assert said not in reply and [i["quantity"] for i in c.cart["items"]] == [3]


@pytest.mark.parametrize("text", ["I made sure it has no peanuts.", "It is made with rice.", "You could have it swapped if you like.",
                                  "Aapke cart mein 2 plates hain.", "Order 43 min mein aa jayega."])
def test_other_uses_of_those_words_are_fine(text):
    assert not host._CLAIMS_ADDED.search(text)


def test_two_dishes_stay_within_what_they_may_cost_together(auto):
    c = Chat("auto", city="Chennai")
    c.say("fish fry and a prawn curry under 900")
    assert len(c.cart["items"]) == 2 and c.cart["total"] <= 900


def test_a_question_is_not_a_wish():
    state = {}
    host._remember_wish(state, "egg biryani", understand.read("egg biryani"), True)
    host._remember_wish(state, "is it spicy?", understand.read("is it spicy?"), False)
    assert state["wish"]["plain"] and state["wish"]["min_spice"] is None


def test_not_that_but_this_is_an_order():
    assert understand.clarification(understand.read("mujhe dosa nahi chahiye, idli bhejo"), True, False) is None


def test_bring_it_back(auto):
    c = Chat("auto")
    c.say("masala dosa")
    c.say("cancel it")
    assert "Shall I place this order?" in c.say("actually bring it back") and c.orders == []


def test_an_open_wish_takes_the_model_one_step(lines):
    top = Mcp(eval_token()).call("search_restaurants")["restaurants"][0]["dishes"][0]["id"]
    lines["script"] = ["anything", f"PICK {top} x1 | a hug for a bad day"]
    c = Chat("auto")
    reply = c.say("bro I got dumped, feed me my feelings")
    assert len(lines["seen"]) == 2 and "Shall I place this order?" in reply and "A hug for a bad day." in reply


@pytest.mark.parametrize("text", ["has it left yet?", "did my food come?", "has the rider picked it up", "khana aa gaya kya", "how far is it", "any update"])
def test_asking_after_the_order_needs_no_model(auto, text):
    c = Chat("auto")
    c.say("masala dosa")
    c.say("yes")
    seen = len(auto["seen"])
    reply = c.say(text)
    assert len(auto["seen"]) == seen and "no orders to track" not in reply and " min" in reply


def test_a_dish_missing_from_the_menu_shifts_no_quantities():
    """Regression: with the first dish missing, its quantity went to the second, and the reply said the place had it all."""
    from twiggy.genie.planner_rules import RulePlanner

    p = RulePlanner.__new__(RulePlanner)
    p.limits, p.cart = type("L", (), {"max_total": None, "max_eta": None})(), {"items": []}
    menu = {"restaurant": {"cuisine": "South Indian"}, "dishes": [
        {"id": "D1", "name": "Idli Sambar", "price": 100, "rating": 4.0, "eta_minutes": 20, "veg_type": "veg", "spice_level": 1}]}
    picks, fits = p._together([understand.read("3 dosa"), understand.read("1 idli")], menu)
    assert [d and d["id"] for d in picks] == [None, "D1"] and not fits


def test_cheap_and_quick_takes_the_quickest_of_the_cheapest(auto):
    c = Chat("auto", city="Mumbai")
    c.say("cheap thali jaldi")
    hits = c.mcp.call("search_restaurants", query="thali", sort="price", limit=20)["restaurants"]
    dishes = [d for h in hits for d in h["dishes"]]
    low = min(d["price"] for d in dishes)
    assert c.cart["total"] <= low * 1.1 and c.cart["eta_minutes"] <= min(d["eta_minutes"] for d in dishes if d["price"] == low)


def test_only_one_after_all_needs_no_model(auto):
    c = Chat("auto")
    c.say("masala dosa")
    c.say("one more")
    c.say("actually only one")
    assert c.cart["items"][0]["quantity"] == 1 and not auto["seen"]


def test_is_it_available_is_answered_with_prices(auto):
    c = Chat("auto", city="Delhi")
    reply = c.say("is butter chicken available? how much")
    assert "Butter Chicken" in reply and "₹" in reply and not auto["seen"] and not c.cart["items"]


@pytest.mark.parametrize("text", [
    "without anything spicy", "I don't want anything spicy", "never spicy", "don't send spicy stuff", "anything but spicy", "not anything spicy", "nothing spicy",
    "don't give me anything too spicy", "no spicy food", "without spice", "kuch bhi teekha nahi", "she can't eat anything that's spicy"])
def test_no_to_spicy_is_never_a_wish_for_it(text):
    """Regression: "I don't want anything spicy" was read as a wish for spicy food."""
    msg = understand.read(text)
    assert msg.max_spice and msg.max_spice <= 2 and not msg.min_spice


@pytest.mark.parametrize("text", ["something spicy", "not mild", "make it spicy", "why not something spicy", "nothing but spicy food", "not spicy enough"])
def test_yes_to_spicy_stays_one(text):
    msg = understand.read(text)
    assert msg.min_spice == 3 and not msg.max_spice


@pytest.mark.parametrize("text,want", [
    ("4 dosas, 2 of them mild", [(2, None), (2, 2)]), ("3 vada pav, 1 without anything spicy", [(2, None), (1, 2)]),
    ("one spicy biryani and one mild one", [(1, None), (1, 2)])])
def test_some_of_them_are_not_extra(text, want):
    assert [(d.quantity or 1, d.max_spice) for d in understand.split_dishes(understand.read(text))] == want


@pytest.mark.parametrize("text,line", [
    ("send 3 vada pav, 1 without anything spicy", "3 vada pav, 1 mild"), ("3 vada pav, one of them mild, the kid is five", "2 vada pav and 1 mild vada pav")])
def test_three_with_one_mild_comes_to_three(lines, text, line):
    c = Chat("auto", city="Mumbai")
    lines["script"] = [line]
    c.say(text)
    menu = {d["id"]: d for d in c.mcp.call("get_menu", restaurant_id=c.cart["restaurant_id"])["dishes"]}
    assert len(lines["seen"]) == 1 and sum(i["quantity"] for i in c.cart["items"]) == 3
    assert any(menu[i["dish_id"]]["spice_level"] <= 2 for i in c.cart["items"])


def test_a_closed_place_is_called_closed_by_code(auto):
    """Regression: a model was asked to say it again, and said "isn't available"."""
    c = Chat("auto")
    assert "Spice Junction 13 is closed" in c.say("order a dessert from Spice Junction 13") and not auto["seen"] and not c.cart["items"]
