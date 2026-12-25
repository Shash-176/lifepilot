"""Memory: what LifePilot knows about you, in sentences you can read, change and delete.

The assistant saves a memory when you tell it something lasting ("I'm vegetarian", "Ravi is my
roommate", "I want to run a 10k by March"), and every chat reply and call starts with them. You can
also add, edit or forget them yourself (`/chat` → Memory, or the API).

Events: ``memory.saved``, ``memory.changed``, ``memory.forgotten``. Forgetting removes a memory from
everything the assistant sees and from the memory list. The ledger is append-only, so the original
event (and the chat where you said it) stays in your own database file on your computer.
"""
from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:  # pragma: no cover
    from .core import LifePilot

KINDS = ("about_me", "preference", "person", "goal", "place", "health", "work", "other")
PROMPT_LIMIT = 60          # memories given to the model, newest first
MAX_CHARS = 300


class MemoryError_(ValueError):
    """A memory request that can't be done. The message is safe to show."""


class Memory:
    def __init__(self, lp: "LifePilot"):
        self.lp = lp

    def get(self, mid: int):
        return self.lp.ledger.one("SELECT * FROM memories WHERE id=? AND forgotten IS NULL", mid)

    def all(self, kind: str | None = None) -> list:
        if kind:
            return self.lp.ledger.query("SELECT * FROM memories WHERE forgotten IS NULL AND kind=? ORDER BY id DESC",
                                        kind)
        return self.lp.ledger.query("SELECT * FROM memories WHERE forgotten IS NULL ORDER BY id DESC")

    def _similar(self, text: str):
        """A memory that already says the same thing (same words, ignoring case and punctuation)."""
        norm = " ".join("".join(c for c in text.lower() if c.isalnum() or c.isspace()).split())
        for r in self.all():
            if " ".join("".join(c for c in r["text"].lower() if c.isalnum() or c.isspace()).split()) == norm:
                return r
        return None

    def save(self, text: str, kind: str = "other", *, actor: str = "user", source: str | None = None,
             now: datetime | None = None, cause: int | None = None) -> tuple[int, bool]:
        """Returns (id, is_new). Saying the same thing twice keeps one memory."""
        text = " ".join(text.split())
        if not text:
            raise MemoryError_("there's nothing to remember")
        if len(text) > MAX_CHARS:
            raise MemoryError_(f"keep a memory under {MAX_CHARS} characters; split it into a few")
        if kind not in KINDS:
            kind = "other"
        same = self._similar(text)
        if same:
            return same["id"], False
        mid = self.lp.ledger.record("memory.saved", actor, {"text": text, "kind": kind, "source": source},
                                    ts=now or self.lp.now(), cause=cause)
        return mid, True

    def change(self, mid: int, text: str, *, kind: str | None = None, actor: str = "user",
               now: datetime | None = None, cause: int | None = None) -> int:
        if self.get(mid) is None:
            raise MemoryError_(f"there's no memory #{mid}")
        text = " ".join(text.split())
        if not text or len(text) > MAX_CHARS:
            raise MemoryError_(f"a memory needs 1 to {MAX_CHARS} characters")
        payload: dict[str, Any] = {"memory": mid, "text": text}
        if kind in KINDS:
            payload["kind"] = kind
        return self.lp.ledger.record("memory.changed", actor, payload, ts=now or self.lp.now(), cause=cause)

    def forget(self, mid: int, *, actor: str = "user", now: datetime | None = None, cause: int | None = None) -> int:
        if self.get(mid) is None:
            raise MemoryError_(f"there's no memory #{mid}")
        return self.lp.ledger.record("memory.forgotten", actor, {"memory": mid}, ts=now or self.lp.now(),
                                     cause=cause)

    def prompt_lines(self, limit: int = PROMPT_LIMIT) -> list[str]:
        rows = self.all()[:limit]
        if not rows:
            return []
        out = ["What you remember about them (memory id in brackets; keep it up to date):"]
        out += [f"- [{r['id']}] ({r['kind'].replace('_', ' ')}) {r['text']}" for r in reversed(rows)]
        return out

