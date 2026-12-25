"""Day planner: fits today's work into the time you actually have, around your appointments, and negotiates overflow.

When a new task won't fit today it doesn't quietly pile it on. It proposes what to
move, and you choose.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta

from ..config import Settings
from .focus import FocusPilot


@dataclass
class Slot:
    task_id: int
    title: str
    start: datetime
    minutes: int
    must: bool            # due today
    fits: bool            # fits before the end of your day


@dataclass
class DayPlan:
    slots: list[Slot]
    free_min: int         # minutes between now and the end of your day, less calendar events
    must_min: int         # minutes needed for things due today
    proposal: list[Slot] = field(default_factory=list)  # what to move to tomorrow

    @property
    def over_by(self) -> int:
        return max(0, self.must_min - self.free_min)


class Planner:
    name = "planner"

    def __init__(self, focus: FocusPilot, settings: Settings):
        self.focus, self.s = focus, settings
        self.busy = None   # (start, end) -> minutes already booked on your calendar; set when Google is connected

    def day_end(self, now: datetime) -> datetime:
        end = now.replace(hour=self.s.day_end.hour, minute=self.s.day_end.minute, second=0, microsecond=0)
        return end

    def plan(self, now: datetime) -> DayPlan:
        end = self.day_end(now)
        booked = 0
        if self.busy is not None and end > now:
            try:
                booked = int(self.busy(now, end))
            except Exception:  # noqa: BLE001 - a calendar hiccup mustn't break planning
                booked = 0
        end -= timedelta(minutes=booked)
        tomorrow = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
        ranked = self.focus.ranked(now)
        tasks = {t["id"]: t for t in self.focus.open_tasks()}
        active = self.focus.active()
        if active:  # whatever is running goes first
            ranked.sort(key=lambda s: s.task_id != active["id"])

        # Appointments stand where they are, and the work goes around them.
        fixed = []
        for s in ranked:
            t = tasks[s.task_id]
            if t["fixed"] and datetime.fromisoformat(t["due"]) < tomorrow:
                fixed.append(Slot(t["id"], t["title"], datetime.fromisoformat(t["due"]), t["est_min"], True, True))
        fixed.sort(key=lambda s: s.start)
        spans = [(s.start, s.start + timedelta(minutes=s.minutes)) for s in fixed]
        taken = sum(max(0.0, (min(b, end) - max(a, now)).total_seconds() / 60) for a, b in spans)
        free = max(0, int((end - now).total_seconds() // 60 - taken))

        slots, cursor, must_min = list(fixed), now, 0
        for s in ranked:
            t = tasks[s.task_id]
            if t["fixed"]:
                continue
            need = self.focus.need(t)
            if active and t["id"] == active["id"]:
                need = max(5, (t["timebox_min"] or need) - self.focus.session_minutes(t, now))
            must = bool(t["due"]) and datetime.fromisoformat(t["due"]) < tomorrow
            if must:
                must_min += need
            start = cursor
            for a, b in spans:
                if start < b and start + timedelta(minutes=need) > a:
                    start = b
            fits = start + timedelta(minutes=need) <= end
            slots.append(Slot(t["id"], t["title"], start, need, must, fits))
            if fits:
                cursor = start + timedelta(minutes=need)
        slots.sort(key=lambda s: (not s.fits, s.start))

        plan = DayPlan(slots, free, must_min)
        if plan.over_by:
            plan.proposal = self._propose(plan, tasks)
        return plan

    def _propose(self, plan: DayPlan, tasks: dict) -> list[Slot]:
        """Cheapest set of non-high-priority, due-today tasks to move so today fits."""
        movable = [s for s in plan.slots if s.must and tasks[s.task_id]["priority"] != "high"
                   and not tasks[s.task_id]["started"] and not tasks[s.task_id]["fixed"]]
        order = {"low": 0, "medium": 1}
        movable.sort(key=lambda s: (order.get(tasks[s.task_id]["priority"], 2), -s.minutes))
        out, freed = [], 0
        for s in movable:
            if freed >= plan.over_by:
                break
            out.append(s)
            freed += s.minutes
        return out

    def move_to_tomorrow(self, task_id: int, now: datetime, *, actor: str = "focus",
                         cause: int | None = None) -> datetime:
        t = self.focus.ledger.one("SELECT * FROM tasks WHERE id=?", task_id)
        old = datetime.fromisoformat(t["due"]) if t and t["due"] else now
        new = old + timedelta(days=1)
        if new.date() <= now.date():
            new = (now + timedelta(days=1)).replace(hour=old.hour, minute=old.minute)
        self.focus.reschedule(task_id, new, now, reason="today was full; you chose to move it",
                              actor=actor, cause=cause)
        return new
