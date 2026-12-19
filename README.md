# LifePilot

A personal agentic life manager. One capture door, one life ledger, many agents behind it.

**Capture → Route → Remember → Act → Learn**

You send a brain dump to a Telegram bot, by text or voice note, the way you'd say it out loud:

> Need to submit the DBMS assignment by 5pm today, call mom tonight and renew bus pass tomorrow.
> Paid ₹240 at Sharma Kirana, 380 on Swiggy, sent 500 to Arjun. 99 for chai to Raju.
> Idea: a focus playlist that changes with whatever task I'm on

and it answers:

```
📌 Submit the DBMS assignment · due today 5:00 pm · high priority · ~90 min
    why: deadline today 5:00 pm; "submit" usually means stakes; about 90 min from similar tasks
📌 Call mom · due tonight · medium priority · ~10 min
📌 Renew bus pass · due tomorrow · medium priority · ~10 min
💸 ₹240 · Sharma Kirana · groceries (95% sure)
💸 ₹380 · Swiggy · food (95% sure)
❓ ₹500 · Arjun · needs a label (30% sure). I'll ask in tonight's money minute.
💸 ₹99 · Raju · food (72% sure)
💡 A focus playlist that changes with whatever task I'm on · saved word for word

₹1,219 logged · 1 to confirm tonight
👉 Next best task: Submit the DBMS assignment (due in 4 h 27 min, about 90 min)   [▶️ Start] [✅ Done] [💤 20 min]
```

## What's in Phase 1 (Foundations)

| Piece | What it does | Where |
| --- | --- | --- |
| Capture door | Telegram bot for text and voice notes (voice is transcribed locally with faster-whisper; the audio is kept) | `lifepilot/bot.py` |
| Capture router | Splits a dump into tasks, payments, ideas and notes; pulls out due dates, amounts, merchants, estimates, and a *why* for each. Rules work offline for free; Claude or a local Ollama model can be switched on, with automatic fallback to rules | `lifepilot/router/` |
| Life ledger | One append-only SQLite event log (updates and deletes are blocked by triggers). Tasks, payments, ideas etc. are views rebuilt from events, so `rebuild` can always recreate them | `lifepilot/ledger.py` |
| Focus Pilot | Ranks open tasks by deadline slack, priority, snoozes and quick wins; picks the one next best task; learns your estimate multiplier from timed tasks; breadcrumbs | `agents/focus.py` |
| Money Agent | Logs payments, dedupes by UPI reference (or same amount + account within 3 min), learns merchants once ("Arjun is food" → never asks again), summaries by day/week/month | `agents/money.py` |
| Idea Muse | Keeps ideas word for word, links related ones, search | `agents/muse.py` |
| Chief of staff | The only agent that may interrupt. Weighs deadline risk, quiet hours, a daily interruption budget and a 60 min cooldown, and picks a rung on the ladder (silent note → chime → voice note → call-style ring) | `agents/chief.py` |
| Shadow mode + Coach | On by default: the chief only *predicts* what it would do. You grade predictions with 👍/👎; `/trust` shows each agent's score | `agents/chief.py` |
| Night debrief | Every night at `DEBRIEF_TIME`: done, overdue, coming up, money today, the money minute (label buttons), ideas, predictions to grade | `core.py` |

## Run it on your PC (Windows)

You need Python 3.10+.

```powershell
cd lifepilot
python -m venv .venv
.venv\Scripts\activate
pip install -e ".[all]"          # or just: pip install -e .   (rules router, no voice)
copy .env.example .env
```

1. In Telegram, open **@BotFather**, send `/newbot`, pick a name, and paste the token into `.env` as `TELEGRAM_BOT_TOKEN`.
2. Run `python -m lifepilot bot`, open your new bot and send it anything. It replies with your Telegram user id.
3. Put that number in `.env` as `TELEGRAM_USER_ID`, then restart the bot. From now on it only listens to you.

Leave the window open (or see *Keep it running* below). Send `/help` to the bot to see the commands.

### Try it without Telegram

```powershell
python -m lifepilot capture "submit DBMS assignment by 5pm, paid 240 at Sharma Kirana"
python -m lifepilot tasks
python -m lifepilot check      # what the chief of staff would do right now
python -m lifepilot debrief
python -m lifepilot events     # the raw ledger
```

### Smarter routing (optional)

* **Claude**: `pip install -e ".[claude]"`, set `LIFEPILOT_ROUTER=claude` and `ANTHROPIC_API_KEY` in `.env`
  (or sign in once with `ant auth login`). Each capture is one short request.
* **Local model**: install Ollama, `ollama pull llama3.1`, set `LIFEPILOT_ROUTER=ollama`. Nothing leaves your PC.

If the model is unreachable, LifePilot quietly falls back to the rules router.

### Keep it running

Simplest: a Task Scheduler entry that runs `.venv\Scripts\python.exe -m lifepilot bot` at log-on, with the
`lifepilot` folder as "Start in". Later this can move to a Raspberry Pi or an old Android phone.

## Bot commands

| Command | |
| --- | --- |
| *(any text or voice note)* | capture it |
| `/now` | the one task to do next, and why (with Start / Done / Snooze buttons) |
| `/tasks` | everything open, best first |
| `/done 12`, `/drop 12` | close a task |
| `/crumb 12 stopped at the ER diagram` | leave a breadcrumb; it's read back when you return |
| `/money week` | spending summary (`today`, `week`, `month`) |
| `/label` | the money minute: label unclear payments with one tap |
| `/ideas focus` | recent ideas, or search them |
| `/debrief` | tonight's debrief, now |
| `/grade`, `/trust` | grade shadow predictions; see each agent's trust score |

## Settings (`.env`)

| Key | Default | |
| --- | --- | --- |
| `SHADOW_MODE` | `true` | agents only predict. Set `false` after ~2 weeks of grading to let the chief message you |
| `DEBRIEF_TIME` | `22:00` | night debrief |
| `QUIET_START` / `QUIET_END` | `23:00` / `07:30` | only a deadline at real risk breaks through |
| `INTERRUPTION_BUDGET` | `4` | proactive pings per day |
| `CHECK_EVERY_MIN` | `15` | how often the chief looks |
| `LIFEPILOT_ROUTER` | `rules` | `rules`, `claude` or `ollama` |

## Design notes

* **One memory, many agents.** Every change is an event in `events` with an actor and a `cause`, so any
  decision can be traced back to the words that caused it. Views (`tasks`, `transactions`, `ideas`, …) are
  disposable: `python -m lifepilot rebuild` replays the ledger.
* **Money is read-only and private.** Nothing here moves money or logs in to payment apps. Phase 3 adds the
  Android SMS listener and statement imports; the UPI-reference dedupe they need is already in place.
* **Explainable by default.** Every item and every interruption carries a one-line *why*.

## Roadmap

1. **Foundations** (this): capture door, router, ledger, debrief, shadow mode ✅
2. **Focus Pilot**: timeboxes and overrun nudges, ActivityWatch feed, overflow negotiation, energy map
3. **Money Agent**: Android SMS parser, Paytm / PhonePe / bank statement import, limits, days-left budgets
4. **Idea Muse**: embeddings for linking, context resurfacing, weekly idea collisions, idea heat
5. **Voice and learning**: Android call-style ring, real calls for critical items (Pipecat), trust dial, Sunday newsletter

## Tests

```
pip install -e ".[dev]"
pytest
```
