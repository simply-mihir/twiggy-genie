"""The shortcuts that make a message cheap must not make it less safe."""

import time

import pytest
from conftest import Mcp, eval_token
from sqlalchemy import text

from twiggy.db import User, engine, read, write
from twiggy.errors import TwiggyError
from twiggy.genie import tools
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
