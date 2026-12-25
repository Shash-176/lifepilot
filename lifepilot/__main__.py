"""LifePilot command line: `python -m lifepilot <command>`.

  serve                run the always-on server: API, heartbeat, and Telegram if configured
  bot                  run only the Telegram bot (the v0.2 way, e.g. on your PC)
  chat "text"          say something in the conversation (the same thread as the chat page)
  google-connect       sign in to Google Calendar and Gmail in the browser (see docs/google.md)
  google-disconnect    delete the saved Google token
  pair [--ascii]       show a QR code that opens the chat on your phone with the token filled in
  capture "text"       route a brain dump without Telegram
  now | tasks          next best task / ranked list
  go ID [MIN]          start a timebox      pause [breadcrumb]   pause the running task
  plan                 today's plan and what doesn't fit
  tick                 run the focus tether once
  status               running task and ActivityWatch
  done ID              mark a task done
  money [period]       spending summary (today, week, month)
  label ID CATEGORY    label a payment
  import FILE [NAME]   import a bank statement (CSV); NAME is the account, e.g. "HDFC 1234"
  debrief              print tonight's debrief
  check                run the chief of staff once
  grade ID good|bad    grade a shadow prediction
  events [N]           show the last N ledger events
  rebuild              replay the ledger into fresh views
  run NAME [k=v ...]   run a typed command, e.g. run move_task task_id=12 due="tomorrow 9am"
  metrics [DAYS]       shadow-mode baseline numbers for the last DAYS days (default 7)
  backup PATH          copy the ledger to PATH safely, even while the server runs
  uptime [DAYS]        how much of the last DAYS days the server was up, and the gaps
  checkup              try everything LifePilot depends on, and say what works and what helps with the rest
  compare-router [N]   replay your last N captures through rules and the local model (Ollama)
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
    if cmd == "uptime":
        from datetime import datetime

        from .uptime import UptimeLog, report
        log = UptimeLog(s.db_path.parent / "uptime.log")
        print(report(log, datetime.now(s.timezone).replace(microsecond=0), int(args[0]) if args else 7).text())
        return 0
    if cmd == "checkup":
        return _checkup(s)
    if cmd == "compare-router":
        from .router.compare import compare
        print(compare(LifePilot(s), int(args[0]) if args else 30))
        return 0
    if cmd in ("google-connect", "google-disconnect"):
        from .google_api import Google, GoogleError
        g = Google(s)
        if cmd == "google-disconnect":
            g.disconnect()
            print("Disconnected. Also remove LifePilot at https://myaccount.google.com/permissions if you like.")
            return 0
        try:
            print(f"Connected as {g.connect()}. Restart the server to use it: scripts\\windows\\restart-server.ps1")
        except GoogleError as exc:
            print(exc)
            return 1
        return 0
    if cmd == "pair":
        from .pair import run as pair
        return pair(s, args)
    if cmd == "serve":
        from .server import run as serve
        serve(s)
        return 0

    lp = LifePilot(s)
    try:
        return _run(lp, s, cmd, args)
    except ValueError as exc:
        print(exc)
        return 1


def _checkup(s: Settings) -> int:
    """The LifePilot that's running checks itself. When none is, this one checks what it can from here."""
    from dataclasses import asdict

    import httpx

    from .checkup import lines
    here = f"{'127.0.0.1' if s.host in ('0.0.0.0', '::') else s.host}:{s.port}"
    running = True
    try:
        r = httpx.post(f"http://{here}/v1/commands/checkup", json={"source": "cli"}, trust_env=False, timeout=90,
                       headers={"Authorization": f"Bearer {s.api_token}"})
        if r.is_error:
            print("The LifePilot that's running is older than the code here, or has another token. Restart it and ask again."
                  if r.status_code in (401, 404) else f"The LifePilot that's running couldn't check itself (error {r.status_code}).")
            return 1
        checks = r.json()["data"]["checks"]
    except httpx.TransportError:
        print(f"WRONG LifePilot isn't running: nothing answers at {here}. This is what I can check without it.")
        running, lp = False, LifePilot(s)
        checks = [asdict(c) for c in lp.checkup(lp.now())]
        lp.close()
    print(lines(checks, {"ok": "OK   ", "wrong": "WRONG", "off": "-    "}))
    return 0 if running and all(c["state"] != "wrong" for c in checks) else 1


def _run(lp: LifePilot, s: Settings, cmd: str, args: list[str]) -> int:
    if cmd == "capture":
        text = " ".join(args) or sys.stdin.read()
        res = lp.capture(text, source="cli")
        for c in res.captured:
            print(describe(c))
        if res.next_best:
            print(f"\n👉 Next best task: {res.next_best.title} ({res.next_best.reason})")
        print(f"\n(router: {res.backend})")
    elif cmd == "chat":
        import asyncio
        if not args:
            for m in lp.conversation.thread(limit=20):
                who = "you" if m["role"] == "you" else "LifePilot"
                print(f"[{m['ts'][5:16].replace('T', ' ')}] {who}: {m['text']}\n")
            return 0
        res = asyncio.run(lp.conversation.reply(" ".join(args), door="cli"))
        for m in res["messages"][1:]:
            print(m["text"])
    elif cmd == "now":
        nb = lp.focus.next_best(lp.now())
        print(f"👉 #{nb.task_id} {nb.title}\nwhy: {nb.reason}" if nb else "Nothing open.")
    elif cmd == "tasks":
        for sgn in lp.focus.ranked(lp.now()):
            print(f"#{sgn.task_id} {sgn.title} · {sgn.reason}")
    elif cmd == "go":
        lp.focus.start(int(args[0]), lp.now(), timebox_min=int(args[1]) if len(args) > 1 else None)
        t = lp.focus.active()
        print(f"▶️ {t['title']} · timebox {t['timebox_min']} min")
    elif cmd == "pause":
        t = lp.focus.active()
        if t:
            lp.focus.pause(t["id"], lp.now(), breadcrumb=" ".join(args) or None)
            print(f"⏸ paused {t['title']}")
        else:
            print("nothing running")
    elif cmd == "plan":
        plan = lp.planner.plan(lp.now())
        print(f"{plan.free_min} min left today; {plan.must_min} min due today; over by {plan.over_by}")
        for sl in plan.slots:
            mark = sl.start.strftime("%H:%M") if sl.fits else "  --- "
            print(f"  {mark} #{sl.task_id} {sl.title} ({sl.minutes} min){' · due today' if sl.must else ''}")
        if plan.proposal:
            print("would move to tomorrow: " + ", ".join(sl.title for sl in plan.proposal))
    elif cmd == "tick":
        n = lp.tick()
        print(f"[{n.rung}] {n.message}\n  why: {n.reason}" if n else "tether: quiet")
    elif cmd == "status":
        t = lp.focus.active()
        print(f"running: {t['title']} {lp.focus.session_minutes(t, lp.now())}/{t['timebox_min']} min" if t else "nothing running")
        act = lp.aw.current() if lp.aw else None
        print(f"ActivityWatch: {act}" if act else "ActivityWatch: not reachable")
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
    elif cmd == "import":
        if not args:
            print("usage: import FILE.csv [ACCOUNT NAME]")
            return 2
        from pathlib import Path
        path = Path(args[0])
        if not path.is_file():
            print(f"There's no file at {path}.")
            return 1
        r = lp.finance.import_statement(path.read_bytes(), name=path.name, account=" ".join(args[1:]))
        print(f"{r['new']} new payments ({rupees(r['spent_paise'])}), {r['duplicates']} already known, "
              f"{r['income']} received, {r['skipped']} rows skipped. {r['from']} to {r['to']}.")
        for w in r["warnings"]:
            print(w)
        if r["maybe"]:
            print(f"{r['maybe']} may be payments you already logged: settle them on the money page.")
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
    elif cmd == "run":
        if not args:
            for spec in lp.commands.specs.values():
                print(f"{spec.name:<18} {spec.description}")
            return 0
        kv = dict(a.split("=", 1) for a in args[1:] if "=" in a)
        typed = {}
        for k, v in kv.items():
            sch = lp.commands.specs[args[0]].params.get(k, {}) if args[0] in lp.commands.specs else {}
            if sch.get("type") == "number":
                typed[k] = float(v)
            elif sch.get("type") == "boolean":
                typed[k] = v.lower() in ("1", "true", "yes", "y")
            else:
                typed[k] = v
        res = lp.commands.run(args[0], typed, source="cli")
        print(res.message)
    elif cmd == "backup":
        if not args:
            print("usage: backup PATH")
            return 2
        from pathlib import Path

        from .backup import copy
        copy(s.db_path, Path(args[0]))
        print(f"backed up to {args[0]}")
    elif cmd == "metrics":
        import json
        from .metrics import baseline
        print(json.dumps(baseline(lp, days=int(args[0]) if args else 7), indent=2, ensure_ascii=False))
    else:
        print(f"unknown command {cmd!r}\n{__doc__}")
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
