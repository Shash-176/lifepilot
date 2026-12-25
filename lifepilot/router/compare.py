"""Compare the local model with the rules on your own past captures (v0.5 experiment 4).

`python -m lifepilot compare-router [N]` replays your last N brain dumps through both routers and
writes a side-by-side report to data/router-compare.md: what each produced, how long each took,
and where they disagree. Nothing is changed in the ledger, and nothing leaves the laptop.
"""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import TYPE_CHECKING

from . import rules

if TYPE_CHECKING:  # pragma: no cover
    from ..core import LifePilot


def _fmt(items) -> str:
    out = []
    for it in items:
        bits = [it.kind]
        if it.kind == "task":
            bits += [it.title or "", it.due_label or "", it.priority or ""]
        elif it.kind in ("payment", "money", "transaction") or it.amount_paise:
            bits += [f"₹{it.amount_rupees:g}", it.merchant or "", it.category or ""]
        else:
            bits.append(it.text)
        bits = [b for b in bits if b]
        out.append(" · ".join(map(str, bits)))
    return "<br>".join(out) or "(nothing)"


def compare(lp: "LifePilot", n: int = 30, out: Path | None = None) -> str:
    from . import llm
    rows = lp.ledger.query("SELECT ts, payload FROM events WHERE type='capture.received' ORDER BY id DESC LIMIT ?", n)
    out = out or lp.s.db_path.parent / "router-compare.md"
    lines = [f"# Router comparison: rules vs {lp.s.ollama_model}", "",
             "| # | You said | Rules | Local model | Model time |", "| --- | --- | --- | --- | --- |"]
    times, failures, differ = [], 0, 0
    for i, r in enumerate(rows, 1):
        text = json.loads(r["payload"])["text"]
        from datetime import datetime
        now = datetime.fromisoformat(r["ts"])
        by_rules = rules.route(text, now, lp.ledger.merchant_category)
        t0 = time.perf_counter()
        try:
            by_model = llm.route_ollama(text, now, lp.s.ollama_url, lp.s.ollama_model, lp.ledger.merchant_category)
            secs = time.perf_counter() - t0
            times.append(secs)
            model_cell, time_cell = _fmt(by_model), f"{secs:.1f} s"
            if _fmt(by_model) != _fmt(by_rules):
                differ += 1
        except Exception as exc:  # noqa: BLE001
            failures += 1
            model_cell, time_cell = f"failed: {exc}", "-"
        cell = text.replace("|", "/").replace("\n", " ")[:200]
        lines.append(f"| {i} | {cell} | {_fmt(by_rules)} | {model_cell} | {time_cell} |")
    times.sort()
    median = times[len(times) // 2] if times else None
    summary = (f"{len(rows)} captures; model failed on {failures}; results differ on {differ}; "
               f"median model time {median:.1f} s" if median is not None else
               f"{len(rows)} captures; the model answered none ({failures} failures). Is Ollama running?")
    lines[1:1] = ["", summary, "", "Mark the better column on each row where they differ."]
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return f"{summary}\nReport: {out}"
