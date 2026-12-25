# Changelog

LifePilot is built phase by phase. Each phase is a minor version, tagged in git (`v0.1.0`, `v0.2.0`, …),
and each ships something usable on its own. Version 1.0 is the first one you'd use every day for all four problems.

## v0.7.0 — Just talk
Talking is now the main way to use LifePilot, on the phone and in the browser, and it can work in your other apps and
with other AI agents.

**Talking**
* One screen with one button. Captions of both sides, what it's doing while it works, and cards for lists, links and
  questions. Type instead if you can't talk. See [docs/talking.md](docs/talking.md).
* You can speak the moment you tap: what you say while it connects is kept. It keeps talking while a slow step runs and
  tells you when a job finishes, in the middle of a talk too.
* A step that needs your yes runs only after LifePilot asked for it out loud (or on a card) and you answered, and what
  runs is what the question described.
* What you've just said yourself needs no second yes: "I finished the essay" ticks it off, "ask me before you move a task"
  sets that rule. "No, it isn't done" puts a task back on the list. Nor is a yes asked for twice when the model asked by
  itself first ("Drop the gym task?" "Yes, drop it.").
* Who won, what it costs, what's new: it looks up what may have changed, also when it thinks it knows.
* A brain dump keeps every piece, however you string them together. An idea or a remark after a payment used to get lost.
* The voice model gets the tools a talk needs most. `anything_else` passes the rest to the chat model.
* The weather, now or for a day in the next two weeks, from Open-Meteo.com (free, no key). It asks once where you live.
* Web search works with a free Gemini key: it goes through search services that need none. Google leaves its own search out
  of free keys, so it's now the choice for a paid one (`LIFEPILOT_SEARCH=google`).

**When Google doesn't answer**
* A second free model takes over when the first has used up its limit, is overloaded or has been retired. So does a second
  voice, in the middle of a talk, and it knows what was said so far. The first one is now Gemini 4 Live: Google sets free
  keys no limit for the day there. With Gemini Live 1 it's 20 talks.
* When LifePilot calls you and the line to Google breaks before its first word, it still says why it called.
* It says what's wrong in plain words: offline, a limit, a key that isn't accepted.
* Everyday requests still work without any model: your list, reminders, calls, quiet, spending, the weather, a web search.
  A question it can't answer is said to be one. It used to become a task.
* An empty answer from the model is asked for again. It used to be shown as "Done.", with nothing done.

**When the line breaks**
* A talk survives it and goes on where you were. If the line to Google breaks, LifePilot keeps what you say meanwhile and
  gets back in within a second or two. If it's the one between you and the laptop, the phone or the page dials again by
  itself for half a minute, also when the laptop slept for a moment or restarted. If it can't be had back, it says why.
* After that, tapping the ring within two minutes still picks the talk up, on that device or another.
* A call from LifePilot that breaks before you could say a word counts as missed: it rings again if it matters.
* "Message me when you have it, bye." What was still being looked up or done when you hung up comes as a message. It used to
  be lost.
* Another app that doesn't answer is said to be the trouble. When a change may have gone through all the same, LifePilot
  says that it can't tell, so it isn't made twice.

**Other apps and agents** ([docs/connections.md](docs/connections.md))
* Connect Notion, Todoist, Canva, Linear, GitHub, Zapier, Hugging Face, DeepWiki, or any app with an MCP server, by
  saying so or on the new Apps page. You sign in on the app's own page. `use_app` then does what you ask there.
* An app that only lets in assistants registered with it, such as Canva, shows how you do that, and takes the client ID and
  secret it gives you.
* Looking things up and changing your own things runs. Sending, sharing and deleting asks first. Moving money never
  runs. Each app can be set to ask before any change, or only to look.
* Give a task to Claude, ChatGPT Codex, Antigravity, or any agent that speaks A2A, with `ask_agent`. A quick answer
  comes back at once; a longer one is told when it's in.
* Google Calendar and Gmail can be connected from the Apps page, also on the phone, with no restart.
* Apps from before 2025's version of the MCP standard connect too. An address that isn't an app's is said and not kept.

**The phone app, 0.7.0** ([docs/android.md](docs/android.md))
* Opens on the ring, with a few things that matter now and things to say.
* Does things on the phone: open apps and links, call, write WhatsApp messages and texts (you tap send), alarms and
  timers, music, volume, vibrate, torch, directions, settings pages, reading out notifications and answering them.
* "Hey Jarvis", heard by a small model on the phone itself. Also: the assistant button, a quick settings tile and a
  home screen widget.
* Settings with one button per permission. Bank alerts moved there. A notice of the open-source work inside.
* Two versions. In India and some other countries, Google blocks a downloaded app that can read texts or notifications. The
  standard version can't, so it installs with a tap. The full one also reads notifications and bank texts, and is installed
  from a computer ([how](docs/android.md#two-versions)).
* Share a message, a page or a bank's text from any app to LifePilot, and say what to do with it. What it says is never taken
  for something you said.
* A talk starts after the phone restarted, too. Android 15 and newer refuse the microphone to what began with the phone, so
  LifePilot makes way for a fresh start of itself.
* Talks you start are no longer phone calls to Android: they quiet your music and give it back.
* When it can't find a name ("Maria"), it suggests the contacts that sound like it ("Riya").
* A third of the size, and much faster: it's now a release build.

**Reaching your phone** ([how it works](docs/android.md#how-it-reaches-your-phone))
* Reminders, questions and calls arrive the minute they're due while the app is closed, with no Firebase key. The app keeps
  one question open to your laptop instead.
* With the laptop asleep the phone reminds you and rings by itself, from what's planned for the next two days, also after it
  restarted. Nothing comes twice. This replaces the backup alarms.
* Buttons under a notification: Done, Later, In 10 minutes, Reply, Yes, No, Call back.
* A missed call you asked for, or one about a deadline that can't wait, rings once more a few minutes later. After that a
  note says what it was about.

**When it speaks up**
* `SHADOW_MODE`, the practice mode in which it only writes down what it would have said, is now off unless you turn it on.
  Where it's on, "turn off practice mode" ends it.
* About a deadline it speaks up while there's still time to act on it, each step once and each louder than the last. It
  used to repeat itself, or come too late to be of use. What's due early tomorrow comes up the evening before.
* Something that happens at its time, like a class, comes an hour and again ten minutes ahead.
* "Don't disturb me until five": nothing of its own until then, reminders without a sound, only a call you asked for rings,
  and one message afterwards with what came in. The phone's own Do Not Disturb can go along with it.

**Other people's words** ([how it works](docs/how-it-works.md#other-peoples-words))
* Once it has read a page, an email or a message, it checks with you before it opens an address that isn't from you or a
  search, and before it remembers, schedules or hands on something you didn't say. A page can't give the orders, even when
  the model falls for it.
* LifePilot's browser and page reader can't be led into your home network any more. A redirect or a web socket could.
* Its browser asks before it sends a form, signs up or books, and shows everything that's filled in. It leaves pay and
  order buttons to you.
* Its browser follows links that open a new page, picks from dropdowns, keeps a page for each conversation, and gives up on
  a page that hangs.
* A page that only answers a browser, or is empty without its scripts, is now read by LifePilot's own browser.
* A link in a saved result shows which site it leads to, whatever its text says.
* A bank alert counts only from a name or a short number, as banks send them. "Money credited" from an ordinary phone number
  is a well-known trick.
* Meetings you declined no longer count as busy, and an invitation you haven't answered is listed as that.

**Getting in**
* Devices signed in to your own Tailscale account, and a browser on the laptop itself, get in without the token.
  `LIFEPILOT_TRUST_MY_DEVICES=false` turns that off.
* The QR code now opens the talk page.
* The app asks to be let in only at an address that Tailscale leads to, and a link that wants to connect it to another
  LifePilot says what that would mean.
* Other accounts on the same computer can't open the `data` folder or `.env` any more. FastAPI's `/docs` page is gone, because
  it ran another company's script where your token is kept.

**Checked like an assistant**
* "Is everything working?" LifePilot tries its voice, the AI model, the web search, the weather, the line to your phone and
  each connected app, and says what needs a look and what helps. `python -m lifepilot checkup` does the same, and an update
  on the laptop ends with it.
* `python -m exam`: 52 everyday requests, typed and spoken, put to your real models. Each gets a made-up person, day and
  phone, and is marked on what it changed, not only on what it said. `--rehearse` runs it without a model.

**Your data**
* All it knows is copied every night, and the last seven copies are kept in `data/backups`
  ([how to go back to one](docs/laptop-server.md#a-copy-every-night)).

**Fixes**
* Times as people say them: "at 7", "tomorrow 11:00", "half past five", "by the 28th", "in twenty minutes", "saade paanch
  baje". A clock time was sometimes read as the end of the day. "Don't disturb me until 5", said in the morning, is until
  5 pm, also when the model takes it for 5 am.
* A plain "yes" does exactly what the question described.
* When the model fails halfway, the answer is what was already done. It used to start over, and could log a payment twice.
* The app's pages no longer slip under the status and navigation bars on Android 15.
* The app says so when it's your phone that's offline, and a page that stops working can be opened again.
* Background jobs, and answers from other agents, also run and arrive when only the Telegram bot is running.
* A wrong token is noticed when you type it, not later.

### Also new since 0.4: one conversation, routines, memory, money and jobs
* One thread for everything: chat messages, notices, approval cards and call summaries (`messages`
  view with full-text search, projection version 6).
* `/chat` page, `POST /v1/chat`, `GET /v1/thread`, `GET /v1/search`; Telegram free text joins the
  same conversation when a model is configured.
* Chat models behind one interface: Gemini (default when `GOOGLE_API_KEY` is set), Claude, Ollama, or
  none. A yes counts only right after LifePilot asked for it.
* `search_history` command, usable from chat and calls; calls start with the latest thread entries.
* `python -m lifepilot pair`: a QR code that opens the chat on your phone with the token filled in.
* `scripts/windows/update-server.ps1`: pull, install new packages, restart.
* Approvals for tasks that are already closed now expire instead of failing when answered.
* Routines: reminders, calls, check-ins (the assistant works on its own with its tools), a morning brief
  and a weekly review, on a time, an interval in a window, or once. Starting routines: morning brief,
  afternoon check-in, weekly review. Commands `create_routine`, `remind_me`, `change_routine`,
  `delete_routine`, `list_routines`, `morning_brief`, `weekly_review`; `GET /v1/routines`.
* Memory: `remember`, `update_memory`, `forget`, `list_memories`; memories go into every chat and call;
  `/chat` has Memory and Routines panels; `/v1/memories` API.
* Google Calendar and Gmail: `calendar_agenda`, `find_free_time`, `add_event`, `delete_event`,
  `check_inbox`, `read_email`, `draft_email` (drafts only, never sends); calendar in the morning brief,
  the chat and calls; the planner subtracts meetings from the time you have; `google-connect` CLI.
  Tools needing Google are offered only once it's connected.
* Finance: import bank statements (CSV) with a preview and undo, read bank messages (`POST /v1/finance/sms`),
  one payment stays one payment across feeds, monthly budgets with alerts at 80% and 100%, recurring and
  unusual payments, month comparison, and a `/money` page. Commands `money_insights`, `recurring_payments`,
  `set_budget`, `clear_budget`, `exclude_payment`, `same_payment`; `python -m lifepilot import FILE`.
* Android app 0.6.0: an *Open chat, memory and routines* screen (the server's chat page, with native calls),
  and opt-in bank alerts: payment texts are sent as they arrive, with a 60-day catch-up. Only alerts leave the
  phone; one-time codes never do. The server ignores a message it has already seen.
* Merchant names match whole words, so "Coca Cola" is no longer a cab ride.
* Background jobs: `start_job`, `list_jobs`, `cancel_job`; outputs (`save_output`, `list_outputs`,
  `read_output`, Outputs panel); `web_search` (Gemini with Google Search, suggestions shown) and
  `read_webpage` (public addresses only); `/v1/jobs`, `/v1/outputs`.
* The laptop browser: `browser_open`, `browser_click`, `browser_type`, `browser_back` drive a separate,
  signed-out Edge (Windows) or Chromium profile; public addresses only, no password/card/OTP typing,
  no downloads; closes when idle.
* Extras: calls ring an open chat page (sound, notification, Answer/Decline) when no phone is set up;
  distraction nudges from ActivityWatch (`DISTRACTIONS`, `DISTRACTION_MIN`); an evening wrap-up call
  routine that rings only when something due today is open; calls may resurface a related old idea;
  `LIFEPILOT_LANGUAGE` (auto, english, hindi, hinglish).
* Tests run in an empty folder, so a real data/ folder is never touched.
* Calls start talking as soon as you connect (they were silent), connect 5 seconds faster, and a tool
  call the voice model repeats runs once.

## v0.4.0 — First ring
LifePilot can call you, and you can call it.
- Android app (`android/`, Kotlin + Compose, Apache-2.0): CallStyle incoming-call notification with
  full-screen ring, Core-Telecom call registration, microphone foreground service, WebRTC voice,
  mute and speaker, a talk button, and a worth-it rating after each call.
- Push rings through Firebase Cloud Messaging (optional); waiting calls are picked up when the app opens.
- Backup alarms on the phone for agreed follow-ups, used only when the server can't be reached.
- Voice concierge (`lifepilot/voice/`): Pipecat + Gemini Live, briefed with your running task, plan,
  overflow and spending, using the typed commands as tools; it can end the call itself.
- Calls in the ledger (offered, answered, declined, missed, ended with transcript, rated) and in metrics.
- `/call` browser test phone, device registration, call and follow-up routes.
- Docker image includes calls and push; compose uses host networking for call audio.

## v0.3.0 — Spine
The first step of the voice-first roadmap: everything the phone app and the voice concierge will need.
- Typed commands (`lifepilot/commands.py`): 18 commands with JSON schemas, usable as model tools.
  Each is recorded as `command.received` with its door and the words behind it; every event it writes
  points back to it. Destructive commands need confirmation.
- API server (`python -m lifepilot serve`): FastAPI under `/v1`, bearer-token auth, cause-chain lookup.
- One heartbeat for every door (`lifepilot/scheduler.py`): tether, chief, follow-ups, debrief. Notices are
  logged so a phone can catch up. The Telegram bot now uses it too.
- Follow-ups: "check back at 6" is a ledger event fired once by the heartbeat.
- Shadow-mode baseline metrics (`metrics` command, `/v1/metrics`).
- Docker image, compose file, deploy guide for an always-on server, and a safe `backup` command.
- Agents accept an actor and a cause, so changes made on someone's behalf stay explainable.
- Licensed AGPL-3.0-or-later (server); the Android app will be Apache-2.0.

## v0.2.0 — Phase 2: Focus Pilot
- Timeboxes: start, pause, resume, extend; time worked adds up across sessions.
- Focus tether: soft chime → banner → voice note → call-style ring, tight when a deadline waits, patient when not, capped in quiet hours.
- Breadcrumbs asked on every pause or switch, read back when you return.
- Day planner (`/plan`) and overflow negotiation: proposes what to move to tomorrow, you choose.
- ActivityWatch feed and the deep-work shield (low-stakes pings wait for your next break).
- Estimate multiplier learned per kind of task.
- Optional spoken voice notes with Piper.
- Debrief shows focused minutes and median overrun.
- Views are rebuilt from the ledger automatically when their shape changes.

## v0.1.0 — Phase 1: Foundations
- Telegram capture door for text and voice notes (local speech-to-text).
- Capture router: rules (offline), Claude, or a local Ollama model, with fallback to rules.
- Append-only life ledger in SQLite with rebuildable views.
- Focus Pilot ranking, Money Agent with UPI-reference dedupe and merchant memory, Idea Muse, Chief of staff, Coach.
- Night debrief, money minute, shadow mode with grading and trust scores.

## Planned
- A listing on Google Play, so the app updates by itself and Android doesn't restrict its settings.
- Real phone calls as a fallback for what can't wait, when the phone has no internet.
- v1.0.0 — the first version you'd use every day for tasks, money, ideas and focus alike.
