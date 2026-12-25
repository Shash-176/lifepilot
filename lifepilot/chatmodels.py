"""Language models for the conversation, behind one small interface.

`Conversation` (chat.py) talks to a model through `respond(system, messages, tools)` and gets
back a `Turn`: some text, and the tool calls the model wants to make. Messages use one neutral
shape, so the same conversation works on any provider:

    {"role": "user", "text": "..."}
    {"role": "assistant", "text": "...", "calls": [ToolCall, ...], "raw": <provider's own message>}
    {"role": "tool", "results": [(ToolCall, {"ok": ..., "message": ...}), ...]}

`raw` is what the provider sent back, kept as is inside one reply. Gemini 3 needs that: its
function calls carry thought signatures that must be returned unchanged.

Which model: LIFEPILOT_CHAT = gemini | claude | ollama | off. The default ("auto") uses Gemini
when GOOGLE_API_KEY is set and otherwise runs without a model (rules only). Claude needs a paid
key; Ollama needs a local model. See docs/conversation.md.
"""
from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:  # pragma: no cover
    from .config import Settings

log = logging.getLogger(__name__)

DEFAULT_MODELS = {"gemini": "gemini-3.1-flash-lite"}
PATIENCE_S = 25          # how long to wait for the free limit of the minute, when Google says how long that takes


@dataclass
class ToolCall:
    name: str
    args: dict[str, Any]
    id: str | None = None


@dataclass
class Turn:
    text: str
    calls: list[ToolCall] = field(default_factory=list)
    raw: Any = None
    usage: dict[str, int] = field(default_factory=dict)


class ModelError(RuntimeError):
    """The model couldn't answer. The message is safe to show."""


class ChatModel(Protocol):
    provider: str
    model: str

    def respond(self, system: str, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> Turn: ...


def _result_text(result: dict[str, Any]) -> str:
    return json.dumps(result, ensure_ascii=False, default=str)


# ---------------------------------------------------------------- Gemini
class Gemini:
    provider = "gemini"

    def __init__(self, api_key: str, model: str):
        from google import genai  # optional dependency: pip install "lifepilot[chat]"
        from google.genai import types
        self.types = types
        self.client = genai.Client(api_key=api_key, http_options=types.HttpOptions(
            timeout=45_000, retry_options=types.HttpRetryOptions(attempts=3, initial_delay=1, max_delay=6,
                                                                 http_status_codes=[408, 500, 502, 503, 504])))
        self.model = model

    def _ask(self, contents: Any, cfg: dict[str, Any]) -> Any:
        """One answer. A busy or dropped line is tried again by Google's library, and a full minute waited out here."""
        for last in (False, True):
            try:
                return self.client.models.generate_content(model=self.model, contents=contents,
                                                           config=self.types.GenerateContentConfig(**cfg))
            except Exception as exc:  # noqa: BLE001 - every failure becomes words the person can read
                wait = _free_again_in(exc)
                if last or wait is None or wait > PATIENCE_S:
                    raise ModelError(_gemini_error(exc)) from exc
                log.info("the free limit is full, trying again in %.0f s", wait)
                time.sleep(wait + 0.5)
        raise AssertionError

    def _contents(self, messages: list[dict[str, Any]]) -> list:
        t = self.types
        out = []
        for m in messages:
            if m["role"] == "user":
                out.append(t.Content(role="user", parts=[t.Part.from_text(text=m["text"])]))
            elif m["role"] == "assistant":
                if m.get("raw") is not None:
                    out.append(m["raw"])
                elif m.get("text"):
                    out.append(t.Content(role="model", parts=[t.Part.from_text(text=m["text"])]))
            elif m["role"] == "tool":
                out.append(t.Content(role="user", parts=[
                    t.Part.from_function_response(name=c.name, response=r, id=c.id) for c, r in m["results"]]))
        return out

    def respond(self, system: str, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> Turn:
        t = self.types
        cfg: dict[str, Any] = {
            "system_instruction": system,
            "automatic_function_calling": t.AutomaticFunctionCallingConfig(disable=True),
        }
        if tools:
            cfg["tools"] = [t.Tool(function_declarations=[
                t.FunctionDeclaration(name=d["name"], description=d["description"],
                                      parameters_json_schema=d["input_schema"]) for d in tools])]
        if self.model.startswith("gemini-3"):
            cfg["thinking_config"] = t.ThinkingConfig(thinking_level="low")  # fast and cheap; chat needs little
        resp = self._ask(self._contents(messages), cfg)
        content = resp.candidates[0].content if resp.candidates else None
        parts = (content.parts or []) if content else []
        text = "".join(p.text for p in parts if getattr(p, "text", None) and not getattr(p, "thought", False))
        calls = [ToolCall(fc.name, dict(fc.args or {}), fc.id) for fc in (resp.function_calls or [])]
        u = resp.usage_metadata
        usage = {"in": u.prompt_token_count or 0, "out": (u.candidates_token_count or 0) + (u.thoughts_token_count or 0)
                 } if u else {}
        return Turn(text.strip(), calls, raw=content, usage=usage)

    def search(self, query: str) -> dict[str, Any]:
        """A web search, answered by Gemini with Google Search grounding, in its own request.

        Returns the answer, its sources, and Google's search-suggestions HTML, which Google's terms ask
        apps to show next to grounded results (the chat page does, in a sandboxed frame).
        """
        t = self.types
        cfg: dict[str, Any] = {"tools": [t.Tool(google_search=t.GoogleSearch())]}
        if self.model.startswith("gemini-3"):
            cfg["thinking_config"] = t.ThinkingConfig(thinking_level="low")
        resp = self._ask(f"Search the web and answer briefly, with facts and dates: {query}", cfg)
        cand = resp.candidates[0] if resp.candidates else None
        parts = (cand.content.parts or []) if cand and cand.content else []
        text = "".join(p.text for p in parts if getattr(p, "text", None) and not getattr(p, "thought", False))
        gm = getattr(cand, "grounding_metadata", None)
        sources, html = [], None
        if gm:
            for ch in gm.grounding_chunks or []:
                if ch.web and ch.web.uri:
                    sources.append({"title": ch.web.title or ch.web.domain or "", "url": ch.web.uri})
            if gm.search_entry_point and gm.search_entry_point.rendered_content:
                html = gm.search_entry_point.rendered_content
        return {"answer": text.strip(), "sources": sources[:8], "suggestions_html": html}


def _free_again_in(exc: Exception) -> float | None:
    """Seconds until the limit that was hit has room again, if Google says and it isn't the day's."""
    said = json.dumps(getattr(exc, "details", None), default=str) + str(exc)
    if getattr(exc, "code", None) != 429 or "PerDay" in said:
        return None
    m = re.search(r'"retryDelay": "([\d.]+)s"', said) or re.search(r"retry in ([\d.]+)s", said)
    return float(m.group(1)) if m else None


def _gemini_error(exc: Exception) -> str:
    code = getattr(exc, "code", None) or getattr(exc, "status_code", None)
    if code == 429 and "PerDay" in json.dumps(getattr(exc, "details", None), default=str) + str(exc):
        return "Gemini's free limit for today is used up"
    if code == 429:
        return "Gemini's free limit is used up for now. Try again in a minute"
    if code in (401, 403):
        return "Gemini didn't accept the API key (GOOGLE_API_KEY)"
    if code == 404:
        return "Gemini doesn't know that model name (LIFEPILOT_CHAT_MODEL)"
    return f"Gemini didn't answer ({type(exc).__name__})"


# ---------------------------------------------------------------- Claude
class Claude:
    provider = "claude"

    def __init__(self, model: str):
        import anthropic  # optional dependency: pip install "lifepilot[claude]"
        self.client = anthropic.Anthropic()  # ANTHROPIC_API_KEY
        self.model = model

    def respond(self, system: str, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> Turn:
        msgs: list[dict[str, Any]] = []
        for m in messages:
            if m["role"] == "user":
                msgs.append({"role": "user", "content": m["text"]})
            elif m["role"] == "assistant":
                msgs.append({"role": "assistant", "content": m["raw"] if m.get("raw") is not None else m["text"]})
            elif m["role"] == "tool":
                msgs.append({"role": "user", "content": [
                    {"type": "tool_result", "tool_use_id": c.id, "content": _result_text(r)} for c, r in m["results"]]})
        try:
            resp = self.client.messages.create(model=self.model, max_tokens=2000, system=system,
                                               messages=msgs, tools=tools)
        except Exception as exc:  # noqa: BLE001
            raise ModelError(f"Claude didn't answer ({type(exc).__name__})") from exc
        text = "".join(b.text for b in resp.content if b.type == "text")
        calls = [ToolCall(b.name, dict(b.input or {}), b.id) for b in resp.content if b.type == "tool_use"]
        return Turn(text.strip(), calls, raw=resp.content,
                    usage={"in": resp.usage.input_tokens, "out": resp.usage.output_tokens})


# ---------------------------------------------------------------- Ollama
class Ollama:
    provider = "ollama"

    def __init__(self, url: str, model: str):
        self.url = url.rstrip("/")
        self.model = model

    def respond(self, system: str, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> Turn:
        import httpx
        msgs: list[dict[str, Any]] = [{"role": "system", "content": system}]
        for m in messages:
            if m["role"] == "user":
                msgs.append({"role": "user", "content": m["text"]})
            elif m["role"] == "assistant":
                msgs.append(m["raw"] if m.get("raw") is not None else {"role": "assistant", "content": m["text"]})
            elif m["role"] == "tool":
                msgs += [{"role": "tool", "tool_name": c.name, "content": _result_text(r)} for c, r in m["results"]]
        body = {"model": self.model, "stream": False, "think": False, "keep_alive": "30m", "messages": msgs,
                "tools": [{"type": "function", "function": {"name": d["name"], "description": d["description"],
                                                            "parameters": d["input_schema"]}} for d in tools]}
        try:
            r = httpx.post(f"{self.url}/api/chat", json=body, timeout=180)
            if r.status_code == 400 and "think" in r.text.lower():
                body.pop("think")
                r = httpx.post(f"{self.url}/api/chat", json=body, timeout=180)
            r.raise_for_status()
        except Exception as exc:  # noqa: BLE001
            raise ModelError(f"the local model didn't answer ({type(exc).__name__}); is Ollama running?") from exc
        data = r.json()
        msg = data.get("message", {})
        calls = [ToolCall(c["function"]["name"], dict(c["function"].get("arguments") or {}))
                 for c in msg.get("tool_calls") or []]
        return Turn((msg.get("content") or "").strip(), calls, raw=msg,
                    usage={"in": data.get("prompt_eval_count", 0), "out": data.get("eval_count", 0)})


# ---------------------------------------------------------------- choose
def provider_for(s: "Settings") -> str:
    choice = (s.chat or "auto").lower()
    if choice == "auto":
        return "gemini" if s.google_api_key else "off"
    return choice


def chat_model(s: "Settings") -> ChatModel | None:
    """The configured model, or None to run without one. Never raises for a missing optional package."""
    provider = provider_for(s)
    try:
        if provider == "gemini":
            if not s.google_api_key:
                log.warning("LIFEPILOT_CHAT=gemini but GOOGLE_API_KEY is empty; chatting without a model")
                return None
            return Gemini(s.google_api_key, s.chat_model or DEFAULT_MODELS["gemini"])
        if provider == "claude":
            return Claude(s.chat_model or s.claude_model)
        if provider == "ollama":
            return Ollama(s.ollama_url, s.chat_model or s.ollama_model)
    except ImportError as exc:
        log.warning("chat model %s isn't installed (%s); chatting without a model", provider, exc)
        return None
    return None
