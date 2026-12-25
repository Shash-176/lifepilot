"""Language-model routers. Same output as the rules router, better at messy speech.

Two backends:
  * Claude (cloud) via the official `anthropic` SDK. Good for tasks and ideas.
  * Ollama (local). Use it when you'd rather nothing leaves your machine.

Money items are always re-categorised locally with your merchant memory, so a
label you taught it wins over whatever the model guessed.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime
from typing import Any, Callable

from .rules import categorise, happens_then, task_kind
from .schema import CATEGORIES, Item

log = logging.getLogger(__name__)

SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "items": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "kind": {"type": "string", "enum": ["task", "money", "idea", "note"]},
                    "text": {"type": "string", "description": "the user's exact words for this item"},
                    "title": {"type": ["string", "null"]},
                    "due": {"type": ["string", "null"], "description": "ISO 8601 with offset, or null"},
                    "due_label": {"type": ["string", "null"]},
                    "priority": {"type": ["string", "null"], "enum": ["high", "medium", "low", None]},
                    "est_min": {"type": ["integer", "null"]},
                    "amount_rupees": {"type": ["number", "null"]},
                    "merchant": {"type": ["string", "null"]},
                    "category": {"type": ["string", "null"], "enum": CATEGORIES + [None]},
                    "confidence": {"type": ["number", "null"]},
                    "reasons": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["kind", "text", "title", "due", "due_label", "priority", "est_min",
                             "amount_rupees", "merchant", "category", "confidence", "reasons"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["items"],
    "additionalProperties": False,
}

SYSTEM = """You are the capture router of LifePilot, a personal life assistant for a student in India.
Split the user's brain dump into separate items and classify each one:
- task: something they need to do. Give a short imperative title, a due time if one is said or clearly implied
  ("tonight" = 21:00, "today" with no time = 23:59), priority (high/medium/low) and a realistic estimate in minutes.
- money: a payment already made. Amount in rupees, merchant or person paid, a category, and your confidence 0-1.
  If you can't tell the purpose (e.g. a payment to a person with no note), set category null and confidence <= 0.4.
- idea: a creative thought. Keep "text" exactly as they said it. Title is a short, faithful restatement.
- note: anything else worth remembering.
Never merge two items. Never invent details. Each reason is a short plain phrase a person would understand,
like "deadline today 5:00 pm" or "'Swiggy' is a food delivery app"."""


def _to_items(data: dict[str, Any], memory: Callable[[str], str | None] | None) -> list[Item]:
    items: list[Item] = []
    for d in data.get("items", []):
        due = None
        if d.get("due"):
            try:
                due = datetime.fromisoformat(d["due"])
            except ValueError:
                due = None
        item = Item(
            kind=d["kind"], text=d["text"], title=d.get("title"), due=due,
            due_label=d.get("due_label"), priority=d.get("priority"), est_min=d.get("est_min"),
            amount_paise=round(d["amount_rupees"] * 100) if d.get("amount_rupees") is not None else None,
            merchant=d.get("merchant"), category=d.get("category"),
            confidence=d.get("confidence"), reasons=list(d.get("reasons") or []),
        )
        if item.kind == "task":
            item.priority = item.priority or "medium"
            item.est_min = item.est_min or 30
            item.task_kind = task_kind(item.text)
            item.fixed = happens_then(item.text, item.due)
        if item.kind == "money":
            if item.amount_paise is None:
                item.kind = "note"
            elif item.merchant and memory and memory(item.merchant):
                cat, conf, why = categorise(item.text, item.merchant, memory)
                item.category, item.confidence, item.reasons = cat, conf, [why]
            item.confidence = item.confidence if item.confidence is not None else 0.5
        items.append(item)
    return items


def _prompt(text: str, now: datetime) -> str:
    return (f"Current time: {now.isoformat(timespec='minutes')} ({now.strftime('%A')}).\n"
            f"Brain dump:\n<dump>\n{text}\n</dump>")


def route_claude(text: str, now: datetime, model: str,
                 memory: Callable[[str], str | None] | None = None) -> list[Item]:
    import anthropic  # optional dependency

    client = anthropic.Anthropic()  # ANTHROPIC_API_KEY or `ant auth login`
    response = client.beta.messages.create(
        model=model,
        max_tokens=4000,
        system=SYSTEM,
        messages=[{"role": "user", "content": _prompt(text, now)}],
        output_config={"effort": "low", "format": {"type": "json_schema", "schema": SCHEMA}},
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
    )
    if response.stop_reason == "refusal":
        raise RuntimeError("model declined the request")
    body = next(b.text for b in response.content if b.type == "text")
    return _to_items(json.loads(body), memory)


def route_ollama(text: str, now: datetime, url: str, model: str,
                 memory: Callable[[str], str | None] | None = None) -> list[Item]:
    import httpx  # installed with python-telegram-bot

    body = {
        "model": model,
        "stream": False,
        "format": SCHEMA,
        "think": False,          # small "thinking" models are far faster without it; routing needs none
        "keep_alive": "30m",     # stay loaded between captures, then free the graphics memory
        "options": {"temperature": 0},
        "messages": [{"role": "system", "content": SYSTEM},
                     {"role": "user", "content": _prompt(text, now)}],
    }
    r = httpx.post(f"{url.rstrip('/')}/api/chat", timeout=120, json=body)
    if r.status_code == 400 and "think" in r.text.lower():   # a model without a thinking switch
        body.pop("think")
        r = httpx.post(f"{url.rstrip('/')}/api/chat", timeout=120, json=body)
    r.raise_for_status()
    return _to_items(json.loads(r.json()["message"]["content"]), memory)
