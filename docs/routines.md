# Routines

Routines are what LifePilot does on a schedule without being asked each time.

| Action | What happens |
| --- | --- |
| `remind` | a message: "⏰ stand up and stretch" |
| `call` | your phone rings (with the Android app), also while it's on Do Not Disturb; the call opens with the routine's words. Without a phone, it's a message. |
| `check_in` | the assistant runs the routine's words as an instruction, with its tools, and messages you the result. It stays quiet if there's nothing worth saying. Changes that need your yes become approval cards. Needs the chat model; without one, your own check-ins arrive as plain reminders. |
| `morning_brief` | today's deadlines, overdue tasks, whether the day fits, where to start, follow-ups, yesterday's spending |
| `wrap_up` | an end-of-day call, only when something due today is still open, to agree what moves to tomorrow |
| `weekly_review` | done, slipped, much-snoozed tasks, money by category against the week before, ideas caught, one older idea worth another look |

Schedules: a time on some days (`at` + `days`), every N minutes inside a window (`every_minutes` +
`between`, at least 15 minutes), or once (`remind_me`). Days are `daily`, `weekdays`, `weekends` or
names like `mon,wed,fri`.

## Starting routines

The server creates four routines the first time it starts: Morning brief (8:00, every day),
Afternoon check-in (14:00, every day), Weekly review (Sunday 19:00) and Evening wrap-up call (21:00,
only when needed). Change their times with `MORNING_TIME`, `CHECKIN_TIME`, `WEEKLY_TIME` and
`WRAPUP_TIME` before the first start, or later in the chat ("move
my morning brief to 7:30"). A starting routine you delete stays deleted.

## In the chat or on a call

* "Every weekday at 9 call me to plan the day."
* "Remind me to drink water every 2 hours from 10 to 6."
* "Every Friday at 5, check which deadlines are at risk next week."
* "Remind me at 5 to call mom." / "Call me tomorrow at 7 to wake me up."
* "What routines do I have?" / "Pause the check-in." / "Delete the stretch reminder."

## When it speaks up by itself

You don't need a routine for your deadlines. About a task with a time, LifePilot says something while there's still time
to act on it, each step once and each louder than the last: plan for it, it's getting tight, it's now or never, and once
after it was due. How early depends on how long the task takes and how much else is due. Time you sleep through doesn't
count, so what's due early tomorrow comes up this evening. What happens at its time, like a class or the dentist, comes an
hour ahead and again ten minutes ahead.

It keeps to your quiet hours and to `INTERRUPTION_BUDGET` times a day. "Not now" brings the same thing back later, and
moving the deadline starts afresh.

## "Don't disturb me until five"

Until then nothing comes that you didn't set up yourself, your reminders come without a sound, and only a call you asked for
rings. It tells you beforehand what falls into that time, and afterwards what came in. "I'm back" ends it sooner.

## When the laptop was off

Each run is recorded (`routine.fired`) with the next run time. If the server was off and a run is
more than two hours late, it's skipped rather than sent late, and the next one is scheduled.

The Android app keeps reminders and calls for the next two days itself, so those come on time even while the laptop is
asleep ([how](android.md#how-it-reaches-your-phone)). Briefs and check-ins need the laptop.

## Commands and API

`create_routine`, `remind_me`, `change_routine`, `delete_routine` (asks first), `list_routines`,
`morning_brief`, `weekly_review`, through `POST /v1/commands/{name}` like every command.
`GET /v1/routines` lists them with their schedules in words.
