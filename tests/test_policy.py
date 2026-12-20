"""Rules and approvals: do, ask or never, for you and for the assistant."""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from lifepilot.commands import Spec
from lifepilot.config import Settings
from lifepilot.core import LifePilot
from lifepilot.ledger import Ledger

IST = ZoneInfo("Asia/Kolkata")
NOW = datetime(2026, 12, 21, 15, 0, tzinfo=IST)


@pytest.fixture
def lp():
    return LifePilot(Settings(use_activitywatch=False, shadow_mode=False), Ledger(":memory:"))


def task(lp, title="Write report"):
    return lp.commands.run("add_task", {"title": title}, now=NOW).data["task_id"]


def status(lp, tid):
    return lp.ledger.one("SELECT status FROM tasks WHERE id=?", tid)["status"]


def test_you_can_complete_but_the_assistant_asks_first_on_a_call(lp):
    a, b = task(lp, "A"), task(lp, "B")
    assert lp.commands.run("complete_task", {"task_id": a}, now=NOW, source="app").ok
    r = lp.commands.run("complete_task", {"task_id": b}, actor="concierge", source="call:x", now=NOW)
    assert r.needs_confirmation and "“B”" in r.message and status(lp, b) == "open"
    r = lp.commands.run("complete_task", {"task_id": b, "confirm": True}, actor="concierge", source="call:x", now=NOW)
    assert r.ok and status(lp, b) == "done"


def test_in_the_background_ask_becomes_an_approval_card(lp):
    tid = task(lp)
    r = lp.commands.run("complete_task", {"task_id": tid, "confirm": True}, actor="chief", source="sweep", now=NOW)
    # a background agent can't confirm on your behalf
    assert r.needs_confirmation and status(lp, tid) == "open"
    pending = lp.commands.policy.pending(NOW)
    assert len(pending) == 1 and pending[0]["summary"] == "Mark “Write report” done"
    assert pending[0]["recommendation"].startswith("allow")
    res = lp.commands.policy.resolve(pending[0]["id"], "allow_once", now=NOW)
    assert res.ok and status(lp, tid) == "done"
    with pytest.raises(ValueError, match="already answered"):
        lp.commands.policy.resolve(pending[0]["id"], "deny", now=NOW)


def test_always_sets_a_rule_and_deny_does_nothing(lp):
    a, b, c = task(lp, "A"), task(lp, "B"), task(lp, "C")
    aid = lp.commands.run("complete_task", {"task_id": a}, actor="chief", source="sweep", now=NOW).data["approval_id"]
    assert lp.commands.policy.resolve(aid, "deny", now=NOW).ok and status(lp, a) == "open"
    aid = lp.commands.run("complete_task", {"task_id": b}, actor="chief", source="sweep", now=NOW).data["approval_id"]
    lp.commands.policy.resolve(aid, "always", now=NOW)
    assert status(lp, b) == "done"
    # from now on it just happens
    assert lp.commands.run("complete_task", {"task_id": c}, actor="chief", source="sweep", now=NOW).ok
    assert status(lp, c) == "done"


def test_approvals_expire_after_a_day(lp):
    tid = task(lp)
    lp.commands.run("complete_task", {"task_id": tid}, actor="chief", source="sweep", now=NOW)
    assert lp.commands.policy.pending(NOW + timedelta(hours=25)) == []


def test_dropping_always_needs_a_yes_even_with_a_do_rule(lp):
    tid = task(lp)
    lp.commands.policy.set_rule("drop_task", "assistant", "do", now=NOW)
    r = lp.commands.run("drop_task", {"task_id": tid}, actor="concierge", source="call:x", now=NOW)
    assert r.needs_confirmation and status(lp, tid) == "open"


def test_spoken_rules(lp):
    tid = task(lp)
    # setting a rule from a call is itself confirmed with the person
    r = lp.commands.run("set_rule", {"command": "move_task", "decision": "ask"}, actor="concierge", source="call:x", now=NOW)
    assert r.needs_confirmation
    r = lp.commands.run("set_rule", {"command": "move_task", "decision": "ask", "confirm": True,
                                     "said": "always check before moving my deadlines"},
                        actor="concierge", source="call:x", now=NOW)
    assert r.ok and "ask you first" in r.message
    r = lp.commands.run("move_task", {"task_id": tid, "due": "tomorrow 9am"}, actor="concierge", source="call:x", now=NOW)
    assert r.needs_confirmation
    # rules for you are separate: you still move it directly
    assert lp.commands.run("move_task", {"task_id": tid, "due": "tomorrow 9am"}, source="app", now=NOW).ok
    table = {row["command"]: row for row in lp.commands.policy.table()}
    assert table["move_task"]["assistant"] == "ask" and table["move_task"]["assistant_rule"]
    assert table["move_task"]["you"] == "do" and not table["move_task"]["you_rule"]


def test_never_moving_money(lp):
    pay = Spec("pay", "Pay someone", {"amount": {"type": "number"}}, ["amount"],
               lambda a, **k: None, moves_money=True)
    lp.commands.register(pay)
    lp.commands.policy.set_rule("*", "assistant", "do", now=NOW)
    lp.commands.policy.set_rule("*", "you", "do", now=NOW)
    for actor, source in (("user", "app"), ("concierge", "call:x"), ("chief", "sweep")):
        r = lp.commands.run("pay", {"amount": 10, "confirm": True}, actor=actor, source=source, now=NOW)
        assert not r.ok and "off-limits" in r.message
    assert lp.commands.policy.pending(NOW) == []


def test_unknown_rule_targets_are_refused(lp):
    from lifepilot.commands import CommandError
    with pytest.raises(CommandError):
        lp.commands.run("set_rule", {"command": "launch_rocket", "decision": "do"}, source="app", now=NOW)


def test_rules_and_approvals_api(lp):
    from fastapi.testclient import TestClient

    from lifepilot.server import build_api
    tid = task(lp)
    with TestClient(build_api(lp, token="t", heartbeat_s=None)) as c:
        c.headers["Authorization"] = "Bearer t"
        rules = c.get("/v1/rules").json()
        assert any(r["command"] == "complete_task" and r["assistant"] == "ask" for r in rules)
        assert c.put("/v1/rules", json={"command": "complete_task", "who": "assistant", "decision": "never"}).json()["ok"]
        assert c.post("/v1/commands/complete_task", json={"args": {"task_id": tid, "confirm": True},
                                                            "actor": "concierge", "source": "call:x"}).json()["ok"] is False
        assert c.request("DELETE", "/v1/rules", json={"command": "complete_task", "who": "assistant"}).json()["ok"]
        r = c.post("/v1/commands/complete_task", json={"args": {"task_id": tid}, "actor": "chief", "source": "sweep"})
        aid = r.json()["data"]["approval_id"]
        assert c.get("/v1/approvals").json()[0]["id"] == aid
        r = c.post(f"/v1/approvals/{aid}", json={"answer": "allow_once"})
        assert r.status_code == 200 and r.json()["ok"]
        assert c.post(f"/v1/approvals/{aid}", json={"answer": "deny"}).status_code == 409
        assert c.post("/v1/approvals/999", json={"answer": "deny"}).status_code == 404


def test_an_approval_for_a_closed_task_expires_instead_of_failing_later(lp):
    tid = task(lp)
    lp.commands.policy.set_rule("move_task", "assistant", "ask", actor="user", now=NOW)
    aid = lp.commands.run("move_task", {"task_id": tid, "due": "tomorrow 9am"}, actor="chief", source="sweep",
                          now=NOW).data["approval_id"]
    lp.commands.run("complete_task", {"task_id": tid}, now=NOW)
    assert lp.commands.policy.pending(NOW) == []
    with pytest.raises(ValueError, match="task is already closed"):
        lp.commands.policy.resolve(aid, "always", now=NOW)
    assert lp.commands.policy.rule("move_task", "assistant") == "ask"   # no rule from a dead card
