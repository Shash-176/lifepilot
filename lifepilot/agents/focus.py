"""Focus Pilot: prioritises, picks the next best task and learns your estimate multiplier."""
from __future__ import annotations

import statistics
from dataclasses import dataclass
from datetime import datetime

from ..ledger import Ledger

PRIORITY_WEIGHT = {"high": 30, "medium": 15, "low": 5}


@dataclass
class Suggestion:
    task_id: int
    title: str
    reason: str
    score: float


class FocusPilot:
    name = "focus"

    def __init__(self, ledger: Ledger):
        self.ledger = ledger

    # ---------------------------------------------------------- learning
    def estimate_multiplier(self) -> tuple[float, int]:
        """Median of actual/planned across finished tasks that were timed.
        Returns (multiplier, how many tasks it's based on). 1.0 until we have 3."""
        rows = self.ledger.query(
            "SELECT est_min, actual_min FROM tasks WHERE status='done' AND actual_min > 0 AND est_min > 0")
        ratios = [r["actual_min"] / r["est_min"] for r in rows]
        if len(ratios) < 3:
            return 1.0, len(ratios)
        return round(min(max(statistics.median(ratios), 0.5), 3.0), 2), len(ratios)

    def realistic_minutes(self, est_min: int) -> int:
        mult, _ = self.estimate_multiplier()
        return max(5, round(est_min * mult))

    # -------------------------------------------------------- prioritising
    def open_tasks(self) -> list:
        return self.ledger.query("SELECT * FROM tasks WHERE status='open' ORDER BY id")

    def score(self, task, now: datetime) -> tuple[float, str]:
        score = PRIORITY_WEIGHT.get(task["priority"], 10)
        need = self.realistic_minutes(task["est_min"])
        bits: list[str] = []
        if task["due"]:
            due = datetime.fromisoformat(task["due"])
            left = (due - now).total_seconds() / 60
            if left < 0:
                score += 60
                bits.append(f"overdue since {due.strftime('%a %I:%M %p').replace(' 0', ' ')}")
            else:
                slack = left - need
                if slack < 60:
                    score += 50
                elif slack < 180:
                    score += 35
                elif left < 24 * 60:
                    score += 20
                elif left < 72 * 60:
                    score += 8
                bits.append(f"due in {_human(left)}")
        bits.append(f"about {need} min")
        if task["snoozes"]:
            bits.append(f"snoozed {task['snoozes']}×")
            score += 3 * task["snoozes"]
        # quick wins get a small nudge so they don't rot
        if need <= 15:
            score += 4
        return score, ", ".join(bits)

    def ranked(self, now: datetime) -> list[Suggestion]:
        out = []
        for t in self.open_tasks():
            s, why = self.score(t, now)
            out.append(Suggestion(t["id"], t["title"], why, s))
        return sorted(out, key=lambda s: -s.score)

    def next_best(self, now: datetime) -> Suggestion | None:
        ranked = self.ranked(now)
        return ranked[0] if ranked else None

    # ------------------------------------------------------- task actions
    def start(self, task_id: int, now: datetime) -> int:
        return self.ledger.record("task.started", "user", {"task": task_id}, ts=now)

    def complete(self, task_id: int, now: datetime) -> int:
        t = self.ledger.one("SELECT * FROM tasks WHERE id=?", task_id)
        actual = None
        if t and t["started"]:
            actual = max(1, round((now - datetime.fromisoformat(t["started"])).total_seconds() / 60))
        return self.ledger.record("task.completed", "user", {"task": task_id, "actual_min": actual}, ts=now)

    def snooze(self, task_id: int, minutes: int, now: datetime) -> int:
        return self.ledger.record("task.snoozed", "user", {"task": task_id, "minutes": minutes}, ts=now)

    def drop(self, task_id: int, now: datetime) -> int:
        return self.ledger.record("task.dropped", "user", {"task": task_id}, ts=now)

    def breadcrumb(self, task_id: int, text: str, now: datetime) -> int:
        return self.ledger.record("task.breadcrumb", "user", {"task": task_id, "text": text}, ts=now)


def _human(minutes: float) -> str:
    m = int(minutes)
    if m < 60:
        return f"{m} min"
    h, m = divmod(m, 60)
    if h < 24:
        return f"{h} h {m} min" if m else f"{h} h"
    d, h = divmod(h, 24)
    return f"{d} d {h} h" if h else f"{d} d"
