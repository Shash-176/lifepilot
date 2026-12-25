# One conversation

LifePilot keeps one running thread with you, whichever door you use:

| What | How it gets into the thread |
| --- | --- |
| What you type on `/chat`, in a talk, in Telegram, or with `python -m lifepilot chat "…"` | `message.posted` (role you) |
| LifePilot's answers | `message.posted` (role assistant), with the tools it used |
| Nudges, follow-ups, the debrief | every `notice.sent` |
| "I need your OK first" cards | every `approval.requested`; the chat page and Telegram show the buttons |
| Talks and calls | every answered `call.ended`, with the transcript |

The thread is a view built from the ledger (table `messages`, search index `messages_fts`), so it
rebuilds like everything else and needs no separate storage.

## How a reply works

1. Your message is recorded.
2. The model gets: who it is and how to behave, the facts of right now (running task, the next five
   tasks, today's plan, spending, waiting approvals), the last 24 thread entries, and every command as
   a tool, including `search_history`.
3. It may call tools for up to six rounds. Each call goes through `Commands.run`, so the rules and
   approvals apply: it can't move money, dropping work needs your yes, and so does marking it done unless you
   just said that it is.
4. A yes counts only right after LifePilot asked for it, and only for the command it asked about. The
   model can't confirm on your behalf. If it asked in its own words before it picked the command ("Drop the gym task?"),
   your yes counts for that task, and it isn't asked for again.
5. The answer is recorded with which tools ran.

Calls read the latest thread entries when they start, so a call knows what you typed before it.

## The model

| `LIFEPILOT_CHAT` | Model | Cost |
| --- | --- | --- |
| `auto` (default) | Gemini when `GOOGLE_API_KEY` is set, else none | free tier; paid, about ₹150 a month at 30 messages a day |
| `gemini` | `LIFEPILOT_CHAT_MODEL`, default `gemini-3.1-flash-lite`; `gemini-3.5-flash-lite` stands in for it | as above |
| `claude` | `LIFEPILOT_CHAT_MODEL`, default `LIFEPILOT_CLAUDE_MODEL` | needs a paid Anthropic key |
| `ollama` | `LIFEPILOT_CHAT_MODEL`, default `OLLAMA_MODEL` | free, local; see local-models.md |
| `off` | none | free |

On Gemini's free tier Google may use what you send to improve its products, and people may read it.
The paid tier doesn't. If that matters for something, set `LIFEPILOT_CHAT=off` or use Ollama.

Google counts its free limits for each model on its own. When the first has none left, is overloaded or has been retired,
the second answers, in the middle of a reply too, and the first gets its turn back when its limit starts again (the
limit of the day at midnight in California).

When no model answers (offline, every limit used up, a key that isn't accepted), LifePilot says why and does what it can by
itself: your list, reminders, calls, alarms and timers, quiet, routines at a time, payments and spending, the weather,
the calendar, a web search, and what the app does on your phone ([basics.py](../lifepilot/basics.py) has the wordings). It
says so when something needs a model, and doesn't guess. Things you tell it ("spent 240 on lunch, essay due friday")
are sorted by the rules router as always.

## Pairing a browser

Devices on your own Tailscale account need no pairing ([who gets in](laptop-server.md#who-gets-in)). For any other browser,

    python -m lifepilot pair          # or scripts\windows\pair-phone.ps1

opens a page with a QR code for `<your server>/talk#token=<token>`. Scan it with the phone camera while
Tailscale is on. The part after `#` never leaves the phone: the page saves the token and clears it
from the address bar. The page is deleted when you press Enter. `--ascii` prints the code in the
terminal instead.

## API

* `POST /v1/chat` `{"text": "...", "door": "web"}` → the new entries, yours first.
* `GET /v1/chat` → which model answers.
* `GET /v1/thread?before=ID&after=ID&limit=50` → entries, oldest first.
* `GET /v1/search?q=words` → matches from the thread, tasks, ideas, notes and payments.
