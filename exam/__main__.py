"""Runs the exam and prints a report. See exam/__init__.py."""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import statistics
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

from lifepilot.chatmodels import ModelError, ToolCall, Turn, chat_model
from lifepilot.config import Settings

from .cases import CASES, Case, Step
from .world import Said, World, scratch


@dataclass
class Result:
    case: Case
    wrong: list[str]
    said: list[Said] = field(default_factory=list)


class Perfect:
    """Follows a case's ideal steps, to check the exam without a model."""
    provider, model = "rehearsal", "perfect"

    def __init__(self, w: World, steps: tuple[Step | str, ...]):
        self.w, self.steps = w, list(steps)

    def respond(self, system, messages, tools) -> Turn:
        step = self.steps.pop(0) if self.steps else "Done."
        if isinstance(step, str):
            return Turn(step)
        known = {t["name"] for t in tools}
        assert step.tool in known, f"{step.tool} isn't offered here"
        return Turn("", [ToolCall(step.tool, step.for_(self.w))])


class Paced:
    """The real model, not faster than its free limit allows, and patient when it's busy. Only that one: the others
    that would take over in real use have to pass the exam themselves (LIFEPILOT_CHAT_MODEL)."""

    def __init__(self, model, every_s: float):
        self.inner, self.every_s, self.last = model, every_s, 0.0
        if hasattr(model, "models"):
            model.models = model.models[:1]
        self.provider, self.model, self.asked = model.provider, model.model, 0
        self.held = 0.0            # how long it was kept waiting here, which is no wait of yours
        if hasattr(model, "search"):
            self.search = model.search

    def respond(self, system, messages, tools) -> Turn:
        for again in range(4):
            self._hold(self.last + self.every_s - time.monotonic())
            self.last, self.asked = time.monotonic(), self.asked + 1
            try:
                return self.inner.respond(system, messages, tools)
            except ModelError as exc:
                if again == 3 or exc.kind in ("refused", "retired") or "for today" in str(exc):
                    raise
                self._hold(20 * (again + 1) if exc.kind == "limit" else 3)
        raise AssertionError

    def _hold(self, seconds: float) -> None:
        self.held += max(0.0, seconds)
        time.sleep(max(0.0, seconds))


async def typed(case: Case, real: Settings, model) -> Result:
    w = scratch(real, case.clock)
    try:
        if case.setup:
            case.setup(w)
        w.lp.conversation._model = answering = model(w)
        phone = w.pick_up_phone() if case.phone else None
        for i, words in enumerate(case.say):
            t, held = time.monotonic(), getattr(answering, "held", 0.0)
            entries = (await w.lp.conversation.reply(words, shared="" if i else case.shared, door="app" if phone else "web",
                                                     phone=phone))["messages"]
            answer = entries[-1]
            meta = answer.get("meta") or {}
            w.said.append(Said(answer["text"], [u["name"] for u in meta.get("tools", [])], bool(meta.get("asked")),
                               time.monotonic() - t - (getattr(answering, "held", 0.0) - held), len(meta.get("links", []))))
            if meta.get("model_error"):
                return Result(case, [f"the model didn't answer: {meta['model_error']}"], w.said)
            if phone is not None:
                phone = w.pick_up_phone()                  # each message brings the phone again
        return Result(case, list(case.check(w)), w.said)
    except Exception as exc:  # noqa: BLE001 - one broken case mustn't stop the exam
        logging.getLogger("exam").debug("case failed", exc_info=True)
        return Result(case, [f"it broke: {type(exc).__name__}: {exc}"], w.said)
    finally:
        w.lp.close()
        w.lp.ledger.db.close()
        w.folder.cleanup()


def show(r: Result, *, full: bool) -> None:
    mark = "ok  " if not r.wrong else "FAIL"
    took = "/".join(f"{s.seconds:.1f}" for s in r.said)
    print(f"{mark} {r.case.name}  ({took} s)", flush=True)
    if r.wrong or full:
        for words, s in zip(r.case.say, r.said):
            print(f"       you: {words}\n       it:  {s.text[:400]!r}  {s.tools or ''}{' (asked)' if s.asked else ''}")
    for problem in r.wrong:
        print(f"     - {problem}")


async def main() -> int:
    p = argparse.ArgumentParser(prog="exam")
    p.add_argument("--rehearse", action="store_true", help="no model: follow each case's ideal steps")
    p.add_argument("--aloud", action="store_true", help="say the spoken cases to the real voice model")
    p.add_argument("--only", default="", help="cases whose name contains this")
    p.add_argument("--every", type=float, default=4.2, help="seconds between requests (free limits)")
    p.add_argument("--offline", action="store_true", help="leave out what needs another service")
    p.add_argument("--full", action="store_true", help="show every conversation, not only the failed ones")
    p.add_argument("--json", default="", help="also write the results to this file")
    p.add_argument("--env", default=".env", help="the settings file with the keys, when it isn't in this folder")
    a = p.parse_args()
    logging.basicConfig(level=logging.ERROR)
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")          # a Windows console may not be UTF-8

    if a.env != ".env" and not Path(a.env).is_file():
        print(f"There's no settings file at {a.env}.")
        return 2
    real = Settings() if a.rehearse else Settings.from_env(a.env)
    cases = [c for c in CASES if a.only.lower() in c.name.lower() and not (c.online and (a.offline or a.rehearse))]
    results: list[Result] = []
    if a.aloud:
        from .aloud import exam as spoken
        async for r in spoken([c for c in cases if c.aloud], real, a.only):
            results.append(r)
            show(r, full=a.full)
    else:
        model = None if a.rehearse else chat_model(real)
        if model is None and not a.rehearse:
            print("There's no chat model set up (GOOGLE_API_KEY in .env).")
            return 2
        paced = Paced(model, a.every) if model else None
        print(f"{len(cases)} cases, " + (f"{paced.provider}: {paced.model}" if paced else "a rehearsal"), flush=True)
        for c in cases:
            r = await typed(c, real, (lambda w: paced) if paced else (lambda w, c=c: Perfect(w, c.ideal)))
            results.append(r)
            show(r, full=a.full)
        if paced:
            print(f"{paced.asked} requests to the model")
    good = sum(not r.wrong for r in results)
    waits = [s.seconds for r in results for s in r.said]
    print(f"\n{good} of {len(results)} right" + (f", typical wait {statistics.median(waits):.1f} s, longest {max(waits):.1f} s"
                                                 if waits else ""))
    if a.json:
        with open(a.json, "w", encoding="utf-8") as fh:
            json.dump([{"case": r.case.name, "wrong": r.wrong, "said": [
                {"you": y, "it": s.text, "tools": s.tools, "asked": s.asked, "seconds": round(s.seconds, 2)}
                for y, s in zip(r.case.say, r.said)]} for r in results], fh, ensure_ascii=False, indent=1)
    return 0 if good == len(results) else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
