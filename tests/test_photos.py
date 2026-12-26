"""Every dish on the menu has a photo of its own, and every photo says whose it is."""
import json

from twiggy.config import ROOT
from twiggy.genie.whole import base

PHOTOS = ROOT / "web/src/dishes"
CREDITS = {c["dish"]: c for c in json.loads((PHOTOS / "credits.json").read_text())}
DISHES = {base(d["name"]) for d in json.loads((ROOT / "data/dishes.json").read_text())}


def test_every_dish_has_its_photo_and_no_photo_is_left_over():
    assert {p.stem for p in PHOTOS.glob("*.webp")} == {d.replace(" ", "-") for d in DISHES}


def test_every_photo_is_credited():
    opening = {p.stem.replace("-", " ").capitalize() + " (first page)" for p in (ROOT / "web/src/stage").glob("*.webp")}
    assert set(CREDITS) == {d.capitalize() for d in DISHES} | opening
    for c in CREDITS.values():
        assert c["title"] and c["by"] and c["page"].startswith("https://") and c["licence"].startswith(("CC BY", "CC0", "Public domain")), c


def test_the_page_stays_light():
    """The free server sends all of it, so a photo in a list is a few kilobytes and one on the first page is not a poster."""
    assert max(p.stat().st_size for p in PHOTOS.glob("*.webp")) < 25_000
    assert max(p.stat().st_size for p in (ROOT / "web/src/stage").glob("*.webp")) < 170_000
