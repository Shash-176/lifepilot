"""The language models: what's sent, and what happens when they can't answer (chatmodels.py)."""
import asyncio
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

types = pytest.importorskip("google.genai.types")

from google.genai.errors import ClientError, ServerError  # noqa: E402

from lifepilot import chatmodels  # noqa: E402
from lifepilot.chat import Conversation  # noqa: E402
from lifepilot.chatmodels import Gemini, ModelError, ToolCall, Turn, trouble  # noqa: E402
from lifepilot.config import Settings  # noqa: E402
from lifepilot.core import LifePilot  # noqa: E402
from lifepilot.ledger import Ledger  # noqa: E402

HI = [{"role": "user", "text": "hi"}]
FIRST, SECOND = "gemini-3.1-flash-lite", "gemini-3.5-flash-lite"
MINUTE = "GenerateRequestsPerMinutePerProjectPerModel-FreeTier"
DAY = "GenerateRequestsPerDayPerProjectPerModel-FreeTier"


def says(*parts, why="STOP"):
    parts = [types.Part(text=p) if isinstance(p, str) else p for p in parts]
    return types.GenerateContentResponse(candidates=[types.Candidate(
        content=types.Content(role="model", parts=parts), finish_reason=why)])


def picks(name, signature=b"sig", **args):
    return says(types.Part(function_call=types.FunctionCall(id="f1", name=name, args=args), thought_signature=signature))


def error(code, message="", status="", *details):
    kind = ServerError if code >= 500 else ClientError
    return kind(code, {"error": {"code": code, "status": status, "message": message, "details": list(details)}})


def full(quota, delay):
    return error(429, "You exceeded your quota.", "RESOURCE_EXHAUSTED",
                 {"@type": "type.googleapis.com/google.rpc.QuotaFailure", "violations": [{"quotaId": quota}]},
                 {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": delay})


class Net:
    """Google's side: each request gets the next thing in the script."""

    def __init__(self, g, *script):
        self.script, self.asked, self.slept = list(script), [], []
        g.client = type("C", (), {"models": self})()

    def generate_content(self, *, model, contents, config):
        self.asked.append((model, contents, config))
        a = self.script.pop(0)
        if isinstance(a, Exception):
            raise a
        return a if isinstance(a, types.GenerateContentResponse) else says(a)

    @property
    def models(self):
        return [m for m, _, _ in self.asked]


@pytest.fixture
def clock(monkeypatch):
    """A clock that only moves when someone waits."""
    class Clock:
        now, slept = 1000.0, []

        def sleep(self, s):
            self.slept.append(round(s, 1))
            self.now += s
    c = Clock()
    c.slept = []
    monkeypatch.setattr(chatmodels.time, "monotonic", lambda: c.now)
    monkeypatch.setattr(chatmodels.time, "sleep", c.sleep)
    return c


def gemini(*models):
    return Gemini("test-key", models or (FIRST, SECOND))


# ---------------------------------------------------------------- what's sent
def test_gemini_adapter_round_trip():
    g = gemini()
    net = Net(g, picks("add_task", title="Run"), "Added.")
    tools = [{"name": "add_task", "description": "Add a task", "input_schema": {
        "type": "object", "properties": {"title": {"type": "string"}}, "required": ["title"],
        "additionalProperties": False}}]
    turn = g.respond("sys", [{"role": "user", "text": "hi"}, {"role": "assistant", "text": "Hello"},
                             {"role": "user", "text": "add run"}], tools)
    assert turn.calls == [ToolCall("add_task", {"title": "Run"}, "f1")]
    model, contents, config = net.asked[0]
    assert model == FIRST and [c.role for c in contents] == ["user", "model", "user"]
    assert config.thinking_config.thinking_level.lower() == "low"
    assert config.tools[0].function_declarations[0].name == "add_task"
    # the next round sends the model's own content back untouched (thought signature included) plus the result
    g.respond("sys", [{"role": "user", "text": "add run"},
                      {"role": "assistant", "text": "", "calls": turn.calls, "raw": turn.raw},
                      {"role": "tool", "results": [(turn.calls[0], {"ok": True, "message": "Added"})]}], tools)
    model_turn, result = net.asked[1][1][1:]
    assert model_turn.parts[0].thought_signature == b"sig"
    fr = result.parts[0].function_response
    assert (fr.name, fr.id, fr.response) == ("add_task", "f1", {"ok": True, "message": "Added"})


# ---------------------------------------------------------------- when it can't answer
def test_a_model_that_is_used_up_makes_way_for_the_next(clock):
    g = gemini()
    net = Net(g, full(DAY, "3s"), "Hello", "Hello again")
    assert g.respond("sys", HI, []).text == "Hello" and g.respond("sys", HI, []).text == "Hello again"
    assert net.models == [FIRST, SECOND, SECOND] and g.model == SECOND and not clock.slept
    clock.now += 25 * 3600                                       # the next day, the first one is back
    net.script.append("Good morning")
    assert g.respond("sys", HI, []).text == "Good morning" and net.models[-1] == FIRST

    net = Net(g, full(MINUTE, "12s"), "Quick", "Still quick", "Back")           # a full minute: nobody has to wait
    assert g.respond("sys", HI, []).text == "Quick" and net.models == [FIRST, SECOND] and not clock.slept
    clock.now += 5
    g.respond("sys", HI, [])
    clock.now += 10
    g.respond("sys", HI, [])
    assert net.models == [FIRST, SECOND, SECOND, FIRST]


def test_with_all_of_them_out_it_waits_for_seconds_but_not_for_long(clock):
    g = gemini()
    net = Net(g, full(MINUTE, "20s"), full(MINUTE, "12s"), "Hello")
    assert g.respond("sys", HI, []).text == "Hello"
    assert net.models == [FIRST, SECOND, SECOND] and clock.slept == [12.5]
    for script, words, waits in (((full(MINUTE, "55s"), full(MINUTE, "40s")), "used up for the moment", []),
                                 ((full(MINUTE, "10s"), full(DAY, "3s"), full(MINUTE, "10s")), "used up for the moment", [10.5]),
                                 ((full(DAY, "3s"), full(DAY, "3s")), "for today is used up", []),
                                 ((full(DAY, "3s"), error(404)), "for today is used up", []),              # its reason, not the stand-in's
                                 ((error(404, "not found"), error(404)), "no model called gemini-3.1-flash-lite", [])):
        g, clock.slept = gemini(), []
        net = Net(g, *script)
        with pytest.raises(ModelError, match=words):
            g.respond("sys", HI, [])
        assert not net.script and clock.slept == waits, words


def test_a_hiccup_is_tried_again_and_the_rest_is_not(clock):
    g = gemini()
    net = Net(g, error(503, "overloaded"), "Hello")
    assert g.respond("sys", HI, []).text == "Hello" and net.models == [FIRST, FIRST] and clock.slept == [1]
    net = Net(g, error(503), error(500), "Hello")
    assert g.respond("sys", HI, []).text == "Hello" and net.models == [FIRST, FIRST, SECOND]
    g = gemini()
    net = Net(g, error(503), error(500), error(502), error(503))
    with pytest.raises(ModelError, match="Gemini has trouble answering right now"):
        g.respond("sys", HI, [])
    assert net.models == [FIRST, FIRST, SECOND, SECOND]
    for bad, kind in ((error(400, "API key not valid. Please pass a valid API key."), "refused"), (error(400, "Bad"), "other")):
        g = gemini()
        net = Net(g, bad)
        with pytest.raises(ModelError) as e:
            g.respond("sys", HI, [])
        assert e.value.kind == kind and net.models == [FIRST]


def test_the_next_model_can_go_on_where_the_first_one_stopped(clock):
    g = gemini()
    Net(g, picks("add_task", title="Run"))
    turn = g.respond("sys", HI, [])
    net = Net(g, full(DAY, "3s"), "Added.")
    msgs = [*HI, {"role": "assistant", "text": "", "calls": turn.calls, "raw": turn.raw},
            {"role": "tool", "results": [(turn.calls[0], {"ok": True, "message": "Added"})]}]
    assert g.respond("sys", msgs, []).text == "Added."
    first, second = (contents[1].parts[0] for _, contents, _ in net.asked)
    assert first.thought_signature == b"sig"                     # its own signature means nothing to another model
    assert second.thought_signature == b"skip_thought_signature_validator" and second.function_call.name == "add_task"


def test_nothing_is_not_an_answer():
    lp = LifePilot(Settings(use_activitywatch=False, shadow_mode=False), Ledger(":memory:"))
    g = gemini()
    lp.conversation = Conversation(lp, g)

    def ask(*script):
        net = Net(g, *script)
        me = asyncio.run(lp.conversation.reply("Tell Riya's plan to my list"))["messages"][-1]
        assert not net.script
        return me["text"]

    nothing = says(why="MALFORMED_FUNCTION_CALL")
    assert ask(nothing, "Here you go.") == "Here you go."
    assert ask(nothing, nothing).startswith("Gemini sent nothing back, so I ")
    blocked = types.GenerateContentResponse(prompt_feedback=types.GenerateContentResponsePromptFeedback(block_reason="PROHIBITED_CONTENT"))
    assert ask(blocked).startswith("Gemini won't answer that, so I ")
    # after a step there may be nothing left to say, and then the step is the answer
    assert ask(picks("add_task", title="Run"), says()) == "Added “Run”."

    class Mute:
        provider = model = "other"

        def respond(self, system, messages, tools):
            return Turn("")
    lp.conversation = Conversation(lp, Mute())
    text = asyncio.run(lp.conversation.reply("Tell me something"))["messages"][-1]["text"]
    assert "Done." not in text and text.startswith("The language model sent nothing back, so I ")


# ---------------------------------------------------------------- over a real line
class Google(BaseHTTPRequestHandler):
    how = ""
    protocol_version = "HTTP/1.1"

    def log_message(self, *_):
        pass

    def do_POST(self):
        self.rfile.read(int(self.headers["content-length"]))
        body = json.dumps({"candidates": [{"content": {"role": "model", "parts": [{"text": "Hello there"}]}}]}).encode()
        if self.how == "slow":
            self.server.stop.wait(20)
        self.send_response(502 if self.how == "a web page" else 200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body[:20] if self.how == "cut off" else b"<html>Bad gateway</html>".ljust(len(body)) if self.how == "a web page" else body)
        self.close_connection = True


@pytest.mark.parametrize("how, kind, words", [
    ("", "", "Hello there"), ("slow", "slow", "Gemini is taking too long to answer"),
    ("cut off", "busy", "Gemini has trouble answering right now"), ("a web page", "busy", "Gemini has trouble answering right now"),
    ("nobody there", "offline", "I can't get through to Gemini"), ("no such name", "offline", "I can't get through to Gemini")])
def test_what_the_network_does_in_words(monkeypatch, how, kind, words):
    for name in ("HTTPS_PROXY", "HTTP_PROXY", "ALL_PROXY"):
        monkeypatch.delenv(name, raising=False)
        monkeypatch.delenv(name.lower(), raising=False)
    monkeypatch.setattr(chatmodels, "ANSWER_S", 1)
    monkeypatch.setattr(chatmodels.time, "sleep", lambda s: None)
    monkeypatch.setattr(Google, "how", how)
    server = ThreadingHTTPServer(("127.0.0.1", 0), Google)
    server.stop, server.daemon_threads = threading.Event(), True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("GOOGLE_GEMINI_BASE_URL", "http://nowhere.invalid" if how == "no such name" else
                       f"http://127.0.0.1:{server.server_address[1]}")
    try:
        g = gemini(FIRST)
        if how == "nobody there":
            server.shutdown()
            server.server_close()
        if not kind:
            assert g.respond("sys", HI, []).text == words
            return
        with pytest.raises(ModelError) as e:
            g.respond("sys", HI, [])
        assert e.value.kind == kind and str(e.value).startswith(words)
    finally:
        server.stop.set()
        if how != "nobody there":
            server.shutdown()
            server.server_close()


def test_other_providers_use_the_same_words():
    class APITimeoutError(Exception):
        pass

    class RateLimitError(Exception):
        status_code = 429
    assert trouble(APITimeoutError(), "Claude", model="m", key="K").words == "Claude is taking too long to answer"
    assert trouble(RateLimitError(), "Claude", model="m", key="K").kind == "limit"
    e = RateLimitError()
    e.status_code = 401
    assert trouble(e, "Claude", model="m", key="ANTHROPIC_API_KEY").words == \
        "the key for Claude isn't accepted (ANTHROPIC_API_KEY in the .env file)"
