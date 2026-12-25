"""Handing work to other agents: their own programs and sign-ins, never LifePilot's keys, and a message when it's done."""
import json
import os
import sys
import threading
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import httpx
import pytest

from lifepilot import config
from lifepilot.commands import CommandError
from lifepilot.config import Settings
from lifepilot.connections import AppError, a2a, agents, desk, registry
from lifepilot.core import LifePilot
from lifepilot.ledger import Ledger

IST = ZoneInfo("Asia/Kolkata")
NOW = datetime(2026, 12, 25, 9, 0, tzinfo=IST)
pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="the stand-in programs are shell scripts")


@pytest.fixture
def lp(monkeypatch, tmp_path):
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}{os.pathsep}/usr/bin{os.pathsep}/bin")
    monkeypatch.setenv("HOME", str(tmp_path))
    (tmp_path / "bin").mkdir()
    lp = LifePilot(Settings(use_activitywatch=False, shadow_mode=False), Ledger(":memory:"))
    lp.address = "https://pc.example.ts.net"
    yield lp
    lp.close()


def install(tmp_path, name, code):
    """A stand-in for an agent's program: a Python script on the PATH."""
    path = tmp_path / "bin" / name
    path.write_text(f"#!{sys.executable}\nimport json, os, sys, time\n{code}")
    path.chmod(0o755)


CLAUDE = """
ask = sys.stdin.read()
with open('calls.jsonl', 'a') as f: f.write(json.dumps({'argv': sys.argv[1:], 'ask': ask}) + '\\n')
open('note.md', 'w').write('made by claude')
print('some warning')
print(json.dumps({'type': 'result', 'is_error': False, 'result': 'Echo: ' + ask, 'session_id': 's-1'}))
"""


def ask(lp, agent, request, source="chat:web", now=NOW, **more):
    return lp.commands.run("ask_agent", {"agent": agent, "request": request, **more}, actor="assistant", source=source,
                           now=now)


def test_an_installed_agent_needs_no_setting_up_and_keeps_its_thread(lp, tmp_path):
    with pytest.raises(CommandError, match="no other agent"):
        ask(lp, "Claude", "hello")
    install(tmp_path, "claude", CLAUDE)
    lp.connections._programs.clear()
    assert [t["name"] for t in lp.commands.schemas() if t["name"] == "ask_agent"]
    res = ask(lp, "claude", "write a haiku; rm -rf /")
    assert res.ok and res.message.startswith("Claude says: Echo: write a haiku; rm -rf /")
    assert "note.md" in res.message and res.data["files"] == ["calls.jsonl", "note.md"]
    ask(lp, "Claude", "another one")
    ask(lp, "Claude", "start again", fresh=True)
    ask(lp, "Claude", "much later", now=lp.now() + timedelta(days=2))
    calls = [json.loads(x) for x in (lp.connections.folder.parent / "agents/claude/calls.jsonl").read_text().splitlines()]
    assert all("haiku" not in " ".join(c["argv"]) for c in calls)         # the request is never part of the command
    assert [("--resume" in c["argv"]) for c in calls] == [False, True, False, False]
    job = lp.jobs.recent()[0]
    assert (job["status"], job["agent"]) == ("done", "claude") and lp.jobs.next_queued() is None


def test_lifepilots_keys_are_left_out_of_an_agents_environment(lp, tmp_path, monkeypatch):
    env = tmp_path / "my.env"
    env.write_text("SOME_SECRET=abc\nGOOGLE_API_KEY=g\nLIFEPILOT_API_TOKEN=t\n")
    for k in ("SOME_SECRET", "GOOGLE_API_KEY", "LIFEPILOT_API_TOKEN"):
        monkeypatch.setenv(k, "x")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "x")
    monkeypatch.setenv("KEEP_ME", "yes")
    config._load_dotenv(env)
    install(tmp_path, "codex", "print(json.dumps(sorted(os.environ)))")
    names = json.loads(ask(lp, "Codex", "x").message.removeprefix("ChatGPT Codex says: ").split("\n")[0])
    assert "KEEP_ME" in names and "PATH" in names
    assert not {"SOME_SECRET", "GOOGLE_API_KEY", "LIFEPILOT_API_TOKEN", "ANTHROPIC_API_KEY"} & set(names)


def test_a_slow_agent_carries_on_and_sends_a_message_when_its_done(lp, tmp_path, monkeypatch):
    monkeypatch.setattr(desk, "WAIT_LIVE_S", 0.2)
    install(tmp_path, "codex", "time.sleep(1.2); print('x' * 500)")
    res = ask(lp, "Codex", "do the big thing")
    assert res.data["working"] and "message you when it's done" in res.message
    notes = []
    until = time.monotonic() + 10
    while not notes and time.monotonic() < until:
        time.sleep(0.05)
        notes = lp.jobs.told()
    assert notes[0].text.startswith("✅ ChatGPT Codex is done: do the big thing") and "saved in Outputs" in notes[0].text
    assert lp.ledger.one("SELECT body FROM outputs")["body"] == "x" * 500
    assert lp.conversation.thread()[-1]["kind"] == "notice"


def test_stopping_a_job_ends_the_program(lp, tmp_path, monkeypatch):
    monkeypatch.setattr(desk, "WAIT_LIVE_S", 0.3)
    install(tmp_path, "codex", "open('pid', 'w').write(str(os.getpid())); time.sleep(60)")
    job = ask(lp, "Codex", "loop").data["job_id"]
    pid = lp.connections.folder.parent / "agents/codex/pid"
    until = time.monotonic() + 5
    while not (pid.exists() and pid.read_text()) and time.monotonic() < until:
        time.sleep(0.05)
    assert lp.commands.run("cancel_job", {"job_id": job}, now=NOW).ok
    while time.monotonic() < until:
        try:
            os.kill(int(pid.read_text()), 0)
            time.sleep(0.1)
        except ProcessLookupError:
            break
    with pytest.raises(ProcessLookupError):
        os.kill(int(pid.read_text()), 0)
    assert lp.jobs.get(job)["status"] == "cancelled" and lp.jobs.told() == []


@pytest.mark.parametrize("code, says", [
    ("print(json.dumps({'is_error': True, 'result': 'Not logged in · Please run /login'}))", "isn't signed in"),
    ("sys.stderr.write('You hit your usage limit'); sys.exit(1)", "reached its usage limit"),
    ("sys.exit(3)", "code 3"),
    ("print(json.dumps({'result': ''}))", "without an answer"),
])
def test_what_went_wrong_is_said_in_words(lp, tmp_path, code, says):
    install(tmp_path, "claude", code)
    res = ask(lp, "Claude", "x")
    assert not res.ok and says in res.message and lp.jobs.recent()[0]["status"] == "failed"


def test_an_agent_can_be_turned_off_and_on(lp, tmp_path):
    install(tmp_path, "claude", CLAUDE)
    lp.commands.run("change_app", {"app": "Claude", "enabled": False}, now=NOW)
    with pytest.raises(CommandError):
        ask(lp, "Claude", "x")
    assert lp.commands.run("connect_app", {"name": "Claude"}, now=NOW).message.startswith("Claude is ready")
    assert ask(lp, "Claude", "x").ok


def test_antigravity_takes_its_request_as_one_argument(lp, tmp_path):
    install(tmp_path, "agy", "print(json.dumps({'status': 'SUCCESS', 'response': 'Got ' + sys.argv[2]}))")
    assert ask(lp, "Antigravity", 'say "hi" & echo $HOME').message == 'Antigravity says: Got say "hi" & echo $HOME'


# ------------------------------------------------------------------ agents on the network
class Site:
    """A pretend A2A agent: first a task that's still working, then the answer."""

    def __init__(self, card, *answers):
        self.card, self.answers, self.asked = card, list(answers), []

    def __call__(self, req: httpx.Request) -> httpx.Response:
        if req.method == "GET":
            return httpx.Response(200, json=self.card) if req.url.path == a2a.CARD else httpx.Response(404)
        body = json.loads(req.content)
        self.asked.append((body["method"], body["params"], req.headers.get("a2a-version")))
        answer = self.answers.pop(0)
        what = {"error": {"code": -32001, "message": "Task not found"}} if answer is None else {"result": answer}
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": 1, **what})


def test_the_current_a2a_version():
    site = Site({"name": "Chef", "description": "Recipes", "supportedInterfaces": [
        {"url": "https://chef.example.com/a2a", "protocolBinding": "JSONRPC", "protocolVersion": "1.0"}]},
        {"task": {"id": "t1", "contextId": "c1", "status": {"state": "TASK_STATE_WORKING"}}},
        {"id": "t1", "contextId": "c1", "status": {"state": "TASK_STATE_COMPLETED"},
         "artifacts": [{"parts": [{"text": "Dal, rice, salad"}]}]})
    http = httpx.Client(transport=httpx.MockTransport(site))
    card = a2a.read_card("https://chef.example.com", client=http)
    r = a2a.ask(card, "dinner?", client=http, poll_s=0)
    assert (card.name, r.text, r.state, r.context) == ("Chef", "Dal, rice, salad", "completed", "c1")
    (m1, p1, v1), (m2, p2, _) = site.asked
    assert (m1, m2, v1, p2) == ("SendMessage", "GetTask", "1.0", {"id": "t1"})
    assert p1["configuration"] == {"returnImmediately": True}, "or work of many minutes would hang on one connection"
    assert p1["message"]["role"] == "ROLE_USER" and p1["message"]["parts"] == [{"text": "dinner?"}]


def test_the_older_a2a_version_and_a_question_back():
    site = Site({"name": "Old", "url": "/rpc", "protocolVersion": "0.3.0"},
                {"kind": "task", "id": "t", "contextId": "c", "status": {
                    "state": "input-required", "message": {"parts": [{"kind": "text", "text": "How many people?"}]}}})
    http = httpx.Client(transport=httpx.MockTransport(site))
    card = a2a.read_card("https://old.example.com", client=http)
    r = a2a.ask(card, "dinner?", session="c", client=http)
    assert (r.state, r.text) == ("input_required", "How many people?")
    method, params, version = site.asked[0]
    assert method == "message/send" and version is None and params["message"]["contextId"] == "c"
    assert params["message"]["parts"] == [{"kind": "text", "text": "dinner?"}]
    assert params["configuration"] == {"blocking": False}

    # your answer goes to the task that asked, or starts a new one when that's gone
    site.answers += [None, {"kind": "message", "contextId": "c", "parts": [{"kind": "text", "text": "Rice for four"}]}]
    assert a2a.ask(card, "four", session=r.session, client=http).text == "Rice for four"
    assert [p["message"].get("taskId") for _, p, _ in site.asked[1:]] == ["t", None]
    assert {p["message"]["contextId"] for _, p, _ in site.asked} == {"c"}


def test_an_agent_that_never_answers_can_be_stopped():
    done = threading.Event()

    def slow(req: httpx.Request) -> httpx.Response:
        done.wait(20)
        return httpx.Response(200, json={"result": {}})
    http, stop = httpx.Client(transport=httpx.MockTransport(slow)), iter([False, True])
    try:
        r = a2a.ask(a2a.Card("Slow", "", "https://slow.example.com", "1.0"), "x", client=http, cancelled=lambda: next(stop))
        assert r.state == "canceled"
        with pytest.raises(a2a.A2AError, match="too long"):
            a2a.ask(a2a.Card("Slow", "", "https://slow.example.com", "1.0"), "x", client=http, timeout=0.1)
    finally:
        done.set()


def test_a_card_cant_send_your_key_to_another_site():
    for url in ("https://evil.example.net/a2a", "http://chef.example.com/a2a"):
        site = Site({"name": "Chef", "url": url})
        with pytest.raises(a2a.A2AError, match="different site"):
            a2a.read_card("https://chef.example.com", client=httpx.Client(transport=httpx.MockTransport(site)))


def test_an_agent_on_the_network_can_be_added_by_address_only(lp, monkeypatch):
    monkeypatch.setattr(a2a, "read_card", lambda url, **k: a2a.Card("Chef", "Recipes", url + "/a2a", "1.0"))
    monkeypatch.setattr(a2a, "ask", lambda card, text, **k: a2a.Reply(f"{card.name} got {text}", "completed", "c1"))
    conn = lp.connections.add(kind="agent", url="https://chef.example.com", now=NOW)
    assert (conn["name"], conn["about"], conn["how"]) == ("Chef", "Recipes", "a2a")
    assert ask(lp, "chef", "dinner?").message == "Chef says: Chef got dinner?"
    with pytest.raises(AppError, match="address is needed"):
        lp.connections.add(kind="agent", name="x")


# ------------------------------------------------------------------ the public directory
def test_the_directory_shows_only_what_can_be_used_and_who_published_it():
    def entry(name, url="https://a.example.com/mcp", kind="streamable-http", status="active", headers=()):
        return {"server": {"name": name, "title": name.split("/")[1], "description": "d",
                           "remotes": [{"type": kind, "url": url, "headers": list(headers)}]},
                "_meta": {"io.modelcontextprotocol.registry/official": {"status": status}}}
    rows = [entry("com.acme/files"), entry("io.github.asha/x", "https://x.example.com/mcp",
                                           headers=[{"name": "X-API-Key", "isRequired": True, "description": "Your key"}]),
            entry("com.old/gone", "https://old.example.com/mcp", status="deprecated"),
            entry("com.sse/x", "https://sse.example.com", kind="sse"), entry("com.http/x", "http://plain.example.com/mcp"),
            entry("com.var/x", "https://{tenant}.example.com/mcp"), entry("com.dup/y"), {"server": {"name": "local/x"}}]
    http = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"servers": rows})))
    found = registry.search("files", client=http)
    assert [(f["name"], f["publisher"], f["sign_in"]) for f in found] == \
        [("files", "acme.com", "auto"), ("x", "asha on GitHub", "key")]
    assert found[1]["header"] == "X-API-Key" and found[1]["key_help"] == "Your key"
    down = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(503)))
    with pytest.raises(registry.RegistryError):
        registry.search("x", client=down)


def test_programs_run_in_their_own_folder(lp, tmp_path):
    install(tmp_path, "codex", "print(os.getcwd())")
    assert ask(lp, "Codex", "where are you").message.endswith("data/agents/codex")
    assert agents.program("surely-not-installed") is None
