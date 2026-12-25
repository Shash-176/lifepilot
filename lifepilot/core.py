"""LifePilot: the one front door. Capture -> Route -> Remember -> Act -> Learn."""
from __future__ import annotations

import functools
import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from .agents.chief import ChiefOfStaff, Coach, Decision
from .agents.distraction import DistractionWatch
from .agents.focus import FocusPilot, Suggestion
from .agents.money import MoneyAgent, rupees
from .agents.muse import IdeaMuse
from .agents.planner import Planner
from .agents.tether import Nudge, Tether
from .chat import Conversation
from .checkup import Checkup
from .commands import Commands
from .config import Settings
from .connections import Connections
from .finance import Finance
from .ledger import Ledger
from .google_api import Google, brief_lines as google_brief_lines
from .jobs import Jobs
from .memory import Memory
from .phone import Phones
from .quiet import Quiet
from .routines import Routines
from .router import Item, route
from .router.when import label
from .search import Search
from .voice.models import VoiceModels
from .weather import Weather


@dataclass
class Captured:
    item: Item
    id: int
    is_new: bool = True
    related: list = field(default_factory=list)  # related ideas


@dataclass
class CaptureResult:
    captured: list[Captured]
    backend: str
    next_best: Suggestion | None


class LifePilot:
    def __init__(self, settings: Settings | None = None, ledger: Ledger | None = None):
        self.s = settings or Settings()
        self.ledger = ledger or Ledger(self.s.db_path)
        told = self.ledger.one("SELECT payload FROM events WHERE type='practice.set' ORDER BY id DESC LIMIT 1")
        if told:                                 # what you've said counts, and not the .env file any more
            self.s.shadow_mode = json.loads(told["payload"])["on"]
        self.focus = FocusPilot(self.ledger)
        self.money = MoneyAgent(self.ledger)
        self.finance = Finance(self)
        self.muse = IdeaMuse(self.ledger)
        self.aw = None
        if self.s.use_activitywatch:
            from .senses.activitywatch import ActivityWatch
            self.aw = ActivityWatch(self.s.activitywatch_url)
        self.chief = ChiefOfStaff(self.ledger, self.focus, self.s,
                                  activity=self.aw.current if self.aw else None)
        self.tether = Tether(self.ledger, self.focus, self.s)
        self.planner = Planner(self.focus, self.s)
        self.coach = Coach(self.ledger)
        self.phones = Phones()                   # what the device you're talking through can do
        self.commands = Commands(self)
        self.conversation = Conversation(self)   # the model loads on first use
        self.routines = Routines(self)
        self.quiet = Quiet(self)                 # "don't disturb me until five"
        self.memory = Memory(self)
        self.weather = Weather(self)             # once it knows where you live
        self.jobs = Jobs(self)
        self.connections = Connections(self)     # apps and other agents, once you connect them
        self.search = Search(self)               # the web
        self.voice_models = VoiceModels(self.s.voice_model)
        self.checkup = Checkup(self)             # "is everything working?"
        self.distraction = DistractionWatch(self)
        self._browser = None
        self.google = Google(self.s)               # Calendar and Gmail, once you connect them
        self.planner.busy = lambda a, b: self.google.busy_minutes(a, b) if self.google.connected else 0
        self.brief_hooks: list = [lambda now: google_brief_lines(self.google, now), self.finance.brief_lines]

    @property
    def browser(self):
        """LifePilot's own browser (browser.py), started on first use."""
        if self._browser is None:
            from .browser import Browser
            self._browser = Browser(self.s)
        return self._browser

    @functools.cached_property
    def address(self) -> str:
        """Where your phone and browser reach this server, for links in messages."""
        from .pair import server_address
        return server_address(self.s)

    def close(self) -> None:
        """Stop what runs on its own threads: open apps, and programs working for you."""
        self.connections.close()

    def now(self) -> datetime:
        return datetime.now(self.s.timezone).replace(microsecond=0)

    # ------------------------------------------------------------ capture
    def capture(self, text: str, *, source: str = "text", now: datetime | None = None,
                cause: int | None = None) -> CaptureResult:
        now = now or self.now()
        cid = self.ledger.record("capture.received", "user", {"text": text, "source": source}, ts=now, cause=cause)
        items, backend = route(
            text, now, backend=self.s.router, memory=self.ledger.merchant_category,
            claude_model=self.s.claude_model, ollama_url=self.s.ollama_url, ollama_model=self.s.ollama_model)
        self.ledger.record("capture.routed", "router", {"backend": backend, "items": len(items)}, ts=now, cause=cid)

        out: list[Captured] = []
        for it in items:
            if it.kind == "task":
                eid = self.ledger.record("task.created", "focus", {
                    "title": it.title or it.text, "priority": it.priority or "medium",
                    "due": it.due.isoformat(timespec="seconds") if it.due else None,
                    "due_label": it.due_label, "est_min": it.est_min or 30, "kind": it.task_kind, "fixed": it.fixed,
                    "reason": it.why(), "raw": it.text}, ts=now, cause=cid)
                out.append(Captured(it, eid))
            elif it.kind == "money":
                eid, new = self.money.log(it, now, source="capture", cause=cid)
                out.append(Captured(it, eid, is_new=new))
            elif it.kind == "idea":
                related = self.muse.related(it.text)
                eid = self.muse.capture(it.text, now, source=source, cause=cid)
                out.append(Captured(it, eid, related=related))
            else:
                eid = self.ledger.record("note.captured", "user", {"text": it.text}, ts=now, cause=cid)
                out.append(Captured(it, eid))
        return CaptureResult(out, backend, self.focus.next_best(now))

    # --------------------------------------------------------- proactive
    def check(self, now: datetime | None = None) -> list[Decision]:
        now = now or self.now()
        return self.chief.check(now, hush=self.quiet.until(now) is not None)

    def tick(self, now: datetime | None = None) -> Nudge | None:
        return self.tether.tick(now or self.now())

    # ----------------------------------------------------------- debrief
    def debrief(self, now: datetime | None = None) -> str:
        now = now or self.now()
        start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        s0 = start.isoformat(timespec="seconds")
        lines = [f"🌙 Night debrief · {now.strftime('%a %d %b')}"]

        done = self.ledger.query("SELECT * FROM tasks WHERE status='done' AND finished>=?", s0)
        lines.append(f"\n✅ Done today ({len(done)})")
        lines += [f"  • {t['title']}" for t in done] or ["  • nothing marked done. That's data too."]

        tomorrow_end = (start + timedelta(days=2)).isoformat(timespec="seconds")
        overdue = self.ledger.query(
            "SELECT * FROM tasks WHERE status='open' AND fixed=0 AND due IS NOT NULL AND due<? ORDER BY due",
            now.isoformat(timespec="seconds"))
        upcoming = self.ledger.query(
            "SELECT * FROM tasks WHERE status='open' AND due>=? AND due<? ORDER BY due",
            now.isoformat(timespec="seconds"), tomorrow_end)
        undated = self.ledger.query("SELECT * FROM tasks WHERE status='open' AND due IS NULL")
        if overdue:
            lines.append(f"\n⚠️ Overdue ({len(overdue)}), move or drop?")
            lines += [f"  • #{t['id']} {t['title']}" for t in overdue]
        if upcoming:
            lines.append(f"\n📅 Coming up by tomorrow night ({len(upcoming)})")
            for t in upcoming:
                lines.append(f"  • #{t['id']} {t['title']} · {label(datetime.fromisoformat(t['due']), now)}")
        if undated:
            lines.append(f"\n🗂 Open, no deadline ({len(undated)})")
            lines += [f"  • #{t['id']} {t['title']}" for t in undated[:5]]
            if len(undated) > 5:
                lines.append(f"  • …and {len(undated) - 5} more (/tasks)")

        summ = self.money.summary(start, now + timedelta(seconds=1))
        n = summ["count"]
        lines.append(f"\n💸 Spent today: {rupees(summ['total_paise'])} in {n} payment{'s' if n > 1 else ''}" if n else
                     "\n💸 Nothing spent today")
        for cat, amt in summ["by_category"].items():
            lines.append(f"  • {cat}: {rupees(amt)}")
        pending = self.money.needs_label()
        if pending:
            lines.append(f"\n🧾 Money minute: {len(pending)} payment(s) need a label (/label)")

        ideas = self.ledger.query("SELECT * FROM ideas WHERE created>=?", s0)
        if ideas:
            lines.append(f"\n💡 Ideas you caught today ({len(ideas)})")
            lines += [f"  • {i['verbatim']}" for i in ideas]

        preds = self.ledger.query("SELECT * FROM predictions WHERE created>=? AND grade IS NULL", s0)
        if preds:
            lines.append(f"\n🕶 Shadow mode: {len(preds)} prediction(s) to grade (/grade)")

        worked = self.ledger.query(
            "SELECT title, worked_min FROM tasks WHERE worked_min > 0 AND id IN "
            "(SELECT DISTINCT json_extract(payload,'$.task') FROM events "
            " WHERE type IN ('task.paused','task.completed') AND ts>=?)", s0)
        if worked:
            total = sum(w["worked_min"] for w in worked)
            lines.append(f"\n⏱ Focused time logged: {total} min on {len(worked)} task(s)")
        median_over, n_over = self.tether.overrun_stats(s0)
        if n_over:
            lines.append(f"  • median overrun past a timebox: {median_over:.0f} min")
        mult, n = self.focus.estimate_multiplier()
        if n >= 3:
            lines.append(f"\n📏 Your tasks take {mult}× your estimates (from {n} timed tasks).")
            for kind, (m, k) in self.focus.multipliers().items():
                lines.append(f"  • {kind}: {m}× ({k} tasks)")
        return "\n".join(lines)


def describe(c: Captured, focus: FocusPilot | None = None) -> str:
    """One line per captured item, with its 'why'."""
    it = c.item
    if it.kind == "task":
        bits = [b for b in (f"due {it.due_label}" if it.due_label else None,
                            f"{it.priority} priority", f"~{it.est_min} min") if b]
        return f"📌 {it.title} · " + " · ".join(bits) + f"\n    why: {it.why()}"
    if it.kind == "money":
        who = it.merchant or "someone"
        if not c.is_new:
            return f"♻️ {rupees(it.amount_paise)} · {who} · already logged, skipped duplicate"
        if it.category and (it.confidence or 0) >= 0.6:
            return f"💸 {rupees(it.amount_paise)} · {who} · {it.category} ({round((it.confidence or 0) * 100)}% sure)\n    why: {it.why()}"
        return (f"❓ {rupees(it.amount_paise)} · {who} · needs a label "
                f"({round((it.confidence or 0) * 100)}% sure). I'll ask in tonight's money minute.")
    if it.kind == "idea":
        line = f"💡 {it.title} · saved word for word"
        for score, idea in c.related[:1]:
            when = datetime.fromisoformat(idea["created"]).strftime("%d %b")
            line += f"\n    connects to your idea from {when}: “{idea['verbatim'][:80]}”"
        return line
    return f"📝 Noted: {it.text}"
