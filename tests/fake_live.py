"""A stand-in for Google's Gemini Live service, so tests can hold a whole talk with nothing leaving the computer.

It speaks the same WebSocket messages. A test plays the model: `heard` is what it would have understood you say, `say`
is its answer (as sound and as text), and `call` is a tool it picks. What LifePilot sends arrives in `setup`, `texts`,
`results` and `audio_s`.
"""
from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import math
import struct


def tone(seconds: float, *, rate: int = 24000, hz: float = 220.0, level: int = 6000) -> bytes:
    n = int(seconds * rate)
    return struct.pack(f"<{n}h", *(int(level * math.sin(2 * math.pi * hz * i / rate)) for i in range(n)))


def _get(d: dict, key: str, default=None):
    """The client library writes some names in camelCase and some in snake_case."""
    snake = "".join("_" + c.lower() if c.isupper() else c for c in key)
    return d.get(key, d.get(snake, default))


class FakeLive:
    def __init__(self) -> None:
        self.setup: dict = {}
        self.setups = 0
        self.texts: list[str] = []          # words put in front of the model, typed or from LifePilot
        self.results: dict[str, dict] = {}  # call id -> what the tool answered
        self.audio_s = 0.0                  # how much sound arrived
        self.answer_wanted = 0              # times the model was told it's its turn
        self.connect_delay = 0.0
        self.refuse: tuple[int, str] | None = None
        self.unreachable: Exception | None = None   # what every new connection fails with
        self.address = ""                   # where the last one went
        self._ws = None
        self._n = 0
        self._server = None
        self.changed = asyncio.Condition()

    async def __aenter__(self) -> "FakeLive":
        """Start the stand-in and point Google's client library at it, for as long as the block runs."""
        from google.genai import live
        from websockets.asyncio.client import connect
        from websockets.asyncio.server import serve
        self._server = await serve(self._session, "127.0.0.1", 0, max_size=None)
        port = self._server.sockets[0].getsockname()[1]
        self._real = live.ws_connect

        @contextlib.asynccontextmanager
        async def dial(uri, **how):
            self.address = uri.split("?")[0]
            if self.unreachable is not None:
                raise self.unreachable
            checks = {k: how[k] for k in ("ping_interval", "ping_timeout", "close_timeout") if k in how}
            async with connect(f"ws://127.0.0.1:{port}/", max_size=None, **checks) as ws:
                yield ws
        live.ws_connect = dial
        return self

    async def __aexit__(self, *_) -> None:
        from google.genai import live
        live.ws_connect = self._real
        self._server.close()
        with contextlib.suppress(Exception):
            await asyncio.wait_for(self._server.wait_closed(), 2)

    async def _session(self, ws) -> None:
        first = json.loads(await ws.recv())
        self.setup, self.setups = first["setup"], self.setups + 1
        await asyncio.sleep(self.connect_delay)
        if self.refuse:
            await ws.close(*self.refuse)
            return
        await ws.send(json.dumps({"setupComplete": {}}))
        self._ws = ws
        await self._note()
        from websockets.exceptions import ConnectionClosed
        with contextlib.suppress(ConnectionClosed):
            async for raw in ws:
                self._take(json.loads(raw))
                await self._note()

    def _take(self, m: dict) -> None:
        live = _get(m, "realtimeInput", {})
        if "audio" in live:
            data = base64.urlsafe_b64decode(live["audio"]["data"].replace("+", "-").replace("/", "_"))
            self.audio_s += len(data) / 2 / int(_get(live["audio"], "mimeType").split("rate=")[1])
        if (live.get("text") or "").strip():
            self.texts.append(live["text"])
        content = _get(m, "clientContent", {})
        for turn in content.get("turns") or []:
            self.texts += [p["text"] for p in turn.get("parts", []) if p.get("text", "").strip()]
        if _get(content, "turnComplete"):
            self.answer_wanted += 1
        for r in _get(_get(m, "toolResponse", {}), "functionResponses", []):
            self.results[r["id"]] = r["response"]

    async def _note(self) -> None:
        async with self.changed:
            self.changed.notify_all()

    async def until(self, what, timeout: float = 5.0):
        """Wait for something to become true and return it."""
        async def wait():
            async with self.changed:
                while not what():
                    with contextlib.suppress(asyncio.TimeoutError):
                        await asyncio.wait_for(self.changed.wait(), 0.05)
                return what()
        return await asyncio.wait_for(wait(), timeout)

    async def connected(self) -> None:
        await self.until(lambda: self._ws)

    async def drops(self) -> None:
        """The line breaks. The next one is a new one (`connected`)."""
        ws, self._ws = self._ws, None
        await ws.close(1011, "internal error")

    def goes_silent(self) -> None:
        """The cable is out: nothing arrives any more, and nobody says so."""
        self._ws.transport.pause_reading()
        self._ws = None

    async def _send(self, **message) -> None:
        await self._ws.send(json.dumps(message))

    # ------------------------------------------------------------- playing the model
    async def heard(self, text: str) -> None:
        await self._send(serverContent={"inputTranscription": {"text": text}})

    async def say(self, text: str, seconds: float = 0.2, *, finish: bool = True) -> None:
        sound = base64.b64encode(tone(seconds)).decode()
        await self._send(serverContent={"modelTurn": {"parts": [
            {"inlineData": {"mimeType": "audio/pcm;rate=24000", "data": sound}}]}})
        await self._send(serverContent={"outputTranscription": {"text": text}})
        if finish:
            await self.finish()

    async def finish(self) -> None:
        await self._send(serverContent={"turnComplete": True}, usageMetadata={"totalTokenCount": 1})

    async def interrupted(self) -> None:
        await self._send(serverContent={"interrupted": True})

    async def call(self, name: str, /, **args) -> str:
        """The model picks a tool. Returns the call's id; its answer turns up in `results`."""
        self._n += 1
        cid = f"call-{self._n}"
        await self._send(toolCall={"functionCalls": [{"id": cid, "name": name, "args": args}]})
        return cid

    async def asks(self, name: str, /, **args) -> dict:
        """Pick a tool and wait for its answer."""
        cid = await self.call(name, **args)
        return await self.until(lambda: self.results.get(cid), 10)

    @property
    def tools(self) -> dict[str, dict]:
        return {d["name"]: d for t in self.setup.get("tools", []) for d in _get(t, "functionDeclarations", [])}
