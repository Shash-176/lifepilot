"""Idea Muse: keeps ideas word for word and links related ones.

v0 links ideas by shared meaningful words. Phase 4 swaps this for embeddings
(pgvector or sqlite-vec) behind the same `related()` method.
"""
from __future__ import annotations

import re
from datetime import datetime

from ..ledger import Ledger

STOP = set("""a an the and or but if then so to of in on at for with by from about into over
this that these those it its i me my we our you your he she they them is are was were be been
being do does did have has had can could would should will just like some any all more most
very really thing things stuff idea ideas maybe what which who when where how why app""".split())


def keywords(text: str) -> set[str]:
    words = re.findall(r"[a-z][a-z'\-]{2,}", text.lower())
    return {w.rstrip("s") for w in words if w not in STOP}


class IdeaMuse:
    name = "muse"

    def __init__(self, ledger: Ledger):
        self.ledger = ledger

    def capture(self, verbatim: str, now: datetime, *, summary: str | None = None,
                source: str = "text", cause: int | None = None) -> int:
        tags = sorted(keywords(verbatim))[:8]
        return self.ledger.record("idea.captured", "muse", {
            "verbatim": verbatim, "summary": summary, "tags": tags, "source": source},
            ts=now, cause=cause)

    def related(self, text: str, *, exclude: int | None = None, limit: int = 3) -> list[tuple[float, object]]:
        mine = keywords(text)
        if not mine:
            return []
        scored = []
        for idea in self.ledger.query("SELECT * FROM ideas"):
            if idea["id"] == exclude:
                continue
            theirs = keywords(idea["verbatim"])
            overlap = len(mine & theirs)
            if overlap:
                scored.append((overlap / len(mine | theirs), idea))
        scored.sort(key=lambda x: -x[0])
        return [s for s in scored if s[0] >= 0.15][:limit]

    def search(self, query: str, limit: int = 10) -> list:
        like = f"%{query.lower()}%"
        return self.ledger.query(
            "SELECT * FROM ideas WHERE lower(verbatim) LIKE ? OR tags LIKE ? ORDER BY created DESC LIMIT ?",
            like, like, limit)

    def revisit(self, idea_id: int, now: datetime) -> int:
        return self.ledger.record("idea.revisited", "user", {"idea": idea_id}, ts=now)

    def recent(self, limit: int = 10) -> list:
        return self.ledger.query("SELECT * FROM ideas ORDER BY created DESC LIMIT ?", limit)
