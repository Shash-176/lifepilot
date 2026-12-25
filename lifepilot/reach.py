"""Reaching your phone to the minute, with the app closed and even with the laptop asleep.

Two ways, and the phone uses both:

* **It's told.** The app keeps one question open (`GET /v1/reach`), which is answered the moment there's something: a
  notice, a call that rings, or a change in what's coming up. That needs no push service and no account. With a Firebase
  key the same things are pushed, and the app doesn't have to keep asking.
* **It knows ahead.** `ahead` lists what's coming up in the next two days, with the exact time and the words: your
  reminders and calls, agreed check-ins, appointments, and the ring for a deadline that can't wait. The phone sets its
  own alarms for them, so they come when the laptop is asleep, too.

Both carry the same key, so whichever comes first is shown and the other one is dropped.
"""
from __future__ import annotations

import asyncio
import json
import zlib
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any, Awaitable, Callable

if TYPE_CHECKING:  # pragma: no cover
    from .calls import CallManager
    from .core import LifePilot

AHEAD = timedelta(hours=48)
LONGEST_S = 280                        # how long a question may stay open
AT_MOST = 50                           # alarms on the phone; it asks again long before they run out
STILL_NEWS = timedelta(hours=12)       # older than this, it's for the chat and not for a notification


def routine_key(routine_id: int, run: str) -> str:
    return f"routine:{routine_id}:{run[:16]}"


def routine_words(r: Any) -> str:
    words = r["text"] or r["name"]
    return words if r["action"] == "call" else f"⏰ {words}"


def followup_key(followup_id: int) -> str:
    return f"followup:{followup_id}"


def followup_words(f: Any) -> str:
    return f"Checking in like we agreed: {f['about']}. How's it going?"


@dataclass(frozen=True)
class Coming:
    key: str
    at: datetime
    text: str
    call: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {"key": self.key, "at": self.at.isoformat(timespec="seconds"), "text": self.text, "call": self.call}


def ahead(lp: "LifePilot", now: datetime) -> list[Coming]:
    """What will reach you in the next two days if nothing changes, soonest first."""
    from .routines import Schedule
    until = now + AHEAD
    out: list[Coming] = []
    for r in lp.routines.all():
        if r["enabled"] and r["next_run"] and r["action"] in ("remind", "call"):
            schedule, at = Schedule.from_row(r), datetime.fromisoformat(r["next_run"])
            for _ in range(AT_MOST):
                if at > until:
                    break
                if at > now:
                    out.append(Coming(routine_key(r["id"], at.isoformat()), at, routine_words(r), r["action"] == "call"))
                following = schedule.next_after(at)
                if following is None:
                    break
                at = following
    for f in lp.ledger.query("SELECT * FROM followups WHERE status='pending'"):
        at = datetime.fromisoformat(f["due"])
        if now < at <= until:
            out.append(Coming(followup_key(f["id"]), at, followup_words(f), True))
    for at, d in lp.chief.ahead(now, until):
        out.append(Coming(d.key, at, d.message, d.rung == "call-style ring"))
    return sorted(out, key=lambda c: (c.at, c.key))[:AT_MOST]


def stamp(coming: list[Coming]) -> str:
    """Changes when what's coming up changes."""
    return f"{zlib.crc32(json.dumps([c.as_dict() for c in coming]).encode()):08x}"


class Reach:
    """Answers the phone's open question."""

    def __init__(self, lp: "LifePilot", calls: "CallManager", beat: Callable[[], Awaitable[None]]):
        self.lp, self.calls, self.beat = lp, calls, beat
        self.delivering = 0        # notices on their way out: whether they ring isn't decided yet

    def _notices(self, after: int, now: datetime) -> tuple[list[dict[str, Any]], int]:
        """What to show since then, and how far the phone is up to date with it."""
        rows = self.lp.ledger.query("SELECT id, ts, payload FROM events WHERE type='notice.sent' AND id>? ORDER BY id", after)
        out = []
        for r in rows:
            n, age = json.loads(r["payload"]), now - datetime.fromisoformat(r["ts"])
            after = r["id"]
            if self.calls.rings(n.get("kind"), n.get("rung")) and self.lp.ledger.one("SELECT 1 FROM calls WHERE notice=?", r["id"]):
                continue                                    # the ring says it
            if age < STILL_NEWS:
                out.append({"id": r["id"], "ts": r["ts"], "kind": n.get("kind"), "rung": n.get("rung"), "text": n["text"],
                            "task_id": n.get("task_id"), "keys": n.get("keys", [])})
        return out[-20:], after

    def news(self, after: int | None, known: str, ringing: str = "") -> dict[str, Any] | None:
        """Everything the phone doesn't know yet, or None."""
        now = self.lp.now()
        if after is None:                                   # a phone that's new here: from now on
            after = self.lp.ledger.one("SELECT COALESCE(MAX(id), 0) AS n FROM events WHERE type='notice.sent'")["n"]
            notices, fresh = [], True
        else:
            notices, upto = self._notices(after, now)
            fresh, after = upto != after, upto
        calls = [{"id": c["id"], "reason": c["reason"], "text": self.calls.opening(c["id"]).get("text") or ""}
                 for c in self.calls.pending(now)]
        coming = ahead(self.lp, now)
        new_stamp = stamp(coming)
        if not (fresh or new_stamp != known or [c for c in calls if c["id"] != ringing] or ringing and not calls):
            return None
        out: dict[str, Any] = {"now": now.isoformat(timespec="seconds"), "after": after, "notices": notices, "calls": calls,
                               "stamp": new_stamp}
        if new_stamp != known:
            out["ahead"] = [c.as_dict() for c in coming]
        return out

    async def wait(self, device: str, after: int | None, known: str, *, wait_s: float, ringing: str = "", due: bool = False,
                   gone: Callable[[], Awaitable[bool]] | None = None, every_s: float = 1.0) -> dict[str, Any]:
        """The news as soon as there is some, or nothing after a while. `due`: something is due on the phone's clock this
        minute, so don't wait for the next heartbeat."""
        loop = asyncio.get_running_loop()
        end, seen = loop.time() + wait_s, -1
        with self.calls.phone_listening(device):
            while True:
                if due:
                    await self.beat()
                if ringing:
                    self.calls.expire()
                top = self.lp.ledger.one("SELECT COALESCE(MAX(id), 0) AS n FROM events")["n"]
                if not self.delivering and (top != seen or loop.time() >= end):      # nothing happens without an event
                    seen = top
                    found = self.news(after, known, ringing)
                    if found:
                        return found
                if loop.time() >= end or gone is not None and await gone():
                    return {"now": self.lp.now().isoformat(timespec="seconds"), "after": after or 0, "notices": [], "calls": [],
                            "stamp": known}
                await asyncio.sleep(min(every_s, max(0.0, end - loop.time())))
