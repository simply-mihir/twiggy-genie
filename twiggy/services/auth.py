"""Accounts, profiles and bearer tokens."""

import hashlib
import hmac
import re
import secrets
import time

from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError

from ..config import AREAS, CITIES, CITY_ALIASES, PLACES, REACH_KM, settings
from ..db import Cart, Token, User, once, read, write
from ..errors import TwiggyError
from ..geo import distance_km
from ..guardrails import ALLERGENS, implied_by_diet, normalize_allergens, normalize_diet

_SCRYPT = {"n": 2**14, "r": 8, "p": 1}


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    return f"{salt.hex()}${hashlib.scrypt(password.encode(), salt=salt, **_SCRYPT).hex()}"


def _verify_password(password: str, stored: str) -> bool:
    salt, digest = stored.split("$")
    return hmac.compare_digest(hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), **_SCRYPT).hex(), digest)


_DUMMY = hash_password("timing-equaliser")


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def clean_profile(*, diet: str, allergens: list[str], city: str, budget: int | None, address: str | None,
                  area: str | None = None, lat: float | None = None, lng: float | None = None, keep_unknown: bool = False) -> dict:
    """Validate a profile. Rejects what the guardrails could not enforce, instead of ignoring it.

    keep_unknown accepts an allergen no menu labels. It is matched against dish names, and every search and
    preview says that it cannot be checked any better than that."""
    d = normalize_diet(diet)
    if not d:
        raise TwiggyError("INVALID_DIET", "Diet must be veg, jain, eggetarian or nonveg.", 422)
    known, unknown = normalize_allergens([*allergens, *implied_by_diet(diet)])
    if keep_unknown:
        known = [*known, *sorted({" ".join(u.lower().split()) for u in unknown})]
    elif unknown:
        raise TwiggyError(
            "UNSUPPORTED_ALLERGEN",
            f"Our menus do not label {', '.join(unknown)}, so we cannot keep you safe from it.",
            422, supported=list(ALLERGENS),
        )
    c = CITY_ALIASES.get(city.strip().lower())
    if not c:
        raise TwiggyError("UNSUPPORTED_CITY", f"Twiggy delivers in {', '.join(CITIES)}.", 422)
    if budget is not None and not 1 <= budget <= 100_000:
        raise TwiggyError("INVALID_BUDGET", "Budget must be between ₹1 and ₹1,00,000.", 422)
    area = (area or "").strip()
    if area and area not in AREAS[c]:
        raise TwiggyError("UNKNOWN_AREA", f"Pick an area in {c}: {', '.join(AREAS[c])}.", 422)
    point = AREAS[c].get(area, CITIES[c])
    if lat is not None and lng is not None:
        if min(distance_km(p, (lat, lng)) for p in PLACES[c].values()) > REACH_KM:
            raise TwiggyError("LOCATION_OUTSIDE_CITY", "Coming soon to your location.", 422)
        point = (lat, lng)
    return {
        "diet": d, "allergens": known, "city": c, "budget": budget or settings.default_budget, "budget_set": bool(budget),
        "address": (address or "").strip() or f"{area or 'City centre'}, {c}", "area": area, "lat": point[0], "lng": point[1],
    }


def issue(s, user_id: str, kind: str, ttl_s: float, label: str = "") -> str:
    raw = f"twg_{kind}_{secrets.token_urlsafe(32)}"
    s.add(Token(hash=_digest(raw), user_id=user_id, kind=kind, label=label, expires_at=time.time() + ttl_s))
    return raw


def issue_token(user_id: str, kind: str, ttl_s: float, label: str = "") -> str:
    with write() as s:
        return issue(s, user_id, kind, ttl_s, label)


def _new_user(s, **fields) -> User:
    user = User(**fields)
    s.add(user)
    s.flush()
    s.add(Cart(user_id=user.id))
    s.flush()
    return user


def signup(email: str, password: str, name: str, profile: dict) -> tuple[User, str]:
    email = email.strip().lower()
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email) or len(email) > 254:
        raise TwiggyError("INVALID_EMAIL", "Enter a valid email address.", 422)
    if not 8 <= len(password) <= 200:
        raise TwiggyError("WEAK_PASSWORD", "Use a password of 8 to 200 characters.", 422)
    hashed = hash_password(password)
    try:
        with write() as s:
            user = _new_user(s, email=email, password_hash=hashed, name=name.strip()[:80], **profile)
            return user, issue(s, user.id, "session", settings.session_days * 86400)
    except IntegrityError:
        raise TwiggyError("EMAIL_TAKEN", "That email already has an account. Log in instead.", 409) from None


def login(email: str, password: str) -> tuple[User, str]:
    with read() as s:
        user = s.scalar(select(User).where(User.email == email.strip().lower()))
    # Hash even when the account is missing, so timing does not reveal which emails exist.
    ok = _verify_password(password[:200], user.password_hash if user and user.password_hash else _DUMMY)
    if not (user and ok):
        raise TwiggyError("BAD_CREDENTIALS", "Email or password is wrong.", 401)
    return user, issue_token(user.id, "session", settings.session_days * 86400)


def try_demo() -> tuple[User, str]:
    """An account of their own for a visitor who only wants to look, so nobody meets another's cart, chats or orders."""
    profile = clean_profile(diet="veg", allergens=["peanut"], city="Bengaluru", area="Indiranagar", budget=500, address=None)
    with write() as s:
        user = _new_user(s, name="", **profile)
        return user, issue(s, user.id, "session", settings.eval_token_hours * 3600)


def create_eval_user(profile: dict) -> str:
    with write() as s:
        user = _new_user(s, name="Eval user", **profile)
        return issue(s, user.id, "eval", settings.eval_token_hours * 3600)


_turns: dict[str, tuple[User, Token, float, bool]] = {}


def for_this_turn(user: User) -> str:
    """A token for one message, for the MCP server in this same process. It never leaves memory, so it is never written down."""
    raw = f"twg_genie_{secrets.token_urlsafe(32)}"
    remember(raw, user, stored=False)
    return raw


def remember(raw: str, user: User, seconds: float = 30, stored: bool = True) -> None:
    """Genie has just loaded this user and made this token for one message: its tool calls need not look both up again.
    Kept short, and only for looking around. Adding, previewing and placing read the user afresh, so a new allergy counts at once."""
    for old in [k for k, v in list(_turns.items()) if v[1].expires_at < time.time()]:  # left by a turn that never ended
        _turns.pop(old, None)
    _turns[_digest(raw)] = user, Token(user_id=user.id, kind="genie", expires_at=time.time() + 600), time.monotonic() + seconds, stored


def authenticate(raw: str | None, kinds: tuple[str, ...]) -> tuple[User, Token] | None:
    if not raw or len(raw) > 200:
        return None
    if (known := _turns.get(_digest(raw))) and known[1].kind in kinds and time.monotonic() < known[2]:
        return known[0], known[1]
    if known and not known[3]:  # no table has this one
        if known[1].kind not in kinds or known[1].expires_at < time.time():
            return None
        with read() as s:
            user = s.get(User, known[1].user_id)
        return (user, known[1]) if user else None
    with read() as s:
        row = s.execute(
            select(User, Token).join(Token, Token.user_id == User.id).where(Token.hash == _digest(raw))
        ).first()
    if not row or row[1].expires_at < time.time() or row[1].kind not in kinds:
        return None
    return row[0], row[1]


def revoke(raw: str) -> None:
    known = _turns.pop(_digest(raw), None)
    if known is None or known[3]:
        with once() as s:
            s.execute(delete(Token).where(Token.hash == _digest(raw)))


def list_mcp_tokens(user_id: str) -> list[dict]:
    with read() as s:
        rows = s.scalars(
            select(Token).where(Token.user_id == user_id, Token.kind == "mcp", Token.expires_at > time.time())
            .order_by(Token.created_at.desc())
        )
        return [{"id": t.id, "label": t.label, "created_at": t.created_at, "expires_at": t.expires_at} for t in rows]


def revoke_mcp_token(user_id: str, token_id: str) -> None:
    with write() as s:
        gone = s.execute(delete(Token).where(Token.id == token_id, Token.user_id == user_id, Token.kind == "mcp"))
        if not gone.rowcount:
            raise TwiggyError("NOT_FOUND", "No such token.", 404)


def update_profile(user_id: str, name: str, profile: dict, keep_location: bool = False) -> User:
    with write() as s:
        user = s.get(User, user_id)
        if keep_location and user.city == profile["city"]:
            profile = {k: v for k, v in profile.items() if k not in ("area", "lat", "lng")}
        for k, v in {"name": name.strip()[:80], **profile}.items():
            setattr(user, k, v)
        return user
