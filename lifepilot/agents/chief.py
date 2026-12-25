"""Chief of staff: the only agent allowed to interrupt you.

Agents propose; the chief weighs each proposal against priority, quiet hours, a daily interruption budget and what it
already told you, and picks a rung on the escalation ladder. In practice (shadow) mode it only *predicts* what it would
have done, so you can grade it before it earns the right to act.

About a deadline it speaks up when there's still time to act on it, each step once and each louder than the last: plan
for it, it's getting tight, it's now or never, and after that "it was due", once. Moving the deadline starts afresh, and
"not now" brings the same step back later. Time you sleep through doesn't count as time left, so what's due early
tomorrow comes up this evening and not in the night.

What happens at its time, like a class or a dentist visit, is no work to be done by then. You hear about it an hour
ahead and again ten minutes ahead, in practice mode too: it's your own reminder, and no suggestion.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from typing import Callable

from ..config import Settings
from ..ledger import Ledger
from ..router.when import clock, day_only
from .focus import FocusPilot, _human

LADDER = ["silent note", "chime", "voice note", "call-style ring", "real call"]
PLAN, TIGHT, NOW, LATE = 1, 2, 3, 4       # the steps: how close it is
YOU_KNOW = timedelta(minutes=15)          # you just told it about this yourself
FAR = timedelta(days=3)


@dataclass
class Decision:
    task_id: int
    title: str
    rung: str | None          # None = hold, say nothing
    reason: str               # the "why receipt"
    message: str              # what you would hear
    step: int = 0
    yours: bool = False       # a time you set yourself: goes out in practice mode, and isn't counted as an interruption
    due: str = ""

    @property
    def key(self) -> str:
        """The same for what the phone was told ahead (reach.py)."""
        return f"task:{self.task_id}:{self.due[:16]}:{self.step}"


class ChiefOfStaff:
    name = "chief"

    def __init__(self, ledger: Ledger, focus: FocusPilot, settings: Settings,
                 activity: Callable[[], object] | None = None):
        self.ledger, self.focus, self.s = ledger, focus, settings
        self.activity = activity      # returns an Activity (app, streak_min, afk) or None
        self.held: list[Decision] = []  # what the deep-work shield is holding back

    def interruptions_today(self, now: datetime) -> int:
        """How often it spoke up of its own accord. Several things said at once are one interruption."""
        start = now.replace(hour=0, minute=0, second=0, microsecond=0).isoformat(timespec="seconds")
        kind = "prediction.made" if self.s.shadow_mode else "chief.interrupted"
        return len({e.ts for e in self.ledger.events(kind, since=start)
                    if e.payload.get("agent", "chief") == "chief" and not e.payload.get("yours")})

    def _told(self, task) -> tuple[int, datetime | None]:
        """The last step it told you about for this deadline, and when."""
        rows = self.ledger.query(
            "SELECT ts, json_extract(payload,'$.step') AS step FROM events "
            "WHERE type IN ('prediction.made','chief.interrupted') AND json_extract(payload,'$.subject')=? "
            "AND json_extract(payload,'$.due')=?", f"task:{task['id']}", task["due"])
        return (max((r["step"] or 0 for r in rows), default=0),
                max((datetime.fromisoformat(r["ts"]) for r in rows), default=None))

    def _ends(self, due: datetime) -> datetime:
        """When it has to be finished in practice. A deadline that's only a day ends when your day does."""
        end = datetime.combine(due.date(), self.s.day_end, due.tzinfo)
        return end if day_only(due) and self.s.day_end.hour >= 12 else due

    def assess(self, task, now: datetime) -> Decision:
        title = task["title"]

        def say(rung: str | None, reason: str, message: str = "", step: int = 0) -> Decision:
            return Decision(task["id"], title, rung, reason, message, step, due=task["due"] or "")

        if not task["due"]:
            return say(None, "no deadline")
        due = datetime.fromisoformat(task["due"])
        if due - now > FAR + timedelta(minutes=4 * task["est_min"]):
            return say(None, "days away")
        if task["fixed"]:
            return self._appointment(task, due, now)
        high = task["priority"] == "high"
        if now >= due:
            ago = now - due
            if due.date() != now.date():
                return say(None, "from another day: the brief and the evening have it")
            if ago < YOU_KNOW:
                return say(None, "only just due")
            return say("voice note" if high else "chime", f"overdue by {_human(ago.total_seconds() / 60)}",
                       f"“{title}” was due at {clock(due)}. Done, move it, or drop it?", LATE)

        need = self.focus.need(task)
        end = self._ends(due)
        left = (end - now).total_seconds() / 60
        whole_day = day_only(due)
        if left <= 0 or whole_day and self._evening_call_near(now):
            return say(None, "the evening call has it")
        awake = left if self.s.in_quiet_hours(now.time()) else left - self.s.quiet_minutes(now, end)
        slack = awake - need
        facts = f"due in {_human(math.ceil(left))}, needs about {need} min"
        ahead = (due.date() - now.date()).days
        day = {0: "today", 1: "tomorrow"}.get(ahead) or due.strftime("on %A")
        when = f"is due {day}" if whole_day else (
            f"is due at {clock(due)}, in {_human(math.ceil(left))}," if ahead == 0 else f"is due {day} at {clock(due)}")
        work = f"“{title}” {when} and needs about {_human(need)}."
        # What's due some time today is said more softly than what's due at a time: the evening call is its ring.
        if slack <= 15:
            rung = {(True, False): "call-style ring", (False, True): None}.get((high, whole_day), "voice note")
            return say(rung, f"deadline at risk: {facts}", f"{work} Shall we start now? I'll save where you are.", NOW)
        if slack <= 60:
            return say("voice note" if high and not whole_day else "chime", f"getting tight: {facts}", f"Heads up: {work}", TIGHT)
        if slack <= 180 and high:
            start = self._awake_after(now, slack)
            by = clock(start) + (" tomorrow" if start.date() > now.date() else "")
            return say("silent note", f"plan for it: {facts}", f"{work} It fits best if you start by {by}.", PLAN)
        return say(None, f"plenty of room: {facts}")

    def _evening_call_near(self, now: datetime) -> bool:
        """Whether the evening call, if you keep one, is less than an hour away or was today already."""
        r = self.ledger.one("SELECT at FROM routines WHERE action='wrap_up' AND enabled=1 AND deleted=0")
        return bool(r and r["at"]) and now + timedelta(hours=1) > datetime.combine(
            now.date(), time.fromisoformat(r["at"]), now.tzinfo)

    def _awake_after(self, now: datetime, minutes: float) -> datetime:
        """The time after that many minutes you're awake for."""
        t = now
        while minutes > 0:
            then = t + timedelta(minutes=minutes)
            t, minutes = then, self.s.quiet_minutes(t, then)
        return t.replace(second=0, microsecond=0)

    def _awake_before(self, end: datetime, minutes: float) -> datetime:
        t = end
        while minutes > 0:
            then = t - timedelta(minutes=minutes)
            t, minutes = then, self.s.quiet_minutes(then, t)
        return t.replace(second=0, microsecond=0)

    def latest_start(self, task) -> datetime:
        """When a deadline can't wait any longer."""
        return self._awake_before(self._ends(datetime.fromisoformat(task["due"])), self.focus.need(task) + 15)

    def ahead(self, now: datetime, until: datetime, hush: datetime | None = None) -> list[tuple[datetime, Decision]]:
        """Your appointments' reminders, and the rings for deadlines that can't wait, up to a time: when, and what it
        will say then if nothing changes. For the phone, in case the laptop sleeps. `hush`: you asked for quiet until
        then."""
        out = []
        for task in self.focus.open_tasks():
            if not task["due"] or task["started"]:
                continue
            due = datetime.fromisoformat(task["due"])
            if task["fixed"]:
                soon = max(10, self.s.check_every_min)
                moments = [(TIGHT, self._awake_before(due, 60)), (NOW, due - timedelta(minutes=soon))]
            elif self.s.shadow_mode:
                continue
            else:
                moments = [(NOW, max(self.latest_start(task), hush or now))]
            known = datetime.fromisoformat(task["touched"]) + YOU_KNOW
            until_later = datetime.fromisoformat(task["snoozed_until"]) if task["snoozed_until"] else known
            told, _ = self._told(task)
            for step, at in moments:
                at = max(at, known, until_later)
                if step <= told or not now < at <= until:
                    continue
                d = self.assess(task, at)
                if d.step == step and (d.yours or d.rung == "call-style ring"):
                    out.append((at, d))
        return out

    def _appointment(self, task, due: datetime, now: datetime) -> Decision:
        left = math.ceil((due - now).total_seconds() / 60)
        awake = left if self.s.in_quiet_hours(now.time()) else left - self.s.quiet_minutes(now, due)
        rung, message, step = None, "", 0
        if 0 < left <= max(10, self.s.check_every_min):
            rung, step = "voice note", NOW
            message = f"“{task['title']}” is at {clock(due)}, in {_human(left)}."
        elif left > 0 and awake <= 60:
            rung, step = "chime", TIGHT
            message = (f"“{task['title']}” is at {clock(due)}, in {_human(left)}." if due.date() == now.date() else
                       f"“{task['title']}” is tomorrow at {clock(due)}. Shall I call you in the morning to wake you up?")
        return Decision(task["id"], task["title"], rung, f"it's in {_human(left)}" if left > 0 else "it has begun",
                        message, step, yours=True, due=task["due"])

    def promise(self, due: datetime, now: datetime) -> str:
        """When you'll hear about an appointment you just made."""
        left = due - now
        if left < timedelta(minutes=20):
            return ""
        if left < timedelta(minutes=80):
            return " I'll remind you ten minutes before."
        hour_before = (due - timedelta(hours=1)).time()
        first = "the evening before" if self.s.in_quiet_hours(hour_before) and due.date() > now.date() else "an hour before"
        return f" I'll remind you {first} and ten minutes before."

    def check(self, now: datetime, *, hush: bool = False) -> list[Decision]:
        """Look at every open task and decide what, if anything, gets to interrupt. `hush`: you asked for quiet, so only
        the appointments you made yourself do."""
        quiet = self.s.in_quiet_hours(now.time())
        used = self.interruptions_today(now)
        act = self.activity() if self.activity else None
        deep = bool(act) and not act.afk and act.streak_min >= self.s.deep_work_min
        running = self.focus.active()
        out: list[Decision] = []
        self.held = []
        counted = False
        for task in self.focus.open_tasks():
            if running and task["id"] == running["id"]:
                continue  # the tether looks after the task you're on
            d = self.assess(task, now)
            if d.rung is None or hush and not d.yours or not self._news(task, d, now):
                continue
            urgent = d.rung in ("call-style ring", "real call")
            sure = urgent or (d.yours and d.step == NOW)
            if quiet and not sure:
                continue  # hold for the morning
            if deep and not sure:
                self.held.append(d)  # deep-work shield: wait for your next break
                continue
            if urgent and deep:
                d.reason += f"; you've been in {act.app} for {act.streak_min} min, but this can't wait"
            if urgent and quiet:
                d.reason += "; quiet hours, but the deadline won't wait"
            if not d.yours:
                if not counted and used >= self.s.interruption_budget and not urgent:
                    continue  # budget spent; only real risk breaks through
                used, counted = used if counted else used + 1, True
                d.reason += (f"; {max(self.s.interruption_budget - used, 0)} of {self.s.interruption_budget} "
                             "interruptions left today")
            out.append(d)
            self._record(d, task, now)
        return out

    def _news(self, task, d: Decision, now: datetime) -> bool:
        """Whether this is something you haven't heard yet, or asked to hear again now."""
        until = task["snoozed_until"]
        if until and now < datetime.fromisoformat(until):
            return False
        known = now - datetime.fromisoformat(task["touched"])
        if known < (YOU_KNOW / 3 if d.yours and d.step == NOW else YOU_KNOW):
            return False
        step, last = self._told(task)
        again = bool(until) and (last is None or last < datetime.fromisoformat(until))
        return again or d.step > step

    def _record(self, d: Decision, task, now: datetime) -> int:
        payload = {"agent": self.name, "subject": f"task:{d.task_id}", "rung": d.rung, "due": task["due"], "step": d.step,
                   "action": f"{d.rung}: {d.message}", "reason": d.reason, **({"yours": True} if d.yours else {})}
        kind = "prediction.made" if self.s.shadow_mode and not d.yours else "chief.interrupted"
        return self.ledger.record(kind, self.name, payload, ts=now)


class Coach:
    """Grades and trust. Later: personality tests, weekly review, the Sunday newsletter."""
    name = "coach"

    def __init__(self, ledger: Ledger):
        self.ledger = ledger

    def grade(self, prediction_id: int, good: bool, now: datetime) -> int:
        return self.ledger.record("prediction.graded", "user",
                                  {"prediction": prediction_id, "grade": 1 if good else 0}, ts=now)

    def ungraded(self, limit: int = 10) -> list:
        return self.ledger.query(
            "SELECT * FROM predictions WHERE grade IS NULL ORDER BY created DESC LIMIT ?", limit)

    def trust(self) -> dict[str, tuple[float | None, int]]:
        """Per agent: (share of graded predictions you marked good, how many graded)."""
        out: dict[str, tuple[float | None, int]] = {}
        for r in self.ledger.query(
                "SELECT agent, AVG(grade) AS avg, COUNT(grade) AS n FROM predictions GROUP BY agent"):
            out[r["agent"]] = (r["avg"], r["n"])
        return out
