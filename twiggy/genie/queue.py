"""Who may work now. Messages handled all at once get in each other's way: on a small server each then costs three times
as much processor time as alone, and everybody waits for everybody. So a few work at a time and the rest queue."""

import asyncio
from contextlib import asynccontextmanager
from weakref import WeakKeyDictionary

from ..config import settings

_LONGEST_WAIT_S = 20  # then in anyway: a queue that is stuck must not become an outage
_places: WeakKeyDictionary = WeakKeyDictionary()  # event loop -> its places


class Place:
    """One message's place among those being worked on."""

    def __init__(self):
        self._all = _places.setdefault(asyncio.get_running_loop(), asyncio.Semaphore(settings.turns_at_once))
        self._held = False

    async def take(self) -> None:
        try:
            await asyncio.wait_for(self._all.acquire(), _LONGEST_WAIT_S)
            self._held = True
        except TimeoutError:
            pass

    def give_up(self) -> None:
        if self._held:
            self._held = False
            self._all.release()

    @asynccontextmanager
    async def lent(self):
        """While waiting for something elsewhere, such as a language model, somebody else can use it."""
        self.give_up()
        try:
            yield
        finally:
            await self.take()
