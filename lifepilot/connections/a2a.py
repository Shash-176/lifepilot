"""Talking to an agent on the network through A2A, the open agent-to-agent protocol.

An agent publishes a card at `/.well-known/agent-card.json` that says where it listens. LifePilot reads the card,
sends the request as a message and, when the agent answers with a task instead of a reply, checks on the task until
it's finished. Versions 1.0 and 0.3 are both in use, and differ only in names, so both are handled here.
"""
from __future__ import annotations

import time
import uuid
from dataclasses import dataclass
from typing import Any, Callable
from urllib.parse import urljoin, urlsplit

import httpx

CARD = "/.well-known/agent-card.json"
OLD_CARD = "/.well-known/agent.json"
WORKING = {"submitted", "working", "unspecified", "unknown"}


class A2AError(RuntimeError):
    """The agent couldn't be reached or refused. The message is safe to show."""


@dataclass
class Card:
    name: str
    about: str
    url: str            # where it listens
    version: str        # "1.0" or "0.3"


@dataclass
class Reply:
    text: str
    state: str          # completed | input_required | failed | rejected | canceled | auth_required
    context: str | None = None


def read_card(address: str, *, headers: dict[str, str] | None = None, client: httpx.Client | None = None) -> Card:
    """The agent's own description. `address` is its site, or the card's own address."""
    own = client is None
    http = client or httpx.Client(timeout=15, follow_redirects=True)
    try:
        for path in ([""] if urlsplit(address).path.endswith(".json") else [CARD, OLD_CARD]):
            base = address if not path else address.rstrip("/")
            try:
                r = http.get(base + path, headers=headers)
            except httpx.HTTPError as exc:
                raise A2AError("I couldn't reach that agent") from exc
            if r.status_code == 200:
                try:
                    return _card(r.json(), str(r.url))
                except (ValueError, AttributeError, TypeError) as exc:
                    raise A2AError("that agent's description isn't one I can read") from exc
        raise A2AError("there's no agent at that address (no agent card)")
    finally:
        if own:
            http.close()


def _card(d: dict[str, Any], at: str) -> Card:
    name, about = str(d.get("name") or "Agent")[:60], str(d.get("description") or "")[:200]
    for i in d.get("supportedInterfaces") or []:
        if str(i.get("protocolBinding", "")).upper() == "JSONRPC" and i.get("url"):
            return Card(name, about, _same_site(i["url"], at), str(i.get("protocolVersion") or "1.0"))
    if d.get("url") and str(d.get("preferredTransport") or "JSONRPC").upper() == "JSONRPC":
        return Card(name, about, _same_site(d["url"], at), str(d.get("protocolVersion") or "0.3"))
    raise A2AError("that agent doesn't speak a version of the protocol I know")


def _same_site(url: str, at: str) -> str:
    """The key goes to this address, so a card may not send it to another site."""
    full = urljoin(at, url)
    a, b = urlsplit(full), urlsplit(at)
    if a.scheme not in ("http", "https") or a.hostname != b.hostname or (b.scheme == "https" and a.scheme != "https"):
        raise A2AError("that agent's card points to a different site, so I won't use it")
    return full


def ask(card: Card, text: str, *, context: str | None = None, headers: dict[str, str] | None = None,
        timeout: float = 540, cancelled: Callable[[], bool] = lambda: False, client: httpx.Client | None = None,
        poll_s: float = 2.0) -> Reply:
    """Send one message and wait for the answer."""
    new = not card.version.startswith("0.")
    head = {**(headers or {}), **({"A2A-Version": "1.0"} if new else {})}
    msg: dict[str, Any] = {"messageId": str(uuid.uuid4())}
    if new:
        msg |= {"role": "ROLE_USER", "parts": [{"text": text}]}
    else:
        msg |= {"kind": "message", "role": "user", "parts": [{"kind": "text", "text": text}]}
    if context:
        msg["contextId"] = context
    own = client is None
    http = client or httpx.Client(timeout=httpx.Timeout(120, connect=15))
    until = time.monotonic() + timeout
    try:
        res = _rpc(http, card.url, "SendMessage" if new else "message/send", {"message": msg}, head)
        while True:
            reply, task = _read(res)
            if reply is not None:
                return reply
            if cancelled():
                _quietly(http, card.url, "CancelTask" if new else "tasks/cancel", {"id": task}, head)
                return Reply("", "canceled", context)
            if time.monotonic() > until:
                raise A2AError("it took too long to answer")
            time.sleep(poll_s)
            res = _rpc(http, card.url, "GetTask" if new else "tasks/get", {"id": task}, head)
    finally:
        if own:
            http.close()


def _rpc(http: httpx.Client, url: str, method: str, params: dict[str, Any], headers: dict[str, str]) -> dict[str, Any]:
    try:
        r = http.post(url, json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params}, headers=headers)
    except httpx.HTTPError as exc:
        raise A2AError("the connection to that agent broke") from exc
    if r.status_code in (401, 403):
        raise A2AError("that agent didn't accept the key")
    try:
        body = r.json()
    except ValueError as exc:
        raise A2AError(f"that agent answered with an error ({r.status_code})") from exc
    if not isinstance(body, dict) or "result" not in body:
        why = (body.get("error") or {}).get("message") if isinstance(body, dict) else None
        raise A2AError(f"that agent said: {str(why)[:200]}" if why else f"that agent answered with an error ({r.status_code})")
    return body["result"] or {}


def _quietly(*args) -> None:
    try:
        _rpc(*args)
    except A2AError:
        pass


def _read(res: dict[str, Any]) -> tuple[Reply | None, str]:
    """A finished reply, or the id of the task still being worked on."""
    task = res.get("task") or (res if "status" in res else None)
    if task is None:
        m = res.get("message") or res
        return Reply(_words(m.get("parts")), "completed", m.get("contextId")), ""
    status = task.get("status") or {}
    state = str(status.get("state") or "unknown").lower().removeprefix("task_state_").replace("-", "_")
    if state in WORKING:
        return None, str(task.get("id"))
    made = "\n\n".join(t for a in task.get("artifacts") or [] if (t := _words(a.get("parts"))))
    said = _words((status.get("message") or {}).get("parts"))
    text = made or said if state == "completed" else said or made
    return Reply(text, state, task.get("contextId")), str(task.get("id"))


def _words(parts: Any) -> str:
    return "\n".join(str(p["text"]) for p in parts or [] if isinstance(p, dict) and p.get("text")).strip()
