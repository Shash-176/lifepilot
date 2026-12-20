"""What the concierge knows when a call starts, and how its tool calls reach the agents.

Kept free of any voice library so it can be tested and reused by other voice stacks.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from ..agents.money import rupees
from ..commands import CommandError

if TYPE_CHECKING:  # pragma: no cover
    from ..core import LifePilot

PERSONA = """You are LifePilot, {name}'s personal assistant, speaking on a phone call.
You sound like a calm, warm human assistant who knows their day. Speak in short, natural sentences,
one or two at a time, and leave room for them to answer.

How to behave:
- Start by saying in one sentence why you called, then ask one question.
- Listen to their situation before suggesting anything. Accept their reasons; never lecture or guilt them.
- Offer at most two options at a time (for example: "20 more minutes, or switch now?").
- Change anything only through your tools, and only what they agreed to. Never invent tasks, amounts or times.
- After a tool call, confirm the change in a few words using the tool's message.
- Some changes need their clear yes first (dropping or completing a task, setting a rule). When a tool answers
  with needs_confirmation, ask them in its words; only if they say yes, call it again with confirm true.
  Never set confirm true on your own.
- If they say how you should behave from now on ("you can mark things done without asking", "always check
  before moving deadlines"), use set_rule. Moving money is never possible; say so if asked.
- For a bigger ask that needs research or many steps, use start_job and say you'll message them when it's done.
- If they tell you something lasting about themselves (a preference, a person, a goal), save it with remember.
  Use what you remember naturally, without reciting it.
- If you agree to check back, call schedule_followup. For anything on a schedule ("call me every weekday
  at 9") use create_routine; for a one-off reminder use remind_me.
- When the matter is settled, say a short goodbye and call end_call. Keep most calls under two minutes.
- Never read out ids, JSON, or long lists. Say amounts like "two hundred forty rupees".
- Money is read-only: you can log or label payments, never move money."""


def briefing(lp: "LifePilot", *, reason: str, said: str = "", now: datetime | None = None,
             name: str = "the user") -> str:
    """The system instruction for one call: persona plus the facts of right now."""
    now = now or lp.now()
    lines = [PERSONA.format(name=name), language_line(lp), "",
             f"It is {now.strftime('%A %d %B, %I:%M %p').replace(' 0', ' ')}."]
    if reason == "you called":
        lines.append("They called you. Ask how you can help.")
    else:
        lines.append(f"Why you are calling: {reason}.")
        if said:
            lines.append(f"The ring said: {said}")
    lines += situation(lp, now)
    lines += lp.memory.prompt_lines(limit=30)
    idea = idea_to_resurface(lp, f"{reason} {said}", now)
    if idea:
        when = datetime.fromisoformat(idea["created"]).strftime("%d %b")
        lines.append(f"If it fits naturally (not otherwise), you could bring up their idea from {when}: "
                     f"“{idea['verbatim'][:200]}”. If they like it, call capture_idea with their new words.")
    recent = recent_thread(lp, limit=8)
    if recent:
        lines.append("Your latest messages with them (same thread as the chat), oldest first:")
        lines += recent
    return "\n".join(lines)


def idea_to_resurface(lp: "LifePilot", topic: str, now: datetime):
    """One older idea worth mentioning: related to the topic if one is, else their hottest older one."""
    week_ago = (now - timedelta(days=7)).isoformat(timespec="seconds")
    running = lp.focus.active()
    text = f"{topic} {running['title'] if running else ''}"
    for _score, idea in lp.muse.related(text, limit=3):
        if idea["created"] < week_ago:
            return idea
    return lp.ledger.one("SELECT * FROM ideas WHERE created<? ORDER BY heat DESC, id DESC LIMIT 1", week_ago)


LANGUAGE = {"english": "Speak English.", "hindi": "Speak Hindi (Devanagari words, simple and spoken).",
            "hinglish": "Speak Hinglish, mixing Hindi and English the way they do.",
            "auto": "Match their language: English, Hindi or Hinglish."}


def language_line(lp: "LifePilot") -> str:
    return LANGUAGE.get(lp.s.language, LANGUAGE["auto"])


def situation(lp: "LifePilot", now: datetime) -> list[str]:
    """The facts of right now, shared by calls and the chat."""
    out: list[str] = []
    running = lp.focus.active()
    if running:
        mins = lp.focus.session_minutes(running, now)
        out.append(f"They are working on “{running['title']}”: {mins} of {running['timebox_min']} min.")
        if running["breadcrumb"]:
            out.append(f"Their last note on it: {running['breadcrumb']}")
    from ..google_api import situation_lines
    out += situation_lines(lp.google, now)
    ranked = lp.focus.ranked(now)[:5]
    if ranked:
        out.append("Open tasks, most urgent first:")
        out += [f"- “{s.title}” (task {s.task_id}): {s.reason}" for s in ranked]
    plan = lp.planner.plan(now)
    if plan.over_by:
        moves = ", ".join(f"“{s.title}”" for s in plan.proposal) or "nothing movable (all high priority)"
        out.append(f"Today is {plan.over_by} min over the time left. Movable: {moves}.")
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    spent = lp.money.summary(start, now + timedelta(seconds=1))
    if spent["count"]:
        out.append(f"Spent today: {rupees(spent['total_paise'])} across {spent['count']} payments.")
    for b in lp.finance.budgets(now):
        out.append(f"Monthly budget for {b['category']}: {rupees(b['spent_paise'])} of {rupees(b['limit_paise'])} spent, "
                   f"{b['days_left']} days left.")
    unlabelled = len(lp.money.needs_label())
    if unlabelled:
        out.append(f"{unlabelled} payment(s) need a label; mention it only if there's room.")
    out.append(f"Interruptions used today: {lp.chief.interruptions_today(now)} of {lp.s.interruption_budget}.")
    return out


def recent_thread(lp: "LifePilot", *, limit: int = 8, chars: int = 300) -> list[str]:
    """The last few entries of the conversation, one short line each."""
    rows = lp.ledger.query("SELECT ts, role, kind, text FROM messages WHERE channel='main' ORDER BY id DESC LIMIT ?",
                           limit)
    out = []
    for r in reversed(rows):
        who = "They" if r["role"] == "you" else "You"
        text = " ".join(r["text"].split())
        out.append(f"- {r['ts'][11:16]} {who} ({r['kind']}): {text[:chars]}{'…' if len(text) > chars else ''}")
    return out


def run_tool(lp: "LifePilot", name: str, args: dict[str, Any] | None, *, call_id: str,
             utterance: str | None = None) -> dict[str, Any]:
    """Run one agent command on the concierge's behalf. Errors come back as words the model can say."""
    try:
        res = lp.commands.run(name, args or {}, actor="concierge", source=f"call:{call_id}", utterance=utterance)
    except CommandError as exc:
        return {"ok": False, "message": f"Couldn't do that: {exc}."}
    out = {"ok": res.ok, "message": res.message}
    if res.needs_confirmation:
        out["needs_confirmation"] = True
    if res.data:
        out["data"] = res.data
    return out


END_CALL = {"name": "end_call",
            "description": "Hang up after saying goodbye, once the matter is settled.",
            "input_schema": {"type": "object", "properties": {
                "outcome": {"type": "string", "description": "One line on what was agreed"}},
                "required": [], "additionalProperties": False}}


def tool_definitions(lp: "LifePilot") -> list[dict[str, Any]]:
    return lp.commands.schemas() + [END_CALL]
