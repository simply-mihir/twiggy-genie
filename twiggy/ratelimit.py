"""Small per-process sliding-window limiter. Behind several instances, enforce this at the edge instead."""

import time
from collections import defaultdict, deque

from .config import settings
from .errors import TwiggyError

_hits: dict[str, deque] = defaultdict(deque)
_swept = 0.0


_spent: dict[str, deque] = defaultdict(deque)


def room(key: str, per_hour: int) -> bool:
    """Whether there is any left of something that is counted with spend()."""
    if not settings.rate_limits or key not in _spent:
        return True
    q = _spent[key]
    while q and q[0] < time.monotonic() - 3600:
        q.popleft()
    if not q:
        del _spent[key]
    return len(q) < per_hour


def spend(key: str) -> None:
    if settings.rate_limits:
        _spent[key].append(time.monotonic())
        if len(_spent) > 5000:  # nobody asked about these for an hour
            for k in [k for k, q in list(_spent.items()) if q[-1] < time.monotonic() - 3600]:
                _spent.pop(k, None)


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
