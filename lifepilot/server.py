"""The LifePilot server: one always-on process that the phone, Telegram and the PC talk to.

    python -m lifepilot serve

It runs three things in one event loop, sharing one `LifePilot` and one ledger:

* an HTTP API (FastAPI) under /v1, protected by a bearer token (`LIFEPILOT_API_TOKEN`);
* the scheduler heartbeat, once a minute (tether, chief, follow-ups, debrief);
* the Telegram bot, if `TELEGRAM_BOT_TOKEN` is set, as one more door.

Everything runs on the event loop thread on purpose: SQLite and the agents are fast and
single-user, and one thread means no locking between the API, the bot and the heartbeat.
"""
from __future__ import annotations

import asyncio
import contextlib
import hmac
import json
import logging
from datetime import datetime
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Request
from pydantic import BaseModel, Field

from . import __version__
from .commands import CommandError
from .config import Settings
from .core import LifePilot, describe
from .metrics import baseline
from .scheduler import FanOut, LogNotifier, Notifier, Scheduler

log = logging.getLogger(__name__)


class CaptureIn(BaseModel):
    text: str = Field(min_length=1, max_length=4000)
    source: str = "api"


class CommandIn(BaseModel):
    args: dict[str, Any] = Field(default_factory=dict)
    utterance: str | None = Field(default=None, max_length=4000)  # the words that led to it
    source: str = "api"                                            # which door: app, call, desktop…
    actor: str = "user"                                            # user | concierge | …


def build_api(lp: LifePilot, *, token: str, scheduler: Scheduler | None = None,
              notifier: Notifier | None = None, heartbeat_s: float | None = 60.0,
              extra_startup=None, extra_shutdown=None) -> FastAPI:
    """Build the app. `heartbeat_s=None` turns the background heartbeat off (tests)."""
    scheduler = scheduler or Scheduler(lp)
    notifier = notifier or LogNotifier()

    async def heartbeat(stop: asyncio.Event) -> None:
        while not stop.is_set():
            try:
                for notice in scheduler.due():
                    await notifier.deliver(notice)
            except Exception:  # noqa: BLE001 - keep beating whatever happens
                log.exception("heartbeat failed")
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(stop.wait(), timeout=heartbeat_s)

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI):
        stop = asyncio.Event()
        task = asyncio.create_task(heartbeat(stop)) if heartbeat_s else None
        if extra_startup:
            await extra_startup()
        try:
            yield
        finally:
            stop.set()
            if task:
                await task
            if extra_shutdown:
                await extra_shutdown()

    app = FastAPI(title="LifePilot", version=__version__, lifespan=lifespan)
    app.state.lp, app.state.scheduler = lp, scheduler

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
        if name not in lp.commands.specs:
            raise HTTPException(status_code=404, detail=f"unknown command {name!r}")
        try:
            res = lp.commands.run(name, body.args, actor=body.actor, source=body.source,
                                  utterance=body.utterance)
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

    @app.get("/v1/debrief", dependencies=[Depends(auth)])
    async def debrief() -> dict:
        return {"text": lp.debrief()}

    @app.get("/v1/notices", dependencies=[Depends(auth)])
    async def notices(after: int = 0, limit: int = 50) -> list[dict]:
        """What LifePilot sent you, for a phone that was offline to catch up."""
        return scheduler.notices(after=after, limit=min(max(limit, 1), 200))

    @app.get("/v1/metrics", dependencies=[Depends(auth)])
    async def metrics(days: int = 7) -> dict:
        return baseline(lp, days=min(max(days, 1), 365))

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


def run(settings: Settings) -> None:
    import uvicorn

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    if not settings.api_token:
        raise SystemExit("Set LIFEPILOT_API_TOKEN in .env first (any long random string). "
                         "Try: python -c \"import secrets; print(secrets.token_urlsafe(32))\"")
    lp = LifePilot(settings)
    notifiers: list[Notifier] = [LogNotifier()]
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
    app = build_api(lp, token=settings.api_token, notifier=FanOut(*notifiers),
                    extra_startup=startup, extra_shutdown=shutdown)
    log.info("LifePilot %s serving on %s:%s. Shadow mode: %s.", __version__, settings.host, settings.port,
             settings.shadow_mode)
    uvicorn.run(app, host=settings.host, port=settings.port, log_level="info")
