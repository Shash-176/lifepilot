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
   approvals apply: it can't move money, and marking work done or dropping it needs your yes.
4. A yes counts only right after LifePilot asked for it, and only for the command it asked about. The
   model can't confirm on your behalf.
5. The answer is recorded with which tools ran.

Calls read the latest thread entries when they start, so a call knows what you typed before it.

## The model

| `LIFEPILOT_CHAT` | Model | Cost |
| --- | --- | --- |
| `auto` (default) | Gemini when `GOOGLE_API_KEY` is set, else none | free tier; paid, about ₹150 a month at 30 messages a day |
| `gemini` | `LIFEPILOT_CHAT_MODEL`, default `gemini-3.1-flash-lite` | as above |
| `claude` | `LIFEPILOT_CHAT_MODEL`, default `LIFEPILOT_CLAUDE_MODEL` | needs a paid Anthropic key |
| `ollama` | `LIFEPILOT_CHAT_MODEL`, default `OLLAMA_MODEL` | free, local; see local-models.md |
| `off` | none | free |

On Gemini's free tier Google may use what you send to improve its products, and people may read it.
The paid tier doesn't. If that matters for something, set `LIFEPILOT_CHAT=off` or use Ollama.

Without a model, a message is routed by the rules router like a capture, and "what now", "tasks",
"plan", "money" and "search …" get direct answers. If the model fails (no network, free limit used up),
LifePilot says so and handles the message the same way.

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
