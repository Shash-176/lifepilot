# How LifePilot works inside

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

## The parts

### Capture, tasks, money and ideas

| Piece | What it does | Where |
| --- | --- | --- |
| Capture door | Telegram bot for text and voice notes (voice is transcribed locally with faster-whisper; the audio is kept) | `lifepilot/bot.py` |
| Capture router | Splits a dump into tasks, payments, ideas and notes; pulls out due dates, amounts, merchants, estimates, and a *why* for each. Rules work offline for free; Claude or a local Ollama model can be switched on, with automatic fallback to rules | `lifepilot/router/` |
| Life ledger | One append-only SQLite event log (updates and deletes are blocked by triggers). Tasks, payments, ideas etc. are views rebuilt from events, so `rebuild` can always recreate them | `lifepilot/ledger.py` |
| Focus Pilot | Ranks open tasks by deadline slack, priority, snoozes and quick wins; picks the one next best task; learns your estimate multiplier from timed tasks; breadcrumbs | `agents/focus.py` |
| Money Agent | Logs payments, dedupes by UPI reference (or same amount + account within 3 min), learns merchants once ("Arjun is food" → never asks again), summaries by day/week/month | `agents/money.py` |
| Idea Muse | Keeps ideas word for word, links related ones, search | `agents/muse.py` |
| Chief of staff | The only agent that may interrupt. Speaks up about a deadline while there's still time to act: plan for it, it's getting tight, now or never, and once after it was due. Each step comes once, louder than the last (silent note → chime → voice note → call-style ring), within your quiet hours and a daily budget. What happens at its time, like a class, comes an hour and ten minutes ahead instead | `agents/chief.py` |
| Practice mode | `SHADOW_MODE=true`, or "turn on practice mode": the chief only writes down what it would have said. You grade that with 👍/👎; `/trust` shows each agent's score | `agents/chief.py` |
| Night debrief | Every night at `DEBRIEF_TIME`: done, overdue, coming up, money today, the money minute (label buttons), ideas, predictions to grade | `core.py` |

### Focus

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

### The server

| Piece | What it does | Where |
| --- | --- | --- |
| Typed commands | Every change from outside the core goes through a typed command (`add_task`, `start_task`, `extend_timebox`, `move_task`, `complete_task`, `drop_task`, `log_payment`, `label_payment`, `capture_idea`, `schedule_followup`, ...). Each has a JSON schema, so the voice and chat models can call them as tools. Each is recorded as `command.received` with the door it came through and the words that led to it, and every event it writes points back to that, so `/v1/why/<event>` traces a change back to what you said. Dropping a task needs `confirm: true` | `lifepilot/commands.py` |
| Server | `python -m lifepilot serve`: FastAPI under `/v1` with a bearer token, the heartbeat, and the Telegram door in one process | `lifepilot/server.py` |
| Heartbeat | One scheduler for every door: focus tether, chief check-ins, follow-ups you agreed to, the night debrief. Every delivered notice is logged, so an offline phone can catch up from `/v1/notices` | `lifepilot/scheduler.py` |
| Follow-ups | "Check back at 6 about the assignment" is a ledger event the heartbeat fires once | `commands.py`, `ledger.py` |
| Baseline | Forgotten and late tasks, median overrun, prediction grades, auto-categorised payments and revived ideas over any window: `python -m lifepilot metrics 7` or `/v1/metrics` | `lifepilot/metrics.py` |
| Checkup | "Is everything working?" or `python -m lifepilot checkup`: tries the voice, the chat model, the web search, the weather, the line to your phone, the disk and each connected app, all at the same time, and says what helps with whatever doesn't work | `lifepilot/checkup.py` |
| Nightly copy | The heartbeat copies the ledger to `backups` once a day, makes sure the copy can be read, and keeps the last seven. A damaged ledger never pushes out a good copy | `lifepilot/backup.py` |
| Docker | `docker compose up -d` on any always-on Linux box; data in a volume; `backup` command | `Dockerfile`, `docs/deploy.md` |

### Talking

| Piece | What it does | Where |
| --- | --- | --- |
| Voice | A Pipecat pipeline with Gemini Live, which hears and speaks directly. Keeps what you say while it connects, so you can start at once. When the line to Google breaks it gets back in by itself, tells the model where you were, and hands over what you said meanwhile. A second voice model goes on with the talk when the first is at its free limit or keeps failing. When it's the line between you and the laptop, the phone or the page dials again by itself for half a minute and says which talk it lost (`again` in `POST /v1/talk`) | `lifepilot/voice/concierge.py`, `voice/models.py`, `TalkService.kt`, `talk.html` |
| The talk | What was heard and said, which steps may run, and what the screen shows. A step that needs a yes runs only after you answered its question in the same talk, and what runs is what the question described. What comes in after you've hung up is sent to you as a message | `lifepilot/voice/talk.py` |
| Briefing | What it knows as a talk starts: your running task, today's plan, spending, the weather, memories and the last messages | `lifepilot/voice/brief.py` |
| Everything else | The voice model gets the tools a talk needs most, plus `anything_else`, which hands the request to the chat model with all of them | `lifepilot/voice/talk.py` |
| Your phone or browser | Steps such as opening an app travel to the device you're talking through, which does them with its own permissions and answers in words | `lifepilot/phone.py`, `PhoneActions.kt` |
| Calls | `call.offered/answered/declined/missed/ended/rated` in the log, with the transcript, which is written down as the talk goes, so a crash doesn't lose it. An unanswered ring stops after 60 seconds. A call of its own that breaks before you could say a word counts as missed, so it rings again if it matters, or leaves a note. A talk you start within two minutes of a broken one goes on from there | `lifepilot/calls.py`, `lifepilot/voice/brief.py` |
| Reaching the phone | The app keeps one question open (`GET /v1/reach`), answered the moment there's a notice or a call. The answer also carries what's planned for two days, and the phone sets its own alarms for that, so it comes with the laptop asleep too. Both ways carry the same key, and whichever is second is dropped | `lifepilot/reach.py`, `Reach.kt`, `Alarms.kt` |
| Push | Optional: the same through Firebase, with only a call id and a reason | `lifepilot/calls.py`, `PushService.kt` |
| Quiet | "Don't disturb me until five." Nothing of its own, reminders without a sound, and one message afterwards with what came in | `lifepilot/quiet.py`, `Quiet.kt` |
| "Hey Jarvis" | A small model that listens on the phone itself | `WakeWord.kt`, `Features.kt` |

### Apps and other agents

| Piece | What it does | Where |
| --- | --- | --- |
| Connections | What's connected and how each may be used. The list is in the log; sign-ins and keys are only in `data/connections` | `lifepilot/connections/__init__.py` |
| Helper | One request to one app: a small model run that sees only that app's tools, so a hundred tools never crowd a talk | `lifepilot/connections/helper.py` |
| Risk | Sorts every tool of an app into look, change, ask first and never | `lifepilot/connections/risk.py` |
| Desk | Work handed to other agents, up to three at once, each on its own thread | `lifepilot/connections/desk.py`, `agents.py`, `a2a.py` |

### Looking things up

| Piece | What it does | Where |
| --- | --- | --- |
| Web search | Asks a search service that needs no key, and the next one when that has had enough. Reads whatever shape they answer in | `lifepilot/search.py` |
| Page reader and browser | Read and use public pages, only through the gate below | `lifepilot/web.py`, `browser.py` |
| Weather | Forecasts from Open-Meteo, for a town it was told | `lifepilot/weather.py` |
| Without a model | Everyday requests by their wording, for when no model answers | `lifepilot/basics.py` |

## Rules and approvals

Every change goes through a rules layer (`lifepilot/policy.py`) before it happens. For each command,
for you and for the assistant, it is **do**, **ask** or **never**:

* You can do anything directly; dropping a task still asks you to confirm.
* The assistant does everyday things (add, start, move, log) and asks before marking work done,
  dropping it or changing a rule. On a call it asks you there and then; in the background it
  leaves an approval card (`GET /v1/approvals`) with a recommendation: allow once, always, or deny.
* Your own words can be the yes: "I finished the essay" or "ask me before you move a task" needs no second one
  (`Policy.said_so`). That goes for a few plain wordings of those two only, never for dropping or deleting.
* Never: moving money. No rule or approval can lift it.
* Standing rules: say "from now on you can mark things done without asking" on a call, or use
  `PUT /v1/rules`. `GET /v1/rules` shows the whole table.

## Other people's words

What you say is an instruction. What a web page, an email, a notification, a text you share, an app or another agent says
isn't. The models are told so, but a model can be fooled, so two parts don't depend on it:

**The trust check** (`lifepilot/trust.py`). Each conversation keeps track of what you said in it, and of whether it has
read anything other people wrote. Once it has, a few steps have to come from you. It opens addresses that you gave, that
a search found or that it came across, but not one put together from anything else, which could carry something about you
to whoever suggested it. The same goes for what it types into a page. What lasts or goes further needs to be what you
said: memories, rules, routines, calls, what an app may do, and work for other agents or the background. Anything else
it asks you about first, and shows you all of it. With nobody there to ask, it leaves the address alone, and the rest
becomes an approval card.

**The gate** (`lifepilot/gate.py`). LifePilot's browser and page reader don't go out by themselves. They go through a
small proxy on the same computer that looks each name up, refuses whatever is on your own network (this computer, the
router, your other Tailscale devices) and connects to exactly the address it checked. So no redirect, picture, script or
web socket on a page leads into your home.

An app is read by a helper that has only that app's tools ([connections](connections.md#what-it-may-do-there)), so text in
it can't reach the rest of LifePilot.

## The API

All `/v1` routes need `Authorization: Bearer <LIFEPILOT_API_TOKEN>`. `/openapi.json` describes them for tools that read
OpenAPI.

| Route | |
| --- | --- |
| `GET /health` | up, version, practice mode (no token needed) |
| `POST /v1/capture` | route a brain dump, like a Telegram message |
| `GET /v1/commands` | tool definitions for every command |
| `POST /v1/commands/{name}` | run one: `{"args": {...}, "utterance": "...", "source": "app"}` |
| `GET /v1/now` | running task, next best task, interruption budget, quiet hours |
| `GET /v1/tasks` · `/v1/plan` · `/v1/money?period=week` · `/v1/debrief` | views |
| `GET /v1/notices?after=ID` | what LifePilot sent you since a notice id |
| `GET /v1/metrics?days=7` | how it's going: forgotten and late tasks, overruns, grades |
| `GET /v1/home` | the home screen: what matters now, and things to say |
| `POST /v1/talk` | start a talk; then `POST`/`PATCH /v1/calls/{id}/webrtc` carries the sound |
| `GET /v1/calls` · `/v1/calls/pending` · `POST /v1/calls/{id}/decline` · `/rate` | calls from LifePilot |
| `POST /v1/chat` · `GET /v1/thread` · `/v1/search?q=` | the conversation |
| `GET /v1/connections` | connected apps and agents, and what else could be ([connections.md](connections.md)) |
| `GET /v1/approvals` · `/v1/rules` | what waits for your yes, and your standing rules |
| `GET /v1/reach` · `POST`/`GET /v1/devices` | how the phone app hears of notices, calls and what's planned |
| `POST /v1/pair` | the token, for a device that's plainly yours ([laptop-server.md](laptop-server.md#who-gets-in)) |
| `GET /v1/events?after=ID` · `/v1/why/{event_id}` | the raw ledger, and the cause chain behind an event |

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

## What came when

The [changelog](../CHANGELOG.md) has every version. The order was: capture and the log (0.1), focus (0.2), one server
for every door (0.3), calls (0.4), and with 0.7 one conversation, routines, memory, money, background jobs, other apps
and agents, and talking as the main way in. Next would be a listing on Google Play.
