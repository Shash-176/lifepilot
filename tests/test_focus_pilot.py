from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from lifepilot.config import Settings
from lifepilot.core import LifePilot
from lifepilot.ledger import Ledger
from lifepilot.senses.activitywatch import Activity, streak

IST = ZoneInfo("Asia/Kolkata")
NOW = datetime(2026, 12, 19, 15, 0, tzinfo=IST)


@pytest.fixture
def lp():
    return LifePilot(Settings(use_activitywatch=False), Ledger(":memory:"))


def add(lp, text, now=NOW):
    return lp.capture(text, now=now).captured[0].id


# --------------------------------------------------------------- timeboxes
def test_start_pause_resume_complete_accumulates_time(lp):
    tid = add(lp, "write portfolio about page (60 min)")
    lp.focus.start(tid, NOW)
    lp.focus.pause(tid, NOW + timedelta(minutes=25), breadcrumb="hero section done, next is projects")
    t = lp.ledger.one("SELECT * FROM tasks WHERE id=?", tid)
    assert t["worked_min"] == 25 and t["started"] is None and "projects" in t["breadcrumb"]
    assert lp.focus.need(t) == 35  # 60 planned - 25 worked
    lp.focus.start(tid, NOW + timedelta(hours=1))
    lp.focus.complete(tid, NOW + timedelta(hours=1, minutes=40))
    t = lp.ledger.one("SELECT * FROM tasks WHERE id=?", tid)
    assert t["status"] == "done" and t["actual_min"] == 65


def test_starting_another_task_pauses_the_first(lp):
    a, b = add(lp, "code the login page"), add(lp, "read chapter 4")
    lp.focus.start(a, NOW)
    lp.focus.start(b, NOW + timedelta(minutes=10))
    assert lp.focus.active()["id"] == b
    assert lp.ledger.one("SELECT worked_min FROM tasks WHERE id=?", a)["worked_min"] == 10


def test_per_kind_multiplier(lp):
    for i in range(3):
        tid = add(lp, f"code feature {i} (60 min)")
        lp.focus.start(tid, NOW)
        lp.focus.complete(tid, NOW + timedelta(minutes=78))
    for i in range(3):
        tid = add(lp, f"call person {i}")
        lp.focus.start(tid, NOW)
        lp.focus.complete(tid, NOW + timedelta(minutes=10))
    assert lp.focus.estimate_multiplier("coding") == (1.3, 3)
    assert lp.focus.estimate_multiplier("quick") == (1.0, 3)
    assert set(lp.focus.multipliers()) == {"coding", "quick"}


def test_old_database_views_rebuild_on_upgrade(tmp_path):
    db = tmp_path / "lp.db"
    lg = Ledger(db)
    lg.record("note.captured", "user", {"text": "hi"}, ts=NOW)
    lg.db.execute("UPDATE meta SET value='1' WHERE key='projection_version'")
    lg.db.commit()
    lg.db.close()
    lg2 = Ledger(db)
    assert lg2.one("SELECT text FROM notes")["text"] == "hi"


# ------------------------------------------------------------------ tether
def test_tether_patient_when_nothing_waits(lp):
    tid = add(lp, "code portfolio site")
    lp.focus.start(tid, NOW, timebox_min=25)
    assert lp.tick(NOW + timedelta(minutes=20)) is None          # patient: no chime at 80%
    assert lp.tick(NOW + timedelta(minutes=25)).rung == "soft chime"
    assert lp.tick(NOW + timedelta(minutes=26)) is None          # each rung once
    assert lp.tick(NOW + timedelta(minutes=32)).rung == "banner"


def test_tether_tight_when_a_deadline_waits(lp):
    add(lp, "submit the DBMS assignment by 5pm today (40 min)")
    tid = add(lp, "code portfolio site")
    lp.focus.start(tid, NOW, timebox_min=25)
    n = lp.tick(NOW + timedelta(minutes=20))
    assert n.rung == "soft chime" and "DBMS" in n.reason
    n = lp.tick(NOW + timedelta(minutes=30))   # banner and voice note are both late now: skip to ring
    assert n.rung == "call-style ring" and n.waiting_id is not None


def test_tether_jumps_to_ring_when_deadline_cant_wait(lp):
    add(lp, "submit the DBMS assignment by 4pm today (45 min)")
    tid = add(lp, "code portfolio site")
    lp.focus.start(tid, NOW, timebox_min=60)
    n = lp.tick(NOW + timedelta(minutes=5))
    assert n.rung == "call-style ring"


def test_tether_quiet_hours_cap(lp):
    late = NOW.replace(hour=23, minute=30)
    tid = add(lp, "read a novel", now=late)
    lp.focus.start(tid, late, timebox_min=20)
    assert lp.tick(late + timedelta(minutes=45)).rung == "soft chime"
    assert lp.tick(late + timedelta(minutes=60)) is None


def test_overrun_metric(lp):
    tid = add(lp, "code thing")
    lp.focus.start(tid, NOW, timebox_min=25)
    lp.focus.pause(tid, NOW + timedelta(minutes=33))
    assert lp.tether.overrun_stats(NOW.replace(hour=0).isoformat()) == (8.0, 1)


# ----------------------------------------------------------------- planner
def test_overflow_proposes_moving_a_medium_task(lp):
    late = NOW.replace(hour=20, minute=0)            # 120 min left before 22:00
    add(lp, "submit the DBMS assignment by 9:30pm today (90 min)", now=late)
    add(lp, "clean my room tonight (45 min)", now=late)
    plan = lp.planner.plan(late)
    assert plan.over_by == 15
    assert [s.title for s in plan.proposal] == ["Clean my room"]
    moved = plan.proposal[0].task_id
    new = lp.planner.move_to_tomorrow(moved, late)
    assert new.date() == (late + timedelta(days=1)).date()
    assert lp.planner.plan(late).over_by == 0


def test_plan_orders_running_task_first(lp):
    a = add(lp, "code thing (30 min)")
    add(lp, "submit report by 6pm today (60 min)")
    lp.focus.start(a, NOW)
    assert lp.planner.plan(NOW + timedelta(minutes=10)).slots[0].task_id == a


# ------------------------------------------------------ activity + shield
def test_activitywatch_streak():
    from datetime import timezone
    now = datetime(2026, 12, 19, 10, 52, tzinfo=timezone.utc)
    ev = lambda m, app, dur: {"timestamp": (now - timedelta(minutes=m)).isoformat(), "duration": dur, "data": {"app": app, "title": "x"}}
    events = [ev(1, "Code.exe", 60), ev(20, "Code.exe", 1080), ev(52, "Code.exe", 1860), ev(60, "chrome.exe", 400)]
    assert streak(events, now) == ("Code.exe", "x", 52)
    events = [ev(1, "Code.exe", 60), ev(30, "Code.exe", 60)]  # 28 min gap breaks it
    assert streak(events, now)[2] == 1


def test_deep_work_shield_holds_low_stakes(lp):
    lp.chief.activity = lambda: Activity("Code.exe", "portfolio", 52, afk=False)
    add(lp, "buy milk in 40 min")                                   # a chime-level ping
    add(lp, "submit the DBMS assignment by 3:50pm today (40 min)")  # at risk -> ring
    decisions = lp.check(NOW + timedelta(minutes=15))
    assert [d.rung for d in decisions] == ["call-style ring"]
    assert "Code.exe for 52 min" in decisions[0].reason
    assert [d.title for d in lp.chief.held] == ["Buy milk"]


def test_chief_ignores_the_task_you_are_on(lp):
    tid = add(lp, "submit the DBMS assignment by 3:50pm today (40 min)")
    lp.focus.start(tid, NOW)
    assert lp.check(NOW + timedelta(minutes=1)) == []
