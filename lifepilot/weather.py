"""The weather, from Open-Meteo: free, with no key or account. All it's ever sent is the name or position of a town.

"Do I need an umbrella?" is answered by `Weather.report`. Once LifePilot knows where you live, every talk and the
morning brief also get one line on today (`line`), from a copy the heartbeat keeps fresh, so nothing waits for it.

Weather data by Open-Meteo.com (CC BY 4.0).
"""
from __future__ import annotations

import contextlib
import json
import logging
import time
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta, timezone
from typing import TYPE_CHECKING, Any, Callable

if TYPE_CHECKING:  # pragma: no cover
    from .core import LifePilot

log = logging.getLogger(__name__)

FIND = "https://geocoding-api.open-meteo.com/v1/search"
FORECAST = "https://api.open-meteo.com/v1/forecast"
CREDIT = {"label": "Weather data by Open-Meteo.com", "url": "https://open-meteo.com/"}
DAYS = 14
FRESH_S = 30 * 60          # an answer may be this old
AGAIN_S = 10 * 60          # after a failure, the heartbeat waits this long
LINE_S = 3 * 3600          # the line in a talk may be this old, when the network has been away
WET = 40                   # percent: from here on rain is worth planning for
WINDY = 40                 # km/h

# WMO weather codes, as Open-Meteo gives them, in words you'd say.
SKY = {0: "clear", 1: "mostly clear", 2: "partly cloudy", 3: "cloudy", 45: "foggy", 48: "freezing fog",
       51: "light drizzle", 53: "drizzle", 55: "heavy drizzle", 56: "freezing drizzle", 57: "freezing drizzle",
       61: "light rain", 63: "rain", 65: "heavy rain", 66: "freezing rain", 67: "freezing rain",
       71: "light snow", 73: "snow", 75: "heavy snow", 77: "snow grains",
       80: "light showers", 81: "showers", 82: "very heavy showers", 85: "snow showers", 86: "heavy snow showers",
       95: "thunderstorms", 96: "thunderstorms with hail", 97: "heavy thunderstorms", 99: "thunderstorms with hail"}


class WeatherError(ValueError):
    """The message is safe to show or say."""


@dataclass(frozen=True)
class Place:
    name: str
    region: str
    country: str               # two letters
    lat: float
    lon: float
    zone: str = ""             # its time zone, like Asia/Kolkata
    land: str = ""             # the country's name

    @property
    def in_full(self) -> str:
        return ", ".join(dict.fromkeys(filter(None, (self.name, self.region, self.land or self.country))))

    def __str__(self) -> str:
        return f"{self.name}, {self.region}" if self.region and self.region != self.name else self.name


def _get(url: str, params: dict[str, Any]) -> dict[str, Any]:
    import httpx
    r = httpx.get(url, params=params, timeout=4)
    r.raise_for_status()
    return r.json()


class Weather:
    def __init__(self, lp: "LifePilot", get: Callable[[str, dict[str, Any]], dict[str, Any]] = _get):
        self.lp = lp
        self.get = get
        self._kept: dict[Place, tuple[float, dict[str, Any]]] = {}
        self._failed = float("-inf")

    # ------------------------------------------------------------- places
    def home(self) -> Place | None:
        row = self.lp.ledger.one("SELECT payload FROM events WHERE type='home.set' ORDER BY id DESC LIMIT 1")
        return Place(**json.loads(row["payload"])["place"]) if row else None

    def live_in(self, place: Place, *, now: datetime, actor: str, cause: int | None = None) -> None:
        if place != self.home():
            self.lp.ledger.record("home.set", actor, {"place": asdict(place)}, ts=now, cause=cause)

    def find(self, name: str) -> Place:
        """The town someone means. Among towns with one name, the one nearest home, or else in your time zone."""
        hits = self._ask(FIND, {"name": name, "count": 10}).get("results") or []
        if not hits:
            raise WeatherError(f"I couldn't find a place called {name}")
        home = self.home()
        near = (lambda h: h.get("country_code") == home.country) if home else \
            (lambda h: h.get("timezone") == self.lp.s.timezone.key)
        h = next((h for h in hits if near(h)), hits[0])
        return Place(h["name"], h.get("admin1", ""), h.get("country_code", ""), h["latitude"], h["longitude"],
                     h.get("timezone", ""), h.get("country", ""))

    # ------------------------------------------------------------- what it's like
    def report(self, name: str, day: date, now: datetime, days: int = 1) -> tuple[Place, str]:
        """What to expect from `day` on, at the place named or else at home."""
        place = self.find(name) if name else self.home()
        if place is None:
            raise WeatherError("no home town is set yet. Ask which town they live in and save it with live_in, "
                               "which answers this too")
        f = self._forecast(place)
        lines = [words(f, day + timedelta(days=i), now) for i in range(max(1, min(days, DAYS)))]
        return place, f"{place}: {lines[0]}" if len(lines) == 1 else "\n".join([f"{place}:", *lines])

    def line(self, now: datetime) -> str | None:
        """Today at home, if it's already here. Never waits."""
        place = self.home()
        at, kept = self._kept.get(place, (0.0, None))
        if place is None or kept is None or time.monotonic() - at > LINE_S:
            return None
        return f"{place.name}: {words(kept, now.date(), now)}"

    def refresh(self) -> None:
        """Keep home's weather ready. The heartbeat calls this off the event loop; it asks at most twice an hour."""
        place = self.home()
        if place is None or time.monotonic() - self._failed < AGAIN_S:
            return
        try:
            self._forecast(place)
        except WeatherError:
            self._failed = time.monotonic()

    def _forecast(self, place: Place) -> dict[str, Any]:
        at, kept = self._kept.get(place, (0.0, None))
        if kept is not None and time.monotonic() - at < FRESH_S:
            return kept
        got = self._ask(FORECAST, {
            "latitude": place.lat, "longitude": place.lon, "timezone": "auto", "forecast_days": DAYS + 1,
            "current": "temperature_2m,apparent_temperature,weather_code",
            "hourly": "precipitation_probability",
            "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max,wind_speed_10m_max"})
        if len(self._kept) > 20:
            self._kept.clear()
        self._kept[place] = (time.monotonic(), got)
        return got

    def _ask(self, url: str, params: dict[str, Any]) -> dict[str, Any]:
        with contextlib.suppress(Exception):       # often it's only a hiccup, so there's a second try
            return self.get(url, params)
        try:
            return self.get(url, params)
        except Exception as exc:  # noqa: BLE001 - offline, busy or changed: the answer is the same
            log.warning("weather: %s", type(exc).__name__)
            raise WeatherError("the weather service isn't answering right now") from exc


def words(f: dict[str, Any], day: date, now: datetime) -> str:
    """One day of a forecast, the way you'd say it. Today and tomorrow are the place's own."""
    there = now.astimezone(timezone(timedelta(seconds=f.get("utc_offset_seconds", 0))))
    ahead = (day - now.date()).days
    if ahead in (0, 1):
        day = there.date() + timedelta(days=ahead)
    daily = f["daily"]
    if day.isoformat() not in daily["time"]:
        raise WeatherError(f"I can only see the weather for the next {DAYS} days")
    i = daily["time"].index(day.isoformat())
    low, high = round(daily["temperature_2m_min"][i]), round(daily["temperature_2m_max"][i])
    wind = daily["wind_speed_10m_max"][i] or 0
    rain = _rain(f["hourly"], day, there.hour if ahead == 0 else 0, daily["precipitation_probability_max"][i] or 0)
    rest = rain + (f", wind up to {round(wind)} km/h" if wind >= WINDY else "") + "."
    if ahead == 0:
        c = f["current"]
        t, feels = round(c["temperature_2m"]), round(c["apparent_temperature"])
        like = f", feels like {feels}°" if abs(feels - t) >= 2 else ""
        return f"{t}°C now{like}, {SKY.get(c['weather_code'], 'fair')}. Today {low} to {high}°{rest}"
    name = "Tomorrow" if ahead == 1 else day.strftime("%A") if ahead < 7 else f"{day.strftime('%A')} {day.day} {day.strftime('%B')}"
    return f"{name} {SKY.get(daily['weather_code'][i], 'fair')}, {low} to {high}°C{rest}"


def _rain(hourly: dict[str, Any], day: date, since: int, whole_day: int) -> str:
    """", 80% chance of rain from about 4 pm", counting only the hours still to come."""
    hours = [(datetime.fromisoformat(t).hour, p or 0) for t, p in zip(hourly["time"], hourly["precipitation_probability"])
             if t.startswith(day.isoformat())]
    left = [(h, p) for h, p in hours if h >= since]
    chance = max((p for _, p in left), default=whole_day)
    if chance < WET:
        return ", rain unlikely"
    wet = [h for h, p in left if p >= WET]
    if not wet or len(wet) >= 12:
        when = ""
    elif since and wet[0] == since:
        when = " in the next hour" if len(wet) == 1 else " from now on"
    else:
        when = f" {'around' if len(wet) <= 2 else 'from about'} {wet[0] % 12 or 12} {'am' if wet[0] < 12 else 'pm'}"
    return f", {chance}% chance of rain{when}"
