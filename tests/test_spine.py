"""v0.3 Spine: typed commands, the scheduler heartbeat, metrics and the HTTP API."""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from lifepilot.commands import CommandError
from lifepilot.config import Settings
from lifepilot.core import LifePilot
from lifepilot.ledger import Ledger
from lifepilot.metrics import baseline
from lifepilot.scheduler import Scheduler

IST = ZoneInfo("Asia/Kolkata")
NOW = datetime(2026, 12, 21, 15, 0, tzinfo=IST)  # a Monday


@pytest.fixture
def lp():
    return LifePilot(Settings(use_activitywatch=False), Ledger(":memory:"))


def run(lp, name, now=NOW, **args):
    return lp.commands.run(name, args, now=now, actor="concierge", source="call")


# ---------------------------------------------------------------- commands
def test_every_command_has_a_tool_schema(lp):
    schemas = lp.commands.schemas()
    names = {s["name"] for s in schemas}
    assert {"add_task", "extend_timebox", "move_task", "complete_task", "log_payment",
            "capture_idea", "schedule_followup"} <= names
    for s in schemas:
        assert s["description"] and s["input_schema"]["type"] == "object"
        assert s["input_schema"]["additionalProperties"] is False


def test_negotiation_writes_events_that_point_back_to_the_words(lp):
    a = run(lp, "add_task", title="Write portfolio about page", est_min=25).data["task_id"]
    b = run(lp, "add_task", title="Renew bus pass", due="today 6pm").data["task_id"]
    run(lp, "start_task", task_id=a, timebox_min=25)
    said = "give me 20 more minutes and push the bus pass to tomorrow"
    ext = lp.commands.run("extend_timebox", {"minutes": 20}, now=NOW + timedelta(minutes=25),
                          actor="concierge", source="call", utterance=said)
    mv = lp.commands.run("move_task", {"task_id": b, "due": "tomorrow 9am"}, now=NOW + timedelta(minutes=25),
                         actor="concierge", source="call", utterance=said)
    assert ext.ok and "20 more minutes" in ext.message
    assert lp.ledger.one("SELECT timebox_min FROM tasks WHERE id=?", a)["timebox_min"] == 45
    due = datetime.fromisoformat(lp.ledger.one("SELECT due FROM tasks WHERE id=?", b)["due"])
    assert (due.date(), due.hour) == ((NOW + timedelta(days=1)).date(), 9)
    assert "tomorrow" in mv.message
    # the why chain: rescheduled <- command.received (with the words)
    moved = lp.ledger.event(mv.events[-1])
    assert moved.type == "task.rescheduled" and moved.actor == "concierge"
    cmd = lp.ledger.event(moved.cause)
    assert cmd.type == "command.received" and cmd.payload["utterance"] == said and cmd.payload["source"] == "call"


def test_drop_needs_confirmation(lp):
    tid = run(lp, "add_task", title="Old errand").data["task_id"]
    first = run(lp, "drop_task", task_id=tid)
    assert first.needs_confirmation and not first.ok and "Old errand" in first.message
    assert lp.ledger.one("SELECT status FROM tasks WHERE id=?", tid)["status"] == "open"
    second = run(lp, "drop_task", task_id=tid, confirm=True)
    assert second.ok
    assert lp.ledger.one("SELECT status FROM tasks WHERE id=?", tid)["status"] == "dropped"


def test_bad_arguments_are_refused_in_plain_words(lp):
    with pytest.raises(CommandError, match="needs minutes"):
        run(lp, "extend_timebox")
    with pytest.raises(CommandError, match="doesn't take"):
        run(lp, "complete_task", task_id=1, colour="red")
    with pytest.raises(CommandError, match="nothing is running"):
        run(lp, "extend_timebox", minutes=10)
    with pytest.raises(CommandError, match="no open task"):
        run(lp, "complete_task", task_id=999)
    with pytest.raises(CommandError, match="one of"):
        run(lp, "log_payment", amount_rupees=50, category="snacks")
    with pytest.raises(CommandError, match="unknown command"):
        run(lp, "launch_rocket")


def test_read_only_commands_write_nothing(lp):
    run(lp, "add_task", title="Read chapter 4")
    before = lp.ledger.one("SELECT COUNT(*) AS n FROM events")["n"]
    for name in ("what_now", "list_tasks", "plan_today", "money_summary"):
        assert run(lp, name).ok
    assert lp.ledger.one("SELECT COUNT(*) AS n FROM events")["n"] == before


def test_payments_and_ideas_through_commands(lp):
    r = run(lp, "log_payment", amount_rupees=380, merchant="Swiggy", upi_ref="400012345678")
    assert r.ok and "food" in r.message
    dup = run(lp, "log_payment", amount_rupees=380, merchant="Swiggy", upi_ref="400012345678")
    assert dup.data["duplicate"]
    unsure = run(lp, "log_payment", amount_rupees=500, merchant="Arjun")
    assert "needs a label" in unsure.message
    run(lp, "label_payment", txn_id=unsure.data["txn_id"], category="food")
    assert lp.ledger.merchant_category("Arjun") == "food"
    idea = run(lp, "capture_idea", text="a focus playlist that follows my task")
    assert lp.ledger.one("SELECT verbatim FROM ideas WHERE id=?", idea.data["idea_id"])["verbatim"].startswith("a focus")


def test_capture_command_keeps_the_cause_chain(lp):
    r = run(lp, "capture", text="submit DBMS assignment by 5pm, paid 240 at Sharma Kirana")
    kinds = [i["kind"] for i in r.data["items"]]
    assert kinds == ["task", "money"]
    received = lp.ledger.one("SELECT * FROM events WHERE type='capture.received'")
    assert lp.ledger.event(received["cause"]).type == "command.received"


# ---------------------------------------------------------------- scheduler
def test_followup_fires_once_when_due(lp):
    run(lp, "schedule_followup", about="the DBMS assignment", in_minutes=30)
    sched = Scheduler(lp)
    assert [n.kind for n in sched.due(NOW + timedelta(minutes=10))] == []
    due = sched.due(NOW + timedelta(minutes=31))
    assert [n.kind for n in due] == ["followup"] and "DBMS" in due[0].text and due[0].id
    assert [n.kind for n in sched.due(NOW + timedelta(minutes=32))] == []


def test_shadow_mode_chief_delivers_nothing_but_predicts(lp):
    run(lp, "add_task", title="Submit DBMS assignment", due="today 3:20pm", priority="high", est_min=40,
        now=NOW - timedelta(minutes=20))
    notices = Scheduler(lp).due(NOW)
    assert [n.kind for n in notices if n.kind == "chief"] == []
    assert lp.ledger.one("SELECT COUNT(*) AS n FROM predictions")["n"] == 1


def test_chief_delivers_when_shadow_mode_is_off():
    lp = LifePilot(Settings(use_activitywatch=False, shadow_mode=False), Ledger(":memory:"))
    lp.commands.run("add_task", {"title": "Submit DBMS assignment", "due": "today 3:20pm",
                                 "priority": "high", "est_min": 40}, now=NOW - timedelta(minutes=20))
    sched = Scheduler(lp)
    notices = sched.due(NOW)
    assert [n.rung for n in notices if n.kind == "chief"] == ["call-style ring"]
    assert [n.kind for n in sched.due(NOW + timedelta(minutes=1))] == []  # it has said so already
    assert sched.notices()[0]["kind"] == "chief"


def test_debrief_once_a_day_and_not_hours_late(lp):
    sched = Scheduler(lp)
    at = NOW.replace(hour=22, minute=0)
    assert [n.kind for n in sched.due(at - timedelta(minutes=1))] == []
    assert [n.kind for n in sched.due(at + timedelta(minutes=1))] == ["debrief"]
    assert [n.kind for n in sched.due(at + timedelta(minutes=30))] == []
    late = Scheduler(lp)
    assert [n.kind for n in late.due(at + timedelta(days=1, hours=3))] == []


# ------------------------------------------------------------------ metrics
def test_baseline_counts_forgotten_and_late(lp):
    run(lp, "add_task", title="Pay electricity bill", due="today 4pm", now=NOW - timedelta(days=3))
    late = run(lp, "add_task", title="Submit form", due="today 4pm", now=NOW - timedelta(days=2)).data["task_id"]
    run(lp, "complete_task", task_id=late, confirm=True, now=NOW - timedelta(days=1))  # the person said yes
    m = baseline(lp, days=7, now=NOW)
    assert m["tasks"]["created"] == 2
    assert m["tasks"]["completed_late"] == 1
    assert m["tasks"]["forgotten"] == 1


# ---------------------------------------------------------------------- API
@pytest.fixture
def client(lp):
    from fastapi.testclient import TestClient

    from lifepilot.server import build_api
    with TestClient(build_api(lp, token="s3cret", heartbeat_s=None)) as c:
        c.headers["Authorization"] = "Bearer s3cret"
        yield c


def test_api_needs_the_token(lp, client):
    from fastapi.testclient import TestClient

    from lifepilot.server import build_api
    with TestClient(build_api(lp, token="s3cret", heartbeat_s=None)) as anon:
        assert anon.get("/health").json()["ok"]
        assert anon.get("/v1/tasks").status_code == 401
        assert anon.get("/v1/tasks", headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert client.get("/v1/tasks").status_code == 200


def test_api_capture_command_and_why(client):
    r = client.post("/v1/capture", json={"text": "renew bus pass tomorrow, paid 99 for chai to Raju"})
    assert r.status_code == 200 and [i["kind"] for i in r.json()["items"]] == ["task", "money"]
    tid = r.json()["items"][0]["id"]
    r = client.post("/v1/commands/move_task", json={
        "args": {"task_id": tid, "due": "day after tomorrow 10am"}, "utterance": "move it a day", "source": "app"})
    assert r.status_code == 200 and r.json()["ok"]
    chain = client.get(f"/v1/why/{r.json()['events'][-1]}").json()
    assert [e["type"] for e in chain] == ["task.rescheduled", "command.received"]
    assert chain[1]["payload"]["utterance"] == "move it a day"
    assert client.post("/v1/commands/extend_timebox", json={"args": {}}).status_code == 422
    assert client.post("/v1/commands/nope", json={}).status_code == 404
    tools = client.get("/v1/commands").json()
    assert any(t["name"] == "move_task" for t in tools)


def test_api_read_endpoints(client):
    client.post("/v1/capture", json={"text": "submit DBMS assignment by 5pm"})
    assert client.get("/v1/now").json()["next_best"]["task_id"]
    assert client.get("/v1/plan").json()["slots"]
    assert client.get("/v1/money?period=week").json()["count"] == 0
    assert client.get("/v1/money?period=year").status_code == 422
    assert "debrief" in client.get("/v1/debrief").json()["text"].lower()
    assert client.get("/v1/metrics?days=7").json()["tasks"]["created"] == 1
    assert client.get("/v1/notices").json() == []
    assert "capture.received" in [e["type"] for e in client.get("/v1/events?limit=10").json()]
