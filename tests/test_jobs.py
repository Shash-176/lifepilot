"""Background jobs, outputs, web search and reading pages."""
import asyncio
from datetime import datetime
from zoneinfo import ZoneInfo

import httpx
import pytest

from lifepilot.chat import Conversation
from lifepilot.chatmodels import ModelError, ToolCall, Turn
from lifepilot.commands import CommandError
from lifepilot.config import Settings
from lifepilot.core import LifePilot
from lifepilot.ledger import Ledger
from lifepilot.web import WebError, check_public, fetch_text, html_to_text

NOW = datetime(2026, 12, 21, 15, 0, tzinfo=ZoneInfo("Asia/Kolkata"))


class Model:
    provider, model = "fake", "fake-1"

    def __init__(self, *turns, search=None):
        self.turns, self.seen = list(turns), []
        if search is not None:
            self.search = search

    def respond(self, system, messages, tools):
        self.seen.append((system, [dict(m) for m in messages], [t["name"] for t in tools]))
        t = self.turns.pop(0)
        if isinstance(t, Exception):
            raise t
        return t


@pytest.fixture
def lp():
    return LifePilot(Settings(use_activitywatch=False), Ledger(":memory:"))


def start(lp, title="Plan exam week", instructions="fit revision around my calendar"):
    return lp.commands.run("start_job", {"title": title, "instructions": instructions},
                           actor="assistant", source="chat:web", now=NOW)


def test_a_job_works_in_the_background_saves_an_output_and_reports(lp):
    r = start(lp)
    assert r.message == "On it: Plan exam week. I'll work on it and message you when it's done."
    model = Model(Turn("", [ToolCall("list_tasks", {})]),
                  Turn("", [ToolCall("save_output", {"title": "Exam week plan", "body": "# Plan\n- Mon: maths"})]),
                  Turn("Your exam week is planned: maths first, physics Thursday."))
    lp.conversation = Conversation(lp, model)
    notices = asyncio.run(lp.jobs.work())
    assert len(notices) == 1 and notices[0].kind == "job"
    assert notices[0].text.startswith("✅ Done: Plan exam week.\nYour exam week is planned")
    assert "📄 Saved: Exam week plan" in notices[0].text
    job = lp.jobs.get(r.data["job_id"])
    assert job["status"] == "done" and job["summary"].startswith("Your exam week")
    out = lp.ledger.one("SELECT * FROM outputs")
    assert out["title"] == "Exam week plan" and out["job"] == job["id"]
    system = model.seen[0][0]
    assert "background job they gave you: “Plan exam week”" in system and "fit revision" in system
    assert lp.conversation.thread()[-1]["text"] == notices[0].text          # the report is in the thread
    assert asyncio.run(lp.jobs.work()) == []                                  # nothing left
    assert "Exam week plan" in lp.commands.run("read_output", {"output_id": out["id"]}, now=NOW).message
    assert "output" in {h["kind"] for h in lp.ledger.search("maths")}


def test_a_long_answer_is_saved_even_if_the_model_forgot_to(lp):
    start(lp)
    lp.conversation = Conversation(lp, Model(Turn("A long plan. " * 50)))
    notices = asyncio.run(lp.jobs.work())
    assert lp.ledger.one("SELECT title FROM outputs")["title"] == "Plan exam week"
    assert notices[0].text == "✅ Done: Plan exam week.\n📄 Saved: Plan exam week (Outputs on the chat page)"


def test_failures_cancel_and_restart_recovery(lp):
    jid = start(lp).data["job_id"]
    lp.conversation = Conversation(lp, Model(ModelError("Gemini's free limit is used up for now")))
    n = asyncio.run(lp.jobs.work())
    assert lp.jobs.get(jid)["status"] == "failed" and "free limit" in n[0].text
    jid2 = start(lp, "Two").data["job_id"]
    assert lp.commands.run("cancel_job", {"job_id": jid2}, now=NOW).message == "Stopped “Two”."
    assert lp.commands.run("cancel_job", {"job_id": jid2}, now=NOW).ok is False
    assert asyncio.run(lp.jobs.work()) == []
    jid3 = start(lp, "Three").data["job_id"]
    lp.ledger.record("job.started", "assistant", {"job": jid3}, ts=NOW)
    assert lp.jobs.recover(NOW) == 1 and "restarted" in lp.jobs.get(jid3)["error"]
    lp.conversation = Conversation(lp, None)
    jid4 = start(lp, "Four").data["job_id"]
    n = asyncio.run(lp.jobs.work())
    assert lp.jobs.get(jid4)["status"] == "failed" and "need the chat model" in n[0].text


def test_a_background_job_cannot_confirm_risky_changes(lp):
    tid = lp.commands.run("add_task", {"title": "Essay"}, now=NOW).data["task_id"]
    start(lp, "Tidy up", "close finished tasks")
    lp.conversation = Conversation(lp, Model(Turn("", [ToolCall("drop_task", {"task_id": tid, "confirm": True})]),
                                             Turn("Asked you about the essay.")))
    asyncio.run(lp.jobs.work())
    assert lp.ledger.one("SELECT status FROM tasks WHERE id=?", tid)["status"] == "open"
    assert lp.commands.policy.pending()[0]["command"] == "drop_task"


def test_google_search_is_offered_with_a_searching_model_and_keeps_its_suggestions(lp):
    lp.s.search = "google"
    lp.conversation = Conversation(lp, Model())
    assert "web_search" not in [t["name"] for t in lp.commands.schemas()]
    found = {"answer": "Open till 10pm.", "sources": [{"title": "Gym", "url": "https://gym.example"}],
             "suggestions_html": "<div>chips</div>"}
    model = Model(Turn("", [ToolCall("web_search", {"query": "gym hours saket"})]), Turn("It's open till 10pm."),
                  search=lambda q: found)
    lp.conversation = Conversation(lp, model)
    res = asyncio.run(lp.conversation.reply("when does the gym close?", now=NOW))
    assert "web_search" in model.seen[0][2]
    me = res["messages"][-1]
    assert me["meta"]["search_suggestions"] == ["<div>chips</div>"]
    result = model.seen[1][1][-1]["results"][0][1]
    assert "suggestions_html" not in result.get("data", {})                  # not sent back to the model
    assert result["message"] == "Open till 10pm.\nSources:\n- Gym: https://gym.example"


def test_reading_pages_refuses_your_own_network():
    for url in ("http://127.0.0.1:8080/v1/tasks", "http://localhost:5600", "http://192.168.1.1/",
                "http://10.0.0.5", "http://100.101.102.103", "https://pc.tail0123.ts.net/chat", "file:///etc/passwd",
                "http://[::1]/", "http://169.254.169.254/latest/meta-data"):
        with pytest.raises(WebError):
            check_public(url)


def test_fetching_follows_only_public_redirects(monkeypatch):
    import lifepilot.web as web
    monkeypatch.setattr(web, "check_public", lambda u: u if "evil" not in u else (_ for _ in ()).throw(WebError("own network")))

    def handler(req):
        if req.url.path == "/go":
            return httpx.Response(302, headers={"location": "http://evil.local/x"})
        return httpx.Response(200, headers={"content-type": "text/html"},
                              html="<!DOCTYPE html PUBLIC '-//W3C//DTD XHTML 1.0//EN'><title>Gyms</title><nav>menu</nav><h1>Best gyms</h1><p>Open &amp; cheap</p>"
                                   "<script>x()</script><ul><li>One</li><li>Two</li></ul>")
    client = httpx.Client(transport=httpx.MockTransport(handler))
    page = fetch_text("https://site.example/page", client=client)
    assert page["title"] == "Gyms" and page["text"] == "Best gyms\nOpen & cheap\n- One\n- Two" and page["thin"]
    with pytest.raises(WebError, match="own network"):
        fetch_text("https://site.example/go", client=client)


def test_telegram_on_its_own_runs_jobs_and_brings_back_agents_answers(lp):
    from types import SimpleNamespace

    from lifepilot.bot import _start_jobs, _stop_jobs
    lp.s.telegram_user_id = 7
    lp.conversation = Conversation(lp, Model(Turn("Three gyms, compared.")))
    start(lp, title="Gyms near me")
    lp.jobs.tell("Codex says: the export button was never wired up.", "you asked Codex")
    sent = []

    class Bot:
        async def send_message(self, chat, text, **_):
            sent.append((chat, text))

    async def run():
        app = SimpleNamespace(bot=Bot(), bot_data={"lp": lp})
        await _start_jobs(app)
        for _ in range(200):
            if len(sent) == 2:
                break
            await asyncio.sleep(0.01)
        await _stop_jobs(app)
        assert "jobs" not in app.bot_data
    asyncio.run(run())
    assert sent == [(7, "Codex says: the export button was never wired up."),
                    (7, "✅ Done: Gyms near me.\nThree gyms, compared.")]


def test_html_to_text_drops_scripts_and_styles():
    assert html_to_text("<style>a{}</style><p>Hi</p><script>bad()</script>") == ("", "Hi")


def test_jobs_and_outputs_api(lp):
    from fastapi.testclient import TestClient

    from lifepilot.server import build_api
    start(lp)
    lp.jobs.save_output("Packing list", "- socks", now=NOW)
    with TestClient(build_api(lp, token="t", heartbeat_s=None)) as c:
        c.headers["Authorization"] = "Bearer t"
        assert c.get("/v1/jobs").json()[0]["status"] == "queued"
        o = c.get("/v1/outputs").json()[0]
        assert o["title"] == "Packing list" and o["chars"] == 7
        assert c.get(f"/v1/outputs/{o['id']}").json()["body"] == "- socks"
        assert c.get("/v1/outputs/999").status_code == 404
        assert "Outputs" in c.get("/chat").text
