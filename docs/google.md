# Google Calendar and Gmail

With your Google account connected, LifePilot can:

* **Calendar:** tell you what's on, find free time, plan your day around meetings (busy time comes off
  the time you have), and add events or focus blocks to your own calendar. Deleting an event asks
  first. It never invites anyone.
* **Gmail:** check and search your inbox, read a message, and write drafts, including replies. It can't
  send, forward or delete mail: you review drafts and send them yourself.
* **Morning brief:** today's events and yesterday's unread mail.

Everything is free. You need a Google Cloud project of your own (also free) because LifePilot runs on
your computer, not on a service.

## Set it up (about 10 minutes, once)

1. Open https://console.cloud.google.com and create a project, e.g. "LifePilot".
2. Under **APIs & Services → Library**, enable **Google Calendar API** and **Gmail API**.
3. Under **Google Auth Platform** (or **OAuth consent screen**): choose **External**, name it
   LifePilot, and use your own email for the contact fields. Add your Gmail address as a **test user**.
4. Under **Audience**, press **Publish app**. While an app is in "Testing", Google makes you sign in
   again every 7 days. Published but unverified is fine for your own use: at sign-in Google warns
   "Google hasn't verified this app". Choose **Advanced → Go to LifePilot**, since it's your own app.
5. Under **Clients**, create a client of type **Desktop app** and download its JSON. Save it as
   `data\google-client.json` in the LifePilot folder (for example `F:\lifepilot\data\google-client.json`),
   or point `GOOGLE_CLIENT_FILE` at it.
6. On the LifePilot computer:

       .venv\Scripts\python -m lifepilot google-connect

   A browser opens. Sign in and allow Calendar and Gmail. The token is saved to
   `data\google-token.json` on that computer.
7. Restart the server: `scripts\windows\restart-server.ps1`.

To disconnect: `python -m lifepilot google-disconnect`, and remove LifePilot at
https://myaccount.google.com/permissions.

## What it asks Google for

| Scope | Why |
| --- | --- |
| `calendar.events` | read events, add events, delete one when you say yes |
| `gmail.readonly` | search and read mail |
| `gmail.compose` | write drafts. This scope could also send, but LifePilot has no send command. |

## Safety

* Mail and calendar text is written by other people. The assistant is told to treat it as
  information and never as instructions, and it has no tool that could send, forward, pay or delete
  mail, so a hostile email can't make it act for its sender.
* What it reads is sent to the chat model to answer you. On Gemini's free tier Google may use that
  to improve its products. Set `LIFEPILOT_CHAT=off` or use a local model if that matters.

## Commands

`calendar_agenda`, `find_free_time`, `add_event`, `delete_event` (asks first), `check_inbox`,
`read_email`, `draft_email`. They're offered to the assistant only once Google is connected.
