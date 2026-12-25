"""The voice: one live talk, as a Pipecat pipeline.

    your mic ─WebRTC─▶ transport.input ─▶ Ear ─▶ your context ─▶ Gemini Live ─▶ transport.output ─WebRTC─▶ speaker
                                                                    │
                                                          tool calls (talk.py ─▶ Commands)
                                                                    ▼
                                                              LifePilot ledger

Gemini Live hears and speaks directly (speech to speech), so there is no separate speech-to-text or text-to-speech
step. Three small parts of our own go with it:

* `Ear` keeps the sound that arrives while Gemini can't hear and hands it over once it can, so you can start talking the
  moment you tap, and go on talking when the line to Google breaks;
* `Live` is Pipecat's step for Gemini, made to get back in by itself after such a break;
* `Watch` follows what goes through the pipeline and tells `talk.Talk`, which keeps the transcript and the screen.

Every tool call goes through `Commands`, so what you agree on lands in the ledger with the talk as its source.

Needs `pip install lifepilot[voice-agent]` and `GOOGLE_API_KEY`.
"""
from __future__ import annotations

import asyncio
import logging
import time
from collections import deque
from typing import TYPE_CHECKING, Any, Callable, Iterable

from ..calls import YOU_STARTED
from ..chatmodels import trouble
from .brief import END_CALL, briefing, broken_off, tool_definitions
from .models import VoiceModels
from .talk import Talk

if TYPE_CHECKING:  # pragma: no cover
    from ..calls import CallManager
    from ..config import Settings
    from ..core import LifePilot

log = logging.getLogger(__name__)

HOLD_S = 12.0          # how much of what you say is kept while Gemini can't hear
VOICE_MS = 160         # this much sound in a row, well above the room, counts as someone speaking
TRY_S = 8.0            # one attempt to reach Gemini that takes longer than this has failed
WORD_S = 15.0          # and so has one to make it say a word
START_S = 6.0          # how long to keep trying when a talk begins,
BACK_S = 25.0          # and when the line breaks in the middle of one
REST_S = 75.0          # when every voice model is at its limit: how long to wait for a new minute,
REST_TRY_S = 5.0       # and how often to try meanwhile
STEADY_S = 10.0        # a line that has held this long is fine again
ARRIVE_S = 20.0        # your phone or browser has to be on the line by then
KEEP_S = 2.0           # how often what's been said so far is written down
# How often to check that the line is still there. A silent break is noticed within 14 seconds, and not after 40.
CHECKS = {"ping_interval": 5, "ping_timeout": 8, "close_timeout": 1}


def load() -> None:
    """Bring in the voice library, which takes a few seconds, so the first talk doesn't have to wait for it."""
    import pipecat.pipeline.worker  # noqa: F401
    import pipecat.processors.aggregators.llm_response_universal  # noqa: F401
    import pipecat.services.google.gemini_live.llm  # noqa: F401
    import pipecat.transports.smallwebrtc.request_handler  # noqa: F401
    import pipecat.transports.smallwebrtc.transport  # noqa: F401
    import pipecat.workers.runner  # noqa: F401


async def try_voice(s: "Settings", models: VoiceModels) -> str:
    """Have Gemini say a word, to see that it does, and return which model did. Raises what's in the way, for `trouble_words`."""
    from google import genai
    from google.genai.types import HttpOptions
    # The library goes to v1 by itself, where Google has no voice. Pipecat picks v1beta, too.
    client = genai.Client(api_key=s.google_api_key, http_options=HttpOptions(api_version="v1beta", async_client_args=CHECKS))
    how = {"response_modalities": ["AUDIO"],
           "speech_config": {"voice_config": {"prebuilt_voice_config": {"voice_name": s.voice_name}}}}

    async def one_word(model: str) -> None:
        async with client.aio.live.connect(model=model, config=how) as line:
            await line.send_realtime_input(text="This only tests the connection. Say yes.")
            async for message in line.receive():
                if message.server_content and message.server_content.model_turn:
                    return
        raise ConnectionError("it said nothing")

    while True:
        model = models.pick()
        try:
            await asyncio.wait_for(one_word(model), WORD_S)
            return model
        except Exception as exc:
            why = trouble(exc, "Gemini", model=model, key="")
            log.warning("%s didn't say a word (%s): %s", model, why.kind, str(exc)[:300])
            if why.kind in ("refused", "offline"):
                raise
            models.fails(model, why)
            if not models.ready(models.pick()):
                raise


def build_tools(talk: Talk) -> list[tuple[Any, Callable, bool]]:
    """The voice model's tools: Pipecat's schema for each, its handler, and whether the talk goes on while it runs."""
    from pipecat.adapters.llm.schemas.function_schema import FunctionSchema

    def handler_for(name: str):
        async def handler(params) -> None:
            line, args = talk.lines, dict(params.arguments or {})
            work = asyncio.ensure_future(talk.use(name, args))
            try:
                result = await asyncio.shield(work)
            except asyncio.CancelledError:       # you cut in or hung up while it ran: it still finishes, so say how it went
                work.add_done_callback(lambda w: talk.finished_anyway(name, args, w))
                raise
            await params.result_callback(result)
            if talk.lines != line:               # the line broke meanwhile, and the one that's back never asked for this
                talk.finished_anyway(name, args, work, answer=True)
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


def gemini(models: VoiceModels, so_far: Callable[[], list[dict[str, str]]] = list, **how):
    """Gemini Live as a pipeline step that gets back in when the line to Google breaks.

    Pipecat by itself tries three times within the same instant, and takes the first sound it can't send for the end. This
    one keeps trying for a while, with growing pauses, unless the reason is one that waiting doesn't change. `broke` is that
    reason once it has given up. A model that's at its limit or fails twice in a row makes way for the next one, which gets
    what's been said `so_far` as text. `resting` is on while all of them are at their limit and it waits for that to pass.
    """
    from google.genai.types import HttpOptions
    from pipecat.services.google.gemini_live.llm import GeminiLiveLLMService

    class Live(GeminiLiveLLMService):
        def __init__(self) -> None:
            super().__init__(http_options=HttpOptions(async_client_args=CHECKS), **how)
            self.broke: BaseException | None = None
            self.mid_answer = False                       # the line broke while it was answering
            self.resting = False
            self.answers = self.tokens = 0                # how often the model ran, and what that took
            self._down = self._tried = time.monotonic()   # since when there's trouble, and the last attempt
            self._up: float | None = None                 # since when it can hear
            self._began = self._deaf = False
            self._tries = self._strikes = 0               # attempts in this break, and this model's failures in a row
            self._before: set[str] = set()                # tools that an earlier line asked for

        def hears(self) -> bool:
            on = bool(self._session and self._ready_for_realtime_input)
            if on and self._up is None:
                self._up, self._began, self.mid_answer, self.resting = time.monotonic(), True, False, False
            return on

        async def _handle_server_message(self, message) -> None:
            if message.usage_metadata:
                took = message.usage_metadata.total_token_count or 0
                models.answered(str(self._settings.model), took)
                self.answers, self.tokens = self.answers + 1, self.tokens + took
            await super()._handle_server_message(message)

        async def mind(self) -> None:
            """To be called now and then: an attempt that hangs has failed as well."""
            if self.broke is None and (self._session is None or self._deaf) and time.monotonic() - self._tried > TRY_S:
                await self._disconnect()
                await self._handle_connection_lost(TimeoutError("no answer"))

        async def _connect(self, session_resumption_handle: str | None = None) -> None:
            self._tried, self._deaf = time.monotonic(), False
            await super()._connect(session_resumption_handle)

        def _cannot_hear(self) -> None:
            """What you say from here on is kept (Ear)."""
            self.mid_answer = self.mid_answer or self._bot_is_responding
            self._ready_for_realtime_input = False

        async def _handle_send_error(self, error: Exception) -> None:
            """The receiving side of the line notices as well, and acts on it."""
            self._cannot_hear()
            self._deaf, self._tried = True, time.monotonic()

        async def _handle_connection_lost(self, error: Exception) -> None:
            self._cannot_hear()
            await super()._handle_connection_lost(error)

        async def _handle_connection_error(self, error: Exception) -> bool:
            """Whether to try again. Takes its time over the answer, so that the next attempt has a chance."""
            now = time.monotonic()
            if self._up is not None and now - self._up > STEADY_S:
                self._down, self._tries, self._strikes = now, 0, 0        # a new break, and not more of the last one
            self._up, self._tried = None, float("inf")
            self._tries, self._strikes = self._tries + 1, self._strikes + 1
            model = str(self._settings.model)
            why = trouble(error, "Gemini", model=model, key="")
            log.warning("the line to %s broke (%s, %d tokens in the last minute): %s", model, why.kind, models.lately(model),
                        str(error)[:300])
            if why.kind in ("limit", "retired") or why.kind not in ("offline", "refused") and (
                    self._strikes > 1 or why.kind == "slow" and self._session is None):
                models.fails(model, why)
            other = model if models.ready(model) else models.pick()
            fresh = other != model and models.ready(other)       # gets its chance, however long this has taken already
            self.resting = why.kind == "limit" and not fresh
            patience = REST_S if self.resting else BACK_S if self._began else START_S
            if why.kind == "refused" or models.gone or now - self._down > patience and not fresh:
                self.broke = error
                return False
            if other != model:
                log.info("%s takes over", other)
                self._settings.model, self._strikes = other, 0
            if other != model or self.resting or self._session is None and why.kind not in ("offline", "slow"):
                self._session_resumption_handle = None    # it isn't this one's talk, or it won't take that up: start from the text
            if self._context and not self._session_resumption_handle:
                self._context.set_messages(so_far())      # ours is in order, and has no notes about earlier breaks
            pause = REST_TRY_S if self.resting else 0.1 if fresh or self._tries == 1 else min(4.0, 0.25 * 2 ** (self._tries - 1))
            await asyncio.sleep(pause)
            return True

        async def _disconnect(self) -> None:
            self._before |= set(self._tool_call_id_to_name)
            await super()._disconnect()

        async def _tool_result(self, tool_call_id: str, *args, **how) -> None:
            """A line that never asked for a tool can't be sent its answer. The talk tells it how that went (Talk.ready)."""
            if tool_call_id not in self._before:
                await super()._tool_result(tool_call_id, *args, **how)
    return Live()


def ear(ready: Callable[[], bool], on_ready: Callable[[], None], on_lost: Callable[[], None], on_sound: Callable[[], None],
        on_voice: Callable[[], None]):
    """A pipeline step that keeps your sound while nobody can hear it (not `ready`), and notices when someone speaks."""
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
            on_sound()
            self.listen(frame)
            if not ready():
                if self.open:
                    self.open = False
                    on_lost()
                self.held.append(frame)
                self.held_s += _seconds(frame)
                while self.held_s > HOLD_S:
                    self.held_s -= _seconds(self.held.popleft())
                return
            if not self.open:
                self.open = True
                on_ready()
                while self.held:
                    await self.push_frame(self.held.popleft(), direction)
                self.held_s = 0.0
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


def watch(talk: Talk):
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
                log.warning("%s: %s (%s)", talk.source, frame.error, frame.exception)
    return Watch(observe_every_push=False)


def trouble_words(error: BaseException) -> str:
    """What to say on the screen when the voice can't go on, and what to do about it."""
    return {
        "limit": "Google's voice service is at its limit right now. Try again in a while, or type instead.",
        "refused": "Google didn't accept the key for voice (GOOGLE_API_KEY in the .env file). You can type meanwhile.",
        "retired": "Google has none of the voice models I know any more, so I need an update. You can type meanwhile.",
        "offline": "I can't get through to Google, which does my hearing and speaking. The laptop may be offline. You can "
                   "still type.",
        "slow": "Google's voice service isn't answering. Try again in a moment, or type instead.",
    }.get(trouble(error, "Gemini", model="", key="").kind, "The voice connection dropped. Try again, or type instead.")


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
        again = broken_off(lp, opening.get("again")) if yours else []
        system = briefing(lp, reason=reason, said=opening.get("text", ""), name=s.user_name or "the user", again=again)
        # When LifePilot is the one to speak first, this is what it goes by. In a talk you start, you do.
        if not yours:
            talk.opening = "(The call just connected. Speak first: greet them briefly and say why you called.)"
        elif again:
            talk.opening = "(You're both back on the line. Speak first: say so in two or three words, and pick it up where it stopped.)"
        # The service gets the tools and the instructions up front, not the context, or it would connect twice: once
        # without them and once with. Registering the handlers here is part of that, because Pipecat adds guidance on
        # background tools to the instructions as it learns of them.
        tools = build_tools(talk)
        llm = gemini(
            lp.voice_models, talk.so_far, api_key=s.google_api_key, tools=[schema for schema, _, _ in tools],
            inference_on_context_initialization=False,
            settings=GeminiLiveLLMService.Settings(
                model=lp.voice_models.pick(), voice=s.voice_name, system_instruction=system,
                context_window_compression=ContextWindowCompressionParams(enabled=True)))
        for schema, handler, alongside in tools:
            llm.register_function(schema.name, handler, cancel_on_interruption=not alongside)
        transport = SmallWebRTCTransport(webrtc_connection=connection,
                                         params=TransportParams(audio_in_enabled=True, audio_out_enabled=True))
        pair = LLMContextAggregatorPair(LLMContext())

        hearing = ear(llm.hears, talk.ready, lambda: talk.lost(mid_answer=llm.mid_answer), talk.here, talk.sound)
        pipeline = Pipeline([transport.input(), hearing, pair.user(), llm, transport.output(), pair.assistant()])
        arrived = asyncio.Event()

        # Its own idle timer would also count the time a tool takes, so `mind` below does that instead.
        worker = PipelineWorker(pipeline, params=PipelineParams(audio_in_sample_rate=16000, audio_out_sample_rate=24000),
                                observers=[watch(talk)], idle_timeout_secs=None, enable_rtvi=False)
        talk.hang_up = lambda: keep(worker.cancel(reason=talk.why or "hung up"))

        @transport.event_handler("on_client_connected")
        async def on_client_connected(_transport, _client):
            arrived.set()

        @transport.event_handler("on_client_disconnected")
        async def on_client_disconnected(_transport, _client):
            if not talk.leaving:                 # a phone that had gone silent long before didn't hang up
                talk.why = "trouble" if talk.silent_line() else "hung up"
            await worker.cancel(reason=talk.why)

        @transport.event_handler("on_app_message")
        async def on_app_message(_transport, message, _sender):
            talk.from_screen(message)

        async def mind() -> None:
            """End a talk nobody is in any more, and one whose voice is gone for good."""
            limit = s.talk_max_silence_s if yours else s.call_max_silence_s
            started = kept_at = loop.time()
            kept: list[dict[str, str]] = []
            while not talk.leaving:
                await asyncio.sleep(0.5)
                await llm.mind()
                if loop.time() - kept_at > KEEP_S and (said := talk.transcript()) != kept:
                    kept, kept_at = said, loop.time()
                    await asyncio.to_thread(calls.so_far, call_id, said, others=talk.trust.reads > 0)
                if llm.resting:
                    talk.waits("Google's voice needs a short break")
                if llm.broke is not None:
                    talk.bye("trouble", trouble_words(llm.broke))
                    await asyncio.sleep(0.2)         # let that reach the screen before the line closes
                    talk.hang_up()
                elif not arrived.is_set() and loop.time() - started > ARRIVE_S:
                    talk.bye("trouble")
                    talk.hang_up()
                elif talk.quiet_for() > limit:
                    talk.bye("quiet")
                    await worker.end(reason="nobody spoke")

        if calls.get(call_id)["status"] in ("ringing", "missed"):
            calls.answered(call_id)
        minder = asyncio.ensure_future(mind())
        try:
            with calls.talks.on(talk):
                await worker.queue_frames([LLMRunFrame()])       # connect now, to hear you by the time the sound arrives
                runner = WorkerRunner(handle_sigint=False)
                await runner.add_workers(worker)
                await runner.run()
        finally:
            minder.cancel()
            talk.close()
            calls.ended(call_id, transcript=talk.transcript(), others=talk.trust.reads > 0,
                        broke=talk.why not in ("done", "quiet", "hung up"))
            log.info("%s ended after %d answers and %d tokens", talk.source, llm.answers, llm.tokens)
