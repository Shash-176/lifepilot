"""Every way into the server, for someone who hasn't got the token, and who on the same computer may read its files."""
import os
import stat
import subprocess

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from lifepilot import pair, private
from lifepilot.config import Settings
from lifepilot.core import LifePilot
from lifepilot.ledger import Ledger
from lifepilot.server import build_api

# What works without the token: the empty pages, their files, signing in to an app with a link that LifePilot made,
# and asking to be let in. Anything else that's new has to ask for it.
OPEN = {("GET", "/health"), ("POST", "/v1/pair"), ("GET", "/"), ("GET", "/talk"), ("GET", "/call"), ("GET", "/chat"),
        ("GET", "/apps"), ("GET", "/money"), ("GET", "/static/{name}"), ("GET", "/connect/{ticket}"),
        ("GET", "/oauth/{issuer}/callback")}


@pytest.fixture
def app():
    return build_api(LifePilot(Settings(use_activitywatch=False), Ledger(":memory:")), token="s3cret", heartbeat_s=None)


def test_every_route_asks_for_the_token(app):
    ways = {(method, route.path) for route in app.routes if isinstance(route, APIRoute) for method in route.methods}
    assert OPEN <= ways and len(ways) > 60
    with TestClient(app, base_url="http://pc.example.ts.net") as client:
        for method, path in sorted(ways - OPEN):
            for name in ("call_id", "conn_id", "approval_id", "event_id", "followup_id", "import_id", "memory_id",
                         "output_id", "name"):
                path = path.replace(f"{{{name}}}", "1")
            assert "{" not in path
            # with everything a route needs, so that nothing but the token is missing
            ask = {"params": {"device": "phone-12345", "q": "rent"}, "json": BODIES.get((method, path))}
            for headers in ({}, {"Authorization": "Bearer nope"}, {"Authorization": "Bearer "},
                            {"Authorization": "s3cret"}, {"Authorization": "Basic czNjcmV0"}, {"Cookie": "token=s3cret"}):
                r = client.request(method, path, headers=headers, **ask)
                assert r.status_code == 401, (method, path, headers, r.status_code, r.text)
                assert r.json() == {"detail": "missing or wrong token"}


BODIES = {
    ("POST", "/v1/capture"): {"text": "tea 20"}, ("POST", "/v1/commands/1"): {"args": {}},
    ("POST", "/v1/finance/import"): {"text": "a,b"}, ("POST", "/v1/finance/sms"): {"messages": [{"text": "x"}]},
    ("POST", "/v1/devices"): {"device": "phone-12345", "platform": "web"}, ("POST", "/v1/calls/1/rate"): {"worth_it": True},
    ("POST", "/v1/talk"): {"sdp": "v=0", "type": "offer"}, ("POST", "/v1/calls/1/webrtc"): {"sdp": "v=0", "type": "offer"},
    ("PATCH", "/v1/calls/1/webrtc"): {"pc_id": "1", "candidates": []}, ("PUT", "/v1/rules"): {"command": "add_task"},
    ("DELETE", "/v1/rules"): {"command": "add_task"}, ("POST", "/v1/approvals/1"): {"answer": "deny"},
    ("POST", "/v1/chat"): {"text": "hello"}, ("POST", "/v1/phone/did"): {"device": "phone-12345", "id": "1", "ok": True},
    ("POST", "/v1/memories"): {"text": "x"}, ("PUT", "/v1/memories/1"): {"text": "x"},
    ("POST", "/v1/connections"): {"known": "notion"}, ("PATCH", "/v1/connections/1"): {"enabled": False},
    ("PUT", "/v1/connections/1/key"): {"key": "k"}, ("POST", "/v1/google/signin"): {},
}


def test_nothing_from_another_company_runs_where_the_token_is(app):
    with TestClient(app) as client:
        for path in ("/docs", "/redoc"):                      # FastAPI's own, which load their script from elsewhere
            assert client.get(path).status_code == 404
        for path in ("/talk", "/chat", "/apps", "/money"):
            page = client.get(path)
            assert 'src="http' not in page.text and "script-src 'self' 'unsafe-inline'" in page.headers["content-security-policy"]


# ------------------------------------------------------------- a website that points its own name at this computer
@pytest.mark.parametrize("host, status", [("pc.example.ts.net", 200), ("PC.example.ts.net:443", 200), ("evil.example:8080", 403),
                                          ("127.0.0.1:8080", 403), ("pc.other.ts.net", 403), ("", 403)])
def test_a_tailscale_login_counts_only_under_this_computers_own_name(app, monkeypatch, host, status):
    monkeypatch.setattr(pair, "_kept", (float("-inf"), {}))
    monkeypatch.setattr(pair, "_tailscale", lambda: {"Self": {"UserID": 7, "DNSName": "pc.example.ts.net."},
                                                     "User": {"7": {"LoginName": "asha@example.com"}}})
    with TestClient(app, client=("127.0.0.1", 5000)) as client:
        r = client.post("/v1/pair", headers={"X-LifePilot": "pair", "Tailscale-User-Login": "asha@example.com", "Host": host})
    assert r.status_code == status and ("s3cret" in r.text) == (status == 200)


def test_an_address_of_your_own_counts_as_well(monkeypatch):
    monkeypatch.setattr(pair, "_kept", (float("-inf"), {}))
    monkeypatch.setattr(pair, "_tailscale", lambda: {"Self": {"UserID": 7}, "User": {"7": {"LoginName": "asha@example.com"}}})
    ask = {"x-lifepilot": "pair", "tailscale-user-login": "asha@example.com", "host": "life.example.org"}
    assert pair.lets_in(Settings(public_url="https://life.example.org"), "127.0.0.1", ask)
    assert not pair.lets_in(Settings(), "127.0.0.1", ask)
    assert not pair.lets_in(Settings(), "127.0.0.1", ask | {"host": ""})          # this computer has no name of its own


# ------------------------------------------------------------- other accounts on this computer
@pytest.fixture
def mine(tmp_path):
    folder = tmp_path / "data"
    (folder / "connections").mkdir(parents=True)
    (folder / "lifepilot.db").write_text("a day")
    (folder / "connections" / "keys.json").write_text("a key")
    return folder


@pytest.mark.skipif(os.name == "nt", reason="Windows does this its own way")
def test_only_you_can_open_the_data_folder(mine):
    mine.chmod(0o755)
    secrets = mine / ".env"
    secrets.write_text("TOKEN=x")
    private.only_yours(mine)
    private.only_yours(secrets)
    private.only_yours(mine / "nothing-there")
    assert stat.S_IMODE(mine.stat().st_mode) == 0o700 and stat.S_IMODE(secrets.stat().st_mode) == 0o600
    assert (mine / "connections" / "keys.json").read_text() == "a key"


@pytest.mark.skipif(os.name != "nt", reason="only on Windows")
def test_only_you_can_open_the_data_folder_on_windows(mine):
    def who(path):
        return subprocess.run(["icacls", str(path)], capture_output=True, text=True, errors="replace", check=True).stdout

    subprocess.run(["icacls", str(mine.parent), "/grant", "*S-1-1-0:(OI)(CI)RX"], capture_output=True, check=True)    # everyone
    deep = mine / "connections" / "keys.json"
    before = who(deep)
    private.only_yours(mine)
    after = who(deep)
    assert before.count(":(I)") >= 4 and after.count(":(I)") == 3, (before, after)     # you, the system, the administrators
    assert deep.read_text() == "a key"
    (mine / "new.json").write_text("made later")
    assert who(mine / "new.json").count(":(I)") == 3
    private.only_yours(mine)                                     # again at every start, which changes nothing
    assert who(deep) == after


def test_a_drive_that_keeps_nobody_out_is_no_reason_not_to_start(mine, monkeypatch, caplog):
    def no(*_, **__):
        raise PermissionError("not yours")

    monkeypatch.setattr(private.Path, "chmod", no)
    monkeypatch.setattr(private, "_run", no)
    private.only_yours(mine)
    assert "may be able to read" in caplog.text
