"""Calls: when LifePilot rings your phone, and what happens to the ring.

The chief of staff and the tether already decide *whether* to interrupt and how hard
(the rung). This module turns the top rungs into an in-app call:

1. `CallNotifier` sees a notice on a calling rung and offers a call: a `call.offered`
   event with a fresh call id and the why receipt.
2. A `Pusher` wakes the phone with a high-priority push carrying that call id. The app
   shows a real incoming-call screen.
3. The app answers (`call.answered`) by opening a voice session for that call id, or
   declines (`call.declined`). A ring nobody answers within `RING_TIMEOUT` becomes
   `call.missed`, and the text notice already sent through Telegram stays as the fallback.
4. When the voice session ends: `call.ended`, with the transcript. You can rate it.

None of this needs the phone to be online when the decision is made: the ledger keeps
the offer, and `GET /v1/calls/pending` lets an app that was asleep pick it up.
"""
from __future__ import annotations

import asyncio
import json
import logging
import secrets
import time as _time
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Protocol

from .scheduler import Notice

if TYPE_CHECKING:  # pragma: no cover
    from .core import LifePilot

log = logging.getLogger(__name__)

CALL_RUNGS = {"call-style ring", "real call"}   # rungs that become a call
CALL_KINDS = {"followup"}                       # notices you asked for: always a call when a phone is set up
RING_TIMEOUT = timedelta(seconds=60)
YOU_STARTED = "you called"              # the reason of a talk you started, when you gave no other
WEB_LISTEN_S = 120     # a chat or call page that polled this recently counts as a phone that can ring


@dataclass
class CallOffer:
    call_id: str
    reason: str
    text: str
    task_id: int | None
    notice_id: int | None


class Pusher(Protocol):
    def push_call(self, token: str, offer: CallOffer) -> None: ...


class CallManager:
    def __init__(self, lp: "LifePilot"):
        from .voice.talk import Talks
        self.lp = lp
        self.talks = Talks()     # the ones going on right now
        self._web_seen = 0.0     # when a browser tab last asked for ringing calls (it rings when one is open)

    def web_poll(self) -> None:
        self._web_seen = _time.monotonic()

    def web_listening(self) -> bool:
        return _time.monotonic() - self._web_seen < WEB_LISTEN_S

    # ----------------------------------------------------------- devices
    def register_device(self, device: str, platform: str, *, name: str | None = None,
                        push_token: str | None = None, now: datetime | None = None) -> int:
        return self.lp.ledger.record("device.registered", "user", {
            "device": device, "platform": platform, "name": name, "push_token": push_token},
            ts=now or self.lp.now())

    def devices(self) -> list:
        return self.lp.ledger.query("SELECT * FROM devices WHERE active=1 ORDER BY registered DESC")

    def push_targets(self) -> list[str]:
        return [d["push_token"] for d in self.devices() if d["push_token"]]

    # ------------------------------------------------------------- calls
    def wants_call(self, notice: Notice) -> bool:
        return notice.rung in CALL_RUNGS or notice.kind in CALL_KINDS

    def offer(self, reason: str, *, text: str = "", task_id: int | None = None, notice_id: int | None = None,
              direction: str = "outgoing", now: datetime | None = None) -> CallOffer:
        call_id = secrets.token_urlsafe(9)
        self.lp.ledger.record("call.offered", "chief", {
            "call": call_id, "reason": reason, "text": text, "task": task_id, "notice": notice_id,
            "direction": direction}, ts=now or self.lp.now(), cause=notice_id)
        return CallOffer(call_id, reason, text, task_id, notice_id)

    def get(self, call_id: str):
        return self.lp.ledger.one("SELECT * FROM calls WHERE id=?", call_id)

    def opening(self, call_id: str) -> dict:
        """What the voice concierge needs to open the call: why, and what was said in the ring."""
        ev = self.lp.ledger.one("SELECT payload FROM events WHERE type='call.offered' "
                                "AND json_extract(payload,'$.call')=?", call_id)
        return json.loads(ev["payload"]) if ev else {}

    def _require(self, call_id: str, *statuses: str):
        c = self.get(call_id)
        if c is None:
            raise LookupError(f"no call {call_id}")
        if statuses and c["status"] not in statuses:
            raise ValueError(f"call {call_id} is {c['status']}")
        return c

    def answered(self, call_id: str, now: datetime | None = None) -> None:
        self._require(call_id, "ringing", "missed")  # a late answer still counts
        self.lp.ledger.record("call.answered", "user", {"call": call_id}, ts=now or self.lp.now())

    def declined(self, call_id: str, now: datetime | None = None) -> None:
        self._require(call_id, "ringing")
        self.lp.ledger.record("call.declined", "user", {"call": call_id}, ts=now or self.lp.now())

    def ended(self, call_id: str, *, transcript: list[dict] | None = None, now: datetime | None = None) -> None:
        c = self._require(call_id)
        if c["status"] == "ended":
            return
        now = now or self.lp.now()
        start = datetime.fromisoformat(c["answered"]) if c["answered"] else now
        self.lp.ledger.record("call.ended", "concierge", {
            "call": call_id, "duration_s": max(0, int((now - start).total_seconds())),
            "transcript": transcript or []}, ts=now)

    def rate(self, call_id: str, worth_it: bool, now: datetime | None = None) -> None:
        self._require(call_id)
        self.lp.ledger.record("call.rated", "user", {"call": call_id, "rating": 1 if worth_it else 0},
                              ts=now or self.lp.now())

    def expire(self, now: datetime | None = None) -> list[str]:
        """Rings nobody answered in time become missed calls."""
        now = now or self.lp.now()
        cutoff = (now - RING_TIMEOUT).isoformat(timespec="seconds")
        out = []
        for c in self.lp.ledger.query("SELECT id FROM calls WHERE status='ringing' AND offered<=?", cutoff):
            self.lp.ledger.record("call.missed", "chief", {"call": c["id"]}, ts=now)
            out.append(c["id"])
        return out

    def pending(self, now: datetime | None = None) -> list[dict]:
        """Rings waiting for you. A talk you started is never one of them."""
        self.expire(now)
        rows = self.lp.ledger.query("SELECT * FROM calls WHERE status='ringing' AND direction='outgoing' "
                                    "ORDER BY offered")
        return [dict(r) for r in rows]

    def stats(self, since: str) -> dict:
        r = self.lp.ledger.one(
            "SELECT COUNT(*) AS n, SUM(status IN ('answered','ended')) AS answered, "
            "SUM(status='declined') AS declined, SUM(status='missed') AS missed, "
            "COUNT(rating) AS rated, AVG(rating) AS worth FROM calls WHERE offered>=? AND direction='outgoing'",
            since)
        return {"offered": r["n"], "answered": r["answered"] or 0, "declined": r["declined"] or 0,
                "missed": r["missed"] or 0, "rated": r["rated"],
                "worth_it": round(r["worth"], 2) if r["rated"] else None}


class CallNotifier:
    """A door that turns calling-rung notices into in-app calls on registered phones."""

    def __init__(self, calls: CallManager, pusher: Pusher | None):
        self.calls, self.pusher = calls, pusher

    async def deliver(self, notice: Notice) -> None:
        if not self.calls.wants_call(notice) or self.calls.talks:    # you're talking already: it's told there
            return
        targets = self.calls.push_targets() if self.pusher is not None else []
        if not targets and not self.calls.web_listening():
            log.info("would ring for notice %s, but no phone or browser tab is set up for calls", notice.id)
            return
        # a routine's own words say why better than "your routine …"
        reason = notice.text if notice.kind == "routine" else (notice.reason or notice.text)
        offer = self.calls.offer(reason[:200], text=notice.text, task_id=notice.task_id, notice_id=notice.id)
        for token in targets:
            try:
                await asyncio.to_thread(self.pusher.push_call, token, offer)
            except Exception:  # noqa: BLE001 - one phone failing shouldn't stop the others
                log.exception("push to a device failed")


class FcmPusher:
    """Firebase Cloud Messaging (HTTP v1), high priority, data only, so the app decides how to ring.

    Needs `pip install lifepilot[push]`, a Firebase project, and a service-account JSON key.
    """

    SCOPE = "https://www.googleapis.com/auth/firebase.messaging"

    def __init__(self, service_account_file: str, project_id: str | None = None):
        from google.oauth2 import service_account  # optional dependency

        self.creds = service_account.Credentials.from_service_account_file(service_account_file, scopes=[self.SCOPE])
        self.project = project_id or self.creds.project_id
        self._token_until = 0.0

    def _bearer(self) -> str:
        if not self.creds.token or _time.time() > self._token_until:
            from google.auth.transport.requests import Request
            self.creds.refresh(Request())
            self._token_until = _time.time() + 45 * 60
        return self.creds.token

    def message(self, token: str, offer: CallOffer) -> dict:
        return {"message": {
            "token": token,
            "data": {"type": "call", "call_id": offer.call_id, "reason": offer.reason[:500],
                     "text": offer.text[:500], "task_id": str(offer.task_id or "")},
            "android": {"priority": "HIGH", "ttl": f"{int(RING_TIMEOUT.total_seconds())}s"},
        }}

    def push_call(self, token: str, offer: CallOffer) -> None:
        import httpx

        r = httpx.post(f"https://fcm.googleapis.com/v1/projects/{self.project}/messages:send",
                       headers={"Authorization": f"Bearer {self._bearer()}"}, json=self.message(token, offer),
                       timeout=10)
        r.raise_for_status()
