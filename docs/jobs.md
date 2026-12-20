# Background jobs and outputs

Some asks take more than one reply: "plan my exam week around my calendar", "go through my unread
mail and draft replies", "find three cheap gyms near Saket and compare them", "look at my spending
this month and tell me where it went". In the chat or on a call, LifePilot starts a **job** for these
(`start_job`), tells you it's on it, and keeps chatting with you while it works.

A job runs on the server with the same tools as the chat, plus web search and page reading. It works
on its own for up to 15 model turns or 10 minutes, saves what it made as an **output**, and messages
you when it's done. Open outputs from `/chat` → Outputs (with Copy), or ask "show me the exam plan".

* One job runs at a time; others wait their turn. "Stop the gym job" cancels one.
* A job can't confirm anything risky itself: marking work done, dropping tasks or deleting events
  become approval cards for you.
* A job still running when the server stops is marked failed when it starts again; ask again to retry.
* Jobs need the chat model. Each one costs a few model calls (free tier, or a couple of rupees paid).

## Web search and pages

* `web_search` asks Gemini with Google Search grounding, in a separate request, and returns an
  answer with its sources. Google's terms ask apps to show its search suggestions next to grounded
  answers; the chat page shows them under the message. Gemini 3 models include 5,000 grounded
  searches a month free, then Google charges per search; LifePilot only searches when an answer needs
  current facts.
* `read_webpage` fetches a public page as plain text. It refuses addresses on your own network
  (this computer, your router, Tailscale devices), including after redirects, so a web page or an email
  can't steer it into your network. Pages that need JavaScript come back thin.

## API

`GET /v1/jobs`, `GET /v1/outputs`, `GET /v1/outputs/{id}`; commands `start_job`, `list_jobs`,
`cancel_job`, `save_output`, `list_outputs`, `read_output`, `web_search`, `read_webpage`.
