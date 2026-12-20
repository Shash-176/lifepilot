"""The voice concierge: one live call, as a Pipecat pipeline.

    phone mic ─WebRTC─▶ transport.input ─▶ user context ─▶ Gemini Live ─▶ transport.output ─WebRTC─▶ phone speaker
                                                              │
                                                     tool calls (agent commands)
                                                              ▼
                                                        LifePilot ledger

Gemini Live hears and speaks directly (speech to speech), so there is no separate
speech-to-text or text-to-speech step. Every tool call goes through `Commands`, so what
you agree on a call lands in the ledger with the call as its source.

Needs `pip install lifepilot[voice-agent]` and `GOOGLE_API_KEY`.
"""
from __future__ import annotations

import json
import logging
import time
from typing import TYPE_CHECKING, Any

from .brief import END_CALL, briefing, run_tool

if TYPE_CHECKING:  # pragma: no cover
    from ..calls import CallManager
    from ..core import LifePilot

log = logging.getLogger(__name__)

REPEAT_WINDOW_S = 5.0   # Gemini Live sometimes sends the same tool call twice, under a second apart


def build_tools(lp: "LifePilot", call_id: str) -> list:
    """Every agent command as a Pipecat FunctionSchema with a handler, plus end_call."""
    from pipecat.adapters.llm.schemas.function_schema import FunctionSchema

    recent: dict[str, tuple[float, dict[str, Any]]] = {}

    def handler_for(name: str):
        async def handler(params) -> None:
            args = dict(params.arguments or {})
            key = json.dumps([name, args], sort_keys=True, default=str)
            at, result = recent.get(key, (float("-inf"), {}))
            if time.monotonic() - at < REPEAT_WINDOW_S:
                log.info("call %s: ignored a repeated %s", call_id, name)
            else:
                result = run_tool(lp, name, args, call_id=call_id)
                if result["ok"] and lp.commands.specs[name].writes:
                    recent[key] = (time.monotonic(), result)
            await params.result_callback(result)
        return handler

    async def end_call(params) -> None:
        outcome = (params.arguments or {}).get("outcome", "")
        await params.result_callback({"ok": True, "message": "Goodbye."})
        log.info("call %s: concierge hung up (%s)", call_id, outcome)
        await params.pipeline_worker.end(reason=outcome or "concierge ended the call")

    tools = []
    for spec in lp.commands.specs.values():
        tools.append(FunctionSchema(spec.name, spec.description, spec.params, spec.required,
                                    handler=handler_for(spec.name)))
    tools.append(FunctionSchema(END_CALL["name"], END_CALL["description"],
                                END_CALL["input_schema"]["properties"], [], handler=end_call))
    return tools


def transcript_of(context) -> list[dict[str, Any]]:
    """Plain role/text pairs from the call's context, for the ledger."""
    out = []
    for m in context.get_messages():
        role = m.get("role") if isinstance(m, dict) else None
        content = m.get("content") if isinstance(m, dict) else None
        if role in ("user", "assistant") and isinstance(content, str) and content.strip():
            out.append({"role": role, "text": content.strip()})
    return out[1:] if out and out[0]["role"] == "user" and out[0]["text"].startswith("(") else out


async def run_call(connection, lp: "LifePilot", calls: "CallManager", call_id: str) -> None:
    """Run one call over an already negotiated SmallWebRTC connection until either side hangs up."""
    from pipecat.frames.frames import LLMRunFrame
    from pipecat.pipeline.pipeline import Pipeline
    from pipecat.pipeline.worker import PipelineParams, PipelineWorker
    from pipecat.processors.aggregators.llm_context import LLMContext
    from pipecat.processors.aggregators.llm_response_universal import LLMContextAggregatorPair
    from pipecat.services.google.gemini_live.llm import GeminiLiveLLMService
    from pipecat.transports.base_transport import TransportParams
    from pipecat.transports.smallwebrtc.transport import SmallWebRTCTransport
    from pipecat.workers.runner import WorkerRunner

    s = lp.s
    opening = calls.opening(call_id)
    reason = opening.get("reason", "you called")
    system = briefing(lp, reason=reason, said=opening.get("text", ""), name=s.user_name or "the user")

    transport = SmallWebRTCTransport(
        webrtc_connection=connection,
        params=TransportParams(audio_in_enabled=True, audio_out_enabled=True))
    llm = GeminiLiveLLMService(
        api_key=s.google_api_key,
        settings=GeminiLiveLLMService.Settings(model=s.voice_model, voice=s.voice_name,
                                               system_instruction=system))
    context = LLMContext(
        messages=[{"role": "user", "content": "(The call just connected. Speak first: greet them briefly "
                                              "and say why you called, or ask how you can help.)"}],
        tools=build_tools(lp, call_id))
    pair = LLMContextAggregatorPair(context)
    pipeline = Pipeline([transport.input(), pair.user(), llm, transport.output(), pair.assistant()])
    worker = PipelineWorker(pipeline, params=PipelineParams(audio_in_sample_rate=16000,
                                                            audio_out_sample_rate=24000),
                            idle_timeout_secs=s.call_max_silence_s)

    @transport.event_handler("on_client_connected")
    async def on_client_connected(_transport, _client):
        # Gemini Live neither speaks nor listens until it is given the context, so this starts the talk.
        await worker.queue_frames([LLMRunFrame()])

    @transport.event_handler("on_client_disconnected")
    async def on_client_disconnected(_transport, _client):
        await worker.cancel(reason="caller hung up")

    if calls.get(call_id)["status"] in ("ringing", "missed"):
        calls.answered(call_id)
    try:
        await WorkerRunner(handle_sigint=False).run(worker)
    finally:
        calls.ended(call_id, transcript=transcript_of(context))
        log.info("call %s ended", call_id)
