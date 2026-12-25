"""The shortcuts that make a message cheap must not make it less safe."""

import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from conftest import Mcp, eval_token
from sqlalchemy import event, text
from test_genie import Chat
from test_genie import fake_llm as fake_llm  # noqa: PLC0414

from twiggy.db import Token, User, engine, read, write
from twiggy.errors import TwiggyError
from twiggy.genie import host, planner_llm, tools
from twiggy.services import auth, checkout


def _turn():
    """A user as Genie has just loaded them, and the token it made for this message."""
    user = auth.authenticate(eval_token(), ("eval",))[0]
    with write() as s:
        raw = auth.issue(s, user.id, "genie", 600)
    auth.remember(raw, user)
    return user, raw


def test_a_remembered_token_ends_with_the_turn_and_only_serves_genie():
    user, raw = _turn()
    assert auth.authenticate(raw, ("genie",))[0].id == user.id
    assert auth.authenticate(raw, ("mcp", "eval")) is None  # the REST API does not take it
    auth.revoke(raw)
    assert auth.authenticate(raw, ("genie",)) is None


def test_it_is_forgotten_after_a_while_and_then_read_from_the_database():
    user, raw = _turn()
    auth.remember(raw, user, seconds=-1)
    assert auth.authenticate(raw, ("genie",))[0] is not user


def test_genies_own_token_is_never_written_down_and_ends_with_the_turn():
    user = _turn()[0]
    raw = auth.for_this_turn(user)
    with read() as s:
        assert s.get(Token, auth._digest(raw)) is None
    assert auth.authenticate(raw, ("genie",))[0] is user and auth.authenticate(raw, ("mcp", "eval", "session")) is None
    auth.remember(raw, user, seconds=-1, stored=False)  # a long turn: the user is read again, the token still holds
    again = auth.authenticate(raw, ("genie",))[0]
    assert again is not user and again.id == user.id and auth.authenticate(raw, ("mcp", "eval", "session")) is None
    auth._turns[auth._digest(raw)][1].expires_at = time.time() - 1
    assert auth.authenticate(raw, ("genie",)) is None
    raw = auth.for_this_turn(user)
    auth.revoke(raw)
    assert auth.authenticate(raw, ("genie",)) is None


def test_a_profile_saved_while_the_cart_was_locked_counts_after_the_wait(dishes, restaurants):
    """The cart is busy, an allergy is saved meanwhile, and then the dish is added: it must meet the new profile."""
    user, _ = _turn()
    dish = next(d for d in dishes if "dairy" in d["allergens"] and d["veg_type"] == "veg"
                and restaurants[d["restaurant_id"]]["is_open"] and restaurants[d["restaurant_id"]]["city"] == user.city)
    result = []

    def add():
        try:
            result.append(checkout.add_to_cart(user, dish["id"]))
        except TwiggyError as e:
            result.append(e.code)

    with write() as s:
        checkout._lock_cart(s, user.id)
        waiting = threading.Thread(target=add)
        waiting.start()
        time.sleep(0.4)
        assert not result
        s.get(User, user.id).allergens = ["dairy"]
    waiting.join(10)
    assert result == ["ALLERGEN_BLOCKED"]


def test_two_messages_at_once_cannot_both_take_a_conversation():
    user = _turn()[0]
    cid = host._claim(user.id, None)[0]
    host._save(cid, user.id, [], {}, auth.for_this_turn(user))
    with ThreadPoolExecutor(8) as pool:
        assert sum(x is not None for x in pool.map(lambda _: host._claim(user.id, cid), range(8))) == 1
    assert host._claim(_turn()[0].id, cid)[0] != cid  # someone else's id opens a new conversation, and shows nothing


def test_what_a_message_costs_the_database(fake_llm):
    """Counted, so that it does not creep up again: each statement is a trip to the database and work for a small server."""
    c = Chat("rules", city="Bengaluru")
    c.say("masala dosa")
    seen = []
    listener = lambda conn, cur, stmt, *_: seen.append(stmt)  # noqa: E731
    event.listen(engine, "before_cursor_execute", listener)
    try:
        c.say("make it 2")
        assert len(seen) <= 11, seen
    finally:
        event.remove(engine, "before_cursor_execute", listener)


def test_an_allergy_saved_in_the_middle_of_a_turn_counts_at_once(dishes, restaurants):
    user, raw = _turn()
    dish = next(d for d in dishes if "dairy" in d["allergens"] and d["veg_type"] == "veg"
                and restaurants[d["restaurant_id"]]["is_open"] and restaurants[d["restaurant_id"]]["city"] == user.city)
    Mcp(raw).call("add_to_cart", dish_id=dish["id"])
    with write() as s:
        s.get(User, user.id).allergens = ["dairy"]
    remembered = auth.authenticate(raw, ("genie",))[0]
    assert remembered.allergens == []  # the copy is old, and still nothing gets past
    for attempt in (lambda: checkout.add_to_cart(remembered, dish["id"]), lambda: checkout.preview(remembered)):
        with pytest.raises(TwiggyError) as e:
            attempt()
        assert e.value.code == "ALLERGEN_BLOCKED"


def test_a_connection_that_died_while_resting_is_replaced():
    with engine.connect() as c:
        c.connection.dbapi_connection.close()
        record = c.connection._connection_record
    record.info["used"] = time.monotonic() - 3600
    with read() as s:
        assert s.scalar(text("SELECT 1")) == 1


def test_genie_only_skips_the_socket_for_its_own_server(monkeypatch):
    assert tools._local["app"]  # the test server serves the MCP address Genie is given
    monkeypatch.setattr(tools, "_local", {})
    monkeypatch.setitem(vars(tools.settings), "mcp_url", "https://mcp.example.com/mcp")

    async def here():
        tools.serve_locally(object())
    import asyncio
    asyncio.run(here())
    assert tools._local == {}


def test_every_conversation_starts_with_the_same_words(fake_llm):
    """What a provider has seen before does not count towards its limits, but only up to the first difference."""
    for who in (Chat("llm", diet="veg", allergens=["peanut"]), Chat("llm", city="Delhi")):
        fake_llm["script"] = ["What are you in the mood for?"]
        who.say("something light")
    first, second = fake_llm["seen"][0], fake_llm["seen"][-1]
    assert first["messages"][0] == second["messages"][0] and first["tools"] == second["tools"]
    assert first["messages"][0]["role"] == "system" and "peanut" in str(first["messages"][1:]) and "Delhi" in str(second["messages"][1:])


@pytest.mark.parametrize("said,fits", [
    ("on tokens per day (TPD): Limit 200000, Used 198388, Requested 2299. Please try again in 4m56.784s.", True),
    ("on tokens per day (TPD): Limit 200000, Used 199900, Requested 700. Please try again in 4m20s.", False),
    ("on input tokens per minute (ITPM): Limit 7000, Used 3467, Requested 4075. Please try again in 4.6s.", True),
    ("on tokens per minute (TPM): Limit 8000, Used 7900, Requested 3337. Please try again in 24s.", False),
    ("You exceeded your current quota. Please retry in 12h11.6s.", False),
])
def test_a_refusal_says_whether_something_small_still_fits(fake_llm, said, fits):
    fake_llm["says"], fake_llm["script"] = said, [429, "anything, vegetarian"]
    Chat("auto").say("something for the monks next door")
    assert len(fake_llm["seen"]) == 1 + fits


def test_a_model_may_write_null_for_what_it_leaves_out(fake_llm, monkeypatch):
    """Groq checks a tool call against the schema we sent, and throws the whole answer away if null is not in it."""
    nothing = dict.fromkeys(("cuisine", "diet", "max_price", "min_spice", "user_said_max_minutes", "user_said_max_total", "veg_only", "limit"))
    fake_llm["script"] = [[("search_restaurants", {"query": "dosa"} | nothing)], [("add_to_cart", {"dish_id": "D0001", "quantity": None, "why": None})], "Done."]
    c = Chat("llm")
    c.say("something for the monks next door")
    assert c.events[-1]["engine"] == "llm" and [i["quantity"] for i in c.cart["items"]] == [1]
    sent = fake_llm["seen"][0]["tools"]
    assert "null" not in json.dumps(sent)  # only Groq needs it said, on every step
    monkeypatch.setitem(vars(planner_llm.settings), "llm_base_url", "https://api.groq.com/openai/v1")
    for tool in planner_llm._tools_for("fake", sent):
        spec = tool["function"]["parameters"]
        for name, field in spec["properties"].items():
            assert name in spec.get("required", []) or "null" in field["type"] and None in field.get("enum", [None]), (tool["function"]["name"], name)
