"""What the home screen shows before you say anything: a few facts about right now, and things worth saying."""
from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Any

from .quiet import when
from .router.when import clock, day_only

if TYPE_CHECKING:  # pragma: no cover
    from .core import LifePilot

SHOW = 3        # facts at most: this is a glance, not a dashboard


def glance(lp: "LifePilot", now: datetime) -> list[dict[str, str]]:
    """The few things that matter right now, most pressing first. Each may link to the page that has more."""
    out: list[dict[str, str]] = []
    waiting = lp.commands.policy.pending(now)
    if waiting:
        out.append({"text": f"“{waiting[0]['summary']}” needs your yes" if len(waiting) == 1 else
                    f"{len(waiting)} things need your yes", "page": "/chat"})
    quiet = lp.quiet.until(now)
    if quiet:
        out.append({"text": f"Quiet until {when(quiet, now)}"})
    running = lp.focus.active()
    if running:
        out.append({"text": f"Working on “{running['title']}”: {lp.focus.session_minutes(running, now)} of "
                            f"{running['timebox_min']} min"})
    today = [t for t in lp.focus.open_tasks() if t["due"] and datetime.fromisoformat(t["due"]).date() <= now.date()
             and not (running and t["id"] == running["id"])]
    if today:
        first = min(today, key=lambda t: datetime.fromisoformat(t["due"]))
        due = datetime.fromisoformat(first["due"])
        state = (("is on now" if due < now else f"is at {clock(due)}") if first["fixed"] else "is overdue" if due < now else
                 "is due today" if day_only(due) else f"is due at {clock(due)}")
        more = f", and {len(today) - 1} more today" if len(today) > 1 else ""
        out.append({"text": f"“{first['title']}” {state}{more}"})
    return out[:SHOW]


def to_say(lp: "LifePilot", now: datetime) -> list[str]:
    """Things to say, from what's set up and what's open, so the first tap always has somewhere to go."""
    out = ["What should I do next?"] if lp.focus.open_tasks() else ["Remind me to call home at 7"]
    if lp.google.connected:
        out.append("What's on my calendar today?")
    if lp.ledger.one("SELECT 1 FROM transactions LIMIT 1"):
        out.append("How much have I spent this month?")
    apps, agents = lp.connections.ready_apps(), lp.connections.ready_agents()
    if apps:
        out.append(f"What's new in {apps[0]['name']}?")
    if agents:
        out.append(f"Ask {agents[0]['name']} to plan my week")
    always = ["What's the weather like?", *([] if apps else ["What can you connect to?"]), "What can you do?"]
    return (out + always[-max(4 - len(out), 0):])[:4]


def home(lp: "LifePilot", now: datetime) -> dict[str, Any]:
    return {"name": lp.s.user_name, "glance": glance(lp, now), "say": to_say(lp, now)}
