"""Chief of staff: the only agent allowed to interrupt you.

Agents propose; the chief weighs each proposal against priority, quiet hours,
a daily interruption budget and how recently it already pinged you, and picks a
rung on the escalation ladder. In shadow mode it only *predicts* what it would
have done, so you can grade it before it earns the right to act.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Callable

from ..config import Settings
from ..ledger import Ledger
from .focus import FocusPilot, _human

LADDER = ["silent note", "chime", "voice note", "call-style ring", "real call"]
COOLDOWN = timedelta(minutes=60)


@dataclass
class Decision:
    task_id: int
    title: str
    rung: str | None          # None = hold, say nothing
    reason: str               # the "why receipt"
    message: str              # what you would hear


class ChiefOfStaff:
    name = "chief"

    def __init__(self, ledger: Ledger, focus: FocusPilot, settings: Settings,
                 activity: Callable[[], object] | None = None):
        self.ledger, self.focus, self.s = ledger, focus, settings
        self.activity = activity      # returns an Activity (app, streak_min, afk) or None
        self.held: list[Decision] = []  # what the deep-work shield is holding back

    def interruptions_today(self, now: datetime) -> int:
        start = now.replace(hour=0, minute=0, second=0, microsecond=0).isoformat(timespec="seconds")
        kind = "prediction.made" if self.s.shadow_mode else "chief.interrupted"
        return sum(1 for e in self.ledger.events(kind, since=start) if e.payload.get("agent", "chief") == "chief")

    def _recently_pinged(self, task_id: int, now: datetime) -> bool:
        since = (now - COOLDOWN).isoformat(timespec="seconds")
        for kind in ("prediction.made", "chief.interrupted"):
            for e in self.ledger.events(kind, since=since):
                if e.payload.get("subject") == f"task:{task_id}":
                    return True
        return False

    def assess(self, task, now: datetime) -> Decision:
        need = self.focus.need(task)
        title = task["title"]
        if not task["due"]:
            return Decision(task["id"], title, None, "no deadline", "")
        due = datetime.fromisoformat(task["due"])
        left = (due - now).total_seconds() / 60
        slack = left - need
        high = task["priority"] == "high"
        facts = f"due in {_human(max(left, 0))}, needs about {need} min"

        if left < 0:
            rung = "voice note" if high else "chime"
            return Decision(task["id"], title, rung, f"overdue by {_human(-left)}",
                            f"“{title}” was due {_human(-left)} ago. Done, move it, or drop it?")
        if slack < 15:
            rung = "call-style ring" if high else "voice note"
            return Decision(task["id"], title, rung, f"deadline at risk: {facts}",
                            f"“{title}” is due in {_human(left)} and needs about {need} min. "
                            f"Want to switch now? I'll save where you are.")
        if slack < 60:
            rung = "voice note" if high else "chime"
            return Decision(task["id"], title, rung, f"getting tight: {facts}",
                            f"Heads up: “{title}” is due in {_human(left)}, about {need} min of work.")
        if slack < 180 and high:
            return Decision(task["id"], title, "silent note", f"plan for it: {facts}",
                            f"“{title}” fits best if you start within {_human(slack)}.")
        return Decision(task["id"], title, None, f"plenty of room: {facts}", "")

    def check(self, now: datetime) -> list[Decision]:
        """Look at every open task and decide who, if anyone, gets to interrupt."""
        quiet = self.s.in_quiet_hours(now.time())
        used = self.interruptions_today(now)
        act = self.activity() if self.activity else None
        deep = bool(act) and not act.afk and act.streak_min >= self.s.deep_work_min
        running = self.focus.active()
        out: list[Decision] = []
        self.held = []
        for task in self.focus.open_tasks():
            if running and task["id"] == running["id"]:
                continue  # the tether looks after the task you're on
            d = self.assess(task, now)
            if d.rung is None or self._recently_pinged(task["id"], now):
                continue
            urgent = d.rung in ("call-style ring", "real call")
            if quiet and not urgent:
                continue  # hold for the morning
            if deep and not urgent:
                self.held.append(d)  # deep-work shield: wait for your next break
                continue
            if deep and urgent:
                d.reason += f"; you've been in {act.app} for {act.streak_min} min, but this can't wait"
            if quiet and urgent:
                d.reason += "; quiet hours, but the deadline won't wait"
            if used >= self.s.interruption_budget and not urgent:
                continue  # budget spent; only real risk breaks through
            used += 1
            d.reason += f"; {max(self.s.interruption_budget - used, 0)} of {self.s.interruption_budget} interruptions left today"
            out.append(d)
            self._record(d, now)
        return out

    def _record(self, d: Decision, now: datetime) -> int:
        payload = {"agent": self.name, "subject": f"task:{d.task_id}", "rung": d.rung,
                   "action": f"{d.rung}: {d.message}", "reason": d.reason}
        if self.s.shadow_mode:
            return self.ledger.record("prediction.made", self.name, payload, ts=now)
        return self.ledger.record("chief.interrupted", self.name, payload, ts=now)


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
