"""Small per-process sliding-window limiter. Behind several instances, enforce this at the edge instead."""

import time
from collections import defaultdict, deque

from .config import settings
from .errors import TwiggyError

_hits: dict[str, deque] = defaultdict(deque)
_swept = 0.0


def limit(key: str, per_minute: int) -> None:
    if not settings.rate_limits:
        return
    global _swept
    now = time.monotonic()
    if now - _swept > 60:
        _swept = now
        for k in [k for k, q in list(_hits.items()) if not q or q[-1] < now - 60]:
            _hits.pop(k, None)
    q = _hits[key]
    while q and q[0] < now - 60:
        q.popleft()
    if len(q) >= per_minute:
        raise TwiggyError("RATE_LIMITED", "Too many requests. Try again in a minute.", 429)
    q.append(now)
