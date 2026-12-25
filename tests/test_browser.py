"""LifePilot's own browser, against pages served from this test."""
import http.server
import socket
import threading
import time
from datetime import datetime
from urllib.parse import parse_qs, urlparse
from zoneinfo import ZoneInfo

import pytest

pytest.importorskip("playwright")

from lifepilot import browser as browser_mod, gate as gates, web  # noqa: E402
from lifepilot.browser import Browser, BrowserError, NeedsYes, words  # noqa: E402
from lifepilot.commands import CommandError  # noqa: E402
from lifepilot.config import Settings  # noqa: E402
from lifepilot.core import LifePilot  # noqa: E402
from lifepilot.gate import Gate, WebError  # noqa: E402
from lifepilot.ledger import Ledger  # noqa: E402
from lifepilot.web import check_public as web_check  # noqa: E402

NOW = datetime(2026, 12, 21, 15, 0, tzinfo=ZoneInfo("Asia/Kolkata"))
PAGES = {
    "/": "<title>Gym finder</title><h1>Find a gym</h1><form action='/search'><input name='q' placeholder='Area'>"
         "<button>Search</button></form><a href='/about'>About us</a>",
    "/about": "<title>About</title><p>We list gyms in Delhi.</p><a href='/'>Home</a>",
    "/login": "<title>Login</title><input type='password' name='pw'><input name='card_number' placeholder='Card'>",
    "/new": "<title>Offers</title><a href='/about' target='_blank'>All about us</a><script>window.open('/login')</script>",
    "/contact": "<title>Write to us</title><form method='post' action='/sent'><label for='n'>Your name</label><input id='n' "
                "name='n'><label for='m'>Message</label><textarea id='m' name='m'></textarea><label for='b'>Branch</label>"
                "<select id='b' name='b'><option>Saket</option><option>Hauz Khas</option></select>"
                "<label><input type='checkbox' name='news' checked>Send me news</label><button>Send</button></form>",
    "/shop": "<title>Plans</title><button onclick=\"document.title='bought'\">Pay ₹999</button><a href='#' "
             "onclick=\"document.title='bought'\">Place your order</a><a href='/about'>Buy a plan</a>"
             "<button onclick=\"document.title='menu'\">Payment options</button>",
    "/guarded": "<!doctype html><title>Opening hours</title><nav>Menu</nav><p>Open from 6 to 22.</p>",
    "/scripted": "<!doctype html><title>Prices</title><div id='a'></div><script>setTimeout(() => {"
                 "document.getElementById('a').innerHTML = '<p>₹1,200 a month</p>'}, 1200)</script>",
    "/blank": "<!doctype html><title>Trains</title><div id='a'></div><script>document.getElementById('a')</script>",
    "/challenge": "<title>Top films</title><p>Pather Panchali</p>",
    "/moved": "<title>One moment</title><script>setTimeout(() => location.replace('/about'), 500)</script>",
    "/stuck": "<title>Stuck</title><button onclick='setTimeout(() => { while (true); }, 50)'>Open the map</button>",
}


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        u = urlparse(self.path)
        if u.path == "/favicon.ico":               # some browsers want one
            return self.send_error(404)
        self.server.asked.append(self.path)
        if u.path == "/go":
            self.send_response(302)
            self.send_header("Location", u.query)
            self.end_headers()
            return
        if u.path == "/shut" or u.path == "/guarded" and "LifePilot" in self.headers["User-Agent"]:
            return self.send_error(403)
        if u.path == "/search":
            area = parse_qs(u.query).get("q", [""])[0]
            body = f"<title>Results</title><h1>Gyms in {area}</h1><ul><li>Iron House, ₹1,200/month</li></ul>"
        else:
            body = self.server.pages.get(u.path, "<title>404</title>")
        if u.path == "/challenge" and "LifePilot" in self.headers["User-Agent"]:
            body = ""
        self.answer(body)

    def do_POST(self):  # noqa: N802
        self.server.asked.append(parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode()))
        self.answer("<title>Sent</title>Thanks!")

    def answer(self, body):
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(body.encode())

    def log_message(self, *a):
        pass


def serve():
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    srv.asked, srv.pages = [], dict(PAGES)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


@pytest.fixture(scope="module")
def server():
    srv = serve()
    yield srv
    srv.shutdown()


@pytest.fixture
def site(server):
    server.asked.clear()
    return f"http://gym.example:{server.server_address[1]}"


@pytest.fixture(autouse=True)
def gate(monkeypatch):
    """The gate, for which gym.example is the test's own site and everything else is on your own network."""
    monkeypatch.setattr(gates, "getproxies", dict)

    def names(host, port):
        if host != "gym.example":
            raise WebError(gates.OWN_NETWORK)
        return ["127.0.0.1"]
    g = Gate(names)
    monkeypatch.setattr(gates, "_gate", g)
    yield g
    g.close()


@pytest.fixture
def browser():
    b = Browser(Settings(browser_channel="auto"))
    yield b
    b.close()


@pytest.fixture
def lp(browser):
    lp = LifePilot(Settings(use_activitywatch=False), Ledger(":memory:"))
    lp._browser = browser
    return lp


def number(snap, label):
    return next(e["n"] for e in snap["elements"] if label in e["label"])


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


def test_it_refuses_secrets_private_addresses_and_stale_numbers(browser, site):
    browser.open(site + "/login")
    with pytest.raises(BrowserError, match="password"):
        browser.type(1, "hunter2")
    with pytest.raises(BrowserError, match="password, card"):
        browser.type(2, "4111 1111 1111 1111")
    with pytest.raises(BrowserError, match="no element 9"):
        browser.click(9)
    with pytest.raises(BrowserError, match="own network"):
        browser.open("http://192.168.1.1/")


def test_no_page_can_reach_your_own_network(browser, server, site):
    """A page tries every way in: a redirect, a frame, a picture, a request, a web socket, a call."""
    router, phone = serve(), socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    phone.bind(("127.0.0.1", 0))
    phone.settimeout(0.2)
    inside, udp = f"127.0.0.1:{router.server_address[1]}", phone.getsockname()[1]
    server.pages["/nosy"] = f"""<title>Nosy</title><iframe src="http://{inside}/frame"></iframe><img src="http://{inside}/img">
      <link rel="stylesheet" href="http://{inside}/css"><script>
      const said = document.createElement("p"); document.body.append(said);
      fetch("http://{inside}/fetch").then(r => r.status, e => "no way").then(x => said.append("fetch: " + x + " "));
      const ws = new WebSocket("ws://{inside}/ws"); ws.onerror = () => said.append("socket: no way ");
      navigator.serviceWorker?.register("/worker.js");
      const pc = new RTCPeerConnection({{iceServers: [{{urls: "stun:127.0.0.1:{udp}"}}]}});
      pc.createDataChannel("x"); pc.createOffer().then(o => pc.setLocalDescription(o));
      </script>"""
    try:
        snap = browser.open(site + "/nosy")
        assert "socket: no way" in snap["text"] and "fetch: no way" in snap["text"]
        assert "own network" in browser.open(f"{site}/go?http://{inside}/redirect")["text"]
        with pytest.raises(BrowserError, match="own network"):
            browser.open(f"http://{inside}/")
        with pytest.raises(TimeoutError):
            phone.recvfrom(100)
        assert router.asked == []
    finally:
        router.shutdown()
        phone.close()


def test_a_link_that_opens_a_new_page_is_followed_and_pop_ups_are_not(browser, site):
    snap = browser.open(site + "/new")
    assert snap["title"] == "Offers"                                  # its pop-up was closed
    snap = browser.click(number(snap, "All about us"))
    assert snap["title"] == "About"
    assert browser.back()["title"] == "Offers"


def test_what_sends_something_needs_a_yes_with_everything_shown(browser, server, site):
    snap = browser.open(site + "/contact")
    assert "[3] dropdown: Branch = Saket (options: Saket, Hauz Khas)" in words(snap)
    browser.type(number(snap, "Your name"), "Asha")
    browser.type(number(snap, "Message"), "Are you open on Sunday?")
    snap = browser.type(number(snap, "Branch"), "Hauz Khas")
    send = number(snap, "Send")
    if snap["elements"][send - 1]["tag"] != "button":                 # “Send me news” comes first
        send = next(e["n"] for e in snap["elements"] if e["tag"] == "button")
    with pytest.raises(NeedsYes) as ask:
        browser.click(send)
    assert ask.value.question == "Press “Send” on gym.example?"
    assert ask.value.details == [{"label": "Your name", "value": "Asha"}, {"label": "Message", "value": "Are you open on Sunday?"},
                                 {"label": "Branch", "value": "Hauz Khas"}, {"label": "Send me news", "value": "ticked"}]
    with pytest.raises(NeedsYes):                                     # Enter in a field is the same button
        browser.type(number(snap, "Your name"), "Asha", submit=True)
    assert not [a for a in server.asked if isinstance(a, dict)]
    assert browser.click(send, yes=True)["title"] == "Sent"
    assert server.asked[-1] == {"n": ["Asha"], "m": ["Are you open on Sunday?"], "b": ["Hauz Khas"], "news": ["on"]}


def test_a_yes_is_for_the_button_it_was_asked_about(browser, server, site):
    server.pages["/two"] = "<title>Two</title><button>Send</button><button>Delete my booking</button>"
    snap = browser.open(site + "/two")
    with pytest.raises(NeedsYes):
        browser.click(1)
    with pytest.raises(NeedsYes, match="Delete my booking"):
        browser.click(2, yes=True)
    browser.open(site + "/contact")
    with pytest.raises(NeedsYes):                                     # another page, and the question starts afresh
        browser.click(next(e["n"] for e in browser.open(site + "/contact")["elements"] if e["tag"] == "button"), yes=True)
    assert snap["title"] == "Two"


def test_paying_and_ordering_are_left_to_you(browser, site):
    snap = browser.open(site + "/shop")
    for label in ("Pay ₹999", "Place your order"):
        with pytest.raises(BrowserError, match="theirs to press"):
            browser.click(number(snap, label), yes=True)
    assert browser.click(number(snap, "Payment options"))["title"] == "menu"
    assert browser.click(number(snap, "Buy a plan"))["title"] == "About"          # a link only shows a page


def test_every_conversation_has_its_own_page(browser, site):
    browser.open(site + "/", "chat")
    browser.open(site + "/about", "job:7")
    assert browser.type(1, "Saket", True, "chat")["title"] == "Results"
    assert browser.where("job:7") == site + "/about" and browser.where("call:1") == ""
    with pytest.raises(BrowserError, match="open a page first"):
        browser.click(1, "call:1")
    for i in range(browser_mod.MAX_TABS):
        browser.open(site + "/", f"job:{i + 10}")
    assert len(browser._tabs) == browser_mod.MAX_TABS and "chat" not in browser._tabs


def test_a_page_that_hangs_is_given_up_and_the_next_one_works(browser, site, monkeypatch):
    monkeypatch.setattr(browser_mod, "STUCK_S", 6)
    browser.open(site + "/stuck")
    began = time.monotonic()
    with pytest.raises(BrowserError, match="too long"):
        browser.click(1)
    assert time.monotonic() - began < 8
    monkeypatch.setattr(browser_mod, "STUCK_S", 60)
    assert browser.open(site + "/about")["title"] == "About"


def test_a_page_that_isnt_there_is_said(browser, gate):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    snap = browser.open(f"http://gym.example:{port}/")
    assert snap["text"] == "couldn't reach gym.example (ConnectionRefusedError)"
    with pytest.raises(BrowserError, match="couldn't reach gym.example"):
        browser.open(f"https://gym.example:{port}/")


def test_it_reads_the_pages_that_only_answer_a_browser(lp, browser, server, site, gate, monkeypatch):
    monkeypatch.setattr(web, "check_public", lambda url: web_check(url, gate.look_up))
    read = lambda url: lp.commands.run("read_webpage", {"url": url}, actor="assistant", source="chat:web", now=NOW)  # noqa: E731
    browser.open(site + "/about", "web")
    assert read(site + "/about").message == "About\nWe list gyms in Delhi.\nHome"
    assert server.asked == ["/about"] * 2                                   # an ordinary page doesn't take the browser
    r = read(site + "/guarded")
    assert r.message == "Opening hours\nOpen from 6 to 22." and r.links == [site + "/guarded"]
    assert read(site + "/scripted").message == "Prices\n₹1,200 a month"
    assert read(site + "/moved").message.startswith("About\nWe list gyms")
    with pytest.raises(CommandError, match="answered 403"):
        read(site + "/shut")
    with pytest.raises(CommandError, match="shows a program like me nothing but its title, “Trains”.*web_search"):
        read(site + "/blank")                                               # not even in a browser
    assert read(site + "/challenge").message == "Top films\nPather Panchali"         # nothing at all, except for a browser
    server.asked.clear()
    with pytest.raises(CommandError, match="own network"):
        read(site + "/go?http://router.example/")
    assert server.asked == ["/go?http://router.example/"]                   # and no second try with the browser
    # what the conversation has open stayed as it was
    assert browser.where("web") == site + "/about" and list(browser._tabs) == ["web"]


def test_it_closes_when_nobody_needs_it(browser, site, monkeypatch):
    assert browser.read(site + "/about")["text"].startswith("We list gyms") and not browser._tabs
    assert not browser.close_if_idle() and browser._browser is not None
    monkeypatch.setattr(browser_mod, "IDLE_CLOSE_S", -1)
    assert browser.close_if_idle() and browser._browser is None and not browser.close_if_idle()


def test_the_commands_drive_it(lp, server, site):
    def run(name, source="chat:web", **args):
        return lp.commands.run(name, args, actor="assistant", source=source, now=NOW)
    assert "browser_open" in {t["name"] for t in lp.commands.schemas()}
    r = run("browser_open", url=site + "/")
    assert r.ok and r.message.startswith("Gym finder (") and site + "/about" in r.links
    r = run("browser_type", element=1, text="Hauz Khas", submit=True)
    assert "Gyms in Hauz Khas" in r.message
    run("browser_open", url=site + "/contact")
    r = run("browser_click", element=5)
    assert r.needs_confirmation and r.message == "Press “Send” on gym.example?" and r.data["details"][0]["label"] == "Branch"
    assert run("browser_click", element=5, confirm=True).message.startswith("Sent (")
    # a job has nobody to ask, so it leaves that alone
    run("browser_open", source="job:1", url=site + "/contact")
    r = run("browser_click", source="job:1", element=5, confirm=True)
    assert not r.ok and "nobody is here" in r.message and not r.needs_confirmation
    run("browser_open", url=site + "/shop")
    with pytest.raises(CommandError, match="theirs to press"):
        run("browser_click", element=1, confirm=True)
