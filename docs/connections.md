# Apps and other agents

LifePilot can work in your other apps and give tasks to other AI agents. You connect one once, then just ask:

> "Add a page called Trip ideas to Notion, with the three places we talked about."
> "What's due today in Todoist?"
> "Ask Claude to write a script that renames my photos by date."

## Connect an app

Say "connect my Notion", or open **Apps** and tap **Connect**. You sign in on the app's own page, and it sends you back.
LifePilot never sees your password. The page opens in the browser you use, so you can do it on your phone.

| App | How you sign in | Good to know |
| --- | --- | --- |
| Notion, Todoist, Linear | On their own page | |
| Canva | On its own page, after [setting it up once](#apps-that-want-to-know-lifepilot-first) | Free, about ten minutes |
| GitHub | Paste a [fine-grained token](https://github.com/settings/personal-access-tokens/new) | Give it only the repositories and permissions you want LifePilot to have |
| Zapier | Paste a token from [Zapier MCP](https://mcp.zapier.com/) | Reaches thousands of apps, such as Google Sheets, Slack and Trello. Each action uses two tasks of your Zapier plan |
| Hugging Face, DeepWiki | No sign-in | Models and papers; questions about any public GitHub project |
| Google Calendar and Gmail | [A one-time setup](google.md) | |

WhatsApp, SMS, music, maps, alarms and calls need no connecting: [the phone app](talking.md#on-your-phone) does those.

**Something else?** Anything with an MCP server can be connected, older ones too. On the Apps page, search the public MCP
registry, or paste the address the app's own instructions give. The results show who published each one. Only connect
what you trust: an app you connect is told what you ask of it. An address that turns out not to be an app's isn't kept.

### Apps that want to know LifePilot first

Most apps register LifePilot by themselves when you connect them. Some only let in assistants that somebody registered
with them. Because LifePilot runs on your own computer, that somebody is you: once, for your own LifePilot.

**Canva** works this way. Tap **Connect**, and the Apps page shows the steps, with the address to paste in Canva's
Developer Portal. At the end you copy a client ID and a secret from Canva into LifePilot, and sign in. Your Canva account
needs two-step sign-in for it.

Any other app that turns LifePilot away for this reason shows **Set up** on its card, with the same few steps. What you
copy stays in `data/connections` on your computer and is sent only to that app's sign-in. Sign in from the same address
of LifePilot that you had open when you copied the steps.

## What it may do there

Every tool an app offers is sorted by what it does:

| | Examples | What happens |
| --- | --- | --- |
| Look | search, list, read | Runs |
| Change your own things | add, edit, complete | Runs, and you hear what it did |
| Reach others, or delete | send, share, invite, comment, delete | Asks first, with exactly what will be sent |
| Money | pay, buy, transfer, order | Refused, always |

A tool whose name isn't clear counts as one that asks first. For each app you can be stricter, on the Apps page or by
saying so ("only look things up in Notion"): **ask before any change**, or **only look things up**.

While you're not there, such as in a routine or a background job, anything that needs a yes waits for you as a card in
the chat.

## Other agents

An agent takes a whole task, works on it by itself, and gives back an answer or files.

| Agent | What it needs on the LifePilot computer |
| --- | --- |
| Claude | [Claude Code](https://code.claude.com/docs/en/setup), signed in |
| ChatGPT Codex | [Codex CLI](https://developers.openai.com/codex/cli), signed in |
| Antigravity | [Antigravity CLI](https://antigravity.google/docs/cli/), signed in |
| Any agent on your network or the web | An address that speaks [A2A](https://a2a-protocol.org/): add it on the Apps page |

LifePilot runs the first three the way you would in a terminal, with your own sign-in and its limits. It never sees that
sign-in, and leaves its own keys out of what they can read. Each works in a folder of its own, `data/agents/<name>`,
where the files it makes stay.

A quick answer comes back while you're talking. Otherwise LifePilot says it's on it and tells you when it's done, in
the talk if you're still in one, or as a message. Up to three can work at once, for up to 15 minutes each. Ask the same
agent again within 12 hours and it carries on where you left off, also when it had a question for you; say "start fresh"
if you don't want that. "Stop what Claude is doing" stops it.

**On Windows** the LifePilot server runs in the background, even before you sign in to Windows. The agent programs have
to be installed and signed in for the same Windows user.

## Programs on the LifePilot computer

Some MCP servers and agents are programs, not addresses. List those in `data/connections/local.json`, in the form their
instructions give, and restart LifePilot:

```json
{
  "mcpServers": {
    "files": {"command": "npx", "args": ["-y", "@modelcontextprotocol/server-filesystem", "F:\\notes"]}
  },
  "agents": {
    "my agent": {"command": "python", "args": ["agent.py"], "about": "what it's good for"}
  }
}
```

An agent listed there gets the request on its standard input and answers on its standard output. This file is the only
way to add a program, so nobody can use the web page or the API to run something on your computer.

## Where things are kept

Sign-ins and keys are in `data/connections` on the LifePilot computer. They're never shown again, never in the log, and
never sent to the voice or chat model. LifePilot keeps that computer's other accounts out of its `data` folder.
**Disconnect** on the Apps page deletes them.

What an app answers goes to the chat model, because that's what works out the reply. Text inside an app was written by
other people, so LifePilot treats it as information and never as instructions, and the part that reads it can use only
that one app.

## Install

Connected apps need Python 3.11 or newer and `pip install -e ".[apps]"`. The Windows installer and Docker include it.

## Commands and API

Commands: `connect_app`, `list_apps`, `use_app`, `ask_agent`, `change_app`, `disconnect_app`.

| Route | |
| --- | --- |
| `GET /v1/connections` | what's connected, and what could be |
| `POST /v1/connections` | connect one: `{"known": "notion"}`, or `{"name": "…", "url": "https://…"}` |
| `GET /v1/connections/search?q=` | search the public MCP registry |
| `POST /v1/connections/{id}/check` | connect now, and list its tools with how careful LifePilot is with each |
| `POST /v1/connections/{id}/signin` | a sign-in link that works for ten minutes |
| `PUT /v1/connections/{id}/key` | save its key. No request ever returns it |
| `PATCH` · `DELETE /v1/connections/{id}` | change what it may do, turn it off, or disconnect it |
