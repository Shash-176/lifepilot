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

When a model can't answer, `ModelError` says why in words that fit into a sentence: "Gemini is taking too long to
answer" + ", so I handled this without it."
"""
from __future__ import annotations

import json
import logging
import math
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any, Callable, Iterable, Protocol
from zoneinfo import ZoneInfo

if TYPE_CHECKING:  # pragma: no cover
    from .config import Settings

log = logging.getLogger(__name__)

# The first one answers. Google counts the free limit of each on its own, so when it's used up, or the model is
# overloaded or has been retired, the next one takes over.
GEMINI_MODELS = ("gemini-3.1-flash-lite", "gemini-3.5-flash-lite")
ANSWER_S = 45            # the longest one answer may take
PATIENCE_S = 25          # how long to wait for the free limit of the minute, when nothing else can answer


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
    """The model couldn't answer. The message is safe to show, and `kind` is Trouble's."""

    def __init__(self, words: str, kind: str = ""):
        super().__init__(words)
        self.kind = kind


class ChatModel(Protocol):
    provider: str
    model: str

    def respond(self, system: str, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> Turn: ...


def _result_text(result: dict[str, Any]) -> str:
    return json.dumps(result, ensure_ascii=False, default=str)


# ---------------------------------------------------------------- when it doesn't work
@dataclass
class Trouble:
    """Why there's no answer: what kind of trouble, in words, and how long that model is out for."""
    kind: str                # limit | busy | slow | offline | retired | refused | other
    words: str
    out_s: float = 0.0


def trouble(exc: BaseException, who: str, *, model: str, key: str) -> Trouble:
    """What an error of a model's own library means for the person. Goes by status codes and names, because the
    libraries bring their own copies of the network errors."""
    code = getattr(exc, "code", None) or getattr(exc, "status_code", None) or getattr(getattr(exc, "response", None), "status_code", None)
    said = json.dumps(getattr(exc, "details", None), default=str) + str(exc)
    chain, names = exc, set()
    while chain is not None and len(names) < 100:
        names |= {c.__name__ for c in type(chain).__mro__}
        chain = chain.__cause__ or chain.__context__
    if code == 429 and "PerDay" in said:
        return Trouble("limit", f"{who}'s free limit for today is used up", until_googles_midnight())
    if code == 429 or re.search(r"RESOURCE_EXHAUSTED|exceeded your current quota|[Rr]esource has been exhausted", said):
        free = re.search(r'"retryDelay": "([\d.]+)s"', said) or re.search(r"retry in ([\d.]+)s", said)
        return Trouble("limit", f"{who}'s free limit is used up for the moment", float(free.group(1)) + 0.5 if free else 30)
    if code in (401, 403) or re.search(r"API_KEY_INVALID|API key (not valid|expired)|PERMISSION_DENIED|UNAUTHENTICATED", said):
        return Trouble("refused", f"the key for {who} isn't accepted ({key} in the .env file)")
    if code == 404 or re.search(r"is not found for API version|not supported for bidiGenerateContent", said):
        return Trouble("retired", f"{who} has no model called {model} (LIFEPILOT_CHAT_MODEL in the .env file)", math.inf)
    if names & {"ConnectError", "ConnectTimeout", "APIConnectionError"} and "APITimeoutError" not in names \
            or "OSError" in names and not names & {"TimeoutError", "ConnectionResetError", "ConnectionAbortedError", "BrokenPipeError"}:
        return Trouble("offline", f"I can't get through to {who} (the computer I run on may be offline)")
    if code in (408, 504) or names & {"TimeoutException", "APITimeoutError", "TimeoutError"}:
        return Trouble("slow", f"{who} is taking too long to answer", 60)
    if (code or 0) >= 500 or names & {"TransportError", "HTTPError"}:
        return Trouble("busy", f"{who} has trouble answering right now", 60)
    return Trouble("other", f"{who} couldn't answer that ({code or type(exc).__name__})")


def until_googles_midnight() -> float:
    """Seconds until Google's day is over, which is when the limits of the day start again: midnight in California."""
    now = datetime.now(ZoneInfo("America/Los_Angeles"))
    return ((now + timedelta(days=1)).replace(hour=0, minute=1, second=0, microsecond=0) - now).total_seconds()


# ---------------------------------------------------------------- Gemini
class Gemini:
    provider = "gemini"

    def __init__(self, api_key: str, models: Iterable[str]):
        from google import genai  # optional dependency: pip install "lifepilot[chat]"
        from google.genai import types
        self.types = types
        self.client = genai.Client(api_key=api_key, http_options=types.HttpOptions(timeout=ANSWER_S * 1000))
        self.models = list(dict.fromkeys(models))
        self.model = self.models[0]                                  # the one that answered last
        self._out: dict[str, tuple[float, Trouble]] = {}             # those that can't for now, until when, and why

    def _back_at(self, model: str) -> float:
        return self._out[model][0] if model in self._out else 0.0

    def _ask(self, contents: Callable[[str], Any], cfg: dict[str, Any]) -> tuple[str, Any]:
        """One answer and the model it's from: the first that has one. A hiccup is tried again. A model that's out for
        longer makes way for the next one, and when all of them are out for some seconds only, this waits."""
        tries: dict[str, int] = {}
        waited = False
        while True:
            now = time.monotonic()
            model = self.model = next((m for m in self.models if self._back_at(m) <= now), min(self.models, key=self._back_at))
            tries[model] = tries.get(model, 0) + 1
            try:
                return model, self._request(model, contents(model), cfg)
            except Exception as exc:  # noqa: BLE001 - every failure becomes words the person can read
                t = trouble(exc, "Gemini", model=model, key="GOOGLE_API_KEY")
                log.warning("%s didn't answer: %s", model, str(exc)[:500])
                if t.kind in ("busy", "offline") and tries[model] < 2:
                    time.sleep(1)
                    continue
                now = time.monotonic()
                self._out[model] = (now + t.out_s, t)
                if t.kind in ("limit", "busy", "retired"):
                    back = min(self._back_at(m) for m in self.models)
                    if back <= now:
                        continue                                     # the next one can take over
                    if t.kind == "limit" and back - now <= PATIENCE_S and not waited:
                        waited = True
                        time.sleep(back - now)
                        continue
                    first = self._out.get(self.models[0])
                    t = first[1] if first and first[0] > now else t  # its reason counts, and not the stand-in's
                raise ModelError(t.words, t.kind) from exc

    def _request(self, model: str, contents: Any, cfg: dict[str, Any]) -> Any:
        if model.startswith(("gemini-3", "gemini-4")):
            cfg = cfg | {"thinking_config": self.types.ThinkingConfig(thinking_level="low")}  # fast; chat needs little
        return self.client.models.generate_content(model=model, contents=contents,
                                                   config=self.types.GenerateContentConfig(**cfg))

    def _contents(self, messages: list[dict[str, Any]], model: str) -> list:
        t = self.types
        out = []
        for m in messages:
            if m["role"] == "user":
                out.append(t.Content(role="user", parts=[t.Part.from_text(text=m["text"])]))
            elif m["role"] == "assistant":
                if m.get("raw") is not None:
                    by, content = m["raw"]
                    out.append(content if by == model else self._handed_over(content))
                elif m.get("text"):
                    out.append(t.Content(role="model", parts=[t.Part.from_text(text=m["text"])]))
            elif m["role"] == "tool":
                out.append(t.Content(role="user", parts=[
                    t.Part.from_function_response(name=c.name, response=r, id=c.id) for c, r in m["results"]]))
        return out

    def _handed_over(self, content: Any) -> Any:
        """What another model said earlier in this reply. Its signatures mean nothing to this one, and Google has a
        fixed text to send instead."""
        parts = [p.model_copy(update={"thought_signature": b"skip_thought_signature_validator" if p.function_call else None})
                 for p in content.parts or []]
        return content.model_copy(update={"parts": parts})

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
        for last in (False, True):
            model, resp = self._ask(lambda model: self._contents(messages, model), cfg)
            cand = resp.candidates[0] if resp.candidates else None
            text = _words(cand)
            calls = [ToolCall(fc.name, dict(fc.args or {}), fc.id) for fc in (resp.function_calls or [])]
            why = _why_empty(resp, cand)
            if text or calls or why == "STOP" and messages and messages[-1]["role"] == "tool":
                break                                        # the last: everything's done and it has nothing to add
            log.warning("%s sent nothing back (%s)", model, why)
            if why in ("SAFETY", "PROHIBITED_CONTENT", "BLOCKLIST", "SPII", "RECITATION"):
                raise ModelError("Gemini won't answer that", "other")
            if last:
                raise ModelError("Gemini sent nothing back", "other")
        u = resp.usage_metadata
        usage = {"in": u.prompt_token_count or 0, "out": (u.candidates_token_count or 0) + (u.thoughts_token_count or 0)
                 } if u else {}
        return Turn(text, calls, raw=(model, cand.content if cand else None), usage=usage)

    def search(self, query: str) -> dict[str, Any]:
        """A web search, answered by Gemini with Google Search grounding, in its own request. Google offers this only to
        keys with billing turned on (LIFEPILOT_SEARCH=google; search.py has the free way).

        Returns the answer, its sources, and Google's search-suggestions HTML, which Google's terms ask
        apps to show next to grounded results (the chat page does, in a sandboxed frame).
        """
        t = self.types
        try:                                                 # its limits are its own, and say nothing about the chat's
            resp = self._request(self.model, f"Search the web and answer briefly, with facts and dates: {query}",
                                 {"tools": [t.Tool(google_search=t.GoogleSearch())]})
        except Exception as exc:  # noqa: BLE001
            why = trouble(exc, "Google Search", model=self.model, key="GOOGLE_API_KEY")
            raise ModelError(why.words, why.kind) from exc
        cand = resp.candidates[0] if resp.candidates else None
        gm = getattr(cand, "grounding_metadata", None)
        sources, html = [], None
        if gm:
            for ch in gm.grounding_chunks or []:
                if ch.web and ch.web.uri:
                    sources.append({"title": ch.web.title or ch.web.domain or "", "url": ch.web.uri})
            if gm.search_entry_point and gm.search_entry_point.rendered_content:
                html = gm.search_entry_point.rendered_content
        return {"answer": _words(cand), "sources": sources[:8], "suggestions_html": html}


def _words(cand: Any) -> str:
    parts = (cand.content.parts or []) if cand and cand.content else []
    return "".join(p.text for p in parts if getattr(p, "text", None) and not getattr(p, "thought", False)).strip()


def _why_empty(resp: Any, cand: Any) -> str:
    """Google's own name for why an answer ended, or why the question was turned down."""
    feedback = getattr(resp, "prompt_feedback", None)
    reason = getattr(feedback, "block_reason", None) or getattr(cand, "finish_reason", None)
    return str(getattr(reason, "name", None) or reason or "")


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
            why = trouble(exc, "Claude", model=self.model, key="ANTHROPIC_API_KEY")
            raise ModelError(why.words, why.kind) from exc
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
            slow = isinstance(exc, httpx.TimeoutException)
            raise ModelError("your local model is taking too long to answer" if slow else
                             "I can't reach your local model (is Ollama running?)", "slow" if slow else "offline") from exc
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
            return Gemini(s.google_api_key, [m for m in (s.chat_model, *GEMINI_MODELS) if m])
        if provider == "claude":
            return Claude(s.chat_model or s.claude_model)
        if provider == "ollama":
            return Ollama(s.ollama_url, s.chat_model or s.ollama_model)
    except ImportError as exc:
        log.warning("chat model %s isn't installed (%s); chatting without a model", provider, exc)
        return None
    return None
