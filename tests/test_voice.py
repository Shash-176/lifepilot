"""Whole talks through the real voice pipeline and a real WebRTC line, with a stand-in for Google's service."""
import asyncio
import json
import socket
from datetime import timedelta

import pytest

pytest.importorskip("pipecat.services.google.gemini_live.llm")
pytest.importorskip("aiortc")

import httpx  # noqa: E402
from aiortc import RTCPeerConnection, RTCSessionDescription  # noqa: E402
from aiortc.mediastreams import AudioStreamTrack  # noqa: E402
from fake_live import FakeLive  # noqa: E402

from lifepilot.calls import YOU_STARTED, CallManager  # noqa: E402
from lifepilot.checkup import Wrong  # noqa: E402
from lifepilot.config import Settings  # noqa: E402
from lifepilot.core import LifePilot  # noqa: E402
from lifepilot.ledger import Ledger  # noqa: E402
from lifepilot.server import build_api  # noqa: E402
from lifepilot.voice import concierge, talk  # noqa: E402


@pytest.fixture
def lp():
    return LifePilot(Settings(use_activitywatch=False, shadow_mode=False, google_api_key="test-key", user_name="Asha",
                              talk_max_silence_s=30), Ledger(":memory:"))


class Line:
    """The other end: a page or app that talks to LifePilot, through the server's own API."""

    def __init__(self, lp, *, reason=YOU_STARTED, can=(), to=None, arrives=True, device="phone", again=None):
        """`to`: another line to the same server. `again`: the talk this device lost the line to."""
        self.lp, self.calls, self.can, self.reason = lp, to.calls if to else CallManager(lp), list(can), reason
        self.app = to.app if to else build_api(lp, token="s3cret", heartbeat_s=None, calls=self.calls)
        self.server = None if to else self.app.router.lifespan_context(self.app)
        self.arrives, self.device, self.again, self.got = arrives, device, again, []

    async def __aenter__(self):
        if self.server:
            await self.server.__aenter__()
        self.api = httpx.AsyncClient(transport=httpx.ASGITransport(self.app), base_url="http://127.0.0.1",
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
        r = await self.api.post(path, json={"sdp": self.pc.localDescription.sdp, "type": "offer", "can": self.can,
                                            "device": self.device, "again": self.again})
        assert r.status_code == 200, r.text
        self.call_id = r.json().get("call_id") or self.call_id
        if self.arrives:
            await self.pc.setRemoteDescription(RTCSessionDescription(r.json()["sdp"], r.json()["type"]))
        return self

    async def __aexit__(self, *_):
        await self.pc.close()
        await self.over()
        await self.api.aclose()
        await self.server_stops()

    async def server_stops(self):
        server, self.server = self.server, None
        if server:
            await server.__aexit__(None, None, None)

    async def over(self):
        for _ in range(200):
            if self.calls.get(self.call_id)["status"] in ("ended", "missed"):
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


def test_the_checkup_has_it_say_a_word(lp, monkeypatch):
    async def go():
        async with FakeLive() as live:
            trying = asyncio.create_task(asyncio.to_thread(lp.checkup._voice))       # on a thread of its own, as it always runs
            await live.until(lambda: live.texts)
            await asyncio.sleep(0.1)
            assert not trying.done()                   # being let in isn't enough
            await live.say("Yes.")
            assert await trying == "Google's voice service answers (gemini-4-live)."
            tried = live.address
            async with Line(lp) as line:
                await line.sees(type="state", state="listening")
                assert live.address == tried and ".v1beta." in tried      # the same one a talk uses, and the one that exists
                await line.pc.close()
                await line.over()
            for refuse, words, tried in (((1008, "API key not valid. Please pass a valid API key."), "GOOGLE_API_KEY", 1),
                                         ((1011, "You exceeded your current quota"), "at its limit", 2)):
                live.refuse = refuse
                live.models.clear()
                with pytest.raises(Wrong, match=words):
                    await asyncio.to_thread(lp.checkup._voice)
                assert live.models == lp.voice_models.names[:tried]                 # the key is the same for all of them
            live.refuse, live.unreachable = None, socket.gaierror(-3, "Temporary failure in name resolution")
            with pytest.raises(Wrong, match="may be offline"):
                await asyncio.to_thread(lp.checkup._voice)
            live.unreachable = None
            monkeypatch.setattr(concierge, "WORD_S", 0.5)
            with pytest.raises(Wrong, match="isn't answering"):
                await asyncio.to_thread(lp.checkup._voice)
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
    (Exception("1011 RESOURCE_EXHAUSTED: quota"), "at its limit"), (Exception("1011 You exceeded your current quota"), "at its limit"),
    (Exception("1008 API key not valid"), "GOOGLE_API_KEY"), (Exception("PERMISSION_DENIED"), "GOOGLE_API_KEY"),
    (Exception("1008 models/x is not found for API version v1beta"), "none of the voice models"),
    (socket.gaierror(-3, "Temporary failure in name resolution"), "may be offline"), (OSError(101, "Network is unreachable"), "may be offline"),
    (ConnectionRefusedError(), "may be offline"), (TimeoutError(), "isn't answering"), (ConnectionResetError(), "dropped"),
    (Exception("1011 internal error"), "dropped"), (Exception(), "dropped")])
def test_trouble_in_plain_words(error, says):
    assert says in concierge.trouble_words(error)


# ---------------------------------------------------------------- when the line breaks
def test_a_break_in_the_middle_of_a_talk(lp, monkeypatch):
    """It gets back in by itself, takes in what you said meanwhile, and picks up where it stopped."""
    monkeypatch.setattr(talk, "LATE_S", 0)           # the words here come at once, so none belong before an answer
    async def go():
        async with FakeLive() as live, Line(lp) as line:
            await live.connected()
            await line.sees(type="state", state="listening")
            await live.heard("Add milk to my list.")
            assert (await live.asks("add_task", title="Buy milk"))["ok"]
            await live.say("Added milk.", 0.2)
            await line.sees(type="caption", who="me", text="Added milk.", done=True)
            await line.sees(type="state", state="speaking")
            await live.heard("And what's the time in Tokyo?")
            await line.sees(type="caption", who="you", text="And what's the time in Tokyo?")

            live.results.clear()
            live.answer_wanted, live.audio_s, live.connect_delay = 0, 0.0, 1.0
            line.got.clear()
            await live.drops()
            assert (await line.sees(type="state", state="connecting"))["what"] == "Getting the line back"
            assert not line.calls.talks.tell("The essay is finished.")          # nobody would hear it now
            line.send(type="text", text="Or in Osaka.")
            await live.connected()
            said = await live.until(lambda: next((t for t in live.texts if "the line broke" in t), None))
            assert "You: Added milk." in said and "Them: And what's the time in Tokyo?" in said and "pick it up" in said
            asked, done, told, open_ = live.texts[:4]                           # and before that, the talk so far
            assert asked == "Add milk to my list." and done.startswith("(Done: Added") and told == "Added milk."
            assert open_ == "And what's the time in Tokyo?"
            await live.until(lambda: "Or in Osaka." in live.texts and live.answer_wanted)
            await live.until(lambda: live.audio_s > 0.8)                        # the sound of the second it was away
            assert live.setups == 2 and not live.results                        # it never asked for that tool: no answer to it

            await live.say("It's half past six there.", 0.2)
            await line.sees(type="caption", who="me", text="It's half past six there.", done=True)
            await line.pc.close()
            await line.over()
            assert line.calls.get(line.call_id)["status"] == "ended"
    run(go())
    entry = lp.conversation.thread()[-1]["text"]
    assert "You: And what's the time in Tokyo?" in entry and "Or in Osaka." in entry
    assert [t["title"] for t in lp.focus.open_tasks()] == ["Buy milk"]


LIMIT = (1011, "You exceeded your current quota, please check your plan and billing details. For more information on this error, head to: h")


def test_another_voice_model_goes_on_with_the_talk(lp, monkeypatch):
    """Google counts the free limits of each on its own."""
    monkeypatch.setattr(talk, "LATE_S", 0)           # the words here come at once, so none belong before an answer
    one, two = lp.voice_models.names

    async def go():
        async with FakeLive() as live, Line(lp) as line:
            await live.connected()
            await line.sees(type="state", state="listening")
            await live.can_go_on("talk-1")
            await live.heard("Tell me about the Taj Mahal.")
            await live.say("It's a mausoleum in Agra.", tokens=40_000)
            await line.sees(type="caption", who="me", text="It's a mausoleum in Agra.", done=True)
            await live.drops()                                     # only a break: the same one takes the same talk up again
            await live.connected()
            assert live.models == [one, one] and live.handle == "talk-1"
            await live.until(lambda: any("the line broke" in t for t in live.texts))
            await live.heard("Who built it?")
            await line.sees(type="caption", who="you", text="Who built it?")

            live.out[one] = LIMIT
            line.got.clear()
            live.texts.clear()
            await live.drops(LIMIT)
            await live.connected()
            assert live.models == [one, one, two] and live.handle is None
            await live.until(lambda: live.answer_wanted)
            *talk_so_far, note = live.texts                        # what was said, in order, and one note on this break
            assert talk_so_far == ["Tell me about the Taj Mahal.", "It's a mausoleum in Agra.", "Who built it?"]
            assert "the line broke" in note and "pick it up" in note and "Them: Who built it?" in note
            await live.say("Shah Jahan did.")
            await line.sees(type="caption", who="me", text="Shah Jahan did.", done=True)
            assert [m["what"] for m in line.got if m.get("state") == "connecting"] == ["Getting the line back"]
            assert not [m for m in line.got if m["type"] == "bye"]

            await live.can_go_on("talk-2")
            await live.say("He was a Mughal emperor.")
            await line.sees(type="caption", who="me", text="He was a Mughal emperor.", done=True)
            await live.drops()                                     # its own first break is only a break, too
            await live.connected()
            assert live.models == [one, one, two, two] and live.handle == "talk-2"

            async with Line(lp, to=line, device="laptop") as other:      # and the next talk begins with the one that can
                await other.sees(type="state", state="thinking")
                assert live.models[-1] == two
    run(go())


@pytest.mark.parametrize("trouble, times", [((1008, "models/x is not found for API version v1beta, or is not supported for bidiGenerateContent"), 1),
                                            ((1011, "Internal error encountered."), 2)])
def test_a_voice_model_that_does_not_work_makes_way(lp, trouble, times):
    one, two = lp.voice_models.names

    async def go():
        async with FakeLive() as live:
            live.out[one] = trouble
            async with Line(lp) as line:
                await line.sees(type="state", state="listening")
                assert live.models == [one] * times + [two]
    run(go())


def test_its_own_call_opens_with_the_voice_that_can(lp):
    """The first one lets LifePilot in and has nothing left when it's to speak. You still hear why you were called."""
    one, two = lp.voice_models.names

    async def go():
        async with FakeLive() as live:
            live.out[one], live.lets_in = LIMIT, True
            async with Line(lp, reason="Your essay is due at 6") as line:
                await live.until(lambda: live.models == [one, two])
                await live.until(lambda: any("Speak first" in t for t in live.texts) and live.answer_wanted)
                assert not any("the line broke" in t for t in live.texts)       # nothing was said yet
                await live.say("Hi Asha, your essay is due at six.")
                await line.sees(type="caption", who="me", text="Hi Asha, your essay is due at six.", done=True)
    run(go())


def test_when_all_voice_models_are_at_their_limit_the_talk_waits(lp, monkeypatch, caplog):
    """A free key gets so many tokens a minute. The next one comes soon."""
    monkeypatch.setattr(concierge, "REST_TRY_S", 0.3)

    async def go():
        async with FakeLive() as live, Line(lp) as line:
            await live.connected()
            await line.sees(type="state", state="listening")
            await live.heard("Tell me about the Taj Mahal.")
            live.refuse = LIMIT
            line.got.clear()
            await live.drops(LIMIT)
            await line.sees(type="state", state="connecting", what="Google's voice needs a short break")
            await live.until(lambda: live.setups >= 4)
            assert set(live.models[-2:]) == set(lp.voice_models.names)               # any of them may be the first that's back
            live.refuse = None
            await live.connected()
            assert "pick it up" in await live.until(lambda: next((t for t in live.texts if "the line broke" in t), None))
            await live.say("It's a mausoleum in Agra.", tokens=7000)
            await line.sees(type="caption", who="me", text="It's a mausoleum in Agra.", done=True)
            await line.sees(type="state", state="listening")
            assert not [m for m in line.got if m["type"] == "bye"]
            await line.pc.close()
            await line.over()
    with caplog.at_level("INFO", "lifepilot"):
        run(go())
    assert "broke (limit, 0 tokens in the last minute)" in caplog.text and "ended after 1 answers and 7000 tokens" in caplog.text


@pytest.mark.parametrize("said", [LIMIT[1], "Resource has been exhausted (e.g. check quota)."])
def test_a_limit_that_stays_ends_the_talk(lp, monkeypatch, said):
    monkeypatch.setattr(concierge, "REST_TRY_S", 0.2)
    monkeypatch.setattr(concierge, "REST_S", 0.5)

    async def go():
        async with FakeLive() as live:
            live.refuse = (1011, said)
            async with Line(lp) as line:
                bye = await line.sees(type="bye")
                assert bye["why"] == "trouble" and "at its limit" in bye["text"] and live.setups >= 3
                await line.over()
    run(go())


def test_a_tool_that_finishes_during_a_break_is_told_afterwards(lp, monkeypatch):
    async def go():
        async with FakeLive() as live, Line(lp) as line:
            await live.connected()
            await line.sees(type="state", state="listening")
            let_go = asyncio.Event()
            loop = asyncio.get_running_loop()

            def slow_search(query):
                asyncio.run_coroutine_threadsafe(let_go.wait(), loop).result(10)
                return {"text": "Spain won.", "sources": []}
            monkeypatch.setattr(type(lp.search), "ready", property(lambda self: True))
            monkeypatch.setattr(type(lp.search), "__call__", lambda self, query: slow_search(query))
            await live.heard("Who won the last World Cup?")
            await live.call("web_search", query="last football World Cup winner")
            await line.sees(type="state", state="working")
            await live.drops()
            await line.sees(type="state", state="connecting")
            await live.connected()
            await live.until(lambda: any("the line broke" in t for t in live.texts))
            let_go.set()
            await live.until(lambda: any("web_search finished after all" in t and "Spain won." in t for t in live.texts))
            assert not live.results
    run(go())


def test_a_line_that_goes_silent(lp, monkeypatch):
    """A cable that's out says nothing. The checks notice."""
    monkeypatch.setattr(concierge, "CHECKS", {"ping_interval": 0.3, "ping_timeout": 0.5, "close_timeout": 0.1})

    async def go():
        async with FakeLive() as live, Line(lp) as line:
            await live.connected()
            await line.sees(type="state", state="listening")
            live.goes_silent()
            await line.sees(type="state", state="connecting")
            await live.connected()
            assert live.setups == 2
    run(go())


def test_an_attempt_that_hangs_is_given_up(lp, monkeypatch):
    """Even when that took longer than a talk may need to begin: the other voice model gets its chance."""
    monkeypatch.setattr(concierge, "TRY_S", 0.5)
    monkeypatch.setattr(concierge, "START_S", 0.4)

    async def go():
        async with FakeLive() as live:
            live.connect_delay = 30
            async with Line(lp) as line:
                await live.until(lambda: live.setups == 1)
                live.connect_delay = 0
                await live.connected()
                await line.sees(type="state", state="listening")
                assert live.models == lp.voice_models.names
    run(go())


@pytest.mark.parametrize("in_the_middle", [False, True])
def test_a_line_that_stays_away(lp, monkeypatch, in_the_middle):
    monkeypatch.setattr(concierge, "START_S", 0.6)
    monkeypatch.setattr(concierge, "BACK_S", 0.6)
    monkeypatch.setattr(concierge, "STEADY_S", 0)       # or a slow computer has used up its time before the line breaks

    async def go():
        async with FakeLive() as live:
            if not in_the_middle:
                live.unreachable = socket.gaierror(-3, "Temporary failure in name resolution")
            async with Line(lp) as line:
                if in_the_middle:
                    await live.connected()
                    await line.sees(type="state", state="listening")
                    live.unreachable = OSError(101, "Network is unreachable")
                    await live.drops()
                bye = await line.sees(type="bye")
                assert bye["why"] == "trouble" and "may be offline" in bye["text"]
                await line.over()
                assert not line.calls.talks
    run(go())


def test_its_own_call_that_never_connects_rings_again(lp, monkeypatch):
    monkeypatch.setattr(concierge, "START_S", 0.3)

    async def go():
        async with FakeLive() as live:
            live.unreachable = ConnectionRefusedError()
            async with Line(lp, reason="Your essay is due at 6") as line:
                await line.sees(type="bye")
                await line.over()
                return line
    line = asyncio.run(asyncio.wait_for(go(), 40))
    assert line.calls.get(line.call_id)["status"] == "missed"
    note, = line.calls.follow_up(lp.now() + timedelta(minutes=4))
    assert note.text == "📞 My call didn't come through: Your essay is due at 6"


def test_a_phone_that_never_arrives(lp, monkeypatch):
    """It asked for the line and was gone: nobody is there to be told anything, so the talk doesn't stay open."""
    monkeypatch.setattr(concierge, "ARRIVE_S", 0.5)

    async def go():
        async with FakeLive() as live, Line(lp, arrives=False) as line:
            await live.connected()
            await line.over()
            assert not line.calls.talks
    run(go())


def test_a_device_gets_the_talk_back_it_lost(lp):
    """The app and the page dial again by themselves, and say which talk it was. Unless you've gone on somewhere else."""
    async def go():
        async with FakeLive() as live, Line(lp) as phone:
            await live.connected()
            await phone.sees(type="state", state="listening")
            await live.heard("What should I cook tonight?")
            await live.say("How about dal?", 0.2)
            await phone.sees(type="caption", who="me", text="How about dal?", done=True)
            await phone.pc.close()                        # as the laptop sees it, you hung up
            await phone.over()
            assert not json.loads(lp.ledger.one("SELECT payload FROM events WHERE type='call.ended'")["payload"]).get("broke")
            live.answer_wanted = 0
            async with Line(lp, to=phone, again=phone.call_id) as back:
                await live.until(lambda: live.setups == 2 and live.answer_wanted)
                assert "How about dal?" in json.dumps(live.setup)
                await back.sees(type="state", state="thinking")        # it's LifePilot's turn to speak
            async with Line(lp, to=phone, device="laptop") as laptop:
                await laptop.sees(type="state", state="listening")
                late = {"sdp": "v=0", "type": "offer", "device": "phone", "again": back.call_id}
                r = await phone.api.post("/v1/talk", json=late)
                assert r.status_code == 409 and [t.call_id for t in laptop.calls.talks] == [laptop.call_id]
    run(go())


def test_a_try_to_get_the_talk_back_that_gets_lost_itself(lp):
    """LifePilot heard the first try, but its answer never reached the phone. The next one still goes on with the talk."""
    async def go():
        async with FakeLive() as live, Line(lp) as phone:
            await live.connected()
            await phone.sees(type="state", state="listening")
            await live.heard("What should I cook tonight?")
            await live.say("How about dal?", 0.2)
            await phone.sees(type="caption", who="me", text="How about dal?", done=True)
            async with Line(lp, to=phone, again=phone.call_id, arrives=False) as lost:
                await live.until(lambda: live.setups == 2)
                async with Line(lp, to=phone, again=phone.call_id) as back:
                    assert lost.calls.get(lost.call_id)["status"] == "ended"
                    await live.until(lambda: live.setups == 3 and live.answer_wanted)
                    assert "How about dal?" in json.dumps(live.setup)
                    await back.sees(type="state", state="thinking")
    run(go())


def test_a_restart_in_the_middle_of_a_talk(lp):
    """What was said still gets into the log, so the next talk can go on from there."""
    async def go():
        async with FakeLive() as live, Line(lp) as line:
            await live.connected()
            await line.sees(type="state", state="listening")
            await live.heard("What should I cook tonight?")
            await line.sees(type="caption", who="you")
            await line.server_stops()
            assert line.calls.get(line.call_id)["status"] == "ended"
    run(go())
    ended = json.loads(lp.ledger.one("SELECT payload FROM events WHERE type='call.ended'")["payload"])
    assert ended["broke"] and ended["transcript"] == [{"role": "user", "text": "What should I cook tonight?"}]


def test_what_is_said_is_written_down_as_it_goes(lp, monkeypatch):
    """So that a computer that loses its power in the middle of a talk still knows it (CallManager.left_open)."""
    monkeypatch.setattr(concierge, "KEEP_S", 0.1)

    async def go():
        async with FakeLive() as live, Line(lp) as line:
            await live.connected()
            await line.sees(type="state", state="listening")
            await live.heard("What should I cook tonight?")
            await live.until(lambda: lp.ledger.kept(f"talk:{line.call_id}"))
            assert lp.ledger.kept(f"talk:{line.call_id}")["transcript"] == [{"role": "user", "text": "What should I cook tonight?"}]
            await line.pc.close()
            await line.over()
            assert lp.ledger.kept(f"talk:{line.call_id}") is None
    run(go())


def test_a_new_talk_picks_up_the_one_that_broke(lp):
    """Your phone lost its line and you tap the microphone again, or you go on at the laptop."""
    async def go():
        async with FakeLive() as live, Line(lp) as old:
            await live.connected()
            await old.sees(type="state", state="listening")
            await live.heard("What should I cook tonight?")
            await live.say("How about dal? Do you have", 0.2, finish=False)
            await old.sees(type="caption", who="me", text="How about dal? Do you have")
            live.answer_wanted = 0
            async with Line(lp, to=old) as new:
                assert (await old.sees(type="bye"))["why"] == "moved"
                assert old.calls.get(old.call_id)["status"] == "ended"
                await live.until(lambda: live.setups == 2 and live.answer_wanted)    # it speaks first
                told = json.dumps(live.setup)
                assert "the line between you and them broke" in told.lower() and "How about dal? Do you have" in told
                assert len(list(new.calls.talks)) == 1
                await new.pc.close()
                await new.over()
            live.answer_wanted = 0
            async with Line(lp, to=old) as third:                                    # you hung up that one: a talk of its own
                await live.until(lambda: live.setups == 3)
                await third.sees(type="state", state="listening")
                assert "broke" not in json.dumps(live.setup).split("latest messages")[0] and live.answer_wanted == 0
    run(go())
