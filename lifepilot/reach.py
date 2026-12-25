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
    quiet: bool = False                # you asked for quiet then: no sound

    def as_dict(self) -> dict[str, Any]:
        return {"key": self.key, "at": self.at.isoformat(timespec="seconds"), "text": self.text, "call": self.call,
                **({"quiet": True} if self.quiet else {})}


def ahead(lp: "LifePilot", now: datetime) -> list[Coming]:
    """What will reach you in the next two days if nothing changes, soonest first."""
    from .routines import Schedule
    until = now + AHEAD
    hush = lp.quiet.until(now)
    out: list[Coming] = []
    for r in lp.routines.all():
        if r["enabled"] and r["next_run"] and r["action"] in ("remind", "call"):
            schedule, at = Schedule.from_row(r), datetime.fromisoformat(r["next_run"])
            for _ in range(AT_MOST):
                if at > until:
                    break
                if at > now:
                    call = r["action"] == "call"
                    out.append(Coming(routine_key(r["id"], at.isoformat()), at, routine_words(r), call,
                                      quiet=hush is not None and at < hush and not call))
                following = schedule.next_after(at)
                if following is None:
                    break
                at = following
    for f in lp.ledger.query("SELECT * FROM followups WHERE status='pending'"):
        at = datetime.fromisoformat(f["due"])
        waits = hush is not None and at < hush             # and is then said with the rest of what came in
        if now < (at := hush if waits else at) <= until:
            out.append(Coming(followup_key(f["id"]), at, followup_words(f), not waits))
    for at, d in lp.chief.ahead(now, until, hush):
        out.append(Coming(d.key, at, d.message, d.rung == "call-style ring", quiet=hush is not None and at < hush))
    return sorted(out, key=lambda c: (c.at, c.key))[:AT_MOST]


def stamp(coming: list[Coming], quiet: str = "") -> str:
    """Changes when what's coming up changes, or the quiet you asked for does."""
    return f"{zlib.crc32((json.dumps([c.as_dict() for c in coming]) + quiet).encode()):08x}"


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

    def _keys(self, notice_id: int | None) -> list[str]:
        ev = self.lp.ledger.event(notice_id) if notice_id else None
        return ev.payload.get("keys", []) if ev else []

    def news(self, after: int | None, known: str, ringing: str = "") -> dict[str, Any] | None:
        """Everything the phone doesn't know yet, or None."""
        now = self.lp.now()
        if after is None or after > self.lp.ledger.one("SELECT COALESCE(MAX(id), 0) AS n FROM events")["n"]:
            # a phone that's new here, or that knows more than this ledger because a backup was put back: from now on
            after = self.lp.ledger.one("SELECT COALESCE(MAX(id), 0) AS n FROM events WHERE type='notice.sent'")["n"]
            notices, fresh = [], True
        else:
            notices, upto = self._notices(after, now)
            fresh, after = upto != after, upto
        calls = [{"id": c["id"], "reason": c["reason"], "text": self.calls.opening(c["id"]).get("text") or "",
                  "keys": self._keys(c["notice"])} for c in self.calls.pending(now)]
        coming, hush = ahead(self.lp, now), self.lp.quiet.until(now)
        quiet = hush.isoformat(timespec="seconds") if hush else ""
        new_stamp = stamp(coming, quiet)
        if not (fresh or new_stamp != known or [c for c in calls if c["id"] != ringing] or ringing and not calls):
            return None
        out: dict[str, Any] = {"now": now.isoformat(timespec="seconds"), "after": after, "notices": notices, "calls": calls,
                               "stamp": new_stamp}
        if new_stamp != known:
            out["ahead"], out["quiet"] = [c.as_dict() for c in coming], quiet
        # so that a note about something you've done since goes away
        out["open"] = [r["id"] for r in self.lp.ledger.query("SELECT id FROM tasks WHERE status='open'")]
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
