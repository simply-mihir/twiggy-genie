"""The shortcuts that make a message cheap must not make it less safe."""

import json
import time

import pytest
from conftest import Mcp, eval_token
from sqlalchemy import text
from test_genie import Chat
from test_genie import fake_llm as fake_llm  # noqa: PLC0414

from twiggy.db import User, engine, read, write
from twiggy.errors import TwiggyError
from twiggy.genie import planner_llm, tools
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
