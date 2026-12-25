"""Things LifePilot does on the phone or tab you're using: who may ask, how a step travels, and what needs a yes."""
import asyncio
import threading
import time

import pytest
from fastapi.testclient import TestClient

from lifepilot.chatmodels import ToolCall, Turn
from lifepilot.commands import CommandError
from lifepilot.config import Settings
from lifepilot.core import LifePilot
from lifepilot.ledger import Ledger
from lifepilot.phone import ACTIONS, Phone, PhoneError
from lifepilot.server import build_api

DEVICE = "phone-1234"


@pytest.fixture
def lp():
    return LifePilot(Settings(use_activitywatch=False, shadow_mode=False), Ledger(":memory:"))


def phone_that(answers, can=ACTIONS):
    """A phone that answers each step at once. `answers` gets the step and returns (ok, message, data)."""
    seen = []

    def send(step):
        seen.append(step)
        ok, message, data = answers(step)
        threading.Thread(target=lambda: phone.did(step["id"], ok=ok, message=message, data=data), daemon=True).start()
    phone = Phone(can, send)
    phone.seen = seen
    return phone


def test_a_step_travels_and_comes_back(lp):
    phone = phone_that(lambda s: (True, f"Opened {s['args']['name']}.", {"package": "com.x"}))
    with lp.phones.here("chat:app", phone):
        res = lp.commands.run("open_app", {"name": "YouTube"}, source="chat:app")
    assert res.ok and res.message == "Opened YouTube." and res.data == {"package": "com.x"}
    assert phone.seen[0]["type"] == "do" and phone.seen[0]["action"] == "open_app"


def test_only_from_the_conversation_on_that_phone(lp):
    phone = phone_that(lambda s: (True, "", None), can=["open_app", "launch_rocket"])
    with lp.phones.here("chat:app", phone):
        assert phone.can == {"open_app"}
        offered = {t["name"] for t in lp.commands.schemas("chat:app")}
        assert "open_app" in offered and "torch" not in offered
        assert "open_app" not in {t["name"] for t in lp.commands.schemas("chat:web")}
        for source, action in (("chat:web", "open_app"), ("chat:app", "torch"), ("api", "open_app")):
            with pytest.raises(CommandError, match="LifePilot app on their phone"):
                lp.commands.run(action, {"name": "x", "on": True} if action == "torch" else {"name": "x"}, source=source)
    with pytest.raises(CommandError):
        lp.commands.run("open_app", {"name": "x"}, source="chat:app")        # the phone has gone


def test_a_reply_to_someone_asks_first_and_a_filled_in_text_does_not(lp):
    phone = phone_that(lambda s: (True, "Done.", None))
    with lp.phones.here("chat:app", phone):
        asked = lp.commands.run("answer_notification", {"who": "Riya", "text": "On my way"}, source="chat:app")
        assert asked.needs_confirmation and "On my way" in asked.message and phone.seen == []
        lp.commands.run("text_someone", {"who": "Riya", "text": "On my way"}, source="chat:app")
        lp.commands.run("answer_notification", {"who": "Riya", "text": "On my way", "confirm": True}, source="chat:app")
    assert [s["action"] for s in phone.seen] == ["text_someone", "answer_notification"]
    assert "confirm" not in phone.seen[1]["args"]


def test_what_can_go_wrong_is_said_plainly(lp, monkeypatch):
    phone = phone_that(lambda s: (False, "Two people fit: Riya Shah and Riya Rao.", {"people": ["Riya Shah", "Riya Rao"]}))
    with lp.phones.here("chat:app", phone):
        res = lp.commands.run("phone_call", {"who": "Riya"}, source="chat:app")
        assert not res.ok and "Riya Rao" in res.message
        for name, args, says in (("set_alarm", {}, "needs a time"), ("open_link", {"url": "file:///etc/passwd"}, "https"),
                                 ("open_link", {"url": "javascript:alert(1)"}, "https")):
            with pytest.raises(CommandError, match=says):
                lp.commands.run(name, args, source="chat:app")
    monkeypatch.setitem(ACTIONS, "torch", ACTIONS["torch"].__class__("torch", "", wait_s=0.05))
    silent = Phone(["torch"], lambda step: None)
    with pytest.raises(PhoneError, match="didn't answer"):
        silent.do("torch", {"on": True})


def test_hanging_up_frees_whoever_was_waiting():
    phone = Phone(["torch"], lambda step: None)
    out = []

    def ask():
        try:
            phone.do("torch", {"on": True})
        except PhoneError as exc:
            out.append(str(exc))
    t = threading.Thread(target=ask)
    t.start()
    time.sleep(0.05)
    phone.gone()
    t.join(2)
    assert out == ["the phone went away before it answered"]
    with pytest.raises(PhoneError, match="isn't connected"):
        phone.do("torch", {"on": True})
    assert phone.did("nope", ok=True) is False


class Model:
    provider, model = "fake", "fake-1"

    def __init__(self, *turns):
        self.turns, self.tools = list(turns), []

    def respond(self, system, messages, tools):
        self.tools.append({t["name"] for t in tools})
        return self.turns.pop(0)


def test_typing_from_the_phone(lp):
    """The chat waits for its answer while the phone picks up the step, does it, and reports back."""
    model = Model(Turn("", [ToolCall("open_app", {"name": "Maps"}, "1")]), Turn("Maps is open."), Turn("Hi."))
    lp.conversation._model = model
    with TestClient(build_api(lp, token="s3cret", heartbeat_s=None)) as client:
        client.headers["Authorization"] = "Bearer s3cret"
        done = []

        def phone():
            for step in client.get(f"/v1/phone/do?device={DEVICE}&wait=5").json():
                done.append(step)
                assert client.post("/v1/phone/did", json={"device": DEVICE, "id": step["id"], "ok": True,
                                                          "message": "Opened Maps."}).json()["ok"]
        t = threading.Thread(target=phone, daemon=True)
        t.start()
        r = client.post("/v1/chat", json={"text": "open maps", "door": "app", "device": DEVICE, "can": ["open_app"]})
        t.join(5)
        assert r.json()["messages"][-1]["text"] == "Maps is open." and done[0]["args"] == {"name": "Maps"}
        # afterwards nothing is left to do, and a late answer goes nowhere
        assert client.get(f"/v1/phone/do?device={DEVICE}&wait=0").json() == []
        assert client.post("/v1/phone/did", json={"device": DEVICE, "id": "x", "ok": True}).json() == {"ok": False}
        # from a door that can't do anything, the model isn't offered any of it
        client.post("/v1/chat", json={"text": "hello", "door": "web"})
    assert "open_app" in model.tools[0] and not model.tools[2] & set(ACTIONS)
    assert asyncio.iscoroutinefunction(lp.conversation.reply)
