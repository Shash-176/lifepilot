"""Bonus features: browser ringing, distraction nudges, the evening wrap-up call, ideas on calls, language."""
import asyncio
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from lifepilot.calls import CallManager, CallNotifier
from lifepilot.config import Settings
from lifepilot.core import LifePilot
from lifepilot.ledger import Ledger
from lifepilot.scheduler import Notice, Scheduler
from lifepilot.senses.activitywatch import Activity

IST = ZoneInfo("Asia/Kolkata")
NOW = datetime(2026, 12, 21, 15, 0, tzinfo=IST)


@pytest.fixture
def lp():
    return LifePilot(Settings(use_activitywatch=False, shadow_mode=True), Ledger(":memory:"))


def test_a_call_rings_an_open_browser_tab_when_no_phone_is_set_up(lp):
    calls = CallManager(lp)
    notifier = CallNotifier(calls, None)
    ring = Notice("routine", "call-style ring", "plan the day", "your routine “Plan”")
    asyncio.run(notifier.deliver(ring))
    assert calls.pending() == []                     # nobody to ring
    calls.web_poll()                                 # a chat page asked for ringing calls
    asyncio.run(notifier.deliver(ring))
    assert [c["reason"] for c in calls.pending()] == ["plan the day"]


def test_distraction_nudges_while_a_timebox_runs_then_waits(lp):
    tid = lp.commands.run("add_task", {"title": "Essay"}, now=NOW - timedelta(minutes=30)).data["task_id"]
    lp.commands.run("start_task", {"task_id": tid, "timebox_min": 50}, now=NOW - timedelta(minutes=20))
    yt = Activity("chrome.exe", "Lo-fi beats - YouTube - Google Chrome", 9, False)
    msg, why, task = lp.distraction.check(NOW, yt)
    assert msg == "👀 9 min on Youtube while “Essay” is running. Back to it, or pause the timebox on purpose?"
    assert task == tid
    assert lp.distraction.check(NOW + timedelta(minutes=10), yt) is None          # cooldown
    assert lp.distraction.check(NOW + timedelta(minutes=31), yt) is not None
    code = Activity("Code.exe", "essay.md - Visual Studio Code", 40, False)
    assert lp.distraction.check(NOW + timedelta(hours=2), code) is None
    assert lp.distraction.check(NOW + timedelta(hours=2), Activity("chrome.exe", "YouTube", 9, True)) is None  # away


def test_without_a_timebox_it_speaks_up_only_when_something_is_due_soon(lp):
    insta = Activity("chrome.exe", "Instagram", 17, False)
    assert lp.distraction.check(NOW, insta) is None
    lp.commands.run("add_task", {"title": "Submit form", "due": "today 5pm"}, now=NOW)
    msg, _, _ = lp.distraction.check(NOW, insta)
    assert "“Submit form” is due in 2 h 0 min" in msg
    lp.s.distractions = "chess.com"
    assert lp.distraction.check(NOW + timedelta(hours=1), insta) is None              # your own list wins


def ring_task(lp, title):
    return lp.ledger.one("SELECT id FROM tasks WHERE title=?", title)["id"]


def test_the_evening_wrap_up_rings_only_when_something_is_still_open(lp):
    lp.routines.ensure_builtins(NOW)
    sched = Scheduler(lp)
    evening = NOW.replace(hour=21)
    assert [n for n in sched.due(evening) if n.kind == "routine"] == []
    lp.commands.run("add_task", {"title": "Pay rent", "due": "today 11pm"}, now=NOW)
    nxt = evening + timedelta(days=1)
    lp.commands.run("add_task", {"title": "Call bank", "due": "tomorrow 8pm"}, now=NOW)
    ring = [n for n in sched.due(nxt) if n.kind == "routine"]
    assert len(ring) == 1 and ring[0].rung == "call-style ring"
    assert ring[0].text.startswith("End of day: 1 thing due today still open (“Call bank”). “Pay rent” is still open from before.")
    # what slipped on another day is no reason to ring by itself
    lp.commands.run("complete_task", {"task_id": ring_task(lp, "Call bank"), "confirm": True}, now=nxt)
    assert [n for n in sched.due(nxt + timedelta(days=1)) if n.rung == "call-style ring"] == []


def test_calls_may_bring_back_an_old_idea_and_speak_your_language(lp):
    from lifepilot.voice.brief import briefing
    lp.commands.run("capture_idea", {"text": "a study group app that rings you before sessions"},
                    now=NOW - timedelta(days=20))
    text = briefing(lp, reason="your timebox for the study group app ended", now=NOW)
    assert "their idea from 01 Dec: “a study group app that rings you before sessions”" in text
    assert "Match their language" in text
    lp.s.language = "hinglish"
    assert "Speak Hinglish" in briefing(lp, reason="you called", now=NOW)
    assert "Speak Hinglish" in lp.conversation.system(NOW)
