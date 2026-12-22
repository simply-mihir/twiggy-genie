"""Small per-process sliding-window limiter. Behind several instances, enforce this at the edge instead."""

import time
from collections import defaultdict, deque

from .config import settings
from .errors import TwiggyError

_hits: dict[str, deque] = defaultdict(deque)


def limit(key: str, per_minute: int) -> None:
    if not settings.rate_limits:
        return
    now = time.monotonic()
    if len(_hits) > 10_000:
        for k in [k for k, q in _hits.items() if not q or q[-1] < now - 60]:
            del _hits[k]
    q = _hits[key]
    while q and q[0] < now - 60:
        q.popleft()
    if len(q) >= per_minute:
        raise TwiggyError("RATE_LIMITED", "Too many requests. Try again in a minute.", 429)
    q.append(now)
