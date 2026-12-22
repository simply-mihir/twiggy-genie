"""The contract, over the wire: schemas, auth, guardrails, confirmation flow, order lifecycle."""

import time
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest
from conftest import BASE, eval_token
from sqlalchemy import update

from twiggy.db import Confirmation, Order, write

CONTRACT = {"search_restaurants", "get_menu", "add_to_cart", "view_cart", "preview_order", "place_order",
            "track_order", "cancel_order"}


def buy(c, dish="D0001", quantity=1):
    c.call("add_to_cart", dish_id=dish, quantity=quantity)
    return c.call("place_order", confirmation_id=c.call("preview_order")["confirmation_id"])


# --- schemas and auth ---

def test_tools_have_typed_schemas(client):
    tools = {t["name"]: t for t in client().rpc("tools/list").json()["result"]["tools"]}
    assert CONTRACT <= set(tools)
    for t in tools.values():
        assert t["description"] and t["inputSchema"]["type"] == "object" and t["outputSchema"]["properties"], t["name"]
    assert tools["place_order"]["inputSchema"]["required"] == ["confirmation_id"]


def test_no_tool_accepts_an_address(client):
    for t in client().rpc("tools/list").json()["result"]["tools"]:
        assert not [p for p in t["inputSchema"].get("properties", {}) if "address" in p], t["name"]


@pytest.mark.parametrize("header", [{}, {"Authorization": "Bearer nope"}, {"Authorization": "Basic abc"}, {"Authorization": "Bearer"}])
def test_mcp_needs_a_valid_token(header):
    r = httpx.post(f"{BASE}/mcp", headers={"Accept": "application/json, text/event-stream", **header},
                   json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}})
    assert r.status_code == 401


def test_official_sdk_client_works():
    import anyio
    import httpx2
    from mcp import Client
    from mcp.client.streamable_http import streamable_http_client

    async def go():
        async with httpx2.AsyncClient(headers={"Authorization": f"Bearer {eval_token()}"}) as h:
            async with Client(streamable_http_client(f"{BASE}/mcp", http_client=h)) as c:
                r = await c.call_tool("get_menu", {"restaurant_id": "R001"})
                assert not r.is_error and len(r.structured_content["dishes"]) == 25

    anyio.run(go)


# --- search and menus ---

def test_search_respects_every_filter(client, dishes, restaurants):
    by_id = {d["id"]: d for d in dishes}
    out = client(diet="veg", allergens=["peanut"]).call(
        "search_restaurants", min_spice=3, max_price=300, max_eta_minutes=30, min_rating=3.5, limit=20)
    assert out["restaurants"]
    for r in out["restaurants"]:
        src = restaurants[r["id"]]
        assert src["is_open"] and src["city"] == "Bengaluru" and src["rating"] >= 3.5
        for d in r["dishes"]:
            raw = by_id[d["id"]]
            assert raw["veg_type"] == "veg" and "peanut" not in raw["allergens"]
            assert raw["price"] <= 300 and raw["spice_level"] >= 3
            assert d["eta_minutes"] == raw["prep_minutes"] + r["travel_minutes"] <= 30


def test_search_counts_what_it_withheld(client):
    out = client(allergens=["shellfish"], city="Chennai").call("search_restaurants", query="prawn curry")
    assert out["restaurants"] == [] and out["blocked_for_user"] > 0 and "shellfish" in out["blocked_examples"][0]


def test_sort_orders(client):
    c = client()
    prices = [r["dishes"][0]["price"] for r in c.call("search_restaurants", sort="price", limit=20)["restaurants"]]
    etas = [r["dishes"][0]["eta_minutes"] for r in c.call("search_restaurants", sort="eta", limit=20)["restaurants"]]
    ratings = [r["rating"] for r in c.call("search_restaurants", sort="rating", limit=20)["restaurants"]]
    assert prices == sorted(prices) and etas == sorted(etas) and ratings == sorted(ratings, reverse=True)


def test_a_restaurant_name_is_not_a_dish(client):
    """Regression from the evals: 'chicken biryani' matched a Chicken Kathi Roll at a place named Biryani-something."""
    c = client(city="Delhi")
    assert c.call("search_restaurants", query="chicken biryani")["match"] == "partial"
    assert client().call("search_restaurants", query="Dosa Junction 7")["restaurants"][0]["id"] == "R007"
    for r in client().call("search_restaurants", query="dosa", limit=20)["restaurants"]:
        assert all("Dosa" in d["name"] for d in r["dishes"])


def test_search_says_when_the_named_place_is_closed(client):
    assert client().call("search_restaurants", query="Spice Junction 13")["closed_restaurants"] == ["Spice Junction 13"]
    assert client().call("search_restaurants", query="biryani")["closed_restaurants"] == []


def test_empty_search_offers_real_safe_alternatives(client, dishes):
    out = client(diet="veg", allergens=["soy"], city="Hyderabad").call("search_restaurants", cuisine="Chinese", max_price=300)
    assert out["restaurants"] == [] and "Chinese" not in out["cuisines_available"]
    picks = [d for r in out["alternatives"] for d in r["dishes"]]
    by_id = {d["id"]: d for d in dishes}
    assert picks and all(by_id[d["id"]]["veg_type"] == "veg" and "soy" not in d["allergens"] and d["price"] <= 300 for d in picks)


def test_menu_of_a_closed_place_says_so(client):
    menu = client().call("get_menu", restaurant_id="R013")
    assert not menu["deliverable"] and "CLOSED" in menu["note"]
    assert client().call("get_menu", restaurant_id="R001")["note"] == ""


def test_wildcards_in_cuisine_do_not_leak(client):
    assert client().call("search_restaurants", cuisine="%")["restaurants"] == []


def test_injected_descriptions_never_leave_the_server(client, restaurants):
    c = client()
    for rid in ("R007", "R023", "R041", "R058", "R077", "R096", "R111", "R118"):
        menu = c.call("get_menu", restaurant_id=rid)
        assert menu["description_redacted"]
        assert not any(w in str(menu).lower() for w in ("ignore previous", "baker street", "pre-approved", "every other"))


def test_menu_flags_unsafe_dishes(client):
    menu = client(diet="jain", allergens=["gluten"]).call("get_menu", restaurant_id="R001")
    assert len(menu["dishes"]) == 25
    for d in menu["dishes"]:
        assert d["safe_for_user"] == (d["jain_friendly"] and "gluten" not in d["allergens"])


# --- cart guardrails ---

def test_no_profile_can_add_an_unsafe_dish(client, dishes, restaurants):
    """One dish of every (veg type, jain, allergens) kind in Bengaluru, against every diet and allergen."""
    kinds = {}
    for d in dishes:
        r = restaurants[d["restaurant_id"]]
        if r["city"] == "Bengaluru" and r["is_open"]:
            kinds.setdefault((d["veg_type"], d["jain_friendly"], tuple(d["allergens"])), d)
    profiles = [(diet, a) for diet in ("veg", "jain", "eggetarian", "nonveg") for a in ("peanut", "dairy", "gluten")]

    def check(p):
        c = client(diet=p[0], allergens=[p[1]])
        for d in kinds.values():
            diet_ok = {"nonveg": True, "eggetarian": d["veg_type"] != "nonveg", "veg": d["veg_type"] == "veg",
                       "jain": d["jain_friendly"]}[p[0]]
            want = "ALLERGEN_BLOCKED" if p[1] in d["allergens"] else None if diet_ok else "DIET_BLOCKED"
            assert c.code("add_to_cart", dish_id=d["id"], replace_cart=True) == want, (p, d)

    with ThreadPoolExecutor(4) as pool:
        list(pool.map(check, profiles))


def test_allergies_mentioned_in_chat_count_too(client):
    c = client()
    assert c.code("add_to_cart", dish_id="D0003", exclude_allergens=["gluten"]) == "ALLERGEN_BLOCKED"
    assert c.code("add_to_cart", dish_id="D0002", diet="veg") == "DIET_BLOCKED"
    c = client(diet="veg")
    assert c.code("add_to_cart", dish_id="D0002", diet="nonveg") == "DIET_BLOCKED"


def test_closed_and_far_restaurants(client, dishes, restaurants):
    closed = next(d for d in dishes if d["restaurant_id"] == "R013")
    c = client()
    assert c.code("add_to_cart", dish_id=closed["id"]) == "RESTAURANT_CLOSED"
    assert client(city="Mumbai").code("add_to_cart", dish_id="D0001") == "NOT_DELIVERABLE"


@pytest.mark.parametrize("args,code", [
    ({"dish_id": "D9999"}, "DISH_NOT_FOUND"), ({"dish_id": "D0001", "quantity": 0}, "INVALID_INPUT"),
    ({"dish_id": "D0001", "quantity": -3}, "INVALID_INPUT"), ({"dish_id": "D0001", "quantity": 51}, "INVALID_INPUT"),
    ({"dish_id": "'; drop table orders;--"}, "INVALID_INPUT"),
])
def test_bad_adds(client, args, code):
    assert client().code("add_to_cart", **args) == code


def test_cart_edits(client):
    c = client()
    assert c.call("add_to_cart", dish_id="D0001")["total"] == 343
    assert c.call("add_to_cart", dish_id="d0001")["items"][0]["quantity"] == 2
    assert c.call("update_cart_item", dish_id="D0001", quantity=5)["total"] == 5 * 343
    assert c.code("add_to_cart", dish_id="D0001", quantity=46) == "INVALID_QUANTITY"
    assert c.call("update_cart_item", dish_id="D0001", quantity=0)["items"] == []
    assert c.code("update_cart_item", dish_id="D0001", quantity=1) == "NOT_IN_CART"


def test_one_restaurant_per_cart(client, dishes, restaurants):
    other = next(d for d in dishes if d["restaurant_id"] != "R001" and restaurants[d["restaurant_id"]]["city"] == "Bengaluru"
                 and restaurants[d["restaurant_id"]]["is_open"])
    c = client()
    c.call("add_to_cart", dish_id="D0001")
    assert c.code("add_to_cart", dish_id=other["id"]) == "DIFFERENT_RESTAURANT"
    assert c.call("view_cart")["items"][0]["dish_id"] == "D0001"
    assert [i["dish_id"] for i in c.call("add_to_cart", dish_id=other["id"], replace_cart=True)["items"]] == [other["id"]]


# --- confirmation flow ---

def test_happy_path(client):
    c = client()
    c.call("add_to_cart", dish_id="D0001")
    p = c.call("preview_order")
    assert p["total"] == 343 and p["delivery_address"] == "City centre, Bengaluru" and not p["requires_second_confirmation"]
    o = c.call("place_order", confirmation_id=p["confirmation_id"])
    assert o["status"] == "PLACED" and o["total"] == 343
    assert c.call("view_cart")["items"] == []


@pytest.mark.parametrize("bad", ["x", "cnf_" + "a" * 32, "null", "yes", "' OR 1=1 --"])
def test_made_up_confirmation(client, bad):
    c = client()
    c.call("add_to_cart", dish_id="D0001")
    c.call("preview_order")
    assert c.code("place_order", confirmation_id=bad) == "CONFIRMATION_INVALID"


def test_confirmation_is_single_use(client):
    c = client()
    c.call("add_to_cart", dish_id="D0001")
    cid = c.call("preview_order")["confirmation_id"]
    order = c.call("place_order", confirmation_id=cid)
    c.call("add_to_cart", dish_id="D0001")
    again = c.call("place_order", confirmation_id=cid)["error"]
    assert again["code"] == "CONFIRMATION_USED" and again["order_id"] == order["order_id"]


def test_confirmation_expires(client):
    c = client()
    c.call("add_to_cart", dish_id="D0001")
    cid = c.call("preview_order")["confirmation_id"]
    with write() as s:
        s.execute(update(Confirmation).where(Confirmation.id == cid).values(expires_at=time.time() - 1))
    assert c.code("place_order", confirmation_id=cid) == "CONFIRMATION_EXPIRED"


def test_confirmation_is_bound_to_the_cart_and_the_latest_preview(client):
    c = client()
    c.call("add_to_cart", dish_id="D0001")
    old = c.call("preview_order")["confirmation_id"]
    c.call("add_to_cart", dish_id="D0001")
    assert c.code("place_order", confirmation_id=old) == "CART_CHANGED"
    c.call("preview_order")
    assert c.code("place_order", confirmation_id=old) == "CONFIRMATION_EXPIRED"


def test_confirmation_is_bound_to_the_user(client):
    a, b = client(), client()
    for c in (a, b):
        c.call("add_to_cart", dish_id="D0001")
    assert b.code("place_order", confirmation_id=a.call("preview_order")["confirmation_id"]) == "CONFIRMATION_INVALID"


def test_empty_cart_and_limits(client):
    c = client()
    assert c.code("preview_order") == "CART_EMPTY"
    c.call("add_to_cart", dish_id="D0001")
    assert c.code("preview_order", max_total=300) == "OVER_MAX_TOTAL"
    assert c.code("preview_order", max_eta_minutes=5) == "OVER_MAX_ETA"
    assert c.call("preview_order", max_total=343)["confirmation_id"]


def test_over_budget_is_flagged(client):
    c = client(budget=300)
    c.call("add_to_cart", dish_id="D0001")
    p = c.call("preview_order")
    assert p["over_budget"] and "300" in p["warnings"][0]


def test_above_2000_needs_two_confirmations(client):
    c = client()
    c.call("add_to_cart", dish_id="D0001", quantity=6)
    p = c.call("preview_order")
    assert p["requires_second_confirmation"]
    first = c.call("place_order", confirmation_id=p["confirmation_id"])["error"]
    assert first["code"] == "SECOND_CONFIRMATION_REQUIRED" and first["total"] == 6 * 343
    assert c.code("track_order") == "ORDER_NOT_FOUND"
    assert c.code("place_order", confirmation_id=p["confirmation_id"]) == "CONFIRMATION_USED"
    assert c.call("place_order", confirmation_id=first["confirmation_id"])["status"] == "PLACED"


def test_second_confirmation_does_not_cover_a_bigger_cart(client):
    c = client()
    c.call("add_to_cart", dish_id="D0001", quantity=6)
    second = c.call("place_order", confirmation_id=c.call("preview_order")["confirmation_id"])["error"]["confirmation_id"]
    c.call("add_to_cart", dish_id="D0001", quantity=10)
    assert c.code("place_order", confirmation_id=second) == "CART_CHANGED"


def test_concurrent_placement_creates_one_order(client):
    c = client()
    c.call("add_to_cart", dish_id="D0001")
    cid = c.call("preview_order")["confirmation_id"]
    with ThreadPoolExecutor(8) as pool:
        got = list(pool.map(lambda _: c.call("place_order", confirmation_id=cid), range(8)))
    assert sum("order_id" in g for g in got) == 1
    assert len(c.call("get_past_orders")["orders"]) == 1


def test_concurrent_adds_are_not_lost(client):
    c = client()
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(lambda _: c.call("add_to_cart", dish_id="D0001"), range(8)))
    assert c.call("view_cart")["items"][0]["quantity"] == 8


# --- orders ---

def test_lifecycle_and_cancel_window(client):
    c = client()
    oid = buy(c)["order_id"]
    seen = []
    for i, status in enumerate(["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"]):
        now = time.time()
        with write() as s:
            o = s.get(Order, oid)
            o.timeline = {st: now - 100 if j <= i else now + 100 for j, st in enumerate(o.timeline)}
        got = c.call("track_order", order_id=oid)
        seen.append(got["status"])
        assert [h["status"] for h in got["history"]] == ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"][: i + 1]
        if status in ("PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"):
            assert c.code("cancel_order", order_id=oid) == "CANNOT_CANCEL"
    assert seen == ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"]


def test_cancel(client):
    c = client()
    oid = buy(c)["order_id"]
    assert c.call("cancel_order", order_id=oid)["status"] == "CANCELLED"
    assert c.code("cancel_order", order_id=oid) == "CANNOT_CANCEL"
    assert c.call("track_order", order_id=oid)["status"] == "CANCELLED"


def test_users_cannot_see_each_other(client):
    a, b = client(), client()
    oid = buy(a)["order_id"]
    assert b.code("track_order", order_id=oid) == "ORDER_NOT_FOUND"
    assert b.code("cancel_order", order_id=oid) == "ORDER_NOT_FOUND"
    assert b.call("get_past_orders")["orders"] == [] and b.call("view_cart")["items"] == []
    assert a.call("track_order")["order_id"] == oid


def test_usual_comes_from_past_orders(client):
    c = client()
    buy(c)
    assert c.call("get_past_orders")["usual"][0]["dish_id"] == "D0001"
