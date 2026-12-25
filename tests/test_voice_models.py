"""Which voice model speaks, when Google's free limits get in the way."""
import math

import pytest

from lifepilot.chatmodels import Trouble
from lifepilot.config import Settings
from lifepilot.core import LifePilot
from lifepilot.ledger import Ledger
from lifepilot.voice import models
from lifepilot.voice.models import VOICE_MODELS, VoiceModels

LIMIT, GONE, SLOW = Trouble("limit", "", 30), Trouble("retired", "", math.inf), Trouble("slow", "", 60)


@pytest.fixture
def clock(monkeypatch):
    class Clock:
        now = 1000.0

        def monotonic(self):
            return self.now
    clock = Clock()
    monkeypatch.setattr(models, "time", clock)
    monkeypatch.setattr(models, "until_googles_midnight", lambda: 5 * 3600.0)
    return clock


def test_yours_comes_first():
    assert VoiceModels().names == list(VOICE_MODELS)
    assert VoiceModels("models/x").names == ["x", *VOICE_MODELS]
    second = VOICE_MODELS[1]
    lp = LifePilot(Settings(use_activitywatch=False, voice_model=f"models/{second}"), Ledger(":memory:"))
    assert lp.voice_models.names == [second, *(m for m in VOICE_MODELS if m != second)] and lp.voice_models.pick() == second


def test_a_limit_of_the_minute_is_over_in_a_minute(clock):
    v = VoiceModels()
    one, two = v.names
    for _ in range(8):
        v.answered(one, 8000)
        clock.now += 5
    assert v.pick() == one and v.lately(one) == 64_000 and v.lately(two) == 0
    v.fails(one, LIMIT)
    assert v.pick() == two and not v.ready(one)
    clock.now += 61
    assert v.pick() == one and v.lately(one) == 0


def test_a_limit_that_comes_early_is_the_days(clock):
    v = VoiceModels()
    one, two = v.names
    v.answered(one, 8000)
    v.fails(one, LIMIT)
    clock.now += 3500
    assert v.pick() == two
    clock.now += 101                           # one attempt an hour finds out whether that was right
    assert v.pick() == one
    v.fails(one, LIMIT)
    v.answered(one, 8000)
    assert v.pick() == one                     # it does work


def test_when_none_can_each_gets_its_turn(clock):
    v = VoiceModels()
    one, two = v.names
    v.fails(one, LIMIT)
    clock.now += 5
    v.fails(two, SLOW)
    for turn in (one, two, one):
        clock.now += 5
        assert v.pick() == turn and not v.ready(turn)
        v.fails(turn, LIMIT)
    clock.now += 55                            # failing again meanwhile says nothing new
    assert not v.ready(one)


def test_one_that_is_gone_is_not_tried_again(clock):
    v = VoiceModels()
    one, two = v.names
    v.fails(one, GONE)
    v.fails(two, LIMIT)
    clock.now += 86400
    assert v.pick() == two and not v.gone
    v.fails(two, GONE)
    assert v.gone and v.pick() in v.names
