"""The two things that cannot be taken back: placing an order and cancelling one. Only a message that is nothing else may do it."""

import pytest
from test_genie import Chat

from twiggy.genie import cover, understand, whole

YES = ["yes", "ok", "haan", "go ahead", "place it", "send it", "confirm", "sure", "perfect", "lock it in", "kar do", "sounds good"]
WITH_SOMETHING = [
    "to my office", "to my mom's place", "to another address", "at 9 pm", "tomorrow", "later", "in an hour", "after 30 minutes", "tonight at 10", "for the weekend", "shaam ko", "kal",
    "thodi der baad", "but not now", "but wait", "but only one", "but make it two", "but make it 2", "with extra cheese", "without onions", "no onions", "less spicy", "but veg", "if it is veg",
    "if it's under 300", "if there are no peanuts", "unless it has nuts", "only if it comes in 20 minutes", "with a coke", "and a naan", "and add 1 more", "one more", "twice",
    "and one for my friend", "for two people", "for 3", "from another restaurant", "from somewhere closer", "but cheaper", "with the coupon", "with cod", "cash on delivery", "and call me",
    "and gift wrap it", "to the hospital", "not", "no", "nahi", "mat karo", "don't", "never", "wait", "hold on", "actually no", "maybe", "i think", "probably", "i guess", "not sure",
    "after you check for peanuts", "but i'm allergic to nuts", "half of it", "except the dosa", "minus the dosa", "just the dosa", "instead of the dosa", "same as last time", "again", "in 2 orders",
    "split it", "is it spicy", "how much", "what about naan", "when i say so", "once my friend confirms", "when i get home", "next week", "ek aur", "thoda ruk ke", "bina pyaaz", "agar veg hai to",
    "par sirf ek", "par kam teekha", "office pe", "ghar nahi office", "mummy ke ghar",
]


def agreed(text: str) -> bool:
    return understand.is_yes(text) or understand.is_yes(whole.said_alone(text))


@pytest.mark.parametrize("yes", YES)
def test_a_yes_with_something_attached_is_no_yes(yes):
    assert agreed(yes)
    assert [t for b in WITH_SOMETHING for t in (f"{yes} {b}", f"{yes}, {b}", f"{b}, {yes}", f"{b} {yes}") if agreed(t)] == []


@pytest.mark.parametrize("text", ["incorrect", "yes replace", "na, yes", "that would be great", "bet", "cheers", "i suppose", "if you could add a naan", "sure thing, but make it two", "i think we can add one more"])
def test_words_that_only_look_like_a_yes(text):
    assert not agreed(text)


@pytest.mark.parametrize("text", ["Yes, I think we can go ahead and place this order.", "Yes, please proceed with placing this order.", "Haanji, sab theek hai, ab order place kar do.", "If it's okay, please go ahead and place this order.",
                                  "That would be wonderful, please go ahead.", "bet, lock it in fr", "cheers, yeah — go ahead and place this order.", "yes na"])
def test_a_yes_in_many_words(text):
    assert agreed(text)


@pytest.mark.parametrize("text", ["cancel it", "please cancel my order, i changed my mind", "nvm cancel that order", "wait nvm cancel that order rn", "cancel kar do bhai", "can you cancel my order", "cancel the order its taking too long",
                                  "Arre bhai ruko ruko, wo order cancel kar de, nahi mangwana ab.", "I'm so sorry, but something came up and I actually need to cancel that order.", "Wait cncel the order I just placed", "cancel it i don't want it"])
def test_a_plain_wish_to_cancel(text):
    assert understand.cancelling(text, True) == "order"


@pytest.mark.parametrize("text", ["i didn't cancel", "why was it cancelled", "did you cancel it?", "is it cancelled", "cancel only the naan", "cancel the coke", "should i cancel?", "i might cancel", "my friend cancelled",
                                  "cancel that, actually no keep it", "cancel? no", "no cancel", "cancel tomorrow's order", "cancel my zomato order", "cancel my subscription", "if it takes over an hour cancel it",
                                  "i'll cancel if it's not here in 10 minutes", "cancel it, no wait don't", "cancel kyu hua"])
def test_talk_of_cancelling_cancels_nothing(text):
    assert understand.cancelling(text, True) != "order"


def test_a_placed_order_survives_talk_of_cancelling():
    c = Chat(city="Hyderabad")
    c.say("2 masala dosa")
    c.say("yes")
    for text in ("my friend cancelled", "should i cancel?", "cancel the coke"):
        assert "haven't cancelled" in c.say(text) and c.orders[0]["status"] != "CANCELLED"
    c.say("ok cancel my order")
    assert not [o for o in c.orders if o["status"] != "CANCELLED"]


@pytest.mark.parametrize("text", ["actually cancel the whole thing please", "cancel that one", "please cancel, ordered by mistake", "cancel what i just ordered", "cancel karwa do yaar", "i wish to cancel my order", "can we cancel that",
                                  "go ahead and cancel it", "cancel that order, i'm not hungry anymore", "cancel it, it's too expensive", "stop, cancel it", "Cancel!!"])
def test_more_plain_wishes_to_cancel(text):
    assert understand.cancelling(text, True) == "order"


@pytest.mark.parametrize("text", ["what does cancel do", "should've cancelled", "shouldn't cancel", "cancel that one dosa", "rather not cancel", "what happens to the cancelled thing"])
def test_more_talk_of_cancelling(text):
    assert understand.cancelling(text, True) != "order"


@pytest.mark.parametrize("text", ["incorrect", "that's wrong", "no this is wrong", "not what i asked for", "yeh galat hai", "you got my order wrong"])
def test_a_complaint_changes_nothing_and_asks_what_to_change(text):
    c = Chat(city="Hyderabad")
    c.say("2 masala dosa")
    assert "Tell me what to change" in (reply := c.say(text)) or "Kya badalna hai" in reply
    assert c.cart["items"][0]["quantity"] == 2 and c.orders == []


def test_a_few_words_that_ask_for_no_more_never_make_the_cart_grow():
    had, now = [{"dish_id": "A", "name": "Masala Dosa (Large)", "quantity": 2}], [{"dish_id": "A", "name": "Masala Dosa (Large)", "quantity": 4}]
    assert cover.grew("hmm that looks odd", had, now) == {"A": 2}
    for text in ("double it", "2 more", "one more", "another", "my brother is joining", "add masala dosa", "same again"):
        assert cover.grew(text, had, now) == {}


@pytest.mark.parametrize("text,more", [
    ("mere office par deliver kar dena, saved address nahi, baaki wahi hai", False), ("please send it to my office, everything else stays the same", False),
    ("nvm take the Masala Dosa out im not feeling it at all", False), ("deliver the masala dosa to my office and not to my home", False),
    ("i was told the veg one is nicer, is that right", False), ("no no please don't add more of the masala dosa", False),
    ("we are hungry so make it two more of the masala dosa", True), ("my wife wants one as well so please get her that", True),
    ("bhai ek aur masala dosa bhi bhej do jaldi se", True), ("actually i want the masala dosa for my brother as well", True), ("please add the masala dosa for my friend who is here", True)])
def test_a_dish_in_the_cart_grows_only_if_they_ask_for_more(text, more):
    had, now = [{"dish_id": "A", "name": "Masala Dosa (Large)", "quantity": 2}], [{"dish_id": "A", "name": "Masala Dosa (Large)", "quantity": 4}]
    assert cover.grew(text, had, now) == ({} if more else {"A": 2})


@pytest.mark.parametrize("text,stays", [("ek aur bana do total teen aur order place kar do", False), ("one more, three in total, and place the order now", False),
                                        ("surprise me with a dessert", True), ("add something for my friend", True), ("add one gulab jamun", True), ("yes add it", True), ("the second one please", True)])
def test_a_dish_nobody_asked_for_does_not_stay_in_the_cart(text, stays):
    had = [{"dish_id": "A", "name": "Chocolate Brownie (Large)", "quantity": 2}]
    assert cover.uninvited(text, had, [*had, {"dish_id": "B", "name": "Rasmalai", "quantity": 1}]) == ({} if stays else {"B": 0})
    assert cover.uninvited(text, had, [{"dish_id": "B", "name": "Rasmalai", "quantity": 1}]) == {}  # a swap


@pytest.mark.parametrize("text,yes", [("Yes, put the order through.", True), ("put it through please", True), ("don't put the order through", False), ("can you put the order through to my office", False),
                                      ("put the order through tomorrow", False), ("put the order through?", False), ("yes put it through but make it two", False)])
def test_putting_an_order_through(text, yes):
    assert understand.is_yes(text) is yes
