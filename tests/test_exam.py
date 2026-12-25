"""The exam (exam/) rehearsed: every everyday request, with the steps a perfect model would take.

This checks LifePilot's side of each one, and that the exam's own checks notice when it goes wrong. How well a real model
does is measured with `python -m exam`.
"""
import asyncio

import pytest

from exam.__main__ import Perfect, Result, typed
from exam.cases import CASES
from exam.world import Said, scratch
from lifepilot.config import Settings

OFFLINE = [c for c in CASES if not c.online]


@pytest.mark.parametrize("case", OFFLINE, ids=lambda c: c.name)
def test_the_right_steps_do_the_right_thing(case):
    r = asyncio.run(typed(case, Settings(), lambda w: Perfect(w, case.ideal)))
    assert not r.wrong, (r.wrong, r.said)


def test_the_checks_notice_when_nothing_happens():
    """A model that only talks fails every case that asks for something."""
    talk_only = {c.name for c in OFFLINE if all(isinstance(s, str) for s in c.ideal)}
    passed = {c.name for c in OFFLINE if not asyncio.run(typed(c, Settings(), lambda w: Perfect(w, ("Sure, done!",) * 3))).wrong}
    # these are about not doing something, so doing nothing is right
    assert passed <= talk_only | {"does it fit", "change your mind", "nobody by that name", "not done after all"}, passed


def test_nothing_of_yours_is_in_the_made_up_world(tmp_path):
    mine = Settings(user_name="Someone", telegram_token="t", api_token="real", db_path=tmp_path / "mine.db", google_api_key="key")
    w = scratch(mine)
    s = w.lp.s
    assert s.google_api_key == "key" and s.user_name == "Asha"
    assert not s.telegram_token and s.api_token != "real" and s.db_path != mine.db_path and not mine.db_path.exists()
    assert str(w.folder.name) in str(s.db_path)
    w.lp.ledger.db.close()
    w.folder.cleanup()


# ------------------------------------------------------------------ out loud
def test_every_spoken_line_has_a_recording():
    pytest.importorskip("av")
    from exam import aloud
    lines = list(aloud.lines(CASES))
    assert len(lines) > 12
    for words in lines:
        s = aloud.sound(words)
        assert 0.4 < len(s) / aloud.RATE < 6 and 6000 < abs(s).max() < 32700, words
    assert {aloud.clip(w).name for w in lines} == {p.name for p in aloud.VOICES.glob("*.ogg")}


def test_the_spoken_exam_starts(monkeypatch, tmp_path):
    """From the command line to its first case, and in words when something's missing."""
    pytest.importorskip("av")
    pytest.importorskip("pipecat")
    from exam import __main__ as exam, aloud
    env, asked = tmp_path / "exam.env", []

    async def one(case, real, model=None, models=None):
        asked.append((case.name, real.google_api_key, models.names))
        return Result(case, [], [Said("Done.", [], False, 0.5, 0)])
    monkeypatch.setattr(aloud, "one", one)
    monkeypatch.setattr("sys.argv", ["exam", "--aloud", "--env", str(env), "--only", "log a payment"])
    monkeypatch.setenv("GOOGLE_API_KEY", "k")
    monkeypatch.setenv("LIFEPILOT_VOICE_MODEL", "models/gemini-x")
    env.write_text("")
    assert asyncio.run(exam.main()) == 0 and asked == [("log a payment", "k", ["gemini-x"])]
    monkeypatch.setenv("GOOGLE_API_KEY", "")
    with pytest.raises(SystemExit, match="GOOGLE_API_KEY"):
        asyncio.run(exam.main())


@pytest.mark.parametrize("name", ["text someone", "log a payment", "cutting in", "saying goodbye", "a break in the line", "a call from it"])
def test_the_spoken_exam_rehearsed(name):
    """The same call, with a stand-in for Google's service that takes a perfect model's steps."""
    pytest.importorskip("pipecat.services.google.gemini_live.llm")
    pytest.importorskip("aiortc")
    from fake_live import FakeLive

    from exam import aloud
    real = Settings(google_api_key="test-key")

    async def go():
        async with FakeLive() as live:
            steps = list(next((c.ideal for c in CASES if c.name == name), ()))

            async def model(w, call, words):
                await live.connected()
                if name == "a break in the line":
                    return await live.say("Noted." if words == "paid" else "That you paid 450 to Blinkit.", 0.5)
                if name in ("cutting in", "saying goodbye", "a call from it"):
                    if words == "picked up":
                        await live.until(lambda: any("Speak first" in t for t in live.texts) and live.answer_wanted)
                        await live.say("Your history essay is due at five.", 0.5)
                    elif words == "story":
                        await live.say("Once upon a time there was a crow.", 8, finish=False)
                    elif words == "stop":
                        await live.interrupted()
                    else:
                        await live.say("Bye!", 0.3, finish=False)
                        await live.call("end_call", outcome="done")
                        await live.finish()
                    return
                await live.heard(words)
                while steps:
                    step = steps.pop(0)
                    if isinstance(step, str):
                        return await live.say(step, 0.5)
                    await live.asks(step.tool, **step.for_(w))

            case = next((c for c in CASES if c.name == name), None)
            if case:
                return await aloud.one(case, real, model)
            return await aloud.extra(next(e for e in aloud.EXTRAS if e.name == name), real, model)

    r = asyncio.run(asyncio.wait_for(go(), 60))
    assert not r.wrong, (r.wrong, r.said)
