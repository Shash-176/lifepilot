"""Finance: budgets, imports and what your spending is telling you.

`agents/money.py` records payments. This builds on it:

* **Feeds**: bank statements (CSV) and bank messages, read by `imports.py`. The same payment arriving twice
  (you said it, the bank texted it, the statement lists it) is one payment.
* **Budgets**: a monthly limit per category or for everything, with one alert at 80% and one at 100%.
* **Insights**: recurring payments, unusual ones, small ones that add up, this month against the last.

Nothing here moves money or talks to a bank. Everything is an event, so it can be traced and undone.
"""
from __future__ import annotations

import calendar
import hashlib
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from statistics import median
from typing import TYPE_CHECKING, Any

from .agents.money import rupees
from .imports import ImportProblem, Record, decode, parse_sms, parse_statement
from .ledger import feed_family, normalise_merchant
from .router.rules import categorise
from .router.schema import CATEGORIES, Item

if TYPE_CHECKING:  # pragma: no cover
    from .core import LifePilot

EVERYTHING = "everything"                 # the budget over all spending
WARN_AT = 80                              # percent
CASH = "Cash withdrawal"
# rhythm: shortest gap, longest gap (days), payments needed to call it one
PERIODS = {"weekly": (6, 8, 4), "monthly": (26, 35, 3), "quarterly": (85, 97, 3), "yearly": (350, 380, 2)}
PER_MONTH = {"weekly": 52 / 12, "monthly": 1, "quarterly": 1 / 3, "yearly": 1 / 12}


@dataclass
class Recurring:
    merchant: str
    category: str | None
    every: str                            # weekly | monthly | quarterly | yearly
    amount_paise: int                     # the latest one
    previous_paise: int | None            # the one before, when the price changed
    last: datetime
    next: datetime

    @property
    def monthly_paise(self) -> int:
        return round(self.amount_paise * PER_MONTH[self.every])


class _DryRun(Exception):
    """Raised inside a batch to take back everything a preview wrote."""


def month_bounds(now: datetime, month: str | None = None) -> tuple[datetime, datetime]:
    """First moment of a month and of the next one. `month` is YYYY-MM; default the current one."""
    start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    if month:
        try:
            year, mon = (int(x) for x in month.split("-"))
            start = start.replace(year=year, month=mon)
        except ValueError as exc:
            raise ValueError("month looks like 2026-12") from exc
    return start, add_months(start, 1)


def add_months(d: datetime, n: int) -> datetime:
    y, m = divmod(d.month - 1 + n, 12)
    year, month = d.year + y, m + 1
    return d.replace(year=year, month=month, day=min(d.day, calendar.monthrange(year, month)[1]))


def _iso(d: datetime) -> str:
    return d.isoformat(timespec="seconds")


def _budget_name(category: str) -> str:
    return "monthly budget" if category == EVERYTHING else f"{category} budget"


class Finance:
    def __init__(self, lp: "LifePilot"):
        self.lp = lp
        self.ledger = lp.ledger
        self.money = lp.money

    # ------------------------------------------------------------------ feeds
    def add(self, r: Record, *, source: str, now: datetime, cause: int | None = None,
            key: str | None = None, import_id: int | None = None) -> str:
        """Take in one record. Returns new | duplicate | maybe (logged, but it may be one you already have)
        | income | own (money between your own accounts)."""
        if r.direction == "credit":
            return self._income(r, source=source, now=now, cause=cause, key=key, import_id=import_id)
        category, conf, why = categorise(r.merchant or "", r.merchant, self.ledger.merchant_category)
        if r.merchant == CASH and category is None:
            category, conf, why = "other", 0.7, "cash taken out"
        item = Item("money", r.description or f"paid {r.merchant or 'someone'}", amount_paise=r.amount_paise,
                    merchant=r.merchant, category=category, confidence=conf, reasons=[why])
        own = r.upi_ref and self.ledger.one("SELECT id FROM income WHERE upi_ref=?", r.upi_ref)
        eid, new = self.money.log(item, now, source=source, upi_ref=r.upi_ref, account=r.account, when=r.when,
                                  day_only=r.day_only, key=key, import_id=import_id, cause=cause)
        if not new:
            return "duplicate"
        if own:
            self.exclude(eid, "between your own accounts", now, actor="money", cause=cause)
            return "own"
        return "maybe" if self.ledger.one("SELECT maybe_of FROM transactions WHERE id=?", eid)["maybe_of"] else "new"

    def _income(self, r: Record, *, source: str, now: datetime, cause: int | None, key: str | None,
                import_id: int | None) -> str:
        known = (key and self.ledger.one("SELECT id FROM income WHERE key=?", key)) \
            or (r.upi_ref and self.ledger.one("SELECT id FROM income WHERE upi_ref=?", r.upi_ref))
        if not known:
            for c in self.ledger.query("SELECT * FROM income WHERE amount_paise=? AND substr(ts,1,10) BETWEEN ? AND ?",
                                       r.amount_paise, (r.when - timedelta(days=1)).date().isoformat(),
                                       (r.when + timedelta(days=1)).date().isoformat()):
                if feed_family(c["source"]) != feed_family(source) and not (c["upi_ref"] and r.upi_ref):
                    known = c
                    break
        if known:
            return "duplicate"
        eid = self.ledger.record("income.logged", "money", {
            "amount_paise": r.amount_paise, "from": r.merchant, "source": source, "upi_ref": r.upi_ref,
            "account": r.account, "when": _iso(r.when), "note": r.description, "key": key, "import": import_id},
            ts=now, cause=cause)
        paid = r.upi_ref and self.ledger.one("SELECT id FROM transactions WHERE upi_ref=? AND excluded IS NULL",
                                             r.upi_ref)
        if paid:      # the same reference left one account and reached another, or was sent back
            self.exclude(paid["id"], "between your own accounts", now, actor="money", cause=eid)
            return "own"
        return "income"

    def import_statement(self, data: bytes | str, *, name: str = "statement", account: str = "",
                         dry_run: bool = False, now: datetime | None = None, actor: str = "user") -> dict[str, Any]:
        """Import a CSV statement. All of it or none of it. With dry_run, says what would happen."""
        now = now or self.lp.now()
        text = decode(data) if isinstance(data, bytes) else data
        account = " ".join(account.split())[:40] or "statement"
        st = parse_statement(text, self.lp.s.timezone, account=account, now=now)
        counts: Counter[str] = Counter()
        spent = income = 0
        result: dict[str, Any] = {}
        try:
            with self.ledger.batch():
                iid = self.ledger.record("statement.imported", actor, {
                    "name": name[:120], "account": account, "rows": len(st.records)}, ts=now)
                nth: Counter[tuple] = Counter()
                for r in st.records:
                    row = (account.lower(), _iso(r.when), r.direction, r.amount_paise, r.description, r.upi_ref)
                    nth[row] += 1         # two identical rows in one file are two payments
                    key = hashlib.sha256(repr((*row, nth[row])).encode()).hexdigest()[:24]
                    got = self.add(r, source=f"statement:{account}", now=now, cause=iid, key=key, import_id=iid)
                    counts[got] += 1
                    if got in ("new", "maybe"):
                        spent += r.amount_paise
                    elif got == "income":
                        income += r.amount_paise
                days = [r.when for r in st.records]
                result = {"import_id": None if dry_run else iid, "dry_run": dry_run, "rows": len(st.records),
                          "new": counts["new"] + counts["maybe"], "duplicates": counts["duplicate"],
                          "maybe": counts["maybe"], "income": counts["income"], "own": counts["own"],
                          "skipped": st.skipped, "warnings": st.warnings, "spent_paise": spent,
                          "income_paise": income, "from": min(days).date().isoformat(),
                          "to": max(days).date().isoformat(),
                          "sample": [{"date": r.when.date().isoformat(), "merchant": r.merchant or r.description,
                                      "amount_paise": r.amount_paise, "direction": r.direction}
                                     for r in st.records[:5]]}
                if dry_run:
                    raise _DryRun
        except _DryRun:
            pass
        return result

    def undo_import(self, import_id: int, now: datetime | None = None, actor: str = "user") -> int:
        """Take back an import. Payments another feed also reported stay. Returns payments removed."""
        if not self.ledger.one("SELECT id FROM statements WHERE id=? AND undone IS NULL", import_id):
            raise ValueError(f"there's no import #{import_id} to undo")
        count = "SELECT COUNT(*) AS n FROM transactions"
        before = self.ledger.one(count)["n"]
        self.ledger.record("statement.undone", actor, {"import": import_id}, ts=now or self.lp.now())
        return before - self.ledger.one(count)["n"]

    def add_sms(self, text: str, received: datetime, *, now: datetime | None = None) -> str:
        """One bank message. Only the payment is kept, never the message. Returns `add`'s answer, or ignored."""
        r = parse_sms(text, received)
        if r is None:
            return "ignored"
        # The same message sent again (the phone retrying, or catching up on its inbox) is one payment.
        # Two identical card alerts a few minutes apart are two: the minute it arrived is in the key.
        minute = received.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M")
        key = "sms:" + hashlib.sha256(f"{minute}|{' '.join(text.split())}".encode()).hexdigest()[:24]
        return self.add(r, source="sms", now=now or self.lp.now(), key=key)

    @staticmethod
    def is_payment(text: str, now: datetime) -> bool:
        """Whether this is a bank's message about a payment."""
        return parse_sms(text, now) is not None

    def handed(self, text: str, now: datetime, *, cause: int | None = None) -> str:
        """Count the payment in a bank's message that you shared yourself, and say what became of it."""
        r = parse_sms(text, now)
        assert r is not None, "ask is_payment first"
        amount = rupees(r.amount_paise)
        how = self.add(r, source="sms", now=now, cause=cause)
        if how == "own":
            return f"That's {amount} between your own accounts, so it doesn't count as spending."
        if r.direction == "credit":
            what = f"{amount}{f' from {r.merchant}' if r.merchant else ''}"
            return f"I have that one already: {what}." if how == "duplicate" else (
                f"Noted: {what} came in, going by this text. If you weren't expecting it, look in your bank's app before you "
                "send anything back. Fake ones are common.")
        what = f"{amount}{f' to {r.merchant}' if r.merchant else ''}"
        if how == "duplicate":
            return f"I have that one already: {what}."
        category = self.ledger.one("SELECT category FROM transactions ORDER BY id DESC LIMIT 1")["category"]
        said = f"Counted: {what}{f', under {category}' if category else '. What was it for?'}"
        said = said if said.endswith("?") else said + "."
        return said + (" It may be the same as one I have already, so the Money page asks." if how == "maybe" else "")

    # ------------------------------------------------------------------ corrections
    def _txn(self, txn_id: int):
        t = self.ledger.one("SELECT * FROM transactions WHERE id=?", txn_id)
        if t is None:
            raise ValueError(f"there's no payment #{txn_id}")
        return t

    def exclude(self, txn_id: int, reason: str, now: datetime, *, actor: str = "user",
                cause: int | None = None) -> None:
        """Keep a payment in the history but out of the totals."""
        self._txn(txn_id)
        self.ledger.record("txn.excluded", actor, {"txn": txn_id, "reason": reason}, ts=now, cause=cause)

    def include(self, txn_id: int, now: datetime, *, actor: str = "user", cause: int | None = None) -> None:
        self._txn(txn_id)
        self.ledger.record("txn.included", actor, {"txn": txn_id}, ts=now, cause=cause)

    def same_payment(self, txn_id: int, same: bool, now: datetime, *, actor: str = "user",
                     cause: int | None = None) -> None:
        """Answer "is this the same payment?" for one that was marked as a possible duplicate."""
        t = self._txn(txn_id)
        if t["maybe_of"] is None:
            raise ValueError(f"payment #{txn_id} isn't waiting for that question")
        self.ledger.record("txn.merged" if same else "txn.distinct", actor,
                           {"txn": txn_id, "of": t["maybe_of"]}, ts=now, cause=cause)

    # ------------------------------------------------------------------ budgets
    def set_budget(self, category: str, amount_paise: int, now: datetime, *, actor: str = "user",
                   cause: int | None = None) -> None:
        if category != EVERYTHING and category not in CATEGORIES:
            raise ValueError(f"pick {EVERYTHING} or one of {', '.join(CATEGORIES)}")
        if amount_paise <= 0:
            raise ValueError("a budget is more than zero")
        self.ledger.record("budget.set", actor, {"category": category, "monthly_paise": amount_paise},
                           ts=now, cause=cause)

    def clear_budget(self, category: str, now: datetime, *, actor: str = "user", cause: int | None = None) -> None:
        if not self.ledger.one("SELECT 1 FROM budgets WHERE category=?", category):
            raise ValueError(f"there's no budget for {category}")
        self.ledger.record("budget.cleared", actor, {"category": category}, ts=now, cause=cause)

    def budgets(self, now: datetime, month: str | None = None) -> list[dict[str, Any]]:
        rows = self.ledger.query("SELECT * FROM budgets ORDER BY category<>?, category", EVERYTHING)
        if not rows:
            return []
        start, end = month_bounds(now, month)
        summ = self.money.summary(start, end)
        days_left = (end.date() - now.date()).days if start <= now < end else 0      # counts today
        out = []
        for b in rows:
            limit = b["monthly_paise"]
            spent = summ["total_paise"] if b["category"] == EVERYTHING else summ["by_category"].get(b["category"], 0)
            out.append({"category": b["category"], "limit_paise": limit, "spent_paise": spent,
                        "left_paise": limit - spent, "percent": spent * 100 // limit, "days_left": days_left,
                        "per_day_paise": max(limit - spent, 0) // days_left if days_left else 0})
        return out

    def alerts(self, now: datetime) -> list[tuple[str, str, str]]:
        """Budget alerts due now as (rung, text, why): one at 80% and one at 100%, per budget and month.
        They wait for quiet hours to end. Changing a budget starts it afresh."""
        if self.lp.s.in_quiet_hours(now.time()):
            return []
        over = [b for b in self.budgets(now) if b["percent"] >= WARN_AT]
        if not over:
            return []
        month = now.strftime("%Y-%m")
        told = {(e.payload["category"], e.payload["limit_paise"], e.payload["level"])
                for e in self.ledger.events("budget.alerted", since=_iso(month_bounds(now)[0]))
                if e.payload["month"] == month}
        out = []
        for b in over:
            level = 100 if b["percent"] >= 100 else WARN_AT
            if any((b["category"], b["limit_paise"], seen) in told for seen in (level, 100)):
                continue
            self.ledger.record("budget.alerted", "money", {
                "category": b["category"], "month": month, "limit_paise": b["limit_paise"], "level": level}, ts=now)
            what = f"your {_budget_name(b['category'])}"
            days = f"{b['days_left']} day{'s' if b['days_left'] != 1 else ''} left this month"
            if b["left_paise"] < 0:
                text = f"💸 You're {rupees(-b['left_paise'])} over {what} of {rupees(b['limit_paise'])}, with {days}."
            elif level == 100:
                text = f"💸 You've used all of {what} of {rupees(b['limit_paise'])}, with {days}."
            else:
                rest = f"the last {b['days_left']} days of the month" if b["days_left"] != 1 else "the last day of the month"
                text = (f"💸 You've used {b['percent']}% of {what}. {rupees(b['left_paise'])} is left for {rest}"
                        + (f", about {rupees(b['per_day_paise'] // 100 * 100)} a day." if b["days_left"] != 1 else "."))
            out.append(("banner" if level == 100 else "chime", text,
                        f"{rupees(b['spent_paise'])} of {rupees(b['limit_paise'])} spent"))
        return out

    # ------------------------------------------------------------------ insights
    def _history(self, until: datetime, days: int) -> list:
        return self.ledger.query("SELECT * FROM transactions WHERE excluded IS NULL AND ts>=? AND ts<? ORDER BY ts, id",
                                 _iso(until - timedelta(days=days)), _iso(until))

    def recurring(self, now: datetime) -> list[Recurring]:
        """Payments that repeat on a rhythm for about the same amount and are still going."""
        by_merchant: dict[str, list] = defaultdict(list)
        for t in self._history(now + timedelta(seconds=1), 800):
            if t["merchant"] and t["merchant"] != CASH:
                by_merchant[normalise_merchant(t["merchant"])].append(t)
        out = []
        for rows in by_merchant.values():
            last = rows[-1]["amount_paise"]
            near = [t for t in rows if 0.8 * last <= t["amount_paise"] <= 1.25 * last]
            hit = self._rhythm(rows, now) or (self._rhythm(near, now) if len(near) < len(rows) else None)
            if hit:
                out.append(hit)
        return sorted(out, key=lambda r: r.next)

    @staticmethod
    def _rhythm(rows: list, now: datetime) -> Recurring | None:
        rows = list({t["ts"][:10]: t for t in rows}.values())      # one a day is enough
        amounts = [t["amount_paise"] for t in rows]
        if len(rows) < 2 or max(amounts) > 1.6 * min(amounts):
            return None
        days = [datetime.fromisoformat(t["ts"]) for t in rows]
        gaps = [(b.date() - a.date()).days for a, b in zip(days, days[1:])]
        last = rows[-1]
        for every, (shortest, longest, least) in PERIODS.items():
            if every == "monthly" and last["category"] in ("subscriptions", "bills"):
                least = 2
            if len(rows) < least or not all(shortest <= g <= longest for g in gaps):
                continue
            months = {"monthly": 1, "quarterly": 3, "yearly": 12}.get(every)
            nxt = add_months(days[-1], months) if months else days[-1] + timedelta(days=round(median(gaps)))
            if now > nxt + timedelta(days=max(5, longest // 4)):   # it stopped
                return None
            changed = abs(amounts[-1] - amounts[-2]) > 0.02 * amounts[-2]
            return Recurring(last["merchant"], last["category"], every, amounts[-1],
                             amounts[-2] if changed else None, days[-1], nxt)
        return None

    def unusual(self, start: datetime, end: datetime) -> list[dict[str, Any]]:
        """Payments that stand out from your own history, and possible double charges. Newest first."""
        merchants: dict[str, list[int]] = defaultdict(list)
        categories: dict[str, list[int]] = defaultdict(list)
        latest: dict[tuple[str, int], Any] = {}
        out = []
        for t in self._history(end, 400):
            amt, who, cat = t["amount_paise"], normalise_merchant(t["merchant"] or ""), t["category"]
            at, why = datetime.fromisoformat(t["ts"]), None
            if who:
                twin = latest.get((who, amt))
                if twin and not t["day_only"] and not twin["day_only"] \
                        and at - datetime.fromisoformat(twin["ts"]) <= timedelta(minutes=10):
                    why = f"the same amount went to {t['merchant']} twice within 10 minutes"
                latest[(who, amt)] = t
                if not why and amt >= 50_000 and len(merchants[who]) >= 4 and amt >= 3 * median(merchants[who]):
                    why = f"about {amt / median(merchants[who]):.0f} times your usual at {t['merchant']}"
                merchants[who].append(amt)
            if cat:
                if not why and cat != "other" and amt >= 100_000 and len(categories[cat]) >= 8 \
                        and amt >= 4 * median(categories[cat]):
                    why = f"about {amt / median(categories[cat]):.0f} times your usual {cat} payment"
                categories[cat].append(amt)
            if why and at >= start:
                out.append({"txn_id": t["id"], "amount_paise": amt, "merchant": t["merchant"], "ts": t["ts"],
                            "why": why})
        return out[::-1]

    def adds_up(self, start: datetime, end: datetime) -> list[dict[str, Any]]:
        """Small payments to one place (₹300 or less on average) that come to ₹300 or more."""
        rows = self.ledger.query(
            "SELECT merchant, COUNT(*) AS n, SUM(amount_paise) AS total FROM transactions "
            "WHERE excluded IS NULL AND merchant IS NOT NULL AND ts>=? AND ts<? GROUP BY lower(merchant) "
            "HAVING n>=5 AND total>=30000 AND total/n<=30000 ORDER BY total DESC LIMIT 3", _iso(start), _iso(end))
        return [{"merchant": r["merchant"], "count": r["n"], "total_paise": r["total"]} for r in rows]

    def compare(self, now: datetime) -> dict[str, Any]:
        """This month so far against the same days of last month, and where the month is heading."""
        start, end = month_bounds(now)
        prev = add_months(start, -1)
        this = self.money.summary(start, now + timedelta(seconds=1))
        last = self.money.summary(prev, min(prev + (now - start) + timedelta(seconds=1), start))
        diff = {c: this["by_category"].get(c, 0) - last["by_category"].get(c, 0)
                for c in {*this["by_category"], *last["by_category"]}}
        top, rise = max(diff.items(), key=lambda kv: kv[1], default=(None, 0))
        gone = (now - start).total_seconds() / (end - start).total_seconds()
        return {"spent_paise": this["total_paise"], "last_paise": last["total_paise"],
                "percent": round((this["total_paise"] - last["total_paise"]) * 100 / last["total_paise"])
                if last["total_paise"] else None,
                "rise_category": top if rise > 0 else None, "rise_paise": max(rise, 0),
                "projected_paise": round(this["total_paise"] / gone) if now.day >= 7 else None}

    def insights(self, now: datetime) -> list[str]:
        """What's worth knowing this month, one sentence each, most useful first."""
        start, end = month_bounds(now)
        out = []
        for b in self.budgets(now):
            if b["percent"] >= WARN_AT:
                out.append(f"Your {_budget_name(b['category'])} is {b['percent']}% used: {rupees(b['spent_paise'])} "
                           f"of {rupees(b['limit_paise'])}.")
        c = self.compare(now)
        if c["percent"] is not None and abs(c["percent"]) >= 10:
            rise = f", mostly {c['rise_category']} (+{rupees(c['rise_paise'])})" \
                if c["percent"] > 0 and c["rise_category"] else ""
            out.append(f"You've spent {abs(c['percent'])}% {'more' if c['percent'] > 0 else 'less'} than by this "
                       f"point last month{rise}.")
        out += [f"{rupees(u['amount_paise'])} to {u['merchant'] or 'someone'} stands out: {u['why']}."
                for u in self.unusual(start, end)[:3]]
        rec = self.recurring(now)
        out += [f"{r.merchant} went up from {rupees(r.previous_paise)} to {rupees(r.amount_paise)}."
                for r in rec if r.previous_paise and r.amount_paise > r.previous_paise and r.last >= start]
        out += [f"{a['count']} small payments to {a['merchant']} add up to {rupees(a['total_paise'])} this month."
                for a in self.adds_up(start, end)]
        if rec:
            total = rupees(sum(r.monthly_paise for r in rec) // 100 * 100)
            out.append(f"{len(rec)} recurring payments come to about {total} a month." if len(rec) > 1 else
                       f"{rec[0].merchant} is a recurring payment of about {total} a month.")
        return out

    def brief_lines(self, now: datetime) -> list[str]:
        """For the morning brief: recurring payments expected today or tomorrow."""
        soon = [r for r in self.recurring(now) if now.date() <= r.next.date() <= (now + timedelta(days=1)).date()]
        if not soon:
            return []
        return ["\n🔁 Expected by tomorrow: "
                + ", ".join(f"{r.merchant} (about {rupees(r.amount_paise)})" for r in soon)]

    # ------------------------------------------------------------------ the money page
    def to_label(self) -> list[dict[str, Any]]:
        """Unlabelled payments, grouped so that one answer covers every payment to the same place."""
        groups: dict[str, dict[str, Any]] = {}
        for t in self.money.needs_label():
            g = groups.setdefault(normalise_merchant(t["merchant"]) if t["merchant"] else f"#{t['id']}", {
                "txn_id": t["id"], "merchant": t["merchant"], "note": t["note"], "count": 0, "total_paise": 0,
                "ts": t["ts"]})
            g["count"] += 1
            g["total_paise"] += t["amount_paise"]
        return sorted(groups.values(), key=lambda g: -g["total_paise"])

    def maybes(self) -> list[dict[str, Any]]:
        return [dict(r) for r in self.ledger.query(
            "SELECT t.id AS txn_id, t.amount_paise, t.merchant, t.note, t.ts, o.id AS other_id, "
            "o.merchant AS other_merchant, o.note AS other_note, o.ts AS other_ts "
            "FROM transactions t JOIN transactions o ON o.id=t.maybe_of WHERE t.excluded IS NULL ORDER BY t.ts DESC")]

    def payments(self, start: datetime, end: datetime, *, category: str | None = None, limit: int = 100,
                 offset: int = 0) -> list[dict[str, Any]]:
        sql, args = "SELECT * FROM transactions WHERE ts>=? AND ts<?", [_iso(start), _iso(end)]
        if category:
            sql, args = sql + " AND excluded IS NULL AND COALESCE(category,'unlabelled')=?", [*args, category]
        rows = self.ledger.query(sql + " ORDER BY ts DESC, id DESC LIMIT ? OFFSET ?", *args, limit, offset)
        return [{k: r[k] for k in ("id", "amount_paise", "merchant", "category", "needs_label", "source", "ts", "note",
                                   "day_only", "excluded", "reason")} for r in rows]

    def overview(self, now: datetime, month: str | None = None) -> dict[str, Any]:
        start, end = month_bounds(now, month)
        current = start <= now < end
        days = [0] * (end.date() - start.date()).days
        for r in self.ledger.query("SELECT substr(ts,9,2) AS d, SUM(amount_paise) AS s FROM transactions "
                                   "WHERE excluded IS NULL AND ts>=? AND ts<? GROUP BY d", _iso(start), _iso(end)):
            days[int(r["d"]) - 1] = r["s"]
        income = self.ledger.one(
            "SELECT COALESCE(SUM(i.amount_paise),0) AS s FROM income i WHERE i.ts>=? AND i.ts<? "
            "AND NOT EXISTS (SELECT 1 FROM transactions t WHERE t.upi_ref=i.upi_ref)", _iso(start), _iso(end))["s"]
        return {
            "month": start.strftime("%Y-%m"), "current": current, "today": now.day if current else None,
            **self.money.summary(start, end), "income_paise": income, "days": days,
            "budgets": self.budgets(now, month), "compare": self.compare(now) if current else None,
            "insights": self.insights(now) if current else [], "to_label": self.to_label(), "maybes": self.maybes(),
            "categories": CATEGORIES,
            "recurring": [{"merchant": r.merchant, "category": r.category, "every": r.every,
                           "amount_paise": r.amount_paise, "next": r.next.date().isoformat()}
                          for r in self.recurring(now)],
            "imports": [dict(r) for r in self.ledger.query(
                "SELECT s.id, s.name, s.account, s.ts, (SELECT COUNT(*) FROM transactions t WHERE t.import_id=s.id) "
                "AS payments FROM statements s WHERE undone IS NULL ORDER BY id DESC LIMIT 5")]}


__all__ = ["EVERYTHING", "Finance", "ImportProblem", "Recurring", "month_bounds"]
