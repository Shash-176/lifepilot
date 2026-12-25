""""Don't disturb me until five."

Until then LifePilot brings nothing up by itself: no nudges, no check-ins, no ring for a deadline, no budget alerts. What
you asked for still comes. Reminders come without a sound, and a call you asked for rings, like an alarm you set. So that
nothing slips through, it says beforehand what falls in that time, and afterwards what came in, if anything did.

The phone goes by the same time (reach.py), also while the laptop sleeps, and can silence your other apps with it.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from .reach import ahead, followup_key, followup_words
from .router.when import clock, day_only

if TYPE_CHECKING:  # pragma: no cover
    from .core import LifePilot

USUAL = timedelta(hours=1)             # when you don't say how long
LONGEST = timedelta(days=7)
MENTION = 3                            # things it says beforehand, at most


def when(at: datetime, now: datetime) -> str:
    """"5 pm", "tomorrow 9 am", "Monday 9 am"."""
    days = (at.date() - now.date()).days
    return clock(at) if days == 0 else f"{'tomorrow' if days == 1 else at.strftime('%A')} {clock(at)}"


class Quiet:
    def __init__(self, lp: "LifePilot"):
        self.lp = lp

    def _asked(self) -> datetime | None:
        """The end of the last quiet you asked for, if that isn't closed yet."""
        row = self.lp.ledger.one("SELECT type, payload FROM events WHERE type IN ('quiet.set','quiet.over') "
                                 "ORDER BY id DESC LIMIT 1")
        return datetime.fromisoformat(json.loads(row["payload"])["until"]) if row and row["type"] == "quiet.set" else None

    def until(self, now: datetime) -> datetime | None:
        """When it ends, for as long as it's on."""
        end = self._asked()
        return end if end is not None and now < end else None

    def has_ended(self, now: datetime) -> bool:
        """Its time is over, and what came in meanwhile wasn't said yet."""
        end = self._asked()
        return end is not None and now >= end

    def begin(self, until: datetime, *, now: datetime, actor: str, cause: int | None = None) -> None:
        self.lp.ledger.record("quiet.set", actor, {"until": until.isoformat(timespec="seconds")}, ts=now, cause=cause)

    def finish(self, now: datetime, *, actor: str = "chief", cause: int | None = None) -> tuple[str, list[str]]:
        """Closes it. What came in meanwhile, in words, and which of the phone's own alarms that settles."""
        last = self.lp.ledger.one("SELECT COALESCE(MAX(id), 0) AS id FROM events WHERE type='quiet.over'")["id"]
        lines, keys = [], []
        for r in self.lp.ledger.query("SELECT ts, payload FROM events WHERE type='notice.sent' AND id>? "
                                      "AND json_extract(payload,'$.hushed') ORDER BY id", last):
            text = json.loads(r["payload"])["text"].strip().split("\n")[0]
            lines.append(f"{when(datetime.fromisoformat(r['ts']), now)}: {text}")
        for f in self.lp.ledger.query("SELECT * FROM followups WHERE status='pending' AND due<=? ORDER BY due",
                                      now.isoformat(timespec="seconds")):
            self.lp.ledger.record("followup.fired", "chief", {"followup": f["id"]}, ts=now, cause=f["id"])
            lines.append(followup_words(f))
            keys.append(followup_key(f["id"]))
        self.lp.ledger.record("quiet.over", actor, {}, ts=now, cause=cause)
        return "\n".join(f"• {line}" for line in lines), keys

    def beforehand(self, now: datetime, until: datetime) -> str:
        """What falls in that time, so you can still say what you want done about it."""
        said = []
        for t in self.lp.focus.open_tasks():
            if not t["due"] or t["started"]:
                continue
            due = datetime.fromisoformat(t["due"])
            if t["fixed"]:
                if now < due < until:
                    said.append((due, f"“{t['title']}” is at {clock(due)}, and I'll only show you that."))
            elif now < due and (start := self.lp.chief.latest_start(t)) < until:
                due_words = "due today" if day_only(due) and due.date() == now.date() else f"due {when(due, now)}"
                said.append((due, f"“{t['title']}” is {due_words} and needs about {self.lp.focus.need(t)} min, so start it "
                                  f"{f'by {when(start, now)}' if start > now else 'now'}."))
        for c in ahead(self.lp, now):
            if c.at >= until or not c.key.startswith("routine:"):
                continue
            text = c.text.removeprefix("⏰ ")
            said.append((c.at, f"I'll still ring at {when(c.at, now)}, as you asked: {text}." if c.call else
                         f"Your reminder at {when(c.at, now)} comes without a sound: {text}."))
        said.sort(key=lambda s: s[0])
        more = len(said) - MENTION
        return " ".join([words for _, words in said[:MENTION]] + ([f"And {more} more."] if more > 0 else []))
