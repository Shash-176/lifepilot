"""Capture router: text in, typed items out. Falls back to rules if a model fails."""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Callable

from . import rules
from .schema import CATEGORIES, Item

log = logging.getLogger(__name__)

__all__ = ["route", "Item", "CATEGORIES"]


def route(text: str, now: datetime, *, backend: str = "rules",
          memory: Callable[[str], str | None] | None = None,
          claude_model: str = "claude-opus-5-5",
          ollama_url: str = "http://localhost:11434",
          ollama_model: str = "qwen3.5:4b") -> tuple[list[Item], str]:
    """Returns (items, backend actually used)."""
    if backend in ("claude", "ollama"):
        try:
            from . import llm
            if backend == "claude":
                return llm.route_claude(text, now, claude_model, memory), "claude"
            return llm.route_ollama(text, now, ollama_url, ollama_model, memory), "ollama"
        except Exception as exc:  # noqa: BLE001 - any failure falls back to rules
            log.warning("%s router failed (%s); using rules", backend, exc)
    return rules.route(text, now, memory), "rules"
