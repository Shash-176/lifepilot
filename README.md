# LifePilot

A proactive, voice-first personal assistant. It notices when a deadline is slipping or a task has
run long, calls you through its own Android app, talks it through with you, and rewrites your plan
from what you agree. One assistant on the outside, specialised agents and one life ledger behind it.

> **Where it is now (v0.3, Spine):** an always-on server with a typed command API, a heartbeat,
> and Telegram as the text door. The Android app with the in-app call arrives in v0.4. See the
> [roadmap](#roadmap).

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

## What's in Phase 2 (Focus Pilot)

| Piece | What it does | Where |
| --- | --- | --- |
| Timeboxes | `/go` (or ▶️ Start) runs a timebox sized from your own track record. Pause, resume, extend on purpose (➕ 15 min); time worked is added up across sessions | `agents/focus.py` |
| Focus tether | Checks every minute. Rungs fire once each: soft chime → banner → voice note → call-style ring. If another deadline is at risk it uses the tight ladder (20 / 25 / 28 / 30 min of a 25 min box) and offers 🔀 Switch; with nothing waiting it's far more patient. If a deadline truly can't wait it goes straight to the ring. Quiet hours cap it at a chime | `agents/tether.py` |
| Breadcrumbs | Every pause or switch asks for one line on where you stopped; it's read back first when you return | `bot.py` |
| Replanning | `/plan` lays today's work into the time left before `DAY_END`. When a new task doesn't fit, it proposes what to move to tomorrow and you choose (➡️ Move / Keep it all). High-priority tasks are never proposed | `agents/planner.py` |
| ActivityWatch feed | Reads which app you're in and for how long, from ActivityWatch's local API (read-only, nothing leaves your PC) | `senses/activitywatch.py` |
| Deep-work shield | After `DEEP_WORK_MIN` (40) in one app, low-stakes pings are held until your next break; only a deadline at real risk breaks through, and it says why | `agents/chief.py` |
| Estimate multiplier per kind | Learns that, say, coding takes you 1.3× and quick calls 1.0×, and plans with that. Shown in the debrief | `agents/focus.py` |
| Voice-note rung | With Piper (and ffmpeg) installed, the voice-note rung arrives as a spoken Telegram voice note; otherwise as text | `speech.py` |
| Metrics | Debrief shows focused minutes and your median overrun past a timebox | `core.py` |

## What's in v0.3 (Spine)

| Piece | What it does | Where |
| --- | --- | --- |
| Typed commands | Every change from outside the core goes through one of 18 commands (`add_task`, `start_task`, `extend_timebox`, `move_task`, `complete_task`, `drop_task`, `log_payment`, `label_payment`, `capture_idea`, `schedule_followup`, ...). Each has a JSON schema, so the v0.4 voice concierge can call them as tools. Each is recorded as `command.received` with the door it came through and the words that led to it, and every event it writes points back to that, so `/v1/why/<event>` traces a change back to what you said. Dropping a task needs `confirm: true` | `lifepilot/commands.py` |
| Server | `python -m lifepilot serve`: FastAPI under `/v1` with a bearer token, the heartbeat, and the Telegram door in one process | `lifepilot/server.py` |
| Heartbeat | One scheduler for every door: focus tether, chief check-ins, follow-ups you agreed to, the night debrief. Every delivered notice is logged, so an offline phone can catch up from `/v1/notices` | `lifepilot/scheduler.py` |
| Follow-ups | "Check back at 6 about the assignment" is a ledger event the heartbeat fires once | `commands.py`, `ledger.py` |
| Shadow baseline | Forgotten and late tasks, median overrun, prediction grades, auto-categorised payments and revived ideas over any window: `python -m lifepilot metrics 7` or `/v1/metrics` | `lifepilot/metrics.py` |
| Docker | `docker compose up -d` on any always-on Linux box; data in a volume; `backup` command | `Dockerfile`, `docs/deploy.md` |

### The API

All `/v1` routes need `Authorization: Bearer <LIFEPILOT_API_TOKEN>`. Interactive docs at `/docs`.

| Route | |
| --- | --- |
| `GET /health` | up, version, shadow mode (no token needed) |
| `POST /v1/capture` | route a brain dump, like a Telegram message |
| `GET /v1/commands` | tool definitions for every command |
| `POST /v1/commands/{name}` | run one: `{"args": {...}, "utterance": "...", "source": "app"}` |
| `GET /v1/now` | running task, next best task, interruption budget, quiet hours |
| `GET /v1/tasks` · `/v1/plan` · `/v1/money?period=week` · `/v1/debrief` | views |
| `GET /v1/notices?after=ID` | what LifePilot sent you since a notice id |
| `GET /v1/metrics?days=7` | the shadow-mode baseline |
| `GET /v1/events?after=ID` · `/v1/why/{event_id}` | the raw ledger, and the cause chain behind an event |

## What's in v0.4 (First ring)

LifePilot can now call you, and you can call it. See [docs/android.md](docs/android.md).

| Piece | What it does | Where |
| --- | --- | --- |
| Android app | Kotlin + Compose. Rings with a real incoming-call screen (CallStyle notification, full screen over the lock screen, Core-Telecom for audio and headsets), a **Talk to LifePilot** button, mute, speaker, and a "was this call worth it?" rating after each call | `android/` |
| Push ring | Firebase Cloud Messaging high-priority data message with only a call id and reason. Optional: without it the app checks for waiting calls when opened | `lifepilot/calls.py`, `PushService.kt` |
| Backup alarms | The phone keeps local alarms for follow-ups you agreed to and uses them only if the server can't be reached then | `BackupAlarms.kt`, `/v1/followups` |
| Voice concierge | Pipecat pipeline with Gemini Live (speech to speech). Opens with why it called, knows your running task, plan, overflow and spending today, and changes things only through the typed commands, so every change is traceable to what you said. Dropping a task needs a spoken yes | `lifepilot/voice/` |
| Call records | `call.offered/answered/declined/missed/ended/rated` in the ledger, with the transcript. Unanswered rings expire after 60 s. Calls show up in `/v1/metrics` | `lifepilot/calls.py` |
| Browser test phone | `/call` on your server: talk to LifePilot from any browser on your tailnet, no app needed | `lifepilot/static/call.html` |

New routes: `POST/GET /v1/devices`, `GET /v1/calls`, `GET /v1/calls/pending`, `POST /v1/calls`,
`POST /v1/calls/{id}/decline`, `POST /v1/calls/{id}/rate`, `POST/PATCH /v1/calls/{id}/webrtc`,
`GET /v1/followups`, `GET /v1/followups/{id}`, and `GET /call`.

Voice calls need `GOOGLE_API_KEY` (Gemini, free tier available) and `pip install -e ".[server,voice-agent]"`.

## Rules and approvals (v0.5)

Every change goes through a rules layer (`lifepilot/policy.py`) before it happens. For each command,
for you and for the assistant, it is **do**, **ask** or **never**:

* You can do anything directly; dropping a task still asks you to confirm.
* The assistant does everyday things (add, start, move, log) and asks before marking work done,
  dropping it or changing a rule. On a call it asks you there and then; in the background it
  leaves an approval card (`GET /v1/approvals`) with a recommendation: allow once, always, or deny.
* Never: moving money. No rule or approval can lift it.
* Standing rules: say "from now on you can mark things done without asking" on a call, or use
  `PUT /v1/rules`. `GET /v1/rules` shows the whole table.

## One conversation (v0.6)

Everything between you and LifePilot is one thread: what you type on the chat page (`/chat`) or in
Telegram, the nudges and check-ins it sends, approval cards, and a summary of every call. Calls start
with the latest messages, so what you typed an hour ago carries into the call. Search it all from the
chat page or with `GET /v1/search?q=`. See [docs/conversation.md](docs/conversation.md).

* Pair your phone: `python -m lifepilot pair` (or `scripts\windows\pair-phone.ps1`) shows a QR code
  that opens the chat with your token filled in.
* The model: Gemini Flash-Lite with your `GOOGLE_API_KEY` by default; `LIFEPILOT_CHAT=off` runs
  without one (rules routing plus a few plain questions).
* Routes: `POST /v1/chat`, `GET /v1/chat`, `GET /v1/thread`, `GET /v1/search`, `GET /chat`.

## Routines (v0.6)

LifePilot does things on a schedule without being asked each time: a morning brief at 8, an
afternoon check-in at 2 (it looks at the day and asks one question only if something needs a
decision), and a weekly review on Sundays at 7. Add your own in the chat or on a call: "every
weekday at 9 call me to plan the day", "remind me to stretch every 2 hours from 10 to 6", "every
Friday at 5 check which deadlines are at risk next week", "remind me at 5 to call mom". Change, pause
or delete them the same way. `GET /v1/routines` lists them. See [docs/routines.md](docs/routines.md).

## Memory (v0.6)

LifePilot remembers lasting things you tell it (preferences, people, goals) as short sentences, and
uses them in every chat and call. See, edit, add or forget them on `/chat` → Memory, or just say so.
See [docs/memory.md](docs/memory.md).

## Google Calendar and Gmail (v0.6)

Connect your Google account once (`python -m lifepilot google-connect`, after a free 10-minute setup
in your own Google Cloud project) and LifePilot reads your calendar and inbox, finds free time, plans
around meetings, adds focus blocks and writes email drafts you send yourself. It never sends mail or
invites anyone. See [docs/google.md](docs/google.md).

## Money (v0.6)

`/money` shows where your money goes: the month by day and category, budgets, recurring payments,
and what stands out. Import a bank statement as CSV, and label each shop or person once. A payment
you mentioned, the bank's message about it and the line in the statement count as one. LifePilot only
reads what you give it; it can't log in to a bank or move money. See [docs/money.md](docs/money.md).

## Background jobs (v0.6)

Bigger asks ("plan my exam week", "compare three gyms near me", "draft replies to my unread mail")
run as background jobs: LifePilot works on them alone, with web search, saves the result to Outputs
on the chat page, and messages you when it's done. For sites that need clicking and typing it drives
its own signed-out browser on the laptop. See [docs/jobs.md](docs/jobs.md).

## Extras (v0.6)

* **Your laptop rings too.** Keep the chat page open (on the laptop or the phone) and LifePilot's calls
  ring there, with a sound and a notification, even before the Android app is set up. Tap
  🔔 Call alerts once to allow them.
* **Distraction nudges.** With [ActivityWatch](https://activitywatch.net) running, drifting to YouTube,
  Instagram and the like for 8 minutes during a timebox gets one gentle nudge (then 30 minutes of
  quiet). Choose your own list with `DISTRACTIONS`.
* **Evening wrap-up call** at 9 pm, only when something due today is still open, to agree what moves.
* **Old ideas come back.** Calls may bring up a related idea you saved weeks ago, and the weekly review
  picks one worth another look.
* **Hindi and Hinglish.** It matches your language, or set `LIFEPILOT_LANGUAGE=hinglish` (or `hindi`,
  `english`).

## Run it on your laptop as the server (recommended from v0.5)

See [docs/laptop-server.md](docs/laptop-server.md): one PowerShell script keeps a plugged-in Windows
laptop awake, starts LifePilot at boot and publishes it to your phone through Tailscale.
`python -m lifepilot uptime 7` shows whether it stayed up.

## Run it on a server (recommended from v0.3)

See [docs/deploy.md](docs/deploy.md): clone, set `LIFEPILOT_API_TOKEN` in `.env`, `docker compose up -d`,
and reach it from your phone through Tailscale. Telegram moves to the server too if you set its token there.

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
python -m lifepilot go 12 25   # start a 25 min timebox on task #12
python -m lifepilot tick       # what the focus tether would do right now
python -m lifepilot plan
python -m lifepilot check      # what the chief of staff would do right now
python -m lifepilot debrief
python -m lifepilot events     # the raw ledger
```

### Smarter routing (optional)

* **Claude**: `pip install -e ".[claude]"`, set `LIFEPILOT_ROUTER=claude` and `ANTHROPIC_API_KEY` in `.env`
  (or sign in once with `ant auth login`). Each capture is one short request.
* **Local model**: install Ollama, `ollama pull llama3.1`, set `LIFEPILOT_ROUTER=ollama`. Nothing leaves your PC.

If the model is unreachable, LifePilot quietly falls back to the rules router.

### ActivityWatch (optional, recommended)

Install it from https://activitywatch.net and leave it running. LifePilot reads `http://localhost:5600`
on its own; `/status` shows what it sees. Without it everything still works, just without the shield.

### Spoken voice notes (optional)

Install Piper (https://github.com/rhasspy/piper) and ffmpeg, download a voice, and set `PIPER_MODEL`
to its `.onnx` file.

### Keep it running

Simplest: a Task Scheduler entry that runs `.venv\Scripts\python.exe -m lifepilot bot` at log-on, with the
`lifepilot` folder as "Start in". Later this can move to a Raspberry Pi or an old Android phone.

## Bot commands

| Command | |
| --- | --- |
| *(any text or voice note)* | capture it |
| `/now` | the one task to do next, and why (with Start / Done / Snooze buttons) |
| `/go 12 25` | start task #12 with a 25 min timebox (`/go` alone = next best task) |
| `/pause` | pause and leave a breadcrumb |
| `/plan` | today's plan, what doesn't fit, and what to move |
| `/status` | what's running, what ActivityWatch sees, whether the shield is up |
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
| `DAY_END` | `22:00` | the planner doesn't schedule work past this |
| `DEEP_WORK_MIN` | `40` | minutes in one app before the deep-work shield goes up |
| `USE_ACTIVITYWATCH` | `true` | read ActivityWatch if it's running |
| `PIPER_MODEL` | *(empty)* | path to a Piper voice `.onnx` for spoken voice notes |
| `LIFEPILOT_CHAT` | `auto` | the conversation's model: `auto`, `gemini`, `claude`, `ollama` or `off` |
| `LIFEPILOT_CHAT_MODEL` | per provider | Gemini default `gemini-3.1-flash-lite` |
| `LIFEPILOT_PUBLIC_URL` | from Tailscale | the address in the pairing QR code |

## Design notes

* **One memory, many agents.** Every change is an event in `events` with an actor and a `cause`, so any
  decision can be traced back to the words that caused it. Views (`tasks`, `transactions`, `ideas`, …) are
  disposable: `python -m lifepilot rebuild` replays the ledger.
* **Money is read-only and private.** Nothing here moves money or logs in to payment apps. If you turn on
  bank alerts, the Android app sends only messages that look like a payment alert, and the server keeps the
  payment, not the message.
* **Commands, not free-form writes.** A language model will only ever change your life through the typed,
  validated commands, and every change it makes can be traced back to the words that caused it.
* **Explainable by default.** Every item and every interruption carries a one-line *why*.

## Roadmap

Revised in v0.3 so that the proactive voice call comes first instead of last. Each phase has a
gate that real use must pass before the next one starts.

1. **Foundations** (v0.1): capture door, router, ledger, debrief, shadow mode ✅
2. **Focus Pilot** (v0.2): timeboxes, tether, breadcrumbs, replanning, ActivityWatch, deep-work shield ✅
3. **Spine** (v0.3): typed commands, API server, heartbeat, follow-ups, baseline metrics, Docker ✅
   Gate: server up 7 days straight, shadow baseline recorded.
4. **First ring** (v0.4, this): Android app (Kotlin) with a real incoming-call screen (Core-Telecom + CallStyle,
   FCM push, backup alarms) and a live voice concierge (Pipecat) that calls the commands as tools. ✅
   Gate: ring reliability, voice latency and negotiation experiments pass.
5. **Personal alpha** (v0.5): the chief rings you; morning and night calls; negotiation and follow-ups;
   bank SMS money feed on the phone; capture widget. Four weeks of daily use against the baseline.
6. **Beta** (v0.6): one-command self-host, bring-your-own model key, Hindi, Usage Access signal,
   idea resurfacing during calls, consent and export screens, Play closed test.
7. **Public** (v1.0): Play Store listing and docs. Later: real phone calls as a fallback for critical
   items, idea embeddings, days-left budgets, habits, Wear OS.

## License

The server and everything in this repository is [AGPL-3.0-or-later](LICENSE), except the Android
app in `android/`, which is [Apache-2.0](android/LICENSE). See [LICENSING.md](LICENSING.md) for why.

## Tests

```
pip install -e ".[dev]"
pytest
cd android && ./gradlew testDebugUnitTest   # the app's unit tests
```
