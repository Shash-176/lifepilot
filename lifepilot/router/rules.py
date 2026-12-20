"""A free, offline capture router built from plain rules.

It splits a brain dump into items and classifies each one as a task, a payment,
an idea or a note, pulling out due dates, amounts, merchants and estimates.
The LLM routers produce exactly the same `Item`s; this one is the fallback that
always works, even with no internet and no API key.
"""
from __future__ import annotations

import re
from datetime import datetime, time, timedelta
from typing import Callable

from .schema import Item

# ---------------------------------------------------------------- vocabulary
TASK_VERBS = {
    "submit", "finish", "complete", "call", "email", "mail", "text", "message", "reply",
    "renew", "pay", "book", "buy", "order", "pick", "drop", "send", "write", "read",
    "study", "revise", "prepare", "practice", "practise", "fix", "build", "code", "clean",
    "cook", "wash", "meet", "visit", "go", "return", "collect", "apply", "register",
    "upload", "download", "print", "check", "review", "schedule", "cancel", "update",
    "plan", "learn", "watch", "attend", "file", "get", "make", "start", "do", "ask",
    "tell", "remind", "charge", "recharge", "deposit", "withdraw", "transfer", "post",
    "publish", "push", "deploy", "test", "draft", "edit", "sign", "fill", "bring",
}
TASK_PREFIXES = re.compile(
    r"^(?:(?:i\s+)?(?:need|have|got)\s+to|gotta|must|should|remind\s+me\s+to|"
    r"don'?t\s+forget\s+to|todo:?|to\s*do:?|task:?|remember\s+to|pls|please)\s+",
    re.I,
)
TASK_ANYWHERE = re.compile(r"\b(?:need to|have to|has to|must|remind me|deadline|due)\b", re.I)

IDEA_START = re.compile(
    r"^(?:idea|shower\s+thought|thought|concept|what\s+if|imagine|maybe\s+(?:i|we)\s+could|"
    r"how\s+about|it\s+would\s+be\s+(?:cool|nice|fun))\b[:\-,]?\s*",
    re.I,
)
IDEA_ANYWHERE = re.compile(
    r"\b(?:would be (?:cool|nice|awesome|fun)|app that|someone should|i could build|"
    r"startup idea|side project)\b", re.I)

HIGH_STAKES = {
    "submit", "exam", "deadline", "urgent", "asap", "important", "interview", "rent",
    "bill", "fee", "fees", "tax", "assignment", "viva", "presentation", "report",
    "project", "client", "boss", "doctor", "medicine", "loan", "emi", "insurance",
}
LOW_STAKES = re.compile(r"\b(?:maybe|someday|sometime|if (?:i get|there'?s) time|eventually|optional)\b", re.I)

# Rough first-guess minutes by kind of task. The Focus Pilot later corrects these
# with your personal estimate multiplier.
ESTIMATES = [
    ("study", ("assignment", "project", "report", "study", "revise", "prepare", "presentation", "exam"), 90),
    ("coding", ("code", "build", "fix", "deploy", "debug", "commit", "push", "website", "app", "bug"), 60),
    ("writing", ("write", "draft", "edit", "blog", "essay", "post"), 60),
    ("meeting", ("meet", "meeting", "attend", "visit", "class", "lecture"), 60),
    ("reading", ("read", "review", "watch", "learn", "plan", "practice", "practise"), 30),
    ("chores", ("buy", "shop", "groceries", "clean", "cook", "laundry", "wash"), 30),
    ("quick", ("call", "email", "mail", "text", "message", "reply", "renew", "book", "pay", "order",
               "recharge", "cancel", "send", "ask", "tell", "sign", "print", "upload"), 10),
]
DEFAULT_ESTIMATE = 30

MERCHANT_CATEGORIES = {
    # food
    "swiggy": "food", "zomato": "food", "dominos": "food", "domino's": "food",
    "mcdonald": "food", "kfc": "food", "starbucks": "food", "chai": "food", "chaiwala": "food", "chaayos": "food",
    "cafe": "food", "cafeteria": "food",
    "restaurant": "food", "dhaba": "food", "canteen": "food", "mess": "food", "bakery": "food",
    # groceries
    "kirana": "groceries", "dmart": "groceries", "bigbasket": "groceries", "blinkit": "groceries",
    "zepto": "groceries", "instamart": "groceries", "reliance fresh": "groceries",
    "more supermarket": "groceries", "jiomart": "groceries", "supermarket": "groceries",
    "vegetable": "groceries", "sabzi": "groceries", "dairy": "groceries",
    # transport
    "uber": "transport", "ola": "transport", "olacabs": "transport", "ola cabs": "transport",
    "rapido": "transport", "irctc": "transport",
    "metro": "transport", "redbus": "transport", "petrol": "transport", "fuel": "transport",
    "fastag": "transport", "indian oil": "transport", "hp petrol": "transport",
    # subscriptions
    "netflix": "subscriptions", "spotify": "subscriptions", "hotstar": "subscriptions",
    "prime": "subscriptions", "youtube premium": "subscriptions", "chatgpt": "subscriptions",
    "claude": "subscriptions", "icloud": "subscriptions", "google one": "subscriptions",
    # clothing / shopping
    "myntra": "clothing", "ajio": "clothing", "zudio": "clothing", "max fashion": "clothing",
    "westside": "clothing", "amazon": "shopping", "flipkart": "shopping", "meesho": "shopping",
    # education
    "udemy": "education", "coursera": "education", "college": "education",
    "university": "education", "stationery": "education", "xerox": "education",
    # entertainment
    "bookmyshow": "entertainment", "pvr": "entertainment", "inox": "entertainment",
    "steam": "entertainment", "playstation": "entertainment",
    # bills
    "airtel": "bills", "jio": "bills", "jiofiber": "bills", "vodafone": "bills", "vi recharge": "bills",
    "electricity": "bills", "bescom": "bills", "msedcl": "bills", "act fibernet": "bills",
    "broadband": "bills", "gas": "bills",
    # health
    "apollo": "health", "pharmacy": "health", "medplus": "health", "1mg": "health",
    "pharmeasy": "health", "clinic": "health", "hospital": "health",
}
PURPOSE_CATEGORIES = {
    "food": ("chai", "tea", "coffee", "lunch", "dinner", "breakfast", "snack", "snacks",
             "food", "pizza", "biryani", "momos", "juice", "maggi", "samosa", "meal"),
    "groceries": ("groceries", "grocery", "milk", "vegetables", "veggies", "fruits", "eggs",
                  "bread", "rice", "atta", "dal", "oil"),
    "transport": ("auto", "cab", "taxi", "bus", "train", "ticket", "fuel", "petrol", "parking", "toll"),
    "clothing": ("shirt", "tshirt", "t-shirt", "jeans", "shoes", "clothes", "kurta", "dress"),
    "education": ("book", "books", "course", "fees", "fee", "notes", "exam", "printout", "xerox"),
    "subscriptions": ("subscription", "membership", "plan renewal"),
    "entertainment": ("movie", "movies", "game", "games", "concert", "party"),
    "bills": ("recharge", "bill", "electricity", "wifi", "internet", "rent"),
    "health": ("medicine", "medicines", "tablets", "doctor", "gym"),
}

# ------------------------------------------------------------------ patterns
_NUM = r"\d[\d,]*(?:\.\d{1,2})?"
AMOUNT_RE = re.compile(
    rf"(?:₹|\brs\.?|\binr)\s*(?P<a>{_NUM})"
    rf"|(?P<b>{_NUM})\s*(?:₹|rs\b|rupees\b|inr\b|/-|bucks\b)",
    re.I,
)
MONEY_VERB = re.compile(r"\b(?:paid|spent|gave|sent|transferred|bought|got\s+charged|upi'?d?)\b", re.I)
BARE_AMOUNT_RE = re.compile(rf"\b(?P<c>{_NUM})\b(?!\s*(?:am|pm|:|min|mins|minutes|h|hr|hrs|hours?|days?|%|th|st|nd|rd))", re.I)
MERCHANT_RE = re.compile(
    r"\b(?:at|to|on|from|via|in)\s+(?P<m>[A-Za-z][\w&'\-]*(?:\s+[A-Za-z][\w&'\-]*){0,3}?)"
    r"(?=\s+(?:for|on|at|to|today|yesterday|tonight|this|via|using|with|and)\b|[,.;!]|$)",
    re.I,
)
PURPOSE_RE = re.compile(r"\bfor\s+(?P<p>[a-z][a-z ]{1,30}?)(?=\s+(?:at|to|on|from|via)\b|[,.;!]|$)", re.I)

TIME_RE = re.compile(
    r"\b(?:by|at|before|till|until|around|@)?\s*(?P<h>\d{1,2})(?::(?P<m>\d{2}))?\s*(?P<ap>am|pm)\b"
    r"|\b(?:by|at|before|till|until|around|@)\s*(?P<h2>\d{1,2}):(?P<m2>\d{2})\b",
    re.I,
)
WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
WEEKDAY_RE = re.compile(r"\b(?:(?:by|on|this|next|before)\s+)*(?P<next>next\s+)?(?P<d>mon|tue|tues|wed|thu|thur|thurs|fri|sat|sun)(?:day|nesday|sday|rsday|urday)?\b", re.I)
MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
DATE_RE = re.compile(
    r"\b(?:by|on|before)?\s*(?:(?P<d1>\d{1,2})(?:st|nd|rd|th)?\s+(?P<mo1>jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*"
    r"|(?P<mo2>jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\s+(?P<d2>\d{1,2})(?:st|nd|rd|th)?"
    r"|(?P<d3>\d{1,2})/(?P<mo3>\d{1,2})(?:/(?P<y3>\d{2,4}))?)\b",
    re.I,
)
REL_RE = re.compile(r"\bin\s+(?P<n>\d+|an?|half an)\s*(?P<u>min|mins|minutes|hour|hours|hr|hrs|day|days|week|weeks)\b", re.I)
EST_RE = re.compile(
    r"(?:~|about|around|takes?|for)?\s*\(?\s*(?P<n>\d+(?:\.\d)?)\s*(?P<u>min|mins|minutes|m|h|hr|hrs|hour|hours)\s*\)?(?=\W|$)",
    re.I,
)
DAY_WORDS = re.compile(
    r"\b(?:by\s+|before\s+|due\s+)?(?P<w>today|tonight|tomorrow|tmrw|tmr|day after tomorrow|"
    r"this evening|this morning|this afternoon|end of (?:the )?day|eod|this weekend|next week|end of (?:the )?week)\b",
    re.I,
)
SPLIT_RE = re.compile(r"(\s*(?:(?<!\d),|,(?!\d))\s*(?:and\s+|then\s+|also\s+)?|\s+and\s+(?:also\s+|then\s+)?|\s+then\s+|\s+also\s+)", re.I)


# -------------------------------------------------------------------- dates
def _at(day: datetime, t: time) -> datetime:
    return day.replace(hour=t.hour, minute=t.minute, second=0, microsecond=0)


def parse_due(text: str, now: datetime) -> tuple[datetime | None, str | None, str]:
    """Return (due, label, text-with-the-date-words-removed)."""
    rest = text
    day: datetime | None = None
    label_day: str | None = None
    default_t = time(23, 59)

    m = DAY_WORDS.search(rest)
    if m:
        w = m.group("w").lower()
        if w in ("today", "end of day", "end of the day", "eod"):
            day, label_day = now, "today"
        elif w == "tonight" or w == "this evening":
            day, label_day, default_t = now, "tonight" if w == "tonight" else "this evening", time(21, 0)
        elif w == "this morning":
            day, label_day, default_t = now, "this morning", time(12, 0)
        elif w == "this afternoon":
            day, label_day, default_t = now, "this afternoon", time(17, 0)
        elif w in ("tomorrow", "tmrw", "tmr"):
            day, label_day = now + timedelta(days=1), "tomorrow"
        elif w == "day after tomorrow":
            day, label_day = now + timedelta(days=2), "day after tomorrow"
        elif w == "this weekend":
            day = now + timedelta(days=(5 - now.weekday()) % 7)
            label_day = "this weekend"
        elif w in ("end of week", "end of the week"):
            day = now + timedelta(days=(6 - now.weekday()) % 7)
            label_day = "end of the week"
        elif w == "next week":
            day = now + timedelta(days=7 - now.weekday())
            label_day = "next week"
        rest = rest[:m.start()] + rest[m.end():]

    if day is None:
        m = WEEKDAY_RE.search(rest)
        if m:
            target = [w[:3] for w in WEEKDAYS].index(m.group("d").lower()[:3])
            ahead = (target - now.weekday()) % 7
            if ahead == 0 or m.group("next"):
                ahead = ahead or 7
                if m.group("next") and ahead < 7:
                    ahead += 7 if ahead <= 0 else 0
            day = now + timedelta(days=ahead)
            label_day = WEEKDAYS[target].capitalize()
            rest = rest[:m.start()] + rest[m.end():]

    if day is None:
        m = DATE_RE.search(rest)
        if m:
            try:
                if m.group("d3"):
                    d, mo = int(m.group("d3")), int(m.group("mo3"))
                    y = int(m.group("y3")) if m.group("y3") else now.year
                    y = y + 2000 if y < 100 else y
                else:
                    d = int(m.group("d1") or m.group("d2"))
                    mo = MONTHS.index((m.group("mo1") or m.group("mo2")).lower()[:3]) + 1
                    y = now.year
                cand = now.replace(year=y, month=mo, day=d)
                if cand.date() < now.date() and not m.group("y3"):
                    cand = cand.replace(year=y + 1)
                day, label_day = cand, cand.strftime("%d %b").lstrip("0")
                rest = rest[:m.start()] + rest[m.end():]
            except ValueError:
                pass

    if day is None:
        m = REL_RE.search(rest)
        if m:
            n_s = m.group("n").lower()
            n = 0.5 if n_s == "half an" else 1 if n_s in ("a", "an") else int(n_s)
            u = m.group("u").lower()
            delta = (timedelta(minutes=n) if u.startswith("min") else
                     timedelta(hours=n) if u.startswith("h") else
                     timedelta(weeks=n) if u.startswith("week") else timedelta(days=n))
            due = now + delta
            rest = rest[:m.start()] + rest[m.end():]
            return due.replace(second=0, microsecond=0), _label(due, now, None), _tidy(rest)

    t: time | None = None
    m = TIME_RE.search(rest)
    if m:
        if m.group("h"):
            h, mi, ap = int(m.group("h")), int(m.group("m") or 0), m.group("ap").lower()
            h = h % 12 + (12 if ap == "pm" else 0)
        else:
            h, mi = int(m.group("h2")), int(m.group("m2"))
        if h < 24 and mi < 60:
            t = time(h, mi)
            rest = rest[:m.start()] + rest[m.end():]

    if day is None and t is None:
        return None, None, _tidy(rest)
    if day is None:
        due = _at(now, t)
        if due < now:  # "by 5pm" said at 6pm means tomorrow
            due += timedelta(days=1)
        return due, _label(due, now, None), _tidy(rest)
    due = _at(day, t or default_t)
    return due, _label(due, now, label_day if t is None else None), _tidy(rest)


def _label(due: datetime, now: datetime, day_word: str | None) -> str:
    if day_word:
        return day_word
    clock = due.strftime("%I:%M %p").lstrip("0").lower()
    if due.date() == now.date():
        return f"today {clock}"
    if due.date() == (now + timedelta(days=1)).date():
        return f"tomorrow {clock}"
    return due.strftime("%a %d %b ") + clock


def _tidy(s: str) -> str:
    s = re.sub(r"\s+", " ", s)
    s = re.sub(r"\s+([,.;!?])", r"\1", s)
    s = re.sub(r"\b(?:by|on|at|before|due|till|until)\s*$", "", s.strip(), flags=re.I)
    return s.strip(" ,.;-")


# ---------------------------------------------------------------- splitting
def _anchor(part: str) -> bool:
    p = part.strip()
    first = p.split(" ", 1)[0].lower() if p else ""
    return bool(
        AMOUNT_RE.search(p) or (MONEY_VERB.search(p) and BARE_AMOUNT_RE.search(p))
        or first in TASK_VERBS or TASK_PREFIXES.match(p) or IDEA_START.match(p)
        or re.match(r"^(?:₹|rs\.?\s*)?\d", p, re.I)
    )


def split_items(text: str) -> list[str]:
    text = re.sub(r"\b(rs|inr)\.", r"\1", text, flags=re.I)
    segments = re.split(r"(?:\n+|(?<=[.!?;])\s+|\s*;\s*)", text)
    out: list[str] = []
    for seg in segments:
        seg = seg.strip(" .;\t")
        if not seg:
            continue
        if IDEA_START.match(seg):  # never chop an idea into pieces
            out.append(seg)
            continue
        pieces = SPLIT_RE.split(seg)
        parts, seps = pieces[0::2], pieces[1::2]
        current = parts[0]
        for sep, part in zip(seps, parts[1:]):
            if _anchor(part) and _anchor(current):
                out.append(current.strip())
                current = part
            else:
                current = current + sep + part
        out.append(current.strip())
    return [p for p in out if p]


# ------------------------------------------------------------- classifiers
def _amount(text: str) -> int | None:
    m = AMOUNT_RE.search(text)
    raw = (m.group("a") or m.group("b")) if m else None
    if raw is None and MONEY_VERB.search(text):
        m2 = BARE_AMOUNT_RE.search(text)
        raw = m2.group("c") if m2 else None
    if raw is None:
        # "240 Sharma Kirana" with no verb: a leading bare number is almost always money
        m3 = re.match(rf"^\s*(?P<c>{_NUM})\s+(?!am|pm|min|hour|hr)[A-Za-z]", text, re.I)
        raw = m3.group("c") if m3 else None
    if raw is None:
        return None
    return round(float(raw.replace(",", "")) * 100)


def _merchant(text: str) -> str | None:
    cleaned = AMOUNT_RE.sub(" ", text)
    for m in MERCHANT_RE.finditer(cleaned):
        cand = m.group("m").strip()
        if cand.lower() not in {"the", "a", "my", "it", "upi", "gpay", "phonepe", "paytm"}:
            return " ".join(w if w.isupper() else w[:1].upper() + w[1:] for w in cand.split())
    # "₹240 Sharma Kirana" / "240 swiggy"
    words = re.sub(rf"(?:₹|\brs\b|\binr\b|rupees|/-|{_NUM})", " ", cleaned, flags=re.I)
    words = MONEY_VERB.sub(" ", words)
    words = re.sub(r"\b(?:for|on|at|to|today|yesterday|tonight|i|me|my|the|a)\b", " ", words, flags=re.I)
    words = " ".join(words.split())
    if words and len(words.split()) <= 3:
        return " ".join(w[:1].upper() + w[1:] for w in words.split())
    return None


_MERCHANT_KEYS = sorted(MERCHANT_CATEGORIES.items(), key=lambda kv: -len(kv[0]))   # most specific first


def categorise(text: str, merchant: str | None,
               memory: Callable[[str], str | None] | None = None) -> tuple[str | None, float, str]:
    if merchant and memory:
        known = memory(merchant)
        if known:
            return known, 0.99, f'you told me "{merchant}" is {known}'
    low = text.lower()
    mlow = (merchant or "").lower()
    for key, cat in _MERCHANT_KEYS:
        # at the start of a word, and a whole word when short: "ola" isn't in "Coca Cola"
        if re.search(rf"\b{re.escape(key)}" + (r"\b" if len(key) <= 4 else ""), mlow):
            return cat, 0.95, f'"{merchant}" is a known {cat} merchant'
    for cat, words in PURPOSE_CATEGORIES.items():
        for w in words:
            if re.search(rf"\b{re.escape(w)}\b", low):
                return cat, 0.72, f'"{w}" suggests {cat}'
    for key, cat in MERCHANT_CATEGORIES.items():
        if re.search(rf"\b{re.escape(key)}\b", low):
            return cat, 0.8, f'"{key}" suggests {cat}'
    return None, 0.3, "no merchant or purpose it recognises yet"


def _estimate(text: str) -> tuple[int, str, str]:
    m = EST_RE.search(text)
    if m and (m.group(0).strip().startswith(("~", "(", "about", "around", "take", "for")) or "(" in text):
        n, u = float(m.group("n")), m.group("u").lower()
        mins = int(n * 60) if u.startswith("h") else int(n)
        return mins, "you said so", (text[:m.start()] + text[m.end():])
    kind = task_kind(text)
    for k, _words, mins in ESTIMATES:
        if k == kind:
            return mins, "from similar tasks", text
    return DEFAULT_ESTIMATE, "default guess", text


def task_kind(text: str) -> str:
    """Which kind of task this is, so estimates can be learned per kind."""
    low = text.lower()
    for kind, words, _mins in ESTIMATES:
        if any(re.search(rf"\b{w}", low) for w in words):
            return kind
    return "other"


def _priority(text: str, due: datetime | None, due_label: str | None, now: datetime) -> tuple[str, list[str]]:
    score, why = 0, []
    if due is not None:
        hours = (due - now).total_seconds() / 3600
        if hours <= 24:
            score += 2
            why.append(f"deadline {due_label}")
        elif hours <= 72:
            score += 1
            why.append(f"deadline {due_label}")
        else:
            why.append(f"due {due_label}")
    stakes = [w for w in HIGH_STAKES if re.search(rf"\b{w}\b", text, re.I)]
    if stakes:
        score += 2
        why.append(f'"{stakes[0]}" usually means stakes')
    if LOW_STAKES.search(text):
        score -= 2
        why.append("you sounded relaxed about it")
    prio = "high" if score >= 3 else "medium" if score >= 1 else "low"
    return prio, why


def _title(text: str) -> str:
    t = TASK_PREFIXES.sub("", text.strip())
    t = re.sub(r"^(?:and|also|then)\s+", "", t, flags=re.I)
    t = re.sub(r"\b(?:the)\s*$", "", t).strip(" ,.;-")
    return t[:1].upper() + t[1:] if t else text


def classify(part: str, now: datetime, memory: Callable[[str], str | None] | None = None) -> Item:
    p = part.strip()
    first = p.split(" ", 1)[0].lower()

    # Ideas first: they're kept word for word.
    if IDEA_START.match(p) or (IDEA_ANYWHERE.search(p) and first not in TASK_VERBS):
        verbatim = IDEA_START.sub("", p) or p
        return Item("idea", p, title=verbatim[:1].upper() + verbatim[1:],
                    reasons=["sounds like a new idea; saved word for word"])

    amount = _amount(p)
    future_task = (first in TASK_VERBS or TASK_PREFIXES.match(p)) and not MONEY_VERB.search(p)
    if amount is not None and not future_task:
        merchant = _merchant(p)
        cat, conf, why = categorise(p, merchant, memory)
        return Item("money", p, amount_paise=amount, merchant=merchant, category=cat,
                    confidence=conf, reasons=[why])

    if first in TASK_VERBS or TASK_PREFIXES.match(p) or TASK_ANYWHERE.search(p):
        due, label, rest = parse_due(p, now)
        est, est_why, rest = _estimate(rest)
        prio, why = _priority(p, due, label, now)
        why.append(f"about {est} min {est_why}")
        return Item("task", p, title=_title(rest), due=due, due_label=label,
                    priority=prio, est_min=est, task_kind=task_kind(p), reasons=why)

    # A date with no verb ("dentist friday 4pm") is still probably something to do.
    due, label, rest = parse_due(p, now)
    if due is not None:
        est, est_why, rest = _estimate(rest)
        prio, why = _priority(p, due, label, now)
        why.append(f"about {est} min {est_why}")
        return Item("task", p, title=_title(rest), due=due, due_label=label,
                    priority=prio, est_min=est, task_kind=task_kind(p), reasons=why)

    return Item("note", p, reasons=["no task, payment or idea found; kept as a note"])


def route(text: str, now: datetime, memory: Callable[[str], str | None] | None = None) -> list[Item]:
    return [classify(part, now, memory) for part in split_items(text)]
