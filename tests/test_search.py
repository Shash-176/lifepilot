"""Searching the web through the services that need no key: made-up ones here, in the shapes the real ones answer in."""
import asyncio
import json
import time
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

pytest.importorskip("mcp")

from mcp.server.mcpserver import MCPServer                              # noqa: E402
from mcp.server.mcpserver.exceptions import ToolError                   # noqa: E402

from lifepilot import search                                            # noqa: E402
from lifepilot.chat import Conversation                                 # noqa: E402
from lifepilot.chatmodels import ModelError, ToolCall, Turn             # noqa: E402
from lifepilot.commands import CommandError                             # noqa: E402
from lifepilot.config import Settings                                   # noqa: E402
from lifepilot.core import LifePilot                                    # noqa: E402
from lifepilot.ledger import Ledger                                     # noqa: E402
from lifepilot.search import SERVICES, SearchError, glance, pages_in    # noqa: E402

NOW = datetime(2026, 12, 25, 9, 0, tzinfo=ZoneInfo("Asia/Kolkata"))
PARALLEL = json.dumps({"search_id": "s1", "results": [
    {"url": "https://www.tajmahal.gov.in/visit", "title": "Visiting hours", "publish_date": "2026-11-02",
     "excerpts": ["Open from sunrise to sunset.", "Closed on Fridays."]},
    {"url": "https://en.wikipedia.org/wiki/Taj_Mahal", "title": "Taj Mahal", "publish_date": None, "excerpts": ["A mausoleum in Agra."]}]})
EXA = """Title: Visiting hours
URL: https://www.tajmahal.gov.in/visit
Published: 2026-11-02T00:00:00.000Z
Author: N/A
Highlights:
Open from sunrise to sunset.
Closed on Fridays.

---

Title: Taj Mahal
URL: https://en.wikipedia.org/wiki/Taj_Mahal
Published: N/A
Author: N/A
Highlights:
A mausoleum in Agra."""
YOU = """WEB RESULTS:

Title: Visiting hours
URL: https://www.tajmahal.gov.in/visit
Description: Timings and tickets
Snippets:
- Open from sunrise to sunset.
- Closed on Fridays.

---

Title: Taj Mahal
URL: https://en.wikipedia.org/wiki/Taj_Mahal
Description: A mausoleum in Agra."""


class Model:
    """Plays back scripted turns and remembers what it was shown."""
    provider, model = "fake", "fake-1"

    def __init__(self, *turns):
        self.turns, self.seen = list(turns), []

    def respond(self, system, messages, tools):
        self.seen.append([dict(m) for m in messages])
        return self.turns.pop(0)


class Services:
    """Stand-ins for the three services. `says[name]` is what each answers: text, an exception, or a function."""

    def __init__(self, lp):
        self.says = {"Parallel": PARALLEL, "Exa": EXA, "You.com": YOU}
        self.asked: list[tuple[str, dict]] = []
        for name in self.says:
            lp.connections.in_process[f"search:{name}"] = getattr(self, "_" + name.lower().replace(".", ""))()

    def _answer(self, name, **args):
        self.asked.append((name, args))
        says = self.says[name]
        if isinstance(says, Exception):
            raise says
        return says() if callable(says) else says

    def _parallel(self):
        app = MCPServer("Parallel")

        @app.tool()
        def web_search(objective: str, search_queries: list[str]) -> str:
            return self._answer("Parallel", objective=objective, search_queries=search_queries)

        @app.tool()
        def web_fetch(urls: list[str]) -> str:
            raise AssertionError("not this one")
        return app

    def _exa(self):
        app = MCPServer("Exa")

        @app.tool()
        def web_search_exa(query: str, numResults: int = 10) -> str:                # noqa: N803 - its name for it
            return self._answer("Exa", query=query, numResults=numResults)
        return app

    def _youcom(self):
        app = MCPServer("You")

        @app.tool(name="you-search")
        def you_search(query: str) -> str:
            return self._answer("You.com", query=query)
        return app


@pytest.fixture
def lp(tmp_path):
    lp = LifePilot(Settings(db_path=tmp_path / "lp.db", use_activitywatch=False, chat="off"), Ledger(tmp_path / "lp.db"))
    yield lp
    lp.close()


@pytest.fixture
def web(lp):
    return Services(lp)


# ------------------------------------------------------------------ asking the services
def test_the_first_service_that_answers_is_enough_and_gets_only_the_words(lp, web):
    found = lp.search("  taj mahal\n opening hours ")
    assert web.asked == [("Parallel", {"objective": "taj mahal opening hours", "search_queries": ["taj mahal opening hours"]})]
    assert found["text"].startswith("1. Visiting hours (2026-11-02)\nhttps://www.tajmahal.gov.in/visit\nOpen from sunrise to sunset. … "
                                    "Closed on Fridays.\n\n2. Taj Mahal\n")
    assert found["sources"] == [{"title": "Visiting hours", "url": "https://www.tajmahal.gov.in/visit"},
                                {"title": "Taj Mahal", "url": "https://en.wikipedia.org/wiki/Taj_Mahal"}]


def test_when_one_has_had_enough_the_next_is_asked_and_the_first_is_left_alone_for_a_while(lp, web, monkeypatch):
    web.says["Parallel"] = ToolError("Rate limit exceeded. Add an API key at https://platform.example for more.")
    assert "Closed on Fridays." in lp.search("taj mahal")["text"]
    assert [name for name, _ in web.asked] == ["Parallel", "Exa"]
    lp.search("agra weather")
    assert [name for name, _ in web.asked] == ["Parallel", "Exa", "Exa"]
    web.says |= {"Parallel": PARALLEL, "Exa": ToolError("limit")}
    clock = time.monotonic() + search.REST_S + 1
    monkeypatch.setattr(search.time, "monotonic", lambda: clock)
    lp.search("agra hotels")                                                # the rest is over, so it's asked first again
    assert [name for name, _ in web.asked][3:] == ["Parallel"]


def test_an_answer_that_says_nothing_useful_counts_as_no_answer(lp, web):
    web.says |= {"Parallel": "You have used up your free searches. See https://platform.example/pricing.",
                 "Exa": '{"error": "unauthorized"}'}
    assert lp.search("taj mahal")["sources"][0]["url"] == "https://www.tajmahal.gov.in/visit"
    assert [name for name, _ in web.asked] == ["Parallel", "Exa", "You.com"]


def test_nothing_found_is_an_answer_too(lp, web):
    web.says |= {"Parallel": '{"search_id": "s2", "results": []}', "Exa": "No search results found. Please try a different query.",
                 "You.com": "No results found."}
    assert lp.search("qwxzv plumbus")["text"] == "Nothing was found. Other words may help."
    web.says |= {"Exa": EXA}
    assert len(lp.search("taj mahal")["sources"]) == 2                      # one that finds nothing doesn't stop the others


def test_one_that_hangs_is_given_up_on(lp, web, monkeypatch):
    monkeypatch.setattr(search, "SERVICE_S", 0.5)

    def hang():
        time.sleep(1.5)
        return PARALLEL
    web.says["Parallel"] = hang
    before = time.monotonic()
    assert lp.search("taj mahal")["sources"]
    assert time.monotonic() - before < 1.4 and [name for name, _ in web.asked] == ["Parallel", "Exa"]


def test_the_checkup_tries_each_of_them(lp, web):
    web.says["You.com"] = ToolError("limit")
    assert lp.search.try_out() == (["Parallel", "Exa"], ["You.com"])
    assert sorted(name for name, _ in web.asked) == ["Exa", "Parallel", "You.com"]


def test_with_nobody_answering_it_says_so(lp, web):
    web.says |= dict.fromkeys(web.says, ToolError("down"))
    with pytest.raises(SearchError, match="none of the search services answers"):
        lp.search.try_out()
    with pytest.raises(SearchError, match="can't search the web right now"):
        lp.search("taj mahal")
    with pytest.raises(CommandError, match="none of the search services answers"):
        lp.commands.run("web_search", {"query": "taj mahal"}, now=NOW)


def test_a_service_that_renames_its_search_still_works(lp, web):
    app = MCPServer("Parallel")

    @app.tool()
    def search_v2(query: str) -> str:
        web.asked.append(("v2", {"query": query}))
        return PARALLEL
    lp.connections.in_process["search:Parallel"] = app
    assert lp.search("taj mahal")["sources"] and web.asked == [("v2", {"query": "taj mahal"})]


# ------------------------------------------------------------------ in the conversation
def test_the_chat_answers_with_what_it_found_and_where(lp, web):
    model = Model(Turn("", [ToolCall("web_search", {"query": "taj mahal friday"})]), Turn("It's closed on Fridays."))
    lp.conversation = Conversation(lp, model)
    me = asyncio.run(lp.conversation.reply("is the taj mahal open on friday?", now=NOW))["messages"][-1]
    assert me["text"] == "It's closed on Fridays."
    assert me["meta"]["links"][0] == {"label": "Visiting hours", "url": "https://www.tajmahal.gov.in/visit", "source": True}
    assert "Closed on Fridays." in model.seen[1][-1]["results"][0][1]["message"]
    assert me["meta"]["others"]                                             # other people's words are in it now (trust.py)


def test_it_works_whichever_model_answers_and_without_one(lp, web):
    lp.conversation = Conversation(lp, Model())
    assert "web_search" in [t["name"] for t in lp.commands.schemas()]
    lp.conversation = Conversation(lp, None)
    me = asyncio.run(lp.conversation.reply("google taj mahal opening hours", now=NOW))["messages"][-1]
    assert web.asked[0][1]["objective"] == "taj mahal opening hours"
    assert me["text"] == ("1. Visiting hours (2026-11-02)\nOpen from sunrise to sunset. … Closed on Fridays.\n\n"
                          "2. Taj Mahal\nA mausoleum in Agra.")
    assert [x["label"] for x in me["meta"]["links"]] == ["Visiting hours", "Taj Mahal"]


def test_when_the_model_gives_out_after_the_search_you_still_see_what_was_found(lp, web):
    class GivesOut(Model):
        def respond(self, system, messages, tools):
            if self.seen:
                raise ModelError("Gemini's free limit is used up for the moment", "limit")
            return super().respond(system, messages, tools)
    lp.conversation = Conversation(lp, GivesOut(Turn("", [ToolCall("web_search", {"query": "taj mahal"})])))
    me = asyncio.run(lp.conversation.reply("when is the taj mahal closed?", now=NOW))["messages"][-1]
    assert "Closed on Fridays." in me["text"] and "https://" not in me["text"] and me["meta"]["links"]


def test_it_can_be_turned_off_or_left_to_google(lp, web):
    lp.s.search = "off"
    assert "web_search" not in [t["name"] for t in lp.commands.schemas()]
    with pytest.raises(CommandError, match="turned off"):
        lp.commands.run("web_search", {"query": "gym"}, now=NOW)
    lp.s.search = "google"
    lp.conversation = Conversation(lp, Model())
    with pytest.raises(CommandError, match="needs Gemini"):
        lp.commands.run("web_search", {"query": "gym"}, now=NOW)
    assert not web.asked


# ------------------------------------------------------------------ reading the answers
@pytest.mark.parametrize("answer", [PARALLEL, EXA, YOU, "Search results:\n" + PARALLEL + "\n", """\
1. [Visiting hours](https://www.tajmahal.gov.in/visit) - 2026
   Open from sunrise to sunset. Closed on Fridays.
2. [Taj Mahal](https://en.wikipedia.org/wiki/Taj_Mahal)
   A mausoleum in Agra."""], ids=["json", "exa", "you", "json with words around it", "markdown"])
def test_every_shape_of_answer_is_read(answer):
    pages = pages_in(answer)
    assert [(p.title, p.url) for p in pages] == [("Visiting hours", "https://www.tajmahal.gov.in/visit"),
                                                 ("Taj Mahal", "https://en.wikipedia.org/wiki/Taj_Mahal")]
    assert "Closed on Fridays." in pages[0].text and "Agra" in pages[1].text


def test_what_isnt_a_web_page_is_left_out_and_long_ones_are_cut():
    pages = pages_in(json.dumps([{"url": "javascript:alert(1)", "title": "x"}, {"url": "https://a.example", "text": "word " * 1000},
                                 {"url": "https://a.example", "title": "again"}, {"url": "https://", "title": "no site"}]))
    assert [(p.title, p.url) for p in pages] == [("a.example", "https://a.example")]
    assert len(pages[0].text) <= search.PASSAGE_CHARS + 2 and pages[0].text.endswith("word …")
    assert pages_in("Nothing here.") == [] and pages_in("[not json") == []


def test_googles_answer_at_a_glance():
    assert glance("Closed on Fridays.\nSources:\n- Taj: https://x.example") == "Closed on Fridays."


def test_the_services_are_reached_over_https_and_without_a_key():
    for s in SERVICES:
        assert s.url.startswith("https://") and "key" not in s.url
