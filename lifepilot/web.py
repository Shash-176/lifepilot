"""Reading web pages for the assistant: plain text, public addresses only.

`fetch_text(url)` downloads a page and returns its readable text. It goes out through the gate (gate.py), which refuses
anything that isn't a public address (your router, this computer, other Tailscale devices), so a page or an email
can't steer the assistant into poking at your own network. Some sites only answer a browser, and some pages are empty
until their scripts have run: `TurnedAway` and `thin` say so, and then the laptop's browser reads the page (browser.py).
"""
from __future__ import annotations

import re
import time
from html import unescape
from typing import Callable
from urllib.parse import urlsplit

from . import gate as gates
from .gate import WebError

MAX_BYTES = 2_000_000
MAX_CHARS = 12_000
WHOLE_PAGE_S = 40
THIN_CHARS = 200
WANTS_A_BROWSER = (403, 406, 503)

_TAG = re.compile(r"<!--|<[!?][a-z][^<>]*>|<(/?)([a-z][a-z0-9]*)\b[^<>]*>", re.I)
_LEFT_OUT = frozenset("head title script style noscript template svg select nav footer header".split())
_NEW_LINE = frozenset("br p div li h1 h2 h3 h4 h5 h6 tr table section article".split())


class TurnedAway(WebError):
    """The site didn't answer a program that asks like this. It may answer a browser."""


def check_public(url: str, look_up: Callable[[str, int], list[str]] = gates.look_up) -> str:
    """The URL if it's a public http(s) address, else WebError."""
    try:
        u = urlsplit(url.strip())
        port = u.port
    except ValueError as exc:
        raise WebError("that isn't a web address") from exc
    if u.scheme not in ("http", "https") or not u.hostname:
        raise WebError("only http and https web addresses can be read")
    if u.username is not None:
        raise WebError("I don't open addresses with a name or password in them")
    look_up(u.hostname, port or (443 if u.scheme == "https" else 80))
    return url.strip()


def html_to_text(html: str) -> tuple[str, str]:
    """(title, readable text) from HTML, without a parser dependency. Goes through a page once, however odd it is."""
    never_closed: set[str] = set()

    def closes(tag: str, at: int) -> re.Match | None:
        found = None if tag in never_closed else re.compile(rf"</{tag}\b[^<>]*>", re.I).search(html, at)
        if found is None:
            never_closed.add(tag)
        return found
    title = ""
    if (opened := re.search(r"<title\b[^<>]*>", html, re.I)) and (closed := closes("title", opened.end())):
        title = " ".join(unescape(html[opened.end():closed.start()]).split())
    parts, at = [], 0
    while m := _TAG.search(html, at):
        parts.append(html[at:m.start()])
        at, tag = m.end(), (m.group(2) or "").lower()
        if m.group() == "<!--":
            end = html.find("-->", at)
            at = len(html) if end < 0 else end + 3
        elif not tag:                                  # <!doctype html>, <?xml …?>
            continue
        elif tag in _LEFT_OUT and not m.group(1) and (closed := closes(tag, at)):
            at = closed.end()
        parts.append("\n- " if tag == "li" and not m.group(1) else "\n" if tag in _NEW_LINE else " ")
    parts.append(html[at:])
    lines = [" ".join(line.split()) for line in unescape("".join(parts)).splitlines()]
    return title, "\n".join(line for line in lines if line and line != "-")


def readable(html: str, url: str, max_chars: int = MAX_CHARS) -> dict:
    """What a page says. `thin` means that there's next to nothing without its scripts, or nothing at all."""
    title, text = html_to_text(html)
    thin = not text or len(text) < THIN_CHARS and "<script" in html.lower()
    return {"url": url, "title": title, "text": _cut(text, max_chars), "thin": thin}


def _cut(text: str, max_chars: int) -> str:
    return text if len(text) <= max_chars else text[:max_chars] + " …(cut)"


def fetch_text(url: str, *, client=None, max_chars: int = MAX_CHARS) -> dict:
    import httpx
    url = check_public(url)
    http = client or httpx.Client(follow_redirects=False, timeout=15, proxy=gates.gate().url, trust_env=False,
                                  headers={"User-Agent": "Mozilla/5.0 (compatible; LifePilot personal assistant)"})
    until = time.monotonic() + WHOLE_PAGE_S
    try:
        for _ in range(5):                       # follow redirects ourselves, checking each hop
            with http.stream("GET", url) as r:
                if r.is_redirect and r.headers.get("location"):
                    url = check_public(str(r.url.join(r.headers["location"])))
                    continue
                if r.status_code >= 400:
                    if client is None and (why := gates.gate().why(urlsplit(url).hostname or "")):
                        raise WebError(why)
                    raise (TurnedAway if r.status_code in WANTS_A_BROWSER else WebError)(f"the page answered {r.status_code}")
                kind = r.headers.get("content-type", "")
                if "html" not in kind and "text" not in kind:
                    raise WebError(f"that isn't a web page ({kind.split(';')[0] or 'unknown type'})")
                raw = b""
                for some in r.iter_bytes():
                    raw += some
                    if len(raw) >= MAX_BYTES or time.monotonic() > until:
                        break
                break
        else:
            raise WebError("too many redirects")
    except httpx.HTTPError as exc:
        why = gates.gate().why(urlsplit(url).hostname or "")
        raise WebError(why or f"couldn't load the page ({type(exc).__name__})") from exc
    finally:
        if client is None:
            http.close()
    page = raw[:MAX_BYTES].decode(r.encoding or "utf-8", "replace")
    if "html" in kind:
        return readable(page, str(r.url), max_chars)
    return {"url": str(r.url), "title": "", "text": _cut(page, max_chars), "thin": False}
