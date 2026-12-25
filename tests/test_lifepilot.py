import sqlite3
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from lifepilot.config import Settings
from lifepilot.core import LifePilot
from lifepilot.ledger import Ledger
from lifepilot.router.rules import parse_due, route, split_items
from lifepilot.router.schema import Item

IST = ZoneInfo("Asia/Kolkata")
NOW = datetime(2026, 12, 19, 12, 30, tzinfo=IST)  # a Saturday

DUMP = ("Need to submit the DBMS assignment by 5pm today, call mom tonight and renew bus pass tomorrow. "
        "Paid ₹240 at Sharma Kirana, 380 on Swiggy, sent 500 to Arjun. 99 for chai to Raju. "
        "Idea: a focus playlist that changes with whatever task I'm on")


@pytest.fixture
def lp():
    return LifePilot(Settings(use_activitywatch=False), Ledger(":memory:"))


# ------------------------------------------------------------------ router
def test_blueprint_dump_splits_into_eight_items():
    kinds = [i.kind for i in route(DUMP, NOW)]
    assert kinds == ["task"] * 3 + ["money"] * 4 + ["idea"]


def test_task_details():
    t = route(DUMP, NOW)[0]
    assert t.title == "Submit the DBMS assignment"
    assert t.due == NOW.replace(hour=17, minute=0, second=0)
    assert t.priority == "high" and t.est_min == 90


def test_money_categories_and_confidence():
    money = [i for i in route(DUMP, NOW) if i.kind == "money"]
    got = [(m.amount_paise, m.merchant, m.category) for m in money]
    assert got == [(24000, "Sharma Kirana", "groceries"), (38000, "Swiggy", "food"),
                   (50000, "Arjun", None), (9900, "Raju", "food")]
    assert money[2].confidence < 0.6


def test_amount_with_thousands_separator_is_not_split():
    items = route("spent 1,250.50 on myntra for shoes", NOW)
    assert len(items) == 1 and items[0].amount_paise == 125050 and items[0].category == "clothing"


def test_future_payment_is_a_task_not_spending():
    (it,) = route("pay electricity bill rs. 1200 by monday", NOW)
    assert it.kind == "task" and it.due.date().isoformat() == "2026-12-21"


REPORT, PAID = ("task", "Submit the lab report"), ("money", 24000)
TUNE = "a playlist that changes with whatever I'm working on"


@pytest.mark.parametrize("text, last", [
    (f"ok so I need to submit the lab report by tomorrow 5pm, I paid 240 at Big Bazaar, and an idea: {TUNE}", "idea"),
    (f"Um, submit the lab report by tomorrow 5pm, paid 240 at Big Bazaar, idea: {TUNE}", "idea"),
    (f"I've got to submit the lab report by tomorrow 5pm. I paid ₹240 at Big Bazaar. I had an idea, {TUNE}", "idea"),
    (f"- submit the lab report by tomorrow 5pm\n- paid 240 at Big Bazaar\n- idea for {TUNE}", "idea"),
    (f"1. Submit the lab report by tomorrow 5pm\n2. Paid 240 at Big Bazaar\n3) Another idea: {TUNE}", "idea"),
    (f"I should submit the lab report by tomorrow 5pm, I paid 240 at Big Bazaar, and {TUNE}", "note"),
    (f"I must submit the lab report by tomorrow 5pm and I paid 240 at Big Bazaar and {TUNE}", "note")])
def test_nothing_said_in_a_brain_dump_goes_missing(text, last):
    report, paid, tune = route(text, NOW)
    assert (report.kind, report.title) == REPORT and report.due.hour == 17
    assert (paid.kind, paid.amount_paise) == PAID and paid.merchant == "Big Bazaar"
    assert tune.kind == last and tune.text.endswith(TUNE)
    if last == "idea":
        assert tune.title == TUNE[0].upper() + TUNE[1:]


@pytest.mark.parametrize("text, kinds", [
    ("The meeting went well, paid 240 at Big Bazaar, call Mom", ["note", "money", "task"]),
    ("Dentist at 4 tomorrow, paid 240 at Big Bazaar", ["task", "money"]),
    ("paid 240 at Big Bazaar, the electrician's number is on the fridge", ["money", "note"]),
    ("idea: a map of chai stalls, with ratings, and I paid 60 for chai", ["idea", "money"]),
    # one thing, however many commas
    ("Had lunch with Ravi, paid 240", ["money"]), ("Yesterday evening, paid 240 at Big Bazaar", ["money"]),
    ("paid 240 at Marks and Spencer for a new shirt", ["money"]), ("paid 240 for bread and a big packet of milk", ["money"]),
    ("paid 500 at Sharma's, groceries for the whole month", ["money"]), ("paid 500 to Ravi, he'll pay me back next week", ["money"]),
    ("After class, I need to buy milk", ["task"]), ("tomorrow at 5, call mom", ["task"]), ("good idea, let's do that", ["note"])])
def test_what_belongs_together_stays_together(text, kinds):
    assert [i.kind for i in route(text, NOW)] == kinds


def test_a_day_is_nobody_you_paid():
    (it,) = route("On Friday, paid 200 to Ravi", NOW)
    assert it.merchant == "Ravi"


def test_idea_kept_whole():
    (it,) = route("idea: an app that tracks chai breaks, and maps them, then shares them", NOW)
    assert it.kind == "idea" and "shares them" in it.text


@pytest.mark.parametrize("text,expect", [
    ("tonight", NOW.replace(hour=21, minute=0, second=0)),
    ("tomorrow 9am", (NOW + timedelta(days=1)).replace(hour=9, minute=0, second=0)),
    ("by 11am", (NOW + timedelta(days=1)).replace(hour=11, minute=0, second=0)),  # already past today
    ("friday", datetime(2026, 12, 25, 23, 59, tzinfo=IST)),
    ("in 2 hours", NOW + timedelta(hours=2)),
    ("25/12", datetime(2026, 12, 25, 23, 59, tzinfo=IST)),
])
def test_parse_due(text, expect):
    due, _, _ = parse_due(text, NOW)
    assert due == expect


def test_split_keeps_unanchored_clauses_together():
    assert split_items("buy milk and eggs") == ["buy milk and eggs"]


# ------------------------------------------------------------------ ledger
def test_ledger_is_append_only():
    lg = Ledger(":memory:")
    eid = lg.record("note.captured", "user", {"text": "hi"}, ts=NOW)
    with pytest.raises(sqlite3.DatabaseError):
        lg.db.execute("UPDATE events SET type='x' WHERE id=?", (eid,))
    with pytest.raises(sqlite3.DatabaseError):
        lg.db.execute("DELETE FROM events")


def test_rebuild_reproduces_views(lp):
    lp.capture(DUMP, now=NOW)
    tid = lp.ledger.one("SELECT id FROM tasks LIMIT 1")["id"]
    lp.focus.complete(tid, NOW)
    before = [tuple(r) for r in lp.ledger.query("SELECT id,status,title FROM tasks ORDER BY id")]
    lp.ledger.rebuild()
    after = [tuple(r) for r in lp.ledger.query("SELECT id,status,title FROM tasks ORDER BY id")]
    assert before == after


# ------------------------------------------------------------------- money
def test_upi_reference_dedupe(lp):
    it = Item("money", "₹240 Sharma Kirana", amount_paise=24000, merchant="Sharma Kirana",
              category="groceries", confidence=0.95)
    _, first = lp.money.log(it, NOW, source="sms", upi_ref="434512345678")
    _, second = lp.money.log(it, NOW, source="statement:sbi", upi_ref="434512345678")
    assert first and not second
    assert lp.ledger.one("SELECT COUNT(*) c FROM transactions")["c"] == 1


def test_no_reference_dedupe_within_three_minutes(lp):
    it = Item("money", "x", amount_paise=10000, merchant="A", category="food", confidence=0.9)
    assert lp.money.log(it, NOW, account="XX1234")[1]
    assert not lp.money.log(it, NOW + timedelta(minutes=2), account="XX1234")[1]
    assert lp.money.log(it, NOW + timedelta(minutes=10), account="XX1234")[1]


def test_merchant_memory_learns_once(lp):
    lp.capture("sent 500 to Arjun", now=NOW)
    (txn,) = lp.money.needs_label()
    lp.money.label(txn["id"], "food", NOW)
    assert lp.money.needs_label() == []
    res = lp.capture("paid 200 to arjun", now=NOW + timedelta(hours=1))
    assert res.captured[0].item.category == "food" and res.captured[0].item.confidence > 0.9


def test_money_summary(lp):
    lp.capture(DUMP, now=NOW)
    s = lp.money.summary(*lp.money.period("today", NOW))
    assert s["total_paise"] == 121900 and s["count"] == 4


# ------------------------------------------------------------------- focus
def test_next_best_is_the_deadline_task(lp):
    res = lp.capture(DUMP, now=NOW)
    assert res.next_best.title == "Submit the DBMS assignment"


def test_estimate_multiplier_learns(lp):
    for i in range(3):
        res = lp.capture(f"write report part {i} (60 min)", now=NOW)
        tid = res.captured[0].id
        lp.focus.start(tid, NOW)
        lp.focus.complete(tid, NOW + timedelta(minutes=78))
    assert lp.focus.estimate_multiplier() == (1.3, 3)
    assert lp.focus.realistic_minutes(30) == 39


# ------------------------------------------------------------------- chief
def test_chief_rings_when_deadline_at_risk_and_records_shadow_prediction(lp):
    lp.s.shadow_mode = True
    lp.capture("submit the DBMS assignment by 5pm today (40 min)", now=NOW)
    at = NOW.replace(hour=16, minute=10)
    (d,) = lp.check(at)
    assert d.rung == "call-style ring" and "due in 50 min" in d.reason
    assert lp.ledger.one("SELECT COUNT(*) c FROM predictions")["c"] == 1
    assert lp.check(at + timedelta(minutes=15)) == []  # cooldown: no nagging


def test_chief_holds_low_stakes_in_quiet_hours(lp):
    lp.capture("call mom by 11:45pm today", now=NOW)
    assert lp.check(NOW.replace(hour=23, minute=30)) == []


def test_interruption_budget(lp):
    s = lp.s
    s.interruption_budget = 1
    lp.capture("buy milk in 30 min", now=NOW)
    lp.capture("buy bread in 30 min", now=NOW)
    lp.capture("buy eggs in 115 min", now=NOW)
    assert len(lp.check(NOW + timedelta(minutes=16))) == 2       # said in one go, that's one interruption
    assert lp.check(NOW + timedelta(minutes=40)) == []           # and the day's only one


def test_grading_builds_trust(lp):
    lp.s.shadow_mode = True
    lp.capture("submit the DBMS assignment by 5pm today (40 min)", now=NOW)
    lp.check(NOW.replace(hour=16, minute=10))
    (p,) = lp.coach.ungraded()
    lp.coach.grade(p["id"], True, NOW)
    assert lp.coach.trust()["chief"] == (1.0, 1)


# ------------------------------------------------------------------- muse
def test_related_ideas_link(lp):
    lp.capture("idea: playlist that adapts to my focus level", now=NOW - timedelta(days=21))
    res = lp.capture("idea: a focus playlist that changes with whatever task I'm on", now=NOW)
    assert res.captured[0].related


def test_debrief_mentions_everything(lp):
    lp.capture(DUMP, now=NOW)
    text = lp.debrief(NOW.replace(hour=22))
    assert "Overdue" in text and "₹1,219" in text and "Money minute" in text and "focus playlist" in text
