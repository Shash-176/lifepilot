"""Whole talks through the real voice pipeline and a real WebRTC line, with a stand-in for Google's service."""
import asyncio
import json

import pytest

pytest.importorskip("pipecat.services.google.gemini_live.llm")
pytest.importorskip("aiortc")

import httpx  # noqa: E402
from aiortc import RTCPeerConnection, RTCSessionDescription  # noqa: E402
from aiortc.mediastreams import AudioStreamTrack  # noqa: E402
from fake_live import FakeLive  # noqa: E402

from lifepilot.calls import YOU_STARTED, CallManager  # noqa: E402
from lifepilot.config import Settings  # noqa: E402
from lifepilot.core import LifePilot  # noqa: E402
from lifepilot.ledger import Ledger  # noqa: E402
from lifepilot.server import build_api  # noqa: E402
from lifepilot.voice import concierge  # noqa: E402


@pytest.fixture
def lp():
    return LifePilot(Settings(use_activitywatch=False, shadow_mode=False, google_api_key="test-key", user_name="Asha",
                              talk_max_silence_s=30), Ledger(":memory:"))


class Line:
    """The other end: a page or app that talks to LifePilot, through the server's own API."""

    def __init__(self, lp, *, reason=YOU_STARTED, can=()):
        self.lp, self.calls, self.can, self.reason = lp, CallManager(lp), list(can), reason
        self.got = []

    async def __aenter__(self):
        app = build_api(self.lp, token="s3cret", heartbeat_s=None, calls=self.calls)
        self.api = httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://127.0.0.1",
                                     headers={"Authorization": "Bearer s3cret"})
        self.pc = RTCPeerConnection()
        self.pc.addTrack(AudioStreamTrack())
        self.channel = self.pc.createDataChannel("lifepilot")
        self.channel.on("message", lambda m: self.got.append(json.loads(m)) if m.startswith("{") else None)
        await self.pc.setLocalDescription(await self.pc.createOffer())
        path = "/v1/talk"
        if self.reason != YOU_STARTED:
            self.call_id = self.calls.offer(self.reason, text="Your essay is due").call_id
            path = f"/v1/calls/{self.call_id}/webrtc"
        r = await self.api.post(path, json={"sdp": self.pc.localDescription.sdp, "type": "offer", "can": self.can})
        assert r.status_code == 200, r.text
        self.call_id = r.json().get("call_id") or self.call_id
        await self.pc.setRemoteDescription(RTCSessionDescription(r.json()["sdp"], r.json()["type"]))
        return self

    async def __aexit__(self, *_):
        await self.pc.close()
        await self.over()
        await self.api.aclose()

    async def over(self):
        for _ in range(200):
            if self.calls.get(self.call_id)["status"] == "ended":
                return
            await asyncio.sleep(0.05)
        raise AssertionError("the talk never ended")

    def send(self, **message):
        self.channel.send(json.dumps(message))

    async def sees(self, **like):
        """Wait until the screen gets a message like this."""
        for _ in range(100):
            for m in self.got:
                if all(m.get(k) == v for k, v in like.items()):
                    return m
            await asyncio.sleep(0.05)
        raise AssertionError(f"never saw {like} in {self.got}")


def run(coro):
    asyncio.run(asyncio.wait_for(coro, 40))


def test_a_talk_you_start(lp):
    async def go():
        async with FakeLive() as live:
            live.connect_delay = 0.6
            async with Line(lp, can=["open_app"]) as line:
                await live.connected()
                assert live.setups == 1 and "Asha" in json.dumps(live.setup)
                assert {"add_task", "open_app", "end_call"} <= set(live.tools) and "torch" not in live.tools
                await line.sees(type="state", state="listening")
                await live.until(lambda: live.audio_s > 0.5)       # what you said while it connected is there too
                assert live.answer_wanted == 0                     # and it waits for you

                await live.heard("Add milk to my list.")
                assert (await live.asks("add_task", title="Buy milk"))["ok"]
                await live.say("Added milk.", 0.2)
                await line.sees(type="card", kind="done")
                await line.sees(type="caption", who="me", text="Added milk.", done=True)
                await line.sees(type="state", state="speaking")

                cid = await live.call("open_app", name="YouTube")
                step = await line.sees(type="do", action="open_app")
                line.send(type="did", id=step["id"], ok=True, message="Opened YouTube.")
                assert (await live.until(lambda: live.results.get(cid)))["message"] == "Opened YouTube."

                line.send(type="text", text="What now?")
                await live.until(lambda: "What now?" in live.texts and live.answer_wanted)

                assert line.calls.talks.tell("The essay is finished.")
                await live.until(lambda: any("The essay is finished." in t for t in live.texts))

                await live.say("Your essay's finished. Bye.", 0.2, finish=False)
                await live.call("end_call", outcome="done")
                await live.finish()
                assert (await line.sees(type="bye"))["why"] == "done"
                await line.over()
            assert not line.calls.talks
    run(go())
    entry = lp.conversation.thread()[-1]["text"]
    assert entry.startswith("🎙 Talk") and "You: Add milk to my list." in entry and "✓" in entry
    assert [t["title"] for t in lp.focus.open_tasks()] == ["Buy milk"]


def test_its_own_call_speaks_first(lp):
    async def go():
        async with FakeLive() as live, Line(lp, reason="deadline at risk") as line:
            await live.connected()
            await live.until(lambda: live.answer_wanted)
            assert "deadline at risk" in json.dumps(live.setup) and "The call just connected" in " ".join(live.texts)
            assert line.calls.get(line.call_id)["status"] == "answered"
            await line.pc.close()                  # you hang up
            await line.over()
    run(go())


def test_a_refused_key_is_explained(lp):
    async def go():
        async with FakeLive() as live:
            live.refuse = (1008, "API key not valid. Please pass a valid API key.")
            async with Line(lp) as line:
                bye = await line.sees(type="bye")
                assert bye["why"] == "trouble" and "GOOGLE_API_KEY" in bye["text"]
                await line.over()
    run(go())


def test_silence_ends_it(lp):
    lp.s.talk_max_silence_s = 1

    async def go():
        async with FakeLive() as live, Line(lp) as line:
            await live.connected()
            assert (await line.sees(type="bye"))["why"] == "quiet"
            await line.over()
    run(go())


@pytest.mark.parametrize("error, says", [
    ("429 RESOURCE_EXHAUSTED: quota exceeded", "at its limit"), ("1008 API key not valid", "GOOGLE_API_KEY"),
    ("PERMISSION_DENIED", "GOOGLE_API_KEY"), ("connection reset", "dropped"), ("", "dropped")])
def test_trouble_in_plain_words(error, says):
    assert says in concierge.trouble_words(error)
