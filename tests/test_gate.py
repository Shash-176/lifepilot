"""The gate: LifePilot's browser and page reader get out to the internet, and never into your own network."""
import http.client
import http.server
import socket
import threading

import httpx
import pytest

from lifepilot import gate as gates, web
from lifepilot.gate import Gate, WebError, look_up, public
from lifepilot.web import fetch_text


class Site(http.server.BaseHTTPRequestHandler):
    """Any site. It writes down what it was asked."""

    def do_GET(self):  # noqa: N802
        self.server.asked.append((self.command, self.path, dict(self.headers)))
        if self.path.startswith("/go?"):
            self.send_response(302)
            self.send_header("Location", self.path[4:])
            self.end_headers()
            return
        body = b"" if self.path == "/drip" else f"<title>{self.headers['Host']}</title><p>Page {self.path}</p>".encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):  # noqa: N802
        sent = self.rfile.read(int(self.headers["Content-Length"]))
        self.server.asked.append((self.command, self.path, dict(self.headers), sent))
        self.send_response(200)
        self.send_header("Transfer-Encoding", "chunked")
        self.end_headers()
        for part in (b"got ", str(len(sent)).encode(), b""):
            self.wfile.write(b"%x\r\n%s\r\n" % (len(part), part))

    def log_message(self, *a):
        pass


@pytest.fixture
def site():
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Site)
    srv.asked = []
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv
    srv.shutdown()
    srv.server_close()


@pytest.fixture
def way():
    """A gate for which gym.example is the test's own site, and everything else is on your own network."""
    def names(host, port):
        if host != "gym.example":
            raise WebError(gates.OWN_NETWORK)
        return ["127.0.0.1"]
    g = Gate(names)
    yield g
    g.close()


@pytest.fixture(autouse=True)
def straight_out(monkeypatch):
    """This computer has no proxy of its own, unless a test says so."""
    monkeypatch.setattr(gates, "getproxies", dict)


def through(way, **more):
    return httpx.Client(proxy=way.url, trust_env=False, **more)


def test_which_addresses_are_out_on_the_internet():
    for a in ("8.8.8.8", "2606:4700:4700::1111", "::ffff:8.8.8.8", "64:ff9b::808:808"):
        assert public(a), a
    for a in ("127.0.0.1", "10.0.0.5", "172.16.3.4", "192.168.1.1", "169.254.169.254", "100.101.102.103", "0.0.0.0", "::1",
              "fe80::1%eth0", "fd7a:115c:a1e0::1", "::ffff:192.168.1.1", "64:ff9b::c0a8:101", "2002:c0a8:101::1",
              "224.0.0.1", "255.255.255.255", "::"):
        assert not public(a), a


def test_names_on_your_own_network_are_refused(monkeypatch):
    for name in ("localhost", "LOCALHOST.", "router.local", "nas.lan", "pc.tail0123.ts.net", "x.localhost", "127.1", "2130706433"):
        with pytest.raises(WebError, match="own network"):
            look_up(name, 80)
    # one address of a name is enough to refuse it
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: [(2, 1, 6, "", ("8.8.8.8", 80)), (2, 1, 6, "", ("10.0.0.1", 80))])
    with pytest.raises(WebError, match="own network"):
        look_up("both.example", 80)


def test_pages_come_through_it_with_everything_they_send(way, site):
    at = f"http://gym.example:{site.server_address[1]}"
    with through(way) as c:
        r = c.get(at + "/hours?day=mon", headers={"Cookie": "a=1"})
        assert r.text == f"<title>gym.example:{site.server_address[1]}</title><p>Page /hours?day=mon</p>"
        assert c.post(at + "/form", content=b"x" * 200_000).text == "got 200000"
    _, path, headers = site.asked[0]
    assert path == "/hours?day=mon" and headers["Cookie"] == "a=1" and headers["Connection"] == "close"
    assert not [h for h in headers if h.lower().startswith("proxy")]


def test_a_tunnel_for_https_and_web_sockets(way, site):
    port = site.server_address[1]
    c = http.client.HTTPConnection("127.0.0.1", int(way.url.rsplit(":", 1)[1]), timeout=5)
    c.set_tunnel("gym.example", port)
    c.request("GET", "/inside")
    assert b"Page /inside" in c.getresponse().read()
    c.close()
    closed = http.client.HTTPConnection("127.0.0.1", int(way.url.rsplit(":", 1)[1]), timeout=5)
    closed.set_tunnel("router.example", port)
    with pytest.raises(OSError, match="403"):
        closed.connect()
    assert "own network" in way.why("router.example") and len(site.asked) == 1


def test_a_name_that_moves_into_your_network_is_caught_at_the_door(site):
    """The page reader checks an address first. This one is fine then, and points at the router a moment later."""
    answers = [["8.8.8.8"], None]

    def names(host, port):
        found = answers.pop(0)
        if found is None:
            raise WebError(gates.OWN_NETWORK)
        return found
    g = Gate(names)
    try:
        g.look_up("moving.example", 80)
        with through(g) as c:
            r = c.get(f"http://moving.example:{site.server_address[1]}/")
        assert r.status_code == 403 and "own network" in r.text and site.asked == []
    finally:
        g.close()


def test_it_isnt_a_web_server_for_anyone_else(way):
    """A page in your own browser could ask it for something directly. It only speaks to what uses it as a proxy."""
    assert httpx.get(way.url + "/", trust_env=False).status_code == 400
    assert httpx.get(way.url + "/v1/tasks", headers={"Host": "gym.example"}, trust_env=False).status_code == 400


def test_a_site_that_isnt_there_is_said(way):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    with through(way) as c:
        r = c.get(f"http://gym.example:{port}/")
    assert r.status_code == 502 and r.text == "couldn't reach gym.example (ConnectionRefusedError)"


def test_through_the_colleges_proxy(way, site, monkeypatch):
    """Where the web is only reachable through a proxy, the gate goes through that, after checking."""
    college, port = Gate(lambda host, port: ["127.0.0.1"]), site.server_address[1]
    college.own_proxy = lambda scheme, host: None                      # it goes straight out itself
    asked = []
    monkeypatch.setattr(gates, "getproxies", lambda: {"http": college.url.replace("//", "//me:pa%20ss@"),
                                                      "https": college.url})
    monkeypatch.setattr(gates, "proxy_bypass", lambda host: False)
    monkeypatch.setattr(college, "reach", lambda host, p, reach=college.reach: asked.append(host) or reach(host, p))
    try:
        with through(way) as c:
            assert "Page /a" in c.get(f"http://gym.example:{port}/a").text
            assert c.get(f"http://router.example:{port}/").status_code == 403
        c = http.client.HTTPConnection("127.0.0.1", int(way.url.rsplit(":", 1)[1]), timeout=5)
        c.set_tunnel("gym.example", port)
        c.request("GET", "/b")
        assert b"Page /b" in c.getresponse().read()
        c.close()
        assert asked == ["gym.example"] * 2 and [a[1] for a in site.asked] == ["/a", "/b"]
    finally:
        college.close()


# ------------------------------------------------------------- the page reader
def test_the_page_reader_goes_through_it(way, site, monkeypatch):
    monkeypatch.setattr(gates, "_gate", way)
    monkeypatch.setattr(web, "check_public", lambda url: url)          # as if the first look at the address said fine
    at = f"http://gym.example:{site.server_address[1]}"
    page = fetch_text(at + "/hours")
    assert page["text"] == "Page /hours" and page["url"] == at + "/hours"
    with pytest.raises(WebError, match="own network|page answered 403"):
        fetch_text(at + "/go?http://router.example/")


def test_the_page_reader_stops_at_a_page_without_end(monkeypatch):
    sent = []

    def endless():
        while True:
            sent.append(1)
            yield b"<p>more</p>" * 10_000
    monkeypatch.setattr(web, "check_public", lambda url: url)
    client = httpx.Client(transport=httpx.MockTransport(
        lambda req: httpx.Response(200, headers={"content-type": "text/html"}, content=endless())))
    page = fetch_text("https://endless.example/", client=client)
    assert page["text"].endswith("…(cut)") and len(sent) < 40


def test_addresses_with_a_password_in_them_are_refused():
    with pytest.raises(WebError, match="name or password"):
        web.check_public("https://me:secret@gym.example/")
    with pytest.raises(WebError, match="isn't a web address"):
        web.check_public("https://gym.example:99999999/")
