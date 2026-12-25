"""Focus Pilot: prioritises, picks the next best task and learns your estimate multiplier."""
from __future__ import annotations

import statistics
from dataclasses import dataclass
from datetime import datetime, timedelta

from ..ledger import Ledger
from ..router.when import clock, day_only, label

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
    def estimate_multiplier(self, kind: str | None = None) -> tuple[float, int]:
        """Median of actual/planned over finished, timed tasks: for this kind of task
        when there are 3+ of them, otherwise across everything. 1.0 until 3 exist."""
        base = "SELECT est_min, actual_min FROM tasks WHERE status='done' AND actual_min > 0 AND est_min > 0"
        if kind:
            mult, n = self._median(self.ledger.query(base + " AND kind=?", kind))
            if n >= 3:
                return mult, n
        return self._median(self.ledger.query(base))

    @staticmethod
    def _median(rows) -> tuple[float, int]:
        ratios = [r["actual_min"] / r["est_min"] for r in rows]
        if len(ratios) < 3:
            return 1.0, len(ratios)
        return round(min(max(statistics.median(ratios), 0.5), 3.0), 2), len(ratios)

    def multipliers(self) -> dict[str, tuple[float, int]]:
        kinds = [r["kind"] for r in self.ledger.query(
            "SELECT DISTINCT kind FROM tasks WHERE status='done' AND actual_min > 0 AND kind IS NOT NULL")]
        out = {k: self.estimate_multiplier(k) for k in kinds}
        return {k: v for k, v in out.items() if v[1] >= 3}

    def realistic_minutes(self, est_min: int, kind: str | None = None) -> int:
        mult, _ = self.estimate_multiplier(kind)
        return max(5, round(est_min * mult))

    def need(self, task) -> int:
        """Minutes still needed for a task, after time already worked on it."""
        total = self.realistic_minutes(task["est_min"], task["kind"])
        return max(5, total - (task["worked_min"] or 0))

    # -------------------------------------------------------- prioritising
    def open_tasks(self) -> list:
        return self.ledger.query("SELECT * FROM tasks WHERE status='open' ORDER BY id")

    def score(self, task, now: datetime) -> tuple[float, str]:
        score = PRIORITY_WEIGHT.get(task["priority"], 10)
        need = self.need(task)
        bits: list[str] = []
        if task["due"]:
            due = datetime.fromisoformat(task["due"])
            left = (due - now).total_seconds() / 60
            if left < 0 and task["fixed"]:
                bits.append("on now")
            elif left < 0:
                score += 60
                since = due.strftime("%a") if day_only(due) else f"{due.strftime('%a')} {clock(due)}"
                bits.append(f"overdue since {since}")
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
                near = due.date() == now.date() and not day_only(due)
                bits.append(("" if task["fixed"] else "due ") + (f"in {_human(left)}" if near else label(due, now)))
        bits.append(f"about {_human(need)}")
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
        """What to work on now. An appointment isn't: it starts by itself."""
        fixed = {t["id"] for t in self.open_tasks() if t["fixed"]}
        return next((s for s in self.ranked(now) if s.task_id not in fixed), None)

    def close_past(self, now: datetime) -> None:
        """An appointment whose time is over is behind you, whether or not anyone ticked it off."""
        for t in self.ledger.query("SELECT id, due, est_min FROM tasks WHERE status='open' AND fixed=1 AND started IS NULL "
                                   "AND due<?", now.isoformat(timespec="seconds")):
            if datetime.fromisoformat(t["due"]) + timedelta(minutes=t["est_min"]) <= now:
                self.ledger.record("task.completed", self.name, {"task": t["id"], "reason": "its time is over"}, ts=now)

    # ------------------------------------------------------- task actions
    def active(self):
        """The task whose timebox is running, if any."""
        return self.ledger.one("SELECT * FROM tasks WHERE status='open' AND started IS NOT NULL "
                               "ORDER BY started DESC LIMIT 1")

    def session_minutes(self, task, now: datetime) -> int:
        if not task or not task["started"]:
            return 0
        return max(0, round((now - datetime.fromisoformat(task["started"])).total_seconds() / 60))

    def start(self, task_id: int, now: datetime, timebox_min: int | None = None, *,
              actor: str = "user", cause: int | None = None) -> int:
        """Start (or resume) a task's timebox. Any other running task is paused first."""
        t = self.ledger.one("SELECT * FROM tasks WHERE id=? AND status='open'", task_id)
        if t is None:
            raise ValueError(f"no open task #{task_id}")
        cur = self.active()
        if cur and cur["id"] != task_id:
            self.pause(cur["id"], now, actor=actor, cause=cause)
        elif cur:
            return 0  # already running
        box = timebox_min or self.need(t)
        return self.ledger.record("task.started", actor, {"task": task_id, "timebox_min": box}, ts=now, cause=cause)

    def pause(self, task_id: int, now: datetime, breadcrumb: str | None = None, *,
              actor: str = "user", cause: int | None = None) -> int:
        t = self.ledger.one("SELECT * FROM tasks WHERE id=?", task_id)
        eid = self.ledger.record("task.paused", actor, {
            "task": task_id, "session_min": self.session_minutes(t, now)}, ts=now, cause=cause)
        if breadcrumb:
            self.breadcrumb(task_id, breadcrumb, now, actor=actor, cause=cause)
        return eid

    def extend(self, task_id: int, minutes: int, now: datetime, *,
               actor: str = "user", cause: int | None = None) -> int:
        return self.ledger.record("task.extended", actor, {"task": task_id, "minutes": minutes},
                                  ts=now, cause=cause)

    def complete(self, task_id: int, now: datetime, *, actor: str = "user", cause: int | None = None) -> int:
        t = self.ledger.one("SELECT * FROM tasks WHERE id=?", task_id)
        session = self.session_minutes(t, now)
        worked = (t["worked_min"] or 0) + session if t else 0
        return self.ledger.record("task.completed", actor, {
            "task": task_id, "session_min": session, "actual_min": worked or None}, ts=now, cause=cause)

    def snooze(self, task_id: int, minutes: int, now: datetime, *,
               actor: str = "user", cause: int | None = None) -> int:
        return self.ledger.record("task.snoozed", actor, {"task": task_id, "minutes": minutes},
                                  ts=now, cause=cause)

    def drop(self, task_id: int, now: datetime, *, actor: str = "user", cause: int | None = None) -> int:
        return self.ledger.record("task.dropped", actor, {"task": task_id}, ts=now, cause=cause)

    def closed(self, task_id: int | None = None) -> dict | None:
        """The task that was marked done or dropped: this one, or the last."""
        if task_id is None:
            row = self.ledger.one("SELECT json_extract(payload, '$.task') AS id FROM events "
                                  "WHERE type IN ('task.completed','task.dropped') ORDER BY id DESC LIMIT 1")
            task_id = row["id"] if row else 0
        row = self.ledger.one("SELECT * FROM tasks WHERE id=?", task_id)
        return dict(row) if row else None

    def closed_since(self, since: datetime) -> list[dict]:
        return [dict(r) for r in self.ledger.query(
            "SELECT * FROM tasks WHERE status IN ('done','dropped') AND finished>=? ORDER BY finished DESC",
            since.isoformat(timespec="seconds"))]

    def reopen(self, task_id: int, now: datetime, *, actor: str = "user", cause: int | None = None) -> int:
        return self.ledger.record("task.reopened", actor, {"task": task_id}, ts=now, cause=cause)

    def breadcrumb(self, task_id: int, text: str, now: datetime, *,
                   actor: str = "user", cause: int | None = None) -> int:
        return self.ledger.record("task.breadcrumb", actor, {"task": task_id, "text": text},
                                  ts=now, cause=cause)

    def reschedule(self, task_id: int, due: datetime | None, now: datetime, reason: str = "", *,
                   actor: str = "focus", cause: int | None = None) -> int:
        return self.ledger.record("task.rescheduled", actor, {
            "task": task_id, "due": due.isoformat(timespec="seconds") if due else None,
            "reason": reason}, ts=now, cause=cause)


def _human(minutes: float) -> str:
    m = int(minutes)
    if m < 60:
        return f"{m} min"
    h, m = divmod(m, 60)
    if h < 24:
        return f"{h} h {m} min" if m else f"{h} h"
    d, h = divmod(h, 24)
    return f"{d} d {h} h" if h else f"{d} d"
