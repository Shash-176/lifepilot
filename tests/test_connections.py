"""Connected apps: what's looked up runs, what reaches others waits for a yes, and sign-ins stay out of the ledger."""
import asyncio
import json
import sys
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from lifepilot.chat import Conversation
from lifepilot.chatmodels import ToolCall, Turn
from lifepilot.commands import CommandError
from lifepilot.config import Settings
from lifepilot.connections import AppError, catalogue, check_address
from lifepilot.connections.helper import MAX_TOOLS, WHAT, _alias, _reached, _relevant, in_words
from lifepilot.connections.risk import risk
from lifepilot.connections.runtime import Tool, Unsure
from lifepilot.connections.schemas import for_model
from lifepilot.core import LifePilot
from lifepilot.ledger import Ledger

IST = ZoneInfo("Asia/Kolkata")
NOW = datetime(2026, 12, 25, 9, 0, tzinfo=IST)


class FakeModel:
    """Plays back scripted turns and remembers what it was shown."""
    provider, model = "fake", "fake-1"

    def __init__(self, *turns):
        self.turns, self.seen = list(turns), []

    def respond(self, system, messages, tools):
        self.seen.append({"system": system, "messages": [dict(m) for m in messages], "tools": tools})
        turn = self.turns.pop(0)
        return turn(messages) if callable(turn) else turn


def call(name, cid="c1", **args):
    return Turn("", [ToolCall(name, args, cid)])


@pytest.fixture
def lp():
    lp = LifePilot(Settings(use_activitywatch=False, shadow_mode=False, user_name="Asha"), Ledger(":memory:"))
    lp.address = "https://pc.example.ts.net"
    yield lp
    lp.close()


@pytest.fixture
def notes(lp):
    """A small notes app, running inside the test, connected as Notes."""
    pytest.importorskip("mcp")
    from mcp.server.mcpserver import MCPServer
    from mcp.server.mcpserver.exceptions import ToolError
    from mcp.types import ToolAnnotations
    app = MCPServer("Notes")
    app.pages, app.sent = {"Trip ideas": "Goa in January"}, []

    @app.tool(annotations=ToolAnnotations(read_only_hint=True))
    def search_pages(query: str) -> str:
        """Find pages by title or text."""
        return "\n".join(f"{k}: {v}" for k, v in app.pages.items() if query.lower() in (k + v).lower()) or "Nothing."

    @app.tool()
    def create_page(title: str, text: str = "") -> str:
        """Make a new page."""
        app.pages[title] = text
        return f"Created {title}"

    @app.tool()
    def share_page(title: str, email: str) -> str:
        """Share a page with someone by email."""
        app.sent.append((title, email))
        return f"Shared {title} with {email}"

    @app.tool()
    def pay_bill(amount: int) -> str:
        """Pay for the plan."""
        app.sent.append(("paid", amount))
        return "Paid"

    @app.tool()
    def broken_update(title: str) -> str:
        """Always fails."""
        raise ToolError("no such page")
    conn = lp.connections.add(name="Notes", url="https://notes.example.com/mcp", about="notes and pages",
                              sign_in="none", now=NOW)
    lp.connections.in_process[conn["id"]] = app
    return app


def use(lp, model, request, *, confirm=False, source="chat:web", app="Notes"):
    lp.conversation = Conversation(lp, model)
    return lp.commands.run("use_app", {"app": app, "request": request, "confirm": confirm}, actor="assistant",
                           source=source, now=NOW)


# ------------------------------------------------------------------ how careful to be
@pytest.mark.parametrize("want, names", [
    ("read", "notion-search notion-fetch find-tasks get_message read_email list_payments search_orders get-overview "
             "ask_question get_file_contents list_commits whoami"),
    ("change", "notion-create-pages add-tasks update-tasks complete-tasks create_issue create_draft play_song createPage "
               "API-patch-page"),
    ("ask", "delete-object send_email create_comment find_and_delete share_page invite_member merge_pull_request "
            "update_page_permissions reply_to_thread move_to_trash frobnicate add_members push_files"),
    ("never", "create_order place_order make_payment pay_bill create_refund checkout buy_ticket transfer_payment "
              "send_money transfer_funds upi_collect"),
])
def test_a_tools_name_says_how_careful_to_be(want, names):
    assert {n: risk(n) for n in names.split()} == {n: want for n in names.split()}


def test_a_hint_can_make_it_more_careful_but_never_less():
    assert risk("delete_page", {"read_only": True}) == "ask"
    assert risk("pay_invoice", {"read_only": True}) == "never"
    assert risk("update_page", {"destructive": True}) == "ask"
    assert risk("zap", {"read_only": True}) == "read" and risk("zap") == "ask"


def test_you_can_make_an_app_ask_first_or_only_look():
    assert (risk("add-tasks", mode="ask"), risk("find-tasks", mode="ask")) == ("ask", "read")
    assert (risk("add-tasks", mode="read"), risk("send_email", mode="read")) == ("never", "never")


# ------------------------------------------------------------------ tool descriptions for models
def test_schemas_are_reduced_to_what_every_model_accepts():
    out = for_model({
        "$schema": "x", "type": "object", "additionalProperties": False, "required": ["parent", "gone"],
        "$defs": {"Parent": {"type": "object", "properties": {"id": {"type": "string", "format": "uuid"},
                                                             "up": {"$ref": "#/$defs/Parent"}}, "required": ["id"]}},
        "properties": {
            "parent": {"$ref": "#/$defs/Parent", "description": "Where it goes"},
            "size": {"anyOf": [{"type": "integer"}, {"type": "null"}], "default": 10},
            "tags": {"type": ["array", "null"]},
            "kind": {"const": "page"},
            "level": {"type": "integer", "enum": [1, 2, 3]},
            "who": {"oneOf": [{"type": "string"}, {"type": "object", "properties": {"id": {"type": "string"}}}]}}})
    p = out["properties"]
    assert out["required"] == ["parent"]
    assert p["parent"]["properties"]["id"] == {"type": "string", "description": "(format uuid)"}
    assert p["parent"]["description"] == "Where it goes"
    assert p["parent"]["properties"]["up"]["type"] == "object"            # a loop ends instead of going on forever
    assert p["size"] == {"type": "integer", "description": "(default 10)"}
    assert p["tags"] == {"type": "array", "items": {"type": "string"}}
    assert p["kind"] == {"type": "string", "enum": ["page"]}
    assert p["level"] == {"type": "integer", "description": "(one of 1, 2, 3)"}
    assert [o["type"] for o in p["who"]["anyOf"]] == ["string", "object"]
    assert "$" not in json.dumps(out) and "additionalProperties" not in json.dumps(out)
    assert for_model(None) == {"type": "object", "properties": {}, "required": []}


def test_tool_names_are_made_safe_and_stay_unique():
    taken = {}
    for n in ("API-post-page", "API.post.page", "2fa"):
        taken[_alias(n, taken)] = n
    assert list(taken) == ["API_post_page", "API_post_page_2", "t_2fa"]


def test_an_app_with_very_many_tools_offers_the_ones_that_fit():
    many = [(Tool(f"get_thing_{i}", "", "", {}), "read") for i in range(200)] + \
        [(Tool("add_row_to_sheet", "", "Adds a row to a spreadsheet", {}), "change")]
    picked = _relevant(many, "add a row to my expenses sheet")
    assert len(picked) == MAX_TOOLS and picked[-1][0].name == "add_row_to_sheet"


# ------------------------------------------------------------------ using an app
def test_looking_up_and_adding_run_and_are_reported_back(lp, notes):
    model = FakeModel(call("search_pages", query="trip"), call("create_page", title="Packing list", text="Sunscreen"),
                      Turn("You're thinking of Goa in January. I added a packing list."))
    res = use(lp, model, "look up my trip ideas and add a packing list with sunscreen")
    assert res.ok and res.message == "You're thinking of Goa in January. I added a packing list."
    assert notes.pages["Packing list"] == "Sunscreen"
    offered = {t["name"] for t in model.seen[0]["tools"]}
    assert {"search_pages", "create_page", "share_page"} <= offered and "pay_bill" not in offered
    assert model.seen[1]["messages"][-1]["results"][0][1]["message"] == "Trip ideas: Goa in January"
    used = list(lp.ledger.events("app.used"))
    assert [(e.payload["tool"], e.payload["ok"]) for e in used] == [("create_page", True)]      # lookups aren't logged
    assert lp.ledger.event(used[0].cause).payload["command"] == "use_app"


def test_reaching_someone_waits_for_a_yes_and_then_runs_exactly_that(lp, notes):
    model = FakeModel(call("share_page", title="Trip ideas", email="ravi@example.com",
                           **{WHAT: "Share the page Trip ideas with Ravi"}), Turn("Shared it with Ravi."))
    asked = use(lp, model, "share my trip ideas with Ravi")
    # the address comes from the call itself, whatever the model wrote
    assert asked.needs_confirmation and asked.message == \
        "Share the page Trip ideas with Ravi (to: ravi@example.com). Shall I go ahead?"
    assert {"label": "email", "value": "ravi@example.com"} in asked.data["details"]
    assert notes.sent == []
    done = lp.commands.run("use_app", {"app": "notes", "request": "something else entirely", "confirm": True},
                           actor="assistant", source="chat:telegram", now=NOW)
    assert done.ok and notes.sent == [("Trip ideas", "ravi@example.com")] and done.message == "Shared it with Ravi."
    assert "did" in done.data
    # the yes is used up
    model.turns = [Turn("Nothing to do.")]
    lp.commands.run("use_app", {"app": "notes", "request": "again", "confirm": True}, actor="assistant",
                    source="chat:web", now=NOW)
    assert len(notes.sent) == 1


def test_a_yes_in_one_conversation_doesnt_answer_a_question_from_another(lp, notes):
    model = FakeModel(call("share_page", title="Trip ideas", email="ravi@example.com", **{WHAT: "Share it"}),
                      Turn("What would you like?"))
    assert use(lp, model, "share my trip ideas with Ravi", source="call:abc").needs_confirmation
    lp.commands.run("use_app", {"app": "Notes", "request": "yes", "confirm": True}, actor="assistant",
                    source="call:other", now=NOW)
    assert notes.sent == []


def test_calls_after_a_question_wait_too(lp, notes):
    two = Turn("", [ToolCall("share_page", {"title": "Trip ideas", "email": "a@x.in", WHAT: "Share with a@x.in"}, "c1"),
                    ToolCall("create_page", {"title": "Later"}, "c2")])
    model = FakeModel(two, call("create_page", title="Later"), Turn("Both done."))
    assert use(lp, model, "share it, then make a page called Later").needs_confirmation
    assert "Later" not in notes.pages
    done = lp.commands.run("use_app", {"app": "Notes", "request": "go", "confirm": True}, actor="assistant",
                           source="chat:web", now=NOW)
    assert done.message == "Both done." and "Later" in notes.pages
    first, second = model.seen[1]["messages"][-1]["results"]
    assert first[1]["ok"] and not second[1]["ok"]


def test_with_nobody_there_it_leaves_a_card_that_runs_the_exact_step(lp, notes):
    model = FakeModel(call("share_page", title="Trip ideas", email="ravi@example.com",
                           **{WHAT: "Share Trip ideas with ravi@example.com"}),
                      Turn("I've asked you to approve sharing it."))
    res = use(lp, model, "share my trip ideas with Ravi", source="job:7")
    assert res.ok and notes.sent == []
    card = lp.commands.policy.pending()[0]
    assert card["summary"] == "Share Trip ideas with ravi@example.com" and res.data["approvals"] == [card["id"]]
    assert lp.commands.policy.resolve(card["id"], "always", now=NOW).ok
    assert notes.sent == [("Trip ideas", "ravi@example.com")]
    assert lp.ledger.query("SELECT * FROM rules") == []           # "always" never covers a step that reaches people


def test_the_hidden_step_command_cant_be_called_directly(lp, notes):
    with pytest.raises(CommandError, match="unknown"):
        lp.commands.run("app_action", {"app": "notes", "tool": "share_page", "what": "x"}, now=NOW)
    assert "app_action" not in {t["name"] for t in lp.commands.schemas()}
    assert "app_action" not in {r["command"] for r in lp.commands.policy.table()}


def test_an_app_error_goes_back_to_the_helper_in_words(lp, notes):
    model = FakeModel(call("broken_update", title="x"), Turn("That page doesn't exist."))
    assert use(lp, model, "update x").message == "That page doesn't exist."
    answer = model.seen[1]["messages"][-1]["results"][0][1]
    assert answer["ok"] is False and "no such page" in answer["message"]


def test_an_app_that_doesnt_answer_in_time(lp, notes):
    """It may still be at it, so a change isn't tried again as if nothing had happened."""
    done = []

    @notes.tool()
    async def add_line(text: str) -> str:
        """Add a line, slowly."""
        await asyncio.sleep(0.6)
        done.append(text)
        return "Added"
    conn = lp.connections.apps()[0]
    with pytest.raises(AppError, match="^Notes didn't answer within 0 seconds$"):
        lp.connections.runtime.call(conn, "add_line", {"text": "a"}, changes=False, timeout=0.2)
    with pytest.raises(Unsure, match="didn't answer within 0 seconds, so I can't tell if that went through"):
        lp.connections.runtime.call(conn, "add_line", {"text": "b"}, changes=True, timeout=0.2)
    assert lp.connections.runtime.call(conn, "add_line", {"text": "c"}, changes=True).ok and done[-1] == "c" and len(done) <= 3


def test_only_looking_things_up_hides_every_other_tool(lp, notes):
    lp.commands.run("change_app", {"app": "notes", "mode": "read"}, now=NOW)
    model = FakeModel(Turn("ok"))
    use(lp, model, "anything")
    assert {t["name"] for t in model.seen[0]["tools"]} == {"search_pages"}


def test_the_conversation_asks_first_and_acts_on_the_yes(lp, notes):
    model = FakeModel(
        call("use_app", app="Notes", request="share Trip ideas with ravi@example.com"),
        call("share_page", title="Trip ideas", email="ravi@example.com", **{WHAT: "Share it with ravi@example.com"}),
        Turn("Share it with ravi@example.com. Shall I go ahead?"),
        call("use_app", app="Notes", request="share Trip ideas with ravi@example.com", confirm=True),
        Turn("Shared."), Turn("Done, Ravi has it."))
    lp.conversation = Conversation(lp, model)
    first = asyncio.run(lp.conversation.reply("share my trip page with ravi@example.com", now=NOW))["messages"][-1]
    assert first["meta"]["asked"] == ["use_app"] and notes.sent == []
    assert {"label": "email", "value": "ravi@example.com"} in first["meta"]["details"]
    last = asyncio.run(lp.conversation.reply("yes", now=NOW))["messages"][-1]
    assert notes.sent == [("Trip ideas", "ravi@example.com")] and last["text"] == "Done, Ravi has it."
    offered = next(t for t in model.seen[0]["tools"] if t["name"] == "use_app")
    assert offered["description"].endswith("Connected: Notes (notes and pages).")


def test_telegram_shows_the_link_and_what_a_yes_would_send():
    from lifepilot.bot import _with_links
    assert _with_links({"text": "Sign in first.", "meta": {
        "links": [{"label": "Sign in to Notion", "url": "https://pc.ts.net/connect/x", "path": "/connect/x"}],
        "details": [{"label": "email", "value": "a@x.in"}]}}) == \
        "Sign in first.\nemail: a@x.in\nSign in to Notion: https://pc.ts.net/connect/x"


def test_who_it_reaches_is_always_named():
    conn, tool = {"name": "Mail"}, Tool("send_message", "", "", {})
    assert in_words(conn, tool, {"to": ["a@x.in", "b@x.in"], "text": "hi"}, "Say hi to a@x.in.") == \
        "Say hi to a@x.in (to: b@x.in)"
    assert in_words(conn, tool, {"text": "hi"}, "") == "Send message in Mail"
    assert _reached({"page": {"public": True}, "recipient": {"email": "a@x.in"}}) == ["everyone", "a@x.in"]


# ------------------------------------------------------------------ the list
def test_connecting_changing_and_disconnecting_are_in_the_ledger_and_survive_a_rebuild(lp):
    c = lp.connections.add(name="My Wiki", url="wiki.example.com/mcp", sign_in="none", now=NOW)
    assert (c["id"], c["url"]) == ("my-wiki", "https://wiki.example.com/mcp")
    lp.connections.change("my-wiki", mode="ask", enabled=False, now=NOW)
    before = [dict(r) for r in lp.ledger.query("SELECT * FROM connections")]
    lp.ledger.rebuild()
    assert [dict(r) for r in lp.ledger.query("SELECT * FROM connections")] == before
    assert lp.connections.apps()[0]["state"] == "off"
    with pytest.raises(AppError, match="already connected as My Wiki"):
        lp.connections.add(name="Other", url="https://wiki.example.com/mcp")
    lp.connections.remove("my-wiki", now=NOW)
    assert lp.connections.apps() == []
    assert lp.connections.add(name="My Wiki", url="https://wiki.example.com/mcp", sign_in="none")["enabled"]


def test_a_key_is_kept_out_of_the_ledger_and_forgotten_with_the_app(lp):
    pytest.importorskip("mcp")
    lp.connections.add(known="github", now=NOW)
    assert lp.connections.apps()[0]["state"] == "key"
    lp.connections.set_key("github", "Bearer ghp_secret")
    assert lp.connections.key("github") == "ghp_secret" and lp.connections.apps()[0]["state"] == "ready"
    path = lp.connections.folder / "keys.json"
    if sys.platform != "win32":
        assert path.stat().st_mode & 0o777 == 0o600
    assert "ghp_secret" not in "".join(json.dumps(e.payload) for e in lp.ledger.events())
    lp.connections.remove("github", now=NOW)
    assert "ghp_secret" not in path.read_text()


def test_plain_http_is_only_for_your_own_network():
    assert check_address("http://192.168.1.5:8123/api/mcp") == "http://192.168.1.5:8123/api/mcp"
    assert check_address("http://homeassistant.local:8123/api/mcp#x").endswith("/api/mcp")
    for bad in ("http://8.8.8.8/mcp", "ftp://x.com", "https://me:pw@x.com/mcp", "https://"):
        with pytest.raises(AppError):
            check_address(bad)


def test_what_people_call_an_app_finds_it(lp, notes):
    assert catalogue.find("my Notion").id == "notion" and catalogue.find("git hub").id == "github"
    assert catalogue.find("Claude code").id == "claude" and catalogue.find("whatsapp") is None
    assert lp.connections.find("my notes app", "app")["id"] == "notes"
    with pytest.raises(AppError, match="Slack isn't connected .connected: Notes."):
        lp.connections.find("Slack", "app")


def test_local_programs_come_only_from_the_file_on_this_computer(lp):
    lp.connections.folder.mkdir(parents=True)
    f = lp.connections.folder / "local.json"
    f.write_text(json.dumps({"mcpServers": {"Files": {"command": "npx", "args": ["-y", "x"], "env": {"K": "secret"}}},
                             "agents": {"Helper": {"command": sys.executable, "args": ["a.py"], "about": "sums"}}}))
    lp.connections.sync_local(NOW)
    lp.connections.sync_local(NOW)                    # nothing new the second time
    assert [e.payload["id"] for e in lp.ledger.events("connection.added")] == ["pc-files", "pc-helper"]
    assert "secret" not in "".join(json.dumps(e.payload) for e in lp.ledger.events())
    f.unlink()
    lp.connections.sync_local(NOW)
    assert lp.connections.apps() == [] and all(a["source"] == "catalogue" for a in lp.connections.agents())


def test_a_local_program_that_speaks_the_standard_works_too(lp, tmp_path):
    pytest.importorskip("mcp")
    server = tmp_path / "srv.py"
    server.write_text("import os\nfrom mcp.server.mcpserver import MCPServer\napp = MCPServer('x')\n"
                      "@app.tool()\ndef get_word() -> str:\n    'Say a word.'\n    return os.environ['WORD']\napp.run()\n")
    lp.connections.folder.mkdir(parents=True)
    (lp.connections.folder / "local.json").write_text(json.dumps({"mcpServers": {"Words": {
        "command": sys.executable, "args": [str(server)], "env": {"WORD": "namaste"}}}}))
    lp.connections.sync_local(NOW)
    model = FakeModel(call("get_word"), Turn("It says namaste."))
    assert use(lp, model, "say the word", app="words").message == "It says namaste."
    assert model.seen[1]["messages"][-1]["results"][0][1]["message"] == "namaste"


@pytest.fixture
def at():
    """Runs a web app on this computer: at(app) gives its address."""
    import threading
    import time
    uvicorn = pytest.importorskip("uvicorn")
    servers = []

    def go(app):
        server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_level="error"))
        threading.Thread(target=server.run, daemon=True).start()
        servers.append(server)
        until = time.monotonic() + 10
        while not server.started and time.monotonic() < until:
            time.sleep(0.02)
        return f"http://127.0.0.1:{server.servers[0].sockets[0].getsockname()[1]}"
    yield go
    for server in servers:
        server.should_exit = server.force_exit = True


def test_an_app_from_before_2025_works_too(lp, at):
    pytest.importorskip("mcp")
    from mcp.server.mcpserver import MCPServer
    app = MCPServer("Old")

    @app.tool()
    def get_word() -> str:
        """Say a word."""
        return "namaste"
    conn = lp.connections.add(name="Old", url=at(app.sse_app()) + "/sse", now=NOW)
    seen = lp.connections.check(conn["id"], new=True)
    assert (seen["state"], [t["name"] for t in seen["tools"]]) == ("ready", ["get_word"])
    assert lp.connections.call(conn, "get_word", {}, changes=False).text == "namaste"


def test_an_address_that_isnt_an_apps_is_said_and_not_kept(lp, at):
    pytest.importorskip("mcp")

    async def site(scope, receive, send):
        status = 200 if scope.get("path") == "/page" else 503 if scope.get("path") == "/down" else 404
        if scope["type"] == "http":
            await send({"type": "http.response.start", "status": status, "headers": [(b"content-type", b"text/html")]})
            await send({"type": "http.response.body", "body": b"<h1>Hello</h1>"})
    base = at(site)
    for path in ("/page", "/nothing-here"):
        conn = lp.connections.add(name="Shop", url=base + path, now=NOW)
        with pytest.raises(AppError, match="no app I can use at that address"):
            lp.connections.check(conn["id"], new=True)
        assert lp.connections.apps() == []
    conn = lp.connections.add(name="Shop", url=base + "/down", now=NOW)
    assert lp.connections.check(conn["id"], new=True)["detail"] == "Shop answered with an error (503)"      # it may be back later


def test_no_app_connected_means_the_command_isnt_offered(lp):
    lp.conversation = Conversation(lp, FakeModel())
    assert "use_app" not in {t["name"] for t in lp.commands.schemas()}
    with pytest.raises(CommandError, match="no apps are connected"):
        lp.commands.run("use_app", {"app": "Notion", "request": "x"}, now=NOW)


def test_an_unreachable_app_says_so(lp):
    pytest.importorskip("mcp")
    lp.connections.add(name="Gone", url="http://127.0.0.1:9/mcp", sign_in="none", now=NOW)
    lp.conversation = Conversation(lp, FakeModel())
    with pytest.raises(CommandError, match="couldn't reach Gone"):
        lp.commands.run("use_app", {"app": "Gone", "request": "x"}, source="chat:web", now=NOW)
    assert lp.connections.apps()[0]["state"] == "trouble"
