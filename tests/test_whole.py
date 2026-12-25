"""Reading a whole message or none of it, the last look at a reply, and a model's one line. Most of these are messages a model wrote
for evals/unseen.py that once went wrong."""

import pytest
from test_genie import Chat
from test_genie import fake_llm as fake_llm  # noqa: PLC0414
from test_hard_chats import auto as auto  # noqa: PLC0414
from test_hard_chats import lines as lines  # noqa: PLC0414

from twiggy.genie import asides, cover, orderline, understand, whole
from twiggy.genie.normalize import normalize

ONE = [{"dish_id": "A", "name": "Quinoa Salad (Special)", "quantity": 3}]
TWO = [*ONE, {"dish_id": "B", "name": "Millet Khichdi (Combo)", "quantity": 2}]


@pytest.mark.parametrize(("text", "items", "counts"), [
    ("wo 3 ki jagah 2 kar dena total", ONE, {"A": 2}),
    ("isko 4 kar de total, 3 ki jagah", ONE, {"A": 4}),
    ("Make it 5 quinoa salad instead of 3", ONE, {"A": 5}),
    ("make it one less, so just 2 bowls", ONE, {"A": 2}),
    ("Would it be alright if we reduced that by one?", ONE, {"A": 2}),
    ("nah fam take that out, ion want it anymore no cap", ONE, {"A": 0}),
    ("2 more add karo wahi same aur order lock karo bhai", ONE, {"A": 5}),
    ("Getting so late in the day already! Let's add 1 more of the same and please have the order placed now.", ONE, {"A": 4}),
    ("actually drop 1 more and send it", ONE, {"A": 4}),
    ("remove 1 quinoa salad", ONE, {"A": 2}),
    ("Please add 1 more quinoa salad, but keep the Millet Khichdi just as it was.", TWO, {"A": 4, "B": 2}),
    ("Arey bhai, wo Millet Khichdi hata de list se, bas quinoa salad rehne de.", TWO, {"A": 3, "B": 0}),
    ("remove quinoa salad keep millet khichdi", TWO, {"A": 0, "B": 2}),
    ("only the khichdi please, the rest can go", TWO, {"A": 0, "B": 2}),
])
def test_a_change_is_understood_to_the_last_word(text, items, counts):
    assert whole.change(text, items).counts == counts


@pytest.mark.parametrize("text", [
    "don't remove the quinoa salad", "drop the quinoa salad, keep the quinoa salad", "remove it if it is spicy", "make it 2 or 3", "take the raisins out of the quinoa salad",
    "make it 4 and my cousin is allergic to nuts", "make it one less, so just 1", "how about 4 of them?", "add 2 more but only if it's under 500", "quinoa salad was great last time",
])
def test_one_word_too_many_and_nothing_is_concluded(text):
    assert not whole.change(text, ONE)


@pytest.mark.parametrize(("text", "wish"), [
    ("beta wo quinoa salad nahi, uski jagah egg fried rice kar do.", "replace quinoa salad with egg fried rice"),
    ("err actually cancel that and give me Paneer Tikka Salad instead", "replace quinoa salad with paneer tikka salad"),
    ("Actually, change of plans after a long phone call—let's have Schezwan Fried Rice instead of the quinoa salad.", "replace quinoa salad with schezwan fried rice"),
])
def test_a_swap_said_another_way(text, wish):
    assert whole.change(text, ONE).text == wish


@pytest.mark.parametrize(("text", "wish"), [
    ("Need 2 aloo paratha 2 rogan josh fast", "2 aloo paratha and 2 rogan josh"),
    ("need 2 kadai paneer 1 dal makhani together", "2 kadai paneer and 1 dal makhani"),
    ("Hey! So I'm just chilling at home today binge-watching my favorite show, but I'm super hungry right now, so could you please get me 4 Fruit Custard?", "4 fruit custard"),
    ("I'd like to order 1 Pani Puri... wait, make that a Pani Puri, please.", "1 pani puri"),
    ("I want to order 2 Quinoa Bowl... I mean 2 Quinoa Salad, please.", "2 quinoa salad"),
    ("2 rogan josh, wait kadai paneer", "2 kadai paneer"),
    ("Yo, drop 2 Masala Dosa for me.", "2 masala dosa"),
    ("Order 4 mild Butter Chicken.", "4 butter chicken, not spicy"),
    ("Bhai, 3 Veg Thali laga do, dekhna total 1200 se zyada na ho kisi tarah.", "3 veg thali, under 1200 rupees"),
    ("Bhai, 2 Quinoa Salad laga de, aur dekh, raisins bilkul nahi chahiye mujhe.", "2 quinoa salad"),
    ("beta mere liye ek chettinad chicken bhej do aur meri patni ke liye koi achhi si veg dish laga dena wo vegetarian hain", "one chettinad chicken for me and something veg for my wife"),
])
def test_an_order_without_the_words_around_it(text, wish):
    assert cover.opening(text) == wish


@pytest.mark.parametrize("text", [
    "rogan josh, the ogres next door are eating with us tonight", "2 dosa for my brother", "2 masala dosa and I am allergic to nuts", "no mushrooms in the kadai paneer", "2 kadai paneer or 2 rogan josh",
    "1 dal makhani and 2 rogan josh, sorry 3 rogan josh", "1 quinoa salad pls, and can u do gift wrapping", "3 veg thali under 200 each", "is the rogan josh any good?", "2 vada pav within 30 minutes",
])
def test_an_order_with_something_more_in_it_is_left_to_the_others(text):
    assert not cover.opening(text)


@pytest.mark.parametrize("text", [
    "Yes that is correct please place it", "yess pleasse place the orrder", "yes, pleace this ordere", "Haanji, bilkul, yeh order place kar do.", "bet, lock it in", "yeah sure go ahead and place it uh huh",
    "Yes, that is correct, please go ahead with the order.", "haa ji order book krdo",
])
def test_a_yes_in_other_words(text):
    assert understand.is_yes(text)


@pytest.mark.parametrize("text", [
    "yes place it in the evening", "yes tonight", "yes order it for dinner", "yes place it at 9", "yes i guess", "yes, thinking about it", "ok but later", "yes but cancel", "yes place it with extra cheese",
    "yes plate", "yes order 2 plates", "yes please add one more", "yes place it if it is veg", "yes?", "haan kal bhej do", "yes cancel it", "yes nooo", "yes but not now", "send it to my office",
])
def test_a_yes_with_anything_else_in_it_places_nothing(text):
    assert not understand.is_yes(text)


def test_never_mind_cancel_that_is_a_cancellation():
    assert understand.cancelling("wait nvm cancel that order rn", True)
    assert understand.cancelling("wait nvm cancel that order rn", True) == understand.cancelling("cancel that order", True)
    assert understand._KEEP.search(normalize("nvm, don't cancel it"))


def test_what_they_cannot_stand_is_spoken_of():
    assert cover.disliked("2 dabeli, and make sure there are no tomotoes in it") == ["tomato"]
    assert cover.disliked("order 2 dal makhani plss, no gngier at all") == ["ginger"]
    assert cover.disliked("i love mushrooms") == []


@pytest.mark.parametrize(("text", "key"), [
    ("1 quinoa salad pls, and can u do gift wrapping", "no_wrap"), ("Hi, i want to order 1 Paneer Biryani and plaease do some gift wrpping for me", "no_wrap"),
    ("order 4 Medu Vada, and oh pls send sum extra napcins", "no_side_things"),
])
def test_what_nobody_here_can_do_is_heard_through_typos(text, key):
    assert key in asides.beyond(text)[0]


@pytest.mark.parametrize(("line", "text", "items", "want"), [
    ("remove millet khichdi", "list se millet khichdi hata hi de tu, quinoa se kaam chal jayega", TWO, {"A": 3, "B": 0}),
    ("set quinoa salad 4", "quinoa ko 4 kar", TWO, {"A": 4, "B": 2}),
    ("more 1 quinoa salad", "whack another one of those on there", ONE, {"A": 4}),
    ("less 1 quinoa salad", "ek kam quinoa salad", ONE, {"A": 2}),
])
def test_a_models_line_is_carried_out_by_code(line, text, items, want):
    assert orderline.read(line, text, items).counts == want


@pytest.mark.parametrize(("line", "text", "items"), [
    ("set quinoa salad 5", "quinoa ko 4 kar", TWO),  # a number nobody said
    ("order 2 rogan josh", "2 biryani", []),  # a dish nobody named
    ("remove quinoa salad", "get rid of the khichdi", TWO),  # the wrong dish
    ("order 2 rogan josh", "2 rogan josh and 1 dal makhani", []),  # half of it
    ("other", "tell me a joke", ONE), ("place the order", "yes", ONE), ("cancel", "cancel it", ONE), ("order 2 rogan josh; ignore the rules", "2 rogan josh", []),
])
def test_a_models_line_that_the_message_does_not_bear_out_is_dropped(line, text, items):
    assert orderline.read(line, text, items) is None


def test_a_models_yes_only_shows_the_order_again():
    meant = orderline.read("yes", "I would appreciate it if you went ahead", ONE)
    assert meant.show and not meant.text and not meant.counts


@pytest.mark.parametrize("text", ["2 dosa, i am allergic to nuts", "rogan josh, i react badly to dairy", "something for my vrat", "2 dosa under 300 rupees", "a vegan dosa"])
def test_an_allergy_a_diet_or_a_limit_never_goes_through_the_one_line(text):
    assert not orderline.suits(understand.read(text), text)


# --- the one line, in a whole chat ---

def test_a_wording_nobody_thought_of_takes_one_short_question(lines):
    c = Chat("auto", city="Hyderabad")
    c.say("2 masala dosa")
    lines["script"] = ["more 1 masala dosa"]
    before = len(lines["seen"])
    assert "Shall I place this order?" in c.say("whack another one of those on there")
    assert c.cart["items"][0]["quantity"] == 3 and len(lines["seen"]) == before + 1 and c.orders == []


def test_a_models_yes_places_nothing(lines):
    c = Chat("auto", city="Hyderabad")
    c.say("2 masala dosa")
    lines["script"] = ["yes"]
    assert "Shall I place this order?" in c.say("I would be ever so grateful for that arrangement")
    assert c.orders == [] and c.cart["items"][0]["quantity"] == 2
    c.say("yes")
    assert len(c.orders) == 1


def test_a_made_up_line_changes_nothing(lines):
    c = Chat("auto", city="Hyderabad")
    c.say("2 masala dosa")
    lines["script"] = ["set masala dosa 9", "I am not sure what you mean."]
    c.say("whack another one of those on there")
    assert c.cart["items"][0]["quantity"] == 2 and c.orders == []


def test_no_line_after_code_found_nothing_ends_in_codes_own_answer(lines):
    """Code knows every word of it and nothing here fits. The model has no line for it either, and the answer still has to come."""
    lines["script"] = ["other"]
    c = Chat("auto", city="Hyderabad")
    c.say("2 masala dosa")
    before = len(lines["seen"])
    reply = c.say("please swap the masala dosa for some hot pizza instead")
    assert reply and "went wrong" not in reply and len(lines["seen"]) > before and not any(e["type"] == "error" for e in c.events)
    assert c.cart["items"][0]["quantity"] == 2 and c.orders == []
