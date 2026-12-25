"""Memory: what LifePilot knows about you, readable and editable."""
import asyncio
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from lifepilot.chat import Conversation
from lifepilot.chatmodels import ToolCall, Turn
from lifepilot.commands import CommandError
from lifepilot.config import Settings
from lifepilot.core import LifePilot
from lifepilot.ledger import Ledger

NOW = datetime(2026, 12, 21, 15, 0, tzinfo=ZoneInfo("Asia/Kolkata"))


@pytest.fixture
def lp():
    return LifePilot(Settings(use_activitywatch=False), Ledger(":memory:"))


class Model:
    provider, model = "fake", "fake-1"

    def __init__(self, *turns):
        self.turns, self.seen = list(turns), []

    def respond(self, system, messages, tools):
        self.seen.append(system)
        return self.turns.pop(0)


def test_the_assistant_remembers_from_the_chat_and_uses_it_next_time(lp):
    model = Model(Turn("", [ToolCall("remember", {"text": "Is vegetarian", "kind": "preference"})]),
                  Turn("Noted, I'll remember you're vegetarian."),
                  Turn("Paneer tikka?"))
    lp.conversation = Conversation(lp, model)
    asyncio.run(lp.conversation.reply("btw I'm vegetarian", now=NOW))
    m = lp.memory.all()[0]
    assert (m["text"], m["kind"], m["source"]) == ("Is vegetarian", "preference", "chat:web")
    asyncio.run(lp.conversation.reply("what should I order tonight?", now=NOW))
    assert f"- [{m['id']}] (preference) Is vegetarian" in model.seen[-1]


def test_a_town_belongs_with_the_weather(lp):
    """Kept as a memory only, it would be known, and the weather would still ask where they live."""
    run = lambda text: lp.commands.run("remember", {"text": text}, actor="assistant", source="chat:web").data  # noqa: E731
    assert "live_in" in run("Lives in Pune")["next"] and "live_in" in run("Has moved to Goa")["next"]
    assert "next" not in run("Likes living on filter coffee")


def test_saying_it_twice_keeps_one_memory_and_edits_and_forgets_work(lp):
    r1 = lp.commands.run("remember", {"text": "Ravi is their roommate", "kind": "person"}, now=NOW)
    r2 = lp.commands.run("remember", {"text": "ravi is their  roommate."}, now=NOW)
    assert r1.message == "I'll remember that." and r2.message == "I already knew that."
    mid = r1.data["memory_id"]
    lp.commands.run("update_memory", {"memory_id": mid, "text": "Ravi was their roommate until 2026"}, now=NOW)
    assert lp.memory.get(mid)["text"] == "Ravi was their roommate until 2026" and lp.memory.get(mid)["kind"] == "person"
    assert lp.ledger.search("ravi")[0]["kind"] == "memory"
    lp.commands.run("forget", {"memory_id": mid}, now=NOW)
    assert lp.memory.all() == [] and lp.memory.prompt_lines() == [] and lp.ledger.search("ravi") == []
    lp.ledger.rebuild()
    assert lp.memory.all() == []
    with pytest.raises(CommandError, match="no memory"):
        lp.commands.run("forget", {"memory_id": mid}, now=NOW)
    with pytest.raises(CommandError, match="under 300"):
        lp.commands.run("remember", {"text": "x" * 301}, now=NOW)


def test_calls_start_with_what_it_remembers(lp):
    from lifepilot.voice.brief import briefing
    lp.memory.save("Wants to run a 10k by March", "goal", now=NOW)
    assert "(goal) Wants to run a 10k by March" in briefing(lp, reason="you called", now=NOW)


def test_memory_api(lp):
    from fastapi.testclient import TestClient

    from lifepilot.server import build_api
    with TestClient(build_api(lp, token="t", heartbeat_s=None)) as c:
        c.headers["Authorization"] = "Bearer t"
        mid = c.post("/v1/memories", json={"text": "Studies at IIT Delhi", "kind": "about_me"}).json()["id"]
        assert c.get("/v1/memories").json()[0]["text"] == "Studies at IIT Delhi"
        assert c.put(f"/v1/memories/{mid}", json={"text": "Studies CS at IIT Delhi", "kind": "about_me"}).status_code == 200
        assert c.get("/v1/memories?kind=about_me").json()[0]["text"] == "Studies CS at IIT Delhi"
        assert c.post("/v1/memories", json={"text": "x", "kind": "bogus"}).status_code == 422
        assert c.delete(f"/v1/memories/{mid}").json() == {"ok": True}
        assert c.delete(f"/v1/memories/{mid}").status_code == 404
        assert c.get("/v1/memories").json() == []
