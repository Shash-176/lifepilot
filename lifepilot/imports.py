"""Reading payments out of bank statements (CSV) and bank or UPI text messages.

Nothing here talks to a bank or a payment app. You hand over a file or a message you already have,
and this turns it into plain records. `finance.py` decides what is new and what it already knows.

Dates are read day first (20/12/2026), as Indian banks write them.
"""
from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, tzinfo
from decimal import Decimal, InvalidOperation

MONTHS = {m: i + 1 for i, m in enumerate(
    ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"))}
MAX_ROWS = 20_000


class ImportProblem(ValueError):
    """The file can't be read. The message is safe to show."""


@dataclass
class Record:
    """One payment made (debit) or money received (credit)."""
    direction: str                    # debit | credit
    amount_paise: int
    when: datetime
    day_only: bool                    # the source gave a date but no time
    merchant: str | None = None
    description: str = ""
    upi_ref: str | None = None
    account: str | None = None


@dataclass
class Statement:
    records: list[Record]
    skipped: int = 0                  # rows without a date or an amount (totals, opening balance…)
    warnings: list[str] = field(default_factory=list)


# ------------------------------------------------------------------ small parts
def parse_amount(text: str | None) -> Decimal | None:
    """'1,240.50', '₹ 240', '(240.00)', '-240', '240.00 Dr' -> a signed Decimal, or None."""
    if text is None:
        return None
    t = re.sub(r"(?i)(?:rs\.?|inr|₹|,|\s|dr\.?$|cr\.?$)", "", text.strip())
    negative = t.startswith("(") and t.endswith(")")
    t = t.strip("()")
    if not re.fullmatch(r"[+-]?\d+(?:\.\d+)?", t):
        return None
    try:
        value = Decimal(t)
    except InvalidOperation:          # pragma: no cover - the pattern already excludes it
        return None
    return -value if negative else value


_DATE = re.compile(
    r"(?P<y1>\d{4})[-/.](?P<m1>\d{1,2})[-/.](?P<d1>\d{1,2})"
    r"|(?P<d2>\d{1,2})[-/.](?P<m2>\d{1,2})[-/.](?P<y2>\d{4}|\d{2})(?!\d)"
    r"|(?P<d3>\d{1,2})[-/ ]?(?P<m3>jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*[-/ ,]*(?P<y3>\d{4}|\d{2})(?!\d)"
    r"|(?P<m4>jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+(?P<d4>\d{1,2}),?\s+(?P<y4>\d{4})", re.I)
_TIME = re.compile(r"(?<![\d:])(?P<h>\d{1,2}):(?P<m>\d{2})(?::(?P<s>\d{2}))?\s*(?P<ap>am|pm)?", re.I)


def parse_when(text: str | None, tz: tzinfo) -> tuple[datetime, bool] | None:
    """A date, with its time if there is one. Returns (moment, day_only). Day-only dates sit at noon."""
    m = _DATE.search(text or "")
    if not m:
        return None
    g = m.groupdict()
    n = next(i for i in "1234" if g[f"y{i}"])
    day, year = int(g[f"d{n}"]), int(g[f"y{n}"])
    month = MONTHS[g[f"m{n}"][:3].lower()] if n in "34" else int(g[f"m{n}"])
    if n == "2" and month > 12 >= day:          # 12/20/2026 can only be month first
        day, month = month, day
    year += 2000 if year < 100 else 0
    if not 2000 <= year <= 2100:
        return None
    t = _TIME.search(text, m.end())
    hour, minute, second = 12, 0, 0
    if t:
        hour, minute, second = int(t["h"]), int(t["m"]), int(t["s"] or 0)
        if t["ap"]:
            hour = hour % 12 + (12 if t["ap"].lower() == "pm" else 0)
    try:
        return datetime(year, month, day, hour, minute, second, tzinfo=tz), t is None
    except ValueError:
        return None


def find_ref(text: str) -> str | None:
    """The 12-digit UPI/IMPS reference, if the text has one."""
    for m in re.finditer(r"(?<!\d)\d{12}(?!\d)", text or ""):
        if set(m.group()) != {"0"}:
            return m.group()
    return None


_NOISE = {"upi", "dr", "cr", "p2m", "p2a", "p2p", "pos", "imps", "neft", "rtgs", "ach", "nach", "ecs", "txn", "ref",
          "payment", "paid", "pay", "transfer", "trf", "to", "by", "from", "debit", "credit", "card", "na", "null",
          "ecom", "pur", "purchase", "wdl", "tfr", "inb", "mob", "mmt", "bil", "onl", "upiout", "upiar", "ift",
          "ybl", "okaxis", "oksbi", "okicici", "okhdfcbank", "paytm", "ibl", "axl"}
_BANKS = {"sbin", "hdfc", "hdfcbank", "icic", "icici", "utib", "axis", "kkbk", "kotak", "punb", "barb", "cnrb", "yesb",
          "ioba", "idib", "ubin", "bkid", "idfb", "indb", "fdrl", "pytm", "airp", "ratn", "mahb", "ucba", "cbin",
          "sbi", "pnb", "yes bank", "axis bank", "icici bank", "hdfc bank", "state bank of india"}


def clean_merchant(text: str | None) -> str | None:
    """'SHARMA KIRANA  ' -> 'Sharma Kirana'; 'swiggy@ybl' -> 'Swiggy'; numbers and bank words -> None."""
    t = re.sub(r"\s+", " ", (text or "").strip(" .,*-:_/'\"")).strip()
    t = re.sub(r"(?i)^(?:vpa|m/s|mr|mrs|ms)\.?\s+", "", t)
    if "@" in t:
        t = re.sub(r"[._-]+", " ", t.split("@")[0]).strip()
    if len(re.sub(r"[^A-Za-z\u0900-\u0DFF]", "", t)) < 3 or len(re.findall(r"\d", t)) >= 6:
        return None
    if t.lower() in _BANKS or all(w in _NOISE | _BANKS for w in t.lower().split()):     # e.g. NEFT CR
        return None
    if t.isupper() or t.islower():
        t = " ".join(w.capitalize() for w in t.split(" "))
    return t[:60]


def merchant_from(description: str) -> str | None:
    """Who was paid, from a statement line such as UPI/DR/434512345678/SHARMA KIRANA/SBIN/sharma@ok/Payment."""
    d = re.sub(r"\s+", " ", description or "").strip()
    if re.search(r"(?i)\b(?:atm|cash)\b.*\b(?:wdl|withdrawal|cash)\b|\bnwd\b|\beaw\b", d):
        return "Cash withdrawal"
    if re.match(r"(?i)(?:upi|imps|neft|rtgs|ach|nach|mmt)\b", d) or d.count("/") >= 2:
        handle = None
        for part in re.split(r"[/]|-(?=\S)|(?<=\S)-", d):
            p = re.sub(r"(?i)^(?:ach|nach)?\s*d\s*-?\s*", "", part.strip()) if d[:3].lower() == "ach" else part.strip()
            if re.match(r"(?i)^payment (?:from|to|for)\b|^sent (?:from|using)\b|^upi (?:payment|txn)", p) \
                    or re.fullmatch(r"[A-Z]{4}0[A-Z0-9]{6}", p):
                continue
            if "@" in p:
                handle = handle or clean_merchant(p)
            elif clean_merchant(p):
                return clean_merchant(p)
        return handle
    d = re.sub(r"(?i)^(?:pos|ecom|vps|ips|pur(?:chase)?|debit card|card)\b[\s:/-]*", "", d)
    d = re.sub(r"(?<!\S)[\dXx*]{4,}(?!\S)", " ", d)       # card and reference numbers
    return clean_merchant(re.split(r"\s{2,}|/|\bRef\b", d.strip())[0])


# ------------------------------------------------------------------ statements
def _column(name: str) -> str | None:
    h = re.sub(r"[^a-z/ ]", " ", name.lower().replace("&", " "))
    h = re.sub(r"\s+", " ", h).strip()
    flat = h.replace(" ", "")
    if not h or "balance" in h:
        return None
    if flat in ("dr/cr", "cr/dr", "debit/credit", "credit/debit", "type", "transactiontype", "txntype", "drcr"):
        return "type"
    if h in ("status", "transaction status", "txn status"):
        return "status"
    if "withdrawal" in h or "debit" in h or h in ("dr", "dr amount", "paid out", "money out"):
        return "debit"
    if "deposit" in h or "credit" in h or h in ("cr", "cr amount", "paid in", "money in"):
        return "credit"
    if "value dat" in h or "value dt" in h:
        return "date2"
    if "date" in h or h in ("time", "completed time"):
        return "date"
    if "amount" in h or h == "amt":
        return "amount"
    if any(w in h for w in ("ref", "utr", "chq", "cheque")) or h in ("transaction id", "upi transaction id", "txn id"):
        return "ref"
    if h in ("merchant", "paid to", "to", "payee", "name", "merchant name", "to/from"):
        return "merchant"
    if any(w in h for w in ("narration", "description", "particulars", "remarks", "details", "note")):
        return "desc"
    return None


def _table(text: str) -> tuple[dict[str, int], list[list[str]]]:
    """Find the header row (banks put address lines above it) and the rows under it."""
    for delimiter in (",", "\t", ";", "|"):
        try:
            rows = list(csv.reader(io.StringIO(text, newline=""), delimiter=delimiter, skipinitialspace=True))
        except csv.Error:
            continue
        for i, row in enumerate(rows[:80]):
            cols: dict[str, int] = {}
            for j, name in enumerate(row):
                key = _column(name) if len(name) < 60 else None
                if key and key not in cols:
                    cols[key] = j
            if "date" not in cols and "date2" in cols:
                cols["date"] = cols.pop("date2")
            if "date" in cols and ("debit" in cols or "amount" in cols) and len(cols) >= 3:
                return cols, rows[i + 1:]
    raise ImportProblem("I couldn't find the column names in this file. It needs a date column and an amount "
                        "(or debit and credit) column.")


def decode(data: bytes) -> str:
    """File bytes to text, with a clear message for formats that aren't CSV."""
    if data[:4] == b"%PDF":
        raise ImportProblem("This is a PDF. Download the statement as CSV from your bank instead.")
    if data[:2] == b"PK" or data[:4] == b"\xd0\xcf\x11\xe0":
        raise ImportProblem("This is an Excel file. Open it and use Save As → CSV, then choose that file.")
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data.decode("utf-16", errors="replace")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")


def parse_statement(text: str, tz: tzinfo, *, account: str | None = None, now: datetime | None = None) -> Statement:
    """Read a bank, card or UPI-app export in CSV (or tab/semicolon separated) form."""
    cols, rows = _table(text)
    if len(rows) > MAX_ROWS:
        raise ImportProblem(f"That file has more than {MAX_ROWS:,} rows. Export a shorter period.")
    out = Statement([])

    def cell(row: list[str], key: str) -> str:
        j = cols.get(key)
        return row[j].strip() if j is not None and j < len(row) else ""

    signed = any((parse_amount(cell(r, "amount")) or 0) < 0 for r in rows)
    typed = "type" in cols or any(re.search(r"(?i)\b(?:dr|cr)\.?$", cell(r, "amount")) for r in rows)
    if "debit" not in cols and not signed and not typed:
        out.warnings.append("Nothing in this file says which rows are payments and which are money received, "
                            "so I'm treating every row as a payment.")
    for row in rows:
        if not any(c.strip() for c in row):
            continue
        when = parse_when(cell(row, "date"), tz)
        direction, amount = None, None
        if "debit" in cols:
            d, c = parse_amount(cell(row, "debit")), parse_amount(cell(row, "credit"))
            if d:
                direction, amount = "debit", abs(d)
            elif c:
                direction, amount = "credit", abs(c)
        else:
            a = parse_amount(cell(row, "amount"))
            if a:
                kind = (cell(row, "type") or cell(row, "amount")).lower()
                if re.search(r"\b(?:cr|credit|credited|received|deposit|refund)\b|cr\.?$", kind):
                    direction = "credit"
                elif re.search(r"\b(?:dr|debit|debited|paid|sent|withdrawal)\b|dr\.?$", kind):
                    direction = "debit"
                else:
                    direction = "credit" if signed and a > 0 else "debit"
                amount = abs(a)
        failed = re.search(r"(?i)fail|declin|revers|pending|cancel", cell(row, "status"))
        if when is None or not amount or failed or (now and when[0] > now + timedelta(days=1)):
            out.skipped += 1
            continue
        desc = re.sub(r"\s+", " ", cell(row, "desc") or cell(row, "merchant"))
        ref = find_ref(desc) if re.search(r"(?i)upi|imps", desc) else None
        ref = ref or find_ref(re.sub(r"^0+(?=\d{12}$)", "", cell(row, "ref").strip("'\" ")))
        out.records.append(Record(
            direction, int((amount * 100).to_integral_value()), when[0], when[1],
            merchant=clean_merchant(cell(row, "merchant")) or merchant_from(desc),
            description=desc[:200], upi_ref=ref, account=account))
    if not out.records:
        raise ImportProblem("I found the columns but no payments under them.")
    return out


# ------------------------------------------------------------------ text messages
_IGNORE = re.compile(
    r"\botp\b|one.?time.?password|will be (?:auto.?)?(?:debited|deducted)|to be debited|\brequest(?:ed|ing)?\b.{0,20}"
    r"(?:money|rs|inr|₹)|collect request|declin|\bfail|unsuccessful|payment due|\bdue (?:on|date|by)\b|"
    r"statement (?:is|for)|minimum (?:amount )?due|mandate.{0,40}(?:created|registered|set up)|"
    r"payment of .{0,30}received.{0,40}(?:credit )?card", re.I | re.S)
_DEBIT = re.compile(r"\b(?:debited|spent|sent|paid|withdrawn|purchase|deducted)\b", re.I)
_CREDIT = re.compile(r"\b(?:credited|received|deposited|refund(?:ed)?)\b", re.I)
_AMOUNT = re.compile(r"(?:\brs\.?|\binr|₹)\s*(\d[\d,]*(?:\.\d{1,2})?)", re.I)
_AMOUNT_BARE = re.compile(r"\b(?:debited|credited)\s+(?:by|for|with)\s+(\d[\d,]*(?:\.\d{1,2})?)", re.I)
_ACCOUNT = re.compile(r"(?:\ba/?c|\bacct|\baccount|\bcard)\b[^\d\n]{0,20}(\d{3,4})(?!\d)", re.I)
_END = r"(?=\s+(?:on|ref(?:no)?|upi|via|from|avl|info|not|dated|using|thru|through)\b|\s*[\n;,(]|\.(?:\s|$)|\s*$)"
_TO = re.compile(r"\b(?:trf to|to|at|towards)\s+(?:vpa\s+)?([A-Za-z0-9][^\n;,(]{1,50}?)" + _END, re.I)
_FROM = re.compile(r"\b(?:from|by)\s+(?:vpa\s+)?([A-Za-z0-9][^\n;,(]{1,50}?)" + _END, re.I)
_NOT_A_NAME = re.compile(r"^(?:a/?c|acct|account|your|you|block|report|dispute|stop|call|know|this|rs|inr|avoid|"
                         r"\w+ bank (?:a/?c|acct|card))\b|^\d+$", re.I)


def parse_sms(text: str, received: datetime) -> Record | None:
    """A debit or credit alert from a bank or UPI app, or None for anything else (OTPs, offers, bills due)."""
    if _IGNORE.search(text):
        return None
    d, c = _DEBIT.search(text), _CREDIT.search(text)
    if not d and not c:
        return None
    direction = "debit" if d and (not c or d.start() < c.start()) else "credit"
    m = _AMOUNT.search(text) or _AMOUNT_BARE.search(text)
    amount = parse_amount(m.group(1)) if m else None
    account = _ACCOUNT.search(text)
    ref = find_ref(text)
    if not amount or not (account or ref or "@" in text):      # offers talk about money too
        return None
    when, day_only = parse_when(text, received.tzinfo) or (received, False)
    if when.date() == received.date() and day_only:
        when, day_only = received, False                       # the message arrived as it happened
    if when > received + timedelta(days=1):
        when, day_only = received, False

    merchant = None
    path = re.search(r"UPI/(?:(?:P2[AM]|DR|CR)/)?\d{12}/([^/\n]+)", text, re.I)
    other = re.search(r";\s*([^;\n]{2,40}?)\s+credited\b", text, re.I)
    if path:
        merchant = clean_merchant(path.group(1))
    elif direction == "debit" and other:
        merchant = clean_merchant(other.group(1))
    for hit in (_TO if direction == "debit" else _FROM).finditer(text):
        if merchant:
            break
        if not _NOT_A_NAME.search(hit.group(1)):
            merchant = clean_merchant(hit.group(1))
    if merchant is None and re.search(r"\batm\b|withdrawn", text, re.I):
        merchant = "Cash withdrawal"
    kind = "Paid" if direction == "debit" else "Received"
    return Record(direction, int((amount * 100).to_integral_value()), when, day_only, merchant=merchant,
                  description=f"{kind}{(' to ' if direction == 'debit' else ' from ') + merchant if merchant else ''}"
                              " (bank message)",
                  upi_ref=ref, account=account.group(1) if account else None)
