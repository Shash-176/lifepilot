"""The voice: one live talk, as a Pipecat pipeline.

    your mic ─WebRTC─▶ transport.input ─▶ Ear ─▶ your context ─▶ Gemini Live ─▶ transport.output ─WebRTC─▶ speaker
                                                                    │
                                                          tool calls (talk.py ─▶ Commands)
                                                                    ▼
                                                              LifePilot ledger

Gemini Live hears and speaks directly (speech to speech), so there is no separate speech-to-text or text-to-speech
step. Two small parts of our own sit around it:

* `Ear` keeps the sound that arrives while Gemini is still connecting and hands it over once it can hear, so you can
  start talking the moment you tap;
* `Watch` follows what goes through the pipeline and tells `talk.Talk`, which keeps the transcript and the screen.

Every tool call goes through `Commands`, so what you agree on lands in the ledger with the talk as its source.

Needs `pip install lifepilot[voice-agent]` and `GOOGLE_API_KEY`.
"""
from __future__ import annotations

import asyncio
import logging
from collections import deque
from typing import TYPE_CHECKING, Any, Callable, Iterable

from ..calls import YOU_STARTED
from .brief import END_CALL, briefing, tool_definitions
from .talk import Talk

if TYPE_CHECKING:  # pragma: no cover
    from ..calls import CallManager
    from ..core import LifePilot

log = logging.getLogger(__name__)

HOLD_S = 12.0          # how much of what you say is kept while Gemini connects
VOICE_MS = 160         # this much sound in a row, well above the room, counts as someone speaking
CONNECT_S = 20.0       # Gemini not listening after this long is a failure


def build_tools(talk: Talk) -> list[tuple[Any, Callable, bool]]:
    """The voice model's tools: Pipecat's schema for each, its handler, and whether the talk goes on while it runs."""
    from pipecat.adapters.llm.schemas.function_schema import FunctionSchema

    def handler_for(name: str):
        async def handler(params) -> None:
            work = asyncio.ensure_future(talk.use(name, dict(params.arguments or {})))
            try:
                result = await asyncio.shield(work)
            except asyncio.CancelledError:       # you cut in while it ran: it still finishes, so say how it went
                work.add_done_callback(lambda w: talk.finished_anyway(name, w))
                raise
            await params.result_callback(result)
        return handler

    async def end_call(params) -> None:
        outcome = str((params.arguments or {}).get("outcome") or "")
        await params.result_callback({"ok": True, "message": "Goodbye."})
        log.info("%s: hung up (%s)", talk.source, outcome)
        talk.bye("done")
        await params.pipeline_worker.end(reason=outcome or "the assistant ended the talk")

    tools = []
    for d in tool_definitions(talk.lp, talk.source):
        spec, schema = talk.lp.commands.specs.get(d["name"]), d["input_schema"]
        hangs_up = d["name"] == END_CALL["name"]
        # One that takes a while, or that waits to hear your yes, runs alongside.
        alongside = not hangs_up and (spec is None or spec.slow or spec.own_yes or spec.destructive)
        tools.append((FunctionSchema(d["name"], d["description"], schema["properties"], schema["required"]),
                      end_call if hangs_up else handler_for(d["name"]), alongside))
    return tools


def ear(ready: Callable[[], bool], on_ready: Callable[[], None], on_voice: Callable[[], None]):
    """A pipeline step that keeps early sound until `ready`, and notices when someone speaks."""
    import numpy as np
    from pipecat.frames.frames import InputAudioRawFrame
    from pipecat.processors.frame_processor import FrameProcessor

    class Ear(FrameProcessor):
        def __init__(self) -> None:
            super().__init__()
            self.held: deque = deque()
            self.held_s = 0.0
            self.open = False
            self.floor, self.loud_ms = 200.0, 0.0

        async def process_frame(self, frame, direction) -> None:
            await super().process_frame(frame, direction)
            if not isinstance(frame, InputAudioRawFrame):
                await self.push_frame(frame, direction)
                return
            self.listen(frame)
            if not self.open:
                if not ready():
                    self.held.append(frame)
                    self.held_s += _seconds(frame)
                    while self.held_s > HOLD_S:
                        self.held_s -= _seconds(self.held.popleft())
                    return
                self.open = True
                on_ready()
                while self.held:
                    await self.push_frame(self.held.popleft(), direction)
            await self.push_frame(frame, direction)

        def listen(self, frame) -> None:
            """Notice a voice: sound that stays well above the room's own level for a moment."""
            samples = np.frombuffer(frame.audio, dtype=np.int16)
            if not samples.size:
                return
            level = float(np.sqrt(np.mean(samples.astype(np.float32) ** 2)))
            if level > max(300.0, 3 * self.floor):
                self.loud_ms += _seconds(frame) * 1000
                if self.loud_ms >= VOICE_MS:
                    on_voice()
            else:
                self.loud_ms = 0.0
                self.floor += (min(level, 2000.0) - self.floor) * 0.02
    return Ear()


def _seconds(frame) -> float:
    return len(frame.audio) / (2 * frame.num_channels * frame.sample_rate)


def watch(talk: Talk, on_trouble: Callable[[str], None]):
    """An observer that tells the talk what was heard and said."""
    from pipecat.frames.frames import (BotStartedSpeakingFrame, BotStoppedSpeakingFrame, ErrorFrame, InterruptionFrame,
                                       LLMFullResponseEndFrame, TranscriptionFrame, TTSTextFrame)
    from pipecat.observers.base_observer import BaseObserver

    class Watch(BaseObserver):
        async def on_push_frame(self, data) -> None:
            frame = data.frame
            if isinstance(frame, TranscriptionFrame):
                talk.heard(frame.text)
            elif isinstance(frame, TTSTextFrame):
                talk.saying(frame.text)
            elif isinstance(frame, LLMFullResponseEndFrame):
                talk.said()
            elif isinstance(frame, InterruptionFrame):
                talk.cut_off()
            elif isinstance(frame, BotStartedSpeakingFrame):
                talk.speaking(True)
            elif isinstance(frame, BotStoppedSpeakingFrame):
                talk.speaking(False)
            elif isinstance(frame, ErrorFrame):
                on_trouble(f"{frame.error} ({frame.exception})" if frame.exception else str(frame.error))
    return Watch(observe_every_push=False)


def trouble_words(error: str) -> str:
    """What to say on the screen when the voice service fails, and what to do about it."""
    low = error.lower()
    if any(k in low for k in ("resource_exhausted", "quota", "429")):
        return "Google's voice service is at its limit right now. Try again in a while, or type instead."
    if any(k in low for k in ("api key", "api_key", "permission_denied", "unauthenticated", "401", "403")):
        return "Google didn't accept the key for voice (GOOGLE_API_KEY in the .env file). You can type meanwhile."
    return "The voice connection dropped. Try again, or type instead."


async def run_call(connection, lp: "LifePilot", calls: "CallManager", call_id: str, *,
                   can: Iterable[str] = ()) -> None:
    """Run one talk over an already negotiated SmallWebRTC connection until either side ends it."""
    from pipecat.frames.frames import LLMMessagesAppendFrame, LLMRunFrame
    from pipecat.pipeline.pipeline import Pipeline
    from pipecat.pipeline.worker import PipelineParams, PipelineWorker
    from pipecat.processors.aggregators.llm_context import LLMContext
    from pipecat.processors.aggregators.llm_response_universal import LLMContextAggregatorPair
    from pipecat.services.google.gemini_live.llm import ContextWindowCompressionParams, GeminiLiveLLMService
    from pipecat.transports.base_transport import TransportParams
    from pipecat.transports.smallwebrtc.transport import SmallWebRTCTransport
    from pipecat.workers.runner import WorkerRunner

    s = lp.s
    loop = asyncio.get_running_loop()
    opening = calls.opening(call_id)
    reason = opening.get("reason") or YOU_STARTED
    yours = reason == YOU_STARTED

    def to_screen(message: dict[str, Any]) -> None:
        loop.call_soon_threadsafe(connection.send_app_message, message)

    def to_model(text: str, answer: bool) -> None:
        frame = LLMMessagesAppendFrame([{"role": "user", "content": text}], run_llm=answer)
        loop.call_soon_threadsafe(lambda: keep(worker.queue_frames([frame])))

    tasks: set[asyncio.Task] = set()

    def keep(coro) -> None:
        t = asyncio.ensure_future(coro)
        tasks.add(t)
        t.add_done_callback(tasks.discard)

    talk = Talk(lp, call_id, can=can, send=to_screen, inject=to_model)
    with lp.phones.here(talk.source, talk.phone):
        system = briefing(lp, reason=reason, said=opening.get("text", ""), name=s.user_name or "the user")
        # The service gets the tools and the instructions up front, not the context, or it would connect twice: once
        # without them and once with. Registering the handlers here is part of that, because Pipecat adds guidance on
        # background tools to the instructions as it learns of them.
        tools = build_tools(talk)
        llm = GeminiLiveLLMService(
            api_key=s.google_api_key, tools=[schema for schema, _, _ in tools],
            inference_on_context_initialization=not yours,
            settings=GeminiLiveLLMService.Settings(
                model=s.voice_model, voice=s.voice_name, system_instruction=system,
                context_window_compression=ContextWindowCompressionParams(enabled=True)))
        for schema, handler, alongside in tools:
            llm.register_function(schema.name, handler, cancel_on_interruption=not alongside)
        transport = SmallWebRTCTransport(webrtc_connection=connection,
                                         params=TransportParams(audio_in_enabled=True, audio_out_enabled=True))
        context = LLMContext(messages=[] if yours else [{
            "role": "user", "content": "(The call just connected. Speak first: greet them briefly and say why you "
                                       "called.)"}])
        pair = LLMContextAggregatorPair(context)

        def hears() -> bool:
            return bool(getattr(llm, "_ready_for_realtime_input", True) and getattr(llm, "_session", True))

        pipeline = Pipeline([transport.input(), ear(hears, talk.ready, talk.sound), pair.user(), llm,
                             transport.output(), pair.assistant()])
        failed: list[str] = []

        def trouble(error: str) -> None:
            log.warning("%s: %s", talk.source, error)
            failed.append(error)

        # Its own idle timer would also count the time a tool takes, so `mind` below does that instead.
        worker = PipelineWorker(pipeline, params=PipelineParams(audio_in_sample_rate=16000, audio_out_sample_rate=24000),
                                observers=[watch(talk, trouble)], idle_timeout_secs=None, enable_rtvi=False)

        @transport.event_handler("on_client_connected")
        async def on_client_connected(_transport, _client):
            if not yours:                        # it speaks first, so not before you can hear it
                await worker.queue_frames([LLMRunFrame()])

        @transport.event_handler("on_client_disconnected")
        async def on_client_disconnected(_transport, _client):
            await worker.cancel(reason="you hung up")

        @transport.event_handler("on_app_message")
        async def on_app_message(_transport, message, _sender):
            talk.from_screen(message)

        async def mind() -> None:
            """End a talk nobody is in any more, and one whose voice never came up."""
            limit = s.talk_max_silence_s if yours else s.call_max_silence_s
            started = loop.time()
            while not talk.leaving:
                await asyncio.sleep(0.5)
                if not hears() and (failed or not talk.listening and loop.time() - started > CONNECT_S):
                    if failed:
                        await asyncio.sleep(2.0)     # it may still get back in by itself
                    if not hears():
                        talk.bye("trouble", trouble_words(failed[0] if failed else ""))
                        await asyncio.sleep(0.2)     # let that reach the screen before the line closes
                        await worker.cancel(reason="voice trouble")
                        return
                    failed.clear()
                if talk.quiet_for() > limit:
                    talk.bye("quiet")
                    await worker.end(reason="nobody spoke")

        if calls.get(call_id)["status"] in ("ringing", "missed"):
            calls.answered(call_id)
        minder = asyncio.ensure_future(mind())
        try:
            with calls.talks.on(talk):
                if yours:
                    # Nothing to say first: connecting now means it hears you by the time the sound arrives.
                    await worker.queue_frames([LLMRunFrame()])
                runner = WorkerRunner(handle_sigint=False)
                await runner.add_workers(worker)
                await runner.run()
        finally:
            minder.cancel()
            talk.close()
            calls.ended(call_id, transcript=talk.transcript(), others=talk.trust.reads > 0)
            log.info("%s ended", talk.source)
