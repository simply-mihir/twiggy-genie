"""What a search offers when nobody sells what was asked for, or when the words describe food without naming any."""

import pytest
from conftest import Mcp, eval_token

from twiggy.genie import understand


def search(city, **args):
    return Mcp(eval_token(city=city, diet="nonveg")).call("search_restaurants", **args)


def test_where_nobody_sells_desserts_a_crab_curry_is_not_the_next_best_thing():
    """Regression from the live site: "something sweet in 45 minutes" in Hyderabad was offered Crab Masala."""
    r = search("Hyderabad", query="dessert", max_eta_minutes=60)
    picks = [d for h in r["alternatives"] for d in h["dishes"]]
    assert not r["restaurants"] and picks and all(d["veg_type"] != "nonveg" and d["spice_level"] <= 2 for d in picks)


def test_someone_who_wants_it_mild_is_offered_mild_things():
    r = search("Hyderabad", query="sushi", max_spice=1)
    assert not r["restaurants"] and all(d["spice_level"] <= 1 for h in r["alternatives"] for d in h["dishes"]) and r["alternatives"]


@pytest.mark.parametrize("query", ["warm soft food", "something soft and easy to digest", "comforting meal", "impressive date night dinner"])
def test_a_description_is_not_the_name_of_a_dish(query):
    """Regression from the live site: a toothless grandmother got a list of other things, for want of a dish called "warm soft"."""
    r = search("Hyderabad", query=query, max_spice=1)
    assert r["match"] == "exact" and all(d["spice_level"] <= 1 for h in r["restaurants"] for d in h["dishes"])


def test_an_unknown_dish_is_still_not_sold():
    assert not search("Hyderabad", query="warm fugu")["restaurants"]


@pytest.mark.parametrize("line,plain", [("warm, soft, mild", True), ("anything, soft and warm, mild", True), ("warm food", False), ("warm fugu", False)])
def test_describing_words_do_not_spoil_a_plain_line(line, plain):
    assert understand.plain_line(line) == plain
