"""Messages take turns, and nothing a user, a model or a bug does may leave the queue stuck."""

import asyncio

import pytest
from conftest import eval_token
from test_genie import Chat
from test_genie import fake_llm as fake_llm  # noqa: PLC0414

from twiggy.genie import host, queue
from twiggy.genie.queue import Place
from twiggy.services import auth


def test_one_at_a_time_in_the_order_they_came():
    async def go():
        inside, most, order = 0, 0, []

        async def work(n):
            nonlocal inside, most
            place = Place()
            await place.take()
            inside += 1
            most = max(most, inside)
            await asyncio.sleep(0.01)
            order.append(n)
            inside -= 1
            place.give_up()
            place.give_up()  # twice is harmless
        await asyncio.gather(*map(work, range(6)))
        assert most == 1 and order == list(range(6))
    asyncio.run(go())


def test_a_place_is_free_while_its_owner_waits_elsewhere():
    async def go():
        a, b = Place(), Place()
        await a.take()
        async with a.lent():
            await asyncio.wait_for(b.take(), 0.1)
            b.give_up()
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(b.take(), 0.05)  # a has it back
        a.give_up()
        await asyncio.wait_for(b.take(), 0.1)  # and giving up in the queue lost nothing
    asyncio.run(go())


def test_a_stuck_queue_lets_people_in_after_a_while(monkeypatch):
    monkeypatch.setattr(queue, "_LONGEST_WAIT_S", 0.05)

    async def go():
        stuck, me = Place(), Place()
        await stuck.take()
        await asyncio.wait_for(me.take(), 1)
        me.give_up()  # it never had a place, so it frees none
        assert stuck._all.locked()
    asyncio.run(go())


@pytest.mark.parametrize("how", ["leaves", "crashes"])
def test_who_leaves_or_crashes_halfway_frees_the_place(monkeypatch, how):
    user = auth.authenticate(eval_token(), ("eval",))[0]

    async def go():
        if how == "leaves":
            turn = host.run_turn(user, None, "masala dosa")
            await anext(turn)
            await turn.aclose()
        else:
            with monkeypatch.context() as m, pytest.raises(ZeroDivisionError):
                m.setattr(host.understand, "read", lambda _: 1 / 0)
                _ = [e async for e in host.run_turn(user, None, "masala dosa")]
        events = await asyncio.wait_for(_all(host.run_turn(user, None, "masala dosa")), 10)
        assert events[-1]["type"] == "done"

    async def _all(turn):
        return [e async for e in turn]
    asyncio.run(go())


def test_a_slow_model_holds_up_nobody_else(fake_llm):
    fake_llm["script"] = [(1.5, "What are you in the mood for?")]
    slow, quick = Chat("llm"), Chat("rules")

    async def say(c, text):
        return [e async for e in host.run_turn(c.user, None, text, c.planner)][-1]["ms"]

    async def go():
        waiting = asyncio.create_task(say(slow, "whatever the monks eat"))
        await asyncio.sleep(0.5)
        assert await say(quick, "masala dosa") < 900
        assert not waiting.done()
        await waiting
    asyncio.run(go())
