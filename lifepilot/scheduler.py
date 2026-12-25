"""The heartbeat: what should reach you right now, and through which door.

`Scheduler.due(now)` is called about once a minute by whichever process is running
(the Telegram bot or the API server). It has no timers of its own, which keeps it easy
to test: give it a time and it says what's due. It runs:

* the focus tether, every call;
* the chief of staff, every `CHECK_EVERY_MIN` minutes (in shadow mode the chief only
  records predictions, so nothing is delivered);
* follow-ups you agreed to ("check back at 6"), as soon as they're due;
* the night debrief, once a day at `DEBRIEF_TIME`;
* budget alerts (finance.py), at 80% and 100% of a monthly budget;
* routines (routines.py): reminders, calls, briefs and check-ins on your schedule. Check-ins
  need the language model, so they run in `tick`, the async version of `due`.

Every delivered notice is written to the ledger as `notice.sent`, so the phone app can
fetch what it missed and the chief can count interruptions honestly.
"""
from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:  # pragma: no cover
    from .core import LifePilot

log = logging.getLogger(__name__)

DEBRIEF_GRACE = timedelta(hours=2)  # a server that starts later than this skips today's debrief


@dataclass
class Notice:
    kind: str                     # tether | chief | followup | debrief | routine | job | distraction | money
    rung: str                     # silent note | chime | soft chime | banner | voice note | call-style ring
    text: str                     # what you'd hear or read
    reason: str = ""              # the why receipt
    task_id: int | None = None
    switch_to: int | None = None  # a waiting deadline task you might switch to
    id: int | None = None         # the notice.sent event

    def as_dict(self) -> dict:
        return asdict(self)


class Notifier(Protocol):
    async def deliver(self, notice: Notice) -> None: ...


class LogNotifier:
    """Prints notices. Useful on a server with no doors connected yet."""

    async def deliver(self, notice: Notice) -> None:
        log.info("[%s/%s] %s (why: %s)", notice.kind, notice.rung, notice.text, notice.reason)


class FanOut:
    """Delivers each notice through every door; one broken door doesn't block the others."""

    def __init__(self, *notifiers: Notifier):
        self.notifiers = [n for n in notifiers if n is not None]

    async def deliver(self, notice: Notice) -> None:
        for n in self.notifiers:
            try:
                await n.deliver(notice)
            except Exception:  # noqa: BLE001
                log.exception("delivering notice %s through %s failed", notice.id, type(n).__name__)


class Scheduler:
    def __init__(self, lp: "LifePilot"):
        self.lp = lp
        self._last_check: datetime | None = None
        self._jobs: list = []        # check-in routines waiting for `tick` to run them

    async def tick(self, now: datetime | None = None) -> list[Notice]:
        """`due`, plus the check-ins that need the language model. The heartbeat calls this."""
        now = now or self.lp.now()
        await asyncio.to_thread(self.lp.weather.refresh)       # so a talk and the morning brief have it ready
        out = self.due(now)
        jobs, self._jobs = self._jobs, []
        for r in jobs:
            text, _meta = await self.lp.conversation.task(r["text"], source=f"routine:{r['id']}",
                                                          name=f"your routine “{r['name']}”", now=now)
            if text is None and not self.lp.conversation.has_model and r["builtin"] is None:
                text = f"⏰ {r['text']}"          # without a model, your own check-in is a plain reminder
            if text:
                out += self._send([Notice("routine", "banner", text, f"your routine “{r['name']}”")], now)
        return out

    def due(self, now: datetime | None = None) -> list[Notice]:
        now = now or self.lp.now()
        out: list[Notice] = []

        n = self.lp.tick(now)
        if n:
            out.append(Notice("tether", n.rung, n.message, n.reason, n.task_id, n.waiting_id))

        if self.lp.aw is not None:
            d = self.lp.distraction.check(now)
            if d:
                out.append(Notice("distraction", "banner", d[0], d[1], d[2]))

        every = timedelta(minutes=self.lp.s.check_every_min)
        if self._last_check is None or now - self._last_check >= every:
            self._last_check = now
            for d in self.lp.check(now):
                if not self.lp.s.shadow_mode:
                    out.append(Notice("chief", d.rung, d.message, d.reason, d.task_id))

        for f in self.lp.ledger.query("SELECT * FROM followups WHERE status='pending' AND due<=? ORDER BY due",
                                      now.isoformat(timespec="seconds")):
            self.lp.ledger.record("followup.fired", "chief", {"followup": f["id"]}, ts=now, cause=f["id"])
            out.append(Notice("followup", "voice note", f"Checking in like we agreed: {f['about']}. How's it going?",
                              "you asked me to check back", f["task"]))

        if self._debrief_due(now):
            self.lp.ledger.record("debrief.sent", "chief", {"date": now.date().isoformat()}, ts=now)
            out.append(Notice("debrief", "silent note", self.lp.debrief(now), "it's debrief time"))

        out += [Notice("money", rung, text, why) for rung, text, why in self.lp.finance.alerts(now)]
        out += self._routines(now)
        return self._send(out, now)

    def _send(self, notices: list[Notice], now: datetime) -> list[Notice]:
        for notice in notices:
            notice.id = self.lp.ledger.record("notice.sent", "chief", {
                k: v for k, v in notice.as_dict().items() if k != "id"}, ts=now)
        return notices

    def _routines(self, now: datetime) -> list[Notice]:
        from .routines import RUNGS, morning_brief, weekly_review, wrap_up_agenda
        out = []
        for r in self.lp.routines.due(now):
            why = f"your routine “{r['name']}”"
            if r["action"] == "check_in":
                self._jobs.append(r)
            elif r["action"] == "morning_brief":
                out.append(Notice("routine", RUNGS["morning_brief"], morning_brief(self.lp, now), why))
            elif r["action"] == "weekly_review":
                out.append(Notice("routine", RUNGS["weekly_review"], weekly_review(self.lp, now), why))
            elif r["action"] == "wrap_up":
                agenda = wrap_up_agenda(self.lp, now)
                if agenda:
                    out.append(Notice("routine", RUNGS["wrap_up"], agenda, why))
            elif r["action"] == "call":
                out.append(Notice("routine", RUNGS["call"], r["text"] or r["name"], why))
            else:
                out.append(Notice("routine", RUNGS["remind"], f"⏰ {r['text'] or r['name']}", why))
        return out

    def _debrief_due(self, now: datetime) -> bool:
        at = now.replace(hour=self.lp.s.debrief_time.hour, minute=self.lp.s.debrief_time.minute,
                         second=0, microsecond=0)
        if not (at <= now < at + DEBRIEF_GRACE):
            return False
        today = now.replace(hour=0, minute=0, second=0, microsecond=0).isoformat(timespec="seconds")
        return not any(True for _ in self.lp.ledger.events("debrief.sent", since=today))

    def notices(self, after: int = 0, limit: int = 50) -> list[dict]:
        rows = self.lp.ledger.query(
            "SELECT id, ts, payload FROM events WHERE type='notice.sent' AND id>? ORDER BY id LIMIT ?", after, limit)
        return [{"id": r["id"], "ts": r["ts"], **json.loads(r["payload"])} for r in rows]
