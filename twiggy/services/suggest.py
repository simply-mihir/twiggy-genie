"""What to suggest right now, from the hour in India and the weather in the user's city."""

import logging
import re
import threading
import time
from datetime import datetime, timedelta, timezone

import httpx2

from ..config import CITIES, settings
from ..db import User
from ..genie import understand
from . import catalog, orders

log = logging.getLogger("twiggy.weather")

_HOURS = [
    (5, 11, "Good morning", ["idli sambar for breakfast", "masala dosa under 300", "something light and quick"]),
    (11, 16, "Lunch time", ["veg thali for lunch", "biryani for one under 350", "a healthy bowl in 45 minutes"]),
    (16, 19, "Evening snack?", ["pav bhaji under 200", "vada pav for two", "something sweet under 200"]),
    (19, 24, "Dinner time", ["something spicy under 300", "butter chicken for two", "kuch accha veg under 350"]),
    (0, 5, "Up late?", ["a dessert under 200", "fried rice under 300", "something quick in 40 minutes"]),
]
_WEATHER_IDEAS = {
    "rainy": ["vada pav", "pav bhaji", "something spicy"],
    "hot": ["something mild", "idli sambar", "a dessert"],
    "cool": ["biryani", "something spicy", "chole bhature"],
}
_AIRPORTS = {"Bengaluru": "VOBL", "Mumbai": "VABB", "Delhi": "VIDP", "Hyderabad": "VOHS", "Pune": "VAPO", "Chennai": "VOMM"}
_seen: dict[str, tuple[float, dict]] = {}  # city -> (when, weather)
_due: dict[str, float] = {}  # city -> when to ask again
_lock = threading.Lock()


def _sky(temp: float, wet: bool) -> dict:
    temp = round(temp)
    return {"kind": "rainy" if wet else "hot" if temp >= 32 else "cool" if temp <= 20 else "mild", "temp_c": temp}


def _open_meteo(city: str) -> dict:
    # City centre only: the user's own location is never sent to a third party.
    lat, lng = CITIES[city]
    now = httpx2.get("https://api.open-meteo.com/v1/forecast", timeout=10, params={
        "latitude": lat, "longitude": lng, "current": "temperature_2m,precipitation,weather_code",
    }).raise_for_status().json()["current"]
    code = now["weather_code"]
    return _sky(now["temperature_2m"], now["precipitation"] > 0 or 51 <= code <= 67 or code >= 80)


def _airport(city: str) -> dict:
    """The latest report from the city's airport. Pune's does not report around the clock."""
    reports = httpx2.get("https://aviationweather.gov/api/data/metar", timeout=10, params={
        "ids": _AIRPORTS[city], "format": "json", "hours": 3}).raise_for_status().json()
    last = max(reports, key=lambda r: r["reportTime"])
    return _sky(last["temp"], bool(re.search("RA|DZ|TS|SH", last.get("wxString") or "")))


def _fetch(city: str) -> dict:
    # Open-Meteo limits requests per IP address, and hosts like Render share theirs between many apps.
    try:
        return _open_meteo(city)
    except httpx2.HTTPError as e:
        log.info("open-meteo: %s, trying the airport", type(e).__name__)
        return _airport(city)


def _refresh(city: str) -> None:
    try:
        _seen[city] = (time.monotonic(), _fetch(city))
        _due[city] = time.monotonic() + 1800
    except (httpx2.HTTPError, KeyError, TypeError, ValueError) as e:
        status = f" {e.response.status_code}" if isinstance(e, httpx2.HTTPStatusError) else ""
        log.warning("weather for %s unavailable: %s%s", city, type(e).__name__, status)


def weather(city: str) -> dict | None:
    """{'kind': rainy|hot|cool|mild, 'temp_c': 24}, or None. Never waits: a slow weather service must not
    slow a chat, so this returns the last known value and refreshes it in the background."""
    if not settings.weather:
        return None
    now = time.monotonic()
    with _lock:
        due = _due.get(city, 0) <= now
        if due:
            _due[city] = now + 60  # one attempt at a time, and a pause after a failure
    if due:
        threading.Thread(target=_refresh, args=(city,), daemon=True).start()
    when, value = _seen.get(city, (0, None))
    return value if value and now - when < 7200 else None


def warm_up() -> None:
    for city in CITIES:
        weather(city)


def _orderable(user: User, idea: str) -> bool:
    msg = understand.read(idea)
    found = catalog.search(user, query=" ".join(msg.words), max_price=msg.max_total, max_eta_minutes=msg.max_eta,
                           min_spice=msg.min_spice, max_spice=msg.max_spice, limit=1)
    return bool(found.restaurants) and found.match == "exact"


def _this_hour() -> tuple:
    hour = datetime.now(timezone(timedelta(hours=5, minutes=30))).hour
    return next(h for h in _HOURS if h[0] <= hour < h[1])


def _outside(sky: dict | None, city: str) -> str:
    return f"It's {sky['kind']} in {city} right now, {sky['temp_c']}°C." if sky else ""


def moment(user: User) -> str:
    """The time of day and the weather, in a line. Unlike now(), it searches no menus."""
    return f"{_this_hour()[2]} {_outside(weather(user.city), user.city)}"


def now(user: User) -> dict:
    """Ideas this user can really order: weather first, then the time of day."""
    _, _, greeting, by_hour = _this_hour()
    sky = weather(user.city)
    by_sky = [i for i in _WEATHER_IDEAS.get(sky["kind"], []) if _orderable(user, i)][:2] if sky else []
    ideas = by_sky + [i for i in by_hour if _orderable(user, i) and i not in by_sky][:2]
    return {"greeting": greeting, "weather": sky, "reason": _outside(sky, user.city), "ideas": ideas or ["something light and mild"]}


def starters(user: User) -> dict:
    out, usual = now(user), orders.past(user).usual
    return out | {"usual": usual[0].name if usual else None}
