"""A free, offline capture router built from plain rules.

It splits a brain dump into items and classifies each one as a task, a payment,
an idea or a note, pulling out due dates, amounts, merchants and estimates.
The LLM routers produce exactly the same `Item`s; this one is the fallback that
always works, even with no internet and no API key.
"""
from __future__ import annotations

import re
from datetime import datetime
from typing import Callable

from .schema import Item
from .when import day_only, parse_due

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
    r"^(?:(?:(?:i|we)(?:'ve|\s+have)?\s+)?(?:need|have|got)\s+to|(?:(?:i|we)\s+)?(?:gotta|must|should)|remind\s+me\s+to|"
    r"(?:i\s+)?(?:don'?t|mustn'?t|can'?t)\s+forget\s+to|todo:?|to\s*do:?|task:?|remember\s+to|pls|please)\s+",
    re.I,
)
TASK_ANYWHERE = re.compile(r"\b(?:need to|have to|has to|must|remind me|deadline|due)\b", re.I)

IDEA_START = re.compile(
    r"^(?:(?:(?:here(?:'s| is)|(?:i(?:'ve| have)?\s+)?(?:just\s+)?(?:got|had|have))\s+)?"
    r"(?:(?:an?|another|one(?:\s+more)?)\s+(?:\w+\s+){0,2}|(?:new|random|quick)\s+)?ideas?(?:\s+(?:for|about|is(?:\s+to)?|to))?|"
    r"shower\s+thought|thought|concept|what\s+if|imagine|maybe\s+(?:i|we)\s+could|"
    r"how\s+about|it\s+would\s+be\s+(?:cool|nice|fun))\b[:\-,]?\s*",
    re.I,
)
IDEA_ANYWHERE = re.compile(
    r"\b(?:would be (?:cool|nice|awesome|fun)|app that|someone should|i could build|side project|"
    r"(?:startup|business|app|project|product|gift|blog|video|story) ideas?)\b", re.I)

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

EST_RE = re.compile(
    r"(?:~|about|around|takes?|for)?\s*\(?\s*(?P<n>\d+(?:\.\d)?)\s*(?P<u>min|mins|minutes|m|h|hr|hrs|hour|hours)\s*\)?(?=\W|$)",
    re.I,
)
SPLIT_RE = re.compile(r"(\s*(?:(?<!\d),|,(?!\d))\s*(?:and\s+|then\s+|also\s+)?|\s+and\s+(?:also\s+|then\s+)?|\s+then\s+|\s+also\s+)", re.I)

# What comes before a thing without being part of it: "- ", "2. ", "ok so um", "one more thing:".
_BULLET = re.compile(r"^[ \t]*(?:[-*•‣▪◦–—]|\d{1,2}[.)]|\(\d{1,2}\)|\[ ?\])[ \t]+(?:\[ ?\][ \t]+)?", re.M)
_OPENING = re.compile(
    r"^(?:(?:ok|okay|alright|all right|so|um+|uh+|hmm+|oh|and|also|then)\b(?![-'])[\s,.:…]*|"
    r"(?:well|right|plus|but|next|first(?:ly| of all)?|second(?:ly)?|third(?:ly)?|finally|last(?:ly)?|(?:one|another|last)(?: more| last)? thing)\b"
    r"(?:\s*[,:…]\s*|\s+(?=i\b|i'|there's|an? \w*\s?idea|remind me)))+", re.I)
# Their own next sentence, even with only a comma before it.
_THEIR_OWN = re.compile(r"^(?:(?:i|we)(?:'ve| have)? (?:need|got|have|must|should|paid|spent|gave|bought)\b|remind me\b|(?:paid|spent)\b)", re.I)
# What says more about the thing before it: "after class, …", "…, which was too much".
_SETTING = re.compile(r"^(?:after|before|on|at|in|by|for|when|while|if|once|as|from|with|during|until|because|since)\b", re.I)
_MORE = re.compile(r"^(?:for|at|to|from|via|with|using|by|because|which|that|who|he|she|they|it|its|it's|so|but|as|including|like|"
                   r"not|incl)\b", re.I)
_CLAUSE = re.compile(r"\b(?:that|where|i|i'm|we|is|are|was|were|should|could|would|has|have|needs?)\b", re.I)
_ONLY_WHEN = re.compile(r"\b(?:yesterday|today|tonight|earlier|just now|now|last|this|the|on|at|in|by|and|morning|afternoon|evening|night|"
                        r"week|month)\b|[\W\d]", re.I)


# ---------------------------------------------------------------- splitting
def _idea(part: str) -> bool:
    return bool(IDEA_START.match(part) or IDEA_ANYWHERE.search(part) and part.split(" ", 1)[0].lower() not in TASK_VERBS)


def _paid(part: str) -> bool:
    return bool(AMOUNT_RE.search(part) or MONEY_VERB.search(part) and BARE_AMOUNT_RE.search(part))


def _anchor(part: str) -> bool:
    p = part.strip()
    first = p.split(" ", 1)[0].lower() if p else ""
    return bool(
        _paid(p) or first in TASK_VERBS or TASK_PREFIXES.match(p) or _idea(p)
        or re.match(r"^(?:₹|rs\.?\s*)?\d", p, re.I)
    )


def _apart(current: str, sep: str, part: str) -> bool:
    """Whether this piece is the next thing, and not more of the one before."""
    if _idea(current):                                       # an idea is kept in their words, whole
        return IDEA_START.match(part) is not None or _THEIR_OWN.match(part) is not None
    if _anchor(part):
        if _anchor(current):
            return True
        new = _idea(part) or TASK_PREFIXES.match(part) or _paid(part) and MERCHANT_RE.search(part)
        return bool(new) and not _SETTING.match(current) and _ONLY_WHEN.sub("", current) != ""
    if not _paid(current) or _MORE.match(part):
        return False
    words, clause = len(part.split()), _CLAUSE.search(part) is not None
    if "," not in sep:                                       # "bread and a packet of milk" is one payment
        return words >= 6 and clause
    return words >= 4 and (clause or not any(re.search(rf"\b{re.escape(w)}\b", part.lower())
                                             for of in PURPOSE_CATEGORIES.values() for w in of))


def split_items(text: str) -> list[str]:
    """The things in a brain dump, each in the words it was said in. What fits nothing stays a piece of its own, so that
    it's kept and shows in the answer."""
    lines = re.sub(r"\b(rs|inr)\.", r"\1", _BULLET.sub("", text), flags=re.I)
    out: list[str] = []
    for seg in re.split(r"(?:\n+|(?<=[.!?;])\s+|\s*;\s*)", lines):
        pieces = SPLIT_RE.split(_OPENING.sub("", seg.strip(" .;\t")))
        parts, seps = pieces[0::2], pieces[1::2]
        current = parts[0]
        for sep, part in zip(seps, parts[1:]):
            part = _OPENING.sub("", part)
            if part and _apart(current, sep, part):
                out.append(current.strip())
                current = part
            else:
                current = current + sep + part
        out.append(current.strip())
    return [p for p in out if p] or [text.strip()]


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


_NOBODY = frozenset("the a my it upi gpay phonepe paytm cash card total advance full today yesterday tonight "
                    "monday tuesday wednesday thursday friday saturday sunday".split())


def _merchant(text: str) -> str | None:
    cleaned = AMOUNT_RE.sub(" ", text)
    for m in MERCHANT_RE.finditer(cleaned):
        cand = m.group("m").strip()
        if cand.lower() not in _NOBODY:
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


# What happens at a time by itself, and what you do about it. "Dentist at 4" is an appointment; "book the dentist by 4",
# "prepare for the interview at 5" and "essay at 5" are work to be done by then.
_EVENT = re.compile(
    r"\b(?:appointment|meeting|meet-?up|stand-?up|class|lecture|lab|tutorial|seminar|webinar|workshop|session|interview|"
    r"exam|viva|flight|train|bus|movie|film|play|concert|show|match|game|party|wedding|reception|ceremony|puja|pooja|"
    r"breakfast|brunch|lunch|dinner|date|dentist|doctor|dr|physio|therapy|check-?up|haircut|salon|gym|yoga|visit|"
    r"reservation|(?:phone |video )?call with)\b", re.I)
_GOING = {"meet", "visit", "attend", "go", "leave", "catch", "join", "board", "see", "pick"}
_BY = re.compile(r"\b(?:by|before|until|till|due|deadline|latest)\b", re.I)


def happens_then(text: str, due: datetime | None) -> bool:
    """Whether this is something that happens at its time, and not something to be done by then."""
    if due is None or day_only(due) or _BY.search(text):
        return False
    words = TASK_PREFIXES.sub("", text.strip()).lower()
    first = words.split(" ", 1)[0]
    return first in _GOING or bool(_EVENT.search(words)) and (first not in TASK_VERBS or words.startswith("call with"))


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
    t = re.sub(r"(?:\bthe|\s+(?:is|are|was))\s*$", "", t).strip(" ,.;-")
    return t[:1].upper() + t[1:] if t else text


def classify(part: str, now: datetime, memory: Callable[[str], str | None] | None = None) -> Item:
    p = part.strip()
    first = p.split(" ", 1)[0].lower()

    # Ideas first: they're kept word for word.
    if _idea(p):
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
                    priority=prio, est_min=est, task_kind=task_kind(p), fixed=happens_then(p, due), reasons=why)

    # A date with no verb ("dentist friday 4pm") is still probably something to do.
    due, label, rest = parse_due(p, now)
    if due is not None:
        est, est_why, rest = _estimate(rest)
        prio, why = _priority(p, due, label, now)
        why.append(f"about {est} min {est_why}")
        return Item("task", p, title=_title(rest), due=due, due_label=label,
                    priority=prio, est_min=est, task_kind=task_kind(p), fixed=happens_then(p, due), reasons=why)

    return Item("note", p, reasons=["no task, payment or idea found; kept as a note"])


def route(text: str, now: datetime, memory: Callable[[str], str | None] | None = None) -> list[Item]:
    return [classify(part, now, memory) for part in split_items(text)]
