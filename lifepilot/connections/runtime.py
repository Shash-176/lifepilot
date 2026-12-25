"""Open connections to apps (MCP servers), kept on one background thread with its own event loop.

The rest of LifePilot is synchronous and calls `tools()` and `call()` from a worker thread. An app is connected on
first use, stays open while it's being used, and is closed after `IDLE_S` without a call. The SDK wants a client
to be opened and closed by the same task, so each open app has a small task that holds it.

When a connection breaks:

* the app never saw the request (its session had expired): reconnect and send it again;
* a lookup was cut off: look it up again;
* a change was cut off: it may or may not have happened, so it's never repeated. `Unsure` says so, and the
  model checks before it tries again.
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import threading
import time
from concurrent.futures import TimeoutError as TookTooLong
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping

log = logging.getLogger(__name__)

IDLE_S = 600
CONNECT_S = 30
CALL_S = 60
MAX_TOOLS = 200
RESULT_CHARS = 8000
ASKED_BACK = ("{app} wanted to ask the person something itself, which only works inside {app}. If it's clear what's missing, put "
              "it in the arguments and try again. Otherwise ask, or say that this step has to be done in {app}.")


class AppError(RuntimeError):
    """The app couldn't be used. The message is safe to show or say."""


class SignInNeeded(AppError):
    """You have to sign in (again) before this app can be used. `challenge` is what the app asked for."""
    challenge: Any = None


class NotAnApp(AppError):
    """Something answers at this address, but no app LifePilot could use."""


class Unsure(AppError):
    """The connection broke after a change was sent, so it may or may not have happened."""


@dataclass
class Tool:
    name: str
    title: str
    description: str
    schema: dict[str, Any]
    hints: dict[str, Any] = field(default_factory=dict)     # read_only / destructive, as the app claims


@dataclass
class Outcome:
    text: str
    ok: bool = True


class _Link:
    """One open app: the client, and the task that opened it and will close it."""

    def __init__(self, app_id: str):
        self.id = app_id
        self.client: Any = None
        self.ready: asyncio.Future = asyncio.get_running_loop().create_future()
        self.closing = asyncio.Event()
        self.over = False
        self.tools: list[Tool] | None = None
        self.used = time.monotonic()
        self.task: asyncio.Task | None = None


class Runtime:
    def __init__(self, target: Callable[[Mapping[str, Any]], tuple[Any, Any]], *, idle_s: float = IDLE_S):
        """`target(connection)` gives what to connect to (an address, a local program or, in tests, a server
        object) and how to sign in there (or None)."""
        self._target = target
        self._idle_s = idle_s
        self._start = threading.Lock()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._links: dict[str, _Link] = {}

    # ------------------------------------------------------------ the thread
    def _ensure(self) -> asyncio.AbstractEventLoop:
        with self._start:
            if self._loop is None:
                self._loop = asyncio.new_event_loop()
                self._thread = threading.Thread(target=self._serve, args=(self._loop,), name="lifepilot-apps",
                                                daemon=True)
                self._thread.start()
            return self._loop

    def _serve(self, loop: asyncio.AbstractEventLoop) -> None:
        asyncio.set_event_loop(loop)
        sweep = loop.create_task(self._sweep())
        try:
            loop.run_forever()
            sweep.cancel()
            loop.run_until_complete(asyncio.gather(sweep, return_exceptions=True))
            loop.run_until_complete(loop.shutdown_asyncgens())
        finally:
            loop.close()

    def run(self, coro, timeout: float):
        """Run a coroutine on the apps' event loop and wait for it. Not for use on that loop itself."""
        fut = asyncio.run_coroutine_threadsafe(coro, self._ensure())
        try:
            return fut.result(timeout)
        except TookTooLong as exc:
            fut.cancel()
            raise AppError("it took too long to answer") from exc

    def shutdown(self) -> None:
        with self._start:
            loop, self._loop = self._loop, None
        if loop is None:
            return
        with contextlib.suppress(Exception):
            asyncio.run_coroutine_threadsafe(self._close_all(), loop).result(10)
        loop.call_soon_threadsafe(loop.stop)
        if self._thread is not None:
            self._thread.join(5)

    async def _close_all(self) -> None:
        links = list(self._links.values())
        for link in links:
            link.closing.set()
        if links:
            await asyncio.wait([link.task for link in links if link.task], timeout=5)

    async def _sweep(self) -> None:
        while True:
            await asyncio.sleep(min(60.0, self._idle_s))
            for link in list(self._links.values()):
                if time.monotonic() - link.used > self._idle_s:
                    link.closing.set()

    # -------------------------------------------------------- what others use
    def tools(self, conn: Mapping[str, Any], *, refresh: bool = False, within: float = CONNECT_S * 2) -> list[Tool]:
        return self.run(self._tools(conn, refresh), within)

    def call(self, conn: Mapping[str, Any], name: str, args: dict[str, Any], *, changes: bool,
             timeout: float = CALL_S, within: float | None = None, chars: int = RESULT_CHARS) -> Outcome:
        """`timeout` is for the app to answer. `within` also counts connecting to it. `chars`: the most of an answer."""
        return self.run(self._call(conn, name, args, changes, timeout, chars), within or timeout + CONNECT_S)

    def close(self, app_id: str) -> None:
        """Drop an open connection, so the next use connects afresh (a new key, a new sign-in, or none)."""
        if self._loop is None:
            return

        async def shut() -> None:
            link = self._links.pop(app_id, None)
            if link is not None:
                link.closing.set()
                if link.task is not None:
                    await asyncio.wait([link.task], timeout=5)
        with contextlib.suppress(AppError):
            self.run(shut(), 10)

    # ------------------------------------------------------------ on the loop
    async def _open(self, conn: Mapping[str, Any]) -> _Link:
        link = self._links.get(conn["id"])
        if link is None or link.over or link.closing.is_set():
            link = self._links[conn["id"]] = _Link(conn["id"])
            link.task = asyncio.create_task(self._hold(link, conn))
        try:
            await asyncio.wait_for(asyncio.shield(link.ready), CONNECT_S)
        except (asyncio.TimeoutError, TimeoutError) as exc:
            link.closing.set()
            if link.task is not None:
                link.task.cancel()
            self._links.pop(link.id, None)
            raise AppError("it didn't answer in time") from exc
        except Exception as exc:  # noqa: BLE001 - every failure becomes words
            raise explain(exc, conn) from exc
        link.used = time.monotonic()
        return link

    async def _hold(self, link: _Link, conn: Mapping[str, Any]) -> None:
        try:
            server, auth = self._target(conn)
            if not isinstance(server, str):
                await self._stay(link, server)
                return
            try:
                await self._stay(link, server, auth=auth, keep_open_on_network_error=True)
            except Exception as exc:  # noqa: BLE001 - may be an exception group from the SDK's tasks
                if link.ready.done() or not _turned_away(exc):
                    raise
                await self._stay_the_old_way(link, server, auth, exc)
        except asyncio.CancelledError:
            if not link.ready.done():
                link.ready.cancel()
        except BaseException as exc:  # noqa: BLE001 - may be an exception group from the SDK's tasks
            if link.ready.done():
                log.info("%s: the connection closed (%s)", link.id, type(exc).__name__)
            else:
                link.ready.set_exception(exc if isinstance(exc, Exception) else RuntimeError(str(exc)))
        finally:
            link.over = True
            if self._links.get(link.id) is link:
                del self._links[link.id]

    async def _stay(self, link: _Link, server: Any, **how: Any) -> None:
        """Connects, says so, and stays connected until it's told to close."""
        from mcp import Client
        async with Client(server, read_timeout_seconds=CALL_S, **how) as client:
            link.client = client
            if not link.ready.done():
                link.ready.set_result(None)
            await link.closing.wait()

    async def _stay_the_old_way(self, link: _Link, url: str, auth: Any, first: Exception) -> None:
        """Apps from before 2025 answer at the same kind of address with a stream (SSE). `first` is what the usual way said."""
        from mcp.client.sse import sse_client
        try:
            await self._stay(link, sse_client(url, auth=auth))
        except Exception as exc:  # noqa: BLE001
            if link.ready.done() or _status(exc) >= 500:          # it's the right place, but it's down
                raise
            raise NotAnApp("there's no app I can use at that address. The app's help pages have the right one, which "
                           "often ends in /mcp") from first

    async def _tools(self, conn: Mapping[str, Any], refresh: bool) -> list[Tool]:
        for attempt in (1, 2):
            link = await self._open(conn)
            if link.tools is not None and not refresh:
                return link.tools
            try:
                out: list[Tool] = []
                cursor = None
                while len(out) < MAX_TOOLS:
                    page = await link.client.list_tools(cursor=cursor)
                    out += [_tool(t) for t in page.tools if not (t.execution and t.execution.task_support == "required")]
                    cursor = page.next_cursor
                    if not cursor:
                        break
                link.tools = out[:MAX_TOOLS]
                return link.tools
            except Exception as exc:  # noqa: BLE001
                self._drop(link)
                if attempt == 2 or not _broken(exc):
                    raise explain(exc, conn) from exc
        raise AssertionError("unreachable")

    async def _call(self, conn: Mapping[str, Any], name: str, args: dict[str, Any], changes: bool,
                    timeout: float, chars: int) -> Outcome:
        from mcp.shared.exceptions import MCPError, RequestTimeoutError, SessionNotFoundError
        for attempt in (1, 2):
            link = await self._open(conn)
            try:
                res = await link.client.call_tool(name, args, read_timeout_seconds=timeout)
                link.used = time.monotonic()
                return Outcome(_text(res, chars), not res.is_error)
            except RequestTimeoutError as exc:         # it may still be at it, so a change isn't tried twice
                link.used = time.monotonic()
                said = f"{conn['name']} didn't answer within {round(timeout)} seconds"
                if changes:
                    raise Unsure(f"{said}, so I can't tell if that went through") from exc
                raise AppError(said) from exc
            except Exception as exc:  # noqa: BLE001
                if isinstance(exc, MCPError) and not _broken(exc) and not _wants_sign_in(exc):
                    said = ASKED_BACK.format(app=conn["name"]) if "elicitation not supported" in str(exc).lower() else str(exc)
                    return Outcome(_short(said), ok=False)             # the app said no: the model may correct itself
                self._drop(link)
                unseen = isinstance(exc, SessionNotFoundError)
                if _broken(exc) and changes and not unseen:
                    raise Unsure(f"the connection to {conn['name']} broke before it answered, so I can't tell if "
                                 "that went through") from exc
                if attempt == 2 or not _broken(exc):
                    raise explain(exc, conn) from exc
        raise AssertionError("unreachable")

    def _drop(self, link: _Link) -> None:
        link.closing.set()
        if self._links.get(link.id) is link:
            del self._links[link.id]


def _tool(t: Any) -> Tool:
    a = t.annotations
    hints = {"read_only": bool(a and a.read_only_hint), "destructive": bool(a and a.destructive_hint)}
    return Tool(t.name, t.title or (a.title if a and a.title else "") or "", t.description or "",
                t.input_schema or {}, hints)


def _text(res: Any, chars: int = RESULT_CHARS) -> str:
    """A tool's answer as text for the model, cut to a length it can work with."""
    out = []
    for c in res.content or []:
        kind = getattr(c, "type", "")
        if kind == "text":
            out.append(c.text)
        elif kind == "resource_link":
            out.append(f"{c.title or c.name}: {c.uri}")
        elif kind == "resource":
            out.append(getattr(c.resource, "text", None) or f"[a file: {c.resource.uri}]")
        elif kind in ("image", "audio"):
            out.append(f"[{'an' if kind[0] in 'ai' else 'a'} {kind}]")
    text = "\n".join(out).strip()
    if not text and res.structured_content is not None:
        text = json.dumps(res.structured_content, ensure_ascii=False, default=str)
    return _short(text or ("It didn't work." if res.is_error else "Done."), chars)


def _short(text: str, chars: int = RESULT_CHARS) -> str:
    return text if len(text) <= chars else text[:chars] + "\n… (cut: ask for less at a time)"


def _leaves(exc: BaseException) -> list[BaseException]:
    """The real errors inside exception groups and causes, outermost first."""
    out: list[BaseException] = []
    todo = [exc]
    while todo and len(out) < 50:
        e = todo.pop(0)
        out.append(e)
        todo += list(getattr(e, "exceptions", ()))
        if e.__cause__ is not None:
            todo.append(e.__cause__)
    return out


def _broken(exc: BaseException) -> bool:
    """The connection failed, as opposed to the app answering with an error."""
    from mcp.shared.exceptions import ConnectionClosedError, SessionNotFoundError
    import httpx2
    return any(isinstance(e, (ConnectionClosedError, SessionNotFoundError, httpx2.TransportError, TimeoutError))
               for e in _leaves(exc)) and not _wants_sign_in(exc)


def _turned_away(exc: BaseException) -> bool:
    """Something answered, but not the way an app does: a wrong address, a web page, or an app from before 2025."""
    from mcp.shared.exceptions import MCPError
    return _status(exc) > 0 or any(isinstance(e, MCPError) and str(e).startswith(
        ("Not Found", "Server returned an error response", "Unexpected content type", "Redirect")) for e in _leaves(exc))


def _status(exc: BaseException) -> int:
    """The web error an app answered with, or 0."""
    import httpx2
    return next((e.response.status_code for e in _leaves(exc) if isinstance(e, httpx2.HTTPStatusError)), 0)


def _wants_sign_in(exc: BaseException) -> bool:
    from mcp.client.oauth import AuthorizationRequiredError
    return any(isinstance(e, AuthorizationRequiredError) for e in _leaves(exc))


def explain(exc: BaseException, conn: Mapping[str, Any]) -> AppError:
    """What went wrong, in words, from whatever the SDK raised."""
    if isinstance(exc, AppError):
        return exc
    import httpx2
    from mcp.client.oauth import AuthorizationRequiredError, OAuthError
    from mcp.shared.exceptions import MCPError
    found = _leaves(exc)
    name = conn["name"]

    def first(*kinds):
        return next((e for e in found if isinstance(e, kinds)), None)
    e = first(AuthorizationRequiredError)
    if e is not None:
        if conn["sign_in"] == "key":
            return AppError(f"{name} didn't accept the key. Add a new one on the Apps page")
        needed = SignInNeeded(f"{name} needs you to sign in")
        needed.challenge = e.challenge
        return needed
    e = first(OAuthError)
    if e is not None:
        return AppError(f"signing in to {name} isn't working right now ({e.reason.replace('_', ' ')})")
    if status := _status(exc):
        return AppError(f"{name} answered with an error ({status})")
    if first(FileNotFoundError, PermissionError, NotADirectoryError):
        return AppError(f"the program for {name} isn't installed on the LifePilot computer")
    if first(httpx2.TransportError, ConnectionError, TimeoutError):
        return AppError(f"I couldn't reach {name}")
    e = first(MCPError)
    if e is not None:
        return AppError(f"{name} said: {_short(str(e))[:200]}")
    if first(ImportError):
        return AppError('connected apps need one more install on the LifePilot computer: pip install -e ".[apps]"')
    log.warning("%s failed: %r", name, exc)
    return AppError(f"{name} didn't work ({type(found[-1]).__name__})")
