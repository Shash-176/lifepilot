"""LifePilot's own browser on the laptop, for web tasks that need clicking and typing.

The assistant gets a few tools: open a page, click a numbered element, type into one (optionally
pressing Enter), and go back. Each answer is a snapshot: the page's title and address, its readable
text, and its links, buttons and fields, numbered, so a model can say "click 7".

It's a separate, empty browser profile, signed in nowhere, so it can't act on your accounts. It only
loads public addresses (never this computer, your router or other Tailscale devices), it won't type
into password, card, OTP or PIN fields, and downloads are off. LifePilot never buys anything; the rules
in policy.py make sure no command can move money.

On Windows it drives Microsoft Edge, which is already installed, so nothing extra is downloaded to
C:. Elsewhere it uses Playwright's Chromium. Install the Python package with the `browser` extra.

Playwright's sync API is tied to the thread that started it, so every browser call runs on one
dedicated thread.
"""
from __future__ import annotations

import concurrent.futures
import logging
import re
import sys
import threading
import time as _time
from typing import TYPE_CHECKING, Any, Callable
from urllib.parse import urlparse

from .web import WebError, check_public

if TYPE_CHECKING:  # pragma: no cover
    from .config import Settings

log = logging.getLogger(__name__)

IDLE_CLOSE_S = 300
TEXT_CHARS = 5000
MAX_ELEMENTS = 60
SENSITIVE = re.compile(r"pass|pwd|card|cvv|cvc|otp|one.?time|pin\b|upi|aadhaar|pan\b|ssn|security.?code", re.I)

SNAPSHOT_JS = """(max) => {
  document.querySelectorAll('[data-lp]').forEach(e => e.removeAttribute('data-lp'));
  const sel = 'a[href], button, input:not([type=hidden]), select, textarea, [role=button], [role=link], [onclick]';
  const out = [];
  for (const el of document.querySelectorAll(sel)) {
    const r = el.getBoundingClientRect(), st = getComputedStyle(el);
    if (!r.width || !r.height || st.visibility === 'hidden' || st.display === 'none') continue;
    const n = out.length + 1;
    el.setAttribute('data-lp', String(n));
    const tag = el.tagName.toLowerCase();
    const label = (el.innerText || el.value || el.getAttribute('aria-label') || el.getAttribute('placeholder')
                   || el.getAttribute('title') || el.getAttribute('name') || '').trim().replace(/\\s+/g, ' ').slice(0, 80);
    out.push({n, tag, type: el.getAttribute('type') || '', label,
              href: tag === 'a' ? el.href : '', name: el.getAttribute('name') || '', id: el.id || '',
              autocomplete: el.getAttribute('autocomplete') || ''});
    if (out.length >= max) break;
  }
  return {title: document.title, url: location.href, text: document.body ? document.body.innerText : '', elements: out};
}"""


class BrowserError(RuntimeError):
    """The browser can't do that. The message is safe to show."""


class Browser:
    def __init__(self, s: "Settings", *, check: Callable[[str], str] = check_public):
        self.channel = s.browser_channel if s.browser_channel != "auto" else ("msedge" if sys.platform == "win32" else "")
        self.check = check
        self._pool = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="lifepilot-browser")
        self._pw = self._browser = self._page = None
        self._last_use = 0.0
        self._allowed: dict[str, bool] = {}
        self._lock = threading.Lock()

    # ------------------------------------------------------------ plumbing
    def _run(self, fn, *args) -> Any:
        with self._lock:
            return self._pool.submit(fn, *args).result(timeout=90)

    def _ensure(self):
        if self._page is not None:
            return self._page
        try:
            from playwright.sync_api import sync_playwright
        except ImportError as exc:
            raise BrowserError("the laptop browser isn't installed: pip install -e \".[browser]\"") from exc
        self._pw = sync_playwright().start()
        try:
            kw = {"headless": True}
            if self.channel:
                kw["channel"] = self.channel
            self._browser = self._pw.chromium.launch(**kw)
        except Exception as exc:  # noqa: BLE001
            self._pw.stop()
            self._pw = None
            raise BrowserError(f"couldn't start the browser ({type(exc).__name__})") from exc
        ctx = self._browser.new_context(accept_downloads=False, locale="en-IN", timezone_id="Asia/Kolkata",
                                        viewport={"width": 1280, "height": 900})
        ctx.route("**/*", self._guard)
        self._page = ctx.new_page()
        self._page.set_default_timeout(20000)
        return self._page

    def _guard(self, route) -> None:
        url = route.request.url
        if url.startswith(("data:", "blob:", "about:")):
            route.continue_()
            return
        host = urlparse(url).hostname or ""
        ok = self._allowed.get(host)
        if ok is None:
            try:
                self.check(url)
                ok = True
            except WebError:
                ok = False
            self._allowed[host] = ok
        route.continue_() if ok else route.abort("blockedbyclient")

    def _snapshot(self) -> dict:
        page = self._page
        snap = page.evaluate(SNAPSHOT_JS, MAX_ELEMENTS)
        text = re.sub(r"\n{3,}", "\n\n", snap["text"] or "").strip()
        snap["text"] = text[:TEXT_CHARS] + (" …(cut)" if len(text) > TEXT_CHARS else "")
        self._last_use = _time.monotonic()
        return snap

    def _el(self, n: int):
        loc = self._page.locator(f'[data-lp="{int(n)}"]')
        if loc.count() == 0:
            raise BrowserError(f"there's no element {n} on this page any more; look at the latest list")
        return loc.first

    # ---------------------------------------------------------------- tools
    def open(self, url: str) -> dict:
        if not re.match(r"^https?://", url):
            url = "https://" + url
        try:
            self.check(url)
        except WebError as exc:
            raise BrowserError(str(exc)) from exc

        def go():
            page = self._ensure()
            page.goto(url, wait_until="domcontentloaded")
            page.wait_for_timeout(800)
            return self._snapshot()
        return self._run(go)

    def click(self, n: int) -> dict:
        def go():
            self._need_page()
            self._el(n).click()
            self._page.wait_for_load_state("domcontentloaded")
            self._page.wait_for_timeout(800)
            return self._snapshot()
        return self._run(go)

    def type(self, n: int, text: str, submit: bool = False) -> dict:
        def go():
            self._need_page()
            el = self._el(n)
            info = el.evaluate("e => [e.type || '', e.name || '', e.id || '', e.getAttribute('autocomplete') || '',"
                               " e.getAttribute('placeholder') || '', e.getAttribute('aria-label') || ''].join(' ')")
            if "password" in info.lower() or SENSITIVE.search(info) or "cc-" in info:
                raise BrowserError("I don't type into password, card, OTP or PIN fields")
            el.fill(text)
            if submit:
                el.press("Enter")
                self._page.wait_for_load_state("domcontentloaded")
            self._page.wait_for_timeout(800)
            return self._snapshot()
        return self._run(go)

    def back(self) -> dict:
        def go():
            self._need_page()
            self._page.go_back(wait_until="domcontentloaded")
            return self._snapshot()
        return self._run(go)

    def _need_page(self):
        if self._page is None:
            raise BrowserError("open a page first")

    def close(self) -> None:
        def go():
            for thing in (self._browser, self._pw):
                try:
                    if thing is self._pw and thing is not None:
                        thing.stop()
                    elif thing is not None:
                        thing.close()
                except Exception:  # noqa: BLE001
                    pass
            self._pw = self._browser = self._page = None
            self._allowed.clear()
        self._run(go)

    def close_if_idle(self) -> bool:
        if self._page is not None and _time.monotonic() - self._last_use > IDLE_CLOSE_S:
            self.close()
            return True
        return False


def words(snap: dict) -> str:
    """A snapshot as text a model can act on."""
    lines = [f"{snap['title']} ({snap['url']})", "", snap["text"], "", "Elements (use the number):"]
    for e in snap["elements"]:
        kind = {"a": "link", "button": "button", "select": "dropdown", "textarea": "text box"}.get(e["tag"], e["tag"])
        if e["tag"] == "input":
            kind = f"{e['type'] or 'text'} field"
        lines.append(f"[{e['n']}] {kind}: {e['label'] or e['name'] or e['href'][:60]}")
    return "\n".join(lines)

