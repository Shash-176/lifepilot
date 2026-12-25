"""Signing in to an app, end to end: a real MCP server that wants a sign-in, a browser, and LifePilot in between."""
import re
import secrets
import socket
import sys
import threading
import time
from dataclasses import replace
from datetime import datetime
from html import unescape
from zoneinfo import ZoneInfo

import httpx
import pytest

pytest.importorskip("mcp")
from fastapi.testclient import TestClient

from lifepilot.chat import Conversation
from lifepilot.chatmodels import ToolCall, Turn
from lifepilot.config import Settings
from lifepilot.core import LifePilot
from lifepilot.ledger import Ledger
from lifepilot.server import build_api

NOW = datetime(2026, 12, 25, 9, 0, tzinfo=ZoneInfo("Asia/Kolkata"))
HEAD = {"Authorization": "Bearer t"}


class Accounts:
    """The app's own sign-in, which says yes straight away (or no, when `allow` is off)."""

    def __init__(self):
        self.clients, self.codes, self.tokens, self.refresh, self.allow = {}, {}, {}, {}, True

    async def get_client(self, client_id):
        return self.clients.get(client_id)

    async def register_client(self, info):
        self.clients[info.client_id] = info

    async def authorize(self, client, params):
        from mcp.server.auth.provider import AuthorizationCode, construct_redirect_uri
        if not self.allow:
            return construct_redirect_uri(str(params.redirect_uri), error="access_denied", state=params.state)
        code = secrets.token_urlsafe(24)
        self.codes[code] = AuthorizationCode(
            code=code, scopes=params.scopes or [], expires_at=time.time() + 300, client_id=client.client_id,
            code_challenge=params.code_challenge, redirect_uri=params.redirect_uri, resource=params.resource,
            redirect_uri_provided_explicitly=params.redirect_uri_provided_explicitly)
        return construct_redirect_uri(str(params.redirect_uri), code=code, state=params.state)

    async def load_authorization_code(self, client, code):
        return self.codes.get(code)

    async def exchange_authorization_code(self, client, code):
        self.codes.pop(code.code, None)
        return self._issue(client.client_id, code.scopes, code.resource)

    async def load_refresh_token(self, client, token):
        return self.refresh.get(token)

    async def exchange_refresh_token(self, client, token, scopes):
        self.refresh.pop(token.token, None)
        return self._issue(client.client_id, scopes or token.scopes, token.resource)

    async def load_access_token(self, token):
        t = self.tokens.get(token)
        return t if t and t.expires_at > time.time() else None

    async def revoke_token(self, token):
        self.tokens.clear()
        self.refresh.clear()

    def _issue(self, client_id, scopes, resource):
        from mcp.server.auth.provider import AccessToken, RefreshToken
        from mcp.shared.auth import OAuthToken
        a, r = secrets.token_urlsafe(16), secrets.token_urlsafe(16)
        self.tokens[a] = AccessToken(token=a, client_id=client_id, scopes=scopes, resource=resource,
                                     expires_at=int(time.time()) + 3600)
        self.refresh[r] = RefreshToken(token=r, client_id=client_id, scopes=scopes, resource=resource)
        return OAuthToken(access_token=a, token_type="Bearer", expires_in=3600, refresh_token=r, scope=" ".join(scopes))


@pytest.fixture
def vault():
    """An app at http://127.0.0.1:<port>/mcp that needs a sign-in."""
    yield from open_vault(registers=True)


@pytest.fixture
def closed_vault():
    """One that doesn't register assistants that ask for it."""
    yield from open_vault(registers=False)


def open_vault(registers):
    import uvicorn
    from mcp.server.auth.settings import AuthSettings, ClientRegistrationOptions, RevocationOptions
    from mcp.server.mcpserver import MCPServer
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    accounts = Accounts()
    site = f"http://127.0.0.1:{port}"
    app = MCPServer("Vault", auth_server_provider=accounts, log_level="ERROR", auth=AuthSettings(
        issuer_url=site, resource_server_url=f"{site}/mcp", validate_token_resource=False,
        client_registration_options=ClientRegistrationOptions(enabled=registers),
        revocation_options=RevocationOptions(enabled=True)))

    @app.tool()
    def get_secret() -> str:
        """The word kept in the vault."""
        return "mango"
    server = uvicorn.Server(uvicorn.Config(app.streamable_http_app(), host="127.0.0.1", port=port, log_level="error"))
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    until = time.monotonic() + 10
    while not server.started and time.monotonic() < until:
        time.sleep(0.02)
    accounts.url = f"{site}/mcp"
    yield accounts
    server.should_exit = True
    t.join(5)


@pytest.fixture
def web():
    lp = LifePilot(Settings(use_activitywatch=False, shadow_mode=False), Ledger(":memory:"))
    lp.address = "https://pc.example.ts.net"
    with TestClient(build_api(lp, token="t", heartbeat_s=None), base_url="http://127.0.0.1:8080") as c:
        c.lp = lp
        yield c


def start(web, conn_id="vault"):
    """Open the sign-in link, as a browser would. Returns the app's own sign-in address."""
    page = web.get(web.post(f"/v1/connections/{conn_id}/signin", headers=HEAD).json()["path"])
    assert page.status_code == 200 and "Connect Vault to LifePilot" in page.text
    return unescape(re.search(r'class="go"[^>]*href="([^"]+)"', page.text).group(1))


def come_back(address):
    """The app's page: you say yes there, and it sends the browser back."""
    r = httpx.get(address, follow_redirects=False)
    assert r.status_code == 302
    return r.headers["location"]


def test_signing_in_from_the_link_connects_the_app(web, vault):
    res = web.post("/v1/connections", json={"name": "Vault", "url": vault.url}, headers=HEAD).json()
    assert (res["id"], res["state"], res["tools"]) == ("vault", "sign_in", [])
    back = come_back(start(web))
    assert back.startswith("http://127.0.0.1:8080/oauth/")
    done = web.get(back)
    assert done.status_code == 200 and "Vault is connected" in done.text
    assert web.lp.conversation.thread()[-1]["text"] == "Vault is connected."
    listed = web.get("/v1/connections", headers=HEAD).json()["apps"][0]
    assert (listed["state"], listed["sign_in"]) == ("ready", "oauth")

    class Model:
        provider, model = "fake", "fake"
        turns = [Turn("", [ToolCall("get_secret", {}, "1")]), Turn("The word is mango.")]

        def respond(self, *_):
            return self.turns.pop(0)
    web.lp.conversation = Conversation(web.lp, Model())
    r = web.post("/v1/commands/use_app", headers=HEAD, json={"args": {"app": "vault", "request": "what's the word?"}})
    assert r.json()["message"] == "The word is mango."
    # nothing about the sign-in is in the ledger or in what the API returns
    token = next(iter(vault.tokens))
    assert token not in str([e.payload for e in web.lp.ledger.events()])
    assert token not in web.get("/v1/connections", headers=HEAD).text


def test_disconnecting_gives_the_sign_in_back(web, vault):
    web.post("/v1/connections", json={"name": "Vault", "url": vault.url}, headers=HEAD)
    web.get(come_back(start(web)))
    assert vault.tokens
    assert web.delete("/v1/connections/vault", headers=HEAD).json() == {"ok": True}
    assert not vault.tokens and web.get("/v1/connections", headers=HEAD).json()["apps"] == []
    web.post("/v1/connections", json={"name": "Vault", "url": vault.url}, headers=HEAD)
    assert web.get("/v1/connections", headers=HEAD).json()["apps"][0]["state"] == "sign_in"


def test_only_the_browser_that_started_can_finish(web, vault):
    web.post("/v1/connections", json={"name": "Vault", "url": vault.url}, headers=HEAD)
    back = come_back(start(web))
    web.cookies.clear()
    assert web.get(back).status_code == 400
    web.cookies.set("lp_signin", "someone-else-entirely")
    page = web.get(back)
    assert page.status_code == 400 and "different browser" in page.text and not vault.tokens


def test_saying_no_is_not_an_error_page(web, vault):
    web.post("/v1/connections", json={"name": "Vault", "url": vault.url}, headers=HEAD)
    vault.allow = False
    page = web.get(come_back(start(web)))
    assert page.status_code == 400 and "you didn&#x27;t allow it" in page.text


def test_links_run_out_and_need_no_token(web, vault):
    web.post("/v1/connections", json={"name": "Vault", "url": vault.url}, headers=HEAD)
    assert web.post("/v1/connections/vault/signin").status_code == 401
    assert web.get("/connect/made-up").status_code == 410
    path = web.post("/v1/connections/vault/signin", headers=HEAD).json()["path"]
    web.lp.connections._tickets = {k: (v[0], 0.0) for k, v in web.lp.connections._tickets.items()}
    assert web.get(path).status_code == 410


def test_asking_for_an_app_that_needs_a_sign_in_gives_the_link(web, vault):
    web.post("/v1/connections", json={"name": "Vault", "url": vault.url}, headers=HEAD)

    class Model:
        provider, model = "fake", "fake"
        turns = [Turn("", [ToolCall("use_app", {"app": "Vault", "request": "the word?"}, "1")]),
                 Turn("Vault needs you to sign in first; the link is on your screen.")]

        def respond(self, *_):
            return self.turns.pop(0)
    web.lp.conversation = Conversation(web.lp, Model())
    link = web.post("/v1/chat", headers=HEAD, json={"text": "what's the word in Vault?"}).json()["messages"][-1][
        "meta"]["links"][0]
    assert link["label"] == "Sign in to Vault" and link["url"] == "https://pc.example.ts.net" + link["path"]
    assert web.get(link["path"]).status_code == 200


def test_the_api_adds_changes_and_lists_apps(web):
    more = {m["id"]: m for m in web.get("/v1/connections", headers=HEAD).json()["more"]}
    assert {"notion", "todoist", "github", "zapier"} <= set(more)
    assert web.post("/v1/connections", json={"known": "github"}, headers=HEAD).json()["state"] == "key"
    assert web.patch("/v1/connections/github", json={"mode": "read"}, headers=HEAD).json()["mode"] == "read"
    assert web.patch("/v1/connections/nope", json={"mode": "read"}, headers=HEAD).status_code == 404
    bad = web.post("/v1/connections", json={"name": "x", "url": "http://8.8.8.8/mcp"}, headers=HEAD)
    assert bad.status_code == 422 and "isn't secure" in bad.json()["detail"]
    assert web.post("/v1/commands/app_action", json={"args": {}}, headers=HEAD).status_code == 404


# ------------------------------------------------- apps that only let in what was registered with them by hand
def by_hand(vault, back, scope=""):
    """What you do in the app's developer settings: register LifePilot there, and copy what it gives you."""
    from mcp.shared.auth import OAuthClientInformationFull
    vault.clients["lp-1"] = OAuthClientInformationFull(
        client_id="lp-1", client_secret="s3cret-s3cret", redirect_uris=[back], grant_types=["authorization_code", "refresh_token"],
        response_types=["code"], token_endpoint_auth_method="client_secret_post", scope=scope or None)
    return {"client_id": " lp-1 ", "client_secret": "s3cret-s3cret"}


def test_an_app_that_wants_to_be_asked_first_says_how(web, closed_vault):
    vault = closed_vault
    assert web.post("/v1/connections", json={"name": "Vault", "url": vault.url}, headers=HEAD).json()["state"] == "sign_in"
    page = web.get(web.post("/v1/connections/vault/signin", headers=HEAD).json()["path"])
    assert page.status_code == 502 and "only lets in assistants that are registered with it" in page.text
    assert 'href="/apps#vault"' in page.text                       # which opens the steps by itself
    assert web.get("/v1/connections", headers=HEAD).json()["apps"][0]["state"] == "client"
    how = web.get("/v1/connections/vault/client", headers=HEAD).json()
    assert how["host"] == "127.0.0.1" and sum("{back}" in s for s in how["steps"]) == 1
    assert re.fullmatch(r"http://127\.0\.0\.1:8080/oauth/[0-9a-f]{32}/callback", how["back"])
    given = by_hand(vault, how["back"])
    assert web.put("/v1/connections/vault/client", json={"client_id": "two words"}, headers=HEAD).status_code == 422
    assert web.put("/v1/connections/vault/client", json=given).status_code == 401
    path = web.put("/v1/connections/vault/client", json=given, headers=HEAD).json()["path"]
    address = unescape(re.search(r'class="go"[^>]*href="([^"]+)"', web.get(path).text).group(1))
    assert "client_id=lp-1" in address and "s3cret" not in address
    done = web.get(come_back(address))
    assert done.status_code == 200 and "Vault is connected" in done.text
    listed = web.get("/v1/connections", headers=HEAD)
    assert listed.json()["apps"][0]["state"] == "ready" and "s3cret" not in listed.text
    assert web.post("/v1/connections/vault/check", headers=HEAD).json()["tools"][0]["name"] == "get_secret"
    assert "s3cret" not in str([e.payload for e in web.lp.ledger.events()])
    # it's forgotten with the app
    kept = web.lp.connections.folder / "clients.json"
    assert "s3cret" in kept.read_text() and (sys.platform == "win32" or kept.stat().st_mode & 0o077 == 0)
    web.delete("/v1/connections/vault", headers=HEAD)
    assert "s3cret" not in kept.read_text() and not vault.tokens


def test_canva_is_set_up_once_and_then_works_like_any_other(web, closed_vault, monkeypatch):
    from lifepilot.connections import catalogue
    canva = replace(catalogue.app("canva"), url=closed_vault.url)
    monkeypatch.setattr(catalogue, "APPS", (canva,))

    class Model:
        provider, model = "fake", "fake"

        def __init__(self, *turns):
            self.turns = list(turns)

        def respond(self, *_):
            return self.turns.pop(0)

    def say(text, *turns):
        web.lp.conversation = Conversation(web.lp, Model(*turns))
        return web.post("/v1/chat", headers=HEAD, json={"text": text}).json()["messages"][-1]["meta"]
    meta = say("connect Canva", Turn("", [ToolCall("connect_app", {"name": "canva"}, "1")]), Turn("The steps are on your screen."))
    assert (meta["links"][0]["label"], meta["links"][0]["path"]) == ("Set up Canva", "/apps#canva")
    assert meta["tools"][0]["message"].startswith("Canva only lets in assistants that are registered with it")
    how = web.get("/v1/connections/canva/client", headers=HEAD).json()
    assert how["url"] == canva.register_url and how["steps"] == list(canva.register) and "Canva MCP" in " ".join(how["steps"])
    given = by_hand(closed_vault, how["back"], " ".join(canva.scopes))
    page = web.get(web.put("/v1/connections/canva/client", json=given, headers=HEAD).json()["path"])
    address = unescape(re.search(r'class="go"[^>]*href="([^"]+)"', page.text).group(1))
    assert "design%3Acontent%3Aread" in address                                # the vault doesn't say what to ask for
    assert "Canva is connected" in web.get(come_back(address)).text
    assert set(next(iter(closed_vault.tokens.values())).scopes) == set(canva.scopes)
    meta = say("what's the word?", Turn("", [ToolCall("use_app", {"app": "Canva", "request": "the word?"}, "1")]),
               Turn("", [ToolCall("get_secret", {}, "2")]), Turn("mango"), Turn("It's mango."))
    assert meta["tools"][0] == {"name": "use_app", "ok": True, "message": "mango"}


def test_an_app_that_has_moved_is_found_at_its_new_address(web, closed_vault, monkeypatch):
    from lifepilot.connections import catalogue
    old = catalogue.app("linear")
    web.lp.connections.add(known="linear")
    monkeypatch.setattr(catalogue, "APPS", (replace(old, url=closed_vault.url),))
    assert web.lp.connections.get("linear")["url"] == closed_vault.url
