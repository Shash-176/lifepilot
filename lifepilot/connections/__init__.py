"""Apps and agents LifePilot can use for you: one way to plug in many.

* **Apps** speak MCP, the open standard for giving assistants tools. Notion, Todoist, Canva, GitHub, Zapier and
  hundreds more run a server for it. You connect one by signing in on the app's own page (or pasting a key), and
  can then ask for anything it offers, by voice or in the chat (`use_app`, helper.py).
* **Agents** are other AIs that take a whole task: Claude Code, Codex and Antigravity on the LifePilot computer,
  or any agent that speaks A2A (`ask_agent`, desk.py).

`Connections` keeps the list. What's connected, and how each may be used, is in the ledger like everything else.
Sign-ins and keys never are: they stay in `data/connections` on this computer, readable only by you.
"""
from __future__ import annotations

import ipaddress
import json
import logging
import os
import re
import secrets
import socket
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Mapping
from urllib.parse import urlsplit

from .. import private
from . import a2a, agents, catalogue
from .helper import Helper
from .desk import Desk
from .risk import MODES, NEVER, risk
from .runtime import AppError, NotAnApp, Outcome, Runtime, SignInNeeded, Tool

if TYPE_CHECKING:  # pragma: no cover
    from ..core import LifePilot

log = logging.getLogger(__name__)

TICKET_S = 600                 # a sign-in link works this long
CALLBACK = "/oauth/{issuer_hash}/callback"      # where an app sends your browser back to: another place for each sign-in
CHECK_AGENTS_S = 60            # how often to look whether an agent's program is installed
ME = "me"                      # one person per LifePilot
YOUR_TURN = ("client", "key", "sign_in")       # states in which an app waits for you
_TAILSCALE = ipaddress.ip_network("100.64.0.0/10")

__all__ = ["AppError", "Connections", "SignInNeeded"]


class Connections:
    def __init__(self, lp: "LifePilot"):
        self.lp = lp
        self.folder = Path(lp.s.db_path).parent / "connections"
        self.runtime = Runtime(self._target)
        self.helper = Helper(lp)
        self.desk = Desk(lp)
        self.in_process: dict[str, Any] = {}          # tests connect to a server object instead of an address
        self._trouble: dict[str, str] = {}            # why the last try failed
        self._challenges: dict[str, Any] = {}         # what an app asked for when it wanted a sign-in
        self._signed_in: dict[str, bool] = {}
        self._registered_only: set[str] = set()       # apps that turned out to want LifePilot registered by hand
        self._tickets: dict[str, tuple[str, float]] = {}
        self._programs: dict[str, tuple[float, bool]] = {}
        self._keys_lock = threading.Lock()
        self._oauth: Any = None

    def close(self) -> None:
        self.desk.close()
        self.runtime.shutdown()

    # --------------------------------------------------------------- the list
    def _rows(self, kind: str | None = None) -> list[dict[str, Any]]:
        rows = self.lp.ledger.query("SELECT * FROM connections WHERE removed IS NULL ORDER BY created, id")
        out = [_row(r) for r in rows]
        return [r for r in out if kind is None or r["kind"] == kind]

    def get(self, conn_id: str) -> dict[str, Any] | None:
        row = self.lp.ledger.one("SELECT * FROM connections WHERE id=? AND removed IS NULL", conn_id)
        if row is not None:
            return _row(row)
        known = catalogue.agent(conn_id)
        return _known_agent(known) if known else None

    def apps(self) -> list[dict[str, Any]]:
        """Connected apps, each with its state: ready | client | sign_in | key | trouble | off."""
        return [r | self.state(r) for r in self._rows("app")]

    def agents(self) -> list[dict[str, Any]]:
        """Agents that can be asked. One that's installed on this computer needs no setting up."""
        rows = self._rows("agent")
        have = {r["id"] for r in rows}
        rows += [_known_agent(a) for a in catalogue.AGENTS if a.id not in have]
        return [r | self.state(r) for r in rows]

    def ready_apps(self) -> list[dict[str, Any]]:
        return [a for a in self.apps() if a["state"] in ("ready", "trouble")]

    def ready_agents(self) -> list[dict[str, Any]]:
        return [a for a in self.agents() if a["state"] == "ready"]

    def state(self, conn: Mapping[str, Any]) -> dict[str, str]:
        if not conn["enabled"]:
            return {"state": "off", "detail": "Turned off"}
        if conn["kind"] == "agent":
            if conn["how"] != "a2a" and not self._installed(conn["program"]):
                return {"state": "missing", "detail": "Not installed on the LifePilot computer"}
            return {"state": "ready", "detail": ""}
        if conn["sign_in"] == "key" and not self.key(conn["id"]):
            return {"state": "key", "detail": "Needs a key"}
        if conn["id"] in self._challenges or (conn["sign_in"] == "oauth" and not self._has_sign_in(conn)):
            if self._wants_client(conn):
                return {"state": "client", "detail": "Needs setting up first"}
            return {"state": "sign_in", "detail": "Needs you to sign in"}
        if conn["id"] in self._trouble:
            return {"state": "trouble", "detail": self._trouble[conn["id"]]}
        return {"state": "ready", "detail": ""}

    def find(self, name: str, kind: str) -> dict[str, Any]:
        """The app or agent someone means, by whatever they call it."""
        rows = self.apps() if kind == "app" else self.agents()
        want = _plain(name)
        for test in (lambda r: want in (_plain(r["name"]), _plain(r["id"])),
                     lambda r: len(want) >= 3 and (want in _plain(r["name"]) or _plain(r["name"]) in want
                                                   or _plain(r["id"]) in want)):
            hits = [r for r in rows if want and test(r)]
            if len(hits) == 1:
                return hits[0]
            if len(hits) > 1:
                raise AppError("which one: " + " or ".join(h["name"] for h in hits))
        usable = [r["name"] for r in rows if r["state"] != "missing"]
        have = f"connected: {', '.join(usable)}" if usable else "nothing is connected yet"
        raise AppError(f"{name} isn't connected ({have})")

    # --------------------------------------------------------------- changing the list
    def add(self, *, name: str = "", kind: str = "app", known: str | None = None, url: str = "", about: str = "",
            sign_in: str = "auto", header: str = "", how: str = "", program: str = "", args: list[str] | None = None,
            env: dict[str, str] | None = None, source: str = "address", conn_id: str | None = None,
            actor: str = "user", now: datetime | None = None, cause: int | None = None) -> dict[str, Any]:
        """Connect an app or agent. With `known`, everything else comes from the catalogue."""
        if known:
            entry = catalogue.app(known) or catalogue.agent(known)
            if entry is None:
                raise AppError(f"I don't know an app called {known}")
            old = self.get(entry.id)
            if isinstance(entry, catalogue.KnownAgent):
                conn = old or _known_agent(entry)
                if self.lp.ledger.one("SELECT 1 FROM connections WHERE id=? AND removed IS NULL", entry.id) is None:
                    self._added(conn, actor, now, cause)
                return self.change(entry.id, enabled=True, actor=actor, now=now, cause=cause)
            if old:
                return self.change(entry.id, enabled=True, actor=actor, now=now, cause=cause)
            name, url, about, sign_in = entry.name, entry.url, entry.about, entry.sign_in
            source, conn_id = "catalogue", entry.id
        if url:
            url = check_address(url)
            same = next((r for r in self._rows(kind) if r["url"] == url), None)
            if same:
                raise AppError(f"that address is already connected as {same['name']}")
        elif not program:
            raise AppError("an address is needed")
        if kind == "agent" and url:
            try:
                card = a2a.read_card(url)
            except a2a.A2AError as exc:
                raise AppError(str(exc)) from exc
            name, about, how = name or card.name, about or card.about, "a2a"
        name = " ".join(name.split())[:60] or (urlsplit(url).hostname or "App")
        conn = {"id": conn_id or self._free_id(name), "kind": kind, "name": name, "url": url,
                "about": " ".join(about.split())[:200], "sign_in": sign_in, "header": header, "how": how,
                "program": program, "args": args or [], "env": env or {}, "source": source, "mode": "auto",
                "enabled": True}
        self._added(conn, actor, now, cause)
        return self.get(conn["id"])                                           # type: ignore[return-value]

    def _added(self, conn: Mapping[str, Any], actor: str, now: datetime | None, cause: int | None) -> None:
        keep = {k: v for k, v in conn.items() if k in ("id", "kind", "name", "url", "about", "sign_in", "header", "how",
                                                       "program", "args", "source", "mode") and v not in ("", [], None)}
        if conn.get("env"):
            keep["env"] = sorted(conn["env"])     # names only: values may be keys, and stay in local.json
        self.lp.ledger.record("connection.added", actor, keep, ts=now or self.lp.now(), cause=cause)

    def change(self, conn_id: str, *, actor: str = "user", now: datetime | None = None, cause: int | None = None,
               **what: Any) -> dict[str, Any]:
        """Change its name, how it may be used (`mode`), or turn it on or off (`enabled`)."""
        conn = self.get(conn_id)
        if conn is None:
            raise AppError("that isn't connected")
        what = {k: v for k, v in what.items() if v is not None and conn.get(k) != v}
        if "mode" in what and what["mode"] not in MODES:
            raise AppError("mode is auto, ask or read")
        if what:
            if self.lp.ledger.one("SELECT 1 FROM connections WHERE id=? AND removed IS NULL", conn_id) is None:
                self._added(conn, actor, now, cause)      # an installed agent you've never changed before
            self.lp.ledger.record("connection.changed", actor, {"id": conn_id, **what}, ts=now or self.lp.now(),
                                  cause=cause)
            self.helper.forget(conn_id)
        return self.get(conn_id)                                              # type: ignore[return-value]

    def remove(self, conn_id: str, *, actor: str = "user", now: datetime | None = None,
               cause: int | None = None) -> None:
        """Disconnect it, and forget its sign-in and key."""
        conn = self.get(conn_id)
        if conn is None:
            raise AppError("that isn't connected")
        self.runtime.close(conn_id)
        self.helper.forget(conn_id)
        self._forget_sign_in(conn)
        self.set_key(conn_id, None)
        self._write("clients.json", conn_id, None)
        self._registered_only.discard(conn_id)
        for book in (self._trouble, self._challenges, self._signed_in):
            book.pop(conn_id, None)
        if catalogue.agent(conn_id):
            self.change(conn_id, enabled=False, actor=actor, now=now, cause=cause)    # still installed, so: off
            return
        self.lp.ledger.record("connection.removed", actor, {"id": conn_id}, ts=now or self.lp.now(), cause=cause)

    def _free_id(self, name: str) -> str:
        base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40] or "app"
        taken = {r["id"] for r in self._rows()} | {a.id for a in (*catalogue.APPS, *catalogue.AGENTS)}
        out, n = base, 2
        while out in taken:
            out, n = f"{base}-{n}", n + 1
        return out

    def sync_local(self, now: datetime | None = None) -> None:
        """Bring in what `data/connections/local.json` lists, and drop what it no longer does.

        It takes the `mcpServers` block most apps' instructions give, plus `agents` in the same shape:
        {"mcpServers": {"files": {"command": "npx", "args": ["-y", "..."]}},
         "agents": {"my agent": {"command": "python", "args": ["agent.py"], "about": "what it's good for"}}}
        """
        listed = self._local()
        have = {r["id"]: r for r in self._rows() if r["source"] == "file"}
        for conn_id, conn in listed.items():
            old = have.pop(conn_id, None)
            same = old and all(old[k] == conn[k] for k in ("kind", "name", "url", "about", "program", "args"))
            if not same:
                self._added(conn, "user", now, None)
        for conn_id in have:
            self.lp.ledger.record("connection.removed", "user", {"id": conn_id}, ts=now or self.lp.now())

    def _local(self) -> dict[str, dict[str, Any]]:
        try:
            data = json.loads((self.folder / "local.json").read_text(encoding="utf-8-sig"))
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as exc:
            log.warning("couldn't read %s: %s", self.folder / "local.json", exc)
            return {}
        out = {}
        for kind, block in (("app", "mcpServers"), ("agent", "agents")):
            entries = data.get(block) if isinstance(data, dict) else None
            for name, e in (entries or {}).items():
                if not isinstance(e, dict) or not (e.get("command") or e.get("url")):
                    continue
                conn_id = "pc-" + (re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40] or kind)
                url = str(e.get("url") or "") if not e.get("command") else ""
                out[conn_id] = {
                    "id": conn_id, "kind": kind, "name": name[:60], "url": url, "about": str(e.get("about") or "")[:200],
                    "sign_in": "auto" if url and kind == "app" else "none", "header": "",
                    "how": ("a2a" if url else "program") if kind == "agent" else "",
                    "program": str(e.get("command") or ""), "args": [str(a) for a in e.get("args") or []],
                    "env": {str(k): str(v) for k, v in (e.get("env") or {}).items()}, "source": "file",
                    "mode": "auto", "enabled": True}
        return out

    # --------------------------------------------------------------- using them
    def tools(self, conn: Mapping[str, Any], *, refresh: bool = False) -> list[Tool]:
        return self._try(conn, lambda: self.runtime.tools(conn, refresh=refresh))

    def call(self, conn: Mapping[str, Any], name: str, args: dict[str, Any], *, changes: bool) -> Outcome:
        return self._try(conn, lambda: self.runtime.call(conn, name, args, changes=changes))

    def _try(self, conn: Mapping[str, Any], fn):
        try:
            out = fn()
        except SignInNeeded as exc:
            self._challenges[conn["id"]] = exc.challenge
            self._signed_in.pop(conn["id"], None)
            if conn["sign_in"] == "auto":
                self.change(conn["id"], sign_in="oauth", actor="system")
            raise
        except AppError as exc:
            self._trouble[conn["id"]] = str(exc)[:1].upper() + str(exc)[1:]
            raise
        self._trouble.pop(conn["id"], None)
        self._challenges.pop(conn["id"], None)
        return out

    def check(self, conn_id: str, *, new: bool = False) -> dict[str, Any]:
        """Connect now and say how it went, with what the app offers and how careful LifePilot is with each.

        `new`: you've just added it. If its address turns out to be no app's, it isn't kept."""
        conn = self.get(conn_id)
        if conn is None:
            raise AppError("that isn't connected")
        tools: list[Tool] = []
        if conn["kind"] == "app" and conn["enabled"]:
            try:
                tools = self.tools(conn, refresh=True)
            except AppError as exc:                     # the state says why
                if new and isinstance(exc, NotAnApp):
                    self.remove(conn_id)
                    raise
        conn = self.get(conn_id)
        assert conn is not None
        return conn | self.state(conn) | {"tools": [
            {"name": t.name, "title": t.title, "about": " ".join(t.description.split())[:160],
             "risk": risk(t.name, t.hints, mode=conn["mode"])} for t in tools]}

    def ask(self, agent: Mapping[str, Any], request: str, **ctx: Any):
        return self.desk.ask({**agent, "key": self.key(agent["id"])}, request, **ctx)

    def prompt_line(self) -> str:
        """What the assistant should know is connected, in one line."""
        apps = [f"{a['name']} ({a['about']})" if a["about"] else a["name"] for a in self.ready_apps()]
        others = [f"{a['name']} ({a['about']})" if a["about"] else a["name"] for a in self.ready_agents()]
        out = []
        if apps:
            out.append(f"Apps you can use for them with use_app: {', '.join(apps)}.")
        if others:
            out.append(f"Agents you can hand work to with ask_agent, when they ask for one: {', '.join(others)}.")
        return " ".join(out)

    def _installed(self, program: str) -> bool:
        at, found = self._programs.get(program, (float("-inf"), False))
        if time.monotonic() - at > CHECK_AGENTS_S:
            found = agents.program(program) is not None
            self._programs[program] = (time.monotonic(), found)
        return found

    def _target(self, conn: Mapping[str, Any]) -> tuple[Any, Any]:
        """What the runtime connects to, and how it signs in there."""
        if conn["id"] in self.in_process:
            return self.in_process[conn["id"]], None
        if conn["program"]:
            from mcp import StdioServerParameters
            env = self._local().get(conn["id"], {}).get("env") or None
            found = agents.program(conn["program"]) or conn["program"]
            return StdioServerParameters(command=found, args=conn["args"], env=env), None
        if conn["sign_in"] == "none":
            return conn["url"], None
        if conn["sign_in"] == "key":
            key = self.key(conn["id"])
            if not key:
                raise AppError(f"{conn['name']} needs a key first")
            return conn["url"], _key_auth(conn, key)
        return conn["url"], self._auth(conn)

    # --------------------------------------------------------------- keys
    def _read(self, name: str) -> dict[str, Any]:
        """One of the files that hold something secret for each app: keys.json, clients.json."""
        try:
            data = json.loads((self.folder / name).read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _write(self, name: str, conn_id: str, value: Any) -> None:
        with self._keys_lock:
            held = self._read(name)
            if not value and conn_id not in held:
                return
            held.pop(conn_id, None)
            if value:
                held[conn_id] = value
            private.keep(self.folder / name, json.dumps(held))
        self._trouble.pop(conn_id, None)
        self.runtime.close(conn_id)

    def key(self, conn_id: str) -> str:
        return self._read("keys.json").get(conn_id, "")

    def set_key(self, conn_id: str, key: str | None) -> None:
        """Save an app's key on this computer (or forget it, with None)."""
        self._write("keys.json", conn_id, re.sub(r"(?i)^bearer\s+", "", (key or "").strip()))

    # --------------------------------------------------------------- registered by hand
    # Most apps register LifePilot by themselves the first time. Some only let in what was registered with them: then you
    # do that once, and give LifePilot the client ID and secret it got.
    def _wants_client(self, conn: Mapping[str, Any]) -> bool:
        known = catalogue.app(conn["id"])
        return bool(conn["id"] in self._registered_only or known and known.register) and not self._read("clients.json").get(conn["id"])

    def register(self, conn: Mapping[str, Any], *, base: str) -> dict[str, Any]:
        """How to register LifePilot with an app: the steps, and who the ID and secret go to. `base` is how your browser
        reached LifePilot, because that's where the app has to send it back."""
        from mcp.client.oauth import issuer_hash
        known = catalogue.app(conn["id"])
        issuer = self._sign_in_server(conn).authorization_server.issuer
        back = base.rstrip("/") + CALLBACK.replace("{issuer_hash}", issuer_hash(issuer))
        return {"steps": list(known.register if known and known.register else catalogue.REGISTER), "back": back,
                "url": known.register_url if known else "", "host": urlsplit(issuer).hostname}

    def set_client(self, conn: Mapping[str, Any], client_id: str, client_secret: str) -> None:
        """Save what an app gave you for LifePilot. It stays on this computer, and goes to that app's sign-in only."""
        known, found = catalogue.app(conn["id"]), self._sign_in_server(conn)
        client = {"issuer": found.authorization_server.issuer, "client_id": client_id, "client_secret": client_secret}
        if known and known.scopes and not found.scopes:
            client["scopes"] = list(known.scopes)
        self._write("clients.json", conn["id"], client)
        self._signed_in.pop(conn["id"], None)
        if conn["sign_in"] != "oauth":
            self.change(conn["id"], sign_in="oauth", actor="system")

    def _sign_in_server(self, conn: Mapping[str, Any]) -> Any:
        """Where an app signs people in, as the app itself says."""
        from mcp.client.oauth import OAuthError
        try:
            return self.runtime.run(self._auth(conn).discover(), 40)
        except OAuthError as exc:
            log.warning("%s: couldn't find its sign-in: %s", conn["id"], exc)
            raise AppError(f"{conn['name']} doesn't say where to sign in right now ({exc.reason.replace('_', ' ')})") from exc

    # --------------------------------------------------------------- signing in
    def _app(self):
        """The part of the MCP SDK that signs in to apps. It keeps the sign-ins in data/connections/oauth."""
        if self._oauth is None:
            try:
                from mcp.client.oauth import FileOAuthStore, OAuthApp, RegisteredClient, ServerSettings
            except ImportError as exc:
                raise AppError('connected apps need one more install on the LifePilot computer: '
                               'pip install -e ".[apps]"') from exc

            async def settings(ctx):
                own = self._read("clients.json").get(ctx.account)
                plain = ctx.server_url.startswith("http://")           # an app on your own network may not have https
                if not own:
                    return ServerSettings(allow_insecure_http=True) if plain else None
                client = RegisteredClient(issuer=own["issuer"], client_id=own["client_id"],
                                          client_secret=own["client_secret"] or None)
                return ServerSettings(client=client, scopes=own.get("scopes"), allow_insecure_http=plain)
            self._oauth = OAuthApp("LifePilot", store=FileOAuthStore(self.folder / "oauth", encryption_key=None),
                                   server_settings=settings)
        return self._oauth

    def _auth(self, conn: Mapping[str, Any]):
        return self._app().auth(conn["url"], user_id=ME, account=conn["id"])

    def _has_sign_in(self, conn: Mapping[str, Any]) -> bool:
        if conn["id"] not in self._signed_in:
            try:
                self._signed_in[conn["id"]] = self.runtime.run(self._auth(conn).status(), 10).state == "authorized"
            except Exception as exc:  # noqa: BLE001 - an unreadable store means signing in again
                log.info("%s: no stored sign-in (%s)", conn["id"], type(exc).__name__)
                return False
        return self._signed_in[conn["id"]]

    def _forget_sign_in(self, conn: Mapping[str, Any]) -> None:
        if conn["kind"] != "app" or conn["sign_in"] not in ("oauth", "auto") or not conn["url"]:
            return
        try:
            self.runtime.run(self._auth(conn).delete_tokens(), 20)       # also tells the app, if it can be told
        except Exception as exc:  # noqa: BLE001 - disconnecting works even when the app can't be reached
            log.info("%s: couldn't revoke the sign-in (%s)", conn["id"], type(exc).__name__)

    def ticket(self, conn_id: str) -> str:
        """A short-lived code for the sign-in page, so the link works in a browser that hasn't got your token."""
        for t in [t for t, (_, until) in self._tickets.items() if until < time.monotonic()]:
            del self._tickets[t]
        ticket = secrets.token_urlsafe(24)
        self._tickets[ticket] = (conn_id, time.monotonic() + TICKET_S)
        return ticket

    def ticket_for(self, ticket: str) -> str | None:
        """What a sign-in link is for, or None when it has run out."""
        conn_id, until = self._tickets.get(ticket, ("", 0.0))
        return conn_id if until > time.monotonic() else None

    def begin_sign_in(self, conn: Mapping[str, Any], *, session: str, base: str) -> str:
        """The app's own sign-in address. `base` is how the browser reached LifePilot, and where it comes back to."""
        from mcp.client.oauth import OAuthError, PreRegistrationRequiredError
        if self._wants_client(conn):
            raise AppError(f"{conn['name']} needs setting up first. The Apps page shows how")
        back = base.rstrip("/") + CALLBACK
        try:
            req = self.runtime.run(self._auth(conn).start_authorization(
                self._challenges.get(conn["id"]), session_id=session, data={"connection": conn["id"]},
                redirect_uri=back), 40)
        except PreRegistrationRequiredError as exc:
            self._registered_only.add(conn["id"])
            raise AppError(f"{conn['name']} only lets in assistants that are registered with it. The Apps page shows how "
                           "you do that, if it lets you") from exc
        except OAuthError as exc:
            log.warning("%s: sign-in couldn't start: %s", conn["id"], exc)
            raise AppError(f"{conn['name']}'s sign-in page isn't available ({exc.reason.replace('_', ' ')})") from exc
        except ValueError as exc:
            raise AppError("open LifePilot at its https address first, and try again from there") from exc
        return req.url

    def finish_sign_in(self, callback_url: str, *, session: str) -> dict[str, Any]:
        """Called when the app sends the browser back. Returns the app that is now signed in."""
        from mcp.client.oauth import AuthorizationFailedError, OAuthError
        try:
            res = self.runtime.run(self._app().finish_authorization(callback_url, user_id=ME, session_id=session), 40)
        except AuthorizationFailedError as exc:
            why = {"access_denied": "you didn't allow it", "wrong_session": "it was started in a different browser"
                   }.get(exc.reason, "the link was too old or already used")
            raise AppError(f"signing in didn't work: {why}. Start again from the Apps page") from exc
        except OAuthError as exc:
            raise AppError("the app's sign-in isn't answering right now. Reload this page to try again") from exc
        conn = self.get(str(res.data.get("connection")))
        if conn is None:
            raise AppError("that app was disconnected in the meantime")
        self._signed_in[conn["id"]] = True
        self._challenges.pop(conn["id"], None)
        self._trouble.pop(conn["id"], None)
        if conn["sign_in"] != "oauth":
            conn = self.change(conn["id"], sign_in="oauth", actor="system")
        self.runtime.close(conn["id"])
        return conn


def _row(r: Mapping[str, Any]) -> dict[str, Any]:
    known = catalogue.app(r["id"]) if r["source"] == "catalogue" else None          # its address may have moved since
    return dict(r) | {"args": json.loads(r["args"] or "[]"), "enabled": bool(r["enabled"]), "url": known.url if known else r["url"]}


def _known_agent(a: catalogue.KnownAgent) -> dict[str, Any]:
    return {"id": a.id, "kind": "agent", "name": a.name, "url": "", "about": a.about, "sign_in": "none", "header": "",
            "how": a.id, "program": a.program, "args": [], "source": "catalogue", "mode": "auto", "enabled": True,
            "created": None, "removed": None}


def _plain(name: str) -> str:
    return "".join(ch for ch in name.lower() if ch.isalnum())


def _key_auth(conn: Mapping[str, Any], key: str):
    """Send the key the way the app wants it: as a bearer token, or in a header of its own."""
    from mcp.client.oauth import BearerAuth
    if conn["header"].lower() in ("", "authorization"):
        return BearerAuth(key, allow_insecure_http=conn["url"].startswith("http://"))
    import httpx2

    class HeaderKey(httpx2.Auth):
        def auth_flow(self, request):
            request.headers[conn["header"]] = key
            yield request
    return HeaderKey()


def check_address(url: str) -> str:
    """The address if it's one to connect to: https, or plain http on your own network."""
    url = url.strip()
    u = urlsplit(url if "://" in url else f"https://{url}")
    if u.scheme not in ("http", "https") or not u.hostname or u.username or u.password:
        raise AppError("that doesn't look like a web address")
    if u.scheme == "http" and not at_home(u.hostname):
        raise AppError("that address isn't secure (it starts with http). Use its https address")
    return u._replace(fragment="").geturl()


def at_home(host: str) -> bool:
    """True for this computer, the home network and Tailscale."""
    if host == "localhost" or host.endswith((".local", ".lan", ".home", ".internal", ".ts.net")) or "." not in host:
        return True
    try:
        found = [ipaddress.ip_address(i[4][0].split("%")[0]) for i in socket.getaddrinfo(host, None)]
    except (OSError, ValueError):
        return False
    return bool(found) and all(ip.is_private or ip.is_loopback or (ip.version == 4 and ip in _TAILSCALE)
                               for ip in found)
