"""The focus tether: lets you stay deep, then climbs the ladder only as the stakes rise.

When you start a timebox the tether watches it. Each rung fires once per session,
at a share of the timebox. If another task's deadline is at risk, the ladder is
the tight one (and jumps straight to a ring if that deadline can't wait). With
nothing waiting it is far more patient.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from ..config import Settings
from ..ledger import Ledger
from .focus import FocusPilot, _human

# (rung, share of the timebox) — from the blueprint: 20 / 25 / 28 / 30 min of a 25 min box
TIGHT = [("soft chime", 0.80), ("banner", 1.00), ("voice note", 1.12), ("call-style ring", 1.20)]
PATIENT = [("soft chime", 1.00), ("banner", 1.25), ("voice note", 1.60), ("call-style ring", 2.20)]
QUIET_CAP = "soft chime"  # in quiet hours the tether never goes louder than this


@dataclass
class Nudge:
    task_id: int
    title: str
    rung: str
    elapsed: int
    timebox: int
    message: str
    reason: str
    waiting_id: int | None = None   # the deadline task you might switch to


class Tether:
    name = "tether"

    def __init__(self, ledger: Ledger, focus: FocusPilot, settings: Settings):
        self.ledger, self.focus, self.s = ledger, focus, settings

    def waiting_deadline(self, now: datetime, exclude: int) -> tuple[object, float] | None:
        """The most at-risk other task with a deadline: (task, slack minutes)."""
        worst = None
        for t in self.focus.open_tasks():
            if t["id"] == exclude or not t["due"] or t["fixed"]:
                continue
            left = (datetime.fromisoformat(t["due"]) - now).total_seconds() / 60
            slack = left - self.focus.need(t)
            if slack < 120 and (worst is None or slack < worst[1]):
                worst = (t, slack)
        return worst

    def ladder(self, now: datetime, task_id: int) -> tuple[list[tuple[str, float]], tuple | None]:
        waiting = self.waiting_deadline(now, task_id)
        return (TIGHT if waiting else PATIENT), waiting

    def _sent(self, task_id: int, session_start: str) -> set[str]:
        return {e.payload["rung"] for e in self.ledger.events("tether.nudged", since=session_start)
                if e.payload.get("task") == task_id}

    def tick(self, now: datetime) -> Nudge | None:
        t = self.focus.active()
        if not t or not t["timebox_min"]:
            return None
        elapsed = self.focus.session_minutes(t, now)
        box = t["timebox_min"]
        ladder, waiting = self.ladder(now, t["id"])
        sent = self._sent(t["id"], t["started"])

        due_rungs = [r for r, share in ladder if elapsed >= box * share]
        if waiting and waiting[1] < 15 and elapsed >= 5:
            due_rungs = [r for r, _ in ladder]  # that deadline can't wait: go straight to the ring
        if self.s.in_quiet_hours(now.time()):
            due_rungs = [r for r in due_rungs if r == QUIET_CAP]
        fresh = [r for r in due_rungs if r not in sent]
        if not fresh:
            return None
        rung = due_rungs[-1]  # skip quieter rungs that are now too late
        if rung in sent:
            return None

        over = elapsed - box
        status = (f"{elapsed} of {box} min" if over <= 0 else f"{over} min past your {box} min timebox")
        reason = status
        if waiting:
            wt, slack = waiting
            left = (datetime.fromisoformat(wt["due"]) - now).total_seconds() / 60
            reason += f"; “{wt['title']}” is due in {_human(max(left, 0))} and needs about {self.focus.need(wt)} min"
        else:
            reason += "; nothing urgent is waiting, so I'm being patient"

        title = t["title"]
        if rung == "soft chime":
            msg = f"🔔 {elapsed} min into “{title}”." + (" Wrap up soon?" if waiting else " Still going well?")
        elif rung == "banner":
            msg = f"⏰ Timebox done: “{title}”. Keep going, take a break, or switch?"
        elif rung == "voice note":
            msg = f"🔊 Hey, you're {max(over, 0)} minutes over on {title}."
            msg += (f" {waiting[0]['title']} needs you soon." if waiting else " Want to extend on purpose?")
        else:
            msg = (f"📞 Time to switch. {waiting[0]['title']} is due in "
                   f"{_human(max((datetime.fromisoformat(waiting[0]['due']) - now).total_seconds() / 60, 0))}. "
                   f"I'll save where you are." if waiting else
                   f"📞 You've been on {title} for {elapsed} minutes, {_human(max(over, 0))} more than planned. "
                   f"Extend or stop?")

        self.ledger.record("tether.nudged", self.name, {
            "task": t["id"], "rung": rung, "elapsed": elapsed, "timebox": box,
            "waiting": waiting[0]["id"] if waiting else None, "reason": reason}, ts=now)
        return Nudge(t["id"], title, rung, elapsed, box, msg, reason,
                     waiting[0]["id"] if waiting else None)

    def overrun_stats(self, since: str) -> tuple[float | None, int]:
        """Median minutes past the timebox before you switched or stopped (a blueprint metric)."""
        overs = []
        boxes: dict[int, int] = {}
        for e in self.ledger.events(since=since):
            if e.type == "task.started":
                boxes[e.payload["task"]] = e.payload.get("timebox_min") or 0
            elif e.type == "task.extended" and e.payload["task"] in boxes:
                boxes[e.payload["task"]] += e.payload["minutes"]
            elif e.type in ("task.paused", "task.completed") and e.payload["task"] in boxes:
                box = boxes.pop(e.payload["task"])
                if box:
                    overs.append(max(0, e.payload.get("session_min", 0) - box))
        if not overs:
            return None, 0
        overs.sort()
        return float(overs[len(overs) // 2]), len(overs)
