"""A made-up week on a clock that runs fast: what reaches you, when, and how loudly.

Every minute of seven days goes through the same scheduler, notifiers and calls the server uses. Asha has tasks, a
timebox, a budget, reminders and a few habits, sleeps from eleven to half past seven, and one night the laptop does too.
"""
import asyncio
from collections import Counter
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from lifepilot.calls import CallManager, CallNotifier
from lifepilot.chat import Conversation
from lifepilot.chatmodels import Turn
from lifepilot.config import Settings
from lifepilot.core import LifePilot
from lifepilot.ledger import Ledger
from lifepilot.scheduler import FanOut, Scheduler

IST = ZoneInfo("Asia/Kolkata")
MONDAY = datetime(2026, 12, 21, 0, 0, tzinfo=IST)


class Quiet:
    """A model with nothing to say at a check-in."""
    provider, model = "fake", "fake"

    def respond(self, system, messages, tools):
        return Turn("NOTHING")


class Pusher:
    """The phone at the other end of a push."""
    def __init__(self):
        self.rang, self.news = [], 0

    def push_call(self, token, offer):
        self.rang.append(offer)

    def push_news(self, token, *, urgent):
        self.news += 1


class Week:
    def __init__(self, **settings):
        self.lp = LifePilot(Settings(use_activitywatch=False, shadow_mode=False, user_name="Asha", **settings), Ledger(":memory:"))
        self.lp.conversation = Conversation(self.lp, Quiet())
        self.lp.weather.refresh = lambda: None
        self.now = MONDAY
        self.lp.now = lambda: self.now
        self.lp.routines.ensure_builtins()
        self.scheduler, self.calls, self.phone = Scheduler(self.lp), CallManager(self.lp), Pusher()
        self.lp.ledger.record("device.registered", "user", {"device": "phone", "name": "Phone", "platform": "android",
                                                            "push_token": "t"}, ts=self.now)
        self.ringer = CallNotifier(self.calls, self.phone)
        self.doors = FanOut(self.ringer)
        self.got = []                      # (when, notice, whether the phone rang)
        self.again = []                    # when it rang a second time for a call that was missed

    def do(self, command, /, **args):
        return self.lp.commands.run(command, args, now=self.now)

    def until(self, day, clock, *, asleep=False):
        """Let the minutes pass. `asleep`: the laptop is shut, so nothing runs."""
        hour, minute = map(int, clock.split(":"))
        end = MONDAY + timedelta(days=day, hours=hour, minutes=minute)

        async def go():
            while self.now < end:
                self.now += timedelta(minutes=1)
                if asleep:
                    continue
                await self.scheduler.run(self.deliver, self.now)
                self.calls.expire(self.now)
                before = len(self.phone.rang)
                for n in await self.ringer.follow_up(self.now):
                    await self.deliver(self.scheduler.send(n, self.now))
                self.again += [self.now] * (len(self.phone.rang) - before)
        asyncio.run(go())

    async def deliver(self, n):
        before = len(self.phone.rang)
        await self.doors.deliver(n)
        self.got.append((self.now, n, len(self.phone.rang) > before))

    def heard(self, day, *, kind=None):
        """What came that day, as (time, kind, rang, text)."""
        return [(t.strftime("%H:%M"), n.kind, rang, n.text) for t, n, rang in self.got
                if (t - MONDAY).days == day and kind in (None, n.kind)]


def test_an_ordinary_week():
    w = Week()
    w.until(0, "09:00")
    morning = w.heard(0)
    assert [(at, kind, rang) for at, kind, rang, _ in morning] == [("08:00", "routine", False)]
    assert "Good morning, Asha" in morning[0][3]

    # Monday: a reminder, a habit, and an essay left until it's nearly too late
    w.do("remind_me", text="Call Mom", at="19:00")
    w.do("create_routine", name="Drink water", action="remind", text="Drink some water", every_minutes=120, between="10:00-18:00")
    w.do("add_task", title="Submit the history essay", due="today 17:00", est_min=60, priority="high")
    w.until(0, "23:59")
    monday = w.heard(0)
    water = [at for at, _, _, text in monday if "water" in text]
    assert water == ["10:00", "12:00", "14:00", "16:00", "18:00"]
    assert [at for at, _, _, text in monday if text == "⏰ Call Mom"] == ["19:00"]
    essay = [(at, rang) for at, kind, rang, text in monday if kind == "chief"]
    rings = [at for at, rang in essay if rang]
    assert rings and "15:30" <= rings[0] <= "16:00", essay             # it rings while there's still time to do it
    assert [at for at, k, _, _ in monday if k == "debrief"] == ["22:00"]
    wrap = [(at, rang) for at, k, rang, text in monday if text.startswith("End of day")]
    assert wrap == [("21:00", True)]                                   # the essay is still open, so it calls

    # Tuesday: everything's done, so there's no evening call
    w.until(1, "10:00")
    w.do("complete_task", task_id=w.lp.ledger.one("SELECT id FROM tasks WHERE title LIKE '%essay%'")["id"], confirm=True)
    w.until(1, "23:59")
    assert not [t for _, _, _, t in w.heard(1) if t.startswith("End of day")]
    assert not any(rang for _, _, rang, _ in w.heard(1))
    assert not [t for _, _, _, t in w.heard(1) if t == "⏰ Call Mom"]   # once means once

    # Sunday evening: the week
    w.until(6, "23:59")
    assert [at for at, _, _, t in w.heard(6) if t.startswith("🗓 Your week")] == ["19:00"]
    assert "Submit the history essay" in next(t for _, _, _, t in w.heard(6) if t.startswith("🗓 Your week"))
    for day in range(7):
        assert [at for at, _, _, t in w.heard(day) if "Good morning" in t] == ["08:00"]
        assert [at for at, _, _, t in w.heard(day) if t.startswith("🌙")] == ["22:00"]


def test_nights_are_quiet_and_your_own_alarms_still_ring():
    w = Week()
    w.until(0, "20:00")
    w.do("add_task", title="Water the plants", due="tomorrow 07:00", est_min=10)          # could nag at night, and mustn't
    w.do("add_task", title="Read a chapter", due="today 23:30", est_min=20)
    w.do("remind_me", text="Take the medicine", at="23:30")
    w.do("remind_me", text="Catch the train", at="tomorrow 05:00", call=True)
    w.until(1, "07:30")
    night = [(at, kind, rang, text) for day in (0, 1) for at, kind, rang, text in w.heard(day)
             if kind != "missed" and ((day == 0 and at >= "23:00") or (day == 1 and at < "07:30"))]
    assert [(at, rang, text) for at, _, rang, text in night] == [
        ("23:30", False, "⏰ Take the medicine"), ("05:00", True, "Catch the train")]
    # nobody picked up, so the call you asked for rings once more and then leaves a note
    assert [t.strftime("%H:%M") for t in w.again] == ["05:04"]
    assert [(at, text) for at, _, _, text in w.heard(1, kind="missed")] == [("05:08", "📞 You missed my call: Catch the train")]


def test_it_does_not_nag():
    """Ten things due the same day is still at most four pings of its own, besides what can't wait."""
    w = Week()
    w.until(0, "09:00")
    for i in range(10):
        w.do("add_task", title=f"Errand {i}", due=f"today {12 + i // 2}:{'30' if i % 2 else '00'}", est_min=20)
    w.until(0, "23:59")
    chief = [(at, n) for at, k, _, n in w.heard(0) if k == "chief"]
    assert 1 <= len(chief) <= 4, chief
    by_task = Counter(text.split("”")[0] for _, text in chief)
    assert max(by_task.values()) <= 2, by_task


def test_the_laptop_slept_through_the_night_and_the_morning():
    w = Week()
    w.until(0, "22:30")
    w.do("remind_me", text="Take the bins out", at="tomorrow 07:00")
    w.do("remind_me", text="Join the call", at="tomorrow 10:00")
    w.until(1, "11:15", asleep=True)                                    # shut from 22:30 until 11:15
    w.until(1, "12:00")
    late = [(at, text.split("\n")[0]) for at, _, _, text in w.heard(1)]
    # a reminder from an hour ago is still worth saying, a brief for a morning that's over isn't
    assert ("11:16", "⏰ Join the call") in late
    assert not [t for _, t in late if "Good morning" in t or "bins" in t], late
    w.until(2, "09:00")
    assert [at for at, _, _, t in w.heard(2) if "Good morning" in t] == ["08:00"]           # and the next day is normal


def test_a_timebox_and_a_budget_speak_up_once():
    w = Week()
    w.until(0, "10:00")
    tid = w.do("add_task", title="Fix the bike", est_min=30).data["task_id"]
    w.do("start_task", task_id=tid, timebox_min=30)
    w.do("set_budget", category="food", amount_rupees=1000)
    w.do("log_payment", amount_rupees=850, merchant="Swiggy", category="food")
    w.until(0, "11:30")
    tether = [(at, text) for at, k, _, text in w.heard(0) if k == "tether"]
    assert 1 <= len(tether) <= 4 and tether[0][0] >= "10:20", tether
    money = [text for _, k, _, text in w.heard(0) if k == "money"]
    assert len(money) == 1 and "food" in money[0].lower()
    w.do("complete_task", task_id=tid, confirm=True)
    w.do("log_payment", amount_rupees=300, merchant="Zomato", category="food")
    w.until(1, "20:00")
    money = [text for day in (0, 1) for _, k, _, text in w.heard(day) if k == "money"]
    assert len(money) == 2                                              # at 80% and at 100%, once each
    assert not [1 for _, k, _, _ in w.heard(1) if k == "tether"]


def test_a_missed_call_is_not_lost():
    w = Week()
    w.until(0, "09:00")
    w.do("remind_me", text="Your interview is in ten minutes", at="09:50", call=True)
    w.until(0, "10:30")
    assert [at for at, _, rang, _ in w.heard(0) if rang] == ["09:50"]
    offer = w.phone.rang[0]
    assert offer.reason == "Your interview is in ten minutes"
    assert w.calls.get(offer.call_id)["status"] == "missed"
    assert any("interview" in m["text"].lower() for m in w.lp.conversation.thread())          # it's in the chat to read
