"""Which of Google's voice models speaks: the first that can.

Google counts the free limits of each on its own: so many tokens a minute, and for some so many talks a day. When one is at
its limit, has trouble or isn't there any more, the next one takes over, in the middle of a talk if need be.
"""
from __future__ import annotations

import math
import time

from ..chatmodels import Trouble, until_googles_midnight

# With Gemini 4 Live a free key may talk all day, and it does well in the spoken exam. With Gemini Live 1 it's 20 talks a day.
VOICE_MODELS = ("gemini-4-live", "gemini-live-1")
MINUTE_S = 60.0
REST_S = 3600.0        # how long a model stays out whose limit of the day seems to be used up
MUCH = 30_000          # tokens. Google doesn't say which limit it was, but one reached with less than this isn't the minute's


class VoiceModels:
    def __init__(self, first: str = ""):
        self.names = list(dict.fromkeys(m.removeprefix("models/") for m in (first, *VOICE_MODELS) if m))
        self._out: dict[str, tuple[float, float]] = {}       # until when, and since when
        self._used: dict[str, list[tuple[float, int]]] = {m: [] for m in self.names}

    def ready(self, model: str) -> bool:
        return model not in self._out or self._out[model][0] <= time.monotonic()

    def pick(self) -> str:
        """The first that can. When none can, the one that failed the longest ago, because the times are only guesses."""
        there = [m for m in self.names if self._out.get(m, (0,))[0] < math.inf] or self.names
        return next((m for m in there if self.ready(m)), min(there, key=lambda m: self._out[m][1] if m in self._out else 0))

    @property
    def gone(self) -> bool:
        """None of them exists any more."""
        return all(self._out.get(m, (0,))[0] == math.inf for m in self.names)

    def fails(self, model: str, why: Trouble) -> None:
        now, out_s = time.monotonic(), why.out_s or MINUTE_S
        if why.kind == "limit":
            out_s = MINUTE_S if self.lately(model) > MUCH or not self.ready(model) else min(REST_S, until_googles_midnight())
        self._out[model] = (max(now + out_s, self._out.get(model, (0,))[0]), now)

    def answered(self, model: str, tokens: int) -> None:
        """It works, and this answer took so many tokens. What's been said so far counts again each time, and so do the
        instructions and the tools."""
        self._out.pop(model, None)
        self._used[model] = [*self._recent(model), (time.monotonic(), tokens)]

    def lately(self, model: str) -> int:
        """The tokens it has used in the last minute."""
        return sum(tokens for _, tokens in self._recent(model))

    def _recent(self, model: str) -> list[tuple[float, int]]:
        since = time.monotonic() - MINUTE_S
        return [(at, tokens) for at, tokens in self._used[model] if at > since]
