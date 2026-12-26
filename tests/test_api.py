"""Accounts, sessions, profile edits and the REST surface."""

import json
import time
import uuid

import httpx
import pytest
from conftest import BASE, Mcp

PROFILE = {"name": "Asha", "diet": "veg", "allergens": ["peanuts"], "city": "Bangalore", "address": "12 MG Road", "budget": 400}


def account(**over):
    web = httpx.Client(base_url=BASE, timeout=30)
    email = f"{uuid.uuid4().hex}@example.com"
    r = web.post("/api/auth/signup", json={"email": email, "password": "correct horse", **PROFILE, **over})
    assert r.status_code == 201, r.text
    return web, email


def test_signup_login_logout():
    web, email = account()
    me = web.get("/api/me").json()
    assert me["city"] == "Bengaluru" and me["allergens"] == ["peanut"] and "password_hash" not in me
    assert web.post("/api/auth/logout").status_code == 204
    assert web.get("/api/me").status_code == 401
    assert web.post("/api/auth/login", json={"email": email.upper(), "password": "correct horse"}).status_code == 200
    assert web.get("/api/me").status_code == 200


def test_the_demo_is_a_fresh_account_for_a_day():
    one, two = (httpx.Client(base_url=BASE, timeout=30) for _ in range(2))
    a, b = one.post("/api/auth/demo"), two.post("/api/auth/demo")
    assert a.status_code == b.status_code == 201 and a.json()["id"] != b.json()["id"]
    assert a.json()["email"] is None and (a.json()["diet"], a.json()["allergens"], a.json()["city"], a.json()["budget"]) == ("veg", ["peanut"], "Bengaluru", 500)
    assert "Max-Age=86400" in a.headers["set-cookie"] and "HttpOnly" in a.headers["set-cookie"]
    with one.stream("POST", "/api/chat", json={"message": "add a masala dosa"}) as r:
        cid = json.loads(next(x for x in r.iter_lines() if x.startswith("data: "))[6:])["conversation_id"]
    assert two.get(f"/api/conversations/{cid}").status_code == 404 and two.get("/api/cart").json()["items"] == []
    one.post("/api/tokens", json={})
    assert one.get("/api/tokens").json()[0]["expires_at"] < time.time() + 86400 + 5  # no longer than the account
    one.post("/api/auth/logout")
    assert one.get("/api/me").status_code == 401 and two.get("/api/me").status_code == 200


def test_logout_kills_the_token_itself():
    web, _ = account()
    stolen = web.cookies["session"]
    web.post("/api/auth/logout")
    assert httpx.get(f"{BASE}/api/me", cookies={"session": stolen}).status_code == 401


def test_wrong_password_and_unknown_email_look_the_same():
    _, email = account()
    a = httpx.post(f"{BASE}/api/auth/login", json={"email": email, "password": "nope nope"})
    b = httpx.post(f"{BASE}/api/auth/login", json={"email": "ghost@example.com", "password": "nope nope"})
    assert a.status_code == b.status_code == 401 and a.json() == b.json()


@pytest.mark.parametrize("bad,code", [
    ({"diet": "keto"}, "INVALID_DIET"), ({"allergens": ["mustard"]}, "UNSUPPORTED_ALLERGEN"), ({"city": "Goa"}, "UNSUPPORTED_CITY"),
    ({"password": "short"}, "WEAK_PASSWORD"), ({"email": "nope"}, "INVALID_EMAIL"), ({"budget": -5}, "INVALID_BUDGET"),
    ({"lat": 28.6, "lng": 77.2}, "LOCATION_OUTSIDE_CITY"), ({"lat": 13.1986, "lng": 77.7066}, "LOCATION_OUTSIDE_CITY"),  # another city; an airport too far out
])
def test_signup_validation(bad, code):
    r = httpx.post(f"{BASE}/api/auth/signup", json={"email": f"{uuid.uuid4().hex}@example.com", "password": "correct horse", **PROFILE, **bad})
    assert r.status_code == 422 and r.json()["error"]["code"] == code


def test_duplicate_email():
    _, email = account()
    r = httpx.post(f"{BASE}/api/auth/signup", json={"email": email, "password": "correct horse", **PROFILE})
    assert r.status_code == 409


def test_profile_change_blocks_an_already_previewed_cart():
    web, _ = account(allergens=[], diet="nonveg")
    web.post("/api/cart/items", json={"dish_id": "D0003"})  # gluten, tree nut
    cid = web.post("/api/orders/preview", json={}).json()["confirmation_id"]
    web.put("/api/me", json=PROFILE | {"allergens": ["gluten"]})
    r = web.post("/api/orders", json={"confirmation_id": cid})
    assert r.json()["error"]["code"] == "ALLERGEN_BLOCKED"


def test_address_change_invalidates_the_preview():
    web, _ = account()
    web.post("/api/cart/items", json={"dish_id": "D0001"})
    cid = web.post("/api/orders/preview", json={}).json()["confirmation_id"]
    web.put("/api/me", json=PROFILE | {"address": "221B Baker Street"})
    assert web.post("/api/orders", json={"confirmation_id": cid}).json()["error"]["code"] == "CART_CHANGED"


def test_mcp_tokens_work_revoke_and_cannot_edit_the_profile():
    web, _ = account()
    token = web.post("/api/tokens", json={"label": "Cursor"}).json()["token"]
    assert Mcp(token).call("add_to_cart", dish_id="D0001")["total"] == 343
    assert web.get("/api/cart").json()["total"] == 343  # same cart in both places
    as_client = {"Authorization": f"Bearer {token}"}
    assert httpx.put(f"{BASE}/api/me", json=PROFILE, headers=as_client).status_code == 401
    assert httpx.post(f"{BASE}/api/tokens", json={}, headers=as_client).status_code == 401
    listed = web.get("/api/tokens").json()
    assert "token" not in listed[0] and "hash" not in listed[0]
    web.delete(f"/api/tokens/{listed[0]['id']}")
    assert Mcp(token).rpc("tools/list").status_code == 401


def test_a_session_cookie_is_not_an_mcp_token():
    web, _ = account()
    assert Mcp(web.cookies["session"]).rpc("tools/list").status_code == 401


def test_eval_token_contract():
    for body in ({"diet": "jain", "allergens": [], "city": "Pune", "budget": 500}, {"diet": "eggetarian", "allergens": ["tree_nut"], "city": "Delhi"}):
        r = httpx.post(f"{BASE}/api/eval/token", json=body)
        assert r.status_code == 200 and list(r.json()) == ["token"]


def test_area_sets_the_eta_and_survives_other_edits():
    web, _ = account(city="Bengaluru", area="Whitefield")
    here = web.get("/api/me").json()
    assert here["area"] == "Whitefield" and here["lng"] == 77.75
    far = web.get("/api/restaurants/R001/menu").json()["restaurant"]["travel_minutes"]
    web.put("/api/me", json=PROFILE | {"budget": 900})  # says nothing about the place
    assert {k: web.get("/api/me").json()[k] for k in ("area", "lat", "lng", "budget")} == {
        "area": "Whitefield", "lat": here["lat"], "lng": 77.75, "budget": 900}
    web.put("/api/me", json=PROFILE | {"area": ""})
    assert web.get("/api/restaurants/R001/menu").json()["restaurant"]["travel_minutes"] != far
    r = web.put("/api/me", json=PROFILE | {"area": "Bandra"})
    assert r.json()["error"]["code"] == "UNKNOWN_AREA"


def test_the_page_can_tell_where_we_deliver():
    """It matches a location to these itself, by the same rule that the server applies."""
    o = httpx.get(f"{BASE}/api/options").json()
    assert {c: [a for a in p if a] for c, p in o["places"].items()} == o["areas"] and list(o["places"]) == o["cities"]
    lat, lng = o["places"]["Bengaluru"]["Whitefield"]
    web, _ = account(city="Bengaluru", area="Whitefield", lat=lat + 0.05, lng=lng)  # 5.6 km from there, 17 from the centre
    assert web.get("/api/me").json()["lat"] == lat + 0.05 and o["reach_km"] == 12


def test_a_chat_can_be_reopened_by_its_owner_only():
    web, _ = account()
    with web.stream("POST", "/api/chat", json={"message": "masala dosa"}) as r:
        first = next(x for x in list(r.iter_lines()) if x.startswith("data: "))
    cid = json.loads(first[6:])["conversation_id"]
    got = web.get(f"/api/conversations/{cid}").json()
    assert got["messages"][0]["content"] == "masala dosa" and got["awaiting_yes"] and "cnf_" not in str(got)
    assert account()[0].get(f"/api/conversations/{cid}").status_code == 404


def test_order_events_stream():
    web, _ = account()
    web.post("/api/cart/items", json={"dish_id": "D0001"})
    oid = web.post("/api/orders", json={"confirmation_id": web.post("/api/orders/preview", json={}).json()["confirmation_id"]}).json()["order_id"]
    web.post(f"/api/orders/{oid}/cancel")
    with web.stream("GET", f"/api/orders/{oid}/events") as r:
        assert '"CANCELLED"' in "".join(r.iter_text())
    other, _ = account()
    assert other.get(f"/api/orders/{oid}/events").status_code == 404


def test_health_and_suggestions():
    assert httpx.get(f"{BASE}/healthz").json()["ok"]
    web, _ = account()
    assert web.get("/api/suggestions").json()["ideas"]


def test_files_with_a_hash_in_their_name_are_kept_by_the_browser(tmp_path):
    from starlette.applications import Starlette
    from starlette.testclient import TestClient

    from twiggy.api import Hashed
    (tmp_path / "index-abc123.js").write_text("1")
    app = Starlette()
    app.mount("/assets", Hashed(directory=tmp_path))
    r = TestClient(app).get("/assets/index-abc123.js")
    assert r.status_code == 200 and "immutable" in r.headers["cache-control"]
