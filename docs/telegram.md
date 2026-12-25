# Telegram

Telegram is a second way to reach LifePilot: type or send a voice note, and get reminders, buttons and answers there.
It's the same conversation as talking and the chat page.

## Set it up

1. In Telegram, open **@BotFather**, send `/newbot`, pick a name, and put the token it gives you into `.env` as
   `TELEGRAM_BOT_TOKEN`.
2. Restart LifePilot, open your new bot and send it anything. It replies with your Telegram user id.
3. Put that number into `.env` as `TELEGRAM_USER_ID` and restart LifePilot again. From then on the bot listens only to
   you.

The server runs the bot itself. Voice notes are written out on your own computer, which needs
`pip install -e ".[voice]"`.

## Commands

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

## Without the server

`python -m lifepilot bot` runs only the Telegram bot, for example to try LifePilot on a PC:

```powershell
python -m venv .venv
.venv\Scripts\activate
pip install -e ".[all]"          # or just: pip install -e .   (rules only, no voice notes)
copy .env.example .env
python -m lifepilot bot
```

One bot token can be used by one process at a time, so stop this before the server uses it.

## In a terminal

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

## Extras that also work here

**ActivityWatch.** Install it from https://activitywatch.net and leave it running. LifePilot reads `http://localhost:5600`
on its own; `/status` shows what it sees. Without it everything still works, just without the shield.

**Spoken voice notes.** Install Piper (https://github.com/rhasspy/piper) and ffmpeg, download a voice, and set `PIPER_MODEL`
to its `.onnx` file.

**Sorting what you send.** Rules sort your messages for free and offline. To use a model instead, set
`LIFEPILOT_ROUTER=claude` with `ANTHROPIC_API_KEY` (and `pip install -e ".[claude]"`), or `LIFEPILOT_ROUTER=ollama` with
a local model ([local-models.md](local-models.md)). If the model can't be reached, the rules take over.
