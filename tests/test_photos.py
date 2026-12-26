"""Every dish on the menu has a photo of its own, and every photo says whose it is."""
import json

from twiggy.config import ROOT
from twiggy.genie.whole import base

PHOTOS = ROOT / "web/src/dishes"
CREDITS = {c["dish"]: c for c in json.loads((PHOTOS / "credits.json").read_text())}
ROWS = json.loads((ROOT / "data/dishes.json").read_text())
DISHES = {base(d["name"]) for d in ROWS}
OPENING = ROOT / "web/src/stage"
STAGE = {p.name.removesuffix("-pieces.png") for p in OPENING.glob("*-pieces.png")}


def test_every_dish_has_its_photo_and_no_photo_is_left_over():
    assert {p.stem for p in PHOTOS.glob("*.webp")} == {d.replace(" ", "-") for d in DISHES}


def test_every_photo_is_credited():
    opening = {name.replace("-", " ").capitalize() + " (first page)" for name in STAGE}
    assert set(CREDITS) == {d.capitalize() for d in DISHES} | opening
    for c in CREDITS.values():
        assert c["title"] and c["by"] and c["page"].startswith("https://") and c["licence"].startswith(("CC BY", "CC0", "Public domain")), c


def test_each_dish_on_the_first_page_can_be_built():
    """A whole dish, its empty vessel, and the map of its pieces. The dosa's bowls also need what the dosa hides of them, or they would fall in broken."""
    files = {p.name for p in OPENING.iterdir()}
    assert files == {name + end for name in STAGE for end in (".webp", "-empty.webp", "-pieces.png")} | {"masala-dosa-under.webp"}


def test_the_examples_on_the_first_page_are_on_the_menu():
    restaurants = {r["id"]: r for r in json.loads((ROOT / "data/restaurants.json").read_text())}
    menu = {(d["name"], restaurants[d["restaurant_id"]]["name"], d["price"], d["spice_level"]) for d in ROWS}
    for key, e in json.loads((ROOT / "web/src/examples.json").read_text()).items():
        assert (e["dish"], e["from"], e["price"], e["spice"]) in menu, key
    words = (ROOT / "web/src/Tour.tsx").read_text()
    assert "3,000 dishes" in words and len(ROWS) >= 3000
    assert "120 restaurants in six cities" in words and len(restaurants) == 120 and len({r["city"] for r in restaurants.values()}) == 6


def test_the_page_stays_light():
    """The free server sends all of it, so a photo in a list is a few kilobytes and the first page is under a megabyte."""
    assert max(p.stat().st_size for p in PHOTOS.glob("*.webp")) < 25_000
    assert sum(p.stat().st_size for p in OPENING.iterdir()) < 1_000_000
