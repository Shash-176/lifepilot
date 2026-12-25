"""LifePilot's own browser on the laptop, for web tasks that need clicking and typing.

The assistant gets a few tools: open a page, click a numbered element, type into one (optionally
pressing Enter), and go back. Each answer is a snapshot: the page's title and address, its readable
text, and its links, buttons and fields, numbered, so a model can say "click 7". Every conversation and every
background job has a page of its own, so they don't click on each other's.

It's a separate, empty browser profile, signed in nowhere, so it can't act on your accounts, and downloads are off. It
goes out through the gate (gate.py), which only leads to public addresses, never to this computer, your router or
other Tailscale devices. What it may do on a page:

* It doesn't type into password, card, OTP or PIN fields.
* It doesn't press what pays, buys or orders. That's yours to press.
* What sends a form, books something or signs up needs your yes first, with everything that's filled in shown to you.

On Windows it drives Microsoft Edge, which is already installed, so nothing extra is downloaded to
C:. Elsewhere it uses Playwright's Chromium. Install the Python package with the `browser` extra.

Playwright's sync API is tied to the thread that started it, so every browser call runs on one
dedicated thread. If a page keeps that thread busy for too long, both are given up and the next call starts afresh.
"""
from __future__ import annotations

import concurrent.futures
import contextlib
import logging
import re
import sys
import threading
import time as _time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Callable
from urllib.parse import urlsplit

from .gate import Gate, WebError, gate as the_gate
from .web import check_public, readable

if TYPE_CHECKING:  # pragma: no cover
    from .config import Settings

log = logging.getLogger(__name__)

IDLE_CLOSE_S = 300
STUCK_S = 75                  # a page that keeps us waiting this long is given up
SCRIPTS_S = 8                 # how long an empty page's scripts may take to fill it
TEXT_CHARS = 5000
MAX_ELEMENTS = 60
MAX_TABS = 4
SENSITIVE = re.compile(r"pass|pwd|card|cvv|cvc|otp|one.?time|pin\b|upi|aadhaar|pan\b|ssn|security.?code", re.I)

# The words on a button that decide who presses it. Links to another page are free: they only show it.
_BUYS = re.compile(r"""^(pay\b|make\s+(a\s+)?payment|buy\b|purchase\b|donate\b|order(\s+now)?$|check\s?out(\s+now)?$|
    (place|submit)\s+(your\s+|the\s+|my\s+)?order|proceed\s+to\s+(pay|check\s?out)|start\s+(my\s+|your\s+)?(free\s+)?trial|
    (complete|confirm)\s+(and\s+|&\s*)?(your\s+|the\s+)?(pay|payment|order|purchase))""", re.I | re.X)
_SENDS = re.compile(r"""^(send|submit|post|publish|comment|reply|sign\s?up|register|enrol+|join|subscribe|unsubscribe|vote|rsvp|
    create\s+(an?\s+|my\s+)?account|apply\s+now|book(\s+now)?$|reserve|confirm|report|delete|request|notify\s+me|
    get\s+(a\s+)?(quote|call\s?back|demo))\b""", re.I | re.X)
_PERSONAL = re.compile(r"mail|phone|mobile|name|message|comment|address", re.I)

SNAPSHOT_JS = """(max) => {
  document.querySelectorAll('[data-lp]').forEach(e => e.removeAttribute('data-lp'));
  const sel = 'a[href], button, input:not([type=hidden]), select, textarea, [role=button], [role=link], [onclick]';
  const short = (s, n = 80) => (s || '').trim().replace(/\\s+/g, ' ').slice(0, n);
  const out = [];
  for (const el of document.querySelectorAll(sel)) {
    const r = el.getBoundingClientRect(), st = getComputedStyle(el);
    if (!r.width || !r.height || st.visibility === 'hidden' || st.display === 'none') continue;
    const n = out.length + 1, tag = el.tagName.toLowerCase(), type = (el.getAttribute('type') || '').toLowerCase();
    el.setAttribute('data-lp', String(n));
    const field = tag === 'select' || tag === 'textarea' || (tag === 'input' && !['submit', 'button', 'image', 'reset'].includes(type));
    const named = short(el.getAttribute('aria-label')) || short(el.labels && el.labels[0] && el.labels[0].innerText)
                  || short(el.getAttribute('placeholder')) || short(el.getAttribute('title')) || short(el.getAttribute('name'));
    const secret = type === 'password';
    out.push({n, tag, type, label: field ? named : short(el.innerText) || short(el.value) || named,
              value: !field || secret ? '' : ['checkbox', 'radio'].includes(type) ? (el.checked ? 'ticked' : '')
                     : short(tag === 'select' && el.selectedOptions[0] ? el.selectedOptions[0].text : el.value),
              options: tag === 'select' ? [...el.options].slice(0, 15).map(o => short(o.text, 40)) : [],
              href: tag === 'a' ? el.href : ''});
    if (out.length >= max) break;
  }
  return {title: document.title, url: location.href, text: document.body ? document.body.innerText : '', elements: out,
          links: [...new Set([...document.querySelectorAll('a[href]')].slice(0, 400).map(a => a.href))]};
}"""

# What pressing something would do: the words on it, where it leads, and the form it sends, with what's filled in.
ABOUT_JS = """(el, enter) => {
  const short = (s, n = 80) => (s || '').trim().replace(/\\s+/g, ' ').slice(0, n);
  const says = (e) => short(e.innerText) || short(e.value) || short(e.getAttribute('aria-label')) || short(e.getAttribute('title'));
  const tag = el.tagName.toLowerCase(), type = (el.type || '').toLowerCase(), form = el.form || el.closest('form');
  const sender = form && [...form.querySelectorAll('button, input[type=submit], input[type=image]')]
    .find(b => !['button', 'reset'].includes((b.type || '').toLowerCase()));
  const fields = [...(form ? form.elements : document.querySelectorAll('input, textarea, select'))]
    .filter(f => ['INPUT', 'TEXTAREA', 'SELECT'].includes(f.tagName)
      && !['hidden', 'submit', 'button', 'image', 'reset'].includes((f.type || '').toLowerCase()));
  const name = (f) => short(f.getAttribute('aria-label')) || short(f.labels && f.labels[0] && f.labels[0].innerText)
    || short(f.getAttribute('placeholder')) || short(f.name) || 'Field';
  const seeks = (f) => /search|query|\\bq\\b|keyword/i.test(
    [f.name, f.id, f.type, f.getAttribute('role'), f.getAttribute('placeholder'), f.getAttribute('aria-label')].join(' '));
  return {
    label: enter ? (sender ? says(sender) : '') : says(el),
    href: tag === 'a' && /^https?:/.test(el.href) && !(el.getAttribute('href') || '').startsWith('#') ? el.href : '',
    sends: Boolean(form && (enter || (['submit', 'image'].includes(type) && tag !== 'a'))),
    search: form ? form.getAttribute('role') === 'search' || fields.some(seeks) : fields.length > 0 && fields.every(seeks),
    fields: fields.map(f => ({label: name(f), value: f.type === 'password' ? '••••' : ['checkbox', 'radio'].includes(f.type)
      ? (f.checked ? 'ticked' : '') : short(f.tagName === 'SELECT' && f.selectedOptions[0] ? f.selectedOptions[0].text : f.value, 300)}))
      .filter(f => f.value),
    info: [el.type, el.name, el.id, el.getAttribute('autocomplete'), el.getAttribute('placeholder'), el.getAttribute('aria-label'),
           el.labels && el.labels[0] && el.labels[0].innerText].join(' '),
  };
}"""


class BrowserError(RuntimeError):
    """The browser can't do that. The message is safe to show."""


class NeedsYes(Exception):
    """Something on the page that reaches other people. `details` is what would be sent."""

    def __init__(self, question: str, details: list[dict[str, str]]):
        super().__init__(question)
        self.question, self.details = question, details


@dataclass
class Tab:
    """The page one conversation has open."""
    page: Any
    used: float
    before: list[Any] = field(default_factory=list)      # pages a link left behind when it opened a new one
    following: bool = False                              # we clicked something, so a new page is meant for us
    asked: tuple[str, str] | None = None                 # what a yes was asked for: the page, and the words on the button


class Browser:
    def __init__(self, s: "Settings", *, gate: Gate | None = None):
        self.channel = s.browser_channel if s.browser_channel != "auto" else ("msedge" if sys.platform == "win32" else "")
        self.gate = gate or the_gate()
        self._lock = threading.Lock()
        self._fresh()

    def _fresh(self) -> None:
        self._pool = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="lifepilot-browser")
        self._pw = self._browser = self._ctx = None
        self._tabs: dict[str, Tab] = {}
        self._used = _time.monotonic()

    # ------------------------------------------------------------ plumbing
    def _run(self, fn: Callable[[], Any]) -> Any:
        with self._lock:
            try:
                return self._pool.submit(fn).result(timeout=STUCK_S)
            except concurrent.futures.TimeoutError:
                self._give_up()
                raise BrowserError("that page kept the browser busy for too long, so I closed it") from None

    def _give_up(self) -> None:
        """The browser's thread is stuck inside a page. Ending the browser's program sets it free."""
        pw, pool = self._pw, self._pool
        self._fresh()
        with contextlib.suppress(Exception):       # Playwright has no public way to do this from another thread
            pw._impl_obj._connection._transport._proc.kill()
        pool.shutdown(wait=False, cancel_futures=True)

    def _start(self):
        self._used = _time.monotonic()
        if self._browser is not None and self._browser.is_connected():
            return self._ctx
        self._stop()
        try:
            from playwright.sync_api import sync_playwright
        except ImportError as exc:
            raise BrowserError("the laptop browser isn't installed: pip install -e \".[browser]\"") from exc
        self._pw = sync_playwright().start()
        try:
            self._browser = self._pw.chromium.launch(
                headless=True, proxy={"server": self.gate.url, "bypass": "<-loopback>"},
                args=["--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
                      "--webrtc-ip-handling-policy=disable_non_proxied_udp"],
                **({"channel": self.channel} if self.channel else {}))
        except Exception as exc:  # noqa: BLE001
            self._stop()
            raise BrowserError(f"couldn't start the browser ({type(exc).__name__})") from exc
        self._ctx = self._browser.new_context(accept_downloads=False, locale="en-IN", timezone_id="Asia/Kolkata",
                                              viewport={"width": 1280, "height": 900}, service_workers="block")
        self._ctx.set_default_timeout(20000)
        return self._ctx

    def _stop(self) -> None:
        for thing, end in ((self._browser, "close"), (self._pw, "stop")):
            with contextlib.suppress(Exception):
                if thing is not None:
                    getattr(thing, end)()
        self._pw = self._browser = self._ctx = None
        self._tabs.clear()

    def _tab(self, who: str, *, new: bool = False) -> Tab:
        """The page this conversation has open. `new` opens one if there's none."""
        t = self._tabs.get(who)
        if t is not None and (t.page.is_closed() or not self._browser.is_connected()):
            del self._tabs[who]
            t = None
            if not new:
                raise BrowserError("that page crashed. Open it again")
        if t is None:
            if not new:
                raise BrowserError("open a page first")
            ctx = self._start()
            while len(self._tabs) >= MAX_TABS:
                oldest = min(self._tabs, key=lambda k: self._tabs[k].used)
                self._shut(self._tabs.pop(oldest))
            t = self._tabs[who] = Tab(ctx.new_page(), _time.monotonic())
            self._watch(t, t.page)
        return t

    def _watch(self, t: Tab, page) -> None:
        def opened(another) -> None:
            if not t.following:                    # a pop-up nobody asked for
                another.close()
                return
            t.following = False
            t.before.append(t.page)
            t.page = another
            self._watch(t, another)
        page.on("popup", opened)
        page.on("crash", lambda: page.close())

    @staticmethod
    def _shut(t: Tab) -> None:
        for page in [t.page, *t.before]:
            with contextlib.suppress(Exception):
                page.close()

    def _snapshot(self, t: Tab) -> dict:
        with contextlib.suppress(Exception):       # slow pages: show what's there
            t.page.wait_for_load_state("domcontentloaded", timeout=15000)
        snap = t.page.evaluate(SNAPSHOT_JS, MAX_ELEMENTS)
        text = re.sub(r"\n{3,}", "\n\n", snap["text"] or "").strip()
        snap["text"] = text[:TEXT_CHARS] + (" …(cut)" if len(text) > TEXT_CHARS else "")
        t.used = self._used = _time.monotonic()
        return snap

    def _el(self, t: Tab, n: int):
        loc = t.page.locator(f'[data-lp="{int(n)}"]')
        if loc.count() == 0:
            raise BrowserError(f"there's no element {n} on this page any more; look at the latest list")
        return loc.first

    def _closed(self, url: str, exc: Exception) -> BrowserError:
        """A page that didn't open, in words."""
        why = self.gate.why(urlsplit(url).hostname or "")
        return BrowserError(why or f"the page didn't open ({type(exc).__name__})")

    def _public(self, url: str) -> str:
        if not re.match(r"^https?://", url, re.I):
            url = "https://" + url
        try:
            return check_public(url, self.gate.look_up)
        except WebError as exc:
            raise BrowserError(str(exc)) from exc

    # ---------------------------------------------------------------- tools
    def read(self, url: str) -> dict:
        """What one page says (web.readable), for sites that only answer a browser and pages that are empty without their
        scripts. The page is closed again, and what conversations have open stays as it is."""
        url = self._public(url)

        def go():
            page = self._start().new_page()
            page.on("popup", lambda another: another.close())
            try:
                answer = page.goto(url, wait_until="domcontentloaded")
                if answer is not None and answer.status >= 400:
                    raise BrowserError(self.gate.why(urlsplit(url).hostname or "") or f"the page answered {answer.status}")
                return self._settled(page)
            except BrowserError:
                raise
            except Exception as exc:  # noqa: BLE001 - whatever Playwright raises
                raise self._closed(url, exc) from exc
            finally:
                with contextlib.suppress(Exception):
                    page.close()
        return self._run(go)

    @staticmethod
    def _settled(page) -> dict:
        """What a page says once its scripts have had their say."""
        got, same, until = None, 0, _time.monotonic() + SCRIPTS_S
        while got is None or got["thin"] and same < 4 and _time.monotonic() < until:
            page.wait_for_timeout(400 if got else 800)
            try:
                now = readable(page.content(), page.url)
            except Exception:  # noqa: BLE001 - it's on its way to another page
                if _time.monotonic() > until:
                    raise
                page.wait_for_load_state("domcontentloaded", timeout=15000)
                continue
            same = same + 1 if got and got["text"] and got["text"] == now["text"] else 0
            got = now
        return got

    def open(self, url: str, who: str = "") -> dict:
        """Open an address. `who` is the conversation it's for."""
        url = self._public(url)

        def go():
            t = self._tab(who, new=True)
            t.asked, t.following = None, False
            try:
                t.page.goto(url, wait_until="domcontentloaded")
            except Exception as exc:  # noqa: BLE001 - whatever Playwright raises
                raise self._closed(url, exc) from exc
            t.page.wait_for_timeout(800)
            return self._snapshot(t)
        return self._run(go)

    def click(self, n: int, who: str = "", *, yes: bool = False) -> dict:
        """Press something. `yes` means they agreed to what this last asked about."""
        def go():
            t = self._tab(who)
            el = self._el(t, n)
            self._may_press(t, el.evaluate(ABOUT_JS, False), yes)
            t.following = True
            try:
                el.click()
                t.page.wait_for_timeout(800)
            finally:
                t.following = False
            return self._snapshot(t)
        return self._run(go)

    def type(self, n: int, text: str, submit: bool = False, who: str = "", *, yes: bool = False) -> dict:
        def go():
            t = self._tab(who)
            el = self._el(t, n)
            info = el.evaluate(ABOUT_JS, True)["info"]
            if "password" in info.lower() or SENSITIVE.search(info) or "cc-" in info:
                raise BrowserError("I don't type into password, card, OTP or PIN fields")
            if el.evaluate("e => e.tagName") == "SELECT":
                el.select_option(label=text, timeout=5000)
            else:
                el.fill(text)
            if submit:
                self._may_press(t, el.evaluate(ABOUT_JS, True), yes)
                t.following = True
                try:
                    el.press("Enter")
                    t.page.wait_for_timeout(800)
                finally:
                    t.following = False
            else:
                t.page.wait_for_timeout(300)
            return self._snapshot(t)
        return self._run(go)

    def back(self, who: str = "") -> dict:
        def go():
            t = self._tab(who)
            if t.page.go_back(wait_until="domcontentloaded") is None and t.before:
                t.page.close()                     # it had opened a page of its own
                t.page = t.before.pop()
            return self._snapshot(t)
        return self._run(go)

    def where(self, who: str = "") -> str:
        """The address of the page a conversation has open, or nothing."""
        t = self._tabs.get(who)
        return "" if t is None else self._run(lambda: "" if t.page.is_closed() else t.page.url)

    def _may_press(self, t: Tab, about: dict, yes: bool) -> None:
        """Whether LifePilot presses this itself. Buying is yours to do, and sending needs your yes."""
        label, page = about["label"], t.page.url
        site = (urlsplit(page).hostname or "this page").removeprefix("www.")
        if about["href"]:
            return
        if _BUYS.search(label):
            raise BrowserError(f"I don't pay, buy or order anything, so “{label}” is theirs to press. The page is {page}")
        if about["search"]:
            sends = _SENDS.search(label) and not re.match("submit|get", label, re.I)
        else:
            sends = _SENDS.search(label) or about["sends"] and any(_PERSONAL.search(f["label"]) for f in about["fields"])
        if not sends:
            return
        asked, t.asked = t.asked, (page, label)
        if yes and asked == t.asked:
            t.asked = None
            return
        raise NeedsYes(f"Press “{label or 'Enter'}” on {site}?", about["fields"][:12])

    def close(self) -> None:
        self._run(self._stop)

    def close_if_idle(self) -> bool:
        if self._browser is not None and _time.monotonic() - self._used > IDLE_CLOSE_S:
            self.close()
            return True
        return False


def words(snap: dict) -> str:
    """A snapshot as text a model can act on."""
    lines = [f"{snap['title']} ({snap['url']})", "", snap["text"], "", "Elements (use the number):"]
    for e in snap["elements"]:
        kind = {"a": "link", "button": "button", "select": "dropdown", "textarea": "text box"}.get(e["tag"], e["tag"])
        if e["tag"] == "input":
            kind = {"submit": "button", "button": "button", "image": "button", "checkbox": "tick box",
                    "radio": "choice"}.get(e["type"], f"{e['type'] or 'text'} field")
        said = e["label"] or e["href"][:60]
        if e["value"]:
            said += f" = {e['value']}"
        if e["options"]:
            said += f" (options: {', '.join(e['options'])})"
        lines.append(f"[{e['n']}] {kind}: {said}")
    return "\n".join(lines)
