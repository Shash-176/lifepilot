"""“Is everything working?” LifePilot tries everything it depends on, all at the same time, and says in plain words what
works, what doesn't, and what helps.

A check returns what to say about it when it works. It raises `Wrong` with what's wrong and what helps, or `Off` when there's
nothing to try: it was never set up, or it's turned off, which can be fine.
"""
from __future__ import annotations

import asyncio
import logging
import shutil
import sqlite3
import time
from concurrent.futures import Future, ThreadPoolExecutor, TimeoutError as TookTooLong
from dataclasses import dataclass
from datetime import datetime, timedelta
from functools import partial
from typing import TYPE_CHECKING, Any, Callable, Iterable

from . import backup
from .quiet import when
from .router.when import clock, label
from .uptime import UptimeLog, report

if TYPE_CHECKING:  # pragma: no cover
    from .calls import CallManager
    from .core import LifePilot

log = logging.getLogger(__name__)

WAIT_S = 40              # for all of it together
LITTLE_ROOM = 1 << 30    # bytes. On a full disk nothing can be written down any more
BACK_S = 300             # a phone that lost the line tries again at least this often (Reach.kt)
OFTEN_ASLEEP = 0.9       # awake for less of the time than this is worth a word
MARKS = {"ok": "✓", "wrong": "✗", "off": "–"}
MODELS = {"gemini": "Gemini", "claude": "Claude", "ollama": "The model on this computer"}
ENDED = {"answered": "you picked up", "ended": "you picked up", "declined": "you declined it", "missed": "you didn't pick up"}


class Wrong(Exception):
    """It doesn't work. Says why, and what helps."""


class Off(Exception):
    """There's nothing to try, or it's too early to say. Says why, in words that stand on their own."""


@dataclass(frozen=True)
class Check:
    name: str
    state: str           # ok | wrong | off
    words: str


class Checkup:
    def __init__(self, lp: "LifePilot"):
        self.lp = lp
        self.calls: "CallManager | None" = None      # set by the server, the one that's in touch with your phone

    def __call__(self, now: datetime) -> list[Check]:
        checks: list[tuple[str, Callable[[], str]]] = [
            ("my voice", self._voice), ("the AI model", self._model), ("searching the web", self._search),
            ("the weather", partial(self._weather, now)), ("reminders and calls", partial(self._speaking_up, now))]
        if self.calls:
            checks.append(("your phone", partial(self._phone, self.calls, now)))
        checks.append(("the computer I run on", partial(self._computer, now)))
        if self.lp.google.connected:
            checks.append(("Google Calendar and Gmail", self._google))
        checks += [(a["name"], partial(self._app, a["id"])) for a in self.lp.connections.apps() if a["state"] != "off"]
        until = time.monotonic() + WAIT_S
        pool = ThreadPoolExecutor(len(checks), thread_name_prefix="checkup")
        try:
            return [_outcome(name, going, until) for name, going in [(name, pool.submit(check)) for name, check in checks]]
        finally:
            pool.shutdown(wait=False)

    # ------------------------------------------------------------- one by one
    def _voice(self) -> str:
        from .voice import missing
        if needs := missing(self.lp.s):
            raise Off(f"My voice isn't set up: {needs}.")
        if self.calls and self.calls.talks:
            return "We're talking."
        from .voice.concierge import trouble_words, try_voice
        try:
            model = asyncio.run(try_voice(self.lp.s, self.lp.voice_models))
        except Exception as exc:  # noqa: BLE001 - Google's library raises all kinds, and `trouble_words` knows them
            log.warning("checking the voice: %r", exc)
            raise Wrong(trouble_words(exc)) from exc
        return f"Google's voice service answers ({model})."

    def _model(self) -> str:
        from .chatmodels import ModelError
        model = self.lp.conversation.model
        if model is None:
            raise Off("There's no AI model, so I only understand simple requests. A Gemini key is free: put it in the .env "
                         "file as GOOGLE_API_KEY and restart me.")
        try:
            model.respond("This only tests the connection. Answer with one word.", [{"role": "user", "text": "Are you there?"}], [])
        except ModelError as exc:
            raise Wrong(f"{_sentence(str(exc))} Simple requests still work.") from exc
        return f"{MODELS.get(model.provider, model.provider)} answers ({model.model})."

    def _search(self) -> str:
        from .search import SearchError
        search = self.lp.search
        if not search.ready:
            raise Off(_sentence(search.missing))
        try:
            answered, silent = search.try_out()
        except SearchError as exc:
            raise Wrong(_sentence(str(exc))) from exc
        return f"{_joined(answered)} answered." + (f" No answer from {_joined(silent)}." if silent else "")

    def _weather(self, now: datetime) -> str:
        from .weather import WeatherError
        weather = self.lp.weather
        try:
            if weather.home() is None:
                weather.find("London")
                return "The service answers. Tell me which town you live in, and I'll keep an eye on the weather there."
            return _sentence(weather.report("", now.date(), now)[1])
        except WeatherError as exc:
            raise Wrong(_sentence(str(exc))) from exc

    def _speaking_up(self, now: datetime) -> str:
        s = self.lp.s
        if s.shadow_mode:
            raise Wrong("I'm in practice mode: I remind you of what you asked for, but what I'd bring up myself I only write down. "
                        "SHADOW_MODE=false in the .env file ends that.")
        until = self.lp.quiet.until(now)
        said = f"Quiet until {when(until, now)}, as you asked." if until else \
            f"On. From {clock(s.quiet_start)} to {clock(s.quiet_end)} I only come with what you asked for."
        last = self.lp.ledger.one("SELECT offered, status FROM calls WHERE direction='outgoing' AND offered>? "
                                  "ORDER BY offered DESC LIMIT 1", (now - timedelta(days=2)).isoformat(timespec="seconds"))
        if last and last["status"] in ENDED:
            said += f" My last call was {label(datetime.fromisoformat(last['offered']), now)}, and {ENDED[last['status']]}."
        return said

    def _phone(self, calls: "CallManager", now: datetime) -> str:
        if not any(d["platform"] == "android" for d in calls.devices()):
            raise Off("No phone is connected yet. Open the LifePilot app on it and enter my address.")
        if calls.app_listening():
            return "I'm in touch with it."
        if calls.app_silent_s() < BACK_S:
            raise Off("I'm waiting for your phone to get in touch again. It does within five minutes, or when you open the app.")
        self._own_address()
        since = when(now - timedelta(seconds=calls.app_silent_s()), now)
        raise Wrong(f"I haven't heard from it since {since}. Is it on, with internet and Tailscale? Opening the app gets it back. "
                    "The reminders it already knows still come on time.")

    def _own_address(self) -> None:
        """When the phone is gone, it may be this computer that can't be reached."""
        import httpx

        from .pair import server_address
        address = server_address(self.lp.s)
        try:
            if not address.startswith("http://127.0.0.1"):
                httpx.get(f"{address}/health", timeout=10).raise_for_status()
        except httpx.HTTPError as exc:
            raise Wrong("It can't reach me, because my address doesn't answer. Is Tailscale on, on the computer I run on?") from exc

    def _computer(self, now: datetime) -> str:
        ledger = self.lp.ledger.path
        if ledger is None:
            return "Nothing is kept on its disk."
        free = shutil.disk_usage(ledger.parent).free
        if free < LITTLE_ROOM:
            raise Wrong(f"Its disk is nearly full: {free >> 20} MB left. Make some room, or I can't write anything down.")
        try:
            copied = backup.keep(ledger, now)
        except (OSError, sqlite3.Error) as exc:
            log.exception("couldn't copy the ledger")
            raise Wrong(f"I can't make a copy of your data ({exc}).") from exc
        said = f"{free / (1 << 30):.0f} GB free, and the last copy of your data is from {copied:%A}."
        up = report(UptimeLog(ledger.parent / "uptime.log"), now)
        if up.log_started and up.coverage < OFTEN_ASLEEP:
            said += (f" It was awake for {up.coverage:.0%} of the last week. While it sleeps I can't talk or work, but your phone "
                     "still reminds you.")
        return said

    def _google(self) -> str:
        from .google_api import GoogleError
        try:
            self.lp.google.profile()
        except GoogleError as exc:
            raise Wrong(_sentence(str(exc))) from exc
        return "Signed in."

    def _app(self, conn_id: str) -> str:
        now = self.lp.connections.check(conn_id)
        if now["state"] == "ready":
            return "Connected."
        raise Wrong({"sign_in": "It wants you to sign in again. That's on the Apps page.",
                     "client": "It needs setting up first. That's on the Apps page.",
                     "key": "It still needs its key. That's on the Apps page."}.get(now["state"]) or _sentence(now["detail"]))


def _outcome(name: str, going: "Future[str]", until: float) -> Check:
    try:
        return Check(name, "ok", going.result(max(0.1, until - time.monotonic())))
    except Wrong as exc:
        return Check(name, "wrong", str(exc))
    except Off as exc:
        return Check(name, "off", str(exc))
    except TookTooLong:
        return Check(name, "wrong", "It doesn't answer.")
    except Exception as exc:  # noqa: BLE001 - a check that breaks says something, too
        log.exception("checking %s", name)
        return Check(name, "wrong", f"I couldn't check it ({type(exc).__name__}).")


# ------------------------------------------------------------------ in words
def summary(checks: list[Check]) -> str:
    """All of it in a breath or two: what needs a look, then the rest."""
    wrong, off, ok = ([c for c in checks if c.state == state] for state in ("wrong", "off", "ok"))
    said = []
    if wrong:
        said += [f"{'One thing needs' if len(wrong) == 1 else f'{len(wrong)} things need'} a look.",
                 *(f"{_capital(c.name)}: {c.words}" for c in wrong)]
    if ok:
        said.append(f"{'This' if wrong else 'Everything'} works: {_joined(c.name for c in ok)}.")
    return " ".join([*said, *(c.words for c in off)])


def lines(checks: Iterable[dict[str, Any]], marks: dict[str, str] = MARKS) -> str:
    """One line each, with what needs a look at the top."""
    return "\n".join(f"{marks[c['state']]} {'' if c['state'] == 'off' else _capital(c['name']) + ': '}{c['words']}"
                     for c in sorted(checks, key=lambda c: ("wrong", "ok", "off").index(c["state"])))


def _joined(names: Iterable[str]) -> str:
    """"a", "a and b", "a, b and c"."""
    *first, last = names
    return f"{', '.join(first)} and {last}" if first else last


def _capital(words: str) -> str:
    return words[:1].upper() + words[1:]


def _sentence(words: str) -> str:
    words = _capital(words.strip())
    return words + ("" if words[-1:] in ".!?" else ".")
