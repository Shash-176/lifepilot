"""How LifePilot reads times people say: router/when.py, and the commands that use it."""
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from lifepilot.commands import CommandError
from lifepilot.config import Settings
from lifepilot.core import LifePilot
from lifepilot.ledger import Ledger
from lifepilot.router.when import parse_due

IST = ZoneInfo("Asia/Kolkata")
NOW = datetime(2026, 12, 23, 10, 30, tzinfo=IST)               # a Wednesday


@pytest.fixture
def lp():
    return LifePilot(Settings(use_activitywatch=False, user_name="Asha"), Ledger(":memory:"))


def when(text, now=NOW, **how):
    due, _, _ = parse_due(text, now, **how)
    return due and due.strftime("%d %H:%M")


@pytest.mark.parametrize("text,expect", [
    # a clock time with nothing around it, as models and calendars write it
    ("19:00", "23 19:00"), ("tomorrow 11:00", "24 11:00"), ("tomorrow 07:00", "24 07:00"), ("Monday 16:00", "28 16:00"),
    ("2026-12-28 at 15:00", "28 15:00"), ("at 05:30", "24 05:30"), ("15:30 pm", "23 15:30"),
    # without am or pm: the next one that makes sense
    ("at 7", "23 19:00"), ("at 11", "23 11:00"), ("by 5", "23 17:00"), ("at 5:30", "23 17:30"), ("at 12", "23 12:00"),
    ("tomorrow at 7", "24 07:00"), ("tomorrow at 4", "24 16:00"), ("6 o'clock", "23 18:00"), ("today at 9", "23 21:00"),
    # said the long way
    ("half past 5", "23 17:30"), ("quarter to 6", "23 17:45"), ("quarter past 8 pm", "23 20:15"), ("5.30 pm", "23 17:30"),
    ("3 p.m. on December 28", "28 15:00"), ("noon", "23 12:00"), ("tomorrow noon", "24 12:00"), ("midnight", "24 00:00"),
    # with a part of the day
    ("this evening at 7", "23 19:00"), ("tonight at 8", "23 20:00"), ("tonight at 1", "24 01:00"),
    ("7 in the morning", "24 07:00"), ("tomorrow evening", "24 21:00"), ("Friday morning", "25 12:00"),
    ("in the afternoon", "23 17:00"), ("today evening", "23 21:00"),
    # days
    ("by the 28th", "28 23:59"), ("on the 3rd", "03 23:59"), ("28 Dec", "28 23:59"), ("Friday next week", "01 23:59"),
    ("day after tomorrow", "25 23:59"), ("meet Ravi on fri", "25 23:59"), ("dentist fri 4pm", "25 16:00"),
    # from now
    ("in 2 hours", "23 12:30"), ("after 10 minutes", "23 10:40"), ("in half an hour", "23 11:00"),
    ("in an hour and a half", "23 12:00"), ("in 1.5 hours", "23 12:00"), ("in a couple of days", "25 10:30"),
    # Hindi, in either script
    ("kal subah 7 baje mujhe gym ke liye yaad dilana", "24 07:00"), ("aaj shaam 6 baje", "23 18:00"),
    ("raat 12 baje", "24 00:00"), ("dopahar 12 baje", "23 12:00"), ("कल सुबह 7 बजे", "24 07:00"), ("परसों शाम", "25 21:00"),
    # numbers in words, as speech recognition may write them
    ("until five", "23 17:00"), ("at half past five", "23 17:30"), ("at quarter to six", "23 17:45"),
    ("at seven thirty", "23 19:30"), ("seven thirty pm", "23 19:30"), ("at seven oh five", "23 19:05"), ("at nine sharp", "23 21:00"),
    ("at seven in the evening", "23 19:00"), ("seven o'clock", "23 19:00"), ("tomorrow at five", "24 17:00"),
    ("at four thirty on Monday", "28 16:30"), ("in twenty minutes", "23 10:50"), ("in forty-five minutes", "23 11:15"),
    ("in two and a half hours", "23 13:00"),
    ("saade paanch baje", "23 17:30"), ("kal subah saat baje", "24 07:00"), ("paune chhe baje", "23 17:45"), ("sawa 5 baje", "23 17:15"),
    ("dedh baje", "23 13:30"), ("शाम साढ़े पाँच बजे", "23 17:30"),
    ("tomorrow 5", "24 17:00"), ("Monday ten", "28 10:00"),
])
def test_times_people_say(text, expect):
    assert when(text) == expect


@pytest.mark.parametrize("text", [
    "buy sun cream", "I sat down", "on the 2nd floor", "submit the 1st draft", "buy milk at 7 Eleven", "reduce it by 5 percent",
    "score 80 marks 20 times", "at 25:00", "tomorrow at 31:15", "buy an evening gown", "a morning walk", "read page 5",
    "at one point I said so", "by one of them", "before two people come", "buy five apples", "reduce it by five percent", "read page five",
    "at five six people come", "reduce it by five to ten percent", "buy milk at seven Eleven", "5", "five",
])
def test_what_only_looks_like_a_time(text):
    due, label, rest = parse_due(text, NOW)
    assert (due, label) == (None, None) and rest == text


@pytest.mark.parametrize("now,text,expect", [
    ("06:00", "at 7", "23 07:00"), ("20:00", "at 7", "24 07:00"), ("23:30", "at 1", "24 01:00"), ("22:00", "at 3", "24 15:00"),
    ("18:00", "by 5pm", "24 17:00"), ("01:00", "2 at night", "23 02:00"), ("21:30", "today at 9", "23 21:00"),
    ("20:00", "7 in the evening", "24 19:00"), ("19:00", "by morning", "24 12:00"),
])
def test_the_hour_it_is_said_matters(now, text, expect):
    hour, minute = map(int, now.split(":"))
    assert when(text, NOW.replace(hour=hour, minute=minute)) == expect


@pytest.mark.parametrize("text,expect", [
    ("tomorrow", "24 09:00"), ("tomorrow morning", "24 09:00"), ("tomorrow evening", "24 18:00"), ("Friday", "25 09:00"),
    ("tonight", "23 21:00"), ("2026-12-28", "28 09:00"), ("tomorrow at 7", "24 07:00"), ("5", "23 17:00"), ("seven", "23 19:00"),
])
def test_a_reminder_is_not_at_the_end_of_the_day(text, expect):
    assert when(text, moment=True) == expect


@pytest.mark.parametrize("text,rest", [
    ("Remind me at 7 to call Mom", "Remind me to call Mom"), ("call mom after 5pm", "call mom"),
    ("submit the lab report by tomorrow 5pm", "submit the lab report"), ("pay rent by the 28th", "pay rent"),
    ("dentist fri 4pm", "dentist"), ("this evening at 7 water the plants", "water the plants"),
    ("call two people at five", "call two people"), ("one to one with Ravi tomorrow at eleven", "one to one with Ravi"),
])
def test_the_rest_reads_well(text, rest):
    assert parse_due(text, NOW)[2] == rest


# ------------------------------------------------------------------ through the commands
def due_of(lp, value, actor="assistant"):
    lp.commands.run("add_task", {"title": "Something", "due": value}, actor=actor, now=NOW)
    return lp.ledger.one("SELECT due FROM tasks ORDER BY id DESC")["due"][:16]


def test_commands_read_iso_times_from_apps_and_models(lp):
    assert due_of(lp, "2026-12-28T15:00:00") == "2026-12-28T15:00"
    assert due_of(lp, "2026-12-28") == "2026-12-28T23:59"                          # the end of that day
    assert due_of(lp, "2026-12-28T15:00:00+05:30") == "2026-12-28T15:00"
    assert due_of(lp, "2026-12-28T09:30:00Z", actor="user") == "2026-12-28T15:00"  # an app that means UTC
    assert due_of(lp, "2026-12-28T15:00:00Z") == "2026-12-28T15:00"                # a model, out of habit


def test_reminders_are_set_for_the_time_that_was_said(lp):
    def first(at):
        lp.commands.run("remind_me", {"text": "Call Mom", "at": at}, actor="assistant", now=NOW)
        return lp.ledger.one("SELECT next_run FROM routines ORDER BY id DESC")["next_run"][:16]
    assert first("19:00") == "2026-12-23T19:00"
    assert first("tomorrow 07:00") == "2026-12-24T07:00"
    assert first("tomorrow") == "2026-12-24T09:00"
    assert first("2026-12-24T13:30:00+00:00") == "2026-12-24T13:30"
    r = lp.commands.run("remind_me", {"text": "Stretch", "at": "after 20 minutes"}, actor="assistant", now=NOW)
    assert "10:50 am" in r.message


def test_a_time_that_can_only_be_ahead(lp):
    """At half past ten, “until 5” isn't this morning's five o'clock, though models write it down as that."""
    def first(at):
        lp.commands.run("remind_me", {"text": "Call Mom", "at": at}, actor="concierge", now=NOW)
        return lp.ledger.one("SELECT next_run FROM routines ORDER BY id DESC")["next_run"][:16]
    assert first("2026-12-23T05:00:00+05:30") == first("2026-12-23T05:00") == "2026-12-23T17:00"
    assert first("2026-12-24T05:00") == "2026-12-24T05:00"
    assert first("2026-12-23T11:00") == "2026-12-23T11:00"
    with pytest.raises(CommandError, match="already passed"):
        lp.commands.run("remind_me", {"text": "Call Mom", "at": "2026-12-22T17:00"}, actor="concierge", now=NOW)
    assert due_of(lp, "2026-12-23T09:00") == "2026-12-23T09:00"                    # what was due this morning is late


def test_a_number_nobody_could_place_is_asked_about(lp):
    with pytest.raises(CommandError, match="couldn't tell when “tomorrow 5 6”"):
        lp.commands.run("remind_me", {"text": "Call Mom", "at": "tomorrow 5 6"}, actor="concierge", now=NOW)
