"""The everyday requests, understood by their wording alone.

This is what still works when no language model can answer: none is set up, its free limit is used up, or the internet is
gone. Each rule turns the usual ways to say one thing into the same command the model would have picked, so it's done the
same way and shows up in the ledger the same way.

What no rule fits is left alone on purpose. A question stays unanswered and an order undone, and neither is saved as a
task, because “How much did I spend?” on your list helps nobody. Statements ("essay due Friday", "240 for lunch") go to
the rules router, as they always did.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any, Callable

from .router.rules import TASK_VERBS
from .router.when import WEEKDAYS, clock, parse_due

if TYPE_CHECKING:  # pragma: no cover
    from .core import LifePilot

WORKS = "your list, reminders, quiet time, spending and the weather"


@dataclass(frozen=True)
class Step:
    """A command to run."""
    name: str
    args: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Answer:
    """Something to say, with nothing to run."""
    text: str


@dataclass(frozen=True)
class Unsaid:
    """A question or an order that needs a model."""
    text: str


@dataclass(frozen=True)
class Here:
    """What a rule can look at."""
    lp: "LifePilot"
    now: datetime
    source: str

    def can(self, action: str) -> bool:
        """Whether the phone they're on can do this."""
        return self.lp.phones.can(self.source, action)

    def offers(self, command: str) -> bool:
        commands = self.lp.commands
        return commands.available(commands.specs[command], self.source)

    def when(self, text: str) -> tuple[str | None, str]:
        """The moment in these words, and the words without it."""
        at, _, rest = parse_due(text, self.now, moment=True)
        return (at.isoformat(timespec="seconds") if at else None), rest.strip(" ,.;:-")

    def minutes(self, text: str) -> float | None:
        """How long "half an hour" or "10 minutes" is. None when it's more than that."""
        at, _, rest = parse_due(f"in {text.strip()}", self.now)
        return None if at is None or rest else round((at - self.now.replace(second=0, microsecond=0)).total_seconds() / 60, 1)

    def task(self, words: str) -> list[dict[str, Any]]:
        """The open tasks these words mean, going by how many of them are in the title."""
        return _meant(words, [dict(t) for t in self.lp.focus.open_tasks()], "title")

    def closed(self, words: str) -> list[dict[str, Any]]:
        """The same for tasks that were marked done or dropped in the last week, the latest first."""
        return _meant(words, [dict(t) for t in self.lp.focus.closed_since(self.now - timedelta(days=7))], "title")

    def reminder(self, words: str) -> list[dict[str, Any]]:
        """The same for reminders and calls that come once."""
        return _meant(words, [dict(r) for r in self.lp.routines.all() if r["once"] and r["enabled"]], "text")


Rule = Callable[[re.Match[str], Here], "Step | Answer | Unsaid | None"]
_RULES: list[tuple[re.Pattern[str], Rule]] = []


def _says(*patterns: str) -> Callable[[Rule], Rule]:
    """The ways to say one thing. Each has to fit the whole request."""
    def add(rule: Rule) -> Rule:
        _RULES.extend((re.compile(p, re.I), rule) for p in patterns)
        return rule
    return add


# ------------------------------------------------------------------ taking a message apart
_NAMED = r"(?:(?:hey|ok|okay|hi|hello)[\s,]+)?(?:jarvis|lifepilot|life pilot)\b[\s,.!:]*"
_ASKED = (r"(?:(?:so|and|also|then|well|ok|okay|alright|now)\b[\s,]*)?"
          r"(?:(?:can|could|would|will) you\s+(?:please\s+|kindly\s+)?|(?:please|kindly|pls)\s+|"
          r"i(?:'d| would) like you to\s+|i (?:want|need) you to\s+)?")
_BEFORE = re.compile(f"^(?:{_NAMED})?{_ASKED}", re.I)
_AFTER = re.compile(r"(?:[\s,]+(?:please|pls|for me|thanks|thank you|jarvis|lifepilot))*[\s.!?।]*$", re.I)
_ORDER = (r"(?:please |can you |could you )?(?:add|put|remind|call me|wake me|set (?:a|an|me)|tell me|show me|what|how|don'?t|do not|"
          r"mark|delete|remove|open|play|turn|remember that|i(?:'ve| have)? (?:spent|paid|finished|did)|spent|paid)\b")
_CUT = re.compile(rf"(?<=[.!?])\s+|\n+|\s*;\s*|,?\s+(?:and|then|also)(?:\s+(?:then|also))?\s+(?={_ORDER})", re.I)
_ONE_CALL = re.compile(r"(?:call|ring|phone|wake) me\b.*\band remind me\b", re.I)      # "call me at 5 and remind me to eat"
_QUESTION = re.compile(
    r"^(?:what|when|where|who|whose|whom|which|why|how|is|are|am|was|were|does|did|can|could|will|would|should|shall|"
    r"may|has|(?:do|have) (?:i|you|we|they)|kya|kab|kahan|kaun|kitna|kitne|kitni|kaise|kyun|kyon)\b", re.I)
_TOLD = re.compile(
    r"^(?:(?:don'?t|do not|stop|never)\b.*\bme\b|(?:show|tell|read|give|find|get|send|bring) me\b|look up\b|search\b|"
    r"undo\b|open\b|play\b|turn (?:on|off|up|down)\b|translate\b|explain\b|summari[sz]e\b|connect\b|text \w+ (?:that|saying)\b)", re.I)


def understand(text: str, lp: "LifePilot", now: datetime, *, source: str) -> list["Step | Answer | Unsaid | str"]:
    """What each part of a message asks for. A part that's only told, and not asked, comes back as its text."""
    here = Here(lp, now, source)
    plain = re.sub(r"\b(rs|inr|dr|mr|mrs|ms)\.", r"\1", text, flags=re.I)
    parts = [p.strip() for p in _CUT.split(plain) if p.strip(" ,.!?")]
    if len(parts) == 1 or _ONE_CALL.match(_BEFORE.sub("", plain)):
        parts = [plain]
    out: list[Step | Answer | Unsaid | str] = [_one(p, here) or (Unsaid(p) if _asks(p) else p) for p in parts]
    if all(isinstance(p, str) for p in out):
        return [text]                                        # only told: the router has its own way to split that
    return out


def _asks(part: str) -> bool:
    plain = _BEFORE.sub("", part)
    return part.rstrip().endswith("?") or bool(_QUESTION.match(part) or _QUESTION.match(plain) or _TOLD.match(plain))


def _one(part: str, here: Here) -> Step | Answer | Unsaid | None:
    said = " ".join(part.replace("’", "'").split())
    for words in dict.fromkeys((_AFTER.sub("", said), _AFTER.sub("", _BEFORE.sub("", said, count=1)))):
        for pattern, rule in _RULES:
            m = pattern.fullmatch(words)
            found = rule(m, here) if m else None
            if found is not None:
                return found
    return None


_SMALL = frozenset("the a an my our your this that these those and to of for with on in at from it is task tasks reminder reminders "
                   "call me about today tomorrow".split())


def _stems(text: str) -> set[str]:
    words = {w for w in re.findall(r"[^\W_]+", text.lower()) if w not in _SMALL}
    return {re.sub(r"(?<=\w{3})(?:ing|ed|es|s)$", "", w) for w in words}


def _meant(words: str, rows: list[dict[str, Any]], key: str) -> list[dict[str, Any]]:
    want = _stems(words)
    if not want:
        return rows
    likely = [(len(want & _stems(r[key] or "")) / len(want), r) for r in rows]
    best = max((score for score, _ in likely), default=0.0)
    return [r for score, r in likely if score == best] if best >= 0.6 else []


def _sentence(text: str) -> str:
    text = text.strip(" ,.;:-\"“”'")
    return text[:1].upper() + text[1:]


def _which(rows: list[dict[str, Any]], key: str) -> Answer:
    return Answer("Which one do you mean: " + ", ".join(f"“{r[key]}”" for r in rows[:5]) + "?")


# ------------------------------------------------------------------ being left alone
@_says(r"(?:you can|you may|feel free to) (?:disturb|call|ring|notify|interrupt) me(?: again)?(?: now)?",
       r"(?:stop|end|turn off|switch off|cancel|lift) (?:the |my )?(?:do not disturb|dnd|quiet(?: time| mode)?)",
       r"(?P<back>i(?:'m| am) (?:back|available|free)(?: again)?(?: now)?)")
def _quiet_over(m, here):
    if m.groupdict().get("back") and here.lp.quiet.until(here.now) is None:
        return Answer("Welcome back.")
    return Step("do_not_disturb", {"off": True})


@_says(r"(?:do not|don'?t) (?:disturb|call|ring|interrupt|bother|notify|message)(?: me)?\b(?P<when>.*)",
       r"(?:be|stay|keep|go) (?:quiet|silent)\b(?P<when>.*)",
       r"(?:leave me alone|no (?:more )?(?:calls|interruptions|notifications|reminders)|"
       r"hold (?:my|all|the) (?:calls|notifications|reminders)|"
       r"(?:turn on |switch on |start |set )?(?:dnd|do not disturb)(?: on| mode)?)\b(?P<when>.*)")
def _quiet(m, here):
    when = m["when"].strip(" ,")
    if not when or re.fullmatch(r"(?:right )?now|for now|please", when, re.I):
        return Step("do_not_disturb", {})
    long = re.fullmatch(r"for (?:the next |about |another )?(.+)", when, re.I)
    minutes = here.minutes(long[1]) if long else None
    if minutes:
        return Step("do_not_disturb", {"minutes": int(minutes)})
    until = re.fullmatch(r"(?:until|till|til|before) (.+)", when, re.I)
    at, rest = here.when(until[1] if re.search(r"\d.*[a-z:]|[a-z]{3}", until[1], re.I) else f"at {until[1]}") if until else (None, "")
    return Step("do_not_disturb", {"until": at}) if at and not rest else None


@_says(r"(?:turn|switch) (?P<how>on|off) (?:the |your )?(?:practice|shadow) mode", r"(?:turn|switch) (?:the |your )?(?:practice|shadow) mode "
       r"(?P<how>on|off)", r"(?:stop|end|leave|quit) (?:the |your )?(?:practice|shadow) mode")
def _practice(m, here):
    return Step("practice_mode", {"on": m.groupdict().get("how", "").lower() == "on"})


# ------------------------------------------------------------------ reminders, calls and timers
_EVERY = re.compile(
    r"\b(?:every ?(?P<day>day|weekday|weekend|morning|evening|night|(?:mon|tues|wednes|thurs|fri|satur|sun)day)|"
    r"(?P<adverb>daily)|on (?P<days>weekdays|weekends|(?:mon|tues|wednes|thurs|fri|satur|sun)days))\b", re.I)
_PART_OF_DAY = {"morning": "9:00", "evening": "18:00", "night": "21:00"}
_LEADING = re.compile(r"^(?:(?:to|that|about|for|and|so i|because|saying|:|,)\s+|remind me\s+)+", re.I)


@_says(r"(?:set |start )?(?:a |an |the )?timer(?: for| of)? (?P<long>.+)",
       r"(?:set |start )?(?:a |an )?(?P<long>\d+(?:\.\d+)?[ -]?(?:minutes?|mins?|hours?|hrs?))[ -]timer")
def _timer(m, here):
    long = m["long"].replace("-", " ")
    minutes = here.minutes(long)
    if not minutes:
        return None
    if here.can("set_alarm"):
        return Step("set_alarm", {"minutes": minutes})
    return Step("remind_me", {"text": f"Your timer is up ({long})", "at": here.when(f"in {long}")[0]})


@_says(r"(?:set |put |start )?(?:an |my |the )?alarm(?: for| at| on)? (?P<rest>.+)")
def _alarm(m, here):
    at, what = here.when(m["rest"] if re.match(r"(?:at|in|for|on)\b", m["rest"], re.I) else f"at {m['rest']}")
    if at is None or _EVERY.search(m["rest"]):
        return None
    if here.can("set_alarm") and at[:10] in (here.now.date().isoformat(), (here.now + timedelta(days=1)).date().isoformat()):
        return Step("set_alarm", {"at": at[11:16]})          # the phone's clock takes the next time it's that late
    return Step("remind_me", {"text": _sentence(_LEADING.sub("", what)) or "Your alarm", "at": at, "call": True})


@_says(r"(?P<how>remind me|(?:set |give |make )(?:me )?(?:a |an )?reminder|reminder)\b[:,]?(?P<rest>.*)",
       r"(?P<how>call me|ring me|phone me|give me a (?:call|ring))\b(?P<rest>.*)",
       r"(?P<how>wake me)(?: up)?\b(?P<rest>.*)")
def _remind(m, here):
    how, rest = m["how"].lower(), m["rest"]
    call = "remind" not in how
    every = _EVERY.search(rest)
    if every:
        rest = f"{rest[:every.start()]} {rest[every.end():]}"
    at, what = here.when(rest)
    what = _sentence(_LEADING.sub("", what)) or ("Time to wake up" if how.startswith("wake") else "")
    if every:
        day = (every["day"] or every["days"] or "daily").lower()
        at = at[11:16] if at else _PART_OF_DAY.get(day)
        if not at or not (what or call):
            return None
        days = ("daily" if day in ("day", "daily", *_PART_OF_DAY) else "weekdays" if day.startswith("weekday") else
                "weekends" if day.startswith("weekend") else day[:3])
        return Step("create_routine", {"name": what or "Call", "action": "call" if call else "remind", "text": what,
                                       "at": at, "days": days})
    if at is None:
        return Step("add_task", {"title": what}) if what and not call else None
    if not what and not call:
        return None
    return Step("remind_me", {"text": what or "You asked me to call", "at": at} | ({"call": True} if call else {}))


# ------------------------------------------------------------------ the list
@_says(r"(?:(?:no|wait|oops|sorry|actually)[\s,.!]+)*(?:undo|take back|revert)(?: that| it| this| the last (?:one|thing|change|step))?",
       r"(?:(?:no|wait|oops|sorry|actually)[\s,.!]+)*(?:it|that|this)(?: is|'s| was) not (?:actually |really )?(?:done|finished)(?: yet)?",
       r"(?:(?:no|wait|oops|sorry|actually)[\s,.!]+)*(?:it|that|this) (?:isn't|wasn't) (?:actually |really )?(?:done|finished)(?: yet)?")
def _undo(m, here):
    """Only what just happened, and only when that was ticking something off or dropping it."""
    last = here.lp.commands.last_run(here.now - timedelta(hours=1))
    return Step("reopen_task") if last in ("complete_task", "drop_task") else None


@_says(r"(?:(?:no|wait|oops|sorry|actually)[\s,.!]+)*(?P<what>.+?) (?:isn't|is not|'s not|aren't|are not|wasn't|was not)(?: actually| really)? "
       r"(?:done|finished|complete|completed)(?: yet)?",
       r"(?:(?:no|wait|oops|sorry|actually)[\s,.!]+)*i (?:haven't|have not|didn't|did not)(?: actually| really)? "
       r"(?:finish(?:ed)?|complete(?:d)?|do(?:ne)?|submit(?:ted)?) (?P<what>.+?)(?: yet)?",
       r"(?:put|bring|get) (?P<what>.+?) back(?: (?:on|onto|to|in) (?:my |the )?(?:list|tasks|to-?dos?|to-?do list))?",
       r"(?:reopen|restore|re-open|untick|uncheck) (?P<what>.+?)")
def _back(m, here):
    if not _stems(m["what"]):
        return None
    open_, closed = here.task(m["what"]), here.closed(m["what"])
    if len(closed) == 1 and not open_:
        return Step("reopen_task", {"task_id": closed[0]["id"]})
    if len(open_) == 1:
        return Answer(f"“{open_[0]['title']}” is still on your list.")
    return _which(closed, "title") if closed and not open_ else None


@_says(r"(?:add|put|write|note)(?: down)? (?P<what>.+?) (?:to|on|onto|in) (?:my |the |our )?"
       r"(?P<list>(?:shopping |grocery |groceries |to-?do |todo |task )?list|tasks?|to-?dos?)\b(?P<when>.*)",
       r"(?:add|create|make|new)(?: a| an)?(?: new)? (?:task|to-?do)(?:\s*[:,]\s*| to | called | )(?P<what>.+)")
def _add(m, here):
    more = m.groupdict()
    if re.match(r"\s*(?:,|and|then|also)\b", more.get("when") or "", re.I):
        return None
    due, _, title = parse_due(f"{m['what']} {(more.get('when') or '').strip()}", here.now)
    title = _sentence(title)
    if not title:
        return None
    if re.match("shop|grocer", more.get("list") or "", re.I) and title.split()[0].lower() not in TASK_VERBS:
        title = f"Buy {title[:1].lower()}{title[1:]}"
    return Step("add_task", {"title": title} | ({"due": due.isoformat(timespec="seconds")} if due else {}))


@_says(r"(?:i(?:'ve| have)? )?(?:just |already )?(?:finished|completed|done with|done|did) (?P<what>.+?)(?: already| now| today)?",
       r"(?:i(?:'m| am) )?(?:done|finished)(?: with)? (?P<what>.+?)",
       r"(?P<what>.+?)(?: is| are|'s)(?: now| already)? (?:done|finished|complete|completed)",
       r"(?P<order>mark|tick off|tick|check off|cross off|cross out) (?P<what>.+?)(?: (?:as )?(?:done|finished|complete|completed)| off)?",
       r"(?:i(?:'m| am) )?(?:done|finished)(?: with it| with this| it| this)?")
def _done(m, here):
    more = m.groupdict()
    if not more.get("what"):
        return Step("complete_task") if here.lp.focus.active() else None
    if not _stems(more["what"]):
        return None
    found = here.task(more["what"])
    if len(found) == 1:
        return Step("complete_task", {"task_id": found[0]["id"]})
    if found:
        return _which(found, "title")
    return Answer(f"I don't see “{more['what']}” on your list.") if more.get("order") else None


@_says(r"(?P<verb>delete|remove|drop|scrap|cancel|get rid of) (?P<what>.+?)(?P<kind> (?:tasks?|reminders?|calls?|alarms?|to-?dos?))?"
       r"(?: (?:from|off) (?:my |the )?(?:list|tasks|to-?dos?|to-?do list))?",
       r"(?P<verb>take) (?P<what>.+?)(?P<kind>) off (?:my |the )?(?:list|tasks)")
def _drop(m, here):
    kind = (m["kind"] or "").strip().lower()
    once = [] if kind.startswith(("task", "to")) else here.reminder(m["what"])
    tasks = [] if kind.startswith(("remind", "call", "alarm")) or not _stems(m["what"]) else here.task(m["what"])
    if not kind and tasks:
        once = []
    if len(tasks) + len(once) == 1:
        return Step("drop_task", {"task_id": tasks[0]["id"]}) if tasks else Step("delete_routine", {"routine_id": once[0]["id"]})
    if tasks or once:
        return _which(tasks, "title") if tasks else _which(once, "text")
    if m["verb"].lower() == "cancel" and not kind:           # "cancel my gym membership" is something for you to do
        return None
    return Answer("There's no reminder like that." if kind.startswith(("remind", "call", "alarm")) else
                  f"I don't see “{m['what']}” on your list.")


@_says(r"(?:(?:what(?:'s| is| are)|show(?: me)?|list|read(?: me| out)?|tell me|give me)(?: all)?(?: what's)?(?: on| in)? )?"
       r"(?:my |the |all )*(?:open |pending |remaining )?(?:list|tasks?|to-?dos?|to-?do list|task list)(?: for today| today| left| now)?",
       r"what (?:do i|have i got|do i still) (?:have |need |got )?(?:left )?to do(?: today| now| next)?",
       r"what(?:'s| is| else is) (?:due|pending|open|left)(?: today| on my list| to do)?")
def _list(m, here):
    return Step("list_tasks")


@_says(r"what (?:now|next)|next", r"what should i (?:do|work on|start with|do first|focus on)(?: now| next| first)?",
       r"what(?:'s| is) (?:next|first)(?: on my list)?")
def _next(m, here):
    return Step("what_now")


@_says(r"(?:make a |my )?plan(?: my| the| for)?(?: day| today)?", r"(?:what(?:'s| is) )?(?:my|the|today'?s) plan(?: for)?(?: today| the day)?")
def _plan(m, here):
    return Step("plan_today")


@_says(r"good morning", r"(?:give me )?(?:my |the )?(?:morning )?(?:brief|briefing)", r"brief me",
       r"(?:how|what)(?:'s| is| does) my day(?: look(?:ing)?)?(?: like)?(?: today)?")
def _brief(m, here):
    return Step("morning_brief")


# ------------------------------------------------------------------ money
@_says(r"(?:how much|what)(?: money)?(?:'ve| have| did| do)? i(?:'ve| have)? (?:spen[dt]|used)(?P<when>[^\d₹]*)",
       r"(?:what(?:'s| is| are)|show(?: me)?|check)? ?(?:my |today'?s |this (?:week|month)'?s )?"
       r"(?:spendings?|expenses?|money|spent)(?: summary)?(?P<when>[^\d₹]*)")
def _spent(m, here):
    words = m.group().lower()
    if re.search(r"\b(?:yesterday|last|since|year|before|back|owe|save|earn)\b", words):
        return None
    period = "month" if "month" in words else "week" if "week" in words else "today"
    return Step("money_summary", {"period": period})


@_says(r"(?:how much|what)(?:'s| is)?(?: money)?(?: do i have| have i got)?(?: is)? left(?: to spend)?(?: for \w+| in my budget| this month)?",
       r"(?:how(?:'s| is| are)|what(?:'s| is| are)|show(?: me)?|check)? ?my budgets?(?: doing| looking)?")
def _budget(m, here):
    return Step("money_insights")


# ------------------------------------------------------------------ looking things up
@_says(r"(?:what(?:'s| is|'ll| will)|how(?:'s| is|'ll| will)|check|show me|tell me)?(?: the)? ?weather(?: be| forecast| report)?(?: like)?(?P<rest>.*)",
       r"(?:will|is|does) it (?:going to |gonna )?(?:be )?rain(?:ing|y)?(?P<rest>.*)",
       r"(?:do|will|should) i (?:need|take|carry) (?:an |my )?(?:umbrella|raincoat|jacket)(?P<rest>.*)",
       r"how (?:hot|cold|warm) (?:is|will) it(?: be)?(?P<rest>.*)")
def _weather(m, here):
    rest = m["rest"].strip(" ,")
    day, _, left = parse_due(rest, here.now, moment=True)
    place = re.fullmatch(r"(?:out(?:side)? ?)?(?:in ([^\W\d][\w .'-]+))?", left.strip(), re.I)
    if place is None:
        return None
    if not place[1] and here.lp.weather.home() is None:
        return Answer("Which town do you live in? Tell me “I live in …”, and I'll have the weather for you.")
    return Step("weather", ({"day": day.date().isoformat()} if day else {}) | ({"place": place[1]} if place[1] else {}))


@_says(r"(?:remember(?: that|:)? )?(?:i live|i'm living|i am living|my home is|i've moved|i moved) (?:in|to) (?P<place>[^\W\d][\w .'-]+)")
def _home(m, here):
    return Step("live_in", {"place": m["place"]})


@_says(r"(?:(?:what(?:'s| is)|anything|show(?: me)?|check|read)(?: there)?(?: on| in)? )?(?:my |the )?(?:calendar|schedule|agenda|meetings?)(?P<when>.*)",
       r"(?:do i have|have i got|are there|is there|any)(?: any| a)? (?:meetings?|events?|appointments?|class(?:es)?)(?P<when>.*)",
       r"(?:when(?:'s| is)|what(?:'s| is)) my next (?:meeting|event|appointment|class)(?P<when>)")
def _calendar(m, here):
    if not here.lp.google.connected:
        return Answer("Your calendar isn't connected yet. You can connect it on the Apps page.")
    day, _, rest = parse_due(m["when"], here.now, moment=True)
    if rest.strip(" ,"):
        return None
    return Step("calendar_agenda", {"day": day.date().isoformat()} if day else {})


@_says(r"(?:any|check|read|show(?: me)?|do i have(?: any)?)(?: my| new| unread| the)* (?:e?-?mails?|inbox)(?: today)?")
def _mail(m, here):
    if not here.lp.google.connected:
        return Answer("Your mail isn't connected yet. You can connect it on the Apps page.")
    return Step("check_inbox")


@_says(r"(?:(?:search|look on|check) (?:the )?(?:web|internet|net|google)(?: for)?|google|look up) (?P<what>.+)")
def _web(m, here):
    return Step("web_search", {"query": m["what"]}) if here.offers("web_search") else None


@_says(r"(?P<do>open|show me|go to|read|check|look at|summari[sz]e|explain) (?:me )?(?P<url>https?://\S+|www\.\S+)(?: .+)?")
def _address(m, here):
    if m["do"].lower() in ("open", "show me", "go to") and m["url"] == m.string.split(" ")[-1] and here.can("open_link"):
        return Step("open_link", {"url": m["url"] if "://" in m["url"] else f"https://{m['url']}"})
    return Unsaid(m.string)


@_says(r".+")
def _another(m, here):
    """“Ask Claude to write a poem”, “find the recipe in Notion”: meant for another app or agent, and that takes a model."""
    conns = here.lp.connections
    names = "|".join(re.escape(c["name"]) for c in [*conns.apps(), *conns.agents()])
    for_it = (rf"(?:(?:ask|tell|let|have|get|use|check|search|in|on|from)|(?:find|look|search|show|add|put|save|create|make|send|post|"
              rf"get|read|check)\b.* (?:in|on|to|from|with|using)) (?:my )?(?:{names})\b.*")
    return Unsaid(m.string) if re.fullmatch(for_it, m.string, re.I) else None


@_says(r"(?:search|find|look)(?: for)?(?: what i said about| when i)? (?P<what>.+)",
       r"what (?:did|have) (?:i|we|you) (?:say|said|tell you|write)(?: about| on) (?P<what>.+)",
       r"when did (?:i|we|you) (?P<what>.+)")
def _search(m, here):
    return Step("search_history", {"query": m["what"]})


@_says(r"remember(?: that|:)? (?!to\b|when\b|how\b|the time\b)(?P<what>.+)")
def _remember(m, here):
    return Step("remember", {"text": _sentence(m["what"])})


@_says(r"(?:what(?:'s| is) )?(?:the )?time(?: is it)?(?: right)?(?: now)?", r"what time is it(?: right)?(?: now)?")
def _time(m, here):
    return Answer(f"It's {clock(here.now)}.")


@_says(r"what(?:'s| is)? (?:the |today'?s )?(?:date|day)(?: is it| is today)?(?: today)?")
def _date(m, here):
    return Answer(f"It's {WEEKDAYS[here.now.weekday()]}, {here.now.day} {here.now.strftime('%B %Y')}.")


# ------------------------------------------------------------------ LifePilot itself
_CHECKUP = r"(?:(?:self|system)[- ]?(?:check(?:-?up)?|test|status|diagnostics?)|check-?up|diagnostics?)"


@_says(r"(?:is|are) (?:everything|all|it all|all systems|you)(?: still| all)? (?:working|running|up and running|set up|ok|okay|fine|good|right)",
       r"does (?:everything|it all) (?:still )?work", r"(?:check|test) (?:everything|yourself|(?:all|your) systems)",
       rf"(?:(?:run|do|start) )?(?:a |the |your |some )?(?:quick |full )?{_CHECKUP}",
       r"why (?:didn't|did not|haven't) you (?:call|called|ring|rung|remind|reminded|wake|woken) me(?: up)?"
       r"(?: (?:today|yesterday|earlier|last night|this \w+|at [\w:. ]+))?")
def _checkup(m, here):
    return Step("checkup")


# ------------------------------------------------------------------ on the phone
@_says(r"(?:open|launch) (?:the |my )?(?P<name>[^\W_][\w .&+'-]{1,30}?)(?: app)?")
def _open(m, here):
    return Step("open_app", {"name": m["name"]}) if here.can("open_app") else None


@_says(r"(?:turn|switch|put) (?P<on>on|off) (?:the |my )?(?:torch|flash ?light)",
       r"(?:(?:turn|switch|put) )?(?:the |my )?(?:torch|flash ?light) (?P<on>on|off)")
def _torch(m, here):
    return Step("torch", {"on": m["on"].lower() == "on"}) if here.can("torch") else None


@_says(r"play (?P<what>.+)")
def _play(m, here):
    return Step("play", {"what": m["what"]}) if here.can("play") else None


@_says(r"(?P<do>pause|stop|resume|continue|next|skip|previous)(?: (?:the |this |playing )?(?:song|music|track|video|podcast))",
       r"volume (?P<do>up|down)", r"(?:turn )?(?:it |the volume )(?P<do>up|down)")
def _media(m, here):
    do = {"stop": "pause", "continue": "resume", "skip": "next", "up": "louder", "down": "quieter"}.get(m["do"].lower(), m["do"].lower())
    return Step("media", {"do": do}) if here.can("media") else None


@_says(r"(?:how much |what(?:'s| is) (?:my |the )?)?battery(?: do i have| is left| left| level)*")
def _battery(m, here):
    return Step("phone_status") if here.can("phone_status") else None


# ------------------------------------------------------------------ small talk
@_says(r"(?:hi|hello|hey|yo|namaste|good (?:afternoon|evening))(?: there| again)?(?:[ ,]+(?:jarvis|lifepilot))?", r"(?:jarvis|lifepilot)")
def _hello(m, here):
    name = here.lp.s.user_name
    return Answer(f"Hello{', ' + name if name else ''}. What can I do?")


@_says(r"(?:thanks|thank you|thx|ty)(?: so much| a lot| very much)?", r"(?:great|nice|cool|perfect|awesome|good job|well done)")
def _thanks(m, here):
    return Answer("Anytime.")


@_says(r"(?:yes|yeah|yep|no|nope|nah|ok|okay|sure|fine|alright|all right|k|hmm+|got it|never ?mind|forget it|leave it)")
def _okay(m, here):
    return Answer("Okay.")


@_says(r"good ?night|bye|goodbye|see you(?: later| tomorrow)?")
def _bye(m, here):
    return Answer("Good night." if "night" in m.group().lower() else "See you.")


@_says(r"help", r"what can you do")
def _help(m, here):
    return Answer(f"Without a language model I can still handle {WORKS}. Try “add milk to my list”, “remind me to call Mom at "
                  "6”, “what's on my list?”, “done with the essay”, “spent 240 on lunch” or “don't disturb me until 5”.")
