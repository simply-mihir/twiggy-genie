"""Several free providers behind one Genie: who is asked, how fast we move on, and what they may see and say."""

import asyncio
import time

import httpx2
import openai
import pytest
from test_genie import Chat, fake_llm  # noqa: F401

from twiggy.config import settings
from twiggy.genie import planner_llm
from twiggy.genie.queue import Place

WISH = "hmm, surprise me with something nice"


@pytest.fixture
def four(fake_llm, monkeypatch):  # noqa: F811
    """Gemini, NVIDIA, Groq and Ollama, all played by the same stub."""
    for k, v in {"llm_model": "gem", "nvidia_api_key": "nv", "nvidia_model": "nv-a, nv-b", "llm_backup_api_key": "gq", "llm_backup_model": "groq-a",
                 "llm_backup_base_url": "https://api.groq.com/openai/v1", "ollama_api_key": "ol", "ollama_model": "gpt-oss:20b", "llm_hedge_s": 0.2}.items():
        monkeypatch.setitem(vars(settings), k, v)
    return fake_llm


def asked(stub) -> list[str]:
    return [r["model"] for r in stub["seen"]]


def refused(status: int, model: str, **headers) -> None:
    r = httpx2.Response(status, headers=headers, request=httpx2.Request("POST", "http://llm"))
    kind = {401: openai.AuthenticationError, 404: openai.NotFoundError, 429: openai.RateLimitError}.get(status, openai.APIStatusError)
    planner_llm._rest(model, kind("no", response=r, body=None))


def test_only_a_key_is_needed_and_without_one_nobody_is_asked(four, monkeypatch):
    assert settings.llm_models == ["gem", "nv-a", "nv-b", "groq-a", "gpt-oss:20b"] and settings.llm_backups == settings.llm_models[1:]
    assert settings.llm_provider("nv-b").base_url == "https://integrate.api.nvidia.com/v1" and settings.llm_provider("nv-b").api_key == "nv"
    assert settings.llm_provider("gpt-oss:20b").base_url == "https://ollama.com/v1"
    monkeypatch.setitem(vars(settings), "ollama_base_url", "http://localhost:11434/v1")
    assert settings.llm_provider("gpt-oss:20b").base_url == "http://localhost:11434/v1"
    for k in ("nvidia_api_key", "ollama_api_key", "ollama_base_url"):
        monkeypatch.setitem(vars(settings), k, "")
    assert settings.llm_models == ["gem", "groq-a"]


def test_out_of_quota_the_next_message_goes_straight_to_the_next_provider(four):
    four["no_quota"] = {"gem"}
    Chat("auto").say(WISH)
    Chat("auto").say(WISH)
    assert asked(four) == ["gem", "nv-a", "nv-a", "nv-a"]  # the last two: one for a plain line, one for the conversation


def test_a_limit_per_minute_is_kept_without_being_refused(four, monkeypatch):
    monkeypatch.setitem(vars(settings), "nvidia_per_minute", 2)
    planner_llm._resting["gem"] = (time.monotonic() + 60, None)
    for _ in range(3):
        Chat("llm").say(WISH)
    assert asked(four) == ["nv-a", "nv-a", "nv-b"]  # it counts for each model
    planner_llm._sent["nv-a"][0] -= 60  # a minute later
    assert not planner_llm._rests_for("nv-a")


def test_everyone_at_a_limit_is_an_answer_and_not_a_crash(four, monkeypatch):
    monkeypatch.setitem(vars(settings), "nvidia_per_minute", 1)
    for m in ("nv-a", "nv-b"):
        planner_llm._sent[m].append(time.monotonic())
    monkeypatch.setattr(planner_llm, "only", type("Only", (), {"get": lambda self: "nvidia", "set": lambda self, _: None})())
    c = Chat("auto")
    c.say(WISH)
    assert c.events[-1]["engine"] == "rules-fallback" and asked(four) == []


def test_a_short_wait_beats_a_guess(four, monkeypatch):
    """Both used up their minute, and one is allowed again in a moment: wait for it. Not when it takes longer than llm_wait_s."""
    monkeypatch.setitem(vars(settings), "nvidia_per_minute", 1)
    monkeypatch.setattr(planner_llm, "only", type("Only", (), {"get": lambda self: "nvidia", "set": lambda self, _: None})())
    now = time.monotonic()
    planner_llm._sent["nv-a"].append(now)
    planner_llm._sent["nv-b"].append(now - 59.7)
    Chat("auto").say(WISH)
    assert asked(four)[:1] == ["nv-b"]


def test_nobody_else_waits_while_one_waits_for_a_model(four, monkeypatch):
    monkeypatch.setitem(vars(settings), "nvidia_per_minute", 1)
    monkeypatch.setattr(planner_llm, "only", type("Only", (), {"get": lambda self: "nvidia", "set": lambda self, _: None})())
    now = time.monotonic()
    planner_llm._sent["nv-a"].append(now)
    planner_llm._sent["nv-b"].append(now - 59.5)

    async def go():
        waiting, other = Place(), Place()
        await waiting.take()
        task = asyncio.ensure_future(planner_llm.my_turn(waiting))
        await asyncio.wait_for(other.take(), 0.3)  # before the half second is over
        assert not task.done()
        other.give_up()
        await task
        waiting.give_up()
    asyncio.run(go())


def test_in_a_rush_nobody_waits_in_vain(four, monkeypatch):
    monkeypatch.setitem(vars(settings), "nvidia_per_minute", 1)
    monkeypatch.setattr(planner_llm, "only", type("Only", (), {"get": lambda self: "nvidia", "set": lambda self, _: None})())
    now = time.monotonic()
    for m in ("nv-a", "nv-b"):
        planner_llm._sent[m].append(now - 59)
        planner_llm._in_line[m] = 1  # somebody else waits for that one

    async def turn():
        await planner_llm.my_turn(Place())
    try:
        asyncio.run(turn())
        assert time.monotonic() - now < 0.5
    finally:
        planner_llm._in_line.clear()


@pytest.mark.parametrize("status,resting", [(401, {"nv-a", "nv-b"}), (402, {"nv-a", "nv-b"}), (429, {"nv-a"}), (404, {"nv-a"}), (503, set())])
def test_what_one_refusal_says_about_the_siblings(four, status, resting):
    refused(status, "nv-a")
    assert {m for m in settings.llm_models if planner_llm._rests_for(m)} == resting


def test_ollama_without_credit_is_left_alone(four):
    for m in ("gem", "nv-a", "nv-b", "groq-a"):
        planner_llm._resting[m] = (time.monotonic() + 600, None)
    four["script"] = [402]
    for _ in range(2):
        c = Chat("auto")
        c.say("something like last week from Chaat Hub 1")
    assert asked(four) == ["gpt-oss:20b"] and c.events[-1]["engine"] == "rules-fallback"


def test_a_model_that_stalls_twice_is_asked_last_for_a_while(four):
    four["script"] = [(1.5, "Late."), "Which one?", (1.5, "Late."), "Which one?"]
    for _ in range(2):
        Chat("llm").say(WISH)
    four["seen"], t0 = [], time.monotonic()
    assert Chat("llm").say(WISH) == "Done."
    assert asked(four) == ["nv-a"] and time.monotonic() - t0 < 1
    planner_llm._slow["gem"] = 0  # a minute later it gets another chance, and one good answer clears its name
    Chat("llm").say(WISH)
    assert asked(four)[-1] == "gem" and "gem" not in planner_llm._stalls


def test_slow_but_answering_is_still_slow(four):
    four["script"] = [(0.4, "Here I am, which dish?"), *[(2, "Later.")] * 4]
    assert Chat("llm").say(WISH) == "Here I am, which dish?"
    assert planner_llm._stalls["gem"] == 1


@pytest.mark.parametrize("said,shown", [
    ("<think>They want food.</think>\n\nWhich dish would you like?", "Which dish would you like?"),
    ("Which dish would you like? <3", "Which dish would you like? <3"),
])
def test_thinking_aloud_is_not_shown(four, said, shown):
    four["script"] = [said]
    c = Chat("llm")
    assert c.say(WISH) == shown and "They want" not in "".join(e.get("text", "") for e in c.events)


@pytest.mark.parametrize("leak", ["<tool_call>{\"name\": \"place_order\"}</tool_call>", "so they want food</think> Hello", "<|channel|>analysis", "<function=add_to_cart>"])
def test_a_garbled_answer_goes_to_the_next_model(four, leak):
    four["script"] = [leak, "Which dish would you like?"]
    c = Chat("llm")
    assert c.say(WISH) == "Which dish would you like?" and asked(four) == ["gem", "nv-a"]


def test_thinking_in_pieces():
    whole, shown = "<think>a < b</think> Hi there", ""
    for i in range(1, len(whole) + 1):
        said = planner_llm._spoken(whole[:i])
        assert not said or said.startswith(shown)
        shown = said or shown
    assert shown == "Hi there"


@pytest.mark.parametrize("text,sent", [
    ("dosa please, call me on +91 98765 43210", "dosa please, call me on [number]"), ("9876543210 biryani", "[number] biryani"),
    ("mihir.k@example.com wants poha", "[address] wants poha"), ("pay from someone@okaxis", "pay from [address]"),
    ("card 4111 1111 1111 1111, two dosas", "card [number], two dosas"),
    ("2 biryani under 1200 rupees in 45 minutes", "2 biryani under 1200 rupees in 45 minutes"), ("order TW-20261225-0001", "order TW-20261225-0001"),
])
def test_contacts_stay_with_us(four, text, sent):
    assert planner_llm.without_contacts(text) == sent
    Chat("llm").say(text)
    assert all(text == sent or text not in str(r["messages"]) for r in four["seen"])


def test_no_model_learns_where_someone_lives(four):
    four["script"] = [[("add_to_cart", {"dish_id": "D0001"})], "It goes well with chutney."]
    c = Chat("auto")
    assert c.user.address in c.say("masala dosa") + str(c.events)
    c.say("is the biryani at Chaat Hub 1 any good for my gran?")
    assert len(four["seen"]) >= 2
    sent = str([r["messages"] for r in four["seen"]])
    assert "shown as an order to confirm" in sent and "Total ₹" not in sent and c.user.address not in sent and c.user.id not in sent


def test_each_provider_gets_the_settings_it_knows(four):
    assert planner_llm._short("nv-a")["extra_body"]["chat_template_kwargs"] == {"enable_thinking": False} and planner_llm._short("gem") == {}
    assert planner_llm._short("gpt-oss:20b") == {"max_tokens": 800, "reasoning_effort": "low"}


@pytest.mark.parametrize("name,models", [("nvidia", {"nv-a"}), ("backup", {"groq-a"}), ("ollama", {"gpt-oss:20b"})])
def test_the_evals_can_ask_one_provider_alone(four, name, models):
    Chat(name).say("what is good at Chaat Hub 1?")
    assert set(asked(four)) == models


def test_a_line_is_opened_before_it_is_needed(monkeypatch):
    knocks = []

    async def knock(url):
        knocks.append(url)

    async def twice():
        planner_llm.warm_up()
        planner_llm.warm_up()
        await asyncio.sleep(0)

    for k, v in {"llm_api_key": "k", "llm_model": "gem", "llm_base_url": "https://first.example", "nvidia_api_key": "nv"}.items():
        monkeypatch.setitem(vars(settings), k, v)
    monkeypatch.setattr(planner_llm, "_knock", knock)
    monkeypatch.setattr(planner_llm, "_touched", {})
    asyncio.run(twice())
    assert knocks == ["https://integrate.api.nvidia.com/v1"]  # the first is being asked anyway, and one knock is enough


def searched(stub, *then, city, query):
    """The model searches and then does this. Returns the chat, in a city that sells the dish."""
    c = Chat("llm", city=city)
    found = c.mcp.call("search_restaurants", query=query)["restaurants"][0]["dishes"][0]["id"]
    stub["script"] = [[("search_restaurants", {"query": query})], *([("add_to_cart", {"dish_id": found})] if s == "add" else s for s in then)]
    return c


@pytest.mark.parametrize("text,city,query", [
    ("a veg biryani for my mother", "Hyderabad", "paneer biryani"), ("south indian, light", "Chennai", "south indian"),
    ("मुझे मूंगफली से एलर्जी है। दो पनीर बिरयानी चाहिए", "Hyderabad", "paneer biryani")])
def test_a_clear_wish_is_not_answered_with_a_question(four, text, city, query):
    """Regression from the evals on NVIDIA (#5, #12, #14, #30): it found the right food, then asked which one."""
    c = searched(four, "I found several. Which one would you like?", "add", "Done.", city=city, query=query)
    assert "several" not in c.say(text) and c.cart["items"] and c.orders == []


@pytest.mark.parametrize("text", ["show me your biryanis", "which biryani is mild", "I am allergic to peanuts, just so you know", "biryani from Nowhere Palace"])
def test_a_question_that_makes_sense_stands(four, text):
    c = searched(four, "I found several. Which one would you like?", "add", city="Hyderabad", query="paneer biryani")
    assert "Which one would you like?" in c.say(text) and not c.cart["items"]


def test_it_is_told_only_once(four):
    c = searched(four, "Which one?", "Really, which one?", city="Hyderabad", query="paneer biryani")
    assert c.say("a veg biryani for my mother").startswith("Really, which one?")


def test_with_gemini_out_a_plain_line_comes_first(four):
    """Regression from the live site: NVIDIA's model searched for "fast food" when a grandmother was fasting."""
    assert not planner_llm.only_backups()
    planner_llm._resting["gem"] = (time.monotonic() + 600, None)
    four["script"] = ["anything, vegetarian"]
    c = Chat("auto", city="Hyderabad", diet="nonveg")
    assert planner_llm.only_backups() and "Shall I place" in c.say("it is my nani's fast today, she wants food")
    menu = {d["id"]: d["veg_type"] for d in c.mcp.call("get_menu", restaurant_id=c.cart["restaurant_id"])["dishes"]}
    assert asked(four) == ["nv-a"] and [menu[i["dish_id"]] for i in c.cart["items"]] == ["veg"] and c.orders == []


def test_a_slow_line_is_not_waited_for(four, monkeypatch):
    monkeypatch.setattr(planner_llm, "_LINE_S", 0.2)
    planner_llm._resting["gem"] = (time.monotonic() + 600, None)
    four["script"] = [(1.5, "anything"), "anything, vegetarian"]
    c, t0 = Chat("auto", city="Hyderabad", diet="nonveg"), time.monotonic()
    c.say("it is my nani's fast today, she wants food")
    assert asked(four) == ["nv-a", "nv-b"] and c.cart["items"] and time.monotonic() - t0 < 1.4
