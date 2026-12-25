"""Reads when something is, from the way people say it: "tomorrow at 7", "Friday evening", "19:00", "kal subah 7 baje".

A clock time without am or pm is the next one that makes sense: "at 7", said at half past ten in the morning, is seven
in the evening. Nobody means the small hours unless they say so. With only a day, a deadline is the end of that day,
and a reminder is nine in the morning.
"""
from __future__ import annotations

import re
from datetime import datetime, time, timedelta

_WEEK = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")

_PART = r"(?:morning|afternoon|evening|night|subah|dopahar|dopeher|shaam|sham|raat|सुबह|दोपहर|शाम|रात)"
_PARTS = {"morning": "morning", "subah": "morning", "सुबह": "morning",
          "afternoon": "afternoon", "dopahar": "afternoon", "dopeher": "afternoon", "दोपहर": "afternoon",
          "evening": "evening", "shaam": "evening", "sham": "evening", "शाम": "evening",
          "night": "night", "raat": "night", "रात": "night"}
# When a part of the day is all that's said: a deadline is its end, a reminder its start.
_ENDS = {"morning": time(12), "afternoon": time(17), "evening": time(21), "night": time(23, 59), None: time(23, 59)}
_STARTS = {"morning": time(9), "afternoon": time(14), "evening": time(18), "night": time(21), None: time(9)}

# Numbers in words, where they tell a time: "at five", "seven thirty", "in twenty minutes", "saade paanch baje".
_ONES = {w: n for n, w in enumerate("one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen "
                                    "sixteen seventeen eighteen nineteen".split(), 1)}
_TENS = {w: n for n, w in zip(range(20, 100, 10), "twenty thirty forty fifty sixty seventy eighty ninety".split())}
_NUMBER = rf"(?:(?:{'|'.join(_TENS)})(?:[ -](?:{'|'.join(list(_ONES)[:9])})\b)?|{'|'.join(_ONES)})"
_HOUR = "|".join(list(_ONES)[:12])
_IN_WORDS = re.compile(
    rf"\b(?P<lead>(?:(?:at|by|before|after|till|until|around|(?:half|quarter)\s+past|quarter\s+to)\s+)?)"
    rf"(?P<h>{_HOUR})(?:[\s-]+(?P<m>oh[\s-]+(?:{_HOUR})|{_NUMBER}))?\b"
    rf"(?:(?P<sure>\s*(?:o['’]?clock|[ap]\.?m\b|(?:in\s+the|at|this)\s+{_PART}))"
    r"|(?=\s*(?:$|[,.;!?]|(?:and|with|for|on|please|sharp|tomorrow|today|tonight|this|to(?!\s+\S+\s+percent))\b)))", re.I)
_HINDI = {w: n for n, words in enumerate(("ek एक", "do दो", "teen तीन", "char chaar चार", "panch paanch पांच पाँच", "che chhe chhah छह छः",
                                          "sat saat सात", "aath aat आठ", "nau नौ", "das दस", "gyarah ग्यारह", "barah baarah बारह"), 1)
          for w in words.split()}
_HALVES = {"dedh": "1:30", "डेढ़": "1:30", "dhai": "2:30", "dhaai": "2:30", "ढाई": "2:30"}
_BAJE = re.compile(rf"(?<!\w)(?:(?P<half>{'|'.join(_HALVES)})|(?:(?P<how>saade|sadhe|sade|sava|sawa|paune|साढ़े|सवा|पौने)\s+)?"
                   rf"(?P<h>\d{{1,2}}|{'|'.join(_HINDI)}))\s+(?P<baje>baje|बजे)(?!\w)", re.I)

_BY = r"(?:by|on|at|before|after|till|until|around|due|from|this)"
_DAY = re.compile(
    rf"\b(?:{_BY}\s+)*(?:(?P<word>today|tonight|day after tomorrow|tomorrow|tmrw|tmr|aaj|kal|parson?|"
    r"end of (?:the )?day|eod|this weekend|next week|end of (?:the )?week)"
    rf"|this\s+(?P<this>{_PART}))\b"
    r"|(?P<hindi>आज|कल|परसों)(?!\w)", re.I)
_WEEKDAY = re.compile(
    rf"\b(?:(?:{_BY}\s+)*(?P<next>next\s+)?(?P<full>mon|tues|wednes|thurs|fri|satur|sun)day"
    # short names are words too ("sun cream", "I sat down"), so they need a word before or nothing after them
    rf"|(?:{_BY}\s+)+(?P<next2>next\s+)?(?P<short>mon|tues?|wed|thurs?|thu|fri|sat|sun)"
    r"|(?P<next3>next\s+)?(?P<last>mon|tues?|wed|thurs?|thu|fri|sat|sun)(?=\s*(?:$|[,.;!?]|(?:(?:at|by)\s+)?\d)))\b", re.I)
_MONTH = (r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?|"
          r"oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)")
_DATE = re.compile(
    rf"(?:\b{_BY}\s+)*(?:the\s+)?(?:"
    r"\b(?P<y0>20\d\d)-(?P<m0>\d{1,2})-(?P<d0>\d{1,2})"
    rf"|\b(?P<d1>\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?(?P<mo1>{_MONTH})(?:,?\s+(?P<y1>20\d\d))?"
    rf"|\b(?P<mo2>{_MONTH})\s+(?P<d2>\d{{1,2}})(?:st|nd|rd|th)?(?:,?\s+(?P<y2>20\d\d))?"
    r"|\b(?P<d3>\d{1,2})/(?P<m3>\d{1,2})(?:/(?P<y3>\d{2,4}))?)\b(?![:/])", re.I)
_NTH = re.compile(                                          # "by the 28th", and not "on the 2nd floor"
    rf"\b(?:{_BY}\s+)+(?:the\s+)?(?P<d>\d{{1,2}})(?:st|nd|rd|th)\b"
    rf"(?=\s*(?:$|[,.;!?]|(?:at|by|in|for|to|and|with|around|before|noon|\d|{_PART})\b))", re.I)
_LATER = re.compile(
    rf"\b(?:in|after|within)\s+(?:(?P<half>half\s+an\s+hour)|(?P<n>\d+(?:\.\d+)?|{_NUMBER}|an?|a\s+couple\s+of)"
    r"(?P<and> and a half)?\s*(?P<u>min|mins|minutes?|hours?|hrs?|days?|weeks?)(?P<and2> and a half)?)\b", re.I)
_UNITS = r"(?:%|percent|rs\b|rupees|inr|bucks|₹|k\b|kg|km|gb|mb|min|hour|hr|day|week|month|year|people|times|items|pages|st\b|nd\b|rd\b|th\b)"
_CLOCK = re.compile(
    rf"(?:\b{_BY}\s+|@\s*)*(?:(?P<before>{_PART})\s+(?:ke\s+|at\s+|के\s+)?)?(?:"
    r"(?P<noon>\b(?:noon|midday|midnight)\b)"
    r"|\b(?P<past>half\s+past|quarter\s+past|quarter\s+to)\s+(?P<ph>\d{1,2})(?:\s*(?P<pap>[ap]\.?m\b\.?))?"
    r"|\b(?P<h>\d{1,2})(?:[:.](?P<m>[0-5]\d))?\s*(?P<ap>[ap]\.?m\b\.?)"
    r"|\b(?P<h2>\d{1,2}):(?P<m2>[0-5]\d)(?::00)?(?!\d)"
    rf"|\b(?P<h3>\d{{1,2}})(?:\s*(?:o['’]?clock|baje|बजे)|(?=\s+(?:in\s+the|at|this)\s+{_PART}\b))"
    # a bare number is a time only after "at", "by" and the like, and not in "by 5 percent" or "at 7 Eleven"
    r"|(?:(?<=\bat )|(?<=\bby )|(?<=\bbefore )|(?<=\bafter )|(?<=\btill )|(?<=\buntil )|(?<=\baround )|(?<=@))"
    rf"(?P<h4>\d{{1,2}})(?![\d,.:/-]*\d)(?!\s*{_UNITS})(?!\s+(?-i:[A-Z][a-z]))"
    rf")(?:\s*(?:sharp\b|ish\b))?(?:\s+(?:in\s+the\s+|at\s+|this\s+|ko\s+)?(?P<after>{_PART})\b)?", re.I)
_LONE_PART = re.compile(rf"\b(?:in\s+the|by|at|before|during\s+the)\s+(?P<part>{_PART})\b", re.I)
_TAIL_PART = re.compile(rf"^\s+(?:ko\s+|in\s+the\s+|early\s+|late\s+)?(?P<part>{_PART})(?!\w)", re.I)


def parse_due(text: str, now: datetime, *, moment: bool = False) -> tuple[datetime | None, str | None, str]:
    """When something is, how to say that back, and the text without those words. `moment` is for things that happen at
    a time, such as reminders: a day on its own then means its morning, and not its end."""
    rest, day, label_day, part = _day(_digits(text), now)
    alone = re.fullmatch(rf"\s*(?:\d{{1,2}}|{_HOUR})\s*", rest, re.I)
    if alone and (moment or day is not None):                # "tomorrow 5", or "5" for something that needs a time
        rest = f"at {_ONES.get(alone[0].strip().lower(), alone[0].strip())}"
    if day is None:
        later = _LATER.search(rest)
        if later:
            due = (now + _length(later)).replace(second=0, microsecond=0)
            return due, label(due, now), tidy(rest[:later.start()] + rest[later.end():])

    clock = _CLOCK.search(rest)
    if clock:
        part = _part(clock.group("before") or clock.group("after")) or part
        rest = rest[:clock.start()] + rest[clock.end():]
    elif part is None:
        lone = _LONE_PART.search(rest)
        if lone:
            part = _part(lone.group("part"))
            rest = rest[:lone.start()] + rest[lone.end():]
    if day is None and clock is None and part is None:
        return None, None, tidy(text)

    if clock:
        due = _clock(clock, day, part, now)
        if due is None:                                      # "25:00" isn't a time
            return None, None, tidy(text)
        return due, label(due, now), tidy(rest)
    if part == "night" and label_day in ("tonight", None) and not moment:
        end = time(21)
    else:
        end = (_STARTS if moment else _ENDS)[part]
    due = _at(day or now, end)
    if day is None and due <= now:                           # "by morning", said in the evening
        due += timedelta(days=1)
    return due, label(due, now) if moment else label_day or label(due, now), tidy(rest)


def _digits(text: str) -> str:
    """The text with the times in it in digits. Other numbers stay as they are: "call two people at five"."""
    def english(m: re.Match[str]) -> str:
        if not m["lead"] and not m["sure"] or m["m"] and m["m"][0].isupper():        # nor does "at seven Eleven"
            return m[0]
        minute = _number(re.sub(r"^oh[\s-]+", "", m["m"], flags=re.I)) if m["m"] else 0
        if minute > 59 or m["m"] and not m["m"].lower().startswith("oh") and minute < 10:
            return m[0]                                      # "at five six people come" says no time
        return f"{m['lead']}{_ONES[m['h'].lower()]}{f':{minute:02}' if m['m'] else ''}{m['sure'] or ''}"

    def hindi(m: re.Match[str]) -> str:
        if m["half"]:
            return _HALVES[m["half"].lower()]
        hour, how = int(_HINDI.get(m["h"].lower(), m["h"])), (m["how"] or "").lower()
        if not how:
            return f"{hour} {m['baje']}"
        return f"{hour - 1 or 12}:45" if how in ("paune", "पौने") else f"{hour}:{15 if how in ('sava', 'sawa', 'सवा') else 30}"
    return _IN_WORDS.sub(english, _BAJE.sub(hindi, text))


def _number(words: str) -> int:
    return sum((_ONES | _TENS)[w] for w in re.split(r"[\s-]+", words.lower()))


def _day(text: str, now: datetime) -> tuple[str, datetime | None, str | None, str | None]:
    """The day in a text: what's left of the text, the day, its name, and the part of the day said with it."""
    found = None
    m = _DAY.search(text)
    if m:
        word = (m.group("word") or m.group("hindi") or "this").lower()
        part = _part(m.group("this"))
        word = re.sub(r"\bthe ", "", word)
        if word in ("next week", "end of week", "this weekend"):
            ahead = {"next week": 7 - now.weekday(), "end of week": 6 - now.weekday(),
                     "this weekend": max(0, 5 - now.weekday())}[word]
            name = "end of the week" if word == "end of week" else word
            inside = _WEEKDAY.search(text) if word == "next week" else None
            if inside:                                       # "Friday next week"
                ahead += _weekday(inside)
                text, m = _cut(text, inside), _DAY.search(_cut(text, inside))
                name = None
        else:
            ahead = {"tomorrow": 1, "tmrw": 1, "tmr": 1, "kal": 1, "कल": 1, "day after tomorrow": 2, "parso": 2,
                     "parson": 2, "परसों": 2}.get(word, 0)
            name = {0: "today", 1: "tomorrow", 2: "day after tomorrow"}[ahead]
            if word == "tonight":
                part, name = "night", "tonight"
            elif part:
                name = f"this {part}"
        found = (m, now + timedelta(days=ahead), name, part)
    if found is None:
        m = _WEEKDAY.search(text)
        if m:
            ahead = (_weekday(m) - now.weekday()) % 7 or 7
            found = (m, now + timedelta(days=ahead), WEEKDAYS[_weekday(m)], None)
    if found is None:
        m = _DATE.search(text)
        day = _date(m, now) if m else None
        if day is None:
            m = _NTH.search(text)
            day = _nth(int(m.group("d")), now) if m else None
        if day is not None:
            found = (m, day, day.strftime("%d %b").lstrip("0"), None)
    if found is None:
        return text, None, None, None
    m, day, name, part = found
    end = m.end()
    tail = _TAIL_PART.match(text[end:]) if part is None else None
    if tail:                                                 # "tomorrow evening", "Friday morning"
        part = _part(tail.group("part"))
        end += tail.end()
        name = f"{name} {part}" if name else None
    return text[:m.start()] + text[end:], day, name, part


def _clock(m: re.Match[str], day: datetime | None, part: str | None, now: datetime) -> datetime | None:
    """The moment a clock time means, on a day or the next one that fits."""
    g = m.group
    if g("noon"):
        if g("noon").lower() == "midnight":                  # the midnight that ends the day
            return _at((day or now) + timedelta(days=1), time(0))
        hour, minute, half = 12, 0, "p"
    elif g("past"):
        how = g("past").lower()
        hour, minute, half = int(g("ph")), 30 if how.startswith("half") else 15, (g("pap") or "")[:1].lower()
        if how.endswith("to"):
            hour, minute = hour - 1 or 12, 45
    else:
        said = g("h") or g("h2") or g("h3") or g("h4")
        hour, minute, half = int(said), int(g("m") or g("m2") or 0), (g("ap") or "")[:1].lower()
        if g("h2") and len(said) == 2 and said < "10":       # 07:00 is written by a clock
            half = half or "a"
    if hour > 23:
        return None
    if hour > 12 or hour == 0:                               # a 24-hour clock says it all
        return _next(time(hour, minute), day, now)
    if half:
        return _next(time(hour % 12 + (12 if half == "p" else 0), minute), day, now)
    am, pm = time(hour % 12, minute), time(hour % 12 + 12, minute)
    if part == "night" and (hour == 12 or hour < 5):         # "tonight at 1" is after midnight
        when = _at(day or now, am)
        return when if day is None and now.hour < 5 and when > now else when + timedelta(days=1)
    if part:
        return _next(am if part == "morning" else pm, day, now)
    if day is not None and day.date() != now.date():
        return _at(day, pm if hour <= 6 or hour == 12 else am)
    # not the small hours, unless it's nearly then
    ahead = [w for w in (_next(am, None, now), _next(pm, None, now)) if w.hour >= 6 or w <= now + timedelta(hours=4)]
    if day is not None:                                      # "today at 9", said at ten in the evening, is over
        ahead = [w for w in ahead if w.date() == now.date()] or [_at(now, pm)]
    return min(ahead)


def _next(t: time, day: datetime | None, now: datetime) -> datetime:
    if day is not None:
        return _at(day, t)
    due = _at(now, t)
    return due if due >= now else due + timedelta(days=1)    # "by 5pm", said at 6pm, is tomorrow


def _length(m: re.Match[str]) -> timedelta:
    if m.group("half"):
        return timedelta(minutes=30)
    said = m.group("n").lower()
    n = 1.0 if said in ("a", "an") else 2.0 if "couple" in said else float(said if said[0].isdigit() else _number(said))
    n += 0.5 if m.group("and") or m.group("and2") else 0
    unit = m.group("u").lower()[:1]
    return {"m": timedelta(minutes=n), "h": timedelta(hours=n), "d": timedelta(days=n), "w": timedelta(weeks=n)}[unit]


def _date(m: re.Match[str], now: datetime) -> datetime | None:
    g = m.group
    try:
        if g("y0"):
            return now.replace(year=int(g("y0")), month=int(g("m0")), day=int(g("d0")))
        if g("d3"):
            day, month, year = int(g("d3")), int(g("m3")), int(g("y3") or 0)
            year += 2000 if 0 < year < 100 else 0
        else:
            day, year = int(g("d1") or g("d2")), int(g("y1") or g("y2") or 0)
            month = MONTHS.index((g("mo1") or g("mo2")).lower()[:3]) + 1
        found = now.replace(year=year or now.year, month=month, day=day)
        return found.replace(year=now.year + 1) if not year and found.date() < now.date() else found
    except ValueError:                                       # 31 February
        return None


def _nth(day: int, now: datetime) -> datetime | None:
    """The next time the month has that day."""
    for months in range(0, 3):
        month = now.month + months
        try:
            found = now.replace(year=now.year + (month - 1) // 12, month=(month - 1) % 12 + 1, day=day)
        except ValueError:
            continue
        if found.date() >= now.date():
            return found
    return None


def _weekday(m: re.Match[str]) -> int:
    return _WEEK.index((m.group("full") or m.group("short") or m.group("last")).lower()[:3])


def _part(word: str | None) -> str | None:
    return _PARTS.get(word.lower()) if word else None


def _cut(text: str, m: re.Match[str]) -> str:
    return text[:m.start()] + text[m.end():]


def _at(day: datetime, t: time) -> datetime:
    return day.replace(hour=t.hour, minute=t.minute, second=0, microsecond=0)


def day_only(due: datetime) -> bool:
    """A deadline that's a day and no time: it's kept as that day's last minute."""
    return (due.hour, due.minute) == (23, 59)


def clock(t: datetime | time) -> str:
    """"5 pm", "4:30 pm"."""
    return t.strftime("%I:%M %p").lstrip("0").lower().replace(":00 ", " ")


def label(due: datetime, now: datetime) -> str:
    """How to say a time back: "today 7:00 pm", "Mon 28 Dec 3:00 pm", or only the day when that's all it is."""
    ahead = (due.date() - now.date()).days
    day = {0: "today", 1: "tomorrow", -1: "yesterday"}.get(ahead) or due.strftime("%a %d %b")
    return day if day_only(due) else f"{day} {due.strftime('%I:%M %p').lstrip('0').lower()}"


def tidy(s: str) -> str:
    s = re.sub(r"\s+", " ", s)
    s = re.sub(r"\s+([,.;!?])", r"\1", s)
    s = re.sub(r"\b(?:by|on|at|before|due|till|until|around|this)\s*$", "", s.strip(), flags=re.I)
    return s.strip(" ,.;-")
