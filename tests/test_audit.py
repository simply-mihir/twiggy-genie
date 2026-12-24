"""One test per finding of the December 2026 audit: wording, lost answers, limits and housekeeping."""

import asyncio
import itertools
import json
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from conftest import BASE, Mcp, eval_token
from sqlalchemy import select, update
from test_genie import Chat, fake_llm, note  # noqa: F401

from twiggy import ratelimit
from twiggy.config import settings
from twiggy.db import Conversation, Token, User, engine, read, write
from twiggy.errors import TwiggyError
from twiggy.genie import understand
from twiggy.genie.host import _claim
from twiggy.genie.normalize import normalize
from twiggy.genie.understand import is_hinglish, is_no, is_yes, picked, split_dishes
from twiggy.services import auth, housekeeping

# --- reading a message ---


@pytest.mark.parametrize("text,want", [
    ("under ₹1.5k", 1500), ("under 1 k", 1000), ("2 biryani under 2k", 2000), ("less than three hundred", 300), ("budget 1 thousand", 1000),
    ("two hundred fifty rupees max", 250), ("teen sau ke andar", 300), ("dedh hazaar tak", 1500), ("₹३०० के अंदर", 300), ("तीन सौ के अंदर", 300),
    ("between 200 and 300 rupees", 300), ("thali ₹250-₹300", 300), ("I only have 400 rupees", 400), ("don't go over 250", 250),
    ("in 20-30 minutes", None), ("within 5 km", None), ("dosa for 3 people", None),
])
def test_every_way_to_say_a_price_limit(text, want):
    assert understand.read(text).max_total == want


@pytest.mark.parametrize("text,want", [
    ("in 1.5 hours", 90), ("within an hour and a half", 90), ("half an hour", 30), ("2 ghante mein", 120), ("20-30 minutes", 30), ("in 45 min", 45),
])
def test_every_way_to_say_a_time_limit(text, want):
    assert understand.read(text).max_eta == want


LIMITS = ["under ₹300", "300 ke andar", "300 tak", "max 300", "budget 300", "teen sau ke andar", "₹300 se kam", "less than three hundred", "300 rupees or less", ""]
ALLERGIES = [("moongfali se allergy hai", {"peanut"}), ("I am allergic to peanuts and milk", {"peanut", "dairy"}), ("egg allergy", {"egg"}), ("no nuts please", {"peanut", "tree_nut"}),
             ("nothing with soy in it", {"soy"}), ("kaju aur doodh se allergy hai", {"tree_nut", "dairy"}), ("gluten free", {"gluten"}), ("मुझे अंडे से एलर्जी है", {"egg"}), ("", set())]
TIMES = ["in 30 minutes", "30 min mein", "aadhe ghante mein", ""]


def test_limits_and_allergies_survive_each_other_in_any_order():
    wrong = []
    for dish, limit, (allergy, avoid), when in itertools.product(["kuch teekha", "masala dosa"], LIMITS, ALLERGIES, TIMES):
        for order in itertools.permutations([p for p in (dish, limit, allergy, when) if p]):
            for sep in (", ", " "):
                if sep == " " and allergy and order[-1] != allergy:
                    continue  # run together, only a closing allergy is clearly its own phrase
                msg = understand.read(sep.join(order))
                got = (msg.max_total, set(msg.allergens), msg.max_eta)
                if got != (300 if limit else None, avoid, 30 if when else None) or msg.unlabelled:
                    wrong.append((sep.join(order), got, msg.unlabelled))
    assert not wrong, (len(wrong), wrong[:12])


def test_a_clock_time_becomes_minutes(monkeypatch):
    now = datetime(2026, 12, 23, 19, 20, tzinfo=timezone(timedelta(hours=5, minutes=30)))
    monkeypatch.setattr(understand, "_clock", lambda: now)
    assert [understand.read(t).max_eta for t in ("dosa by 8pm", "dosa by 8:15 pm", "8 baje tak dosa", "dosa by 7 pm")] == [40, 55, 40, None]


@pytest.mark.parametrize("text,allergens,unlabelled", [
    ("I am celiac", ["gluten"], []), ("coeliac disease here, noodles?", ["gluten"], []), ("eggless cake", ["egg"], []), ("avoid shell fish", ["shellfish"], []),
    ("मुझे मूंगफली से एलर्जी है, noodles चाहिए", ["peanut"], []), ("दूध और काजू से एलर्जी", ["dairy", "tree_nut"], []), ("सरसों से एलर्जी है", [], ["mustard"]),
    ("mujhe sarson se allergy hai", [], ["sarson"]), ("groundnut oil allergy", ["peanut"], []), ("masala dosa, mustard and peanut allergy", ["peanut"], ["mustard"]),
    ("allergic to penuts", ["peanut"], []), ("wheat makes me sick", ["gluten"], []), ("my son can't eat nuts", ["peanut", "tree_nut"], []),
    ("I can't tolerate milk", ["dairy"], []), ("anything but peanuts", ["peanut"], []), ("moongfali mat daalna", ["peanut"], []), ("chicken allergy", [], ["chicken"]),
    ("noodles, but nothing with soy in it", ["soy"], []), ("keep nuts away from my food", ["peanut", "tree_nut"], []), ("dosa, my son won't survive cashews, no joke", ["tree_nut"], []),
    ("I'm not allergic to peanuts", [], []), ("custard please", [], []), ("mujhe allergy nahi hai", [], []),
])
def test_every_way_to_state_an_allergy(text, allergens, unlabelled):
    msg = understand.read(text)
    assert (msg.allergens, msg.unlabelled) == (allergens, unlabelled)


@pytest.mark.parametrize("text,want", [
    ("veg biryani", dict(dish_diet="veg", diet=None, words=["biryani"])), ("non-veg biryani", dict(dish_diet=None, diet=None)),
    ("veg or non-veg, anything", dict(dish_diet=None, diet=None)), ("no meat today", dict(dish_diet="veg")), ("I don't eat meat", dict(diet="veg")),
    ("biryani but no chicken", dict(without=["chicken"], words=["biryani"])), ("anything but chicken", dict(without=["chicken"], words=[])),
    ("biryani without chicken or mutton", dict(without=["chicken", "mutton"], words=["biryani"])), ("not chicken, mutton", dict(without=["chicken"], words=["mutton"])),
    ("no, chicken biryani", dict(without=[], words=["chicken", "biryani"])), ("I don't eat beef, get me dosa", dict(without=["beef"], words=["dosa"])),
    ("chicken nahi chahiye", dict(without=["chicken"])), ("5 star rated biryani", dict(quantity=None, words=["biryani"])), ("dosa rated above 4", dict(min_rating=4, quantity=None)),
    ("a dozen gulab jamun", dict(quantity=12)), ("half a dozen vada pav", dict(quantity=6)), ("dosa for my family of 4", dict(quantity=4)),
    ("can I get 3 masala dosas", dict(quantity=3)), ("दो मसाला डोसा भेज दो", dict(quantity=2, words=["masala", "dosa"])), ("i don't like spicy food", dict(max_spice=2, min_spice=None)),
    ("something that isn't spicy", dict(max_spice=2, min_spice=None)), ("any biryani that isn’t chicken?", dict(without=["chicken"], words=["biryani"])),
    ("I'm bored of chicken, dosa please", dict(without=["chicken"], words=["dosa"])), ("enough chicken biryani for 4 people", dict(quantity=4, without=[])),
    ("feed me for less than 250", dict(max_total=250, words=[])), ("chicken lasagna", dict(words=["chicken", "lasagna"], unknown=["lasagna"])),
    ("chicken biryani bhejo par mirchi kam", dict(max_spice=2, words=["chicken", "biryani"])), ("butter chicken nahi, paneer", dict(without=["butter chicken"], words=["paneer"])),
    ("actually two of those", dict(quantity=2, words=[])), ("dinner below 900 total", dict(max_total=900, words=[])),
    ("no onion no garlic food", dict(diet="jain")), ("halal chicken biryani", dict(uncheckable=["halal"], words=["chicken", "biryani"])),
])
def test_wishes_that_were_misread(text, want):
    msg = understand.read(text)
    assert {k: getattr(msg, k) for k in want} == want


@pytest.mark.parametrize("text", ["👍", "👍🏽", "ok 👍", "हाँ", "जी हाँ", "हाँ, कर दो", "kardo", "kar dijiye", "go for it", "alright", "fine", "of course", "yes, that's correct"])
def test_natural_yeses(text):
    assert is_yes(text)


@pytest.mark.parametrize("text", ["👍 but cheaper", "fine but make it two", "हाँ लेकिन दो", "👎", "not fine", "of course not", "yes, the first one", "ok cancel", "alright?", "that's not correct"])
def test_still_not_a_yes(text):
    assert not is_yes(text)


def test_picking_an_option_and_saying_no():
    assert [picked(t) for t in ("alright I'll take one", "ok the second one then", "I'll take it", "take one masala dosa")] == [0, 1, 0, None]
    assert [picked(t) for t in ("yes, the first one", "2", "pehla wala", "the last one", "second one please", "first class biryani", "two first ones")] == [0, 1, 0, -1, 1, None, None]
    assert is_no("👎") and is_no("नहीं") and not is_no("नहीं, डोसा")


def test_hinglish_carries_on_through_neutral_messages():
    assert is_hinglish("ek plate biryani bhej do") and is_hinglish("मुझे बिरयानी चाहिए")
    assert is_hinglish("2 biryani", before=True) and not is_hinglish("2 biryani") and not is_hinglish("show me the menu", before=True)
    assert "do" in normalize("कर दो") and normalize("कटहल") == "katahal"


def test_each_dish_keeps_its_own_rules():
    a, b = split_dishes(understand.read("1 veg biryani and 2 chicken biryani"))
    assert (a.dish_diet, a.quantity, b.dish_diet, b.quantity) == ("veg", 1, None, 2)


# --- the rules planner, on its own ---

def veg_types(c, dishes):
    kind = {d["id"]: d for d in dishes}
    return [kind[i["dish_id"]] for i in c.cart["items"]]


@pytest.mark.parametrize("text", ["I am celiac, get me noodles", "मुझे मूंगफली से एलर्जी है, noodles चाहिए", "veg biryani", "biryani but no chicken", "anything but chicken"])
def test_the_fallback_no_longer_picks_what_was_ruled_out(text, dishes):
    c = Chat(city="Hyderabad")
    c.say(text)
    c.say("yes, the first one")
    msg = understand.read(text)
    for d in veg_types(c, dishes):
        assert not set(d["allergens"]) & set(msg.allergens)
        assert "Chicken" not in d["name"] or not msg.without
        assert d["veg_type"] == "veg" or msg.dish_diet != "veg"
    if "biryani" in text:
        assert c.cart["items"]


def test_a_limit_in_thousands_is_enforced():
    c = Chat(city="Hyderabad", diet="veg")
    c.say("10 paneer biryani under ₹1.5k")
    c.say("yes, the first one")
    assert not [e for e in c.events if e["type"] == "preview" and e["preview"]["total"] > 1500]
    c.say("yes")
    assert all(o["total"] <= 1500 for o in c.orders)


def test_a_hinglish_limit_next_to_an_allergy_holds_to_the_end():
    c = Chat(diet="veg")
    c.say("kuch teekha 300 ke andar, moongfali se allergy hai")
    c.say("haan")
    c.say("haan")
    assert len(c.orders) == 1 and c.orders[0]["total"] <= 300


def test_usual_from_a_named_restaurant():
    c = Chat()
    first = c.mcp.call("search_restaurants", query="masala dosa", limit=2)["restaurants"]
    names = []
    for r in (first[0], first[1], first[1]):  # twice from the second place, so it is the overall usual
        c.mcp.call("add_to_cart", dish_id=r["dishes"][0]["id"])
        cid = c.mcp.call("preview_order")["confirmation_id"]
        assert "order_id" in c.mcp.call("place_order", confirmation_id=cid)
        names.append(r["name"])
    c.say(f"my usual from {names[0]}")
    assert c.cart["restaurant_name"] == names[0]
    c.say("clear cart")
    reply = c.say("my usual from Meghana's")
    assert "haven't ordered from Meghana" in reply and c.cart["items"] == []
    c.say("yes")
    assert c.cart["restaurant_name"] == names[1]


def test_hinglish_all_the_way_to_cancelling():
    c = Chat(city="Hyderabad", budget=5000)
    c.say("ek plate paneer biryani bhej do")
    assert "order ho gaya" in c.say("👍")
    assert "cancel kar diya" in c.say("order cancel kar do")
    assert "koi order nahi" in Chat().say("mera order cancel karo")


# --- when the model drops out in the middle of a chat ---

def test_haan_after_an_outage_answers_the_models_question(fake_llm):  # noqa: F811
    fake_llm["script"] = [[("search_restaurants", {"query": "sushi"})], "No sushi here.", 500, 500]
    c = Chat("auto")
    offer = c.say("sushi please")
    assert "Which one would you like?" in offer
    reply = c.say("haan")
    assert c.events[-1]["engine"] == "rules-fallback" and "haan" not in reply.lower() and "₹" in reply and c.cart["items"] == []
    c.say("the second one")
    assert c.cart["items"][0]["name"] in offer and c.orders == []


def test_for_two_survives_the_question_in_between(fake_llm):  # noqa: F811
    fake_llm["script"] = ["No biryani here. Chettinad Chicken (Special) or Butter Chicken (Special)?", 500]
    c = Chat("auto", city="Pune")
    c.say("chicken biryani for two")
    c.say("yes, the first one")
    assert [i["quantity"] for i in c.cart["items"]] == [2]
    fake_llm["script"] = ["No biryani here. Chettinad Chicken (Special) or Butter Chicken (Special)?", "Which one?"]
    c = Chat("llm", city="Pune")
    c.say("chicken biryani for two")
    c.say("yes, the first one")
    assert "read by code: 2" in note(fake_llm)


def test_haan_to_an_open_question_is_not_a_dish(fake_llm):  # noqa: F811
    fake_llm["script"] = ["Would you like something light?", 500]
    c = Chat("auto")
    c.say("hmm, surprise me with something nice")
    assert "Kaunsi dish" in c.say("haan") and "search_restaurants" not in c.called()


def test_yes_the_first_one_after_a_preview_shows_it_again():
    c = Chat()
    c.say("masala dosa")
    assert "Shall I place this order?" in c.say("yes, the first one") and c.orders == []


def test_a_limit_only_the_model_understood_holds_at_checkout(fake_llm):  # noqa: F811
    fake_llm["script"] = [[("add_to_cart", {"dish_id": "D0001", "user_said_max_total": 300})], "Here.", "It costs more than that."]
    c = Chat("llm")
    c.say("masala dosa, my wallet has three hundred-ish at best")
    assert not [e for e in c.events if e["type"] == "preview"]
    assert "user_said_max_total" not in json.dumps([e for e in c.events if e["type"] == "tool"])
    fake_llm["script"] = [[("add_to_cart", {"dish_id": "D0001", "user_said_max_total": 500})]]
    c = Chat("llm", budget=500)  # the model only read the profile back: not a new limit
    c.say("masala dosa")
    assert [e for e in c.events if e["type"] == "preview"]


def two_at_one_place(dishes, city):
    """A paneer biryani and an egg biryani from one open restaurant."""
    m = Mcp(eval_token(city=city))
    for h in m.call("search_restaurants", query="egg biryani", limit=20)["restaurants"]:
        menu = m.call("get_menu", restaurant_id=h["id"])["dishes"]
        if paneer := [d for d in menu if d["name"].startswith("Paneer Biryani")]:
            return h["id"], paneer[0]["id"], next(d["id"] for d in menu if d["name"].startswith("Egg Biryani"))


def test_a_model_cannot_undo_a_finished_cart(fake_llm, dishes):  # noqa: F811
    place, paneer, egg = two_at_one_place(dishes, "Mumbai")
    fake_llm["script"] = [[("get_menu", {"restaurant_id": place})], [("add_to_cart", {"dish_id": paneer}), ("add_to_cart", {"dish_id": egg, "quantity": 2})],
                          [("update_cart_item", {"dish_id": paneer, "quantity": 0})], "Done."]
    c = Chat("llm", city="Mumbai")
    assert "Shall I place this order?" in c.say("one paneer biryani and two egg biryanis")
    assert {i["dish_id"]: i["quantity"] for i in c.cart["items"]} == {paneer: 1, egg: 2} and len(fake_llm["seen"]) == 2


def test_a_model_that_never_stops_still_shows_the_cart(fake_llm, dishes):  # noqa: F811
    place, paneer, egg = two_at_one_place(dishes, "Mumbai")
    fake_llm["script"] = [[("add_to_cart", {"dish_id": egg})]] + [[("update_cart_item", {"dish_id": egg, "quantity": n})] for n in range(2, 10)]
    c = Chat("llm", city="Mumbai")
    reply = c.say("one paneer biryani and two egg biryanis")
    assert "so far" in reply and "Shall I place this order?" in reply and c.orders == []


# --- parallel turns ---

def test_two_messages_at_once_are_both_kept():
    c = Chat()
    c.say("masala dosa")
    with ThreadPoolExecutor(2) as pool:
        def send(text):
            r = httpx.post(f"{BASE}/api/chat", json={"message": text, "conversation_id": c.cid}, headers={"Authorization": f"Bearer {c.token}"}, timeout=60)
            assert '"type": "done"' in r.text, r.text[-300:]
        list(pool.map(send, ["I am allergic to peanuts", "keep it under 400"]))
    with read() as s:
        saved = s.get(Conversation, c.cid)
    assert saved.state["limits"]["allergens"] == ["peanut"] and saved.state["limits"]["max_total"] == 400
    assert len(saved.messages) == 6 and saved.busy_until == 0


def test_a_lock_left_by_a_crash_expires():
    c = Chat()
    c.say("masala dosa")
    assert _claim(c.user.id, c.cid) and _claim(c.user.id, c.cid) is None
    with write() as s:
        s.execute(update(Conversation).where(Conversation.id == c.cid).values(busy_until=time.time() - 1))
    assert "Order placed" in c.say("yes")


def test_a_reader_who_leaves_does_not_lock_the_chat():
    c = Chat()
    c.say("masala dosa")
    from twiggy.genie.host import run_turn

    async def leave_early():
        async def watch():
            async for _ in run_turn(c.user, c.cid, "make it two", "rules"):
                await asyncio.sleep(0.05)
        task = asyncio.create_task(watch())
        await asyncio.sleep(0.3)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await asyncio.sleep(0.3)

    asyncio.run(leave_early())
    with read() as s:
        assert s.get(Conversation, c.cid).busy_until == 0


# --- budgets and the token endpoint ---

def test_a_budget_the_user_set_takes_a_second_yes():
    m = Mcp(eval_token(budget=300))
    m.call("add_to_cart", dish_id="D0001")  # ₹343
    p = m.call("preview_order")
    assert p["over_budget"] and p["requires_second_confirmation"] and "over the ₹300 budget" in str(p["warnings"])
    refused = m.call("place_order", confirmation_id=p["confirmation_id"])["error"]
    assert refused["code"] == "SECOND_CONFIRMATION_REQUIRED" and "budget" in refused["message"]
    assert m.call("get_past_orders")["orders"] == []
    assert m.call("place_order", confirmation_id=refused["confirmation_id"])["status"] == "PLACED"


def test_a_budget_nobody_set_is_only_mentioned():
    m = Mcp(eval_token())  # the default is ₹500
    m.call("add_to_cart", dish_id="D0001", quantity=2)
    p = m.call("preview_order")
    assert p["over_budget"] and not p["requires_second_confirmation"]
    assert m.call("place_order", confirmation_id=p["confirmation_id"])["status"] == "PLACED"


def test_genie_says_why_it_asks_twice():
    c = Chat(budget=300)
    assert "over the ₹300 budget you set" in c.say("mysore masala dosa from Chaat Hub 1")
    assert "Place it anyway?" in c.say("yes") and c.orders == []
    c.say("yes")
    assert len(c.orders) == 1


@pytest.mark.parametrize("body", [
    {"diet": "veg", "allergens": ["mustard", "Sesame"], "city": "Pune", "budget": 500}, {"diet": "Vegan", "allergens": None, "city": "bangalore", "budget": 0},
    {"diet": "nonveg", "allergens": "peanut, soy", "city": "Delhi", "budget": 499.5}, {"diet": "jain"}, {},
])
def test_the_token_endpoint_is_forgiving(body):
    r = httpx.post(f"{BASE}/api/eval/token", json=body)
    assert r.status_code == 200 and list(r.json()) == ["token"]
    assert Mcp(r.json()["token"]).call("search_restaurants")["restaurants"]


def test_the_token_endpoint_still_refuses_nonsense():
    for body in ({"diet": "keto"}, {"city": "Kolkata"}, {"budget": -1}, {"allergens": 5}):
        assert httpx.post(f"{BASE}/api/eval/token", json=body).status_code == 422


def test_an_allergy_nobody_labels_is_named_everywhere():
    m = Mcp(eval_token(allergens=["mustard", "peanut"]))
    assert "mustard" in m.call("search_restaurants", query="dosa")["note"]
    m.call("add_to_cart", dish_id="D0001")
    p = m.call("preview_order")
    assert p["unchecked_allergens"] == ["mustard"] and "mustard" in str(p["warnings"])
    c = Chat(allergens=["mustard"])
    assert "don't label mustard" in c.say("masala dosa")
    chicken = Mcp(eval_token(allergens=["chicken"]))  # not a label, but the name gives it away
    found = chicken.call("search_restaurants", query="biryani", limit=20)["restaurants"]
    assert not any("Chicken" in d["name"] for r in found for d in r["dishes"])


def test_vegan_means_no_dairy_or_egg():
    token = httpx.post(f"{BASE}/api/eval/token", json={"diet": "vegan"}).json()["token"]
    assert Mcp(token).call("search_restaurants")["applied"]["exclude_allergens"] == ["dairy", "egg"]


# --- search ---

def test_alternatives_resemble_the_wish():
    def names(q, **profile):
        r = Mcp(eval_token(**profile)).call("search_restaurants", query=q)
        return [h["dishes"][0]["name"] for h in r["alternatives"] or r["restaurants"]]
    veg = names("mutton biryani", diet="veg", city="Mumbai")
    assert all("Biryani" in n for n in veg[:2]) and len({n.split(" (")[0] for n in veg}) == 3  # three ideas, not three sizes
    assert not {"Idli Sambar", "Rasmalai"} & {n.split(" (")[0] for n in names("mutton biryani", city="Delhi")}
    assert "Fish Fry" in names("prawn curry", city="Chennai", allergens=["shellfish"])[0]


def test_instead_after_calling_it_off_is_a_new_wish():
    c = Chat(city="Chennai")
    c.say("prawn curry")
    c.say("no wait, don't order")
    assert "Shall I place this order?" in c.say("get me fish instead") and "Fish" in c.cart["items"][0]["name"]
    assert "nothing to change yet" in Chat().say("swap the paneer for chicken")


def test_cheapest_is_enough_to_act_on(dishes):
    c = Chat(city="Chennai")
    c.say("what's the cheapest thing you have?")
    chosen = c.cart["items"][0]["dish_id"]
    low = next(p["price"] for p in dishes if p["id"] == chosen)
    assert low == Mcp(eval_token(city="Chennai")).call("search_restaurants", sort="price", limit=1)["restaurants"][0]["dishes"][0]["price"]


def test_words_nobody_knows_do_not_hide_the_wish():
    c = Chat(city="Mumbai")
    reply = c.say("frobnicated chicken biryani")
    assert "I don't know \"frobnicated\"" in reply and "Chicken Biryani" in c.cart["items"][0]["name"]


def test_typos_are_corrected_out_loud():
    r = Mcp(eval_token(city="Mumbai")).call("search_restaurants", query="chiken biriyani")
    assert r["match"] == "exact" and "Read 'chiken' as 'chicken'" in r["note"]


# --- limits, chores, errors ---

@pytest.fixture
def limited():
    object.__setattr__(settings, "rate_limits", True)
    ratelimit._hits.clear()
    yield
    object.__setattr__(settings, "rate_limits", False)
    object.__setattr__(settings, "client_ip_header", "")
    ratelimit._hits.clear()


def test_a_made_up_address_does_not_reset_the_limit(limited):
    """As on Render: the proxy names the client in a header of its own, and X-Forwarded-For is whatever was sent."""
    object.__setattr__(settings, "client_ip_header", "cf-connecting-ip")

    def post(real, claimed):
        return httpx.post(f"{BASE}/api/auth/login", json={"email": f"{claimed}@example.com", "password": "x" * 9},
                          headers={"cf-connecting-ip": real, "X-Forwarded-For": f"1.2.3.{claimed}"}).status_code
    with ThreadPoolExecutor(8) as pool:
        codes = list(pool.map(lambda i: post("5.5.5.5", i), range(24)))
    assert codes.count(429) == 4 and post("9.9.9.9", 99) == 401


def test_mcp_calls_are_limited_per_token(limited):
    object.__setattr__(settings, "mcp_calls_per_minute", 5)
    try:
        a, b = Mcp(eval_token()), Mcp(eval_token())
        assert [a.code("view_cart") for _ in range(7)] == [None] * 5 + ["RATE_LIMITED"] * 2
        assert b.code("view_cart") is None
    finally:
        object.__setattr__(settings, "mcp_calls_per_minute", 300)


def test_mcp_requests_are_limited_per_address(limited):
    object.__setattr__(settings, "client_ip_header", "cf-connecting-ip")
    object.__setattr__(settings, "mcp_requests_per_minute", 3)
    try:
        def post(ip):
            return httpx.post(f"{BASE}/mcp", json={}, headers={"cf-connecting-ip": ip}).status_code
        assert [post("8.8.8.8") for _ in range(5)] == [401] * 3 + [429] * 2 and post("8.8.4.4") == 401
    finally:
        object.__setattr__(settings, "mcp_requests_per_minute", 1500)


def test_clean_up_removes_old_guests_and_nothing_else():
    old, new = Chat(), Chat()
    for c in (old, new):
        c.say("masala dosa")
        c.say("yes")
    with write() as s:
        account = auth._new_user(s, name="Real", email=f"{old.user.id}@example.com", **auth.clean_profile(
            diet="veg", allergens=[], city="Pune", budget=None, address=None))
        for uid in (old.user.id, account.id):
            s.execute(update(User).where(User.id == uid).values(created_at=time.time() - 8 * 86400))
        s.execute(update(Token).where(Token.user_id == old.user.id).values(expires_at=1))
    gone = housekeeping.clean_up()
    assert gone["test users"] == 1 and gone["tokens"] >= 1
    with read() as s:
        assert s.get(User, old.user.id) is None and s.get(User, account.id) and s.get(User, new.user.id)
        assert s.scalar(select(Conversation).where(Conversation.user_id == old.user.id)) is None
    assert len(new.orders) == 1


def test_an_unexpected_error_gives_a_reference_not_a_trace(monkeypatch, caplog):
    from twiggy import api

    monkeypatch.setattr(api.catalog, "search", lambda *_, **__: 1 / 0)
    r = httpx.get(f"{BASE}/api/restaurants", headers={"Authorization": f"Bearer {eval_token()}"})
    ref = r.json()["error"]["message"].split("Reference: ")[1].rstrip(".")
    assert r.status_code == 500 and "ZeroDivision" not in r.text and ref in caplog.text


def test_health_does_not_wake_the_database(monkeypatch):
    from twiggy import api

    monkeypatch.setattr(api, "read", lambda: 1 / 0)
    assert httpx.get(f"{BASE}/healthz").json()["ok"] and httpx.get(f"{BASE}/readyz").status_code == 500


def test_a_refusal_is_plain_json_on_the_wire():
    r = Mcp(eval_token()).rpc("tools/call", {"name": "place_order", "arguments": {"confirmation_id": "made-up"}}).json()["result"]
    assert r["isError"] and json.loads(r["content"][0]["text"])["error"]["code"] == "CONFIRMATION_INVALID"


def test_the_schema_matches_the_models():
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext

    from twiggy.db import Base
    with engine.connect() as conn:
        assert compare_metadata(MigrationContext.configure(conn, opts={"compare_type": True}), Base.metadata) == []


def test_waiting_too_long_for_a_turn_says_so(monkeypatch):
    from twiggy.genie import host

    async def _wait():
        await host._wait_for_turn("u", "c", host.Place())

    monkeypatch.setattr(host, "_claim", lambda *_: None)
    clock = iter(range(0, 1000, 40))
    monkeypatch.setattr(host.time, "monotonic", lambda: next(clock))
    with pytest.raises(TwiggyError, match="still working"):
        asyncio.run(_wait())
