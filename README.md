# LifePilot

A personal assistant you talk to. Tap the ring on your phone, or say "Hey Jarvis", and say what you need. LifePilot
runs your day, uses your apps, hands bigger work to other AI agents, and calls you when something matters. It runs on
your own computer, and what it knows about you stays there.

> "What should I do next?"
> "Do I need an umbrella tomorrow?"
> "Tell Riya I'm running ten minutes late."
> "Find me an hour for the assignment before dinner, and move whatever doesn't fit."
> "Add milk to my shopping list in Todoist."
> "Ask Claude to compare these two laptops, and tell me when it's done."
> "How much did I spend on food this month?"
> "Every weekday at 9, call me to plan the day."

## What it does

| | |
| --- | --- |
| **Talks** | One big button, live captions, and an answer in a sentence or two. You can start speaking the moment you tap, interrupt it, or type instead. English, Hindi or Hinglish. [More](docs/talking.md) |
| **Uses your phone** | Opens apps, calls people, writes WhatsApp messages and texts, sets alarms, plays music, starts directions, reads out and answers notifications. [More](docs/talking.md#on-your-phone) |
| **Uses your apps** | Notion, Todoist, Canva, GitHub, Zapier and others, once you sign in to them. Google Calendar and Gmail too. [More](docs/connections.md) |
| **Works with other agents** | Gives a whole task to Claude, ChatGPT Codex, Antigravity or any agent that speaks A2A, and tells you when it's back. [More](docs/connections.md#other-agents) |
| **Runs your day** | Tasks from whatever you say, one next best task, timeboxes, a plan that fits the time you have, and the weather. [More](docs/how-it-works.md) |
| **Calls you** | Rings your phone like a person would, when a deadline is slipping or at a time you agreed. [More](docs/android.md) |
| **Does things on a schedule** | A morning brief, an evening wrap-up, a weekly review, and any routine you ask for. [More](docs/routines.md) |
| **Works in the background** | Research, plans and drafts, with web search and its own browser. The result lands in Outputs. [More](docs/jobs.md) |
| **Watches your money** | Bank alerts and statements, budgets, subscriptions and what stands out. It never moves money. [More](docs/money.md) |
| **Remembers** | People, preferences and goals you mention, which you can read, change or delete. [More](docs/memory.md) |

## Set it up

Everything here is free. You need a Windows laptop (or any Linux machine) that stays on, and an Android phone.

1. **The laptop.** [One PowerShell script](docs/laptop-server.md) installs LifePilot, starts it with Windows, and
   makes it reachable from your phone through Tailscale. On Linux, [use Docker](docs/deploy.md).
2. **The voice.** Get a free Gemini key at <https://aistudio.google.com/apikey> and put it in `.env` as
   `GOOGLE_API_KEY`. On the free tier Google may use what you say to improve its products.
3. **The phone.** Install [the app](docs/android.md), open it with Tailscale on, enter your laptop's address, and tap
   the ring. A browser works too: open your laptop's address on any of your devices.
4. **Your apps.** Say "connect my Notion", or open **Apps**.
5. **A check.** Ask "Is everything working?" It tries all of the above and says what still needs a look.

## What it does by itself, and what needs your yes

* It looks things up, and adds or changes your own things, when you ask.
* It asks first before anything reaches other people, is deleted, or is hard to undo. Your yes covers exactly what it
  described, and nothing else can say it for you: not an email, a web page, or another agent.
* It never moves money and never types passwords, card numbers or one-time codes.
* To change this, just say so: "from now on, ask me before you move a task".

Everything it does is written to a log on your computer, with what you said that led to it.

## Guides

[Talking to it](docs/talking.md) · [The Android app](docs/android.md) · [Apps and other agents](docs/connections.md) ·
[Google Calendar and Gmail](docs/google.md) · [Money](docs/money.md) · [Routines](docs/routines.md) ·
[Background jobs](docs/jobs.md) · [Memory](docs/memory.md) · [One conversation](docs/conversation.md) ·
[Your laptop as the server](docs/laptop-server.md) · [A Linux server](docs/deploy.md) ·
[Telegram](docs/telegram.md) · [Local models](docs/local-models.md) · [How it works inside](docs/how-it-works.md)

## Settings

They live in `.env`, next to this file. [.env.example](.env.example) lists all of them, with what each is for. The ones
people change most:

| Key | Default | |
| --- | --- | --- |
| `GOOGLE_API_KEY` | | the voice and the chat |
| `LIFEPILOT_USER_NAME` | | what it calls you |
| `LIFEPILOT_LANGUAGE` | `auto` | `auto` follows you; or `english`, `hindi`, `hinglish` |
| `LIFEPILOT_VOICE` | `Charon` | another Gemini Live voice |
| `SHADOW_MODE` | `false` | `true` is practice: its own suggestions are only written down, for you to grade. Reminders and routines still come. "Turn off practice mode" ends it |
| `QUIET_START` / `QUIET_END` | `23:00` / `07:30` | only a deadline at real risk breaks through |
| `INTERRUPTION_BUDGET` | `4` | how many times a day it may start by itself |
| `DEBRIEF_TIME`, `DAY_END` | `22:00` | the night debrief, and when planning stops |
| `LIFEPILOT_CHAT` | `auto` | the chat's model: `auto`, `gemini`, `claude`, `ollama` or `off` |
| `LIFEPILOT_TRUST_MY_DEVICES` | `true` | your own Tailscale devices get in without the token |

## Licence

The server and everything else here is [AGPL-3.0-or-later](LICENSE), except the Android app in `android/`, which is
[Apache-2.0](android/LICENSE). [LICENSING.md](LICENSING.md) says why. The weather comes from
[Open-Meteo.com](https://open-meteo.com/) under CC BY 4.0.

## Tests

```
pip install -e ".[dev]"
pytest
cd android && ./gradlew testStandardDebugUnitTest testFullDebugUnitTest
```

`python -m exam` puts 52 everyday requests to your real models, each with a made-up person, day and phone, and marks what
came of them. `--aloud` speaks them. `--rehearse` runs it without a model.
