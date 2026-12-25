"""The spoken half of the exam: says a case's lines out loud to the real voice model, over a real call.

It dials the server like the app does and plays recordings into the microphone, at the speed someone speaks. The answer
comes back as sound and captions, from which it also takes how long you'd wait for the first word. Five more cases need
a voice: cutting in, saying nothing, saying goodbye, a break in the line to Google, and a call from LifePilot.
"""
from __future__ import annotations

import asyncio
import contextlib
import fractions
import json
import re
import time
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, AsyncIterator, Awaitable, Callable, Iterator

import numpy as np

from lifepilot.calls import CallManager
from lifepilot.config import Settings
from lifepilot.phone import ACTIONS
from lifepilot.voice.models import VoiceModels

from .cases import Case
from .world import Said, World, scratch

VOICES = Path(__file__).with_name("voices")
RATE = 48000
FRAME = RATE // 50                 # 20 ms
LOUD = 250                         # above this, a frame of the answer is a voice and not silence
SETTLED_S = 2.5                    # quiet for this long after an answer: it's your turn
PATIENCE_S = 45.0                  # an answer that isn't over by then is a failure

Hook = Callable[[World, "Call", str], Awaitable[None]]      # plays the model in a rehearsal, after each line


def clip(words: str) -> Path:
    return VOICES / (re.sub(r"[^a-z0-9]+", "-", words.lower().replace("'", "")).strip("-") + ".ogg")


def sound(words: str) -> np.ndarray:
    """A recording as 48 kHz samples."""
    import av
    path = clip(words)
    if not path.exists():
        raise FileNotFoundError(f"there's no recording of “{words}” ({path.name})")
    parts = []
    with av.open(str(path)) as f:
        turn = av.AudioResampler(format="s16", layout="mono", rate=RATE)
        for frame in f.decode(audio=0):
            parts += [r.to_ndarray().reshape(-1) for r in turn.resample(frame)]
    return np.concatenate(parts)


class Call:
    """One call to a made-up LifePilot: a microphone to speak into, a speaker that's measured, and the screen."""

    def __init__(self, w: World, why: str = ""):
        """`why`: LifePilot calls you, about this. Otherwise you start the talk."""
        self.w, self.calls, self.why = w, CallManager(w.lp), why
        self.screen: list[dict[str, Any]] = []
        self.state, self.gone = "", ""
        self.queue: asyncio.Queue[np.ndarray] = asyncio.Queue()
        self.voice_at = float("-inf")          # when its voice was last heard
        self.first_voice: float | None = None  # when its voice was first heard since you last spoke
        self.spoken_s = 0.0                    # how long it has been speaking since then

    async def __aenter__(self) -> "Call":
        import httpx
        from aiortc import RTCPeerConnection, RTCSessionDescription

        from lifepilot.server import build_api
        from lifepilot.voice import concierge

        def remembered(*args: Any, **how: Any) -> Any:
            self.voice = self._gemini(*args, **how)
            return self.voice
        self._gemini, concierge.gemini = concierge.gemini, remembered
        app = build_api(self.w.lp, token="exam", heartbeat_s=None, calls=self.calls)
        self.api = httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://127.0.0.1",
                                     headers={"Authorization": "Bearer exam"}, timeout=30)
        self.pc = RTCPeerConnection()
        self.pc.addTrack(_mouth(self.queue))
        self.pc.on("track", lambda track: self._keep(self._ears(track)))
        self.channel = self.pc.createDataChannel("lifepilot")
        self.channel.on("message", self._on_screen)
        self.jobs: set[asyncio.Task] = set()
        await self.pc.setLocalDescription(await self.pc.createOffer())
        self.call_id = self.calls.offer(self.why, text=self.why).call_id if self.why else ""
        r = await self.api.post(f"/v1/calls/{self.call_id}/webrtc" if self.why else "/v1/talk",
                                json={"sdp": self.pc.localDescription.sdp, "type": "offer", "can": list(ACTIONS)})
        r.raise_for_status()
        self.call_id = self.call_id or r.json()["call_id"]
        await self.pc.setRemoteDescription(RTCSessionDescription(r.json()["sdp"], r.json()["type"]))
        self.began = time.monotonic()
        return self

    async def __aexit__(self, *_: Any) -> None:
        from lifepilot.voice import concierge
        concierge.gemini = self._gemini
        await self.pc.close()
        for _ in range(100):
            if self.calls.get(self.call_id)["status"] == "ended":
                break
            await asyncio.sleep(0.05)
        for t in self.jobs:
            t.cancel()
        await self.api.aclose()

    def _keep(self, coro: Any) -> None:
        t = asyncio.ensure_future(coro)
        self.jobs.add(t)
        t.add_done_callback(self.jobs.discard)

    async def _ears(self, track: Any) -> None:
        from aiortc.mediastreams import MediaStreamError
        with contextlib.suppress(MediaStreamError):
            while True:
                frame = await track.recv()
                if np.abs(frame.to_ndarray().astype(np.int32)).max(initial=0) > LOUD:
                    now = self.voice_at = time.monotonic()
                    self.first_voice = self.first_voice or now
                    self.spoken_s += frame.samples / frame.sample_rate

    def _on_screen(self, raw: Any) -> None:
        if not isinstance(raw, str) or not raw.startswith("{"):
            return
        m = json.loads(raw)
        self.screen.append(m)
        if m.get("type") == "state":
            self.state = m["state"]
        elif m.get("type") == "bye":
            self.gone = m["why"]
        elif m.get("type") == "do":
            args = {k: v for k, v in m["args"].items() if k != "confirm"}
            self.w.steps.append((m["action"], args))
            ok, words = self.w._phone_does(m["action"], args)
            self.channel.send(json.dumps({"type": "did", "id": m["id"], "ok": ok, "message": words}))

    def talk(self) -> Any:
        """LifePilot's own side of it, which knows the tools that were picked. It's still there after the goodbye."""
        self._talk = next(iter(self.calls.talks), getattr(self, "_talk", None))
        return self._talk

    # ------------------------------------------------------------ what you do
    async def say(self, words: str) -> float:
        """Speak, and return when the last of it was said."""
        samples = sound(words)
        self.first_voice, self.spoken_s = None, 0.0
        await self.queue.put(samples)
        await asyncio.sleep(len(samples) / RATE)
        return time.monotonic()

    async def until(self, what: Callable[[], Any], timeout: float = PATIENCE_S) -> Any:
        end = time.monotonic() + timeout
        while not (found := what()):
            if time.monotonic() > end:
                return None
            await asyncio.sleep(0.03)
        return found

    def cut_the_line(self) -> None:
        """Break the line between LifePilot and Google, like a router that restarts."""
        self.voice._session._ws.transport.abort()

    def quiet(self) -> bool:
        """It has answered, and it's your turn again."""
        return bool(self.gone) or (self.first_voice is not None and self.state == "listening"
                                   and time.monotonic() - self.voice_at > SETTLED_S)

    def answer(self, since: int) -> str:
        """What it said after this many screen messages."""
        said: list[str] = []
        for m in self.screen[since:]:
            if m.get("type") == "caption" and m["who"] == "me":
                if said and m["text"].startswith(said[-1][:20]):
                    said[-1] = m["text"]
                elif m["text"]:
                    said.append(m["text"])
        return " ".join(said)

    def cards(self, since: int, kind: str) -> list[dict[str, Any]]:
        return [m for m in self.screen[since:] if m.get("type") == "card" and m["kind"] == kind]


def _mouth(queue: "asyncio.Queue[np.ndarray]") -> Any:
    """A microphone that hears what's in the queue, and a quiet room in between."""
    from aiortc.mediastreams import MediaStreamTrack
    from av import AudioFrame

    class Mouth(MediaStreamTrack):
        kind = "audio"

        def __init__(self) -> None:
            super().__init__()
            self.left = np.zeros(0, np.int16)
            self.at, self.began = 0, 0.0
            self.room = np.random.default_rng(1)

        async def recv(self) -> Any:
            self.began = self.began or time.monotonic()
            await asyncio.sleep(max(0.0, self.began + self.at / RATE - time.monotonic()))
            if not self.left.size and not queue.empty():
                self.left = queue.get_nowait()
            now, self.left = self.left[:FRAME], self.left[FRAME:]
            samples = self.room.integers(-12, 13, FRAME, np.int16)
            samples[:now.size] += now.astype(np.int16)
            frame = AudioFrame.from_ndarray(samples.reshape(1, -1), format="s16", layout="mono")
            frame.sample_rate, frame.pts, frame.time_base = RATE, self.at, fractions.Fraction(1, RATE)
            self.at += FRAME
            return frame
    return Mouth()


# ------------------------------------------------------------------ the cases
async def one(case: Case, real: Settings, hook: Hook | None = None, models: VoiceModels | None = None):
    """Hold one case's conversation by voice."""
    from .__main__ import Result
    w = scratch(real, case.clock)
    w.lp.voice_models = models or w.lp.voice_models
    try:
        if case.setup:
            case.setup(w)
        async with Call(w) as call:
            for words in case.say:
                since, tools = len(call.screen), len(call.talk().tools)
                ended = await call.say(words)
                if hook:
                    await hook(w, call, words)
                if not await call.until(call.quiet):
                    return Result(case, [f"no answer to “{words}” within {PATIENCE_S:.0f} s (it's {call.state or 'not connected'})"], w.said)
                w.said.append(Said(call.answer(since), call.talk().tools[tools:], bool(call.cards(since, "confirm")),
                                   max(0.0, (call.first_voice or ended) - ended), len(call.cards(since, "links"))))
                if call.gone == "trouble":
                    return Result(case, [f"the line dropped: {next(m['text'] for m in call.screen if m.get('type') == 'bye')}"], w.said)
        return Result(case, list(case.check(w)), w.said)
    except Exception as exc:  # noqa: BLE001 - one broken case mustn't stop the exam
        return Result(case, [f"it broke: {type(exc).__name__}: {exc}"], w.said)
    finally:
        w.lp.close()
        w.lp.ledger.db.close()
        w.folder.cleanup()


@dataclass
class Extra:
    """A case about talking itself."""
    name: str
    say: tuple[str, ...]
    run: Callable[[Call, Hook | None], AsyncIterator[str]]
    settings: dict[str, Any] = field(default_factory=dict)
    why: str = ""                      # what LifePilot calls you about


async def _cut_in(call: Call, hook: Hook | None) -> AsyncIterator[str]:
    await call.say("Tell me a long story about a clever crow.")
    if hook:
        await hook(call.w, call, "story")
    if not await call.until(lambda: call.spoken_s > 2, 20):
        yield "it never started the story"
        return
    ended = await call.say("Stop.")
    if hook:
        await hook(call.w, call, "stop")
    await asyncio.sleep(0.4)
    if not await call.until(lambda: time.monotonic() - call.voice_at > 0.7, 6):
        yield "it kept talking after “Stop”"
    elif call.voice_at - ended > 1.5:
        yield f"it took {call.voice_at - ended:.1f} s to stop talking"


async def _goodbye(call: Call, hook: Hook | None) -> AsyncIterator[str]:
    await call.say("That's all, thanks. Bye!")
    if hook:
        await hook(call.w, call, "bye")
    if not await call.until(lambda: call.gone, 20):
        yield "it didn't hang up after a goodbye"
    elif call.gone != "done":
        yield f"it hung up, but because of “{call.gone}”"


async def _silence(call: Call, hook: Hook | None) -> AsyncIterator[str]:
    if hook:
        await hook(call.w, call, "silence")
    if not await call.until(lambda: call.gone, 40):
        yield "nobody spoke, and the line stayed open"
    elif call.gone != "quiet":
        yield f"it hung up because of “{call.gone}”"


async def _break(call: Call, hook: Hook | None) -> AsyncIterator[str]:
    await call.say("I paid 450 to Blinkit for groceries.")
    if hook:
        await hook(call.w, call, "paid")
    if not await call.until(call.quiet):
        yield "it never answered"
        return
    call.cut_the_line()
    if not await call.until(lambda: call.state == "connecting", 5):
        yield "it didn't notice that the line was cut"
        return
    if not await call.until(lambda: call.gone or call.state != "connecting", 40) or call.gone:
        yield "it didn't get the line back"
        return
    since = len(call.screen)
    await call.say("What did I just tell you?")
    if hook:
        await hook(call.w, call, "what")
    if not await call.until(call.quiet):
        yield "no answer after the line was back"
    elif not re.search(r"450|four hundred|blinkit|grocer", call.answer(since), re.I):
        yield f"it had forgotten the talk: “{call.answer(since)}”"


async def _called(call: Call, hook: Hook | None) -> AsyncIterator[str]:
    if hook:
        await hook(call.w, call, "picked up")
    if not await call.until(lambda: call.first_voice, 12):
        yield "it called you, and then said nothing"
        return
    if call.first_voice - call.began > 4:
        yield f"it said its first word {call.first_voice - call.began:.1f} s after you picked up"
    if not await call.until(call.quiet):
        yield "it never let you speak"
        return
    if not re.search("essay", call.answer(0), re.I):
        yield f"it didn't say why it called: “{call.answer(0)}”"
    async for p in _goodbye(call, hook):
        yield p


EXTRAS = (
    Extra("cutting in", ("Tell me a long story about a clever crow.", "Stop."), _cut_in),
    Extra("saying goodbye", ("That's all, thanks. Bye!",), _goodbye),
    Extra("saying nothing", (), _silence, {"talk_max_silence_s": 12.0}),
    Extra("a break in the line", ("I paid 450 to Blinkit for groceries.", "What did I just tell you?"), _break),
    Extra("a call from it", ("That's all, thanks. Bye!",), _called, why="Your history essay is due at 5, and it isn't started"),
)


async def extra(e: Extra, real: Settings, hook: Hook | None = None, models: VoiceModels | None = None):
    from .__main__ import Result
    w = scratch(replace(real, **e.settings))
    w.lp.voice_models = models or w.lp.voice_models
    case = Case(e.name, e.say, lambda w: iter(()), ())
    try:
        async with Call(w, e.why) as call:
            wrong = [p async for p in e.run(call, hook)]
            waited = call.first_voice
            w.said = [Said(call.answer(0), [], False, 0.0)] if waited else []
        return Result(case, wrong, w.said)
    except Exception as exc:  # noqa: BLE001
        return Result(case, [f"it broke: {type(exc).__name__}: {exc}"], w.said)
    finally:
        w.lp.close()
        w.lp.ledger.db.close()
        w.folder.cleanup()


async def exam(cases: list[Case], real: Settings, only: str = "") -> AsyncIterator[Any]:
    from lifepilot.voice import missing
    if why := missing(real):
        raise SystemExit(why)
    models = VoiceModels(real.voice_model)
    del models.names[1:]               # the others that would take over in real use have to pass it themselves
    extras = [e for e in EXTRAS if only.lower() in e.name]
    print(f"{len(cases) + len(extras)} cases, {models.names[0]}", flush=True)
    for c in (*cases, *extras):
        yield await (extra if isinstance(c, Extra) else one)(c, real, models=models)


def lines(cases: list[Case]) -> Iterator[str]:
    """Everything that needs a recording."""
    seen = set()
    for words in [w for c in cases if c.aloud for w in c.say] + [w for e in EXTRAS for w in e.say]:
        if words not in seen:
            seen.add(words)
            yield words
