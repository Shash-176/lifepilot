"""v0.4 First ring: call offers, the ring lifecycle, the concierge's briefing and tools, call API."""
import asyncio
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from lifepilot.calls import CallManager, CallNotifier, FcmPusher
from lifepilot.config import Settings
from lifepilot.core import LifePilot
from lifepilot.ledger import Ledger
from lifepilot.scheduler import Notice
from lifepilot.voice.brief import briefing, run_tool, tool_definitions

IST = ZoneInfo("Asia/Kolkata")
NOW = datetime(2026, 12, 21, 15, 0, tzinfo=IST)


@pytest.fixture
def lp():
    return LifePilot(Settings(use_activitywatch=False, shadow_mode=False), Ledger(":memory:"))


@pytest.fixture
def calls(lp):
    return CallManager(lp)


class FakePusher:
    def __init__(self):
        self.sent = []

    def push_call(self, token, offer):
        self.sent.append((token, offer))


# ------------------------------------------------------------- lifecycle
def test_ring_answer_end_rate(lp, calls):
    o = calls.offer("deadline at risk", text="DBMS is due in 50 min", now=NOW)
    assert calls.get(o.call_id)["status"] == "ringing"
    assert [c["id"] for c in calls.pending(NOW + timedelta(seconds=10))] == [o.call_id]
    calls.answered(o.call_id, NOW + timedelta(seconds=12))
    calls.ended(o.call_id, transcript=[{"role": "user", "text": "give me 20 minutes"}],
                now=NOW + timedelta(seconds=102))
    c = calls.get(o.call_id)
    assert c["status"] == "ended" and c["duration_s"] == 90
    calls.rate(o.call_id, True, NOW + timedelta(minutes=3))
    assert calls.stats("2026-12-01")["worth_it"] == 1.0
    assert calls.opening(o.call_id)["text"] == "DBMS is due in 50 min"


def test_unanswered_ring_becomes_missed_and_decline_is_recorded(lp, calls):
    a = calls.offer("overrun", now=NOW)
    b = calls.offer("overrun", now=NOW)
    calls.declined(b.call_id, NOW + timedelta(seconds=5))
    assert calls.expire(NOW + timedelta(seconds=61)) == [a.call_id]
    assert calls.get(a.call_id)["status"] == "missed"
    assert calls.get(b.call_id)["status"] == "declined"
    assert calls.stats("2026-12-01") | {} == {"offered": 2, "answered": 0, "declined": 1, "missed": 1,
                                              "rated": 0, "worth_it": None}
    with pytest.raises(ValueError):
        calls.declined(b.call_id)


def test_only_calling_rungs_ring_and_only_registered_phones(lp, calls):
    pusher = FakePusher()
    door = CallNotifier(calls, pusher)
    ring = Notice("chief", "call-style ring", "Switch now?", "deadline at risk", task_id=3, id=10)
    chime = Notice("tether", "soft chime", "25 min in", "timebox", task_id=3, id=11)
    asyncio.run(door.deliver(ring))
    assert pusher.sent == []  # no phone yet
    calls.register_device("pixel-1", "android", name="Pixel", push_token="tok-1", now=NOW)
    calls.register_device("browser", "web", now=NOW)  # no push token: can't ring
    asyncio.run(door.deliver(chime))
    asyncio.run(door.deliver(ring))
    asyncio.run(door.deliver(Notice("followup", "voice note", "Checking in", "you asked", id=12)))
    assert [(t, o.reason) for t, o in pusher.sent] == [("tok-1", "deadline at risk"), ("tok-1", "you asked")]
    offer = pusher.sent[0][1]
    assert calls.get(offer.call_id)["notice"] == 10


def test_fcm_message_is_high_priority_data_only():
    p = object.__new__(FcmPusher)
    calls_offer = type("O", (), {"call_id": "abc", "reason": "deadline at risk", "text": "Switch?", "task_id": 3})
    m = p.message("tok", calls_offer)["message"]
    assert m["android"]["priority"] == "HIGH" and "notification" not in m
    assert m["data"] == {"type": "call", "call_id": "abc", "reason": "deadline at risk", "text": "Switch?",
                         "task_id": "3"}


# --------------------------------------------------------------- concierge
def test_briefing_carries_the_facts_of_right_now(lp):
    lp.commands.run("add_task", {"title": "Submit DBMS assignment", "due": "today 4pm", "priority": "high",
                                 "est_min": 40}, now=NOW)
    tid = lp.commands.run("add_task", {"title": "Portfolio about page", "est_min": 25}, now=NOW).data["task_id"]
    lp.commands.run("start_task", {"task_id": tid, "timebox_min": 25}, now=NOW)
    lp.commands.run("log_payment", {"amount_rupees": 240, "merchant": "Sharma Kirana"}, now=NOW)
    text = briefing(lp, reason="deadline at risk: due in 1 h", said="Switch now?", now=NOW + timedelta(minutes=30),
                    name="Shashank")
    assert "Shashank" in text and "deadline at risk" in text and "Switch now?" in text
    assert "Portfolio about page" in text and "30 of 25 min" in text
    assert "Submit DBMS assignment" in text and "₹240" in text


def test_concierge_tools_write_with_the_call_as_source(lp):
    names = {t["name"] for t in tool_definitions(lp)}
    assert "end_call" in names and "move_task" in names
    out = run_tool(lp, "add_task", {"title": "Renew bus pass", "due": "tomorrow 9am"}, call_id="c1",
                   utterance="add the bus pass for tomorrow morning")
    assert out["ok"] and "Renew bus pass" in out["message"]
    cmd = lp.ledger.one("SELECT * FROM events WHERE type='command.received'")
    assert cmd["actor"] == "concierge" and '"source": "call:c1"' in cmd["payload"]
    bad = run_tool(lp, "extend_timebox", {"minutes": 10}, call_id="c1")
    assert not bad["ok"] and "nothing is running" in bad["message"]
    drop = run_tool(lp, "drop_task", {"task_id": out["data"]["task_id"]}, call_id="c1")
    assert drop["needs_confirmation"]


def test_a_repeated_tool_call_runs_once(lp, monkeypatch):
    """Gemini Live sometimes sends the same call twice; a real later repeat still counts."""
    pytest.importorskip("pipecat.adapters.llm.schemas.function_schema")
    from types import SimpleNamespace

    from lifepilot.voice import concierge
    clock = [100.0]
    monkeypatch.setattr(concierge, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    add = next(t for t in concierge.build_tools(lp, "c1") if t.name == "add_task").handler
    results = []

    async def keep(result):
        results.append(result)

    def call(**args):
        asyncio.run(add(SimpleNamespace(arguments=args, result_callback=keep)))

    call(title="Buy milk", due="2026-12-22 09:00:00")
    clock[0] += 0.9
    call(due="2026-12-22 09:00:00", title="Buy milk")     # same call, arguments in another order
    call(title="Buy bread")
    assert results[0] == results[1] and results[0]["ok"]
    assert sorted(t["title"] for t in lp.focus.open_tasks()) == ["Buy bread", "Buy milk"]
    clock[0] += concierge.REPEAT_WINDOW_S
    call(title="Buy milk", due="2026-12-22 09:00:00")
    assert len(lp.focus.open_tasks()) == 3


def test_connecting_starts_the_conversation(lp, calls, monkeypatch):
    """Without an LLMRunFrame Gemini Live stays silent and ignores the microphone."""
    pytest.importorskip("pipecat.services.google.gemini_live.llm")
    import pipecat.pipeline.pipeline as pipeline_mod
    import pipecat.pipeline.worker as worker_mod
    import pipecat.services.google.gemini_live.llm as gemini_mod
    import pipecat.transports.smallwebrtc.transport as transport_mod
    import pipecat.workers.runner as runner_mod
    from pipecat.frames.frames import LLMRunFrame

    from lifepilot.voice.concierge import run_call
    handlers, queued = {}, []

    class Transport:
        def __init__(self, **_):
            pass

        def input(self):
            return None

        output = input

        def event_handler(self, name):
            return lambda fn: handlers.setdefault(name, fn)

    class Gemini:
        Settings = staticmethod(lambda **kw: kw)

        def __init__(self, **_):
            pass

    class Worker:
        def __init__(self, *_, **__):
            pass

        async def queue_frames(self, frames):
            queued.extend(frames)

    class Runner:
        def __init__(self, **_):
            pass

        async def run(self, _worker):
            assert queued == []
            await handlers["on_client_connected"](None, None)

    monkeypatch.setattr(transport_mod, "SmallWebRTCTransport", Transport)
    monkeypatch.setattr(gemini_mod, "GeminiLiveLLMService", Gemini)
    monkeypatch.setattr(pipeline_mod, "Pipeline", lambda parts: parts)
    monkeypatch.setattr(worker_mod, "PipelineWorker", Worker)
    monkeypatch.setattr(runner_mod, "WorkerRunner", Runner)
    offer = calls.offer("you called", direction="incoming", now=NOW)
    asyncio.run(run_call(None, lp, calls, offer.call_id))
    assert [type(f) for f in queued] == [LLMRunFrame]
    assert calls.get(offer.call_id)["status"] == "ended"


# ---------------------------------------------------------------------- API
@pytest.fixture
def client(lp):
    from fastapi.testclient import TestClient

    from lifepilot.server import build_api
    with TestClient(build_api(lp, token="s3cret", heartbeat_s=None)) as c:
        c.headers["Authorization"] = "Bearer s3cret"
        yield c


def test_call_api(client):
    r = client.post("/v1/devices", json={"device": "pixel-1", "platform": "android", "push_token": "tok"})
    assert r.status_code == 200 and r.json()["can_ring"] is False  # no Firebase key on this server
    assert client.get("/v1/devices").json()[0]["push"] is True
    cid = client.post("/v1/calls").json()["call_id"]
    assert client.get("/v1/calls/pending").json()[0]["id"] == cid
    # no GOOGLE_API_KEY: answering explains what's missing instead of failing silently
    r = client.post(f"/v1/calls/{cid}/webrtc", json={"sdp": "v=0", "type": "offer"})
    assert r.status_code == 501 and "GOOGLE_API_KEY" in r.json()["detail"]
    assert client.post(f"/v1/calls/{cid}/decline").json()["ok"]
    assert client.post(f"/v1/calls/{cid}/decline").status_code == 409
    assert client.post(f"/v1/calls/{cid}/rate", json={"worth_it": False}).json()["ok"]
    assert client.post("/v1/calls/nope/decline").status_code == 404
    assert client.get("/v1/calls").json()[0]["rating"] == 0
    assert "calls" in client.get("/v1/metrics").json()


def test_call_page_is_served_without_a_token(lp):
    from fastapi.testclient import TestClient

    from lifepilot.server import build_api
    with TestClient(build_api(lp, token="s3cret", heartbeat_s=None)) as anon:
        r = anon.get("/call")
        assert r.status_code == 200 and "Talk to LifePilot" in r.text and "s3cret" not in r.text


def test_followups_for_backup_alarms(client):
    r = client.post("/v1/commands/schedule_followup", json={"args": {"about": "the report", "in_minutes": 30}})
    assert r.status_code == 200, r.text
    fid = r.json()["data"]["followup_id"]
    pending = client.get("/v1/followups").json()
    assert [f["id"] for f in pending] == [fid] and pending[0]["about"] == "the report"
    assert client.get(f"/v1/followups/{fid}").json()["status"] == "pending"
    assert client.get("/v1/followups/99999").status_code == 404
    assert client.get("/v1/followups?status=bogus").status_code == 422
    # a backup alarm the person answered starts a call that carries its reason
    cid = client.post("/v1/calls", json={"reason": "backup alarm", "about": "the report"}).json()["call_id"]
    assert client.get("/v1/calls").json()[0]["reason"] == "backup alarm" and cid
