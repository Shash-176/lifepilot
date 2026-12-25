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


@pytest.mark.parametrize("words,plain", [
    ("I finished the essay!", True), ("The essay is done", True), ("done", True), ("mark the essay as done", True),
    ("Tick it off", True), ("I've submitted the essay", True), ("I did it", True), ("essay ho gaya", True), ("हो गया", True),
    ("I finished the essay, what's next?", True), ("Done with the essay! Can you add milk to my list?", True),
    ("Should I start the lab report? The essay is done.", True), ("Is it late? I'm not done", False),
    ("the essay is finished except the ending", False), ("have I finished everything, or what's left?", False),
    ("I'm almost done with the essay", False), ("the essay isn't done", False), ("is the essay done?", False), ("I'm done for today", False),
    ("I'll be done when it's five", False), ("I think it's finished", False), ("nahi hua", False), ("what's next", False), (None, False)])
def test_saying_its_done_is_the_yes(lp, words, plain):
    tid = task(lp)
    r = lp.commands.run("complete_task", {"task_id": tid}, actor="assistant", source="chat:web", utterance=words, now=NOW)
    assert r.ok is plain and r.needs_confirmation is not plain and status(lp, tid) == ("done" if plain else "open")


def test_what_they_said_counts_only_while_they_are_there(lp):
    tid = task(lp)
    r = lp.commands.run("complete_task", {"task_id": tid}, actor="assistant", source="job:1", utterance="It's done", now=NOW)
    assert r.data["approval_id"] and status(lp, tid) == "open"
    # and never for what can't be taken back so easily
    r = lp.commands.run("drop_task", {"task_id": tid}, actor="assistant", source="chat:web", utterance="It's done, drop it", now=NOW)
    assert r.needs_confirmation and status(lp, tid) == "open"


@pytest.mark.parametrize("asked,answer,counts", [
    ("Drop “Book train tickets to Goa” for good?", "Yes.", True), ("Drop it for good? Say yes to confirm.", "Yes", False),
    ("Are you sure you want to drop the train tickets?", "Yes, drop it.", True),
    ("That's the train tickets. Shall I drop it for good?", "Haan, hata do", True), ("Remove the Goa tickets from your list?", "Yeah, go ahead", True),
    ("The train one? Shall I delete it? That can't be undone.", "yes, delete the train tickets", True),
    ("Kya main train tickets hata doon?", "हाँ, हटा दो", True), ("Shall I drop the train tickets?", "I'm sure, thanks", True),
    # not a yes, or more than one
    ("Drop the train tickets?", "No.", False), ("Drop the train tickets?", "Yes, but tomorrow", False), ("Drop the train tickets?", "Yes, don't", False),
    ("Drop the train tickets?", "Yes, drop the lab one", False), ("Drop the train tickets?", "Thanks!", False), ("Drop the train tickets?", None, False),
    ("Drop the train tickets?", "Train tickets to Goa", False), ("Drop the train tickets?", "keep it", False),
    # not that question
    ("", "Yes, drop it.", False), ("I can drop the train tickets.", "Yes", False), ("Shall I move the train tickets to Friday?", "Yes", False),
    ("Drop the train tickets, or move them to Friday?", "Yes", False), ("Don't you want to drop the train tickets?", "Yes", False),
    ("Shall I drop the lab report?", "Yes", False), ("Shall I drop the call to Riya?", "Yes", False), ("Shall I delete the train reminder?", "Yes", False),
    ("Drop the train tickets? Your lab report is due at five, and you have two hours left until then. Shall I start it?", "Yes", False),
    ("Shall I drop the train tickets? Oh, and by the way, your lab report is due at five and needs two hours.", "Yes", False)])
def test_a_yes_to_its_own_question_isnt_asked_for_again(lp, asked, answer, counts):
    """The model asked by itself, before it picked the tool. The tool then doesn't ask a second time."""
    tid = task(lp, "Book train tickets to Goa")
    for other in ("Write the lab report", "Call Riya about the trip", "Call Riya about the rent"):
        task(lp, other)
    r = lp.commands.run("drop_task", {"task_id": tid}, actor="assistant", source="chat:web", utterance=answer, asked=asked, now=NOW)
    assert r.ok is counts and r.needs_confirmation is not counts and status(lp, tid) == ("dropped" if counts else "open")


@pytest.mark.parametrize("asked,answer,counts", [
    ("Did you finish the essay?", "Yes!", True), ("Shall I mark the essay done?", "Yes, mark it done", True), ("Is the essay done?", "haan", True),
    ("Hi Asha. How's the essay going, is it done?", "Yep", True), ("Essay ho gaya?", "Ji haan", True), ("Have you submitted the essay?", "yes I did", True),
    ("Did you finish the essay?", "Almost", False), ("Are you going to finish the essay today?", "Yes", False), ("Is the essay almost done?", "Yes", False),
    ("Do you want to finish the essay first?", "Yes", False), ("Is there anything left to be done for the essay?", "Yes", False),
    ("Shall we start the essay?", "Yes", False), ("Did you finish the lab report?", "Yes", False), ("Will the essay be done by five?", "Yes", False)])
def test_yes_its_done(lp, asked, answer, counts):
    tid = task(lp, "Finish the history essay")
    task(lp, "Write the lab report")
    r = lp.commands.run("complete_task", {"task_id": tid}, actor="concierge", source="call:x", utterance=answer, asked=asked, now=NOW)
    assert r.ok is counts and status(lp, tid) == ("done" if counts else "open")


def test_such_a_yes_is_for_tasks_only_and_while_they_are_there(lp):
    tid = task(lp, "Book train tickets")
    rid = lp.commands.run("create_routine", {"name": "Train tickets", "action": "remind", "text": "Book them", "at": "9am"}, now=NOW).data["routine_id"]
    say = {"utterance": "Yes, drop it.", "asked": "Drop the train tickets?", "now": NOW, "actor": "assistant"}
    assert lp.commands.run("delete_routine", {"routine_id": rid}, source="chat:web", **say).needs_confirmation
    assert lp.commands.run("drop_task", {"task_id": tid}, source="job:1", **say).data["approval_id"]
    lp.commands.policy.set_rule("drop_task", "assistant", "never")
    assert not lp.commands.run("drop_task", {"task_id": tid}, source="chat:web", **say).ok and status(lp, tid) == "open"


@pytest.mark.parametrize("words,rule,at_once", [
    ("From now on you can mark things done without asking me.", ("complete_task", "do"), True),
    ("Stop asking me before you add things", ("add_task", "do"), True),
    ("From now on, always ask me before you move a task.", ("move_task", "ask"), True),
    ("check with me before changing a deadline", ("move_task", "ask"), True),
    ("never start a task by yourself", ("start_task", "never"), True),
    ("Stop asking me about everything", ("*", "do"), False),              # too broad to take at a word
    ("mark the essay done", ("complete_task", "do"), False),              # that's about the essay
    ("what's my plan", ("move_task", "never"), False)])
def test_a_rule_in_their_own_words_needs_no_second_yes(lp, words, rule, at_once):
    command, decision = rule
    r = lp.commands.run("set_rule", {"command": command, "decision": decision}, actor="assistant", source="chat:web",
                        utterance=words, now=NOW)
    assert r.ok is at_once and r.needs_confirmation is not at_once
    assert lp.commands.policy.rule(command, "assistant") == (decision if at_once else None)


def test_a_rule_cant_promise_what_wont_happen(lp):
    from lifepilot.commands import CommandError
    with pytest.raises(CommandError, match="whatever the rule"):
        lp.commands.run("set_rule", {"command": "drop_task", "decision": "do"}, actor="assistant", source="chat:web",
                        utterance="from now on delete tasks without asking", now=NOW)


def test_a_task_marked_done_by_mistake_comes_back(lp):
    from lifepilot.commands import CommandError
    run = lambda name, **args: lp.commands.run(name, args, actor="assistant", source="chat:web", now=NOW)  # noqa: E731
    with pytest.raises(CommandError, match="no task was marked"):
        run("reopen_task")
    a, b = task(lp), run("add_task", title="Call the bank", due="tomorrow 11:00").data["task_id"]
    with pytest.raises(CommandError, match="still open"):
        run("reopen_task", task_id=a)
    run("start_task", task_id=a)
    for tid, name in ((a, "complete_task"), (b, "drop_task")):
        assert run(name, task_id=tid, confirm=True).ok
    assert "“Call the bank” is back on your list, due tomorrow 11:00 am" in run("reopen_task").message
    assert (status(lp, a), status(lp, b)) == ("done", "open")
    assert run("reopen_task", task_id=a).ok and status(lp, a) == "open"
    assert lp.ledger.one("SELECT finished, actual_min, started FROM tasks WHERE id=?", a)[:] == (None, None, None)
    lp.ledger.rebuild()
    assert (status(lp, a), status(lp, b)) == ("open", "open")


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
