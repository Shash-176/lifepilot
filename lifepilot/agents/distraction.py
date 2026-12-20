"""Distraction nudges: a word when you drift while something matters.

With ActivityWatch running on the laptop, LifePilot sees which app or site has had your attention
and for how long (it reads window titles locally; nothing about them leaves the computer except the
nudge text). When a timebox is running and you've been on a distracting app or site for
`DISTRACTION_MIN` minutes, it sends one gentle nudge, then waits `COOLDOWN` before another. With no
timebox, it speaks up only when something is due within three hours and you've drifted twice as long.

The list of distracting apps and sites is yours: `DISTRACTIONS` in .env, comma separated.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # pragma: no cover
    from ..core import LifePilot

DEFAULT = ("youtube", "instagram", "netflix", "reddit", "twitter", "x.com", "facebook", "hotstar", "primevideo",
           "prime video", "spotify", "twitch", "9gag", "snapchat", "steam", "valorant", "minecraft", "discord")
COOLDOWN = timedelta(minutes=30)
DUE_SOON = timedelta(hours=3)


def matches(activity, words: tuple[str, ...]) -> str | None:
    hay = f"{activity.app} {activity.title}".lower()
    return next((w for w in words if w and w in hay), None)


class DistractionWatch:
    def __init__(self, lp: "LifePilot"):
        self.lp = lp

    def words(self) -> tuple[str, ...]:
        mine = [w.strip().lower() for w in (self.lp.s.distractions or "").split(",") if w.strip()]
        return tuple(mine) or DEFAULT

    def _recent(self, now: datetime) -> bool:
        since = (now - COOLDOWN).isoformat(timespec="seconds")
        return any(True for _ in self.lp.ledger.events("distraction.nudged", since=since))

    def check(self, now: datetime, activity=None) -> tuple[str, str, int | None] | None:
        """(message, reason, task id) when a nudge is due, else None. Records the nudge."""
        if activity is None:
            activity = self.lp.aw.current() if self.lp.aw else None
        if activity is None or activity.afk or self.lp.s.in_quiet_hours(now.time()):
            return None
        what = matches(activity, self.words())
        if what is None or self._recent(now):
            return None
        limit = self.lp.s.distraction_min
        task = self.lp.focus.active()
        site = what.capitalize() if what != "x.com" else "X"
        if task is not None and activity.streak_min >= limit:
            msg = (f"👀 {activity.streak_min} min on {site} while “{task['title']}” is running. "
                   "Back to it, or pause the timebox on purpose?")
            why = f"a timebox is running and you've been on {site} for {activity.streak_min} min"
        elif task is None and activity.streak_min >= 2 * limit:
            soon = self.lp.ledger.one(
                "SELECT * FROM tasks WHERE status='open' AND due IS NOT NULL AND due<=? ORDER BY due LIMIT 1",
                (now + DUE_SOON).isoformat(timespec="seconds"))
            if soon is None:
                return None
            left = int((datetime.fromisoformat(soon["due"]) - now).total_seconds() // 60)
            msg = (f"👀 {activity.streak_min} min on {site}, and “{soon['title']}” is due in "
                   f"{left // 60} h {left % 60} min. Start it now?")
            why = f"something is due soon and you've been on {site} for {activity.streak_min} min"
            task = soon
        else:
            return None
        self.lp.ledger.record("distraction.nudged", "tether", {
            "site": what, "minutes": activity.streak_min, "task": task["id"]}, ts=now)
        return msg, why, task["id"]
