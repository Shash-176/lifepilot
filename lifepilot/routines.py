"""Routines: things LifePilot does on a schedule, without being asked each time.

A routine has a schedule and an action:

* ``remind``         send you a message ("⏰ stretch")
* ``call``           ring your phone; the call opens with the routine's words
* ``check_in``       the assistant runs the routine's words as an instruction, with its tools, and
                     messages you the result ("look at my week and tell me what's at risk")
* ``morning_brief``  today's plan, deadlines, follow-ups and yesterday's spending
* ``weekly_review``  the week: done, slipped, money by category, an old idea worth another look
* ``wrap_up``        an end-of-day call, only when something due today is still open, to agree
                     what moves to tomorrow

Schedules: a time on some days ("weekdays at 9am"), every N minutes inside a window ("every 2
hours, 10am to 8pm"), or once ("tomorrow 5pm", from `remind_me`).

Everything is an event: ``routine.created``, ``routine.changed``, ``routine.deleted`` and
``routine.fired``. Each event carries the next run time, so the `routines` view rebuilds exactly.
A run missed by more than two hours (the laptop was off) is skipped, not sent late.

Four routines exist from the start and can be changed or deleted like any other: a morning
brief, an afternoon check-in, a Sunday weekly review and an evening wrap-up call.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from typing import TYPE_CHECKING, Any

from .agents.money import rupees
from .router.when import label

if TYPE_CHECKING:  # pragma: no cover
    from .core import LifePilot

ACTIONS = ("remind", "call", "check_in", "morning_brief", "weekly_review", "wrap_up")
DAY_NAMES = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
GRACE = timedelta(hours=2)
MIN_EVERY = 15

RUNGS = {"remind": "banner", "call": "call-style ring", "check_in": "banner",
         "morning_brief": "chime", "weekly_review": "silent note", "wrap_up": "call-style ring"}

BUILTINS = (
    ("morning", "Morning brief", "morning_brief", "", "morning_time", "daily"),
    ("checkin", "Afternoon check-in", "check_in",
     "Look at how today is going against the plan and the deadlines. If something needs a decision "
     "(a task at risk, the day over-full, a follow-up due), ask them one short question about it. "
     "If all is on track, answer NOTHING.", "checkin_time", "daily"),
    ("weekly", "Weekly review", "weekly_review", "", "weekly_time", "sun"),
    ("wrapup", "Evening wrap-up call", "wrap_up", "", "wrapup_time", "daily"),
)


class ScheduleError(ValueError):
    """A schedule LifePilot can't understand. The message is safe to show."""


# ------------------------------------------------------------------ parsing
def parse_clock(value: str) -> time:
    """"7", "7am", "7:30 pm", "07:30", "19:00", "noon"."""
    v = value.strip().lower().replace(".", "")
    if v in ("noon", "midday"):
        return time(12, 0)
    if v == "midnight":
        return time(0, 0)
    m = re.fullmatch(r"(\d{1,2})(?::(\d{2}))?\s*(am|pm)?", v)
    if not m:
        raise ScheduleError(f"I couldn't read the time “{value}”; say something like 9am or 18:30")
    h, mins, ampm = int(m.group(1)), int(m.group(2) or 0), m.group(3)
    if ampm == "pm" and h < 12:
        h += 12
    if ampm == "am" and h == 12:
        h = 0
    if h > 23 or mins > 59:
        raise ScheduleError(f"“{value}” isn't a time of day")
    return time(h, mins)


def parse_days(value: str | None) -> list[int]:
    """"daily", "weekdays", "weekends", "mon,wed,fri", "monday and thursday", "sunday"."""
    if not value:
        return list(range(7))
    v = value.strip().lower()
    if v in ("daily", "every day", "everyday", "all", "each day"):
        return list(range(7))
    if v in ("weekdays", "weekday", "mon-fri", "monday to friday", "working days"):
        return [0, 1, 2, 3, 4]
    if v in ("weekends", "weekend", "sat,sun"):
        return [5, 6]
    out = sorted({DAY_NAMES.index(w[:3]) for w in re.findall(r"[a-z]+", v) if w[:3] in DAY_NAMES})
    if not out:
        raise ScheduleError(f"I couldn't tell which days “{value}” means")
    return out


def parse_window(value: str | None) -> tuple[time | None, time | None]:
    if not value:
        return None, None
    parts = re.split(r"\s*(?:-|–|to|until|till)\s*", value.strip().lower())
    if len(parts) != 2:
        raise ScheduleError(f"say the window like 10am-8pm, not “{value}”")
    return parse_clock(parts[0]), parse_clock(parts[1])


def _clock(t: time) -> str:
    return t.strftime("%I:%M %p").lstrip("0").lower().replace(":00 ", " ")


@dataclass
class Schedule:
    at: time | None = None
    days: list[int] = field(default_factory=lambda: list(range(7)))
    every_min: int | None = None
    start: time | None = None
    end: time | None = None
    once: date | None = None

    def __post_init__(self) -> None:
        if self.once is None and self.at is None and self.every_min is None:
            raise ScheduleError("say when: a time like 9am, or every so many minutes")
        if self.every_min is not None and self.every_min < MIN_EVERY:
            raise ScheduleError(f"every {MIN_EVERY} minutes is the most often a routine can run")

    # stored as plain strings in events
    def as_dict(self) -> dict[str, Any]:
        return {"at": self.at.strftime("%H:%M") if self.at else None,
                "days": ",".join(map(str, self.days)), "every_min": self.every_min,
                "start": self.start.strftime("%H:%M") if self.start else None,
                "end": self.end.strftime("%H:%M") if self.end else None,
                "once": self.once.isoformat() if self.once else None}

    @classmethod
    def from_row(cls, r: Any) -> "Schedule":
        def t(v):
            return time.fromisoformat(v) if v else None
        return cls(at=t(r["at"]), days=[int(d) for d in (r["days"] or "").split(",") if d != ""] or list(range(7)),
                   every_min=r["every_min"], start=t(r["win_start"]), end=t(r["win_end"]),
                   once=date.fromisoformat(r["once"]) if r["once"] else None)

    def next_after(self, now: datetime) -> datetime | None:
        tz = now.tzinfo
        if self.once is not None:
            when = datetime.combine(self.once, self.at or time(9, 0), tz)
            return when if when > now else None
        for offset in range(0, 9):
            d = now.date() + timedelta(days=offset)
            if d.weekday() not in self.days:
                continue
            if self.at is not None:
                when = datetime.combine(d, self.at, tz)
                if when > now:
                    return when
                continue
            first = datetime.combine(d, self.start or time(0, 0), tz)
            last = datetime.combine(d, self.end or time(23, 59), tz)
            if now < first:
                return first
            step = timedelta(minutes=self.every_min or MIN_EVERY)
            k = math.floor((now - first) / step) + 1
            when = first + k * step
            if when <= last:
                return when
        return None

    def describe(self) -> str:
        if self.once is not None:
            return f"once, {self.once.strftime('%a %d %b')} at {_clock(self.at or time(9, 0))}"
        if self.days == list(range(7)):
            days = "every day"
        elif self.days == [0, 1, 2, 3, 4]:
            days = "weekdays"
        elif self.days == [5, 6]:
            days = "weekends"
        else:
            days = ", ".join(DAY_NAMES[d].capitalize() for d in self.days)
        if self.at is not None:
            return f"{days} at {_clock(self.at)}"
        every = self.every_min or MIN_EVERY
        span = f"{every // 60} hours" if every % 60 == 0 and every > 60 else (
            "hour" if every == 60 else f"{every} minutes")
        window = f", {_clock(self.start or time(0, 0))} to {_clock(self.end or time(23, 59))}" \
            if self.start or self.end else ""
        return f"every {span}{window}, {days}"


def schedule_from(args: dict[str, Any], now: datetime, parse_when) -> Schedule:
    """Build a schedule from command arguments: at, days, every_minutes, between, on."""
    start, end = parse_window(args.get("between"))
    if args.get("on"):
        when = parse_when(args["on"] if not args.get("at") else f"{args['on']} {args['at']}", now)
        return Schedule(at=when.time().replace(second=0, microsecond=0), once=when.date())
    return Schedule(at=parse_clock(args["at"]) if args.get("at") else None, days=parse_days(args.get("days")),
                    every_min=args.get("every_minutes"), start=start, end=end)


# ------------------------------------------------------------------ the manager
class Routines:
    def __init__(self, lp: "LifePilot"):
        self.lp = lp

    def get(self, rid: int):
        return self.lp.ledger.one("SELECT * FROM routines WHERE id=? AND deleted=0", rid)

    def all(self) -> list:
        return self.lp.ledger.query("SELECT * FROM routines WHERE deleted=0 ORDER BY id")

    def create(self, name: str, action: str, schedule: Schedule, *, text: str = "", builtin: str | None = None,
               actor: str = "user", now: datetime | None = None, cause: int | None = None) -> int:
        if action not in ACTIONS:
            raise ScheduleError(f"a routine can {', '.join(ACTIONS)}")
        now = now or self.lp.now()
        nxt = schedule.next_after(now)
        if nxt is None:
            raise ScheduleError("that time has already passed")
        return self.lp.ledger.record("routine.created", actor, {
            "name": name, "action": action, "text": text, "builtin": builtin, **schedule.as_dict(),
            "next_run": nxt.isoformat(timespec="seconds")}, ts=now, cause=cause)

    def change(self, rid: int, *, schedule: Schedule | None = None, actor: str = "user",
               now: datetime | None = None, cause: int | None = None, **fields: Any) -> int:
        row = self.get(rid)
        if row is None:
            raise ScheduleError(f"there's no routine #{rid}")
        now = now or self.lp.now()
        sched = schedule or Schedule.from_row(row)
        enabled = fields.get("enabled", bool(row["enabled"]))
        payload: dict[str, Any] = {"routine": rid, **{k: v for k, v in fields.items() if v is not None}}
        if schedule:
            payload.update(schedule.as_dict())
        nxt = sched.next_after(now) if enabled else None
        payload["next_run"] = nxt.isoformat(timespec="seconds") if nxt else None
        return self.lp.ledger.record("routine.changed", actor, payload, ts=now, cause=cause)

    def delete(self, rid: int, *, actor: str = "user", now: datetime | None = None, cause: int | None = None) -> int:
        if self.get(rid) is None:
            raise ScheduleError(f"there's no routine #{rid}")
        return self.lp.ledger.record("routine.deleted", actor, {"routine": rid}, ts=now or self.lp.now(), cause=cause)

    def ensure_builtins(self, now: datetime | None = None) -> list[int]:
        """Create the starting routines once. A deleted one stays deleted."""
        now = now or self.lp.now()
        made = []
        for key, name, action, text, setting, days in BUILTINS:
            if self.lp.ledger.one("SELECT 1 FROM events WHERE type='routine.created' "
                                  "AND json_extract(payload,'$.builtin')=?", key):
                continue
            at = getattr(self.lp.s, setting)
            made.append(self.create(name, action, Schedule(at=at, days=parse_days(days)), text=text, builtin=key,
                                    actor="system", now=now))
        return made

    def due(self, now: datetime) -> list:
        """Routines to run now. Each is marked fired (with its next run) before it's returned."""
        out = []
        rows = self.lp.ledger.query("SELECT * FROM routines WHERE deleted=0 AND enabled=1 AND next_run IS NOT NULL "
                                    "AND next_run<=? ORDER BY next_run", now.isoformat(timespec="seconds"))
        for r in rows:
            nxt = Schedule.from_row(r).next_after(now)
            missed = now - datetime.fromisoformat(r["next_run"]) > GRACE
            self.lp.ledger.record("routine.fired", "chief", {
                "routine": r["id"], "missed": missed, "next_run": nxt.isoformat(timespec="seconds") if nxt else None},
                ts=now, cause=r["id"])
            if not missed:
                out.append(r)
        return out

    def describe(self, r: Any) -> str:
        sched = Schedule.from_row(r).describe()
        what = {"remind": f"remind you: {r['text']}", "call": f"call you: {r['text'] or r['name']}",
                "check_in": f"check in: {r['text']}", "morning_brief": "send the morning brief",
                "weekly_review": "send the weekly review",
                "wrap_up": "call you if something due today is still open"}[r["action"]]
        state = "" if r["enabled"] else " (paused)"
        return f"#{r['id']} {r['name']}, {sched}: {what}{state}"


# ------------------------------------------------------------------ the briefs
def _when(iso: str, now: datetime) -> str:
    """"5:00 pm", "tomorrow 9:00 am"; nothing for something due some time today."""
    return re.sub(r"^today ?", "", label(datetime.fromisoformat(iso), now))


def morning_brief(lp: "LifePilot", now: datetime) -> str:
    name = f", {lp.s.user_name}" if lp.s.user_name else ""
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    end = start + timedelta(days=1)
    weather = lp.weather.line(now)
    lines = [f"☀️ Good morning{name}. {now.strftime('%A %d %B')}." + (f"\n{weather}" if weather else "")]
    due = lp.ledger.query("SELECT * FROM tasks WHERE status='open' AND due IS NOT NULL AND due<? ORDER BY due",
                          end.isoformat(timespec="seconds"))
    overdue = [t for t in due if t["due"] < now.isoformat(timespec="seconds") and not t["fixed"]]
    today = [t for t in due if t not in overdue]
    for name, rows in (("On today", [t for t in today if t["fixed"]]), ("Due today", [t for t in today if not t["fixed"]])):
        if rows:
            lines.append(f"\n{name} ({len(rows)}):")
            lines += ["  • " + " · ".join(filter(None, (t["title"], _when(t["due"], now)))) for t in rows[:5]]
    if overdue:
        lines.append(f"\nOverdue ({len(overdue)}): " + ", ".join(t["title"] for t in overdue[:4])
                     + ". Move or drop?")
    plan = lp.planner.plan(now)
    if plan.over_by:
        lines.append(f"\nToday is about {plan.over_by} min over the time you have. I'd move: "
                     + (", ".join(s.title for s in plan.proposal) or "nothing (all high priority)") + ".")
    nb = lp.focus.next_best(now)
    if nb:
        lines.append(f"\n👉 Start with: {nb.title} ({nb.reason}).")
    fups = lp.ledger.query("SELECT * FROM followups WHERE status='pending' AND due<? ORDER BY due",
                           end.isoformat(timespec="seconds"))
    if fups:
        lines.append("\nI'll check in on: " + "; ".join(f"{f['about']} at {_when(f['due'], now)}" for f in fups[:3]))
    for hook in getattr(lp, "brief_hooks", []):     # e.g. calendar events, from step 5
        lines += hook(now)
    y0 = start - timedelta(days=1)
    spent = lp.money.summary(y0, start)
    if spent["count"]:
        n = spent["count"]
        lines.append(f"\n💸 Yesterday: {rupees(spent['total_paise'])} in {n} payment{'s' if n > 1 else ''}.")
    if len(lines) == 1:
        lines.append("Nothing is due today. Tell me what matters and I'll plan around it.")
    return "\n".join(lines)


def wrap_up_agenda(lp: "LifePilot", now: datetime) -> str | None:
    """What the evening call is about, or None when nothing due today is still open. What slipped on another day is
    no reason to ring, so it only comes along."""
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    until = lambda end: lp.ledger.query(  # noqa: E731
        "SELECT title FROM tasks WHERE status='open' AND fixed=0 AND due IS NOT NULL AND due<? ORDER BY due",
        end.isoformat(timespec="seconds"))
    older, open_ = until(today), until(today + timedelta(days=1))
    open_ = open_[len(older):]
    if not open_:
        return None
    names = ", ".join(f"“{t['title']}”" for t in open_[:3]) + (f" and {len(open_) - 3} more" if len(open_) > 3 else "")
    before = "" if not older else (f" “{older[0]['title']}” is still open from before." if len(older) == 1 else
                                   f" {len(older)} older things are still open too.")
    return (f"End of day: {len(open_)} thing{'s' if len(open_) > 1 else ''} due today still open ({names}).{before} "
            "Let's agree what moves to tomorrow and what you'll still do tonight.")


def weekly_review(lp: "LifePilot", now: datetime) -> str:
    week0 = (now - timedelta(days=7)).isoformat(timespec="seconds")
    prev0 = (now - timedelta(days=14)).isoformat(timespec="seconds")
    lines = [f"🗓 Your week, to {now.strftime('%a %d %b')}"]
    done = lp.ledger.query("SELECT title FROM tasks WHERE status='done' AND finished>=? ORDER BY finished", week0)
    lines.append(f"\n✅ Done: {len(done)}" + (": " + ", ".join(t["title"] for t in done[:6]) if done else ""))
    slipped = lp.ledger.query("SELECT title FROM tasks WHERE status='open' AND fixed=0 AND due IS NOT NULL AND due<?",
                              now.isoformat(timespec="seconds"))
    if slipped:
        lines.append(f"⚠️ Slipped: {len(slipped)}: " + ", ".join(t["title"] for t in slipped[:5]))
    snoozy = lp.ledger.query("SELECT title, snoozes FROM tasks WHERE status='open' AND snoozes>=3 "
                             "ORDER BY snoozes DESC LIMIT 3")
    if snoozy:
        lines.append("😴 Snoozed a lot: " + ", ".join(f"{t['title']} ({t['snoozes']}×)" for t in snoozy)
                     + ". Worth breaking down or dropping?")
    this = lp.money.summary(datetime.fromisoformat(week0), now)
    last = lp.money.summary(datetime.fromisoformat(prev0), datetime.fromisoformat(week0))
    if this["count"]:
        trend = ""
        if last["total_paise"]:
            pct = round((this["total_paise"] - last["total_paise"]) * 100 / last["total_paise"])
            trend = f" ({'+' if pct >= 0 else ''}{pct}% vs the week before)"
        lines.append(f"\n💸 Spent {rupees(this['total_paise'])}{trend}")
        lines += [f"  • {cat}: {rupees(amt)}" for cat, amt in list(this["by_category"].items())[:5]]
        worth = lp.finance.insights(now)[:3]
        if worth:
            lines.append("Worth knowing:")
            lines += [f"  • {w}" for w in worth]
    ideas = lp.ledger.query("SELECT verbatim FROM ideas WHERE created>=?", week0)
    if ideas:
        lines.append(f"\n💡 Ideas caught: {len(ideas)}")
    old = lp.ledger.one("SELECT verbatim, created FROM ideas WHERE created<? ORDER BY heat DESC, RANDOM() LIMIT 1",
                        week0)
    if old:
        when = datetime.fromisoformat(old["created"]).strftime("%d %b")
        lines.append(f"🔁 An idea from {when} worth another look: “{old['verbatim'][:200]}”")
    worked = lp.ledger.one("SELECT COALESCE(SUM(json_extract(payload,'$.session_min')),0) AS m FROM events "
                           "WHERE type IN ('task.paused','task.completed') AND ts>=?", week0)["m"]
    if worked:
        lines.append(f"\n⏱ Focused time logged: {worked // 60} h {worked % 60} min")
    lines.append("\nWhat's the one thing that would make next week a good one?")
    return "\n".join(lines)
