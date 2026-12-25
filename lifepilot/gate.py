"""The way out to the web for LifePilot's own browser and page reader: public addresses only.

A web page can send a browser anywhere: with a redirect, a picture, a script, or a name that suddenly points at your
router. So neither of them goes out by itself. Both go through this small proxy on the same computer. It looks each
name up, refuses whatever is on your own network (this computer, the router, your other Tailscale devices), and
connects to exactly the address it checked, so nothing can change in between.

If this computer reaches the web through a proxy itself, as in some colleges and offices, the gate goes through that.
"""
from __future__ import annotations

import base64
import contextlib
import http.client
import ipaddress
import logging
import re
import socket
import socketserver
import threading
import time
from http.server import BaseHTTPRequestHandler
from typing import Callable
from urllib.parse import SplitResult, unquote, urlsplit, urlunsplit
from urllib.request import getproxies, proxy_bypass

log = logging.getLogger(__name__)

CONNECT_S = 15
IDLE_S = 120
MAX_SENT = 5_000_000          # the most a page may send in one plain http request
OWN_NETWORK = "that's an address on your own network, which I don't read"
_NAT64 = ipaddress.ip_network("64:ff9b::/96")
_NUMBERS = re.compile(r"(?:0x[0-9a-f]+|[0-9]+)(?:\.(?:0x[0-9a-f]+|[0-9]+)){0,3}")
_OWN_NAMES = (".localhost", ".local", ".internal", ".ts.net", ".lan", ".home", ".home.arpa")
# These belong to one connection, not to the message that travels over it.
_ONE_HOP = frozenset({"connection", "proxy-connection", "keep-alive", "proxy-authorization", "proxy-authenticate", "te",
                      "trailer", "transfer-encoding", "upgrade"})


class WebError(ValueError):
    """The page can't be read. The message is safe to show."""


def public(address: str) -> bool:
    """Whether an IP address is out on the internet, also when it's an IPv4 one written as IPv6."""
    ip = ipaddress.ip_address(address.split("%")[0])
    if ip.version == 6:
        inner = ip.ipv4_mapped or ip.sixtofour or (ip.teredo[1] if ip.teredo else None) or (
            ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF) if ip in _NAT64 else None)
        if inner is not None:
            return public(str(inner))
    return ip.is_global and not ip.is_multicast


def look_up(host: str, port: int) -> list[str]:
    """The IP addresses of a name, if every one of them is public. Else WebError."""
    name = host.lower().rstrip(".")
    if name == "localhost" or name.endswith(_OWN_NAMES):
        raise WebError(OWN_NETWORK)
    try:
        if _NUMBERS.fullmatch(name):                 # 127.1 and 2130706433 are addresses too, but not to Windows
            name = socket.inet_ntoa(socket.inet_aton(name))
        found = socket.getaddrinfo(name, port, proto=socket.IPPROTO_TCP)
    except (OSError, UnicodeError) as exc:
        raise WebError(f"couldn't find {host}") from exc
    addresses = list(dict.fromkeys(str(info[4][0]) for info in found))
    if not addresses or not all(map(public, addresses)):
        raise WebError(OWN_NETWORK)
    return addresses


class Gate:
    def __init__(self, look_up: Callable[[str, int], list[str]] = look_up):
        self.look_up = look_up
        self._server: _Server | None = None
        self._lock = threading.Lock()
        self._refused: dict[str, str] = {}

    @property
    def url(self) -> str:
        """Where the browser and the page reader find it. Starts it the first time."""
        with self._lock:
            if self._server is None:
                self._server = _Server(self)
                threading.Thread(target=self._server.serve_forever, name="lifepilot-gate", daemon=True).start()
            return f"http://127.0.0.1:{self._server.server_address[1]}"

    def close(self) -> None:
        with self._lock:
            server, self._server = self._server, None
        if server is not None:
            server.shutdown()
            server.server_close()

    def why(self, host: str) -> str:
        """Why the last way to a host was closed, or nothing."""
        return self._refused.get(host.lower(), "")

    def refuse(self, host: str, why: str) -> None:
        if len(self._refused) > 500:
            self._refused.clear()
        self._refused[host.lower()] = why

    def own_proxy(self, scheme: str, host: str) -> SplitResult | None:
        """The proxy this computer is set to use for a site, if any."""
        set_to = getproxies()
        proxy = set_to.get(scheme) or set_to.get("all")
        if not proxy or proxy_bypass(host):
            return None
        parts = urlsplit(proxy if "://" in proxy else f"http://{proxy}")
        return parts if parts.scheme == "http" and parts.hostname else None

    def reach(self, host: str, port: int) -> socket.socket:
        """A connection to a public address, straight or through this computer's own proxy."""
        addresses = self.look_up(host, port)
        self._refused.pop(host.lower(), None)
        proxy = self.own_proxy("https", host)
        if proxy is not None:
            return _through(proxy, host, port)
        failed: OSError = OSError("no address")
        for address in addresses:
            try:
                return socket.create_connection((address, port), timeout=CONNECT_S)
            except OSError as exc:
                failed = exc
        raise failed


def _credentials(proxy: SplitResult) -> dict[str, str]:
    if not proxy.username:
        return {}
    pair = f"{unquote(proxy.username)}:{unquote(proxy.password or '')}"
    return {"Proxy-Authorization": "Basic " + base64.b64encode(pair.encode()).decode()}


def _through(proxy: SplitResult, host: str, port: int) -> socket.socket:
    way = http.client.HTTPConnection(proxy.hostname or "", proxy.port or 80, timeout=CONNECT_S)
    way.set_tunnel(host, port, headers=_credentials(proxy))
    way.connect()
    return way.sock


class _Server(socketserver.ThreadingTCPServer):
    daemon_threads = True

    def __init__(self, gate: Gate):
        self.gate = gate
        super().__init__(("127.0.0.1", 0), _Way)

    def handle_error(self, request, client_address) -> None:
        log.debug("a connection through the gate broke off", exc_info=True)


class _Way(BaseHTTPRequestHandler):
    """One connection from the browser or the page reader."""
    server: _Server
    protocol_version = "HTTP/1.1"
    timeout = IDLE_S
    rbufsize = 0                      # nothing is read ahead: what follows the first lines belongs to the site

    def do_CONNECT(self) -> None:     # https, and WebSockets
        host, _, port = self.path.rpartition(":")
        self.close_connection = True
        site = self._open(host.strip("[]"), int(port) if port.isdigit() else 443)
        if site is None:
            return
        with site:
            site.settimeout(IDLE_S)
            self.send_response_only(200, "Connected")
            self.end_headers()
            moved = [time.monotonic()]
            back = threading.Thread(target=_pump, args=(site, self.connection, moved), daemon=True)
            back.start()
            _pump(self.connection, site, moved)
            back.join()

    def _pass_on(self) -> None:       # plain http, one request at a time
        self.close_connection = True
        to, length = urlsplit(self.path), self.headers.get("Content-Length") or "0"
        if to.scheme != "http" or not to.hostname or self.headers.get("Transfer-Encoding") or not length.isdigit():
            return self.send_error(400)
        if int(length) > MAX_SENT:
            return self.send_error(413)
        host, port, more = to.hostname, to.port or 80, {}
        proxy = self.server.gate.own_proxy("http", host)
        try:
            if proxy is not None:
                self.server.gate.look_up(host, port)
                site = http.client.HTTPConnection(proxy.hostname or "", proxy.port or 80, timeout=IDLE_S)
                target, more = self.path, _credentials(proxy)
            else:
                site = http.client.HTTPConnection(host, port)
                site.sock = self.server.gate.reach(host, port)
                site.sock.settimeout(IDLE_S)
                target = urlunsplit(("", "", to.path or "/", to.query, ""))
            site.putrequest(self.command, target, skip_host=True, skip_accept_encoding=True)
            for name, value in self.headers.items():
                if name.lower() not in _ONE_HOP:
                    site.putheader(name, value)
            for name, value in {**more, "Connection": "close"}.items():
                site.putheader(name, value)
            site.endheaders(self._body(int(length)) or None)
            answer = site.getresponse()
        except WebError as exc:
            return self._closed(host, str(exc), 403)
        except (OSError, http.client.HTTPException, ValueError) as exc:
            return self._closed(host, f"couldn't reach {host} ({type(exc).__name__})", 502)
        with contextlib.closing(site), contextlib.closing(answer):
            self.send_response_only(answer.status, answer.reason)
            for name, value in answer.getheaders():
                if name.lower() not in _ONE_HOP:
                    self.send_header(name, value)
            self.send_header("Connection", "close")
            self.end_headers()
            while self.command != "HEAD" and (some := answer.read1(65536)):
                self.wfile.write(some)

    def _body(self, length: int) -> bytes:
        parts = []
        while length > 0 and (some := self.rfile.read(min(length, 65536))):
            parts.append(some)
            length -= len(some)
        return b"".join(parts)

    do_GET = do_HEAD = do_POST = do_PUT = do_PATCH = do_DELETE = do_OPTIONS = _pass_on

    def _open(self, host: str, port: int) -> socket.socket | None:
        try:
            return self.server.gate.reach(host, port)
        except WebError as exc:
            self._closed(host, str(exc), 403)
        except OSError as exc:
            self._closed(host, f"couldn't reach {host} ({type(exc).__name__})", 502)
        return None

    def _closed(self, host: str, why: str, status: int) -> None:
        log.info("the gate stayed closed to %s: %s", host, why)
        self.server.gate.refuse(host, why)
        text = why.encode()
        self.send_response_only(status)
        for name, value in (("Content-Type", "text/plain; charset=utf-8"), ("Content-Length", str(len(text))),
                            ("Connection", "close")):
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(text)

    def log_message(self, *args) -> None:
        pass


def _pump(one: socket.socket, other: socket.socket, moved: list[float]) -> None:
    """Everything one side sends goes to the other, until it stops or nothing has moved either way for a while."""
    with contextlib.suppress(OSError):
        while True:
            try:
                data = one.recv(65536)
            except TimeoutError:
                if time.monotonic() - moved[0] < IDLE_S:
                    continue          # quiet on this side only
                break
            if not data:
                break
            other.sendall(data)
            moved[0] = time.monotonic()
    for side, how in ((other, socket.SHUT_WR), (one, socket.SHUT_RD)):
        with contextlib.suppress(OSError):
            side.shutdown(how)


_gate = Gate()


def gate() -> Gate:
    """The one the whole program shares."""
    return _gate
