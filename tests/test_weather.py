"""The weather: finding the right town, saying it the way a person would, and never keeping a talk waiting."""
import asyncio
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from lifepilot.commands import CommandError
from lifepilot.config import Settings
from lifepilot.core import LifePilot
from lifepilot.home import to_say
from lifepilot.routines import morning_brief
from lifepilot.scheduler import Scheduler
from lifepilot.voice.brief import briefing
from lifepilot.weather import FIND, WeatherError, words

IST = ZoneInfo("Asia/Kolkata")
NOW = datetime(2026, 12, 25, 9, 10, tzinfo=IST)          # a Friday
CHENNAI = {"name": "Chennai", "admin1": "Tamil Nadu", "country_code": "IN", "timezone": "Asia/Kolkata",
           "latitude": 13.08784, "longitude": 80.27847}
SALEMS = [{"name": "Salem", "admin1": "Oregon", "country_code": "US", "timezone": "America/Los_Angeles",
           "latitude": 44.9, "longitude": -123.0},
          {"name": "Salem", "admin1": "Tamil Nadu", "country_code": "IN", "timezone": "Asia/Kolkata",
           "latitude": 11.65, "longitude": 78.16}]


def forecast(first="2026-12-25", offset=19800, rain=lambda day, hour: 0, code=2, wind=12):
    days = [(datetime.fromisoformat(first) + timedelta(days=i)).date().isoformat() for i in range(15)]
    chances = [rain(i, h) for i in range(15) for h in range(24)]
    return {"utc_offset_seconds": offset,
            "current": {"time": f"{first}T09:00", "temperature_2m": 28.6, "apparent_temperature": 33.1, "weather_code": code},
            "hourly": {"time": [f"{d}T{h:02d}:00" for d in days for h in range(24)], "precipitation_probability": chances},
            "daily": {"time": days, "weather_code": [code] * 15, "temperature_2m_max": [31.2] * 15,
                      "temperature_2m_min": [23.8] * 15, "wind_speed_10m_max": [wind] * 15,
                      "precipitation_probability_max": [max(chances[i * 24:i * 24 + 24]) for i in range(15)]}}


class Net:
    """Open-Meteo, played from here. Remembers what it was asked."""

    def __init__(self, places=(CHENNAI,), answer=None):
        self.places, self.answer, self.asked, self.down = list(places), answer or forecast(), [], False

    def __call__(self, url, params):
        self.asked.append((url, params))
        if self.down:
            raise OSError("offline")
        return ({"results": self.places} if self.places else {}) if url == FIND else self.answer


@pytest.fixture
def lp(tmp_path):
    lp = LifePilot(Settings(db_path=tmp_path / "t.db", use_activitywatch=False, shadow_mode=True))
    lp.weather.get = Net()
    lp.now = lambda: NOW
    return lp


def test_it_asks_where_you_live_once_and_then_knows(lp):
    with pytest.raises(CommandError, match="Ask which town"):
        lp.commands.run("weather")
    said = lp.commands.run("live_in", {"place": "chennai"}, actor="concierge", source="call:1", utterance="I'm in Chennai")
    assert said.message.split("\n")[0] == "Home is Chennai, Tamil Nadu."
    assert lp.commands.run("weather").message == ("Chennai, Tamil Nadu: 29°C now, feels like 33°, partly cloudy. "
                                                  "Today 24 to 31°, rain unlikely.")
    set_ = lp.ledger.one("SELECT cause FROM events WHERE type='home.set'")
    why = lp.ledger.one("SELECT payload FROM events WHERE id=?", set_["cause"])
    assert "I'm in Chennai" in why["payload"]                # like every change, it leads back to your words


def test_a_town_heard_wrong_is_asked_about(lp):
    kew = {"name": "Kew", "admin1": "England", "country_code": "GB", "country": "United Kingdom", "timezone": "Europe/London",
           "latitude": 51.48, "longitude": -0.29}
    lp.weather.get = Net([kew])
    said = lp.commands.run("live_in", {"place": "Kew"}, actor="assistant", source="chat:web")
    assert said.needs_confirmation and "Kew, England, United Kingdom, far from here" in said.message
    assert lp.weather.home() is None
    assert lp.commands.run("live_in", {"place": "Kew", "confirm": True}, actor="assistant", source="chat:web").ok   # you do live there
    assert lp.weather.home().name == "Kew"


def test_rain_is_said_with_when_it_comes(lp):
    f = forecast(rain=lambda day, hour: 80 if day == 0 and 16 <= hour <= 20 else 60 if day == 1 and hour == 8 else 5, code=63)
    assert words(f, NOW.date(), NOW).endswith("Today 24 to 31°, 80% chance of rain from about 4 pm.")
    assert words(f, NOW.date(), NOW.replace(hour=17)).endswith("80% chance of rain from now on.")
    assert words(f, NOW.date(), NOW.replace(hour=21)).endswith("rain unlikely.")          # it's over for today
    assert words(f, NOW.date() + timedelta(days=1), NOW) == "Tomorrow rain, 24 to 31°C, 60% chance of rain around 8 am."
    assert words(forecast(wind=55), NOW.date() + timedelta(days=2), NOW) == \
        "Sunday partly cloudy, 24 to 31°C, rain unlikely, wind up to 55 km/h."
    with pytest.raises(WeatherError, match="next 14 days"):
        words(f, NOW.date() + timedelta(days=40), NOW)


def test_days_ahead_and_a_whole_weekend(lp):
    lp.commands.run("live_in", {"place": "Chennai"})
    assert "Tomorrow partly cloudy" in lp.commands.run("weather", {"day": "tomorrow"}).message
    weekend = lp.commands.run("weather", {"day": "2026-12-26", "days": 2}).message.split("\n")
    assert weekend[0] == "Chennai, Tamil Nadu:" and weekend[1].startswith("Tomorrow ") and weekend[2].startswith("Sunday ")


def test_a_place_on_the_other_side_of_the_world_has_its_own_today(lp):
    lp.weather.get = Net(answer=forecast(first="2026-12-24", offset=-5 * 3600))     # New York: still Christmas Eve, 10:40 pm
    said = lp.commands.run("weather", {"place": "New York"}).message
    assert "now" in said and "rain unlikely" in said
    assert "Tomorrow" in lp.commands.run("weather", {"place": "New York", "day": "tomorrow"}).message


def test_the_town_near_you_is_meant_first(lp):
    lp.weather.get = Net(places=SALEMS)
    assert str(lp.weather.find("Salem")) == "Salem, Tamil Nadu"           # your time zone, before it knows your home
    lp.weather.live_in(lp.weather.find("Salem"), now=NOW, actor="user")
    lp.weather.get = Net(places=[SALEMS[0]])
    assert str(lp.weather.find("Salem")) == "Salem, Oregon"               # the only one there is
    lp.weather.get = Net(places=[])
    with pytest.raises(CommandError, match="couldn't find a place called Xyzzy"):
        lp.commands.run("weather", {"place": "Xyzzy"})


def test_talks_and_the_morning_brief_have_it_without_waiting(lp):
    assert "They live in" not in briefing(lp, reason="you tapped", now=NOW)
    lp.commands.run("live_in", {"place": "Chennai"})
    net = lp.weather.get
    before = len(net.asked)
    assert "They live in Chennai, Tamil Nadu. The weather in Chennai: 29°C now" in briefing(lp, reason="you tapped", now=NOW)
    assert "Friday 25 December.\nChennai: 29°C now" in morning_brief(lp, NOW)
    assert len(net.asked) == before                                       # from the copy that's already here


def test_the_heartbeat_keeps_it_fresh_and_gives_a_dead_network_a_rest(lp, monkeypatch):
    tick = lambda: asyncio.run(Scheduler(lp).tick(NOW))
    tick()
    assert lp.weather.get.asked == []                                     # no home yet, so nothing is asked
    lp.commands.run("live_in", {"place": "Chennai"})
    clock = [1_000_000.0]
    monkeypatch.setattr("lifepilot.weather.time.monotonic", lambda: clock[0])
    lp.weather._kept.clear()
    net = lp.weather.get = Net()
    tick(), tick()
    assert len(net.asked) == 1
    net.down, clock[0] = True, clock[0] + 31 * 60
    tick(), tick()
    assert len(net.asked) == 1 + 2 and lp.weather.line(NOW)               # tried twice. An older copy is better than none
    clock[0] += 4 * 3600
    assert lp.weather.line(NOW) is None                                   # but not one from this morning
    with pytest.raises(CommandError, match="isn't answering"):
        lp.commands.run("weather")


def test_a_hiccup_of_the_service_goes_unnoticed(lp):
    class Hiccup(Net):
        def __call__(self, url, params):
            self.down = not self.down                                     # every other time
            return super().__call__(url, params)
    lp.weather.get = Hiccup()
    assert lp.commands.run("live_in", {"place": "Chennai"}).message.startswith("Home is Chennai, Tamil Nadu.\n")
    lp.weather.get = Net()
    lp.weather.get.down = True
    with pytest.raises(CommandError, match="isn't answering right now, so the town isn't saved"):
        lp.commands.run("live_in", {"place": "Pune"})
    assert lp.weather.home().name == "Chennai"


def test_only_the_place_is_sent(lp):
    lp.commands.run("live_in", {"place": "Chennai"})
    (_, find), (_, look) = lp.weather.get.asked
    assert set(find) == {"name", "count"}
    assert set(look) == {"latitude", "longitude", "timezone", "forecast_days", "current", "hourly", "daily"}


def test_a_new_home_screen_suggests_it(lp, monkeypatch):
    monkeypatch.setattr(lp.connections, "ready_agents", lambda: [])       # whatever this computer has installed
    assert to_say(lp, NOW) == ["Remind me to call home at 7", "What's the weather like?", "What can you connect to?",
                               "What can you do?"]
