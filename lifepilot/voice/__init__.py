"""Live voice: the concierge you talk to on a LifePilot call."""
from __future__ import annotations

import importlib.util
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # pragma: no cover
    from ..config import Settings


def missing(s: "Settings") -> str | None:
    """What voice still needs before it can work, or None."""
    if not s.google_api_key:
        return "set GOOGLE_API_KEY to enable voice calls"
    if importlib.util.find_spec("pipecat") is None:
        return "voice calls need: pip install lifepilot[voice-agent]"
    return None
