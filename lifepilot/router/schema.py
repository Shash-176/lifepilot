"""What the capture router produces. Rules and LLM routers return the same shape."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal

Kind = Literal["task", "money", "idea", "note"]

CATEGORIES = [
    "groceries", "food", "transport", "clothing", "education", "subscriptions",
    "entertainment", "bills", "health", "shopping", "personal", "other",
]


@dataclass
class Item:
    kind: Kind
    text: str                         # the original words for this item
    # task
    title: str | None = None
    due: datetime | None = None
    due_label: str | None = None      # "today 5:00 pm", "tomorrow"
    priority: str | None = None       # high | medium | low
    est_min: int | None = None
    task_kind: str | None = None      # coding, study, quick, ... (estimates are learned per kind)
    fixed: bool = False               # it happens at that time (a class), and isn't to be done by then
    # money
    amount_paise: int | None = None
    merchant: str | None = None
    category: str | None = None
    confidence: float | None = None
    # why the router decided this, in plain words
    reasons: list[str] = field(default_factory=list)

    @property
    def amount_rupees(self) -> float:
        return (self.amount_paise or 0) / 100

    def why(self) -> str:
        return "; ".join(self.reasons)
