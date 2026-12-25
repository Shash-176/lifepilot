"""The numbers that say whether LifePilot is helping, measured from the ledger.

Shadow mode's job is to record a baseline before the assistant starts acting. These
metrics are the blueprint's targets (forgotten tasks, overrun, answered early,
auto-categorised, ideas revived) plus the shadow-mode grading record, over any window.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:  # pragma: no cover
    from .core import LifePilot

FORGOTTEN_AFTER = timedelta(hours=24)  # still open this long past its deadline = forgotten


def baseline(lp: "LifePilot", days: int = 7, now: datetime | None = None) -> dict[str, Any]:
    now = now or lp.now()
    start = now - timedelta(days=days)
    s0, n0 = start.isoformat(timespec="seconds"), now.isoformat(timespec="seconds")
    q, one = lp.ledger.query, lp.ledger.one

    created = one("SELECT COUNT(*) AS n FROM tasks WHERE created>=? AND created<=?", s0, n0)["n"]
    done = q("SELECT due, finished FROM tasks WHERE status='done' AND finished>=? AND finished<=?", s0, n0)
    late = sum(1 for t in done if t["due"] and t["finished"] > t["due"])
    overdue_now = one("SELECT COUNT(*) AS n FROM tasks WHERE status='open' AND fixed=0 AND due IS NOT NULL AND due<?", n0)["n"]
    forgotten = one("SELECT COUNT(*) AS n FROM tasks WHERE status='open' AND fixed=0 AND due IS NOT NULL AND due<? AND due>=?",
                    (now - FORGOTTEN_AFTER).isoformat(timespec="seconds"), s0)["n"]
    median_over, n_over = lp.tether.overrun_stats(s0)

    preds = one("SELECT COUNT(*) AS n, COUNT(grade) AS graded, AVG(grade) AS good FROM predictions "
                "WHERE created>=?", s0)
    notices = q("SELECT payload FROM events WHERE type='notice.sent' AND ts>=?", s0)

    txns = one("SELECT COUNT(*) AS n, SUM(CASE WHEN needs_label=0 AND confidence<1.0 THEN 1 ELSE 0 END) AS auto "
               "FROM transactions WHERE ts>=?", s0)
    revived = one("SELECT COUNT(*) AS n FROM events WHERE type='idea.revisited' AND ts>=?", s0)["n"]

    def share(a, b):
        return round(a / b, 2) if b else None

    return {
        "window_days": days, "from": s0, "to": n0,
        "tasks": {"created": created, "completed": len(done), "completed_late": late,
                  "overdue_now": overdue_now, "forgotten": forgotten},
        "focus": {"median_overrun_min": median_over, "timeboxes_measured": n_over},
        "shadow": {"predictions": preds["n"], "graded": preds["graded"],
                   "graded_right": round(preds["good"], 2) if preds["graded"] else None},
        "notices_sent": len(notices),
        "money": {"payments": txns["n"], "auto_categorised": share(txns["auto"] or 0, txns["n"])},
        "ideas_revived": revived,
    }
