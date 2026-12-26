"""The second reader, which goes by the evidence: what it reads, what it leaves alone, and that it never orders anything."""

import pytest
from test_genie import Chat
from test_genie import fake_llm as fake_llm  # noqa: PLC0414
from test_hard_chats import auto as auto  # noqa: PLC0414

from twiggy.genie import asides, loosely, planner_llm, understand

SALAD = {"dish_id": "A", "name": "Quinoa Salad (Special)", "quantity": 3}
KHICHDI = {"dish_id": "B", "name": "Millet Khichdi (Combo)", "quantity": 2}
ONE, TWO = [SALAD], [SALAD, KHICHDI]


@pytest.mark.parametrize(("text", "items", "counts"), [
    ("ngl drop it by one bestie", ONE, {"A": 2}),
    ("On reflection I'll pass on it, could you take it out for me", ONE, {"A": 0}),
    ("Would it be alright to bump that up to 5 portions in total?", ONE, {"A": 5}),
    ("could you bump the khichdi up to 4 portions total? just keep the quinoa salad as it is, please", TWO, {"A": 3, "B": 4}),
])
def test_an_edit_is_read_by_its_evidence(text, items, counts):
    assert loosely.change(text, items).counts == counts


@pytest.mark.parametrize(("text", "items"), [
    ("remove the lassi", ONE), ("4 quinoa salad nahi chahiye", ONE), ("less oil in the salad please", ONE), ("make it 2 if it is under 300", ONE),
    ("i'm allergic to dairy, take it out", ONE), ("should i take it out?", ONE), ("take one out", TWO), ("my mother wants two", ONE), ("", ONE),
])
def test_anything_else_in_an_edit_and_it_steps_aside(text, items):
    assert loosely.change(text, items) is None


@pytest.mark.parametrize(("text", "want", "keys"), [
    ("Sori 3 Lemon Rice an 1 Masala Dosa, togeth", "3 lemon rice and 1 masala dosa", []),
    ("such a day at the office... could I grab 2 Rasmalai, bill under 500 please, and no gringer", "2 rasmalai, no ginger, under 500 rupees", []),
    ("work from home so I could really use 1 chicken kathi roll, can you gift wrap it", "1 chicken kathi roll", ["no_wrap"]),
    ("4 rava upna, oops I mean upma", "4 rava upma", []),
    ("2 thali aur 1 khichdi bhej do", "2 veg thali and 1 millet khichdi", []),
])
def test_a_first_order_is_read_by_its_dishes(text, want, keys):
    assert loosely.order(text) == (want, keys)


@pytest.mark.parametrize("text", [
    "is the rasmalai good?", "2 rasmalai or 2 gulab jamun", "chole kulche", "2 rasmalai, i have an allergy", "2 rasmalai and 3 pizza", "don't send 2 rasmalai",
    "2 rasmalai and 1 dabeli under 300", "remove 2 rasmalai", "extra spicy rasmalai",
])
def test_a_first_order_that_could_mean_more_is_left_alone(text):
    assert loosely.order(text) is None


@pytest.mark.parametrize(("text", "want"), [
    ("How much does a Chole Bhutare cost, just checkin", "how much is chole bhature?"), ("rasmalai kitne ka hai? abhi order nahi karna", "how much is rasmalai?"),
    ("whihc is more pocket-friendly between the Chettinad Chicken and the Medu Vada", "which is cheaper, chettinad chicken or medu vada?"),
    ("one more thing, how spicy is it? don't change anything else", "how spicy is it?"), ("May I ask what the total comes to once more?", "what's my total?"),
    ("make the total 4", None), ("how much is it for 3 rasmalai under 500", None), ("add a rasmalai, how much is it", None), ("which is spicier, rasmalai or dabeli", None),
])
def test_a_question_in_words_nobody_listed(text, want):
    assert loosely.question(text) == want


@pytest.mark.parametrize(("text", "right"), [
    ("1 bhl puri", "1 bhel puri"), ("Vda Pav", "vada Pav"), ("Chilli Pan... Paneer", "Chilli Paneer"), ("something vgetarian", "something vegetarian"),
    ("chicken please", "chicken please"), ("masala chai", "masala chai"), ("more rice", "more rice"), ("fish free", "fish free"), ("from my home", "from my home"),
])
def test_a_dish_name_is_put_right_only_beside_the_rest_of_it(text, right):
    assert loosely.spelled(text) == right


@pytest.mark.parametrize(("text", "agreed"), [
    ("Yes, go on and place this order of three quinoa salad", True), ("theek hai, yehi order place kar do, 3 quinoa salad", True),
    ("yes place the order of 2 quinoa salad", False), ("yes place the order of 3 quinoa salad and 1 dabeli", False), ("yes, place it with one more quinoa salad", False),
    ("3 quinoa salad", False), ("yes place the order of 3 quinoa salad?", False),
])
def test_a_yes_that_says_the_order_over_has_to_match_it(text, agreed):
    assert loosely.agrees_to(text, ONE) is agreed


def test_a_yes_to_one_of_two_dishes_is_no_yes():
    assert not loosely.agrees_to("yes place the order of 3 quinoa salad", TWO)


@pytest.mark.parametrize(("text", "want"), [
    ("biryani for four, but two plates veg and two plates meat", (2, 2)), ("one of us only eats veg while the other wants meat", (1, 1)),
    ("ek plate veg wale ke liye aur dusri plate non-veg", (1, 1)), ("2 veg and 1 chicken biryani", None), ("1 veg roll and 2 chicken", None), ("veg only, no meat", None),
])
def test_how_many_eat_meat(text, want):
    assert loosely.halves(text) == want


@pytest.mark.parametrize(("text", "again"), [
    ("another round of the exact same thing", True), ("Pichle waala order hi dobara kar dijiye", True), ("same again please last time", True),
    ("my usual again", False), ("what did i order last time", False), ("same address as before", False), ("don't repeat the last order", False), ("same as before but no onions", False),
])
def test_the_last_order_again(text, again):
    assert asides.wants_again(text, understand.read(text)) is again


def test_what_code_read_is_not_taken_back_as_unasked():
    """The check that keeps a model from growing a dish undid it, and the cart was shown again as it had been."""
    c = Chat("rules", city="Delhi")
    c.say("1 egg fried rice")
    c.say("Would it be alright to bump that up to 3 portions in total?")
    assert [i["quantity"] for i in c.cart["items"]] == [3] and c.orders == []


def test_the_veg_dish_goes_and_they_are_not_vegetarian_for_it():
    c = Chat("rules", city="Pune")
    c.say("3 chilli paneer and 2 kung pao chicken")
    c.say("please remove the vegetarian one from my order")
    assert [i["name"].split(" (")[0] for i in c.cart["items"]] == ["Kung Pao Chicken"]


def test_no_model_is_called_where_none_is_configured():
    """"Could you also add one Chettinad Chicken" where the place has none: "something broke on our side"."""
    assert not planner_llm.settings.llm_enabled and planner_llm.all_resting()
    c = Chat("auto", city="Bengaluru")
    c.say("one dal makhani")
    assert "broke" not in c.say("Could you please also add one Chettinad Chicken to my current order?")


@pytest.mark.parametrize("text", ["how long will the delivery take, no other changes", "aur delivery mein kitna waqt lagega, order waisa hi rahega"])
def test_the_minutes_are_said_and_the_cart_stays(text):
    c = Chat("rules", city="Delhi")
    c.say("1 egg fried rice")
    before = c.cart["items"]
    assert "min" in c.say(text) and c.cart["items"] == before
