"""The first screen, the pages, and which devices get in without typing a token."""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from lifepilot import pages, pair
from lifepilot.config import Settings
from lifepilot.core import LifePilot
from lifepilot.home import home
from lifepilot.ledger import Ledger
from lifepilot.server import build_api

IST = ZoneInfo("Asia/Kolkata")
NOW = datetime(2026, 12, 21, 15, 0, tzinfo=IST)


@pytest.fixture
def lp():
    return LifePilot(Settings(use_activitywatch=False, shadow_mode=False, user_name="Asha"), Ledger(":memory:"))


@pytest.fixture
def client(lp):
    with TestClient(build_api(lp, token="s3cret", heartbeat_s=None), base_url="http://127.0.0.1:8377",
                    client=("127.0.0.1", 5000)) as c:
        yield c


# ------------------------------------------------------------- what the home screen says
def test_an_empty_day_still_has_something_to_say(lp):
    h = home(lp, NOW)
    assert h["name"] == "Asha" and h["glance"] == []
    assert "What can you do?" in h["say"] and "What can you connect to?" in h["say"] and len(h["say"]) <= 4


def test_a_glance_is_the_few_things_that_matter(lp):
    run = lambda name, **a: lp.commands.run(name, a, now=NOW)  # noqa: E731
    run("add_task", title="Submit essay", due="2026-12-21 17:00")
    run("add_task", title="Pay rent", due="2026-12-21 21:00")
    run("add_task", title="Next week", due="2026-12-28 21:00")
    task = run("add_task", title="Portfolio").data["task_id"]
    run("start_task", task_id=task, timebox_min=25)
    h = home(lp, NOW + timedelta(minutes=10))
    assert [g["text"] for g in h["glance"]] == ["Working on “Portfolio”: 10 of 25 min",
                                                "“Submit essay” is due at 5:00 pm, and 1 more today"]
    assert h["say"][0] == "What should I do next?"
    late = home(lp, NOW + timedelta(hours=3))["glance"]
    assert late[1]["text"].startswith("“Submit essay” is overdue")


def test_the_home_screen_says_what_voice_needs(client):
    auth = {"Authorization": "Bearer s3cret"}
    h = client.get("/v1/home", headers=auth).json()
    assert h["voice"] is False and "GOOGLE_API_KEY" in h["voice_needs"] and h["name"] == "Asha"
    r = client.post("/v1/talk", headers=auth, json={"sdp": "v=0", "type": "offer"})
    assert r.status_code == 501 and client.get("/v1/calls", headers=auth).json() == []
    assert client.get("/v1/home").status_code == 401


# ------------------------------------------------------------- pages
@pytest.mark.parametrize("path", ["/talk", "/call", "/chat", "/apps", "/money"])
def test_pages_need_no_token_and_hold_none(client, path):
    r = client.get(path)
    assert r.status_code == 200 and "LifePilot" in r.text and "s3cret" not in r.text
    assert "frame-ancestors 'none'" in r.headers["content-security-policy"]
    # every page leads to the others
    for other in ("/talk", "/chat", "/apps", "/money"):
        assert f'href="{other}"' in r.text


def test_the_front_door_and_the_files_the_pages_use(client):
    assert client.get("/", follow_redirects=False).headers["location"] == "/talk"
    for name, kind in pages.ASSETS.items():
        r = client.get(f"/static/{name}")
        assert r.status_code == 200 and r.headers["content-type"].startswith(kind.split(";")[0]) and r.content
    for name in ("talk.html", "__init__.py", "..%2fserver.py", "nope.js"):
        assert client.get(f"/static/{name}").status_code == 404


# ------------------------------------------------------------- letting your devices in
@pytest.fixture
def tailscale(monkeypatch):
    monkeypatch.setattr(pair, "_login", (float("-inf"), ""))
    monkeypatch.setattr(pair, "_tailscale", lambda: {
        "Self": {"UserID": 7, "DNSName": "pc.example.ts.net."},
        "User": {"7": {"LoginName": "Asha@example.com"}, "8": {"LoginName": "guest@example.com"}}})


MINE = {"X-LifePilot": "pair"}


def test_this_computer_and_your_tailscale_devices_get_in(client, tailscale):
    assert client.post("/v1/pair", headers=MINE).json() == {"token": "s3cret"}
    via = {"Host": "pc.example.ts.net", "X-Forwarded-For": "100.64.0.9"}
    assert client.post("/v1/pair", headers=MINE | via | {"Tailscale-User-Login": "asha@example.com"}).status_code == 200


@pytest.mark.parametrize("headers", [
    {},                                                                          # a page on another site can't add ours
    MINE | {"Host": "evil.example"},                                             # a name pointed at this computer
    MINE | {"Tailscale-User-Login": "guest@example.com"},                        # someone the computer is shared with
    MINE | {"X-Forwarded-For": "203.0.113.5"},                                   # from outside, through a proxy
    MINE | {"Host": "pc.example.ts.net", "X-Forwarded-Host": "pc.example.ts.net"},   # Funnel, or a tagged device
    MINE | {"Host": "[::1"},
])
def test_nobody_else_does(client, tailscale, headers):
    r = client.post("/v1/pair", headers=headers)
    assert r.status_code == 403 and "s3cret" not in r.text


def test_no_tailscale_login_matches_nobody(client, monkeypatch):
    monkeypatch.setattr(pair, "_login", (float("-inf"), ""))
    monkeypatch.setattr(pair, "_tailscale", dict)
    assert client.post("/v1/pair", headers=MINE | {"Tailscale-User-Login": "asha@example.com"}).status_code == 403


def test_it_can_be_turned_off_and_only_works_when_nothing_else_can_reach_the_server():
    here = {"x-lifepilot": "pair", "host": "127.0.0.1:8377"}
    assert pair.lets_in(Settings(), "127.0.0.1", here)
    assert not pair.lets_in(Settings(trust_my_devices=False), "127.0.0.1", here)
    assert not pair.lets_in(Settings(host="0.0.0.0"), "127.0.0.1", here)
    assert not pair.lets_in(Settings(), "192.168.1.4", here)
