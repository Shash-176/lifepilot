"""Telegram bot: the v0 capture door, plus the nightly debrief and the chief's check-ins."""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, time
from pathlib import Path

from telegram import InlineKeyboardButton as Btn, InlineKeyboardMarkup as Kb, Update
from telegram.constants import ParseMode
from telegram.ext import (Application, CallbackQueryHandler, CommandHandler, ContextTypes,
                          MessageHandler, filters)

from .agents.money import rupees
from .config import Settings
from .core import LifePilot, describe
from .router.schema import CATEGORIES

log = logging.getLogger(__name__)

HELP = """I'm LifePilot. Just tell me things, by text or voice note, the way you'd say them out loud:
“submit DBMS assignment by 5pm, paid 240 at Sharma Kirana, idea: a playlist that follows my task”

/now  the one task to do next, and why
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


def _label_buttons(txn_id: int) -> Kb:
    cats = [c for c in CATEGORIES]
    rows = [[Btn(c, callback_data=f"lab:{txn_id}:{c}") for c in cats[i:i + 3]] for i in range(0, len(cats), 3)]
    return Kb(rows)


# ------------------------------------------------------------------ capture
async def on_text(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    await _capture(update, ctx, update.message.text, source="telegram:text")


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
    await _capture(update, ctx, text, source=f"telegram:voice:{path.name}")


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


# ----------------------------------------------------------------- commands
async def cmd_start(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text(HELP)


async def cmd_now(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    lp = _lp(ctx)
    nb = lp.focus.next_best(lp.now())
    if not nb:
        await update.message.reply_text("Nothing open. Enjoy it, or tell me what's on your mind.")
        return
    t = lp.ledger.one("SELECT * FROM tasks WHERE id=?", nb.task_id)
    text = f"👉 {nb.title}\nwhy: {nb.reason}"
    if t["breadcrumb"]:
        text += f"\n🍞 where you stopped: {t['breadcrumb']}"
    await update.message.reply_text(text, reply_markup=_task_buttons(nb.task_id))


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
    if kind in ("start", "done", "snz"):
        tid = int(rest[0])
        t = lp.ledger.one("SELECT * FROM tasks WHERE id=?", tid)
        if not t or t["status"] != "open":
            await q.answer("That one's already closed.")
            return
        if kind == "start":
            lp.focus.start(tid, now)
            msg = f"▶️ Started {t['title']}. Timebox about {lp.focus.realistic_minutes(t['est_min'])} min."
            if t["breadcrumb"]:
                msg += f"\n🍞 Last time you stopped at: {t['breadcrumb']}"
        elif kind == "done":
            lp.focus.complete(tid, now)
            msg = f"✅ {t['title']}. Nice."
        else:
            lp.focus.snooze(tid, 20, now)
            snoozes = t["snoozes"] + 1
            msg = f"💤 OK, 20 minutes. (snooze #{snoozes})"
            if snoozes >= 2:
                msg += "\nThat's a few snoozes. What's in the way: too big, unclear, or boring? Tell me and I'll help split it."
        await q.answer()
        await q.edit_message_reply_markup(None)
        await ctx.bot.send_message(q.message.chat.id, msg)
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
async def job_check(ctx: ContextTypes.DEFAULT_TYPE) -> None:
    lp = _lp(ctx)
    chat_id = ctx.job.chat_id
    for d in lp.check():
        if lp.s.shadow_mode:
            continue  # recorded as a prediction; you grade it in the debrief
        await ctx.bot.send_message(
            chat_id, f"{d.message}\nwhy: {d.reason}",
            reply_markup=_task_buttons(d.task_id),
            disable_notification=(d.rung == "silent note"))


async def job_debrief(ctx: ContextTypes.DEFAULT_TYPE) -> None:
    await _send_debrief(ctx.job.chat_id, ctx)


async def _send_debrief(chat_id: int, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    lp = _lp(ctx)
    await ctx.bot.send_message(chat_id, lp.debrief())
    if lp.money.needs_label():
        await _send_next_label(chat_id, ctx)


# --------------------------------------------------------------------- main
def build_app(settings: Settings) -> Application:
    if not settings.telegram_token:
        raise SystemExit("Set TELEGRAM_BOT_TOKEN in .env (get one from @BotFather). See README.")
    app = Application.builder().token(settings.telegram_token).build()
    app.bot_data["lp"] = LifePilot(settings)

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
                     ("done", cmd_done), ("drop", cmd_drop), ("crumb", cmd_crumb), ("money", cmd_money),
                     ("label", cmd_label), ("ideas", cmd_ideas), ("debrief", cmd_debrief),
                     ("grade", cmd_grade), ("trust", cmd_trust)]:
        app.add_handler(CommandHandler(name, fn, filters=me))
    app.add_handler(MessageHandler(me & (filters.VOICE | filters.AUDIO), on_voice))
    app.add_handler(MessageHandler(me & filters.TEXT & ~filters.COMMAND, on_text))
    app.add_handler(CallbackQueryHandler(on_button))  # buttons only appear in your own chat

    tz = settings.timezone
    chat = settings.telegram_user_id  # a private chat's id is the user's id
    app.job_queue.run_daily(job_debrief, time=time(settings.debrief_time.hour, settings.debrief_time.minute, tzinfo=tz),
                            chat_id=chat, name="debrief")
    app.job_queue.run_repeating(job_check, interval=settings.check_every_min * 60, first=30,
                                chat_id=chat, name="chief-check")
    return app


def run(settings: Settings) -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    app = build_app(settings)
    log.info("LifePilot is listening. Shadow mode: %s. Router: %s.", settings.shadow_mode, settings.router)
    app.run_polling(allowed_updates=Update.ALL_TYPES)
