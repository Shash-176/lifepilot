"""The LifePilot server: one always-on process that the phone, Telegram and the PC talk to.

    python -m lifepilot serve

It runs three things in one event loop, sharing one `LifePilot` and one ledger:

* an HTTP API (FastAPI) under /v1, protected by a bearer token (`LIFEPILOT_API_TOKEN`);
* the scheduler heartbeat, once a minute (tether, chief, follow-ups, debrief);
* the Telegram bot, if `TELEGRAM_BOT_TOKEN` is set, as one more door.

Almost everything runs on the event loop thread on purpose: SQLite and the agents are fast and
single-user. What waits on something else (connected apps, other agents, the web) runs in worker threads, and
the ledger's lock keeps their writes in one piece.
"""
from __future__ import annotations

import asyncio
import contextlib
import functools
import hmac
import json
import logging
import secrets
import time
from datetime import datetime
from importlib import resources
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from pydantic import BaseModel, Field

from . import __version__, backup, pages, private
from .calls import YOU_STARTED, CallManager, CallNotifier, FcmPusher
from .commands import CommandError
from .config import Settings
from .connections import AppError
from .core import LifePilot, describe
from .google_api import GoogleError
from .home import home
from .pair import lets_in
from .phone import Phone
from .metrics import baseline
from . import uptime as uptime_mod
from .reach import LONGEST_S, Reach
from .scheduler import FanOut, LogNotifier, Notice, Notifier, Scheduler
from .uptime import UptimeLog
from .voice import missing as voice_missing

log = logging.getLogger(__name__)

SIGN_IN_COOKIE = "lp_signin"      # ties an app's sign-in to the browser that started it


class CaptureIn(BaseModel):
    text: str = Field(min_length=1, max_length=4000)
    source: str = "api"


class DeviceIn(BaseModel):
    device: str = Field(min_length=4, max_length=100)   # stable per install, chosen by the app
    platform: str = Field(pattern="^(android|web)$")
    name: str | None = Field(default=None, max_length=100)
    push_token: str | None = Field(default=None, max_length=4096)


class StartIn(BaseModel):
    reason: str | None = Field(default=None, max_length=200)
    about: str | None = Field(default=None, max_length=1000)


class RateIn(BaseModel):
    worth_it: bool


class OfferIn(BaseModel):
    sdp: str = Field(max_length=100_000)
    type: str
    pc_id: str | None = None
    restart_pc: bool | None = None
    can: list[str] = Field(default_factory=list, max_length=40)    # what the device can do for you (phone.py)


class TalkIn(OfferIn):
    reason: str | None = Field(default=None, max_length=200)       # only when it isn't you starting to talk
    device: str | None = Field(default=None, max_length=100)       # which phone or browser this is
    again: str | None = Field(default=None, max_length=40)         # the talk it lost the line to and wants back


class DidIn(BaseModel):
    """How something went on the phone."""
    device: str = Field(min_length=8, max_length=100)
    id: str = Field(max_length=40)
    ok: bool
    message: str = Field(default="", max_length=8000)
    data: dict[str, Any] = Field(default_factory=dict)


class IceIn(BaseModel):
    candidate: str
    sdp_mid: str
    sdp_mline_index: int


class IcePatchIn(BaseModel):
    pc_id: str
    candidates: list[IceIn]


class RuleIn(BaseModel):
    command: str = Field(min_length=1, max_length=100)
    who: str = Field(default="assistant", pattern="^(assistant|you)$")
    decision: str = Field(default="ask", pattern="^(do|ask|never)$")
    said: str | None = Field(default=None, max_length=1000)


class RuleOut(BaseModel):
    command: str
    who: str = Field(default="assistant", pattern="^(assistant|you)$")


class AnswerIn(BaseModel):
    answer: str = Field(pattern="^(allow_once|always|deny)$")


class StatementIn(BaseModel):
    text: str = Field(min_length=1, max_length=5_000_000)    # the CSV file's contents
    name: str = Field(default="statement", max_length=200)
    account: str = Field(default="", max_length=40)
    dry_run: bool = False


class SmsIn(BaseModel):
    text: str = Field(min_length=1, max_length=2000)
    received: datetime | None = None


class SmsBatchIn(BaseModel):
    messages: list[SmsIn] = Field(min_length=1, max_length=500)


class ChatIn(BaseModel):
    text: str = Field(default="", max_length=4000)
    shared: str = Field(default="", max_length=12000)     # handed over from another app, perhaps with nothing said
    channel: str = Field(default="main", pattern="^[a-z]{1,20}$")
    door: str = Field(default="web", pattern="^[a-z0-9_-]{1,20}$")   # web, app, desktop…
    device: str | None = Field(default=None, min_length=8, max_length=100)   # picks up its steps at /v1/phone/do
    can: list[str] = Field(default_factory=list, max_length=40)              # what it can do for you (phone.py)


class MemoryIn(BaseModel):
    text: str = Field(min_length=1, max_length=300)
    kind: str = Field(default="other", pattern="^(about_me|preference|person|goal|place|health|work|other)$")


class ConnectionIn(BaseModel):
    """An app or agent to connect: one from the catalogue (`known`), or any other by its address."""
    known: str | None = Field(default=None, max_length=60)
    kind: str = Field(default="app", pattern="^(app|agent)$")
    name: str = Field(default="", max_length=60)
    url: str = Field(default="", max_length=500)
    about: str = Field(default="", max_length=200)
    sign_in: str = Field(default="auto", pattern="^(auto|key|none)$")
    header: str = Field(default="", pattern="^[A-Za-z0-9-]{0,60}$")
    source: str = Field(default="address", pattern="^(address|registry)$")
    key: str = Field(default="", max_length=4000)


class ConnectionChange(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=60)
    mode: str | None = Field(default=None, pattern="^(auto|ask|read)$")
    enabled: bool | None = None


class KeyIn(BaseModel):
    key: str = Field(min_length=1, max_length=4000)


class ClientIn(BaseModel):
    """What an app gave you when you registered LifePilot with it."""
    client_id: str = Field(max_length=500, pattern=r"^\s*\S+\s*$")
    client_secret: str = Field(default="", max_length=2000, pattern=r"^\s*\S*\s*$")


class GoogleIn(BaseModel):
    """Your own Google project's client, the first time; nothing after that."""
    client_id: str = Field(default="", max_length=200)
    client_secret: str = Field(default="", max_length=200)


class CommandIn(BaseModel):
    args: dict[str, Any] = Field(default_factory=dict)
    utterance: str | None = Field(default=None, max_length=4000)  # the words that led to it
    source: str = "api"                                            # which door: app, call, desktop…
    actor: str = "user"                                            # user | concierge | …


def load_voice() -> None:
    """The voice library takes a few seconds to load. Doing that now makes the first talk open as fast as the next ones."""
    try:
        from .voice.concierge import load
        load()
    except Exception:  # noqa: BLE001 - the talk that needs it will say what's wrong
        log.exception("couldn't load the voice library")


def build_api(lp: LifePilot, *, token: str, scheduler: Scheduler | None = None,
              notifier: Notifier | None = None, calls: CallManager | None = None,
              heartbeat_s: float | None = 60.0, extra_startup=None, extra_shutdown=None,
              request_exit=None, control_poll_s: float = 2.0, jobs_poll_s: float | None = 2.0) -> FastAPI:
    """Build the app. `heartbeat_s=None` turns the background heartbeat off (tests).

    `request_exit` (called with no arguments) stops the server. It is used by the control file:
    writing `restart` or `stop` to data/control asks a running server to exit, which lets a
    Windows startup task pick up new code without administrator rights (scripts/windows).
    """
    scheduler = scheduler or Scheduler(lp)
    notifier = notifier or LogNotifier()
    calls = lp.checkup.calls = calls or CallManager(lp)
    live_calls: set[asyncio.Task] = set()
    webrtc: dict[str, Any] = {}
    steps_for: dict[str, asyncio.Queue] = {}      # device -> steps it should do, picked up at /v1/phone/do
    writing_from: dict[str, Phone] = {}           # device -> what it can do, while it waits for an answer

    async def deliver(notice: Notice) -> None:
        reach.delivering += 1
        try:
            calls.talks.tell(notice.text)          # you're talking right now: hear it there too
            await notifier.deliver(notice)
        finally:
            reach.delivering -= 1

    one_beat = asyncio.Lock()

    async def beat() -> None:
        async with one_beat:
            await scheduler.run(deliver)
            calls.expire()
            for note in await rings.follow_up() if rings else []:
                await deliver(scheduler.send(note))
            lp.commands.policy.expire()

    rings = next((n for n in getattr(notifier, "notifiers", [notifier]) if isinstance(n, CallNotifier)), None)
    reach = Reach(lp, calls, beat)

    uptime = UptimeLog(lp.s.db_path.parent / "uptime.log")
    copying = backup.Nightly(lp.ledger.path) if lp.ledger.path else None

    async def heartbeat(stop: asyncio.Event) -> None:
        while not stop.is_set():
            try:
                uptime.beat(lp.now())
                await beat()
                if copying:
                    await asyncio.to_thread(copying, lp.now())
                if lp._browser is not None:
                    await asyncio.to_thread(lp._browser.close_if_idle)
            except Exception:  # noqa: BLE001 - keep beating whatever happens
                log.exception("heartbeat failed")
            with contextlib.suppress(asyncio.TimeoutError):
                # on the full minute, so that what's due at 8:00 comes at 8:00 and not at 8:00:47
                await asyncio.wait_for(stop.wait(), timeout=heartbeat_s - time.time() % heartbeat_s + 0.02)

    control = lp.s.db_path.parent / "control"

    async def watch_control(stop: asyncio.Event) -> None:
        while not stop.is_set():
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(stop.wait(), timeout=control_poll_s)
            if control_request(control) and request_exit:
                request_exit()
                return

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI):
        stop = asyncio.Event()
        lp.routines.ensure_builtins()
        lp.jobs.recover()
        lp.connections.sync_local()
        calls.left_open()
        task = asyncio.create_task(heartbeat(stop)) if heartbeat_s else None
        jobs_task = (asyncio.create_task(lp.jobs.keep_working(deliver, stop, jobs_poll_s))
                     if heartbeat_s and jobs_poll_s else None)
        watcher = asyncio.create_task(watch_control(stop)) if request_exit else None
        if heartbeat_s and voice_missing(lp.s) is None:
            app.state.warming = asyncio.create_task(asyncio.to_thread(load_voice))
        if extra_startup:
            await extra_startup()
        try:
            yield
        finally:
            stop.set()
            if task:
                await task
            if jobs_task:
                jobs_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await jobs_task
            if watcher:
                await watcher
            for t in list(live_calls):
                t.cancel()
            if live_calls:                       # what was said still has to get into the log
                await asyncio.wait(live_calls, timeout=5)
            if extra_shutdown:
                await extra_shutdown()
            await asyncio.to_thread(lp.close)

    # FastAPI's own /docs would run another company's script on the address where your token is kept.
    app = FastAPI(title="LifePilot", version=__version__, lifespan=lifespan, docs_url=None, redoc_url=None)
    app.state.lp, app.state.scheduler, app.state.calls = lp, scheduler, calls
    app.state.pusher_ready = False

    def auth(request: Request) -> None:
        header = request.headers.get("authorization", "")
        given = header[7:] if header.lower().startswith("bearer ") else ""
        if not token or not hmac.compare_digest(given.encode(), token.encode()):
            raise HTTPException(status_code=401, detail="missing or wrong token")

    def iso(dt: datetime | None) -> str | None:
        return dt.isoformat(timespec="seconds") if dt else None

    @app.get("/health")
    async def health() -> dict:
        return {"ok": True, "version": __version__, "shadow_mode": lp.s.shadow_mode}

    @app.post("/v1/pair")
    async def pair(request: Request) -> dict:
        """The token, for a device that's plainly yours (pair.py). Everyone else has to have it already."""
        client = request.client.host if request.client else None
        if not token or not await asyncio.to_thread(lets_in, lp.s, client, dict(request.headers)):
            raise HTTPException(status_code=403, detail="this device needs the token")
        return {"token": token}

    @app.post("/v1/capture", dependencies=[Depends(auth)])
    async def capture(body: CaptureIn) -> dict:
        res = lp.capture(body.text, source=body.source)
        nb = res.next_best
        return {"items": [{"kind": c.item.kind, "id": c.id, "new": c.is_new, "text": describe(c)}
                          for c in res.captured],
                "router": res.backend,
                "next_best": {"task_id": nb.task_id, "title": nb.title, "reason": nb.reason} if nb else None}

    @app.get("/v1/commands", dependencies=[Depends(auth)])
    async def commands() -> list[dict]:
        """Tool definitions, ready to hand to a language model."""
        return lp.commands.schemas()

    @app.post("/v1/commands/{name}", dependencies=[Depends(auth)])
    async def run_command(name: str, body: CommandIn) -> dict:
        spec = lp.commands.specs.get(name)
        if spec is None or spec.hidden:
            raise HTTPException(status_code=404, detail=f"unknown command {name!r}")
        run = functools.partial(lp.commands.run, name, body.args, actor=body.actor, source=body.source,
                                utterance=body.utterance)
        try:
            res = await asyncio.to_thread(run) if spec.waits else run()
        except CommandError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return res.as_dict()

    @app.get("/v1/now", dependencies=[Depends(auth)])
    async def now() -> dict:
        running = lp.focus.active()
        t = lp.now()
        return {
            "running": {"task_id": running["id"], "title": running["title"],
                        "elapsed_min": lp.focus.session_minutes(running, t),
                        "timebox_min": running["timebox_min"]} if running else None,
            "next_best": lp.commands.run("what_now").data or None,
            "shadow_mode": lp.s.shadow_mode,
            "interruptions_today": lp.chief.interruptions_today(t),
            "interruption_budget": lp.s.interruption_budget,
            "quiet_hours": lp.s.in_quiet_hours(t.time()),
        }

    @app.get("/v1/tasks", dependencies=[Depends(auth)])
    async def tasks() -> list[dict]:
        rows = {r["id"]: r for r in lp.focus.open_tasks()}
        return [{"task_id": s.task_id, "title": s.title, "reason": s.reason,
                 "due": rows[s.task_id]["due"], "priority": rows[s.task_id]["priority"],
                 "breadcrumb": rows[s.task_id]["breadcrumb"]} for s in lp.focus.ranked(lp.now())]

    @app.get("/v1/plan", dependencies=[Depends(auth)])
    async def plan() -> dict:
        return lp.commands.run("plan_today").data

    @app.get("/v1/money", dependencies=[Depends(auth)])
    async def money(period: str = "today") -> dict:
        if period not in ("today", "week", "month"):
            raise HTTPException(status_code=422, detail="period is today, week or month")
        res = lp.commands.run("money_summary", {"period": period})
        return {**res.data, "message": res.message,
                "needs_label": [{"txn_id": t["id"], "amount_paise": t["amount_paise"], "merchant": t["merchant"],
                                 "note": t["note"], "ts": t["ts"]} for t in lp.money.needs_label()]}

    @app.get("/v1/finance", dependencies=[Depends(auth)])
    async def finance(month: str | None = None) -> dict:
        """One month for the money page: totals, days, budgets, insights, and what needs an answer."""
        try:
            return lp.finance.overview(lp.now(), month)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.get("/v1/finance/payments", dependencies=[Depends(auth)])
    async def finance_payments(month: str | None = None, category: str | None = None, limit: int = 100,
                               offset: int = 0) -> list[dict]:
        from .finance import month_bounds
        try:
            start, end = month_bounds(lp.now(), month)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return lp.finance.payments(start, end, category=category, limit=min(max(limit, 1), 500), offset=max(offset, 0))

    @app.post("/v1/finance/import", dependencies=[Depends(auth)])
    async def finance_import(body: StatementIn) -> dict:
        """Import a statement in CSV. With dry_run, nothing is saved and you see what would happen."""
        try:
            return lp.finance.import_statement(body.text, name=body.name, account=body.account, dry_run=body.dry_run)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.delete("/v1/finance/import/{import_id}", dependencies=[Depends(auth)])
    async def finance_undo_import(import_id: int) -> dict:
        try:
            return {"removed": lp.finance.undo_import(import_id)}
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post("/v1/finance/sms", dependencies=[Depends(auth)])
    async def finance_sms(body: SmsBatchIn) -> dict:
        """Bank messages from your phone. Only payments are kept; the messages themselves never are."""
        now = lp.now()
        results = []
        for m in body.messages:
            at = m.received or now
            at = at.replace(tzinfo=lp.s.timezone) if at.tzinfo is None else at.astimezone(lp.s.timezone)
            results.append(lp.finance.add_sms(m.text, at, now=now))
        return {"results": results}

    @app.get("/v1/debrief", dependencies=[Depends(auth)])
    async def debrief() -> dict:
        return {"text": lp.debrief()}

    @app.get("/v1/reach", dependencies=[Depends(auth)])
    async def reach_phone(request: Request, device: str = Query(min_length=4, max_length=100), after: int | None = None,
                          stamp: str = Query("", max_length=20), wait: float = 0, ringing: str = Query("", max_length=40),
                          due: bool = False) -> dict:
        """What the phone should show, ring for or set an alarm for (reach.py). Stays open until there's something."""
        return await reach.wait(device, after, stamp, wait_s=min(max(wait, 0), LONGEST_S), ringing=ringing, due=due,
                                gone=request.is_disconnected)

    @app.get("/v1/notices", dependencies=[Depends(auth)])
    async def notices(after: int = 0, limit: int = 50) -> list[dict]:
        """What LifePilot sent you, for a phone that was offline to catch up."""
        return scheduler.notices(after=after, limit=min(max(limit, 1), 200))

    @app.get("/v1/metrics", dependencies=[Depends(auth)])
    async def metrics(days: int = 7) -> dict:
        m = baseline(lp, days=min(max(days, 1), 365))
        m["calls"] = calls.stats(m["from"])
        return m

    # ----------------------------------------------------------- devices and calls
    @app.post("/v1/devices", dependencies=[Depends(auth)])
    async def register_device(body: DeviceIn) -> dict:
        calls.register_device(body.device, body.platform, name=body.name, push_token=body.push_token)
        return {"ok": True, "can_ring": bool(body.push_token) and app.state.pusher_ready}

    @app.get("/v1/devices", dependencies=[Depends(auth)])
    async def devices() -> list[dict]:
        return [{"device": d["id"], "name": d["name"], "platform": d["platform"],
                 "push": bool(d["push_token"]), "registered": d["registered"]} for d in calls.devices()]

    @app.get("/v1/calls", dependencies=[Depends(auth)])
    async def list_calls(limit: int = 20) -> list[dict]:
        calls.expire()
        rows = lp.ledger.query("SELECT * FROM calls ORDER BY offered DESC LIMIT ?", min(max(limit, 1), 200))
        return [dict(r) for r in rows]

    @app.get("/v1/calls/pending", dependencies=[Depends(auth)])
    async def pending_calls() -> list[dict]:
        """Rings still waiting: for a phone that missed the push, and for browser tabs, which ring from this."""
        calls.web_poll()
        return calls.pending()

    @app.post("/v1/calls", dependencies=[Depends(auth)])
    async def start_call(body: StartIn | None = None) -> dict:
        """You start a call (the app's talk button, or a backup alarm you answered): returns a call id."""
        body = body or StartIn()
        offer = calls.offer(body.reason or YOU_STARTED, text=body.about or "", direction="incoming")
        return {"call_id": offer.call_id}

    @app.get("/v1/followups", dependencies=[Depends(auth)])
    async def followups(status: str = "pending", limit: int = 50) -> list[dict]:
        """Agreed check-ins, so the phone can keep backup alarms for them."""
        if status not in ("pending", "done", "cancelled"):
            raise HTTPException(status_code=422, detail="status is pending, done or cancelled")
        rows = lp.ledger.query("SELECT id, about, task, due, status FROM followups WHERE status=? "
                               "ORDER BY due LIMIT ?", status, min(max(limit, 1), 200))
        return [dict(r) for r in rows]

    @app.get("/v1/followups/{followup_id}", dependencies=[Depends(auth)])
    async def followup(followup_id: int) -> dict:
        r = lp.ledger.one("SELECT id, about, task, due, status FROM followups WHERE id=?", followup_id)
        if r is None:
            raise HTTPException(status_code=404, detail="no such follow-up")
        return dict(r)

    def call_or_404(call_id: str):
        c = calls.get(call_id)
        if c is None:
            raise HTTPException(status_code=404, detail="no such call")
        return c

    @app.post("/v1/calls/{call_id}/decline", dependencies=[Depends(auth)])
    async def decline_call(call_id: str) -> dict:
        call_or_404(call_id)
        try:
            calls.declined(call_id)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return {"ok": True}

    @app.post("/v1/calls/{call_id}/rate", dependencies=[Depends(auth)])
    async def rate_call(call_id: str, body: RateIn) -> dict:
        call_or_404(call_id)
        calls.rate(call_id, body.worth_it)
        return {"ok": True}

    def webrtc_handler():
        if "handler" not in webrtc:
            try:
                from pipecat.transports.smallwebrtc.connection import IceServer
                from pipecat.transports.smallwebrtc.request_handler import SmallWebRTCRequestHandler
            except ImportError as exc:
                raise HTTPException(status_code=501, detail="voice calls need: pip install lifepilot[voice-agent]") from exc
            webrtc["handler"] = SmallWebRTCRequestHandler(
                ice_servers=[IceServer(urls=u) for u in lp.s.ice_servers])
        return webrtc["handler"]

    async def join(call_id: str, body: OfferIn) -> dict:
        """Take the device's WebRTC offer, and have the voice join on that line."""
        handler = webrtc_handler()
        from pipecat.transports.smallwebrtc.request_handler import SmallWebRTCRequest

        from .voice.concierge import run_call

        async def on_connection(connection) -> None:
            t = asyncio.create_task(run_call(connection, lp, calls, call_id, can=body.can))
            live_calls.add(t)
            t.add_done_callback(live_calls.discard)

        return await handler.handle_web_request(
            SmallWebRTCRequest(sdp=body.sdp, type=body.type, pc_id=body.pc_id, restart_pc=body.restart_pc),
            on_connection)

    @app.get("/v1/home", dependencies=[Depends(auth)])
    async def home_screen() -> dict:
        """What the talk page shows before you say anything, and whether voice is set up."""
        return {**home(lp, lp.now()), "voice": voice_missing(lp.s) is None, "voice_needs": voice_missing(lp.s),
                "ice": lp.s.ice_servers}

    @app.post("/v1/talk", dependencies=[Depends(auth)])
    async def talk(body: TalkIn) -> dict:
        """You start talking: one request, so the line is open as soon as possible."""
        if trouble := voice_missing(lp.s):
            raise HTTPException(status_code=501, detail=trouble)
        if body.again and calls.went_on(body.again, body.device):
            raise HTTPException(status_code=409, detail="The talk went on somewhere else.")
        await calls.talks.make_way()
        offer = calls.offer(body.reason or YOU_STARTED, direction="incoming", device=body.device, again=body.again)
        calls.answered(offer.call_id)
        try:
            return {"call_id": offer.call_id, **await join(offer.call_id, body)}
        except Exception:
            calls.ended(offer.call_id)
            raise

    @app.post("/v1/calls/{call_id}/webrtc", dependencies=[Depends(auth)])
    async def call_offer(call_id: str, body: OfferIn) -> dict:
        """Answer a call: the app sends its WebRTC offer, and LifePilot starts talking."""
        c = call_or_404(call_id)
        if c["status"] in ("ended", "declined"):
            raise HTTPException(status_code=409, detail=f"call is {c['status']}")
        if trouble := voice_missing(lp.s):
            raise HTTPException(status_code=501, detail=trouble)
        return await join(call_id, body)

    @app.patch("/v1/calls/{call_id}/webrtc", dependencies=[Depends(auth)])
    async def call_ice(call_id: str, body: IcePatchIn) -> dict:
        call_or_404(call_id)
        from pipecat.transports.smallwebrtc.request_handler import IceCandidate, SmallWebRTCPatchRequest
        await webrtc_handler().handle_patch_request(SmallWebRTCPatchRequest(
            pc_id=body.pc_id, candidates=[IceCandidate(c.candidate, c.sdp_mid, c.sdp_mline_index)
                                          for c in body.candidates]))
        return {"ok": True}

    @app.get("/v1/rules", dependencies=[Depends(auth)])
    async def rules() -> list[dict]:
        """Every command, and whether it happens, asks first or never happens, for you and for the assistant."""
        return lp.commands.policy.table()

    @app.put("/v1/rules", dependencies=[Depends(auth)])
    async def set_rule(body: RuleIn) -> dict:
        try:
            lp.commands.policy.set_rule(body.command, body.who, body.decision, said=body.said)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {"ok": True}

    @app.delete("/v1/rules", dependencies=[Depends(auth)])
    async def clear_rule(body: RuleOut) -> dict:
        lp.commands.policy.clear_rule(body.command, body.who)
        return {"ok": True}

    @app.get("/v1/approvals", dependencies=[Depends(auth)])
    async def approvals() -> list[dict]:
        """Things the assistant wants to do and is waiting for your answer on."""
        return lp.commands.policy.pending()

    @app.post("/v1/approvals/{approval_id}", dependencies=[Depends(auth)])
    async def answer_approval(approval_id: int, body: AnswerIn) -> dict:
        try:
            res = await asyncio.to_thread(lp.commands.policy.resolve, approval_id, body.answer)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except CommandError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        words = {"allow_once": "Yes, this once.", "always": "Yes, and from now on.", "deny": "No."}[body.answer]
        mine = lp.conversation.post("you", words, source="web", meta={"approval": approval_id})
        if res is not None:
            lp.conversation.post("assistant", res.message, source="web", meta={"approval": approval_id}, cause=mine)
        return res.as_dict()

    # ------------------------------------------------------------ the conversation
    @app.post("/v1/chat", dependencies=[Depends(auth)])
    async def chat(body: ChatIn) -> dict:
        """Say something to LifePilot. Returns the new thread entries: yours, then the answer. A phone that says what
        it `can` do picks up steps at /v1/phone/do while it waits."""
        if not (body.text.strip() or body.shared.strip()):
            raise HTTPException(status_code=422, detail="say something")
        phone = None
        if body.device and body.can:
            loop, steps = asyncio.get_running_loop(), steps_of(body.device)
            phone = Phone(body.can, lambda step: loop.call_soon_threadsafe(steps.put_nowait, step))
            writing_from[body.device] = phone
        try:
            return await lp.conversation.reply(body.text.strip(), shared=body.shared.strip(), channel=body.channel,
                                               door=body.door, phone=phone)
        finally:
            if phone is not None and writing_from.get(body.device or "") is phone:
                del writing_from[body.device or ""]

    def steps_of(device: str) -> asyncio.Queue:
        if device not in steps_for:
            while len(steps_for) >= 20:                      # a phone's id changes only when it's reinstalled
                del steps_for[next(iter(steps_for))]
            steps_for[device] = asyncio.Queue()
        return steps_for[device]

    @app.get("/v1/phone/do", dependencies=[Depends(auth)])
    async def phone_do(request: Request, device: str = Query(min_length=8, max_length=100),
                       wait: float = 20) -> list[dict]:
        """The next step for the phone you're writing from. Waits a while for one to come up."""
        loop = asyncio.get_running_loop()
        until = loop.time() + min(max(wait, 0), 30)
        while True:
            try:
                return [await asyncio.wait_for(steps_of(device).get(), max(min(until - loop.time(), 1), 0))]
            except asyncio.TimeoutError:              # looking again now and then, so a page that's gone takes no step
                if loop.time() >= until or await request.is_disconnected():
                    return []

    @app.post("/v1/phone/did", dependencies=[Depends(auth)])
    async def phone_did(body: DidIn) -> dict:
        """How that step went."""
        phone = writing_from.get(body.device)
        return {"ok": phone is not None and phone.did(body.id, ok=body.ok, message=body.message, data=body.data)}

    @app.get("/v1/chat", dependencies=[Depends(auth)])
    async def chat_info() -> dict:
        """Which model answers, if any."""
        from .chatmodels import provider_for
        m = lp.conversation.model
        return {"provider": m.provider if m else None, "model": m.model if m else None,
                "configured": provider_for(lp.s)}

    @app.get("/v1/thread", dependencies=[Depends(auth)])
    async def thread(channel: str = "main", before: int | None = None, after: int | None = None,
                     limit: int = 50) -> list[dict]:
        """The conversation, oldest first: chat, notices, approvals and call summaries."""
        return lp.conversation.thread(channel=channel, before=before, after=after, limit=min(max(limit, 1), 200))

    @app.get("/v1/search", dependencies=[Depends(auth)])
    async def search(q: str, limit: int = 20) -> list[dict]:
        return lp.ledger.search(q, limit=min(max(limit, 1), 100))

    # ------------------------------------------------------------ memory
    @app.get("/v1/memories", dependencies=[Depends(auth)])
    async def memories(kind: str | None = None) -> list[dict]:
        return [dict(r) for r in lp.memory.all(kind)]

    @app.post("/v1/memories", dependencies=[Depends(auth)])
    async def add_memory(body: MemoryIn) -> dict:
        from .memory import MemoryError_
        try:
            mid, new = lp.memory.save(body.text, body.kind, source="web")
        except MemoryError_ as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {"id": mid, "new": new}

    @app.put("/v1/memories/{memory_id}", dependencies=[Depends(auth)])
    async def edit_memory(memory_id: int, body: MemoryIn) -> dict:
        from .memory import MemoryError_
        try:
            lp.memory.change(memory_id, body.text, kind=body.kind)
        except MemoryError_ as exc:
            raise HTTPException(status_code=404 if "no memory" in str(exc) else 422, detail=str(exc)) from exc
        return {"ok": True}

    @app.delete("/v1/memories/{memory_id}", dependencies=[Depends(auth)])
    async def forget_memory(memory_id: int) -> dict:
        from .memory import MemoryError_
        try:
            lp.memory.forget(memory_id)
        except MemoryError_ as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return {"ok": True}

    # ------------------------------------------------------------ jobs and outputs
    @app.get("/v1/jobs", dependencies=[Depends(auth)])
    async def jobs(limit: int = 20) -> list[dict]:
        return [dict(r) for r in lp.jobs.recent(min(max(limit, 1), 100))]

    @app.get("/v1/outputs", dependencies=[Depends(auth)])
    async def outputs(limit: int = 50) -> list[dict]:
        return [dict(r) for r in lp.ledger.query(
            "SELECT id, title, job, created, length(body) AS chars FROM outputs ORDER BY id DESC LIMIT ?",
            min(max(limit, 1), 200))]

    @app.get("/v1/outputs/{output_id}", dependencies=[Depends(auth)])
    async def output(output_id: int) -> dict:
        r = lp.ledger.one("SELECT * FROM outputs WHERE id=?", output_id)
        if r is None:
            raise HTTPException(status_code=404, detail="no such output")
        return dict(r)

    @app.get("/v1/routines", dependencies=[Depends(auth)])
    async def routines() -> list[dict]:
        """What runs on a schedule. Create, change and delete them with the *_routine commands."""
        from .routines import Schedule
        return [dict(r) | {"schedule": Schedule.from_row(r).describe()} for r in lp.routines.all()]

    # ------------------------------------------------------------ apps and other agents
    def conn_error(exc: Exception, status: int = 422) -> HTTPException:
        text = str(exc)
        return HTTPException(status_code=status, detail=text[:1].upper() + text[1:])

    def app_or_404(conn_id: str) -> dict:
        conn = lp.connections.get(conn_id)
        if conn is None or conn["kind"] != "app":
            raise HTTPException(status_code=404, detail="That isn't connected")
        return conn

    @app.get("/v1/connections", dependencies=[Depends(auth)])
    async def connections() -> dict:
        """What's connected, and what could be."""
        from .connections.catalogue import AGENTS, APPS

        def look() -> dict:
            apps, others = lp.connections.apps(), lp.connections.agents()
            known = {a.id: a for a in (*APPS, *AGENTS)}
            have = {a["id"] for a in apps}

            def public(c: dict) -> dict:
                k = known.get(c["id"])
                extra = {"say": k.say[0], "note": k.note} if k else {}
                if isinstance(k, type(APPS[0])):
                    extra |= {"key_help": k.key_help, "key_url": k.key_url}
                elif k:
                    extra["install"] = k.install
                return {key: c[key] for key in ("id", "kind", "name", "about", "url", "sign_in", "mode", "enabled",
                                                "source", "state", "detail")} | extra
            google = lp.google
            return {"google": {"state": "ready" if google.connected else "sign_in" if google.has_client else "setup"},
                    "apps": [public(a) for a in apps], "agents": [public(a) for a in others],
                    "more": [{"id": a.id, "name": a.name, "about": a.about, "say": a.say[0], "sign_in": a.sign_in,
                              "note": a.note} for a in APPS if a.id not in have]}
        return await asyncio.to_thread(look)

    @app.post("/v1/connections", dependencies=[Depends(auth)])
    async def connect(body: ConnectionIn) -> dict:
        def go() -> dict:
            conn = lp.connections.add(known=body.known, kind=body.kind, name=body.name, url=body.url, about=body.about,
                                      sign_in="none" if body.kind == "agent" else body.sign_in, header=body.header,
                                      source=body.source)
            if body.key:
                lp.connections.set_key(conn["id"], body.key)
            return lp.connections.check(conn["id"], new=not body.known)
        try:
            return await asyncio.to_thread(go)
        except AppError as exc:
            raise conn_error(exc) from exc

    @app.get("/v1/connections/search", dependencies=[Depends(auth)])
    async def search_connections(q: str) -> list[dict]:
        """Search the public MCP registry for an app."""
        from .connections.registry import RegistryError, search
        if not q.strip():
            return []
        try:
            return await asyncio.to_thread(search, q.strip()[:80])
        except RegistryError as exc:
            raise conn_error(exc, 502) from exc

    @app.post("/v1/connections/{conn_id}/check", dependencies=[Depends(auth)])
    async def check_connection(conn_id: str) -> dict:
        """Connect now, and list what the app offers with how careful LifePilot is with each."""
        try:
            return await asyncio.to_thread(lp.connections.check, conn_id)
        except AppError as exc:
            raise conn_error(exc, 404) from exc

    @app.patch("/v1/connections/{conn_id}", dependencies=[Depends(auth)])
    async def change_connection(conn_id: str, body: ConnectionChange) -> dict:
        try:
            conn = lp.connections.change(conn_id, **body.model_dump(exclude_none=True))
        except AppError as exc:
            raise conn_error(exc, 404) from exc
        return {"ok": True, "mode": conn["mode"], "enabled": conn["enabled"]}

    @app.put("/v1/connections/{conn_id}/key", dependencies=[Depends(auth)])
    async def connection_key(conn_id: str, body: KeyIn) -> dict:
        """Save an app's key. It stays on this computer, and no request ever returns it."""
        if lp.connections.get(conn_id) is None:
            raise HTTPException(status_code=404, detail="That isn't connected")

        def go() -> dict:
            lp.connections.set_key(conn_id, body.key)
            return lp.connections.check(conn_id)
        return await asyncio.to_thread(go)

    @app.get("/v1/connections/{conn_id}/client", dependencies=[Depends(auth)])
    async def how_to_register(conn_id: str, request: Request) -> dict:
        """How to register LifePilot with an app that only lets in what's registered there."""
        conn = app_or_404(conn_id)
        try:
            return await asyncio.to_thread(lp.connections.register, conn, base=str(request.base_url))
        except AppError as exc:
            raise conn_error(exc, 502) from exc

    @app.put("/v1/connections/{conn_id}/client", dependencies=[Depends(auth)])
    async def registered(conn_id: str, body: ClientIn) -> dict:
        """Save what the app gave you, and go on to its sign-in. It stays on this computer, and no request ever returns it."""
        conn = app_or_404(conn_id)
        try:
            await asyncio.to_thread(lp.connections.set_client, conn, body.client_id.strip(), body.client_secret.strip())
        except AppError as exc:
            raise conn_error(exc, 502) from exc
        return {"path": f"/connect/{lp.connections.ticket(conn_id)}"}

    @app.delete("/v1/connections/{conn_id}", dependencies=[Depends(auth)])
    async def disconnect(conn_id: str) -> dict:
        try:
            await asyncio.to_thread(lp.connections.remove, conn_id)
        except AppError as exc:
            raise conn_error(exc, 404) from exc
        return {"ok": True}

    @app.post("/v1/connections/{conn_id}/signin", dependencies=[Depends(auth)])
    async def sign_in_link(conn_id: str) -> dict:
        """A link to sign in to an app. It works for ten minutes, in any browser that can reach this server."""
        app_or_404(conn_id)
        return {"path": f"/connect/{lp.connections.ticket(conn_id)}"}

    @app.get("/connect/{ticket}", response_class=HTMLResponse, include_in_schema=False)
    async def connect_page(ticket: str, request: Request) -> HTMLResponse:
        """Where a sign-in link leads: says what is about to happen, and links to the app's own sign-in page."""
        conn_id = lp.connections.ticket_for(ticket)
        conn = lp.connections.get(conn_id) if conn_id and conn_id != "google" else None
        if conn_id != "google" and conn is None:
            return pages.message("This link has run out", "Sign-in links work for ten minutes. Ask LifePilot for a new "
                                 "one, or open Apps.", status=410, back="/apps")
        name = conn["name"] if conn else "Google"
        session = request.cookies.get(SIGN_IN_COOKIE) or secrets.token_urlsafe(24)
        base = str(request.base_url)
        try:
            url = await asyncio.to_thread(functools.partial(lp.connections.begin_sign_in, conn) if conn else
                                          lp.google.begin_sign_in, session=session, base=base)
        except (AppError, GoogleError) as exc:
            return pages.message(f"{name} can't be connected yet", f"{str(exc)[:1].upper()}{str(exc)[1:]}.",
                                 status=502, back=f"/apps#{conn_id}")
        page = pages.sign_in(name, url)
        page.set_cookie(SIGN_IN_COOKIE, session, max_age=1800, httponly=True, samesite="lax",
                        secure=base.startswith("https://"))
        return page

    @app.post("/v1/google/signin", dependencies=[Depends(auth)])
    async def google_sign_in(body: GoogleIn) -> dict:
        """A link to sign in to Google Calendar and Gmail, saving your Google project's client first if it's given."""
        try:
            if body.client_id or body.client_secret:
                lp.google.set_client(body.client_id, body.client_secret)
            if not lp.google.has_client:
                raise GoogleError("Google needs your client ID and secret first")
        except GoogleError as exc:
            raise conn_error(exc) from exc
        return {"path": f"/connect/{lp.connections.ticket('google')}"}

    @app.delete("/v1/google", dependencies=[Depends(auth)])
    async def google_sign_out() -> dict:
        lp.google.disconnect()
        return {"ok": True}

    @app.get("/oauth/{issuer}/callback", response_class=HTMLResponse, include_in_schema=False)
    async def sign_in_done(issuer: str, request: Request) -> HTMLResponse:
        """The app sends the browser back here after you sign in."""
        session = request.cookies.get(SIGN_IN_COOKIE, "")
        if not session:
            return pages.message("Something's missing", "This was started in a different browser. Start again from the "
                                 "Apps page, in the browser you want to sign in with.", status=400, back="/apps")
        if issuer == "google":
            try:
                who = await asyncio.to_thread(lp.google.finish_sign_in, str(request.url), session=session)
            except GoogleError as exc:
                return pages.message("That didn't work", f"{exc}.", status=400, back="/apps")
            lp.conversation.post("assistant", "Google Calendar and Gmail are connected. Try: “What's on tomorrow?”",
                                 source="apps")
            return pages.message("Google is connected", f"Signed in as {who}. You can close this page and go back to "
                                 "LifePilot. Try: “What's on tomorrow?”")
        try:
            conn = await asyncio.to_thread(lp.connections.finish_sign_in, str(request.url), session=session)
        except AppError as exc:
            return pages.message("That didn't work", f"{str(exc)[:1].upper()}{str(exc)[1:]}.", status=400, back="/apps")
        state = await asyncio.to_thread(lp.connections.check, conn["id"])
        if state["state"] != "ready":
            return pages.message(f"{conn['name']} is signed in, but not working yet", f"{state['detail']}.",
                                 status=502, back="/apps")
        from .connections.catalogue import app as known_app
        known = known_app(conn["id"])
        tip = f" Try: “{known.say[0]}”" if known else ""
        lp.conversation.post("assistant", f"{conn['name']} is connected.{tip}", source="apps")
        return pages.message(f"{conn['name']} is connected", f"You can close this page and go back to LifePilot.{tip}")

    # ------------------------------------------------------------ pages
    def page(name: str):
        async def serve() -> HTMLResponse:
            text = resources.files("lifepilot.static").joinpath(name).read_text(encoding="utf-8")
            return HTMLResponse(text, headers=pages.PAGE_HEADERS)
        return serve

    # /call is where a ring leads; the talk page answers it.
    for path, name in (("/talk", "talk.html"), ("/call", "talk.html"), ("/chat", "chat.html"), ("/apps", "apps.html"),
                       ("/money", "money.html")):
        app.get(path, response_class=HTMLResponse, include_in_schema=False)(page(name))

    @app.get("/", include_in_schema=False)
    async def front() -> RedirectResponse:
        return RedirectResponse("/talk")

    @app.get("/static/{name}", include_in_schema=False)
    async def asset(name: str) -> Response:
        """The few files the pages share. Only the ones named here, whatever is asked for."""
        kind = pages.ASSETS.get(name)
        if kind is None:
            raise HTTPException(status_code=404, detail="no such file")
        return Response(resources.files("lifepilot.static").joinpath(name).read_bytes(), media_type=kind,
                        headers={"Cache-Control": "public, max-age=3600", "X-Content-Type-Options": "nosniff"})

    @app.get("/v1/uptime", dependencies=[Depends(auth)])
    async def uptime_report(days: int = 7) -> dict:
        """How much of the last days the server was up, and when it wasn't (the v0.5 laptop gate)."""
        r = uptime_mod.report(uptime, lp.now(), min(max(days, 1), 90))
        return {"coverage": round(r.coverage, 4), "on_ac": None if r.on_ac is None else round(r.on_ac, 4),
                "gaps": [{"from": a.isoformat(), "to": b.isoformat()} for a, b in r.gaps], "text": r.text()}

    @app.get("/v1/events", dependencies=[Depends(auth)])
    async def events(after: int = 0, limit: int = 100) -> list[dict]:
        rows = lp.ledger.query("SELECT * FROM events WHERE id>? ORDER BY id LIMIT ?", after, min(max(limit, 1), 500))
        return [{"id": r["id"], "ts": r["ts"], "type": r["type"], "actor": r["actor"],
                 "payload": json.loads(r["payload"]), "cause": r["cause"]} for r in rows]

    @app.get("/v1/why/{event_id}", dependencies=[Depends(auth)])
    async def why(event_id: int) -> list[dict]:
        """Follow an event's causes back to the words that started it."""
        chain, ev = [], lp.ledger.event(event_id)
        if ev is None:
            raise HTTPException(status_code=404, detail="no such event")
        while ev is not None and len(chain) < 20:
            chain.append({"id": ev.id, "ts": ev.ts, "type": ev.type, "actor": ev.actor, "payload": ev.payload})
            ev = lp.ledger.event(ev.cause) if ev.cause else None
        return chain

    return app


def control_request(path) -> str | None:
    """Reads and clears a pending `restart` or `stop` request. A stop leaves a `stopped` marker
    next to it, so the Windows runner knows not to start the server again."""
    try:
        word = path.read_text(encoding="utf-8").strip().lower()
    except (FileNotFoundError, OSError):
        return None
    with contextlib.suppress(OSError):
        path.unlink()
    if word not in ("restart", "stop"):
        log.warning("ignoring unknown request %r in %s", word, path)
        return None
    if word == "stop":
        (path.parent / "stopped").write_text("stopped by request\n", encoding="utf-8")
    log.info("%s requested through %s", word, path)
    return word


def run(settings: Settings) -> None:
    import uvicorn

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    if not settings.api_token:
        raise SystemExit("Set LIFEPILOT_API_TOKEN in .env first (any long random string). "
                         "Try: python -c \"import secrets; print(secrets.token_urlsafe(32))\"")
    lp = LifePilot(settings)
    private.only_yours(Path(".env"))
    if settings.db_path.parent.name == "data":       # LifePilot's own folder. Anywhere else, who gets in is up to you
        private.only_yours(settings.db_path.parent)
    calls = CallManager(lp)
    pusher = None
    if settings.fcm_service_account:
        try:
            pusher = FcmPusher(settings.fcm_service_account, settings.fcm_project_id or None)
            log.info("Phone ringing is on (Firebase project %s).", pusher.project)
        except Exception as exc:  # noqa: BLE001
            log.warning("Phone ringing is off: couldn't load the Firebase key (%s).", exc)
    notifiers: list[Notifier] = [LogNotifier(), CallNotifier(calls, pusher)]
    startup = shutdown = None
    if settings.telegram_token and settings.telegram_user_id:
        from .bot import TelegramNotifier, build_app
        tg = build_app(settings, lp=lp, jobs=False)
        notifiers.append(TelegramNotifier(tg, settings.telegram_user_id))

        async def startup():
            await tg.initialize()
            await tg.start()
            await tg.updater.start_polling()
            log.info("Telegram door is open.")

        async def shutdown():
            await tg.updater.stop()
            await tg.stop()
            await tg.shutdown()
    server: uvicorn.Server | None = None

    def request_exit() -> None:
        if server is not None:
            server.should_exit = True

    stale = settings.db_path.parent / "control"
    with contextlib.suppress(OSError):
        stale.unlink()          # a request left over from before this start is not for us
    app = build_api(lp, token=settings.api_token, notifier=FanOut(*notifiers), calls=calls,
                    extra_startup=startup, extra_shutdown=shutdown, request_exit=request_exit)
    app.state.pusher_ready = pusher is not None
    log.info("LifePilot %s serving on %s:%s. Shadow mode: %s.", __version__, settings.host, settings.port,
             settings.shadow_mode)
    # phones keep a question open for minutes (reach.py), which mustn't hold up a restart
    server = uvicorn.Server(uvicorn.Config(app, host=settings.host, port=settings.port, log_level="info",
                                           timeout_graceful_shutdown=3))
    server.run()
