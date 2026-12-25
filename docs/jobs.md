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

* `web_search` finds pages, with the passages that fit, and the answer shows where it's from. It asks one of three search
  services that need no account or key: [Parallel](https://parallel.ai/blog/free-web-search-mcp), then
  [Exa](https://exa.ai/docs/get-started/exa-mcp), then [You.com](https://you.com/resources/free-web-search-mcp). When one
  has had enough of you or is down, the next one is asked. They get the words to search for, may keep them, and learn
  nothing else about you. The model is told to leave private details out of those words.
* Google Search is there too, for a key with billing turned on: `LIFEPILOT_SEARCH=google`. Google doesn't include it with a
  free key. Its search suggestions are shown under the answer, as its terms ask.
* `LIFEPILOT_SEARCH=off` turns searching off.
* `read_webpage` fetches a public page as plain text. When a site only answers a browser, or a page is empty until its
  scripts have run, LifePilot's own browser (below) reads it instead.
* Both it and the browser below reach the web only through [the gate](how-it-works.md#other-peoples-words), which
  refuses everything on your own network: this computer, your router, other Tailscale devices.

## The laptop browser

For pages that need clicking and typing (a site's own search, a timetable, checking availability),
jobs and the chat can drive LifePilot's own browser on the laptop: `browser_open`, `browser_click`,
`browser_type` and `browser_back`. Each step returns the page's text and its links, buttons and fields,
numbered.

* It's a separate, empty profile, signed in nowhere, so it can't act on your accounts.
* The chat, a talk and each job have a page of their own, so they don't click on each other's.
* It won't type into password, card, OTP or PIN fields, and downloads are off.
* What sends a form, signs up or books something needs your yes first. The question shows everything that's filled in.
  A job has nobody to ask, so it leaves that and tells you where you can do it.
* It doesn't press what pays, buys or orders. That's for you.
* A page that hangs is closed after a minute or so.
* On Windows it drives Microsoft Edge, which is already installed, so nothing is downloaded to C:.
  Set `LIFEPILOT_BROWSER` to `chrome` or `msedge` to choose, or empty for Playwright's own Chromium.
  It closes after five idle minutes.

## API

`GET /v1/jobs`, `GET /v1/outputs`, `GET /v1/outputs/{id}`; commands `start_job`, `list_jobs`,
`cancel_job`, `save_output`, `list_outputs`, `read_output`, `web_search`, `read_webpage`,
`browser_open`, `browser_click`, `browser_type`, `browser_back`.
