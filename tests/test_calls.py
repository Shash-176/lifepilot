"""v0.4 First ring: call offers, the ring lifecycle, the concierge's briefing and tools, call API."""
import asyncio
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from lifepilot.calls import YOU_STARTED, CallManager, CallNotifier, FcmPusher
from lifepilot.config import Settings
from lifepilot.core import LifePilot
from lifepilot.ledger import Ledger
from lifepilot.scheduler import Notice
from lifepilot.voice.brief import briefing, broken_off, run_tool, tool_definitions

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

    def push_news(self, token, *, urgent):
        self.sent.append((token, "news"))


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
    # the chime only wakes the app, which fetches it; the second call waits for the first to stop ringing
    assert [(t, getattr(o, "reason", o)) for t, o in pusher.sent] == [
        ("tok-1", "news"), ("tok-1", "deadline at risk"), ("tok-1", "news")]
    calls.declined(pusher.sent[1][1].call_id, now=NOW)
    asyncio.run(door.deliver(Notice("followup", "voice note", "Checking in", "you asked", id=13)))
    assert (pusher.sent[-1][0], pusher.sent[-1][1].reason) == ("tok-1", "you asked")
    assert calls.get(pusher.sent[1][1].call_id)["notice"] == 10


def test_fcm_message_is_high_priority_data_only():
    p = object.__new__(FcmPusher)
    calls_offer = type("O", (), {"call_id": "abc", "reason": "deadline at risk", "text": "Switch?", "task_id": 3,
                                    "asked": False})
    m = p.message("tok", calls_offer)["message"]
    assert m["android"]["priority"] == "HIGH" and "notification" not in m
    assert m["data"] == {"type": "call", "call_id": "abc", "reason": "deadline at risk", "text": "Switch?",
                         "task_id": "3", "asked": "false"}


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


def test_a_talk_whose_line_broke_goes_on(lp, calls):
    """Only when it broke, not when you hung up, and only for as long as you'd still know what it was about."""
    def talked(broke, *said, reason=YOU_STARTED):
        o = calls.offer(reason, direction="incoming" if reason == YOU_STARTED else "outgoing", now=NOW)
        calls.answered(o.call_id, NOW)
        calls.ended(o.call_id, broke=broke, transcript=[{"role": r, "text": t} for r, t in said], now=NOW + timedelta(minutes=1))
    soon = NOW + timedelta(minutes=2)
    assert broken_off(lp, now=soon) == []
    talked(True, ("user", "What should I cook?"), ("did", "Added “Buy milk”."), ("assistant", "How about dal? Do you"))
    told = "\n".join(broken_off(lp, now=soon))
    assert "in the middle of a talk. This is the same talk" in told
    assert "- They: What should I cook?\n- You: How about dal? Do you" in told and "Buy milk" not in told
    assert told in briefing(lp, reason=YOU_STARTED, now=soon, again=broken_off(lp, now=soon))
    assert broken_off(lp, now=NOW + timedelta(minutes=5)) == []
    talked(False, ("user", "Bye."))
    assert broken_off(lp, now=soon) == []
    talked(True)                                                     # nothing had been said yet
    assert broken_off(lp, now=soon) == []
    talked(True, reason="Your essay is due at 6")                    # its own call: what it was about is still open
    assert "(you had called them: Your essay is due at 6)" in broken_off(lp, now=soon)[0]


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


def test_a_talk_you_start_never_rings(lp, calls):
    """Only LifePilot's own calls ring, and none do while you're already talking."""
    from lifepilot.voice.talk import Talk
    pusher = FakePusher()
    calls.register_device("pixel-1", "android", push_token="tok-1", now=NOW)
    mine = calls.offer(YOU_STARTED, direction="incoming", now=NOW)
    assert calls.pending(NOW) == []
    talk = Talk(lp, mine.call_id)
    door, ring = CallNotifier(calls, pusher), Notice("chief", "call-style ring", "Switch now?", "deadline at risk", id=10)
    with calls.talks.on(talk):
        asyncio.run(door.deliver(ring))
        assert pusher.sent == [("tok-1", "news")] and calls.pending(NOW) == []
    asyncio.run(door.deliver(ring))
    assert len(pusher.sent) == 2 and pusher.sent[1][1].reason == "deadline at risk"


def test_a_talk_is_one_line_in_the_thread(lp, calls):
    def talk(transcript, reason=YOU_STARTED, direction="incoming"):
        c = calls.offer(reason, direction=direction, now=NOW)
        calls.answered(c.call_id, NOW)
        calls.ended(c.call_id, transcript=transcript, now=NOW + timedelta(seconds=130))
    talk([])                                                    # opened and closed without a word: not worth a line
    assert lp.conversation.thread() == []
    talk([{"role": "user", "text": "Add milk"}, {"role": "did", "text": "Added “Milk”"},
          {"role": "assistant", "text": "Done."}])
    text = lp.conversation.thread()[-1]["text"]
    assert text.startswith("🎙 Talk, 2 min") and "You: Add milk\n✓ Added “Milk”\nLifePilot: Done." in text
    talk([{"role": "assistant", "text": "Your essay is due."}], reason="deadline at risk", direction="outgoing")
    assert lp.conversation.thread()[-1]["text"].startswith("📞 Call, 2 min: deadline at risk")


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
    assert client.get("/v1/calls/pending").json() == []       # you started it, so nothing rings
    # no GOOGLE_API_KEY: answering explains what's missing instead of failing silently
    r = client.post(f"/v1/calls/{cid}/webrtc", json={"sdp": "v=0", "type": "offer"})
    assert r.status_code == 501 and "GOOGLE_API_KEY" in r.json()["detail"]
    assert client.post(f"/v1/calls/{cid}/decline").json()["ok"]
    assert client.post(f"/v1/calls/{cid}/decline").status_code == 409
    assert client.post(f"/v1/calls/{cid}/rate", json={"worth_it": False}).json()["ok"]
    assert client.post("/v1/calls/nope/decline").status_code == 404
    assert client.get("/v1/calls").json()[0]["rating"] == 0
    assert "calls" in client.get("/v1/metrics").json()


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
