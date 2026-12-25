"""When LifePilot speaks up about deadlines and appointments, minute by minute."""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from lifepilot.config import Settings
from lifepilot.core import LifePilot
from lifepilot.ledger import Ledger
from lifepilot.router.rules import happens_then
from lifepilot.router.when import parse_due
from lifepilot.scheduler import Scheduler

IST = ZoneInfo("Asia/Kolkata")
DAY = datetime(2026, 12, 21, 9, 0, tzinfo=IST)          # a Monday


@pytest.fixture
def lp():
    return LifePilot(Settings(use_activitywatch=False, shadow_mode=False), Ledger(":memory:"))


def add(lp, title, due, now=DAY, **more):
    return lp.commands.run("add_task", {"title": title, "due": due, **more}, now=now)


def heard(lp, start, end):
    """Everything it says between two times, as ("Mon 15:00", rung, message)."""
    out, now = [], start
    while now <= end:
        out += [(now.strftime("%a %H:%M"), d.rung, d.message) for d in lp.check(now)]
        lp.focus.close_past(now)
        now += timedelta(minutes=1)
    return out


def at(hour, minute=0, day=0):
    return DAY.replace(hour=hour, minute=minute) + timedelta(days=day)


def test_a_deadline_comes_up_in_time_each_step_once_and_louder(lp):
    add(lp, "Submit the essay", "today 17:00", est_min=60, priority="high")
    said = heard(lp, at(9), at(23, 0))
    assert [(t, r) for t, r, _ in said] == [("Mon 13:00", "silent note"), ("Mon 15:00", "voice note"),
                                            ("Mon 15:45", "call-style ring"), ("Mon 17:15", "voice note")]
    assert said[0][2] == "“Submit the essay” is due at 5 pm, in 4 h, and needs about 1 h. It fits best if you start by 4 pm."
    assert said[1][2] == "Heads up: “Submit the essay” is due at 5 pm, in 2 h, and needs about 1 h."
    assert "Shall we start now?" in said[2][2]
    assert said[3][2] == "“Submit the essay” was due at 5 pm. Done, move it, or drop it?"
    assert heard(lp, at(8, day=1), at(22, day=1)) == []                    # the brief and the evening have it from here


def test_what_matters_less_never_rings(lp):
    add(lp, "Return the library book", "today 17:00", est_min=20)
    assert [r for _, r, _ in heard(lp, at(9), at(23))] == ["chime", "voice note", "chime"]


def test_you_just_told_it_so_it_waits_a_little(lp):
    add(lp, "Submit the form", "today 10:00", est_min=30, priority="high", now=at(9, 25))
    assert [t for t, _, _ in heard(lp, at(9, 26), at(10))] == ["Mon 09:40"]


def test_moving_it_starts_afresh_and_not_now_brings_it_back(lp):
    tid = add(lp, "Fill the tax form", "today 12:00", est_min=30).data["task_id"]
    assert [t for t, _, _ in heard(lp, at(9), at(11))] == ["Mon 10:30"]
    lp.commands.run("snooze_task", {"task_id": tid, "minutes": 10}, now=at(11))
    assert [t for t, _, _ in heard(lp, at(11, 1), at(11, 14))] == ["Mon 11:10"]
    lp.commands.run("move_task", {"task_id": tid, "due": "today 18:00"}, now=at(11, 14))
    assert [t for t, _, _ in heard(lp, at(11, 15), at(18))] == ["Mon 16:30", "Mon 17:15"]


def test_due_some_time_today_is_left_to_the_evening_call(lp):
    add(lp, "Water the plants", "today", est_min=30)
    add(lp, "Finish the report", "today", est_min=120, priority="high")
    said = heard(lp, at(9), at(23, 59))
    assert [(t, r) for t, r, _ in said] == [("Mon 17:00", "silent note"), ("Mon 19:00", "chime"), ("Mon 19:45", "voice note"),
                                            ("Mon 20:30", "chime")]
    assert "“Finish the report” is due today and needs about 2 h." in said[1][2] and "11:59" not in "".join(m for _, _, m in said)


def test_what_is_due_early_comes_up_the_evening_before(lp):
    add(lp, "Submit the assignment", "tomorrow 8am", est_min=60, priority="high")
    said = heard(lp, at(9), at(9, day=1))
    # you sleep from eleven to half past seven, so there's half an hour left in the morning
    assert [(t, r) for t, r, _ in said] == [("Mon 19:30", "silent note"), ("Mon 21:30", "voice note"),
                                            ("Mon 22:15", "call-style ring"), ("Tue 08:15", "voice note")]
    assert "is due tomorrow at 8 am" in said[0][2] and "start by 10:30 pm" in said[0][2]


def test_an_appointment_is_no_homework(lp):
    r = add(lp, "Dentist", "today 16:00")
    assert r.message == "Noted “Dentist”, today 4:00 pm. I'll remind you an hour before and ten minutes before."
    said = heard(lp, at(9), at(23))
    assert said == [("Mon 15:00", "chime", "“Dentist” is at 4 pm, in 1 h."),
                    ("Mon 15:50", "voice note", "“Dentist” is at 4 pm, in 10 min.")]
    assert lp.ledger.one("SELECT status FROM tasks")["status"] == "done"      # it's behind you, and nobody asks about it
    assert "Dentist" not in lp.commands.run("list_tasks", {}, now=at(18)).message


def test_an_early_flight_offers_to_wake_you(lp):
    r = add(lp, "Flight to Pune", "tomorrow 6am")
    assert "the evening before and ten minutes before" in r.message
    said = heard(lp, at(9), at(9, day=1))
    assert [t for t, _, _ in said] == ["Mon 22:00", "Tue 05:50"]
    assert "is tomorrow at 6 am. Shall I call you in the morning to wake you up?" in said[0][2]


def test_your_appointments_reach_you_in_practice_mode_too(lp):
    lp.s.shadow_mode = True
    add(lp, "Dentist", "today 16:00")
    add(lp, "Submit the essay", "today 17:00", est_min=60, priority="high")
    beat, got = Scheduler(lp), []
    now = at(14)
    while now < at(17):
        got += [(now.strftime("%H:%M"), n.text) for n in beat.due(now) if n.kind == "chief"]
        now += timedelta(minutes=1)
    assert [t for t, _ in got] == ["15:00", "15:50"] and all("Dentist" in text for _, text in got)
    assert lp.ledger.one("SELECT COUNT(*) AS n FROM predictions")["n"] >= 2           # the essay is only practised


def test_you_end_practice_mode_by_saying_so(lp):
    lp.s.shadow_mode = True                                                           # from the .env file
    said = lp.commands.run("practice_mode", {"on": False}, now=at(9))
    assert said.message == "Practice mode is off. From now on I speak up myself when something needs you."
    add(lp, "Submit the essay", "today 17:00", est_min=60, priority="high")
    assert any("Submit the essay" in text for _, _, text in heard(lp, at(14), at(17)))
    again = LifePilot(Settings(use_activitywatch=False, shadow_mode=True), lp.ledger)      # the next start
    assert not again.s.shadow_mode
    again.commands.run("practice_mode", {"on": True}, now=at(18))
    assert LifePilot(Settings(use_activitywatch=False, shadow_mode=False), lp.ledger).s.shadow_mode


def test_several_things_are_said_in_one_go(lp):
    for name in ("Buy milk", "Buy bread", "Post the letter"):
        add(lp, name, "today 12:00", est_min=20)
    beat = Scheduler(lp)
    (n,) = [n for m in range(0, 90) for n in beat.due(at(9, 20) + timedelta(minutes=m))]
    assert n.text.count("\n") == 2 and lp.chief.interruptions_today(at(11)) == 1


def test_the_plan_goes_around_appointments(lp):
    add(lp, "Dentist", "today 10:00", est_min=60)
    add(lp, "Write the report", "today 18:00", est_min=90)
    add(lp, "Call the bank", "today 12:00", est_min=10)
    plan = lp.planner.plan(at(9, 0))
    assert [(s.title, s.start.strftime("%H:%M")) for s in plan.slots] == [
        ("Call the bank", "09:00"), ("Dentist", "10:00"), ("Write the report", "11:00")]
    assert plan.free_min == 12 * 60 and plan.must_min == 100
    assert lp.focus.next_best(at(9)).title != "Dentist"


@pytest.mark.parametrize("words, fixed", [
    ("dentist tomorrow at 4pm", True), ("history class at 10am", True), ("lunch with Arjun tomorrow at 1", True),
    ("meet Riya at 5pm", True), ("pick up Riya from the airport at 6pm", True), ("call with the bank at 11am tomorrow", True),
    ("I have to attend the wedding on Friday at 7pm", True), ("train to Pune tomorrow 6:15am", True),
    ("submit the essay by 5pm", False), ("book the dentist appointment at 4pm", False), ("prepare for the interview by 5pm", False),
    ("buy a cake for the party at 6pm", False), ("dentist on Friday", False), ("be done with the lab report before 3pm", False),
    ("history essay 5pm", False), ("dentist form due 4pm", False),
])
def test_what_happens_at_a_time_and_what_is_due_by_then(words, fixed):
    due, _, _ = parse_due(words, DAY)
    assert happens_then(words, due) is fixed


def test_the_model_can_say_which_it_is(lp):
    add(lp, "Daant ke doctor ke paas", "today 16:00", appointment=True)
    add(lp, "Movie review for the paper", "today 16:00", appointment=False)
    assert [t["fixed"] for t in lp.focus.open_tasks()] == [1, 0]
