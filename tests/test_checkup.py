""""Is everything working?" Each part really tried, all at once, and said so that you know what to do."""
import json
import re
import sqlite3
import threading
import time
from collections import namedtuple
from datetime import datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import httpx
import pytest

from lifepilot import __main__ as cli, backup, checkup, voice
from lifepilot.calls import CallManager
from lifepilot.chatmodels import ModelError, Turn
from lifepilot.checkup import Check, summary
from lifepilot.config import Settings
from lifepilot.core import LifePilot
from lifepilot.google_api import GoogleError
from lifepilot.search import SearchError
from lifepilot.voice import concierge
from lifepilot.weather import WeatherError

NOW = datetime(2026, 12, 25, 15, 0, tzinfo=ZoneInfo("Asia/Kolkata"))        # a Friday
Room = namedtuple("Room", "total used free")


class Model:
    provider, model = "gemini", "gemini-x"
    trouble = None

    def respond(self, system, messages, tools):
        if self.trouble:
            raise self.trouble
        return Turn("Yes.")


class Weather:
    trouble = None

    def home(self):
        return "Pune"

    def report(self, name, day, now, days=1):
        if self.trouble:
            raise self.trouble
        return "Pune", "Pune, Maharashtra: clear, 14 to 28 °C"


@pytest.fixture
def lp(tmp_path, monkeypatch):
    lp = LifePilot(Settings(db_path=tmp_path / "data" / "lp.db", use_activitywatch=False, google_api_key="k", chat="off"))
    lp.now = lambda: NOW
    lp.conversation._model = Model()
    lp.weather = Weather()
    lp.search.try_out = lambda: (["Parallel", "Exa"], ["You.com"])
    calls = lp.checkup.calls = CallManager(lp)
    calls.register_device("phone-1", "android", name="Pixel", now=NOW)
    lp.spoke = []

    async def speaks(s, models):
        lp.spoke.append((s, models))
        return "gemini-voice"
    monkeypatch.setattr(voice, "missing", lambda s: None)
    monkeypatch.setattr(concierge, "try_voice", speaks)
    monkeypatch.setattr(checkup.shutil, "disk_usage", lambda p: Room(0, 0, 40 << 30))
    with calls.phone_listening("phone-1"):
        yield lp
    lp.close()


def look(lp, name, now=NOW):
    return next(c for c in lp.checkup(now) if c.name == name)


def test_everything_works(lp):
    checks = lp.checkup(NOW)
    assert {c.state for c in checks} == {"ok"} and lp.spoke == [(lp.s, lp.voice_models)]
    assert summary(checks) == ("Everything works: my voice, the AI model, searching the web, the weather, reminders and calls, "
                               "your phone and the computer I run on.")
    said = {c.name: c.words for c in checks}
    assert said["the AI model"] == "Gemini answers (gemini-x)."
    assert said["searching the web"] == "Parallel and Exa answered. No answer from You.com."
    assert said["the weather"] == "Pune, Maharashtra: clear, 14 to 28 °C."
    assert said["reminders and calls"] == "On. From 11 pm to 7:30 am I only come with what you asked for."
    assert said["the computer I run on"] == "40 GB free, and the last copy of your data is from Friday."
    assert (lp.s.db_path.parent / "backups" / "lifepilot-2026-12-25.db").exists()       # tried, too


def test_what_is_wrong_comes_first_and_says_what_helps(lp, monkeypatch):
    async def refused(s, models):
        raise Exception("1008 API key not valid")
    monkeypatch.setattr(concierge, "try_voice", refused)
    lp.conversation._model.trouble = ModelError("the key for Gemini isn't accepted (GOOGLE_API_KEY in the .env file)")
    said = summary(lp.checkup(NOW))
    assert said.startswith("2 things need a look. My voice: Google didn't accept the key for voice (GOOGLE_API_KEY in the .env file).")
    assert "The AI model: The key for Gemini isn't accepted (GOOGLE_API_KEY in the .env file). Simple requests still work." in said
    assert said.endswith("This works: searching the web, the weather, reminders and calls, your phone and the computer I run on.")


@pytest.mark.parametrize("checks, says", [
    ([Check("my voice", "ok", "")], "Everything works: my voice."),
    ([Check("my voice", "ok", ""), Check("Notion", "wrong", "It wants you to sign in again.")],
     "One thing needs a look. Notion: It wants you to sign in again. This works: my voice."),
    ([Check("my voice", "ok", ""), Check("the weather", "ok", ""), Check("your phone", "off", "No phone is connected yet.")],
     "Everything works: my voice and the weather. No phone is connected yet."),
    ([Check("my voice", "wrong", "No.")], "One thing needs a look. My voice: No.")])
def test_in_a_breath_or_two(checks, says):
    assert summary(checks) == says


def test_what_was_never_set_up_is_no_fault(lp, monkeypatch):
    monkeypatch.setattr(voice, "missing", lambda s: "set GOOGLE_API_KEY to enable voice calls")
    lp.conversation._model = None
    lp.s.search = "off"
    checks = lp.checkup(NOW)
    assert [c.name for c in checks if c.state == "off"] == ["my voice", "the AI model", "searching the web"]
    assert summary(checks).startswith("Everything works: the weather, reminders and calls, your phone and the computer I run on. "
                                      "My voice isn't set up: set GOOGLE_API_KEY to enable voice calls. There's no AI model")


def test_a_talk_that_is_going_on_proves_the_voice(lp):
    with lp.checkup.calls.talks.on(SimpleNamespace(leaving=False)):
        assert look(lp, "my voice").words == "We're talking."
    assert not lp.spoke                                # a second line could be one too many for a free key


def test_the_web_and_the_weather(lp, monkeypatch):
    def nobody():
        raise SearchError("I can't search the web right now, none of the search services answers")
    monkeypatch.setattr(lp.search, "try_out", nobody)
    lp.weather.trouble = WeatherError("the weather service isn't answering right now")
    assert look(lp, "searching the web") == Check("searching the web", "wrong", "I can't search the web right now, none of the search "
                                                                                "services answers.")
    assert look(lp, "the weather").words == "The weather service isn't answering right now."


# ------------------------------------------------------------------ "why didn't you call me?"
def test_it_says_when_it_keeps_quiet(lp):
    lp.s.shadow_mode = True
    said = look(lp, "reminders and calls")
    assert said.state == "wrong" and "practice mode" in said.words and "Say “turn off practice mode”" in said.words
    lp.s.shadow_mode = False
    lp.quiet.begin(NOW + timedelta(hours=2), now=NOW, actor="user")
    assert look(lp, "reminders and calls") == Check("reminders and calls", "ok", "Quiet until 5 pm, as you asked.")


def test_it_says_how_its_last_call_went(lp):
    calls = lp.checkup.calls
    calls.offer("the essay", now=NOW - timedelta(minutes=30))
    calls.expire(NOW)
    assert look(lp, "reminders and calls").words.endswith(" My last call was today 2:30 pm, and you didn't pick up.")
    second = calls.offer("the essay again", now=NOW - timedelta(minutes=10))
    calls.answered(second.call_id, NOW - timedelta(minutes=9))
    calls.offer("you called", direction="incoming", now=NOW - timedelta(minutes=5))
    assert look(lp, "reminders and calls").words.endswith(" My last call was today 2:50 pm, and you picked up.")


def test_a_phone_that_went_quiet(lp, monkeypatch):
    calls = lp.checkup.calls
    asked = []
    monkeypatch.setattr("lifepilot.pair.server_address", lambda s: "https://pc.example.ts.net")
    monkeypatch.setattr(httpx, "get", lambda url, **_: asked.append(url) or httpx.Response(200, request=httpx.Request("GET", url)))
    calls._apps = {"phone-1": (0, time.monotonic() - 200)}               # it tries again within five minutes
    assert look(lp, "your phone").state == "off" and not asked
    calls._apps = {"phone-1": (0, time.monotonic() - 3595)}
    said = look(lp, "your phone")
    assert said.state == "wrong" and said.words.startswith("I haven't heard from it since 2 pm. Is it on")
    assert asked == ["https://pc.example.ts.net/health"]

    def down(url, **_):
        raise httpx.ConnectError("no route")
    monkeypatch.setattr(httpx, "get", down)
    assert look(lp, "your phone").words == ("It can't reach me, because my address doesn't answer. Is Tailscale on, on the computer I "
                                            "run on?")


def test_no_phone_yet(lp):
    lp.checkup.calls.devices = lambda: [{"platform": "web", "name": "Edge"}]
    assert look(lp, "your phone") == Check("your phone", "off", "No phone is connected yet. Open the LifePilot app on it and enter my "
                                                                "address.")


# ------------------------------------------------------------------ the computer
def test_the_computer(lp, monkeypatch):
    log = lp.s.db_path.parent / "uptime.log"
    log.write_text("".join(f"{(NOW - timedelta(minutes=5 * i)).isoformat(timespec='seconds')} ac\n"
                           for i in range(7 * 288, -1, -1) if i % 288 < 144))
    said = look(lp, "the computer I run on")
    assert said.state == "ok" and "It was awake for 50% of the last week." in said.words
    monkeypatch.setattr(checkup.shutil, "disk_usage", lambda p: Room(0, 0, 300 << 20))
    said = look(lp, "the computer I run on")
    assert said.state == "wrong" and said.words.startswith("Its disk is nearly full: 300 MB left.")


def test_data_that_cannot_be_copied(lp, monkeypatch):
    def broken(ledger, to):
        raise sqlite3.DatabaseError("database disk image is malformed")
    monkeypatch.setattr(backup, "copy", broken)
    assert look(lp, "the computer I run on") == Check("the computer I run on", "wrong", "I can't make a copy of your data (database disk "
                                                                                       "image is malformed).")


# ------------------------------------------------------------------ Google and the other apps
def test_google_and_apps(lp, monkeypatch):
    class Google:
        connected = True

        def profile(self):
            raise GoogleError("the sign-in has run out. Connect Google again on the Apps page")
    lp.google = Google()
    states = {"n": {"state": "sign_in", "detail": "Needs you to sign in"}, "t": {"state": "ready", "detail": ""},
              "c": {"state": "trouble", "detail": "I couldn't reach Canva"}, "l": {"state": "off", "detail": "Turned off"}}
    monkeypatch.setattr(lp.connections, "apps", lambda: [{"id": i, "name": name, **states[i]} for i, name in
                                                         (("n", "Notion"), ("t", "Todoist"), ("c", "Canva"), ("l", "Linear"))])
    monkeypatch.setattr(lp.connections, "check", lambda i: states[i])
    checks = lp.checkup(NOW)
    assert [(c.name, c.state, c.words) for c in checks[-4:]] == [
        ("Google Calendar and Gmail", "wrong", "The sign-in has run out. Connect Google again on the Apps page."),
        ("Notion", "wrong", "It wants you to sign in again. That's on the Apps page."), ("Todoist", "ok", "Connected."),
        ("Canva", "wrong", "I couldn't reach Canva.")]


# ------------------------------------------------------------------ nothing holds it up
def test_one_that_hangs_or_breaks_does_not_spoil_the_rest(lp, monkeypatch):
    go = threading.Event()
    monkeypatch.setattr(checkup, "WAIT_S", 0.4)
    monkeypatch.setattr(lp.search, "try_out", lambda: go.wait(10) and ([], []))
    lp.weather.trouble = KeyError("daily")
    started = time.monotonic()
    said = {c.name: (c.state, c.words) for c in lp.checkup(NOW)}
    assert time.monotonic() - started < 3
    go.set()
    assert said["searching the web"] == ("wrong", "It doesn't answer.")
    assert said["the weather"] == ("wrong", "I couldn't check it (KeyError).")
    assert said["the AI model"][0] == "ok"


# ------------------------------------------------------------------ asking for it
def test_the_command_and_its_card(lp):
    from lifepilot.commands import to_read
    lp.conversation._model.trouble = ModelError("I can't get through to Gemini")
    lp.s.search = "off"
    res = lp.commands.run("checkup", {}, source="chat:main", actor="concierge")
    assert res.ok and not res.needs_confirmation and res.message.startswith("One thing needs a look. The AI model: I can't get through")
    card = to_read("checkup", res.message, res.data).splitlines()
    assert card[0] == "✗ The AI model: I can't get through to Gemini. Simple requests still work."
    assert card[1] == "✓ My voice: Google's voice service answers (gemini-voice)."
    assert card[-1] == "– Searching the web is turned off (LIFEPILOT_SEARCH in the .env file)."
    json.dumps(res.as_dict())


@pytest.fixture
def server(monkeypatch):
    """The LifePilot that's running, as the command line sees it."""
    answers = {}

    def post(url, **how):
        answers["asked"] = (url, how["headers"]["Authorization"])
        if isinstance(answers["with"], Exception):
            raise answers["with"]
        return answers["with"]
    monkeypatch.setattr(httpx, "post", post)
    monkeypatch.setenv("LIFEPILOT_API_TOKEN", "t")
    monkeypatch.setenv("LIFEPILOT_HOST", "0.0.0.0")
    return answers


def test_from_the_command_line_the_running_one_checks_itself(server, capsys):
    checks = [{"name": "my voice", "state": "ok", "words": "Google's voice service answers."},
              {"name": "your phone", "state": "off", "words": "No phone is connected yet."}]
    server["with"] = httpx.Response(200, json={"data": {"checks": checks}})
    assert cli.main(["checkup"]) == 0
    assert server["asked"] == ("http://127.0.0.1:8080/v1/commands/checkup", "Bearer t")
    assert capsys.readouterr().out == "OK    My voice: Google's voice service answers.\n-     No phone is connected yet.\n"
    checks[0]["state"] = "wrong"
    server["with"] = httpx.Response(200, json={"data": {"checks": checks}})
    assert cli.main(["checkup"]) == 1 and capsys.readouterr().out.startswith("WRONG My voice")
    server["with"] = httpx.Response(404)
    assert cli.main(["checkup"]) == 1 and "Restart it" in capsys.readouterr().out


def test_from_the_command_line_with_none_running(server, capsys, monkeypatch):
    server["with"] = httpx.ConnectError("refused")
    monkeypatch.setattr(checkup.Checkup, "__call__", lambda self, now: [Check("the weather", "ok", "Fine.")])
    assert cli.main(["checkup"]) == 1
    out = capsys.readouterr().out
    assert re.match(r"WRONG LifePilot isn't running: nothing answers at 127\.0\.0\.1:8080\. .*\nOK    The weather: Fine\.\n", out)
