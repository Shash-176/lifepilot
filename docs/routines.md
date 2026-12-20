# Routines

Routines are what LifePilot does on a schedule without being asked each time.

| Action | What happens |
| --- | --- |
| `remind` | a message: "⏰ stand up and stretch" |
| `call` | your phone rings (with the Android app and Firebase set up); the call opens with the routine's words. Without a phone, it's a message. |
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

## When the laptop was off

Each run is recorded (`routine.fired`) with the next run time. If the server was off and a run is
more than two hours late, it's skipped rather than sent late, and the next one is scheduled.

## Commands and API

`create_routine`, `remind_me`, `change_routine`, `delete_routine` (asks first), `list_routines`,
`morning_brief`, `weekly_review`, through `POST /v1/commands/{name}` like every command.
`GET /v1/routines` lists them with their schedules in words.
