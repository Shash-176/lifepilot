"""Telegram bot: the v0 capture door, plus the nightly debrief and the chief's check-ins."""
from __future__ import annotations

import asyncio
import contextlib
import logging
from datetime import datetime
from pathlib import Path

from telegram import ForceReply, InlineKeyboardButton as Btn, InlineKeyboardMarkup as Kb, Update
from telegram.constants import ParseMode
from telegram.ext import (Application, CallbackQueryHandler, CommandHandler, ContextTypes,
                          MessageHandler, filters)

from .agents.money import rupees
from .config import Settings
from .core import LifePilot, describe
from .router.schema import CATEGORIES
from .scheduler import Notice, Scheduler
from .speech import speak

log = logging.getLogger(__name__)

HELP = """I'm LifePilot. Just tell me things, by text or voice note, the way you'd say them out loud:
“submit DBMS assignment by 5pm, paid 240 at Sharma Kirana, idea: a playlist that follows my task”

/now  the one task to do next, and why
/go 12 [min]  start a timebox (the tether keeps you honest)
/pause  pause what you're on and leave a breadcrumb
/plan  today's plan, and what doesn't fit
/status  what's running, and what ActivityWatch sees
/tasks  everything open, best first
/done 12 · /drop 12 · /crumb 12 where I stopped
/money [today|week|month]  spending summary
/label  the money minute: label unclear payments
/ideas [word]  your ideas, or search them
/debrief  tonight's debrief, right now
/grade  grade what the agents predicted (shadow mode)
/trust  how much each agent has earned"""


def _lp(ctx: ContextTypes.DEFAULT_TYPE) -> LifePilot:
    return ctx.application.bot_data["lp"]


def _task_buttons(task_id: int) -> Kb:
    return Kb([[Btn("▶️ Start", callback_data=f"start:{task_id}"),
                Btn("✅ Done", callback_data=f"done:{task_id}"),
                Btn("💤 20 min", callback_data=f"snz:{task_id}")]])


def _running_buttons(task_id: int, switch_to: int | None = None) -> Kb:
    row = [Btn("✅ Done", callback_data=f"done:{task_id}"),
           Btn("➕ 15 min", callback_data=f"ext:{task_id}"),
           Btn("⏸ Pause", callback_data=f"pause:{task_id}")]
    rows = [row]
    if switch_to:
        rows.insert(0, [Btn("🔀 Switch now (save my place)", callback_data=f"sw:{task_id}:{switch_to}")])
    return Kb(rows)


async def _ask_breadcrumb(chat_id: int, ctx: ContextTypes.DEFAULT_TYPE, task_id: int, title: str) -> None:
    """Ask for one line about where you stopped. Your reply to this message is saved."""
    m = await ctx.bot.send_message(
        chat_id, f"🍞 Where did you stop on “{title}”? Reply with one line (or ignore this).",
        reply_markup=ForceReply(input_field_placeholder="stopped at… next is…"))
    ctx.application.bot_data.setdefault("crumbs", {})[m.message_id] = task_id


async def _started_text(lp: LifePilot, task_id: int) -> str:
    t = lp.ledger.one("SELECT * FROM tasks WHERE id=?", task_id)
    msg = f"▶️ Started “{t['title']}”. Timebox {t['timebox_min']} min. I'll stay quiet until it matters."
    if t["breadcrumb"]:
        msg += f"\n🍞 Last time you stopped at: {t['breadcrumb']}"
    return msg


def _label_buttons(txn_id: int) -> Kb:
    cats = [c for c in CATEGORIES]
    rows = [[Btn(c, callback_data=f"lab:{txn_id}:{c}") for c in cats[i:i + 3]] for i in range(0, len(cats), 3)]
    return Kb(rows)


# ------------------------------------------------------------------ capture
async def on_text(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    reply = update.message.reply_to_message
    crumbs = ctx.application.bot_data.get("crumbs", {})
    if reply and reply.message_id in crumbs:
        lp = _lp(ctx)
        lp.focus.breadcrumb(crumbs.pop(reply.message_id), update.message.text, lp.now())
        await update.message.reply_text("🍞 Saved. I'll read it back when you return.")
        return
    await _converse(update, ctx, update.message.text, source="telegram:text")


async def _converse(update: Update, ctx: ContextTypes.DEFAULT_TYPE, text: str, source: str) -> None:
    """With a chat model, free text is part of the one conversation; without one, it's a capture."""
    lp = _lp(ctx)
    if not lp.conversation.has_model:
        await _capture(update, ctx, text, source=source)
        return
    await update.message.chat.send_action("typing")
    res = await lp.conversation.reply(text, door="telegram")
    for m in res["messages"][1:]:
        markup = None
        if m["kind"] == "approval" and m.get("status") == "pending":
            markup = _approval_buttons(m["meta"]["approval"])
        elif m["kind"] == "chat" and m["meta"].get("asked"):
            markup = Kb([[Btn("Yes", callback_data="say:yes"), Btn("No", callback_data="say:no")]])
        await update.message.reply_text(_with_links(m), reply_markup=markup)


def _with_links(m: dict) -> str:
    """A message with what the chat page would show beside it: exactly what a yes sends, and links to tap."""
    lines = [m["text"], *(f"{d['label']}: {d['value']}" for d in m["meta"].get("details", [])),
             *(f"{x['label']}: {x['url']}" for x in m["meta"].get("links", []))]
    return "\n".join(lines)


def _approval_buttons(approval_id: int) -> Kb:
    return Kb([[Btn("Allow once", callback_data=f"ap:{approval_id}:allow_once"),
                Btn("Always", callback_data=f"ap:{approval_id}:always"),
                Btn("Don't", callback_data=f"ap:{approval_id}:deny")]])


async def on_voice(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    lp = _lp(ctx)
    voice = update.message.voice or update.message.audio
    folder = Path(lp.s.db_path).parent / "voice"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{datetime.now():%Y%m%d-%H%M%S}-{voice.file_unique_id}.ogg"
    f = await voice.get_file()
    await f.download_to_drive(path)
    await update.message.chat.send_action("typing")
    try:
        text = await asyncio.to_thread(transcribe, path, lp.s.whisper_model)
    except ImportError:
        await update.message.reply_text(
            "I saved your voice note, but speech-to-text isn't installed yet.\n"
            "Run: pip install faster-whisper   then send it again.")
        return
    if not text.strip():
        await update.message.reply_text("I couldn't hear any words in that one. Saved the audio anyway.")
        return
    await update.message.reply_text(f"🎙 I heard: “{text}”")
    await _converse(update, ctx, text, source=f"telegram:voice:{path.name}")


_whisper = None


def transcribe(path: Path, model_name: str) -> str:
    global _whisper
    from faster_whisper import WhisperModel  # optional dependency
    if _whisper is None:
        _whisper = WhisperModel(model_name, device="cpu", compute_type="int8")
    segments, _info = _whisper.transcribe(str(path), vad_filter=True)
    return " ".join(s.text.strip() for s in segments).strip()


async def _capture(update: Update, ctx: ContextTypes.DEFAULT_TYPE, text: str, source: str) -> None:
    lp = _lp(ctx)
    res = lp.capture(text, source=source)
    lines = [describe(c) for c in res.captured]
    tasks = [c for c in res.captured if c.item.kind == "task"]
    money = [c for c in res.captured if c.item.kind == "money" and c.is_new]
    if money:
        total = sum(c.item.amount_paise for c in money)
        unsure = sum(1 for c in money if not c.item.category or (c.item.confidence or 0) < 0.6)
        lines.append(f"\n{rupees(total)} logged" + (f" · {unsure} to confirm tonight" if unsure else ""))
    markup = None
    if tasks and res.next_best:
        nb = res.next_best
        lines.append(f"\n👉 Next best task: {nb.title} ({nb.reason})")
        markup = _task_buttons(nb.task_id)
    if lp.s.shadow_mode and res.backend != "rules":
        lines.append(f"\n(router: {res.backend})")
    await update.message.reply_text("\n".join(lines) or "Got it.", reply_markup=markup)
    if tasks:
        await _offer_overflow(update.effective_chat.id, ctx)


async def _offer_overflow(chat_id: int, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    lp = _lp(ctx)
    plan = lp.planner.plan(lp.now())
    if not plan.over_by:
        return
    if not plan.proposal:
        await ctx.bot.send_message(
            chat_id, f"⚖️ Today is {plan.over_by} min over what's left of your day, and everything due is "
                     "high priority. Want to drop or shorten something? (/plan)")
        return
    names = ", ".join(f"“{s.title}”" for s in plan.proposal)
    ids = ",".join(str(s.task_id) for s in plan.proposal)
    await ctx.bot.send_message(
        chat_id, f"⚖️ That doesn't fit: today is {plan.over_by} min over what's left of your day "
                 f"({plan.free_min} min until {lp.s.day_end.strftime('%H:%M')}).\n"
                 f"I'd move {names} to tomorrow. Your call.",
        reply_markup=Kb([[Btn("➡️ Move to tomorrow", callback_data=f"mv:{ids}"),
                          Btn("Keep it all", callback_data="keep")]]))


# ----------------------------------------------------------------- commands
async def cmd_start(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text(HELP)


async def cmd_now(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    lp = _lp(ctx)
    running = lp.focus.active()
    if running:
        mins = lp.focus.session_minutes(running, lp.now())
        await update.message.reply_text(
            f"▶️ You're on “{running['title']}”: {mins} of {running['timebox_min']} min.",
            reply_markup=_running_buttons(running["id"]))
        return
    nb = lp.focus.next_best(lp.now())
    if not nb:
        await update.message.reply_text("Nothing open. Enjoy it, or tell me what's on your mind.")
        return
    t = lp.ledger.one("SELECT * FROM tasks WHERE id=?", nb.task_id)
    text = f"👉 {nb.title}\nwhy: {nb.reason}"
    if t["breadcrumb"]:
        text += f"\n🍞 where you stopped: {t['breadcrumb']}"
    await update.message.reply_text(text, reply_markup=_task_buttons(nb.task_id))


async def cmd_go(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    lp, tid = _lp(ctx), _arg_id(ctx)
    if tid is None:
        nb = lp.focus.next_best(lp.now())
        tid = nb.task_id if nb else None
    t = tid and lp.ledger.one("SELECT * FROM tasks WHERE id=? AND status='open'", tid)
    if not t:
        await update.message.reply_text("Which task? /go 12  (or /go alone for the next best one)")
        return
    box = int(ctx.args[1]) if len(ctx.args) > 1 and ctx.args[1].isdigit() else None
    prev = lp.focus.active()
    lp.focus.start(tid, lp.now(), timebox_min=box)
    await update.message.reply_text(await _started_text(lp, tid), reply_markup=_running_buttons(tid))
    if prev and prev["id"] != tid:
        await _ask_breadcrumb(update.effective_chat.id, ctx, prev["id"], prev["title"])


async def cmd_pause(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    lp = _lp(ctx)
    t = lp.focus.active()
    if not t:
        await update.message.reply_text("Nothing is running.")
        return
    mins = lp.focus.session_minutes(t, lp.now())
    lp.focus.pause(t["id"], lp.now())
    await update.message.reply_text(f"⏸ Paused “{t['title']}” after {mins} min.")
    await _ask_breadcrumb(update.effective_chat.id, ctx, t["id"], t["title"])


async def cmd_plan(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    lp = _lp(ctx)
    plan = lp.planner.plan(lp.now())
    if not plan.slots:
        await update.message.reply_text("Nothing open. Your day is yours.")
        return
    lines = [f"🗓 Today: {plan.free_min} min left until {lp.s.day_end.strftime('%H:%M')}, "
             f"{plan.must_min} min of it due today"]
    for sl in plan.slots:
        if sl.fits:
            lines.append(f"  {sl.start.strftime('%H:%M')} · #{sl.task_id} {sl.title} ({sl.minutes} min)"
                         + (" · due today" if sl.must else ""))
    later = [sl for sl in plan.slots if not sl.fits]
    if later:
        lines.append("Doesn't fit today:")
        lines += [f"  · #{sl.task_id} {sl.title} ({sl.minutes} min)" + (" ⚠️ due today" if sl.must else "")
                  for sl in later]
    await update.message.reply_text("\n".join(lines))
    if plan.proposal:
        await _offer_overflow(update.effective_chat.id, ctx)


async def cmd_status(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    lp = _lp(ctx)
    now = lp.now()
    t = lp.focus.active()
    lines = []
    if t:
        lines.append(f"▶️ On “{t['title']}” for {lp.focus.session_minutes(t, now)} of {t['timebox_min']} min")
    else:
        lines.append("Nothing running. /go to start the next best task.")
    act = lp.aw.current() if lp.aw else None
    if act:
        state = "away" if act.afk else f"in {act.app} for {act.streak_min} min"
        lines.append(f"👀 ActivityWatch: {state}")
        if not act.afk and act.streak_min >= lp.s.deep_work_min:
            lines.append("🛡 Deep-work shield is up: low-stakes pings wait for your next break.")
    elif lp.aw:
        lines.append("👀 ActivityWatch isn't running (optional, see README).")
    lines.append(f"Shadow mode: {'on' if lp.s.shadow_mode else 'off'}; "
                 f"{lp.chief.interruptions_today(now)} of {lp.s.interruption_budget} interruptions used today")
    await update.message.reply_text("\n".join(lines), reply_markup=_running_buttons(t["id"]) if t else None)


async def cmd_tasks(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    lp = _lp(ctx)
    ranked = lp.focus.ranked(lp.now())
    if not ranked:
        await update.message.reply_text("No open tasks.")
        return
    lines = [f"#{s.task_id} {s.title} · {s.reason}" for s in ranked[:20]]
    await update.message.reply_text("Open tasks, best first:\n" + "\n".join(lines))


def _arg_id(ctx: ContextTypes.DEFAULT_TYPE) -> int | None:
    if ctx.args and ctx.args[0].lstrip("#").isdigit():
        return int(ctx.args[0].lstrip("#"))
    return None


async def cmd_done(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    lp, tid = _lp(ctx), _arg_id(ctx)
    t = tid and lp.ledger.one("SELECT * FROM tasks WHERE id=? AND status='open'", tid)
    if not t:
        await update.message.reply_text("Which one? Use /tasks to see numbers, then /done 12")
        return
    lp.focus.complete(tid, lp.now())
    await update.message.reply_text(f"✅ {t['title']}. Nice.")


async def cmd_drop(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    lp, tid = _lp(ctx), _arg_id(ctx)
    t = tid and lp.ledger.one("SELECT * FROM tasks WHERE id=? AND status='open'", tid)
    if not t:
        await update.message.reply_text("Which one? /drop 12")
        return
    lp.focus.drop(tid, lp.now())
    await update.message.reply_text(f"🗑 Dropped: {t['title']}. It's still in the ledger if you want it back.")


async def cmd_crumb(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    lp, tid = _lp(ctx), _arg_id(ctx)
    text = " ".join(ctx.args[1:]) if ctx.args else ""
    if not tid or not text:
        await update.message.reply_text("Leave a breadcrumb: /crumb 12 stopped at the ER diagram, next is normalisation")
        return
    lp.focus.breadcrumb(tid, text, lp.now())
    await update.message.reply_text("🍞 Saved. I'll read it back when you return to this task.")


async def cmd_money(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    lp = _lp(ctx)
    period = (ctx.args[0].lower() if ctx.args else "today")
    period = period if period in ("today", "week", "month") else "today"
    start, end = lp.money.period(period, lp.now())
    s = lp.money.summary(start, end)
    lines = [f"💸 {period.capitalize()}: {rupees(s['total_paise'])} across {s['count']} payments"]
    lines += [f"  • {cat}: {rupees(amt)}" for cat, amt in s["by_category"].items()]
    await update.message.reply_text("\n".join(lines))


async def cmd_label(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    lp = _lp(ctx)
    if len(ctx.args) >= 2 and ctx.args[0].isdigit():
        try:
            lp.money.label(int(ctx.args[0]), ctx.args[1].lower(), lp.now())
        except ValueError as e:
            await update.message.reply_text(str(e))
            return
        await update.message.reply_text("Labelled, and I'll remember that merchant.")
        return
    await _send_next_label(update.effective_chat.id, ctx)


async def _send_next_label(chat_id: int, ctx: ContextTypes.DEFAULT_TYPE) -> bool:
    lp = _lp(ctx)
    pending = lp.money.needs_label()
    if not pending:
        await ctx.bot.send_message(chat_id, "🧾 Nothing to label. All payments are sorted.")
        return False
    t = pending[0]
    when = datetime.fromisoformat(t["ts"]).strftime("%a %I:%M %p").replace(" 0", " ")
    await ctx.bot.send_message(
        chat_id,
        f"🧾 Money minute ({len(pending)} left)\n{rupees(t['amount_paise'])} · {t['merchant'] or 'unknown'} · {when}\n"
        f"“{t['note']}”\nWhat was it?",
        reply_markup=_label_buttons(t["id"]))
    return True


async def cmd_ideas(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    lp = _lp(ctx)
    rows = lp.muse.search(" ".join(ctx.args)) if ctx.args else lp.muse.recent()
    if not rows:
        await update.message.reply_text("No ideas yet. Start one with “idea: …”")
        return
    lines = [f"💡 #{r['id']} {datetime.fromisoformat(r['created']).strftime('%d %b')}: {r['verbatim']}" for r in rows]
    await update.message.reply_text("\n".join(lines))


async def cmd_debrief(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    await _send_debrief(update.effective_chat.id, ctx)


async def cmd_grade(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    await _send_grades(update.effective_chat.id, ctx)


async def _send_grades(chat_id: int, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    lp = _lp(ctx)
    preds = lp.coach.ungraded(limit=5)
    if not preds:
        await ctx.bot.send_message(chat_id, "🕶 Nothing to grade right now.")
        return
    for p in preds:
        when = datetime.fromisoformat(p["created"]).strftime("%I:%M %p").lstrip("0")
        await ctx.bot.send_message(
            chat_id,
            f"🕶 At {when} the {p['agent']} agent would have done:\n{p['action']}\nwhy: {p['reason']}\n\nGood call?",
            reply_markup=Kb([[Btn("👍 Right call", callback_data=f"gr:{p['id']}:1"),
                              Btn("👎 Wrong", callback_data=f"gr:{p['id']}:0")]]))


async def cmd_trust(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    lp = _lp(ctx)
    trust = lp.coach.trust()
    if not trust:
        await update.message.reply_text("No graded predictions yet. Use /grade after a day or two.")
        return
    lines = ["Trust earned so far (your grades):"]
    for agent, (avg, n) in trust.items():
        lines.append(f"  • {agent}: {round((avg or 0) * 100)}% right from {n} graded" if n else f"  • {agent}: not graded yet")
    lines.append(f"\nShadow mode is {'ON: agents only predict' if lp.s.shadow_mode else 'OFF: the chief may interrupt you'}.")
    await update.message.reply_text("\n".join(lines))


# ---------------------------------------------------------------- callbacks
async def on_button(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    lp = _lp(ctx)
    now = lp.now()
    kind, *rest = q.data.split(":")
    chat_id = q.message.chat.id
    if kind == "say":                       # a quick Yes / No under a question in the conversation
        await q.answer()
        await q.edit_message_reply_markup(None)
        res = await lp.conversation.reply(rest[0], door="telegram")
        for m in res["messages"][1:]:
            await ctx.bot.send_message(chat_id, _with_links(m))
        return
    if kind == "ap":                        # an approval card
        from .commands import CommandError
        approval_id, answer = int(rest[0]), rest[1]
        try:
            res = await asyncio.to_thread(lp.commands.policy.resolve, approval_id, answer, now=now)
        except (LookupError, ValueError, CommandError) as exc:
            await q.answer(str(exc)[:190])
            return
        await q.answer()
        await q.edit_message_reply_markup(None)
        words = {"allow_once": "Yes, this once.", "always": "Yes, and from now on.", "deny": "No."}[answer]
        mine = lp.conversation.post("you", words, source="telegram", meta={"approval": approval_id})
        lp.conversation.post("assistant", res.message, source="telegram", meta={"approval": approval_id}, cause=mine)
        await ctx.bot.send_message(chat_id, res.message)
        return
    if kind in ("start", "done", "snz", "ext", "pause"):
        tid = int(rest[0])
        t = lp.ledger.one("SELECT * FROM tasks WHERE id=?", tid)
        if not t or t["status"] != "open":
            await q.answer("That one's already closed.")
            return
        markup = None
        if kind == "start":
            prev = lp.focus.active()
            lp.focus.start(tid, now)
            msg, markup = await _started_text(lp, tid), _running_buttons(tid)
            if prev and prev["id"] != tid:
                await _ask_breadcrumb(chat_id, ctx, prev["id"], prev["title"])
        elif kind == "ext":
            if not t["started"]:
                await q.answer("It isn't running.")
                return
            lp.focus.extend(tid, 15, now)
            msg, markup = f"➕ OK, 15 more minutes on “{t['title']}”, on purpose.", _running_buttons(tid)
        elif kind == "pause":
            mins = lp.focus.session_minutes(t, now)
            lp.focus.pause(tid, now)
            await q.answer()
            await q.edit_message_reply_markup(None)
            await ctx.bot.send_message(chat_id, f"⏸ Paused “{t['title']}” after {mins} min.")
            await _ask_breadcrumb(chat_id, ctx, tid, t["title"])
            return
        elif kind == "done":
            mins = lp.focus.session_minutes(t, now) + (t["worked_min"] or 0)
            lp.focus.complete(tid, now)
            msg = f"✅ {t['title']}. Nice." + (f" ({mins} min)" if mins else "")
            nb = lp.focus.next_best(now)
            if nb:
                msg += f"\n👉 Next: {nb.title} ({nb.reason})"
                markup = _task_buttons(nb.task_id)
        else:
            lp.focus.snooze(tid, 20, now)
            snoozes = t["snoozes"] + 1
            msg = f"💤 OK, 20 minutes. (snooze #{snoozes})"
            if snoozes >= 2:
                msg += "\nThat's a few snoozes. What's in the way: too big, unclear, or boring? Tell me and I'll help split it."
        await q.answer()
        await q.edit_message_reply_markup(None)
        await ctx.bot.send_message(chat_id, msg, reply_markup=markup)
    elif kind == "sw":
        frm, to = int(rest[0]), int(rest[1])
        f = lp.ledger.one("SELECT * FROM tasks WHERE id=?", frm)
        lp.focus.start(to, now)  # pauses the current one
        await q.answer("Switched")
        await q.edit_message_reply_markup(None)
        await ctx.bot.send_message(chat_id, await _started_text(lp, to), reply_markup=_running_buttons(to))
        if f:
            await _ask_breadcrumb(chat_id, ctx, frm, f["title"])
    elif kind == "mv":
        moved = []
        for tid in (int(x) for x in rest[0].split(",")):
            new = lp.planner.move_to_tomorrow(tid, now)
            t = lp.ledger.one("SELECT title FROM tasks WHERE id=?", tid)
            moved.append(f"“{t['title']}” → {new.strftime('%a %I:%M %p').replace(' 0', ' ')}")
        await q.answer("Moved")
        await q.edit_message_text("➡️ Moved: " + "; ".join(moved))
    elif kind == "keep":
        await q.answer("Keeping everything")
        await q.edit_message_text("OK, keeping it all. I'll tell you early if a deadline slips.")
    elif kind == "lab":
        txn, cat = int(rest[0]), rest[1]
        lp.money.label(txn, cat, now)
        await q.answer(f"Labelled {cat}")
        await q.edit_message_text(q.message.text.replace("What was it?", f"→ {cat} ✓ (I'll remember this merchant)"))
        await _send_next_label(q.message.chat.id, ctx)
    elif kind == "gr":
        pid, good = int(rest[0]), rest[1] == "1"
        lp.coach.grade(pid, good, now)
        await q.answer("Thanks, noted")
        await q.edit_message_text(q.message.text.replace("Good call?", "👍 graded right" if good else "👎 graded wrong"))


# --------------------------------------------------------------------- jobs
class TelegramNotifier:
    """Delivers the scheduler's notices as Telegram messages, with buttons."""

    def __init__(self, app: Application, chat_id: int):
        self.app, self.chat_id = app, chat_id

    async def deliver(self, n: Notice) -> None:
        bot, chat_id = self.app.bot, self.chat_id
        lp: LifePilot = self.app.bot_data["lp"]
        if n.kind == "debrief":
            await bot.send_message(chat_id, n.text)
            if lp.money.needs_label():
                await _send_next_label(chat_id, _Ctx(self.app))
            return
        text = f"{n.text}\nwhy: {n.reason}" if n.reason else n.text
        if n.kind in ("routine", "job"):
            await bot.send_message(chat_id, n.text, disable_notification=(n.rung == "silent note"))
            return
        if n.kind == "chief":
            await bot.send_message(chat_id, text, reply_markup=_task_buttons(n.task_id) if n.task_id else None,
                                   disable_notification=(n.rung == "silent note"))
            return
        if n.kind == "followup":
            await bot.send_message(chat_id, f"🔁 {text}",
                                   reply_markup=_task_buttons(n.task_id) if n.task_id else None)
            return
        # tether
        markup = _running_buttons(n.task_id, n.switch_to if n.rung in ("voice note", "call-style ring") else None)
        if n.rung == "voice note":
            audio = await asyncio.to_thread(speak, n.text.lstrip("🔊 "), lp.s.piper_model)
            if audio:
                path, is_voice = audio
                with open(path, "rb") as fh:
                    send = bot.send_voice if is_voice else bot.send_audio
                    await send(chat_id, fh, caption=f"why: {n.reason}", reply_markup=markup)
                return
        if n.rung == "call-style ring":
            # Telegram can't show an incoming-call screen; the Android app (v0.4) will.
            for _ in range(2):
                await bot.send_message(chat_id, "📞📞📞")
                await asyncio.sleep(2)
        await bot.send_message(chat_id, text, reply_markup=markup)


class _Ctx:
    """Just enough of a handler context for helpers that expect one."""

    def __init__(self, app: Application):
        self.application, self.bot = app, app.bot


async def job_heartbeat(ctx: ContextTypes.DEFAULT_TYPE) -> None:
    """Once a minute: tether, chief check-ins, follow-ups and the debrief, all from the scheduler."""
    sched: Scheduler = ctx.application.bot_data["scheduler"]
    notifier = TelegramNotifier(ctx.application, ctx.job.chat_id)
    for n in await sched.tick():
        await notifier.deliver(n)


async def _start_jobs(app: Application) -> None:
    """Background jobs, and answers from other agents, when no server is running them."""
    lp: LifePilot = app.bot_data["lp"]
    chat = lp.s.telegram_user_id
    if chat is None:
        return
    lp.jobs.recover()
    lp.connections.sync_local()
    stop = asyncio.Event()
    app.bot_data["jobs"] = stop, asyncio.create_task(lp.jobs.keep_working(TelegramNotifier(app, chat).deliver, stop))


async def _stop_jobs(app: Application) -> None:
    if "jobs" in app.bot_data:
        stop, task = app.bot_data.pop("jobs")
        stop.set()
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
    await asyncio.to_thread(app.bot_data["lp"].close)


async def _send_debrief(chat_id: int, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    lp = _lp(ctx)
    await ctx.bot.send_message(chat_id, lp.debrief())
    if lp.money.needs_label():
        await _send_next_label(chat_id, ctx)


# --------------------------------------------------------------------- main
def build_app(settings: Settings, *, lp: LifePilot | None = None, jobs: bool = True) -> Application:
    """`jobs=False` when the API server owns the heartbeat and only wants the Telegram door."""
    if not settings.telegram_token:
        raise SystemExit("Set TELEGRAM_BOT_TOKEN in .env (get one from @BotFather). See README.")
    builder = Application.builder().token(settings.telegram_token)
    if jobs:
        builder = builder.post_init(_start_jobs).post_stop(_stop_jobs)
    app = builder.build()
    app.bot_data["lp"] = lp or LifePilot(settings)
    app.bot_data["scheduler"] = Scheduler(app.bot_data["lp"])
    if jobs:
        app.bot_data["lp"].routines.ensure_builtins()

    if settings.telegram_user_id is None:
        async def whoami(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
            await update.message.reply_text(
                f"Your Telegram user id is {update.effective_user.id}.\n"
                f"Put TELEGRAM_USER_ID={update.effective_user.id} in .env and restart me. "
                "Until then I ignore everything, so nobody else can use your bot.")
        app.add_handler(MessageHandler(filters.ALL, whoami))
        return app

    me = filters.User(user_id=settings.telegram_user_id)
    for name, fn in [("start", cmd_start), ("help", cmd_start), ("now", cmd_now), ("tasks", cmd_tasks),
                     ("go", cmd_go), ("pause", cmd_pause), ("plan", cmd_plan), ("status", cmd_status),
                     ("done", cmd_done), ("drop", cmd_drop), ("crumb", cmd_crumb), ("money", cmd_money),
                     ("label", cmd_label), ("ideas", cmd_ideas), ("debrief", cmd_debrief),
                     ("grade", cmd_grade), ("trust", cmd_trust)]:
        app.add_handler(CommandHandler(name, fn, filters=me))
    app.add_handler(MessageHandler(me & (filters.VOICE | filters.AUDIO), on_voice))
    app.add_handler(MessageHandler(me & filters.TEXT & ~filters.COMMAND, on_text))
    app.add_handler(CallbackQueryHandler(on_button))  # buttons only appear in your own chat

    if jobs:
        chat = settings.telegram_user_id  # a private chat's id is the user's id
        app.job_queue.run_repeating(job_heartbeat, interval=60, first=15, chat_id=chat, name="heartbeat")
    return app


def run(settings: Settings) -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    app = build_app(settings)
    log.info("LifePilot is listening. Shadow mode: %s. Router: %s.", settings.shadow_mode, settings.router)
    app.run_polling(allowed_updates=Update.ALL_TYPES)
