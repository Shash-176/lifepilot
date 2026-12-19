"""Command line: `python -m lifepilot <command>`.

  bot                  run the Telegram bot (the normal way to use LifePilot)
  capture "text"       route a brain dump without Telegram
  now | tasks          next best task / ranked list
  done ID              mark a task done
  money [period]       spending summary (today, week, month)
  label ID CATEGORY    label a payment
  debrief              print tonight's debrief
  check                run the chief of staff once
  grade ID good|bad    grade a shadow prediction
  events [N]           show the last N ledger events
  rebuild              replay the ledger into fresh views
"""
from __future__ import annotations

import sys

from .agents.money import rupees
from .config import Settings
from .core import LifePilot, describe


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if sys.stdout.encoding and sys.stdout.encoding.lower() not in ("utf-8", "utf8"):
        try:
            sys.stdout.reconfigure(encoding="utf-8")  # emoji on Windows consoles
        except (AttributeError, ValueError):
            pass
    if not argv or argv[0] in ("-h", "--help", "help"):
        print(__doc__)
        return 0
    cmd, args = argv[0], argv[1:]
    s = Settings.from_env()
    if cmd == "bot":
        from .bot import run
        run(s)
        return 0

    lp = LifePilot(s)
    if cmd == "capture":
        text = " ".join(args) or sys.stdin.read()
        res = lp.capture(text, source="cli")
        for c in res.captured:
            print(describe(c))
        if res.next_best:
            print(f"\n👉 Next best task: {res.next_best.title} ({res.next_best.reason})")
        print(f"\n(router: {res.backend})")
    elif cmd == "now":
        nb = lp.focus.next_best(lp.now())
        print(f"👉 #{nb.task_id} {nb.title}\nwhy: {nb.reason}" if nb else "Nothing open.")
    elif cmd == "tasks":
        for sgn in lp.focus.ranked(lp.now()):
            print(f"#{sgn.task_id} {sgn.title} · {sgn.reason}")
    elif cmd == "done":
        lp.focus.complete(int(args[0]), lp.now())
        print("✅ done")
    elif cmd == "money":
        start, end = lp.money.period(args[0] if args else "today", lp.now())
        summ = lp.money.summary(start, end)
        print(f"{rupees(summ['total_paise'])} across {summ['count']} payments")
        for cat, amt in summ["by_category"].items():
            print(f"  {cat}: {rupees(amt)}")
        for t in lp.money.needs_label():
            print(f"  needs label: #{t['id']} {rupees(t['amount_paise'])} {t['merchant'] or ''}")
    elif cmd == "label":
        lp.money.label(int(args[0]), args[1].lower(), lp.now())
        print("labelled")
    elif cmd == "debrief":
        print(lp.debrief())
    elif cmd == "check":
        decisions = lp.check()
        mode = "would" if s.shadow_mode else "did"
        for d in decisions:
            print(f"[{d.rung}] ({mode}) {d.message}\n  why: {d.reason}")
        if not decisions:
            print("Holding. Nothing is worth interrupting you for right now.")
    elif cmd == "grade":
        lp.coach.grade(int(args[0]), args[1].lower() in ("good", "1", "yes", "y"), lp.now())
        print("graded")
    elif cmd == "events":
        n = int(args[0]) if args else 20
        events = list(lp.ledger.events())[-n:]
        for e in events:
            print(f"{e.id:>5} {e.ts} {e.type:<18} {e.actor:<7} {e.payload}")
    elif cmd == "rebuild":
        print(f"replayed {lp.ledger.rebuild()} events")
    else:
        print(f"unknown command {cmd!r}\n{__doc__}")
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
