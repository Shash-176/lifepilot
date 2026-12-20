"""Reading web pages for the assistant: plain text, public addresses only.

`fetch_text(url)` downloads a page and returns its readable text. It refuses anything that isn't a
public http(s) address (your router, this computer, other Tailscale devices), so a page or an email
can't steer the assistant into poking at your own network. Pages that need JavaScript come back thin;
the laptop browser (browser.py) handles those.
"""
from __future__ import annotations

import ipaddress
import re
import socket
from html import unescape
from urllib.parse import urlparse

MAX_BYTES = 2_000_000
MAX_CHARS = 12_000
TAILSCALE = ipaddress.ip_network("100.64.0.0/10")


class WebError(ValueError):
    """The page can't be read. The message is safe to show."""


def check_public(url: str) -> str:
    """The URL if it's a public http(s) address, else WebError."""
    u = urlparse(url.strip())
    if u.scheme not in ("http", "https") or not u.hostname:
        raise WebError("only http and https web addresses can be read")
    host = u.hostname
    if host == "localhost" or host.endswith((".local", ".internal", ".ts.net", ".lan", ".home")):
        raise WebError("that's an address on your own network, which I don't read")
    try:
        infos = socket.getaddrinfo(host, u.port or (443 if u.scheme == "https" else 80), proto=socket.IPPROTO_TCP)
    except socket.gaierror as exc:
        raise WebError(f"couldn't find {host}") from exc
    for info in infos:
        ip = ipaddress.ip_address(info[4][0].split("%")[0])
        if (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast
                or ip.is_unspecified or (ip.version == 4 and ip in TAILSCALE)):
            raise WebError("that's an address on your own network, which I don't read")
    return url.strip()


def html_to_text(html: str) -> tuple[str, str]:
    """(title, readable text) from HTML, without a parser dependency."""
    m = re.search(r"(?is)<title[^>]*>(.*?)</title>", html)
    title = " ".join(unescape(m.group(1)).split()) if m else ""
    body = re.sub(r"(?is)<(head|title|script|style|noscript|svg|nav|footer|header|form)\b.*?</\1>", " ", html)
    body = re.sub(r"(?is)<!--.*?-->", " ", body)
    body = re.sub(r"(?i)<(br|/p|/div|/li|/h[1-6]|/tr|/section|/article)\b[^>]*>", "\n", body)
    body = re.sub(r"(?i)<li\b[^>]*>", "\n- ", body)
    body = unescape(re.sub(r"<[^>]+>", " ", body))
    lines = [" ".join(line.split()) for line in body.splitlines()]
    text = "\n".join(line for line in lines if line)
    return title, text


def fetch_text(url: str, *, client=None, max_chars: int = MAX_CHARS) -> dict:
    import httpx
    url = check_public(url)
    http = client or httpx.Client(follow_redirects=False, timeout=15,
                                  headers={"User-Agent": "Mozilla/5.0 (compatible; LifePilot personal assistant)"})
    try:
        for _ in range(5):                       # follow redirects ourselves, checking each hop
            r = http.get(url)
            if r.is_redirect and r.headers.get("location"):
                url = check_public(str(r.url.join(r.headers["location"])))
                continue
            break
        else:
            raise WebError("too many redirects")
    except httpx.HTTPError as exc:
        raise WebError(f"couldn't load the page ({type(exc).__name__})") from exc
    finally:
        if client is None:
            http.close()
    if r.status_code >= 400:
        raise WebError(f"the page answered {r.status_code}")
    kind = r.headers.get("content-type", "")
    if "html" not in kind and "text" not in kind:
        raise WebError(f"that isn't a web page ({kind.split(';')[0] or 'unknown type'})")
    raw = r.content[:MAX_BYTES].decode(r.encoding or "utf-8", "replace")
    title, text = html_to_text(raw) if "html" in kind else ("", raw)
    if len(text) > max_chars:
        text = text[:max_chars] + " …(cut)"
    return {"url": str(r.url), "title": title, "text": text}
