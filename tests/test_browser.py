"""The laptop browser, against pages served from this test."""
import http.server
import threading
from urllib.parse import parse_qs, urlparse

import pytest

pytest.importorskip("playwright")

from lifepilot.browser import Browser, BrowserError, words  # noqa: E402
from lifepilot.config import Settings  # noqa: E402
from lifepilot.web import WebError  # noqa: E402

PAGES = {
    "/": "<title>Gym finder</title><h1>Find a gym</h1><form action='/search'><input name='q' placeholder='Area'>"
         "<button>Search</button></form><a href='/about'>About us</a>"
         "<img src='http://blocked.example/pixel.png'>",
    "/about": "<title>About</title><p>We list gyms in Delhi.</p><a href='/'>Home</a>",
    "/login": "<title>Login</title><input type='password' name='pw'><input name='card_number' placeholder='Card'>",
}


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        u = urlparse(self.path)
        if u.path == "/search":
            area = parse_qs(u.query).get("q", [""])[0]
            body = f"<title>Results</title><h1>Gyms in {area}</h1><ul><li>Iron House, ₹1,200/month</li></ul>"
        else:
            body = PAGES.get(u.path, "<title>404</title>")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(body.encode())

    def log_message(self, *a):
        pass


@pytest.fixture(scope="module")
def site():
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


@pytest.fixture
def browser():
    blocked = []

    def check(url):
        if "blocked.example" in url:
            blocked.append(url)
            raise WebError("own network")
        return url
    b = Browser(Settings(browser_channel="auto"), check=check)
    b.blocked = blocked
    yield b
    b.close()


def test_search_a_site_by_typing_and_clicking(browser, site):
    snap = browser.open(site + "/")
    text = words(snap)
    assert snap["title"] == "Gym finder" and "Find a gym" in snap["text"]
    assert "[1] text field: Area" in text and "[2] button: Search" in text and "[3] link: About us" in text
    snap = browser.type(1, "Saket", submit=True)
    assert snap["title"] == "Results" and "Iron House, ₹1,200/month" in snap["text"]
    snap = browser.back()
    assert snap["title"] == "Gym finder"
    snap = browser.click(3)
    assert snap["title"] == "About"
    assert any("blocked.example" in u for u in browser.blocked)      # the guard saw and refused the image


def test_it_refuses_secrets_private_addresses_and_stale_numbers(browser, site):
    browser.open(site + "/login")
    with pytest.raises(BrowserError, match="password"):
        browser.type(1, "hunter2")
    with pytest.raises(BrowserError, match="password, card"):
        browser.type(2, "4111 1111 1111 1111")
    with pytest.raises(BrowserError, match="no element 9"):
        browser.click(9)
    real = Browser(Settings(browser_channel="auto"))
    with pytest.raises(BrowserError, match="own network"):
        real.open("http://192.168.1.1/")


def test_the_commands_drive_it(site, monkeypatch):
    from datetime import datetime
    from zoneinfo import ZoneInfo

    from lifepilot.core import LifePilot
    from lifepilot.ledger import Ledger
    lp = LifePilot(Settings(use_activitywatch=False, browser_channel="auto"), Ledger(":memory:"))
    lp._browser = Browser(lp.s, check=lambda u: u)
    now = datetime(2026, 12, 21, 15, 0, tzinfo=ZoneInfo("Asia/Kolkata"))
    try:
        assert "browser_open" in {t["name"] for t in lp.commands.schemas()}
        r = lp.commands.run("browser_open", {"url": site + "/"}, actor="assistant", source="job:1", now=now)
        assert r.ok and r.message.startswith("Gym finder (")
        r = lp.commands.run("browser_type", {"element": 1, "text": "Hauz Khas", "submit": True},
                            actor="assistant", source="job:1", now=now)
        assert "Gyms in Hauz Khas" in r.message
    finally:
        lp._browser.close()
