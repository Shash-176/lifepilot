"""Routines: reminders, calls, briefs and check-ins on a schedule."""
import asyncio
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest

from lifepilot.chat import Conversation
from lifepilot.chatmodels import ToolCall, Turn
from lifepilot.config import Settings
from lifepilot.core import LifePilot
from lifepilot.ledger import Ledger
from lifepilot.routines import Schedule, ScheduleError, parse_clock, parse_days, parse_window
from lifepilot.scheduler import Scheduler

IST = ZoneInfo("Asia/Kolkata")
MON = datetime(2026, 12, 21, 7, 0, tzinfo=IST)   # a Monday


@pytest.fixture
def lp():
    return LifePilot(Settings(use_activitywatch=False, shadow_mode=True, user_name="Asha"), Ledger(":memory:"))


def at(h, m=0, day=0):
    return MON.replace(hour=h, minute=m) + timedelta(days=day)


def test_parsing_times_days_and_windows():
    assert parse_clock("7") == time(7) and parse_clock("7:30 pm") == time(19, 30) and parse_clock("12am") == time(0)
    assert parse_clock("noon") == time(12) and parse_clock("18:05") == time(18, 5)
    with pytest.raises(ScheduleError):
        parse_clock("half past")
    assert parse_days("weekdays") == [0, 1, 2, 3, 4] and parse_days("Monday and Thursday") == [0, 3]
    assert parse_days(None) == list(range(7)) and parse_days("sun") == [6]
    assert parse_window("10am-6pm") == (time(10), time(18)) and parse_window("9 to 17:30") == (time(9), time(17, 30))


def test_next_run_for_times_days_intervals_and_one_offs():
    weekdays9 = Schedule(at=time(9), days=[0, 1, 2, 3, 4])
    assert weekdays9.next_after(at(7)) == at(9)
    assert weekdays9.next_after(at(9)) == at(9, day=1)
    assert weekdays9.next_after(at(10, day=4)) == at(9, day=7)            # Friday 10am -> next Monday
    every2h = Schedule(every_min=120, start=time(10), end=time(18))
    assert every2h.next_after(at(7)) == at(10)
    assert every2h.next_after(at(10)) == at(12)
    assert every2h.next_after(at(11, 59)) == at(12)
    assert every2h.next_after(at(18, 1)) == at(10, day=1)
    once = Schedule(at=time(17), once=MON.date())
    assert once.next_after(at(7)) == at(17) and once.next_after(at(18)) is None
    assert weekdays9.describe() == "weekdays at 9 am" and every2h.describe() == "every 2 hours, 10 am to 6 pm, every day"
    with pytest.raises(ScheduleError):
        Schedule(every_min=5)
    with pytest.raises(ScheduleError):
        Schedule()


def test_starting_routines_are_made_once_and_stay_deleted(lp):
    made = lp.routines.ensure_builtins(MON)
    assert [r["name"] for r in lp.routines.all()] == ["Morning brief", "Afternoon check-in", "Weekly review",
                                                      "Evening wrap-up call"]
    lp.routines.delete(made[1], now=MON)
    assert lp.routines.ensure_builtins(MON) == [] and len(lp.routines.all()) == 3


def test_morning_brief_fires_once_and_lists_the_day(lp):
    lp.commands.run("add_task", {"title": "Submit form", "due": "today 5pm"}, now=MON)
    lp.commands.run("log_payment", {"amount_rupees": 240, "merchant": "Swiggy"}, now=MON - timedelta(hours=12))
    lp.routines.ensure_builtins(MON)
    sched = Scheduler(lp)
    assert [n for n in sched.due(at(7, 59)) if n.kind == "routine"] == []
    brief = [n for n in sched.due(at(8)) if n.kind == "routine"]
    assert len(brief) == 1 and brief[0].text.startswith("☀️ Good morning, Asha.")
    assert "Submit form · 5:00 pm" in brief[0].text and "Yesterday: ₹240" in brief[0].text
    assert [n for n in sched.due(at(8, 1)) if n.kind == "routine"] == []
    entry = lp.conversation.thread()[-1]
    assert entry["kind"] == "notice" and entry["text"] == brief[0].text      # it's in the conversation too
    r = lp.routines.all()[0]
    assert r["runs"] == 1 and r["next_run"].startswith("2026-12-22T08:00")


def test_a_run_missed_while_the_laptop_was_off_is_skipped(lp):
    lp.routines.ensure_builtins(MON)
    sched = Scheduler(lp)
    notices = [n for n in sched.due(at(11)) if n.kind == "routine"]        # 3 hours late
    assert notices == []
    r = lp.routines.all()[0]
    assert r["runs"] == 0 and r["next_run"].startswith("2026-12-22T08:00")


def test_routines_from_the_chat_remind_and_call(lp):
    r = lp.commands.run("create_routine", {"name": "Stretch", "action": "remind", "text": "stand up and stretch",
                                           "every_minutes": 120, "between": "10am-6pm", "days": "weekdays"}, now=MON)
    assert r.ok and r.message == "Set: Stretch, every 2 hours, 10 am to 6 pm, weekdays. First one today 10:00 am."
    r2 = lp.commands.run("remind_me", {"text": "call mom", "at": "today 5pm", "call": True}, now=MON)
    assert r2.message == "I'll call you today 5:00 pm: call mom."
    sched = Scheduler(lp)
    n = [x for x in sched.due(at(10)) if x.kind == "routine"]
    assert n[0].text == "⏰ stand up and stretch" and n[0].rung == "banner"
    n = [x for x in sched.due(at(17)) if x.kind == "routine"]
    assert {x.rung for x in n} == {"call-style ring"} and any(x.text == "call mom" for x in n)
    once = lp.routines.get(r2.data["routine_id"])
    assert once["enabled"] == 0 and once["next_run"] is None                  # a one-off is done after it fires
    with pytest.raises(Exception, match="already passed"):
        lp.commands.run("remind_me", {"text": "x", "at": "today 6am"}, now=MON)


def test_change_pause_and_delete(lp):
    rid = lp.commands.run("create_routine", {"name": "Plan", "action": "call", "text": "plan the day",
                                             "at": "9am", "days": "weekdays"}, now=MON).data["routine_id"]
    res = lp.commands.run("change_routine", {"routine_id": rid, "at": "8:30am"}, now=MON)
    assert "weekdays at 8:30 am" in res.message
    lp.commands.run("change_routine", {"routine_id": rid, "enabled": False}, now=MON)
    assert lp.routines.get(rid)["next_run"] is None
    assert "(paused)" in lp.commands.run("list_routines", now=MON).message
    lp.commands.run("change_routine", {"routine_id": rid, "enabled": True}, now=MON)
    assert lp.routines.get(rid)["next_run"].startswith("2026-12-21T08:30")
    r = lp.commands.run("delete_routine", {"routine_id": rid}, now=MON, source="app")
    assert r.needs_confirmation and "“Plan”" in r.message
    assert lp.commands.run("delete_routine", {"routine_id": rid, "confirm": True}, now=MON, source="app").ok
    assert lp.routines.get(rid) is None
    lp.ledger.rebuild()
    assert lp.routines.get(rid) is None and lp.ledger.one("SELECT deleted FROM routines WHERE id=?", rid)[0] == 1


def test_bad_routines_come_back_as_words(lp):
    from lifepilot.commands import CommandError
    with pytest.raises(CommandError, match="say when"):
        lp.commands.run("create_routine", {"name": "x", "action": "remind", "text": "y"}, now=MON)
    with pytest.raises(CommandError, match="needs text"):
        lp.commands.run("create_routine", {"name": "x", "action": "call", "at": "9"}, now=MON)
    with pytest.raises(CommandError, match="say the window"):
        lp.commands.run("create_routine", {"name": "x", "action": "remind", "text": "y", "every_minutes": 15,
                                           "between": "nonsense"}, now=MON)
    with pytest.raises(CommandError, match="at least 15"):
        lp.commands.run("create_routine", {"name": "x", "action": "remind", "text": "y", "every_minutes": 5}, now=MON)


class Model:
    provider, model = "fake", "fake-1"

    def __init__(self, *turns):
        self.turns, self.seen = list(turns), []

    def respond(self, system, messages, tools):
        self.seen.append((system, [dict(m) for m in messages]))
        return self.turns.pop(0)


def test_a_check_in_runs_with_tools_in_the_background_and_messages_the_result(lp):
    tid = lp.commands.run("add_task", {"title": "Essay", "due": "today 6pm", "est_min": 240}, now=MON).data["task_id"]
    lp.commands.run("create_routine", {"name": "Risk check", "action": "check_in", "at": "2pm",
                                       "text": "see what's at risk today"}, now=MON)
    model = Model(Turn("", [ToolCall("plan_today", {}), ToolCall("complete_task", {"task_id": tid, "confirm": True})]),
                  Turn("The essay needs 4 hours and you have 4 left. Start now?"))
    lp.conversation = Conversation(lp, model)
    notices = asyncio.run(Scheduler(lp).tick(at(14)))
    mine = [n for n in notices if n.kind == "routine"]
    assert len(mine) == 1 and mine[0].text.startswith("The essay needs 4 hours")
    system, msgs = model.seen[0]
    assert "running your routine “Risk check”" in system and msgs[-1]["text"].endswith("see what's at risk today")
    assert lp.conversation.thread()[-1]["text"] == mine[0].text
    # in the background it can't confirm anything itself: marking work done became an approval card
    assert lp.ledger.one("SELECT status FROM tasks WHERE id=?", tid)["status"] == "open"
    card = lp.commands.policy.pending(at(14))[0]
    assert card["command"] == "complete_task" and card["source"].startswith("routine:")


def test_a_check_in_with_nothing_to_say_stays_quiet_and_without_a_model_reminds(lp):
    lp.routines.ensure_builtins(MON)
    lp.commands.run("create_routine", {"name": "Water", "action": "check_in", "at": "2pm",
                                       "text": "ask if I drank water"}, now=MON)
    lp.conversation = Conversation(lp, Model(Turn("NOTHING"), Turn("Drank water yet?")))
    notices = [n for n in asyncio.run(Scheduler(lp).tick(at(14))) if n.kind == "routine"]
    assert [n.text for n in notices] == ["Drank water yet?"]      # the built-in check-in had nothing to say
    lp2 = LifePilot(Settings(use_activitywatch=False), Ledger(":memory:"))
    lp2.conversation = Conversation(lp2, None)
    lp2.routines.ensure_builtins(MON)
    lp2.commands.run("create_routine", {"name": "Water", "action": "check_in", "at": "2pm",
                                        "text": "ask if I drank water"}, now=MON)
    notices = [n for n in asyncio.run(Scheduler(lp2).tick(at(14))) if n.kind == "routine"]
    assert [n.text for n in notices] == ["⏰ ask if I drank water"]


def test_weekly_review(lp):
    tid = lp.commands.run("add_task", {"title": "Laundry"}, now=MON - timedelta(days=3)).data["task_id"]
    lp.commands.run("complete_task", {"task_id": tid}, now=MON - timedelta(days=2))
    lp.commands.run("capture_idea", {"text": "an app that rings you like a friend"}, now=MON - timedelta(days=20))
    lp.commands.run("log_payment", {"amount_rupees": 500, "merchant": "Zomato"}, now=MON - timedelta(days=1))
    text = lp.commands.run("weekly_review", now=MON).message
    assert "Done: 1: Laundry" in text and "₹500" in text and "an app that rings you like a friend" in text


def test_routines_api_lists_the_starting_routines(lp):
    from fastapi.testclient import TestClient

    from lifepilot.server import build_api
    with TestClient(build_api(lp, token="t", heartbeat_s=None)) as c:
        rows = c.get("/v1/routines", headers={"Authorization": "Bearer t"}).json()
    assert [(r["name"], r["schedule"]) for r in rows] == [
        ("Morning brief", "every day at 8 am"), ("Afternoon check-in", "every day at 2 pm"),
        ("Weekly review", "Sun at 7 pm"), ("Evening wrap-up call", "every day at 9 pm")]
