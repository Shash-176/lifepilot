"""Reaching the phone: it's told at once, and it knows ahead what to do if the laptop sleeps (reach.py)."""
import asyncio
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from lifepilot import calls as calls_mod
from lifepilot.calls import YOU_STARTED, CallManager, CallNotifier
from lifepilot.config import Settings
from lifepilot.core import LifePilot
from lifepilot.ledger import Ledger
from lifepilot.reach import Reach, ahead, stamp
from lifepilot.scheduler import FanOut, Notice, Scheduler
from lifepilot.server import build_api

from test_week import MONDAY, Week

IST = ZoneInfo("Asia/Kolkata")
NOW = datetime(2026, 12, 21, 15, 0, tzinfo=IST)


class Home:
    """The laptop's side with a clock that's set by hand, and one phone that asks."""
    def __init__(self, now=NOW, **settings):
        self.lp = LifePilot(Settings(use_activitywatch=False, **{"shadow_mode": False, **settings}), Ledger(":memory:"))
        self.lp.weather.refresh = lambda: None
        self.now = now
        self.lp.now = lambda: self.now
        self.calls, self.scheduler = CallManager(self.lp), Scheduler(self.lp)
        self.ringer = CallNotifier(self.calls, None)
        self.doors = FanOut(self.ringer)
        self.reach = Reach(self.lp, self.calls, self.beat)

    def do(self, command, /, **args):
        return self.lp.commands.run(command, args, now=self.now)

    async def beat(self):
        await self.scheduler.run(self.deliver)
        self.calls.expire()
        for note in await self.ringer.follow_up():
            await self.deliver(self.scheduler.send(note))

    async def deliver(self, notice):
        await self.doors.deliver(notice)

    def ask(self, after=None, known="", *, wait=0.0, **more):
        return asyncio.run(self.reach.wait("phone", after, known, wait_s=wait, every_s=0.01, **more))

    def later(self, minutes=1, *, listening=True):
        """Minutes pass, each with its heartbeat."""
        async def go():
            for _ in range(minutes):
                self.now += timedelta(minutes=1)
                if listening:
                    with self.calls.phone_listening("phone"):
                        await self.beat()
                else:
                    await self.beat()
        asyncio.run(go())


@pytest.fixture
def home():
    return Home()


# --------------------------------------------------------------- it knows ahead
def test_the_phones_own_alarms_are_exactly_what_the_laptop_sends():
    """Minute by minute through three busy days: what's coming up next is what then comes, with the same key and words."""
    w = Week()
    w.until(0, "08:30")
    w.do("remind_me", text="Call Mom", at="19:00")
    w.do("remind_me", text="Catch the train", at="tomorrow 05:00", call=True)
    w.do("create_routine", name="Drink water", action="remind", text="Drink some water", every_minutes=120, between="10:00-18:00")
    w.do("create_routine", name="Standup", action="call", text="Standup in five minutes", at="09:55", days="weekdays")
    w.do("add_task", title="Submit the history essay", due="today 17:00", est_min=60, priority="high")
    w.do("add_task", title="Send the lab report", due="tomorrow 08:00", est_min=30, priority="high")
    w.do("add_task", title="Dentist", due="tomorrow 16:00", appointment=True)
    w.do("schedule_followup", about="the presentation", at="13:30")
    missing, extra = [], []
    while w.now < MONDAY + timedelta(days=3):
        soon = {c.key: c for c in ahead(w.lp, w.now) if c.at <= w.now + timedelta(minutes=1)}
        seen = len(w.got)
        then = w.now + timedelta(minutes=1)
        w.until((then - MONDAY).days, then.strftime("%H:%M"))
        came = {key: (n, rang) for _, n, rang in w.got[seen:] for key in n.keys if n.kind != "missed"}
        for key, c in soon.items():
            if key not in came:
                extra.append(c)
            else:
                notice, rang = came[key]
                assert c.text in notice.text and c.call == (rang or w.calls.wants_call(notice)), (c, notice)
        for key, (notice, _) in came.items():
            if key not in soon and w.calls.wants_call(notice) or notice.kind in ("routine", "followup") and key not in soon:
                missing.append((w.now, notice))
        w.lp.ledger.db.commit()
    assert not missing and not extra
    kinds = {key.split(":")[0] for _, n, _ in w.got for key in n.keys}
    assert kinds >= {"routine", "followup", "task"}


def test_what_is_ahead_is_in_order_and_has_an_end(home):
    home.do("create_routine", name="Stretch", action="remind", text="Stretch", every_minutes=15)
    home.do("remind_me", text="Call Mom", at="19:00")
    coming = ahead(home.lp, NOW)
    assert len(coming) == 50 and coming == sorted(coming, key=lambda c: (c.at, c.key))
    assert [c.text for c in coming if c.at.hour == 19 and c.at.minute == 0] == ["⏰ Stretch", "⏰ Call Mom"]
    assert len({c.key for c in coming}) == 50


def test_practice_mode_leaves_only_what_you_asked_for():
    home = Home(shadow_mode=True)
    home.do("add_task", title="Submit the essay", due="today 20:00", est_min=60, priority="high")
    home.do("add_task", title="Dentist", due="tomorrow 16:00", appointment=True)
    assert [(c.at.strftime("%H:%M"), c.text) for c in ahead(home.lp, NOW)] == [
        ("15:00", "“Dentist” is at 4 pm, in 1 h."), ("15:50", "“Dentist” is at 4 pm, in 10 min.")]


def test_the_stamp_changes_only_when_the_plan_does(home):
    home.do("remind_me", text="Call Mom", at="19:00")
    first = stamp(ahead(home.lp, NOW))
    assert stamp(ahead(home.lp, NOW + timedelta(minutes=5))) == first
    home.do("remind_me", text="Call Dad", at="19:30")
    assert stamp(ahead(home.lp, NOW)) != first


# --------------------------------------------------------------- it's told
def test_a_new_phone_starts_from_now(home):
    asyncio.run(home.deliver(home.scheduler.send(Notice("routine", "banner", "⏰ Old news"))))
    got = home.ask()
    assert got["notices"] == [] and got["after"] > 0 and got["ahead"] == [] and got["stamp"]
    assert home.ask(got["after"], got["stamp"]) == {"now": got["now"], "after": got["after"], "notices": [], "calls": [],
                                                    "stamp": got["stamp"]}


def test_a_phone_that_knows_more_than_a_restored_backup_starts_from_now_too(home):
    home.scheduler.send(Notice("routine", "banner", "from before"), home.now)
    got = home.ask(after=5000)
    assert got["notices"] == [] and 0 < got["after"] < 5000
    home.scheduler.send(Notice("routine", "banner", "⏰ Call Mom"), home.now)
    assert [n["text"] for n in home.ask(after=got["after"], known=got["stamp"])["notices"]] == ["⏰ Call Mom"]


def test_a_reminder_arrives_while_the_question_is_open(home):
    home.do("remind_me", text="Call Mom", at="15:02")
    got = home.ask()
    assert [c["text"] for c in got["ahead"]] == ["⏰ Call Mom"]

    async def both():
        question = asyncio.create_task(home.reach.wait("phone", got["after"], got["stamp"], wait_s=5, every_s=0.01))
        await asyncio.sleep(0.05)
        assert not question.done() and home.calls.app_listening()
        home.now += timedelta(minutes=2)
        await home.beat()
        return await asyncio.wait_for(question, 1)
    news = asyncio.run(both())
    assert [(n["text"], n["keys"]) for n in news["notices"]] == [("⏰ Call Mom", [got["ahead"][0]["key"]])]
    assert news["ahead"] == [] and news["after"] > got["after"]
    assert home.ask(news["after"], news["stamp"])["notices"] == []           # told once


def test_the_phones_clock_can_run_the_heartbeat(home):
    """The phone's own alarm goes off at the minute and asks: the laptop doesn't wait for its next heartbeat."""
    home.do("remind_me", text="Leave for the station", at="15:01", call=True)
    got = home.ask()
    home.now += timedelta(minutes=1)
    news = home.ask(got["after"], got["stamp"], due=True)
    assert news["notices"] == [] and [(c["reason"], c["text"]) for c in news["calls"]] == [("Leave for the station",) * 2]


def test_it_says_which_tasks_are_open_so_that_old_notes_go(home):
    essay = home.do("add_task", title="Essay", due="17:00").data["task_id"]
    other = home.do("add_task", title="Report").data["task_id"]
    assert home.ask()["open"] == [essay, other]
    home.do("complete_task", task_id=essay)
    assert home.ask()["open"] == [other]


def test_what_happened_long_ago_is_left_to_the_chat(home):
    got = home.ask()
    asyncio.run(home.deliver(home.scheduler.send(Notice("money", "banner", "80% of the food budget is gone"))))
    home.now += timedelta(hours=11)
    assert [n["text"] for n in home.ask(got["after"], got["stamp"])["notices"]] == ["80% of the food budget is gone"]
    home.now += timedelta(hours=2)
    late = home.ask(got["after"], got["stamp"])
    assert late["notices"] == [] and late["after"] > got["after"]


# --------------------------------------------------------------- calls without a push service
def test_it_rings_a_phone_that_asks_and_says_so_only_once(home):
    got = home.ask()
    home.do("remind_me", text="Take the medicine", at="15:01", call=True)
    home.later()
    news = home.ask(got["after"], got["stamp"])
    assert [c["reason"] for c in news["calls"]] == ["Take the medicine"] and news["notices"] == []
    assert news["calls"][0]["keys"] == [got_key(home)]       # so a phone that rang by itself doesn't ring again
    call = news["calls"][0]["id"]

    async def picked_up_elsewhere():
        question = asyncio.create_task(home.reach.wait("phone", news["after"], news["stamp"], wait_s=5, every_s=0.01, ringing=call))
        await asyncio.sleep(0.05)
        assert not question.done()                       # it's ringing, and that's no news
        home.calls.answered(call)
        return await asyncio.wait_for(question, 1)
    assert asyncio.run(picked_up_elsewhere())["calls"] == []


def test_no_call_for_a_phone_that_is_gone(home, monkeypatch):
    monkeypatch.setattr(calls_mod, "APP_LISTEN_S", 0.0)
    got = home.ask()
    home.do("remind_me", text="Take the medicine", at="15:01", call=True)
    home.later(listening=False)
    assert home.lp.ledger.query("SELECT * FROM calls") == []
    assert [n["text"] for n in home.ask(got["after"], got["stamp"])["notices"]] == ["Take the medicine"]


def got_key(home):
    return "routine:{}:2026-12-21T15:01".format(home.lp.ledger.one("SELECT id FROM routines")["id"])


def rings(home):
    return [(c["reason"], c["status"], c["tries"], c["followed"]) for c in home.lp.ledger.query(
        "SELECT * FROM calls WHERE direction='outgoing' ORDER BY offered")]


def test_a_missed_call_rings_once_more_and_then_leaves_a_note(home):
    got = home.ask()
    home.do("remind_me", text="Take the medicine", at="15:01", call=True)
    home.later(2)                                                       # 15:02: nobody picked up
    assert rings(home) == [("Take the medicine", "missed", 1, None)]
    home.later(3)
    assert rings(home) == [("Take the medicine", "missed", 1, "again"), ("Take the medicine", "ringing", 2, None)]
    home.later(10)
    assert rings(home) == [("Take the medicine", "missed", 1, "again"), ("Take the medicine", "missed", 2, "note")]
    notes = [n for n in home.ask(got["after"], got["stamp"])["notices"]]
    assert [n["text"] for n in notes] == ["📞 You missed my call: Take the medicine"]
    assert notes[0]["keys"][0].startswith("call:")


def test_a_call_that_breaks_before_you_said_a_word_is_a_missed_one(home):
    got = home.ask()
    home.do("remind_me", text="Take the medicine", at="15:01", call=True)
    home.later()

    def picks_up_in_vain():
        ring = home.calls.pending()[0]["id"]
        home.calls.answered(ring)
        home.now += timedelta(seconds=20)
        home.calls.ended(ring, broke=True, transcript=[{"role": "assistant", "text": "Hi, it's time for"}])
        back = home.calls.offer(YOU_STARTED, direction="incoming", device="phone", again=ring).call_id
        home.calls.answered(back)                                       # it dials again by itself, in vain too
        home.calls.ended(back, broke=True)
    picks_up_in_vain()
    assert rings(home) == [("Take the medicine", "missed", 1, None)]
    home.later(3)
    assert rings(home) == [("Take the medicine", "missed", 1, "again"), ("Take the medicine", "ringing", 2, None)]
    picks_up_in_vain()
    home.later(5)
    assert rings(home)[1] == ("Take the medicine", "missed", 2, "note")
    assert [n["text"] for n in home.ask(got["after"], got["stamp"])["notices"]] == ["📞 My call didn't come through: Take the medicine"]


@pytest.mark.parametrize("how, said", [("hung up", []), ("broke", [{"role": "user", "text": "Yes, doing it now."}])])
def test_a_call_that_reached_you_is_done(home, how, said):
    home.do("remind_me", text="Take the medicine", at="15:01", call=True)
    home.later()
    ring = home.calls.pending()[0]["id"]
    home.calls.answered(ring)
    home.calls.ended(ring, broke=how == "broke", transcript=said)
    home.later(10)
    assert rings(home) == [("Take the medicine", "ended", 1, None)]


def test_a_computer_that_went_down_during_a_call(home):
    """Nobody closed it. The next start does, and a call you never heard still reaches you."""
    home.do("remind_me", text="Take the medicine", at="15:01", call=True)
    home.later()
    home.calls.answered(home.calls.pending()[0]["id"])
    yours = home.calls.offer(YOU_STARTED, direction="incoming").call_id
    home.calls.answered(yours)
    home.now += timedelta(seconds=90)
    home.calls.so_far(yours, [{"role": "user", "text": "What should I cook?"}], others=True)
    home.now += timedelta(minutes=5)
    home.calls.left_open()
    assert rings(home)[0] == ("Take the medicine", "missed", 1, None) and home.calls.get(yours)["duration_s"] == 90
    said = home.lp.conversation.thread()[-1]
    assert said["text"] == "🎙 Talk, 2 min\nYou: What should I cook?" and said["meta"]["others"]
    home.calls.so_far(yours, [])                                         # a last word that comes too late
    assert home.lp.ledger.kept(f"talk:{yours}") is None
    home.later()
    assert rings(home)[-1] == ("Take the medicine", "ringing", 2, None)


def test_declining_or_being_in_touch_is_an_answer(home):
    home.do("remind_me", text="Take the medicine", at="15:01", call=True)
    home.later()
    home.calls.declined(home.calls.pending()[0]["id"])
    home.later(20)
    assert rings(home) == [("Take the medicine", "declined", 1, None)]

    home.do("remind_me", text="Leave now", at="15:30", call=True)
    home.later(11)                                                       # 15:32
    assert rings(home)[-1][:2] == ("Leave now", "missed")
    home.do("add_task", title="Buy milk")                                # you're here after all
    home.later(10)
    assert rings(home)[-1] == ("Leave now", "missed", 1, "moot") and len(rings(home)) == 2


def test_the_evening_call_is_not_worth_ringing_twice():
    home = Home(NOW.replace(hour=20, minute=50))
    home.lp.routines.ensure_builtins()
    home.do("add_task", title="Submit the essay", due="today", est_min=20)
    home.later(30)
    assert [r[1:] for r in rings(home)] == [("missed", 1, "note")]


def test_one_ring_at_a_time(home):
    got = home.ask()
    for text in ("Take the medicine", "Leave now"):
        home.do("remind_me", text=text, at="15:01", call=True)
    home.later()
    news = home.ask(got["after"], got["stamp"])
    assert len(news["calls"]) == 1 and [n["text"] for n in news["notices"]] == ["Leave now"]


# --------------------------------------------------------------- over the network
def test_the_open_question_over_http(monkeypatch):
    lp = LifePilot(Settings(use_activitywatch=False, shadow_mode=False), Ledger(":memory:"))
    lp.weather.refresh = lambda: None
    calls = CallManager(lp)
    with TestClient(build_api(lp, token="t", heartbeat_s=None, calls=calls, notifier=CallNotifier(calls, None))) as c:
        c.headers["Authorization"] = "Bearer t"
        assert c.get("/v1/reach?device=my-phone", headers={"Authorization": "Bearer x"}).status_code == 401
        assert c.get("/v1/reach").status_code == 422
        first = c.get("/v1/reach?device=my-phone").json()
        began = time.monotonic()
        same = c.get("/v1/reach", params={"device": "my-phone", "after": first["after"], "stamp": first["stamp"], "wait": 0.3}).json()
        assert "ahead" not in same and same["stamp"] == first["stamp"] and 0.25 < time.monotonic() - began < 3
        soon = lp.now() + timedelta(minutes=2)
        c.post("/v1/commands/remind_me", json={"args": {"text": "Wake up", "at": soon.isoformat(), "call": True}})
        plan = c.get("/v1/reach", params={"device": "my-phone", "after": first["after"], "stamp": first["stamp"], "wait": 5}).json()
        assert [(a["text"], a["call"]) for a in plan["ahead"]] == [("Wake up", True)]
        lp.now = lambda: soon
        rung = c.get("/v1/reach", params={"device": "my-phone", "after": plan["after"], "stamp": plan["stamp"], "wait": 5, "due": True}).json()
        assert [x["reason"] for x in rung["calls"]] == ["Wake up"]
        assert c.post(f"/v1/calls/{rung['calls'][0]['id']}/decline").status_code == 200
