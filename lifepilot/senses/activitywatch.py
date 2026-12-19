"""ActivityWatch feed: which app you're in, and for how long without a break.

ActivityWatch (https://activitywatch.net) is free, open source and keeps its data on
your device. It serves a local REST API on port 5600; we only read from it.
If it isn't running, every call here returns None and LifePilot carries on.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

log = logging.getLogger(__name__)

GAP = timedelta(minutes=2)   # a gap shorter than this doesn't break a streak


@dataclass
class Activity:
    app: str
    title: str
    streak_min: int          # minutes in this app without a break
    afk: bool


def _ts(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def streak(events: list[dict], now: datetime) -> tuple[str, str, int] | None:
    """events: ActivityWatch window events, newest first. Returns (app, title, minutes)."""
    if not events:
        return None
    latest = events[0]
    app = latest["data"].get("app", "?")
    start = _ts(latest["timestamp"])
    prev_start = start
    for ev in events[1:]:
        if ev["data"].get("app") != app:
            break
        ev_start = _ts(ev["timestamp"])
        ev_end = ev_start + timedelta(seconds=ev.get("duration", 0))
        if prev_start - ev_end > GAP:
            break
        start = prev_start = ev_start
    return app, latest["data"].get("title", ""), max(0, int((now - start).total_seconds() // 60))


class ActivityWatch:
    def __init__(self, url: str = "http://localhost:5600"):
        self.url = url.rstrip("/")

    def _get(self, path: str, **params):
        import httpx
        r = httpx.get(f"{self.url}/api/0{path}", params=params, timeout=3)
        r.raise_for_status()
        return r.json()

    def current(self) -> Activity | None:
        try:
            buckets = self._get("/buckets/")
            window = next((b for b, info in buckets.items() if info.get("type") == "currentwindow"), None)
            afk_b = next((b for b, info in buckets.items() if info.get("type") == "afkstatus"), None)
            if not window:
                return None
            now = datetime.now(timezone.utc)
            start = (now - timedelta(hours=4)).isoformat()
            events = self._get(f"/buckets/{window}/events", start=start, limit=500)
            got = streak(events, now)
            if not got:
                return None
            afk = False
            if afk_b:
                last = self._get(f"/buckets/{afk_b}/events", limit=1)
                afk = bool(last) and last[0]["data"].get("status") == "afk"
            app, title, mins = got
            return Activity(app, title, mins, afk)
        except Exception as exc:  # noqa: BLE001 - not running, not installed, etc.
            log.debug("ActivityWatch unavailable: %s", exc)
            return None
