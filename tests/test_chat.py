"""One conversation: chat, notices, approvals and calls in one searchable thread."""
import asyncio
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from lifepilot.chat import Conversation, plain_yes
from lifepilot.chatmodels import ModelError, ToolCall, Turn
from lifepilot.config import Settings
from lifepilot.core import LifePilot
from lifepilot.ledger import Ledger
from lifepilot.policy import is_live

IST = ZoneInfo("Asia/Kolkata")
NOW = datetime(2026, 12, 21, 15, 0, tzinfo=IST)


class FakeModel:
    """Plays back scripted turns and remembers what it was shown."""
    provider, model = "fake", "fake-1"

    def __init__(self, *turns):
        self.turns = list(turns)
        self.seen = []

    def respond(self, system, messages, tools):
        self.seen.append({"system": system, "messages": [dict(m) for m in messages], "tools": tools})
        turn = self.turns.pop(0)
        if isinstance(turn, Exception):
            raise turn
        return turn(messages) if callable(turn) else turn


@pytest.fixture
def lp():
    return LifePilot(Settings(use_activitywatch=False, shadow_mode=False, user_name="Asha"), Ledger(":memory:"))


def talk(lp, model, text, now=NOW):
    lp.conversation = Conversation(lp, model)
    return asyncio.run(lp.conversation.reply(text, now=now))


def task(lp, title):
    return lp.commands.run("add_task", {"title": title}, now=NOW).data["task_id"]


def test_a_reply_can_change_things_through_commands_and_says_what_it_did(lp):
    model = FakeModel(Turn("", [ToolCall("add_task", {"title": "Call the bank", "due": "tomorrow 10am"}, "c1")]),
                      Turn("Added: call the bank tomorrow at 10."))
    res = talk(lp, model, "remind me to call the bank tomorrow at 10")
    you, me = res["messages"]
    assert (you["role"], you["text"]) == ("you", "remind me to call the bank tomorrow at 10")
    assert me["role"] == "assistant" and me["text"] == "Added: call the bank tomorrow at 10."
    assert me["meta"]["tools"][0]["name"] == "add_task" and me["meta"]["tools"][0]["ok"]
    t = lp.ledger.one("SELECT * FROM tasks")
    assert t["title"] == "Call the bank" and t["due"].startswith("2026-12-22T10:00")
    cmd = next(lp.ledger.events("command.received"))
    assert cmd.payload["source"] == "chat:web" and cmd.payload["utterance"].startswith("remind me")
    # the model saw the facts of right now, every command as a tool, and the tool's answer
    first, second = model.seen
    assert "Asha" in first["system"] and "Monday 21 December 2026" in first["system"]
    assert {"add_task", "search_history", "complete_task"} <= {t["name"] for t in first["tools"]}
    assert second["messages"][-1]["role"] == "tool"
    assert second["messages"][-1]["results"][0][1]["ok"] is True


def test_notices_calls_and_approvals_share_the_thread_and_the_model_sees_them(lp):
    lp.ledger.record("notice.sent", "chief", {"kind": "followup", "rung": "voice note",
                                              "text": "Checking in like we agreed: the essay.", "reason": "you asked"},
                     ts=NOW - timedelta(minutes=30))
    lp.ledger.record("call.offered", "chief", {"call": "abc", "reason": "your timebox ended"}, ts=NOW - timedelta(minutes=20))
    lp.ledger.record("call.answered", "user", {"call": "abc"}, ts=NOW - timedelta(minutes=20))
    lp.ledger.record("call.ended", "concierge", {"call": "abc", "duration_s": 95, "transcript": [
        {"role": "assistant", "text": "Your timebox for the essay ended."},
        {"role": "user", "text": "Give me twenty more minutes."}]}, ts=NOW - timedelta(minutes=18))
    model = FakeModel(Turn("Sure."))
    talk(lp, model, "what did we agree on the call?")
    kinds = [m["kind"] for m in lp.conversation.thread()]
    assert kinds == ["notice", "call", "chat", "chat"]
    call = lp.conversation.thread()[1]
    assert call["text"].startswith("📞 Call, 2 min: your timebox ended") and "You: Give me twenty" in call["text"]
    history = model.seen[0]["messages"]
    # the thread opens with LifePilot's notice and call; most APIs want the person first, so those go to
    # the system prompt's facts instead of the history
    assert [m["role"] for m in history] == ["user"]
    model2 = FakeModel(Turn("Twenty more minutes on the essay."))
    talk(lp, model2, "remind me")
    h = model2.seen[0]["messages"]
    assert [m["role"] for m in h] == ["user", "assistant", "user"] and h[1]["text"] == "Sure."


def test_confirm_only_counts_right_after_the_question_and_a_yes(lp):
    tid = task(lp, "Submit form")
    # the model tries to confirm on its own: it gets the question back instead
    model = FakeModel(Turn("", [ToolCall("complete_task", {"task_id": tid, "confirm": True})]),
                      Turn("Mark “Submit form” done? Say yes to confirm."))
    res = talk(lp, model, "i think the form is done")
    assert lp.ledger.one("SELECT status FROM tasks WHERE id=?", tid)["status"] == "open"
    assert res["messages"][-1]["meta"]["asked"] == ["complete_task"]
    assert model.seen[1]["messages"][-1]["results"][0][1]["needs_confirmation"] is True
    # "no" doesn't confirm, even if the model claims it does
    model = FakeModel(Turn("", [ToolCall("complete_task", {"task_id": tid, "confirm": True})]), Turn("Okay."))
    talk(lp, model, "no wait")
    assert lp.ledger.one("SELECT status FROM tasks WHERE id=?", tid)["status"] == "open"
    # asked again, then yes: now it runs
    ask = FakeModel(Turn("", [ToolCall("complete_task", {"task_id": tid})]), Turn("Mark it done?"))
    talk(lp, ask, "i think it's finished")
    model = FakeModel(Turn("Done, one less."))
    res = talk(lp, model, "haan, yes")
    assert lp.ledger.one("SELECT status FROM tasks WHERE id=?", tid)["status"] == "done"
    assert "From LifePilot itself: their yes has been carried out." in model.seen[0]["messages"][-1]["text"]
    assert res["messages"][-1]["text"] == "Done, one less." and "asked" not in res["messages"][-1]["meta"]


def test_a_plain_yes_does_exactly_what_was_asked(lp):
    """The model repeats itself, asks once more or picks another task: the yes still belongs to the step it was for."""
    a, b = task(lp, "Submit form"), task(lp, "Old idea")
    talk(lp, FakeModel(Turn("", [ToolCall("drop_task", {"task_id": b})]), Turn("Drop “Old idea” for good?")), "drop the old idea")
    model = FakeModel(Turn("", [ToolCall("drop_task", {"task_id": a, "confirm": True})]), Turn("Sorry, can you confirm again?"))
    talk(lp, model, "Yes, go ahead!")
    status = lambda t: lp.ledger.one("SELECT status FROM tasks WHERE id=?", t)["status"]  # noqa: E731
    assert (status(a), status(b)) == ("open", "dropped")


def test_a_yes_with_a_change_is_the_models_to_work_out(lp):
    tid = task(lp, "Submit form")
    rule = {"command": "complete_task", "decision": "do"}
    talk(lp, FakeModel(Turn("", [ToolCall("set_rule", rule)]), Turn("From now on, without asking?")), "just mark things done")
    model = FakeModel(Turn("", [ToolCall("set_rule", {**rule, "decision": "ask", "confirm": True})]), Turn("Okay."))
    talk(lp, model, "yes but ask me first")
    assert lp.ledger.one("SELECT decision FROM rules")["decision"] == "ask"
    assert lp.ledger.one("SELECT status FROM tasks WHERE id=?", tid)["status"] == "open"


@pytest.mark.parametrize("words,plain", [
    ("Yes.", True), ("yes please", True), ("Ok, go ahead", True), ("haan kar do", True), ("जी हाँ", True), ("Yes! 👍", True),
    ("Sure, thanks", True), ("yes but tomorrow", False), ("yes, and call Mom", False), ("okay then what", False), ("no", False),
    ("yesterday", False), ("हाँ लेकिन कल", False), ("", False)])
def test_what_counts_as_a_plain_yes(words, plain):
    assert plain_yes(words) is plain


def test_a_rule_lets_the_assistant_act_without_asking(lp):
    tid = task(lp, "Pay rent")
    lp.commands.policy.set_rule("complete_task", "assistant", "do", actor="user", now=NOW)
    model = FakeModel(Turn("", [ToolCall("complete_task", {"task_id": tid})]), Turn("Marked done."))
    talk(lp, model, "rent's paid")
    assert lp.ledger.one("SELECT status FROM tasks WHERE id=?", tid)["status"] == "done"


def test_money_never_moves_from_the_chat(lp):
    from lifepilot.commands import Result, Spec
    lp.commands.register(Spec("send_money", "Send money", {"amount": {"type": "number"}}, ["amount"],
                              lambda a, **k: Result(True, "sent"), moves_money=True))
    model = FakeModel(Turn("", [ToolCall("send_money", {"amount": 500, "confirm": True})]), Turn("I can't do that."))
    talk(lp, model, "yes send 500 to ravi")
    tools = lp.conversation.thread()[-1]["meta"]["tools"]
    assert tools[0]["ok"] is False and "off-limits" in tools[0]["message"]


def test_unknown_tools_and_bad_arguments_come_back_as_words(lp):
    model = FakeModel(Turn("", [ToolCall("launch_rocket", {}), ToolCall("snooze_task", {"task_id": "x"})]),
                      Turn("Sorry, I couldn't."))
    talk(lp, model, "do stuff")
    results = model.seen[1]["messages"][-1]["results"]
    assert all(r["ok"] is False and r["message"].startswith("Couldn't do that") for _, r in results)


def test_rounds_are_capped(lp):
    from lifepilot import chat
    loop = [Turn("", [ToolCall("what_now", {})]) for _ in range(chat.MAX_ROUNDS)]
    model = FakeModel(*loop)
    res = talk(lp, model, "loop forever")
    assert len(model.seen) == chat.MAX_ROUNDS
    assert res["messages"][-1]["text"]           # still answers, with the tools' words


def test_without_a_model_messages_are_captured_and_plain_questions_answered(lp):
    lp.conversation = Conversation(lp, None)
    res = asyncio.run(lp.conversation.reply("finish the essay by tomorrow 6pm and paid swiggy 240", now=NOW))
    assert lp.ledger.one("SELECT COUNT(*) AS n FROM tasks")["n"] == 1
    assert lp.ledger.one("SELECT COUNT(*) AS n FROM transactions")["n"] == 1
    assert "📌" in res["messages"][-1]["text"] and res["messages"][-1]["meta"]["model"] is None
    res = asyncio.run(lp.conversation.reply("what now?", now=NOW))
    assert "essay" in res["messages"][-1]["text"].lower()
    res = asyncio.run(lp.conversation.reply("search swiggy", now=NOW))
    assert "Found" in res["messages"][-1]["text"]


def test_a_model_failure_falls_back_and_says_why(lp):
    model = FakeModel(ModelError("Gemini's free limit is used up for now"))
    res = talk(lp, model, "buy milk tomorrow")
    me = res["messages"][-1]
    assert me["text"].startswith("Gemini's free limit is used up for now, so I handled this without it.")
    assert me["meta"]["model_error"] and lp.ledger.one("SELECT COUNT(*) AS n FROM tasks")["n"] == 1


def test_a_model_that_fails_halfway_does_not_do_things_twice(lp):
    model = FakeModel(Turn("", [ToolCall("log_payment", {"amount_rupees": 450, "merchant": "Blinkit"}),
                                ToolCall("add_task", {"title": "Buy milk"})]),
                      ModelError("Gemini's free limit is used up for now"))
    me = talk(lp, model, "I paid 450 to Blinkit, and buy milk")["messages"][-1]
    assert lp.ledger.one("SELECT COUNT(*) AS n FROM transactions")["n"] == 1
    assert lp.ledger.one("SELECT COUNT(*) AS n FROM tasks")["n"] == 1
    assert "₹450" in me["text"] and "Buy milk" in me["text"] and "without it" not in me["text"]
    assert me["meta"]["model_error"]
    # a question it had got to is still a question, and a yes still answers it
    tid = lp.ledger.one("SELECT id FROM tasks")["id"]
    model = FakeModel(Turn("", [ToolCall("drop_task", {"task_id": tid})]), ModelError("busy"))
    me = talk(lp, model, "drop the milk")["messages"][-1]
    assert "Say yes to confirm" in me["text"] and me["meta"]["asked"] == ["drop_task"]
    talk(lp, FakeModel(Turn("", [ToolCall("drop_task", {"task_id": tid, "confirm": True})]), Turn("Gone.")), "yes")
    assert lp.ledger.one("SELECT status FROM tasks")["status"] == "dropped"


def test_search_finds_chats_calls_tasks_and_survives_a_rebuild(lp):
    task(lp, "Renew passport")
    talk(lp, FakeModel(Turn("Noted.")), "मुझे कल डॉक्टर के पास जाना है")
    talk(lp, FakeModel(Turn("Okay.")), "the passport office opens at 9")
    hits = lp.ledger.search("passport")
    assert {h["kind"] for h in hits} == {"chat", "task"}
    assert lp.ledger.search("डॉक्टर")[0]["text"].startswith("मुझे")
    assert lp.ledger.search("pass off")[0]["text"] == "the passport office opens at 9"   # word prefixes
    lp.ledger.rebuild()
    assert len(lp.ledger.search("passport")) == 2
    r = lp.commands.run("search_history", {"query": "passport"}, now=NOW)
    assert r.ok and r.message.startswith("Found 2")


def test_search_without_fts5_falls_back_to_like(lp):
    lp.ledger.fts = False
    lp.ledger.db.execute("DELETE FROM messages_fts")
    talk(lp, FakeModel(Turn("Noted.")), "dentist on friday")
    assert lp.ledger.search("dentist")[0]["text"] == "dentist on friday"


def test_calls_hear_the_latest_chat(lp):
    from lifepilot.voice.brief import briefing
    talk(lp, FakeModel(Turn("Okay, I'll keep the evening free.")), "keep my evening free, I'm seeing friends")
    text = briefing(lp, reason="you called", now=NOW)
    assert "seeing friends" in text and "keep the evening free" in text


def test_chat_counts_as_live():
    assert is_live("chat:web") and is_live("chat:telegram") and is_live("call:abc")
    assert not is_live("chief") and not is_live("approval:3") and not is_live(None)


# ------------------------------------------------------------------ HTTP
@pytest.fixture
def client(lp):
    from fastapi.testclient import TestClient

    from lifepilot.server import build_api
    with TestClient(build_api(lp, token="s3cret", heartbeat_s=None)) as c:
        c.headers["Authorization"] = "Bearer s3cret"
        yield c


def test_chat_api_thread_paging_search_and_approval_answers(lp, client):
    tid = task(lp, "Water plants")
    lp.conversation = Conversation(lp, FakeModel(Turn("Hi! What's up?")))
    r = client.post("/v1/chat", json={"text": "hello"})
    assert r.status_code == 200 and [m["role"] for m in r.json()["messages"]] == ["you", "assistant"]
    assert client.get("/v1/chat").json()["model"] == "fake-1"
    assert client.post("/v1/chat", json={"text": "   "}).status_code == 422
    # an approval from the background shows up in the thread with buttons, and answering it is recorded
    lp.commands.run("complete_task", {"task_id": tid}, actor="chief", source="sweep")
    entries = client.get("/v1/thread").json()
    card = entries[-1]
    assert card["kind"] == "approval" and card["status"] == "pending"
    assert client.post(f"/v1/approvals/{card['meta']['approval']}", json={"answer": "allow_once"}).status_code == 200
    tail = client.get(f"/v1/thread?after={card['id']}").json()
    assert [m["role"] for m in tail] == ["you", "assistant"] and tail[0]["text"] == "Yes, this once."
    assert client.get("/v1/thread").json()[-3]["status"] == "allowed"
    first = entries[0]["id"]
    assert client.get(f"/v1/thread?before={first + 1}").json()[0]["id"] == first
    assert "task" in {h["kind"] for h in client.get("/v1/search?q=plants").json()}
    assert "Message LifePilot" in client.get("/chat").text


def test_pair_link_puts_the_token_after_the_hash():
    from lifepilot.pair import link, page
    s = Settings(api_token="a/b+c=", public_url="https://pc.example.ts.net")
    assert link(s) == "https://pc.example.ts.net/talk#token=a%2Fb%2Bc%3D"
    assert "<script" not in page("https://x<script>", "<svg></svg>").split("<svg>")[0].replace("<style>", "")


def test_gemini_adapter_round_trip():
    types = pytest.importorskip("google.genai.types")
    from lifepilot.chatmodels import Gemini

    sent = {}

    class Models:
        def generate_content(self, *, model, contents, config):
            sent.update(model=model, contents=contents, config=config)
            return types.GenerateContentResponse(candidates=[types.Candidate(content=types.Content(role="model", parts=[
                types.Part(function_call=types.FunctionCall(id="f1", name="add_task", args={"title": "Run"}),
                           thought_signature=b"sig")]))],
                usage_metadata=types.GenerateContentResponseUsageMetadata(prompt_token_count=100,
                                                                          candidates_token_count=7))

    g = Gemini.__new__(Gemini)
    g.types, g.model = types, "gemini-3.1-flash-lite"
    g.client = type("C", (), {"models": Models()})()
    tools = [{"name": "add_task", "description": "Add a task", "input_schema": {
        "type": "object", "properties": {"title": {"type": "string"}}, "required": ["title"],
        "additionalProperties": False}}]
    turn = g.respond("sys", [{"role": "user", "text": "hi"}, {"role": "assistant", "text": "Hello"},
                             {"role": "user", "text": "add run"}], tools)
    assert turn.calls == [ToolCall("add_task", {"title": "Run"}, "f1")] and turn.usage == {"in": 100, "out": 7}
    assert [c.role for c in sent["contents"]] == ["user", "model", "user"]
    assert sent["config"].thinking_config.thinking_level.lower() == "low"
    assert sent["config"].tools[0].function_declarations[0].name == "add_task"
    # the next round sends the model's own content back untouched (thought signature included) plus the result
    g.respond("sys", [{"role": "user", "text": "add run"},
                      {"role": "assistant", "text": "", "calls": turn.calls, "raw": turn.raw},
                      {"role": "tool", "results": [(turn.calls[0], {"ok": True, "message": "Added"})]}], tools)
    model_turn, result = sent["contents"][1], sent["contents"][2]
    assert model_turn.parts[0].thought_signature == b"sig"
    fr = result.parts[0].function_response
    assert (fr.name, fr.id, fr.response) == ("add_task", "f1", {"ok": True, "message": "Added"})


def test_gemini_waits_out_a_full_minute_but_not_a_full_day(monkeypatch):
    types = pytest.importorskip("google.genai.types")
    from google.genai.errors import ClientError, ServerError

    from lifepilot import chatmodels

    def full(quota, delay):
        return ClientError(429, {"error": {"code": 429, "status": "RESOURCE_EXHAUSTED", "message": "You exceeded your quota.", "details": [
            {"@type": "type.googleapis.com/google.rpc.QuotaFailure", "violations": [{"quotaId": quota}]},
            {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": delay}]}})

    minute = "GenerateRequestsPerMinutePerProjectPerModel-FreeTier"
    day = "GenerateRequestsPerDayPerProjectPerModel-FreeTier"
    slept, answers = [], []
    monkeypatch.setattr(chatmodels.time, "sleep", slept.append)

    class Models:
        def generate_content(self, **_):
            a = answers.pop(0)
            if isinstance(a, Exception):
                raise a
            return types.GenerateContentResponse(candidates=[types.Candidate(content=types.Content(role="model", parts=[types.Part(text=a)]))])

    g = chatmodels.Gemini.__new__(chatmodels.Gemini)
    g.types, g.model, g.client = types, "gemini-3.1-flash-lite", type("C", (), {"models": Models()})()

    def ask(*script):
        slept.clear()
        answers[:] = script
        return g.respond("sys", [{"role": "user", "text": "hi"}], []).text

    assert ask(full(minute, "12s"), "Hello") == "Hello" and slept == [12.5]
    for script, words in (((full(minute, "12s"), full(minute, "30s")), "Try again in a minute"), ((full(minute, "55s"),), "Try again in a minute"),
                          ((full(day, "3s"),), "for today"), ((ServerError(503, {"error": {"message": "overloaded"}}),), "didn't answer")):
        with pytest.raises(ModelError, match=words):
            ask(*script)
        assert not answers and len(slept) == len(script) - 1
