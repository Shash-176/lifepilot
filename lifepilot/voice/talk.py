"""One live conversation by voice: what's been said, what may run, and what the screen shows.

Knows nothing about any voice library, so all of it can be tested without one. `concierge.py` tells it what was heard
and said and asks it to run the tools the model picks. It keeps three promises:

* **A yes is yours.** A step that needs one runs only when LifePilot asked for it out loud in this talk and you
  answered after that. What runs is what the question described, even if the model words it differently afterwards.
* **It never freezes.** Commands run outside the event loop that carries the sound, and one that takes a while has the
  talk carry on around it.
* **The screen keeps up.** Everything goes to the page or app you're talking through as small messages:

      state     listening | thinking | speaking | working, and in `what` what it's busy with; connecting while the
                line to the voice model is being picked up again
      caption   who (you | me), that turn's words so far, and whether it's finished
      card      something to look at: done, confirm (with a yes and no), links, text
      do        something for the phone to do, with an id to answer with (phone.py)
      bye       the talk is over, and why

  and it takes `text` (typed instead of said), `answer` (a tap on a confirm card) and `did` (the phone's answer) back.
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import re
import secrets
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Callable, Iterable, Iterator

from ..commands import about, to_read
from ..phone import Phone, did as phone_did
from ..trust import of_thread
from .brief import ANYTHING_ELSE, RECENT, run_tool

if TYPE_CHECKING:  # pragma: no cover
    from ..commands import Spec
    from ..core import LifePilot

log = logging.getLogger(__name__)

REPEAT_WINDOW_S = 5.0     # the voice model sometimes sends the same tool call twice, under a second apart
HEAR_WAIT_S = 2.5         # what you said arrives as text a moment after the model acts on it
LATE_S = 2.5              # words of yours arriving this soon after an answer began were said before it
THINK_S = 10.0            # no answer after this long: the screen goes back to listening
HERE_S = 3.0              # nothing at all from your microphone for this long: your end of the line is gone
UNSEEN_S = 20.0           # a break can go unnoticed for about this long, and what you said meanwhile is lost
RESULT_CHARS = 5000       # the most of one answer the voice model gets
CARD_CHARS = 1500
SO_FAR = 60               # turns of the talk that a voice model gets which wasn't there

# Commands answer in a sentence; these say what the wait is about, for the ones that take a moment.
WORKING = {
    "web_search": "Searching the web", "read_webpage": "Reading the page", "calendar_agenda": "Checking your calendar",
    "find_free_time": "Checking your calendar", "add_event": "Adding it to your calendar",
    "delete_event": "Changing your calendar", "check_inbox": "Checking your mail", "read_email": "Reading the mail",
    "draft_email": "Writing the draft", "connect_app": "Finding the app", "list_apps": "Checking your apps",
    "checkup": "Checking everything",
    ANYTHING_ELSE: "Working on it",
}
# What a list is called on the screen.
TITLES = {"list_tasks": "Open tasks", "plan_today": "Today's plan", "morning_brief": "Today", "weekly_review": "Your week",
          "calendar_agenda": "Calendar", "check_inbox": "Inbox", "read_email": "Mail", "list_routines": "Routines",
          "list_jobs": "Jobs", "search_history": "From before", "list_apps": "Apps", "checkup": "What works", ANYTHING_ELSE: "Here it is",
          "read_notifications": "Notifications"}
_NO = frozenset("""no nope nah not don't dont stop wait cancel never nahi nahin nahii nai mat ruko ruk rehne rahne
    chhodo chodo नहीं नही मत रुको रुक रहने छोड़ो छोड़""".split())
_NO_PHRASES = ("hold on", "hang on", "leave it", "forget it")
_YES = frozenset("""yes yeah yep yup yea sure ok okay haan haa han ji theek thik absolutely definitely correct right
    हाँ हां जी ठीक""".split())
_YES_PHRASES = ("go ahead", "do it", "send it", "go for it", "why not", "please do", "kar do", "bhej do", "कर दो", "भेज दो")


def says_no(text: str) -> bool:
    """Whether an answer is a clear no: a no with no yes after it."""
    words = [w for w in re.split(r"[\s,.;:!?।…\"“”()\-–—]+", text.lower().replace("’", "'")) if w]

    def last(singles: frozenset[str], phrases: tuple[str, ...], *, skip_negated: bool) -> int:
        at = -1
        for i, w in enumerate(words):
            found = w in singles or any(words[i:i + len(p.split())] == p.split() for p in phrases)
            if found and not (skip_negated and set(words[max(0, i - 2):i]) & {"don't", "dont", "not", "mat", "मत"}):
                at = i
        return at
    no = last(_NO, _NO_PHRASES, skip_negated=False)
    return no >= 0 and last(_YES, _YES_PHRASES, skip_negated=True) < no and "why not" not in " ".join(words)


@dataclass
class Turn:
    who: str                       # you | me | did (something changed)
    text: str
    began: float
    last: float                    # when its latest words arrived
    over: float | None = None      # when it ended


@dataclass
class Break:
    """The line to the voice model is down."""
    at: float
    owes: bool                     # you were waiting for an answer, or it was in the middle of one
    missed: bool                   # you said something that never became text


@dataclass
class Ask:
    """A question waiting for your yes, and exactly what a yes runs."""
    id: str
    name: str
    args: dict[str, Any]
    at: float
    strict: bool                   # reaches other people or can't be undone: your words have to have arrived
    tapped: bool | None = None     # answered on the screen


class Talk:
    def __init__(self, lp: "LifePilot", call_id: str, *, can: Iterable[str] = (),
                 send: Callable[[dict[str, Any]], None] = lambda message: None,
                 inject: Callable[[str, bool], None] = lambda text, answer: None,
                 clock: Callable[[], float] = time.monotonic):
        """`send` puts a message on the screen and `inject` puts words in front of the voice model, to answer or just
        to know. Both have to be safe to call from any thread."""
        self.lp, self.call_id, self.source = lp, call_id, f"call:{call_id}"
        self._send, self._inject, self._clock, self._last = send, inject, clock, float("-inf")
        self.phone = Phone(can, send)
        self.trust = of_thread(lp, limit=RECENT)   # what it has heard from you, and read from others
        self.turns: list[Turn] = []
        self.tools: list[str] = []                 # the tools the voice model picked, in order
        self.listening = False                     # the voice model can hear you
        self.lines = 0                             # how often the line to it broke
        self.hang_up: Callable[[], None] = lambda: None        # ends the talk from outside (concierge.py)
        self.opening = ""                          # what has LifePilot speak first, when it's to
        self._break: Break | None = None
        self._kept: list[tuple[str, bool]] = []    # what's meant for the model while it can't hear
        self._untold: list[str] = []               # news it was given and has said nothing after
        self._here: float | None = None            # when your microphone last sent anything, silence included
        self._words: list[tuple[float, str]] = []  # what you said, with when it arrived
        self._sound = float("-inf")                # when a voice was last heard on the microphone
        self._speaking = self._waiting = False
        self._busy: dict[object, str] = {}
        self._moved = self._now()
        self._shown: tuple[str, str] | None = None
        self._asks: dict[str, Ask] = {}
        self._recent: dict[str, tuple[float, asyncio.Future]] = {}
        self._order = asyncio.Lock()
        self._over = False
        self.leaving = False                       # it's saying goodbye
        self.why = ""                              # how it ended: done | quiet | trouble | moved | hung up
        self._errand: list[dict[str, Any]] = []    # the thread of anything_else, so a follow-up makes sense
        self._errand_asks: list[dict[str, Any]] = []        # the steps its last errand asked a yes for

    def _now(self) -> float:
        """The time, and never the same twice. What came after what decides whether a yes was one, and Windows' clock
        only moves every 16 ms."""
        self._last = max(self._clock(), self._last + 1e-6)
        return self._last

    # ------------------------------------------------------------- what's said
    def ready(self) -> None:
        """The voice model is connected and listening, for the first time or again."""
        self.listening, self._shown, self._moved = True, None, self._now()
        if self._break is not None:
            gone, self._break = self._break, None
            spoke_since = self._sound > gone.at                     # then what you said is the thing to answer
            self._waiting = gone.owes or gone.missed or spoke_since
            self._inject(self._where_we_were(gone), (gone.owes or gone.missed) and not spoke_since)
            for news in self._untold:                               # it may never have got there
                self._inject(news, True)
        elif self.opening:
            self._waiting = True
            self._inject(self.opening, True)
        kept, self._kept = self._kept, []
        for text, answer in kept:
            self._inject(text, answer)
        self._show()

    def lost(self, *, mid_answer: bool = False) -> None:
        """The line to the voice model broke. Until it's back (`ready`), what's meant for the model is kept."""
        if self._over or self.leaving or self._break is not None or not self.listening:
            return
        now, last = self._now(), self.turns[-1] if self.turns else None
        yours = last is not None and last.who == "you" and now - last.last < THINK_S
        text = max([at for at, _ in self._words[-1:]] + [t.began for t in self.turns[-1:]], default=float("-inf"))
        unsaid = bool(self.opening) and all(t.who != "me" for t in self.turns)
        self._break = Break(now, owes=mid_answer or yours or unsaid or self._waiting or bool(self._busy),
                            missed=self._sound > text and now - self._sound < UNSEEN_S)
        self.listening = False
        self.lines += 1
        self._send({"type": "state", "state": "connecting", "what": "Getting the line back"})

    def waits(self, what: str) -> None:
        """Why the voice model can't hear yet, for the screen."""
        if not self.listening and not self.leaving and self._shown != ("connecting", what):
            self._shown = ("connecting", what)
            self._send({"type": "state", "state": "connecting", "what": what})

    def _where_we_were(self, gone: Break) -> str:
        """What the model needs to go on after a break. It may have missed the last things that were said and done."""
        if self.opening and not self.turns:
            return self.opening
        who = {"you": "Them", "me": "You", "did": "Done"}
        last = "\n".join(f"{who[t.who]}: {t.text.strip()[:500]}" for t in self.turns[-6:] if t.text.strip())
        now = ("Say in two or three words that you lost them for a moment, and pick it up where it stopped." if gone.owes else
               "They said something that got lost. Say you lost them for a moment and ask them to say it again."
               if gone.missed else "Nothing is open, so just go on listening.")
        return f"(From LifePilot itself: the line broke for a moment and is back. {now} The end of this talk so far:\n{last})"

    def so_far(self) -> list[dict[str, str]]:
        """The talk as messages, for a voice model that wasn't there."""
        said = [(t.who, t.text.strip()) for t in self.turns if t.text.strip()]
        return [{"role": "assistant" if who == "me" else "user", "content": f"(Done: {text})" if who == "did" else text}
                for who, text in said[-SO_FAR:]]

    def _to_model(self, text: str, answer: bool) -> None:
        if self.listening:
            self._inject(text, answer)
        else:
            self._kept.append((text, answer))

    def here(self) -> None:
        """Your microphone sent something, if only silence."""
        self._here = self._now()

    def silent_line(self) -> bool:
        """Your phone or browser has stopped sending, without saying goodbye."""
        return self._here is not None and self._now() - self._here > HERE_S

    def heard(self, text: str, *, typed: bool = False) -> None:
        """Some of what you said, as text. Speech can arrive a little after the answer to it has begun."""
        text = text.strip()
        if not text:
            return
        now = self._moved = self._now()
        self.trust.heard(text)
        self._words.append((now, text))
        i = len(self.turns)                        # past an answer, or a change, that only just began
        while not typed and i and self._came_first(self.turns[i - 1], now):
            i -= 1
        late = i < len(self.turns)
        before = self.turns[i - 1] if i else None
        if before and before.who == "you" and (before.over is None or late and now - before.last < LATE_S):
            turn = before
            turn.text, turn.last = f"{turn.text} {text}", now
        else:
            turn = Turn("you", text, now, now, over=now if late else None)
            self.turns.insert(i, turn)
        if not late:
            self._waiting = not self._speaking
        self._caption(turn)
        self._show()

    def _came_first(self, turn: Turn, now: float) -> bool:
        """Whether words that arrive now were said before this turn, going by when a voice was last heard."""
        return turn.who != "you" and now - turn.began < LATE_S and (
            turn.who == "did" or turn.over is None or self._sound < turn.began)

    def sound(self) -> None:
        """Someone is speaking into the microphone, whether or not it becomes text."""
        if not self._speaking:                     # or it could be LifePilot's own voice coming back
            self._sound = self._moved = self._now()

    def saying(self, text: str) -> None:
        """The next words of LifePilot's answer."""
        if not text:
            return
        now = self._moved = self._now()
        last = self.turns[-1] if self.turns else None
        if last and last.who == "me" and last.over is None:
            # after a pause, for a tool say, the next sentence comes without a space
            gap = " " if last.text[-1:] in tuple(".!?।…") and text[0].isalpha() and not text[0].islower() else ""
            last.text, last.last = last.text + gap + text, now
        else:
            if last and last.over is None:
                last.over = now
                self._caption(last)
            last = Turn("me", text.lstrip(), now, now)
            self.turns.append(last)
            self._untold.clear()
            self._waiting = not self._speaking     # its voice is a moment behind its words
        self._caption(last)
        self._show()

    def said(self) -> None:
        """LifePilot has no more words in this turn. Its voice may still be playing."""
        last = next((t for t in reversed(self.turns) if t.who == "me"), None)
        if last and last.over is None:
            last.over = self._now()
            self._caption(last)

    def cut_off(self) -> None:
        """You started talking over it."""
        self.said()
        self._waiting = False
        self._show()

    def speaking(self, on: bool) -> None:
        """LifePilot's voice started or stopped playing."""
        self._speaking, self._waiting = on, False
        self._moved = self._now()
        self._show()

    def quiet_for(self) -> float:
        """Seconds since anyone said anything. Zero while it's speaking or working on something."""
        now = self._now()
        if self._busy or self._speaking or self._break is not None:
            self._moved = now
        quiet = now - self._moved
        if self._waiting and quiet > THINK_S:
            self._waiting = False
            self._show()
        return quiet

    def spoke(self) -> bool:
        return any(t.who == "you" for t in self.turns)

    def transcript(self) -> list[dict[str, str]]:
        role = {"you": "user", "me": "assistant", "did": "did"}
        return [{"role": role[t.who], "text": t.text.strip()} for t in self.turns if t.text.strip()]

    def tell(self, text: str) -> bool:
        """Work news into the talk. False when nobody would hear it there."""
        if self.leaving or not self.listening or self.silent_line():
            return False
        self.trust.told()
        self._untold.append(f"(News for them that just came in. Tell them in a sentence, when it fits: {text[:1500]})")
        self._to_model(self._untold[-1], True)
        return True

    def bye(self, why: str, text: str = "") -> None:
        """This is the end, and why: done | quiet | trouble | moved (you went on somewhere else). The line closes once a
        last word has been spoken."""
        if not self.leaving:
            self.leaving, self.why = True, why
            self._send({"type": "bye", "why": why, "text": text})

    def close(self) -> None:
        self._over = self.leaving = True
        self.phone.gone()

    # ------------------------------------------------------------- the screen
    def from_screen(self, message: Any) -> None:
        """A message from the page or app you're talking through. Anything unexpected is ignored."""
        if not isinstance(message, dict):
            return
        kind = message.get("type")
        if kind == "text" and isinstance(message.get("text"), str) and message["text"].strip():
            self._typed(message["text"].strip()[:2000])
        elif kind == "answer" and message.get("id") in self._asks:
            ask = self._asks[message["id"]]
            ask.tapped = message.get("yes") is True
            self._typed("Yes, go ahead." if ask.tapped else "No, leave it.")
        elif kind == "did" and isinstance(message.get("id"), str):
            data = message.get("data")
            self.phone.did(message["id"], ok=message.get("ok") is True, message=str(message.get("message") or ""),
                           data=data if isinstance(data, dict) else None)

    def _typed(self, text: str) -> None:
        self.heard(text, typed=True)
        self._to_model(text, True)

    def _caption(self, turn: Turn) -> None:
        self._send({"type": "caption", "who": turn.who, "text": turn.text.strip(), "done": turn.over is not None})

    def _show(self) -> None:
        if not self.listening or self._over:
            return
        state = ("speaking" if self._speaking else "working" if any(self._busy.values()) else
                 "thinking" if self._waiting or self._busy else "listening")
        what = next((w for w in reversed(list(self._busy.values())) if w), "")
        if (state, what) != self._shown:
            self._shown = (state, what)
            self._send({"type": "state", "state": state, "what": what})

    def card(self, kind: str, text: str = "", **more: Any) -> None:
        self._send({"type": "card", "kind": kind, "text": text[:CARD_CHARS], **{k: v for k, v in more.items() if v}})

    @contextlib.contextmanager
    def _working(self, what: str) -> Iterator[None]:
        key = object()
        self._busy[key] = what
        self._show()
        try:
            yield
        finally:
            del self._busy[key]
            self._moved = self._now()
            self._show()

    # ------------------------------------------------------------- tools
    async def use(self, name: str, args: dict[str, Any] | None) -> dict[str, Any]:
        """Run a tool the voice model picked, and return what it gets to hear. The same call again within a few seconds is
        the model repeating itself, and gets the same answer, unless you've answered something in between."""
        args = {k: v for k, v in dict(args or {}).items() if v is not None}
        key = json.dumps([name, args], sort_keys=True, default=str)
        at, running = self._recent.get(key, (float("-inf"), None))
        if running is not None and (not running.done() or self._now() - at < REPEAT_WINDOW_S and not self._answered_since(at)):
            log.info("%s: ignored a repeated %s", self.source, name)
        else:
            self.tools.append(name)
            running = asyncio.ensure_future(self._use(name, args))
            running.add_done_callback(lambda done: self._recent.update({key: (self._now(), done)}))
            self._recent[key] = (self._now(), running)
        return await asyncio.shield(running)

    async def _use(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        spec = self.lp.commands.specs.get(name)
        ask = self._asked(name, args) if args.pop("confirm", False) else None
        if ask is not None:
            why_not = await self._why_not(ask)
            if why_not:
                return {"ok": False, "message": why_not}
            args = dict(ask.args)
        words, asked = await self._saying_so(spec, args) if spec is not None and ask is None else self._last_words()
        with self._working(self._what(name, args)):
            if name == ANYTHING_ELSE:
                result = await self._anything_else(args, yes=ask is not None)
            else:
                run = lambda: run_tool(self.lp, name, args | ({"confirm": True} if ask else {}),  # noqa: E731
                                       call_id=self.call_id, utterance=words, asked=asked, trust=self.trust)
                if spec is not None and (spec.slow or spec.needs):
                    result = await asyncio.to_thread(run)
                else:
                    async with self._order:              # quick ones, in the order they were asked for
                        result = await asyncio.to_thread(run)
        ask = ask or (self._asked(name, args) if result["ok"] else None)       # a yes the model didn't mention
        if ask is not None:
            self._answered(ask)
        return self._shown_result(name, args, result)

    def finished_anyway(self, name: str, args: dict[str, Any], work: asyncio.Future, *, answer: bool = False) -> None:
        """The model never heard how a tool went, because you cut in, the line broke or you hung up while it ran. Let it
        know or, once the talk is over, you."""
        if work.cancelled() or work.exception() is not None:
            return
        result, spec = work.result(), self.lp.commands.specs.get(name)
        if not self._over:
            self._to_model(f"({name} finished after all: {result['message'][:1000]})", answer)
        elif (name == ANYTHING_ELSE or spec and (spec.slow or spec.needs not in (None, "phone"))) and name != "connect_app" \
                and not (result.get("data") or {}).get("working"):       # that one sends word itself
            asyncio.get_running_loop().run_in_executor(None, self._write, name, args, result)

    def _write(self, name: str, args: dict[str, Any], result: dict[str, Any]) -> None:
        """“Message me when you have it. Bye.” What came of it, as a message."""
        from ..chatmodels import ModelError
        came, text = to_read(name, result["message"], result.get("data") or {}), ""
        if result.get("needs_confirmation"):
            text = f"You hung up before I could ask: {came} Tell me again if you still want that."
        elif (conv := self.lp.conversation).model is not None:
            said = "\n".join(f"{'Them' if t.who == 'you' else 'You'}: {t.text.strip()[:300]}" for t in self.turns[-6:]
                             if t.who != "did")
            with contextlib.suppress(ModelError):
                text = conv.model.respond(conv.system(self.lp.now()), [{"role": "user", "text":
                    "(From LifePilot itself: they hung up while you were still busy with something for them. Now it's done. "
                    f"Write them what came of it, in one to three sentences, without a greeting.\nThe end of that talk:\n{said}\n"
                    f"What you did: {name} {json.dumps(args, ensure_ascii=False, default=str)[:1000]}\n"
                    f"What came back: {result['message']})"}], []).text.strip()
        self.lp.jobs.tell(text or came[:CARD_CHARS], "what you asked for in our talk")

    def _what(self, name: str, args: dict[str, Any]) -> str:
        """What the screen says while it runs. Empty for the quick ones, which only look like thinking."""
        if name in ("use_app", "ask_agent"):
            given = str(args.get("app") or args.get("agent") or "")
            conn = self.lp.connections.find(given, "app" if name == "use_app" else "agent")
            called = conn["name"] if conn else given
            return f"Working in {called}" if name == "use_app" else f"Asking {called}"
        return WORKING.get(name, "")

    def _last_words(self) -> tuple[str | None, str]:
        """What they said last, or nothing while the text of it is still to come, and what LifePilot had said right before."""
        turns = [t for t in self.turns if t.who != "did"]
        for i in reversed(range(len(turns))):
            turn = turns[i]
            if turn.who == "you":
                return turn.text, turns[i - 1].text if i and turns[i - 1].who == "me" else ""
            if turn.over is not None and self._sound > turn.over:
                return None, turn.text
        return None, ""

    async def _saying_so(self, spec: "Spec", args: dict[str, Any]) -> tuple[str | None, str]:
        """The last words of both. When theirs may be the yes to this step already ("I finished the essay"), they get a
        moment to arrive: the model hears them before there's any text."""
        policy, until = self.lp.commands.policy, self._now() + HEAR_WAIT_S
        while True:
            words, asked = self._last_words()
            if self._now() >= until or not policy.may_say_so(spec, args, asked) or \
                    policy.said_so(spec, args, words) or policy.agreed(spec, args, words, asked):
                return words, asked
            await asyncio.sleep(0.1)

    def _answered_since(self, at: float) -> bool:
        """Whether LifePilot has said something after this, and you've spoken after that."""
        said = next((t.over for t in reversed(self.turns) if t.who == "me" and t.began > at and t.over is not None), None)
        return said is not None and self._sound > said

    async def _anything_else(self, args: dict[str, Any], *, yes: bool) -> dict[str, Any]:
        """A request the voice model has no tool for goes to the chat's model, which has them all."""
        from ..chatmodels import ModelError
        conv = self.lp.conversation
        if conv.model is None:
            return {"ok": False, "message": "That needs the chat model, which isn't set up."}
        yes = yes and bool(self._errand_asks)
        request = "Yes, go ahead." if yes else str(args.get("request") or "")
        try:
            answer, meta, self._errand = await conv.errand(
                request, thread=self._errand, source=self.source, utterance=self._last_words()[0] or request,
                trust=self.trust, yes_to=self._errand_asks if yes else [])
        except ModelError as exc:
            return {"ok": False, "message": f"{exc}, so I couldn't do that."}
        self._errand_asks = meta.get("waiting", [])
        for link in meta.get("links", []):
            self.card("links", links=[link])
        did = [t["message"] for t in meta.get("tools", []) if t["ok"] and not t.get("asked")
               and self.lp.commands.specs[t["name"]].writes]
        for text in did:
            self._did(text)
        return {"ok": True, "message": answer} | (
            {"needs_confirmation": True, "data": {"details": meta.get("details", [])}} if self._errand_asks else {})

    # ------------------------------------------------------------- asking first
    def _asked(self, name: str, args: dict[str, Any]) -> Ask | None:
        """The open question this yes belongs to: the same command about the same thing."""
        mine = [a for a in self._asks.values() if a.name == name and about(a.args) == about(args)]
        return next((a for a in mine if a.args == args), mine[-1] if mine else None)

    def _ask(self, name: str, args: dict[str, Any], question: str, details: list[dict[str, str]]) -> None:
        spec = self.lp.commands.specs.get(name)
        for old in [a for a in self._asks.values() if a.name == name and a.args == args]:
            self._answered(old)
        ask = Ask(secrets.token_urlsafe(6), name, dict(args), self._now(),
                  strict=spec is None or spec.destructive or spec.own_yes)
        self._asks[ask.id] = ask
        self.card("confirm", question, id=ask.id, details=details)

    def _answered(self, ask: Ask) -> None:
        if self._asks.pop(ask.id, None) is not None:
            self.card("answered", id=ask.id)

    async def _why_not(self, ask: Ask) -> str | None:
        """Why a step can't go ahead yet, or None when you've said yes to it."""
        until = self._now() + HEAR_WAIT_S
        while ask.tapped is None:
            question = next((t for t in self.turns if t.who == "me" and t.last > ask.at), None)
            if question is None:
                return "Ask them that question first, then wait for their answer."
            waited = self._now() >= until
            asked = question.over if question.over is not None else question.last if waited else float("inf")
            answer = " ".join(text for at, text in self._words if at > asked)
            if answer and says_no(answer):
                self._answered(ask)
                return f"They said “{answer}”. That isn't a yes, so leave it."
            if answer or (waited and not ask.strict and self._sound > asked):
                return None                        # the second: they did answer, only the text of it is missing
            if waited:
                return "I didn't catch a yes. Ask them once more, or have them tap Yes on the screen."
            await asyncio.sleep(0.1)
        if ask.tapped:
            return None
        self._answered(ask)
        return "They tapped No, so leave it."

    # ------------------------------------------------------------- results
    def _did(self, text: str, *, card: bool = True) -> None:
        """Something changed: a line in the transcript and, unless the phone shows it already, on the screen."""
        now = self._now()
        line = text.strip().split("\n")[0][:300]
        if self.turns and self.turns[-1].over is None:
            self.turns[-1].over = now
            self._caption(self.turns[-1])
        self.turns.append(Turn("did", line, now, now, over=now))
        if card:
            self.card("done", line)

    def _shown_result(self, name: str, args: dict[str, Any], result: dict[str, Any]) -> dict[str, Any]:
        """Put what's worth seeing on the screen, and return the part the voice model needs."""
        spec = self.lp.commands.specs.get(name)
        data = dict(result.get("data") or {})
        details, link = data.pop("details", []), data.pop("link", None)
        html, sources = data.pop("suggestions_html", ""), data.get("sources")
        message = result["message"]
        if result.get("needs_confirmation") and "approval_id" not in data:
            self._ask(name, args, message, details)
        elif link:
            self.card("links", message, links=[link])
        elif sources is not None:
            self.card("links", links=[{"label": s["title"], "url": s["url"]} for s in sources[:5]], html=html)
        elif result["ok"] and spec is not None and spec.needs == "phone" and spec.writes:
            self._did(phone_did(name, args), card=not data.pop("shown", False))
        elif result["ok"] and spec is not None and spec.writes and name not in ("use_app", "ask_agent"):
            self._did(message)
        elif data.get("did"):
            for step in data["did"]:
                self._did(step)
        elif result["ok"] and "\n" in (text := to_read(name, message, data)):
            self.card("text", text, title=TITLES.get(name) or self._what(name, args).removeprefix("Working in ").removeprefix("Asking "))
        if data.get("approvals"):
            self.card("note", "Waiting for your yes in the chat.")
        out = {"ok": result["ok"], "message": message[:RESULT_CHARS]}
        if result.get("needs_confirmation"):
            out["needs_confirmation"] = True
        room = RESULT_CHARS - len(out["message"])
        if data and len(json.dumps(data, default=str)) <= room:
            out["data"] = data
        return out


class Talks:
    """The talks going on right now, so news can be told in one instead of ringing you."""

    def __init__(self) -> None:
        self._on: list[Talk] = []

    @contextlib.contextmanager
    def on(self, talk: Talk) -> Iterator[None]:
        self._on.append(talk)
        try:
            yield
        finally:
            self._on.remove(talk)

    async def make_way(self) -> None:
        """You're starting a new talk, so the ones still open end. That's what happens after your phone lost its line, or
        when you go on at the laptop. They're in the log by the time the new one looks up what was said."""
        for t in list(self._on):
            t.bye("moved")
            t.hang_up()
        for _ in range(40):
            if not self._on:
                break
            await asyncio.sleep(0.05)

    def __iter__(self) -> Iterator[Talk]:
        return iter(self._on)

    def __bool__(self) -> bool:
        return any(not t.leaving for t in self._on)

    def tell(self, text: str) -> bool:
        return any([t.tell(text) for t in self._on])
