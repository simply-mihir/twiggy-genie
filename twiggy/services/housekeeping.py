"""Chores that run beside the app: deleting what nobody needs any more, and keeping a free host awake."""

import asyncio
import logging
import time

import httpx2
from anyio import to_thread
from sqlalchemy import delete, select, text

from ..config import settings
from ..db import Confirmation, Conversation, Order, Token, User, write

log = logging.getLogger("twiggy.chores")
_DAY = 86400


def clean_up(now: float | None = None) -> dict[str, int]:
    """Expired tokens, spent previews, old chats and old test users. Accounts with an email are never deleted."""
    now = now or time.time()
    with write() as s:
        if not s.scalar(text("SELECT pg_try_advisory_xact_lock(727275)")):
            return {}  # another instance is at it
        gone = {
            "tokens": delete(Token).where(Token.expires_at < now),
            # Everything a test user has goes with the row. Seven days is long after their 24-hour token ends.
            "test users": delete(User).where(User.email.is_(None), User.created_at < now - settings.guest_days * _DAY),
            "previews": delete(Confirmation).where(Confirmation.expires_at < now - _DAY,
                                                   Confirmation.id.not_in(select(Order.confirmation_id))),
            "chats": delete(Conversation).where(Conversation.updated_at < now - settings.chat_days * _DAY),
        }
        return {what: s.execute(q).rowcount for what, q in gone.items()}


async def _ping() -> None:
    """A free Render service sleeps after 15 minutes without a visitor, and then the next one waits a minute."""
    try:
        async with httpx2.AsyncClient(timeout=30) as http:
            await http.get(f"{settings.public_url}/healthz")
    except httpx2.HTTPError as e:
        log.info("keep-awake ping failed: %s", type(e).__name__)


async def run() -> None:
    cleaned = 0.0
    while True:
        if time.monotonic() - cleaned > _DAY or not cleaned:
            cleaned = time.monotonic()
            try:
                log.info("cleaned up: %s", await to_thread.run_sync(clean_up))
            except Exception:  # a failed chore must not take the app down
                log.exception("clean-up failed")
        await asyncio.sleep(600)
        if settings.keep_awake:
            await _ping()
