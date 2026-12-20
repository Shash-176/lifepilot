"""Money Agent: logs payments, removes duplicates, learns merchants, summarises spending."""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta

from ..ledger import Ledger, normalise_merchant
from ..router.schema import CATEGORIES, Item

CONFIDENT = 0.6  # below this, ask in tonight's money minute


class MoneyAgent:
    name = "money"

    def __init__(self, ledger: Ledger):
        self.ledger = ledger

    def log(self, item: Item, now: datetime, *, source: str = "capture", upi_ref: str | None = None,
            account: str | None = None, when: datetime | None = None, cause: int | None = None,
            day_only: bool = False, key: str | None = None, import_id: int | None = None) -> tuple[int, bool]:
        """Record a payment. Returns (event id, is_new). A duplicate is kept in history
        as txn.duplicate but never counted twice. One that only might be a duplicate is
        counted and marked `maybe_of`, for you to settle."""
        when = when or now
        dup, sure = self.ledger.find_duplicate_txn(item.amount_paise, upi_ref, account, when, merchant=item.merchant,
                                                   source=source, day_only=day_only, key=key)
        if dup is not None and sure:
            eid = self.ledger.record("txn.duplicate", "money", {
                "of": dup["id"], "amount_paise": item.amount_paise, "source": source,
                "upi_ref": upi_ref, "account": account, "merchant": item.merchant, "key": key,
                "import": import_id}, ts=now, cause=cause)
            return eid, False
        needs = item.category is None or (item.confidence or 0) < CONFIDENT
        eid = self.ledger.record("txn.logged", "money", {
            "amount_paise": item.amount_paise, "merchant": item.merchant, "category": item.category,
            "confidence": item.confidence or 0.0, "needs_label": needs, "source": source,
            "upi_ref": upi_ref, "account": account, "when": when.isoformat(timespec="seconds"),
            "note": item.text, "reason": item.why(), "day_only": day_only, "key": key, "import": import_id,
            "maybe_of": dup["id"] if dup is not None else None}, ts=now, cause=cause)
        return eid, True

    def label(self, txn_id: int, category: str, now: datetime, *, remember: bool = True,
              actor: str = "user", cause: int | None = None) -> None:
        if category not in CATEGORIES:
            raise ValueError(f"unknown category {category!r}; pick one of {', '.join(CATEGORIES)}")
        cause = self.ledger.record("txn.labeled", actor, {"txn": txn_id, "category": category}, ts=now, cause=cause)
        t = self.ledger.one("SELECT merchant FROM transactions WHERE id=?", txn_id)
        if remember and t and t["merchant"]:
            self.ledger.record("merchant.learned", "money", {
                "merchant": normalise_merchant(t["merchant"]), "category": category}, ts=now, cause=cause)
            # Anything else from the same merchant still waiting gets the same label.
            for other in self.ledger.query(
                    "SELECT id, merchant FROM transactions WHERE needs_label=1 AND excluded IS NULL AND id<>?", txn_id):
                if other["merchant"] and normalise_merchant(other["merchant"]) == normalise_merchant(t["merchant"]):
                    self.ledger.record("txn.labeled", "money", {"txn": other["id"], "category": category},
                                       ts=now, cause=cause)

    def needs_label(self) -> list:
        return self.ledger.query("SELECT * FROM transactions WHERE needs_label=1 AND excluded IS NULL ORDER BY ts")

    def summary(self, start: datetime, end: datetime) -> dict:
        rows = self.ledger.query(
            "SELECT category, amount_paise FROM transactions WHERE excluded IS NULL AND ts>=? AND ts<?",
            start.isoformat(timespec="seconds"), end.isoformat(timespec="seconds"))
        by_cat: dict[str, int] = defaultdict(int)
        for r in rows:
            by_cat[r["category"] or "unlabelled"] += r["amount_paise"]
        return {"total_paise": sum(by_cat.values()), "count": len(rows),
                "by_category": dict(sorted(by_cat.items(), key=lambda kv: -kv[1]))}

    def period(self, name: str, now: datetime) -> tuple[datetime, datetime]:
        today = now.replace(hour=0, minute=0, second=0, microsecond=0)
        if name == "week":
            return today - timedelta(days=today.weekday()), now + timedelta(seconds=1)
        if name == "month":
            return today.replace(day=1), now + timedelta(seconds=1)
        return today, now + timedelta(seconds=1)


def rupees(paise: int) -> str:
    r = paise / 100
    s = f"{r:,.2f}".rstrip("0").rstrip(".")
    return f"₹{s}"
