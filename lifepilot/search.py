"""Searching the web, for free and without a key.

Google offers its search through Gemini only to keys with billing turned on. A few search services let anyone's AI agent
search without an account, so LifePilot asks those. Each is a small MCP server, the same kind of thing as a connected app
(connections/runtime.py), with one tool: it takes the words to look for and gives back pages, with the passages that fit.
They limit how often one computer may ask, so when one has had enough, or is down, the next one is asked.

They get the words to look for and nothing else. LIFEPILOT_SEARCH=google uses Google Search through Gemini instead, and
LIFEPILOT_SEARCH=off turns searching off.
"""
from __future__ import annotations

import importlib.util
import json
import logging
import re
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Callable, Iterable, Iterator

if TYPE_CHECKING:  # pragma: no cover
    from .core import LifePilot

log = logging.getLogger(__name__)

RESULTS = 6              # pages to look at
PASSAGE_CHARS = 900      # of each page, for the model
GLANCE_CHARS = 300       # and for you, when no model puts it into words
QUERY_CHARS = 300
SERVICE_S = 15           # for one service to answer, connecting included
SEARCH_S = 40            # for all of them together
REST_S = 600             # one that didn't answer is asked last for this long
NOBODY = "I can't search the web right now, none of the search services answers"


class SearchError(RuntimeError):
    """The search didn't work. The message is safe to show."""


@dataclass(frozen=True)
class Service:
    name: str
    url: str
    tool: str
    asks: Callable[[str], dict[str, Any]]


SERVICES = (
    Service("Parallel", "https://mcp.parallel.ai/mcp", "web_search", lambda q: {"objective": q, "search_queries": [q]}),
    Service("Exa", "https://mcp.exa.ai/mcp", "web_search_exa", lambda q: {"query": q, "numResults": RESULTS}),
    Service("You.com", "https://api.you.com/mcp?profile=free", "you-search", lambda q: {"query": q, "count": RESULTS}),
)


@dataclass
class Page:
    title: str
    url: str
    text: str = ""
    date: str = ""


class Search:
    def __init__(self, lp: "LifePilot"):
        self.lp = lp
        self._resting: dict[str, float] = {}

    @property
    def ready(self) -> bool:
        if self.lp.s.search == "google":
            return hasattr(self.lp.conversation.model, "search")
        return self.lp.s.search != "off" and importlib.util.find_spec("mcp") is not None

    @property
    def missing(self) -> str:
        """What keeps it from being ready."""
        if self.lp.s.search == "off":
            return "searching the web is turned off (LIFEPILOT_SEARCH in the .env file)"
        if self.lp.s.search == "google":
            return "Google Search needs Gemini as the chat model (LIFEPILOT_CHAT=gemini in the .env file)"
        return 'searching the web needs one more install on the LifePilot computer: pip install -e ".[apps]"'

    def __call__(self, query: str) -> dict[str, Any]:
        """What the web says: `text` for the model, `sources` for the screen, and what Google wants shown next to it."""
        query = " ".join(query.split())[:QUERY_CHARS]
        if self.lp.s.search == "google":
            return self._google(query)
        now, answered = time.monotonic(), False
        for service in sorted(SERVICES, key=lambda s: max(self._resting.get(s.name, now), now)):
            pages = self._ask(service, query, now + SEARCH_S)
            if pages:
                return {"text": _written(pages), "sources": [{"title": p.title, "url": p.url} for p in pages]}
            answered = answered or pages is not None
        if answered:
            return {"text": "Nothing was found. Other words may help.", "sources": []}
        raise SearchError(NOBODY)

    def try_out(self) -> tuple[list[str], list[str]]:
        """A small search with each of them at the same time: the names of those that answered, and of those that didn't."""
        if self.lp.s.search == "google":
            self._google("Wikipedia")
            return ["Google Search"], []
        with ThreadPoolExecutor(len(SERVICES)) as pool:
            found = list(pool.map(lambda s: self._ask(s, "Wikipedia", time.monotonic() + SERVICE_S), SERVICES))
        answered = [s.name for s, pages in zip(SERVICES, found) if pages]
        if not answered:
            raise SearchError(NOBODY)
        return answered, [s.name for s in SERVICES if s.name not in answered]

    def _ask(self, service: Service, query: str, until: float) -> list[Page] | None:
        """The pages one service finds. None when it doesn't answer, and then it's asked last for a while."""
        from .connections.runtime import AppError
        runtime = self.lp.connections.runtime
        conn = {"id": f"search:{service.name}", "name": service.name, "url": service.url, "program": "", "sign_in": "none"}
        until = min(until, time.monotonic() + SERVICE_S)

        def left() -> float:
            return max(0.1, until - time.monotonic())
        try:
            tools = {t.name: t for t in runtime.tools(conn, within=left())}
            tool = tools.get(service.tool) or next((t for name, t in tools.items() if "search" in name), None)
            if tool is None:
                raise AppError("it has no search any more")
            takes = tool.schema.get("properties", {})
            args = {k: v for k, v in service.asks(query).items() if k in takes} or {"query": query}
            out = runtime.call(conn, tool.name, args, changes=False, within=left(), chars=200_000)
            pages = pages_in(out.text)[:RESULTS] if out.ok else []
            if not out.ok or not pages and not _NOTHING.search(out.text):       # a limit, or an answer nobody expected
                raise AppError(f"it said {out.text[:200]!r}")
        except AppError as exc:
            log.warning("searching with %s: %s", service.name, exc)
            self._resting[service.name] = time.monotonic() + REST_S
            return None
        self._resting.pop(service.name, None)
        return pages

    def _google(self, query: str) -> dict[str, Any]:
        from .chatmodels import ModelError
        try:
            found = self.lp.conversation.model.search(query)  # type: ignore[union-attr]
        except ModelError as exc:
            raise SearchError(str(exc)) from exc
        sources = "\n".join(f"- {s['title']}: {s['url']}" for s in found["sources"])
        return {"text": (found["answer"] or "No answer found.") + (_SOURCES + sources if sources else ""),
                "sources": found["sources"], "suggestions_html": found["suggestions_html"]}


# ------------------------------------------------------------------ what was found, in words
_SOURCES = "\nSources:\n"


def _written(pages: Iterable[Page]) -> str:
    """For the model: each page with its address and the passages that fit."""
    return "\n\n".join("\n".join(filter(None, (f"{i}. {p.title}" + (f" ({p.date})" if p.date else ""), p.url, p.text)))
                       for i, p in enumerate(pages, 1))


def glance(text: str) -> str:
    """The same for you, when no model puts it into words. The addresses are shown next to it."""
    if not text.startswith("1. "):
        return text.split(_SOURCES)[0]
    found = []
    for page in text.split("\n\n")[:3]:
        title, _, *passages = page.split("\n")
        found.append("\n".join(filter(None, (title, _short(" ".join(passages), GLANCE_CHARS)))))
    return "\n\n".join(found)


# ------------------------------------------------------------------ reading what they answer
_NOTHING = re.compile(r"\bno (?:\w+ ){0,2}(?:results?|matches|pages)\b|\bnothing (?:was )?found\b"
                      r"|\"(?:results|web)\"\s*:\s*\[\s*\]", re.I)
_START = r"^(?:#+ |\d+[.)] |[-*] )?(?:\*\*)?"
_TITLE = re.compile(_START + r"title(?:\*\*)?:(?:\*\*)? ?", re.I | re.M)
_LINKED = re.compile(_START + r"\[([^\]\n]+)\]\((https?://[^)\s]+)\)", re.M)
_LABEL = re.compile(r"^(?:[-*] )?(?:\*\*)?(url|link|published(?: date)?|date|page age|author|text|highlights|snippets?|description|"
                    r"content|summary)(?:\*\*)?:(?:\*\*)? ?", re.I)
_JSON = re.compile(r"^[ \t]*(?=[\[{])", re.M)
_PASSAGES = ("excerpts", "highlights", "snippets", "snippet", "text", "content", "summary", "description")
_DATES = ("publish_date", "published_date", "publishedDate", "page_age", "date")


def pages_in(answer: str) -> list[Page]:
    """The pages in an answer, whether it's JSON, "Title: … URL: …" or links in Markdown."""
    pages: dict[str, Page] = {}
    for p in list(_in_json(answer)) or list(_in_text(answer)):
        if re.match(r"https?://[^\s/]", p.url) and p.url not in pages:
            title = _short(p.title, 150) or re.sub(r"^https?://(?:www\.)?([^/]+).*", r"\1", p.url)
            pages[p.url] = Page(title, p.url, _short(p.text, PASSAGE_CHARS), _day(p.date))
    return list(pages.values())


def _in_json(answer: str) -> Iterator[Page]:
    """The pages in every piece of JSON in it."""
    at, reader = 0, json.JSONDecoder()
    while m := _JSON.search(answer, at):
        try:
            value, at = reader.raw_decode(answer, m.end())
        except ValueError:
            at = m.end() + 1
        else:
            yield from _in_value(value)


def _in_value(value: Any) -> Iterator[Page]:
    if isinstance(value, list):
        for item in value:
            yield from _in_value(item)
    elif isinstance(value, dict):
        url = value.get("url") or value.get("link")
        if isinstance(url, str) and any(k in value for k in ("title", *_PASSAGES)):
            yield Page(_first(value, ("title",)), url, _first(value, _PASSAGES), _first(value, _DATES))
        else:
            for inner in value.values():
                yield from _in_value(inner)


def _first(value: dict[str, Any], keys: Iterable[str]) -> str:
    """The first of these that says something, a list of passages as one text."""
    for v in map(value.get, keys):
        text = " … ".join(p.strip() for p in (v if isinstance(v, list) else [v]) if isinstance(p, str) and p.strip())
        if text:
            return text
    return ""


def _in_text(answer: str) -> Iterator[Page]:
    marks = list(_TITLE.finditer(answer)) or list(_LINKED.finditer(answer))
    for m, following in zip(marks, [*marks[1:], None]):
        block = answer[m.end():following.start() if following else None]
        if m.re is _LINKED:
            page = Page(*m.groups())
        else:
            title, _, block = block.partition("\n")
            page = Page(title, "")
        passages = []
        for line in map(str.strip, block.split("\n")):
            label = _LABEL.match(line)
            what, words = (label.group(1).lower(), line[label.end():]) if label else ("", line)
            if what in ("url", "link"):
                page.url = page.url or words.strip("<> ")
            elif what in ("published", "published date", "date", "page age"):
                page.date = words
            elif what != "author" and words.strip("-=* "):
                passages.append(words)
        page.text = " ".join(passages)
        yield page


def _short(text: str, most: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= most else text[:most].rsplit(" ", 1)[0] + " …"


def _day(date: str) -> str:
    m = re.match(r"\d{4}-\d\d-\d\d", date.strip())
    return m.group() if m else ""
