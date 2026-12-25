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
5. A missed call you had asked for, or one about a deadline that can't wait, rings once more a few
   minutes later (`follow_up`). After that it's a note that says what it was about. A call you decline
   is left at that. One that you picked up and that broke before you could say a word is a missed one too.

The phone doesn't need a push service: while the app keeps its question open (reach.py) it can ring, too.
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import secrets
import time as _time
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Iterator, Protocol

from .scheduler import Notice

if TYPE_CHECKING:  # pragma: no cover
    from .core import LifePilot

log = logging.getLogger(__name__)

CALL_RUNGS = {"call-style ring", "real call"}   # rungs that become a call
CALL_KINDS = {"followup"}                       # notices you asked for: always a call when a phone is set up
RING_TIMEOUT = timedelta(seconds=60)
AGAIN_AFTER = timedelta(minutes=3)      # a missed call that matters rings a second time
TOO_LATE = timedelta(minutes=30)        # the server was off in between: then it's only a note
YOU_STARTED = "you called"              # the reason of a talk you started, when you gave no other
WEB_LISTEN_S = 120     # a chat or call page that polled this recently counts as a phone that can ring
APP_LISTEN_S = 90      # the app asks again well within this, unless the phone lost its connection


@dataclass
class CallOffer:
    call_id: str
    reason: str
    text: str
    task_id: int | None
    notice_id: int | None
    asked: bool = False       # they wanted to be called at that time, so the phone rings like an alarm


class Pusher(Protocol):
    def push_call(self, token: str, offer: CallOffer) -> None: ...

    def push_news(self, token: str, *, urgent: bool) -> None: ...


class CallManager:
    def __init__(self, lp: "LifePilot"):
        from .voice.talk import Talks
        self.lp = lp
        self.talks = Talks()     # the ones going on right now
        self._started = _time.monotonic()
        self._web_seen = float("-inf")     # when a browser tab last asked for ringing calls (it rings when one is open)
        self._apps: dict[str, tuple[int, float]] = {}    # device -> its open questions, and when the last one ended

    def web_poll(self) -> None:
        self._web_seen = _time.monotonic()

    def web_listening(self) -> bool:
        return _time.monotonic() - self._web_seen < WEB_LISTEN_S

    @contextlib.contextmanager
    def phone_listening(self, device: str) -> Iterator[None]:
        """The app on this phone has its question open (reach.py), so it can ring."""
        open_, _ = self._apps.get(device, (0, 0.0))
        self._apps[device] = (open_ + 1, _time.monotonic())
        try:
            yield
        finally:
            self._apps[device] = (self._apps[device][0] - 1, _time.monotonic())

    def app_silent_s(self) -> float:
        """How long no app has been in touch, counted from LifePilot's start if none has been at all."""
        return _time.monotonic() - max((ended for _, ended in self._apps.values()), default=self._started)

    def app_listening(self) -> bool:
        return any(open_ or _time.monotonic() - ended < APP_LISTEN_S for open_, ended in self._apps.values())

    def can_ring(self) -> bool:
        return self.web_listening() or self.app_listening()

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
    @staticmethod
    def rings(kind: str | None, rung: str | None) -> bool:
        return rung in CALL_RUNGS or kind in CALL_KINDS

    def wants_call(self, notice: Notice) -> bool:
        return self.rings(notice.kind, notice.rung)

    def offer(self, reason: str, *, text: str = "", task_id: int | None = None, notice_id: int | None = None,
              direction: str = "outgoing", tries: int = 1, device: str | None = None, again: str | None = None,
              now: datetime | None = None) -> CallOffer:
        """`device`: the phone or browser you started it on. `again`: the talk this one picks up, because its line broke."""
        call_id = secrets.token_urlsafe(9)
        self.lp.ledger.record("call.offered", "chief", {
            "call": call_id, "reason": reason, "text": text, "task": task_id, "notice": notice_id,
            "direction": direction, **({"tries": tries} if tries > 1 else {}), **({"device": device} if device else {}),
            **({"again": again} if again else {})},
            ts=now or self.lp.now(), cause=notice_id)
        return CallOffer(call_id, reason, text, task_id, notice_id, asked=self._asked_for(notice_id))

    def get(self, call_id: str):
        return self.lp.ledger.one("SELECT * FROM calls WHERE id=?", call_id)

    def opening(self, call_id: str) -> dict:
        """What the voice concierge needs to open the call: why, and what was said in the ring."""
        ev = self.lp.ledger.one("SELECT payload FROM events WHERE type='call.offered' "
                                "AND json_extract(payload,'$.call')=?", call_id)
        return json.loads(ev["payload"]) if ev else {}

    def went_on(self, call_id: str, device: str | None) -> bool:
        """Whether you've talked somewhere else since then, say on the laptop after your phone lost its line."""
        since = self.lp.ledger.query("SELECT id FROM calls WHERE status IN ('answered','ended') AND rowid>(SELECT rowid FROM calls "
                                     "WHERE id=?)", call_id)
        return any(self.opening(c["id"]).get("device") != device for c in since)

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

    def ended(self, call_id: str, *, transcript: list[dict] | None = None, others: bool = False, broke: bool = False,
              now: datetime | None = None) -> None:
        """A talk is over. `others`: it read something that other people wrote (trust.py). `broke`: the line broke, so
        nobody meant it to end. When that was a call of LifePilot's own and you hadn't said a word yet, it's a missed one:
        what it was about still has to reach you (`follow_up`)."""
        c = self._require(call_id)
        if c["status"] == "ended":
            return
        now = now or self.lp.now()
        self.lp.ledger.keep(f"talk:{call_id}", None)
        if broke and c["direction"] == "outgoing" and not any(m["role"] == "user" for m in transcript or []):
            self.lp.ledger.record("call.missed", "concierge", {"call": call_id, "broke": True}, ts=now)
            return
        start = datetime.fromisoformat(c["answered"]) if c["answered"] else now
        self.lp.ledger.record("call.ended", "concierge", {
            "call": call_id, "duration_s": max(0, int((now - start).total_seconds())),
            "transcript": transcript or []} | ({"others": True} if others else {}) | ({"broke": True} if broke else {}), ts=now)

    def so_far(self, call_id: str, transcript: list[dict], *, others: bool = False, now: datetime | None = None) -> None:
        """Keep what has been said in a talk that's still going on, in case the computer goes down in the middle of it."""
        if self.get(call_id)["status"] == "answered":
            self.lp.ledger.keep(f"talk:{call_id}", {"at": (now or self.lp.now()).isoformat(timespec="seconds"),
                                                    "transcript": transcript, "others": others})

    def left_open(self) -> None:
        """Close the talks that were going on when it did. For the start, before there are new ones."""
        for c in self.lp.ledger.query("SELECT id, answered FROM calls WHERE status='answered'"):
            said = self.lp.ledger.kept(f"talk:{c['id']}") or {}
            self.ended(c["id"], broke=True, transcript=said.get("transcript"), others=said.get("others", False),
                       now=datetime.fromisoformat(said.get("at") or c["answered"]))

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

    def follow_up(self, now: datetime | None = None) -> list[CallOffer | Notice]:
        """What comes after calls you missed: a second ring for what can't wait, or a note that says what it was."""
        now = now or self.lp.now()
        out: list[CallOffer | Notice] = []
        for c in self.lp.ledger.query("SELECT * FROM calls WHERE status='missed' AND followed IS NULL AND ended<=? "
                                      "ORDER BY offered", (now - AGAIN_AFTER).isoformat(timespec="seconds")):
            opening = self.opening(c["id"])
            if self._in_touch(c):
                how = "moot"                                    # you've talked since; the chat has it
            elif c["tries"] == 1 and self._matters(c, now) and now - datetime.fromisoformat(c["ended"]) < TOO_LATE:
                if self.talks or self.pending(now):
                    continue                                    # busy right now: look again in a minute
                how = "again"
                out.append(self.offer(c["reason"], text=opening.get("text") or "", task_id=c["task"], notice_id=c["notice"],
                                      tries=2, now=now))
            else:
                how = "note"
                said, why = ("My call didn't come through", "the line broke") if c["answered"] else \
                    ("You missed my call", "you didn't pick up")
                out.append(Notice("missed", "banner", f"📞 {said}: {c['reason']}", why, c["task"], keys=[f"call:{c['id']}"]))
            self.lp.ledger.record("call.followed", "chief", {"call": c["id"], "how": how}, ts=now)
        return out

    def _in_touch(self, c) -> bool:
        """Whether you've said or done anything here since this call rang. Picking it up in vain doesn't count, and neither
        does your phone trying to get its line back."""
        since = self.lp.ledger.query("SELECT type, json_extract(payload,'$.call') AS call FROM events WHERE ts>? AND actor='user' "
                                     "AND type NOT LIKE 'device.%'", c["offered"])
        return any(e["type"] != "call.answered" or e["call"] != c["id"] and not self._in_vain(e["call"]) for e in since)

    def _in_vain(self, call_id: str) -> bool:
        """A talk whose line broke before you'd said a word."""
        ev = self.lp.ledger.one("SELECT payload FROM events WHERE type='call.ended' AND json_extract(payload,'$.call')=?", call_id)
        ended = json.loads(ev["payload"]) if ev else {}
        return bool(ended.get("broke")) and not any(m["role"] == "user" for m in ended["transcript"])

    def _matters(self, c, now: datetime) -> bool:
        """Calls you asked for and deadlines that can't wait. The evening call isn't worth ringing twice, and while you
        asked for quiet, neither is a deadline."""
        ev = self.lp.ledger.event(c["notice"]) if c["notice"] else None
        return self._asked_for(c["notice"]) or bool(ev) and ev.payload.get("kind") in ("chief", "followup") \
            and self.lp.quiet.until(now) is None

    def _asked_for(self, notice_id: int | None) -> bool:
        """“Call me at half past four.”"""
        ev = self.lp.ledger.event(notice_id) if notice_id else None
        return bool(ev) and ev.payload.get("kind") == "routine" and bool(ev.payload.get("keys"))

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
        targets = self.calls.push_targets() if self.pusher is not None else []
        busy = self.calls.talks or self.calls.pending()     # you're talking already, or it's ringing: one at a time
        if self.calls.wants_call(notice) and not busy:
            if targets or self.calls.can_ring():
                # a routine's own words say why better than "your routine …"
                reason = notice.text if notice.kind == "routine" else (notice.reason or notice.text)
                await self.ring(self.calls.offer(reason[:200], text=notice.text, task_id=notice.task_id, notice_id=notice.id))
                return
            log.info("would ring for notice %s, but no phone or browser tab is set up for calls", notice.id)
        for token in targets:
            await self._push(self.pusher.push_news, token, urgent=notice.rung != "silent note")

    async def follow_up(self, now: datetime | None = None) -> list[Notice]:
        """After missed calls: ring again where it matters, and give back the notes to send."""
        notes = []
        for what in self.calls.follow_up(now):
            if isinstance(what, Notice):
                notes.append(what)
            else:
                await self.ring(what)
        return notes

    async def ring(self, offer: CallOffer) -> None:
        """Wake the phones that are reached by push. The others ask by themselves."""
        for token in self.calls.push_targets() if self.pusher is not None else []:
            await self._push(self.pusher.push_call, token, offer)

    @staticmethod
    async def _push(push, *args, **more) -> None:
        try:
            await asyncio.to_thread(push, *args, **more)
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
                     "text": offer.text[:500], "task_id": str(offer.task_id or ""), "asked": str(offer.asked).lower()},
            "android": {"priority": "HIGH", "ttl": f"{int(RING_TIMEOUT.total_seconds())}s"},
        }}

    @staticmethod
    def news(token: str, *, urgent: bool) -> dict:
        """Only "there's something new": the phone fetches the words itself, so they don't pass through Google."""
        return {"message": {"token": token, "data": {"type": "news"},
                            "android": {"priority": "HIGH" if urgent else "NORMAL", "ttl": "43200s", "collapse_key": "news"}}}

    def push_call(self, token: str, offer: CallOffer) -> None:
        self._post(self.message(token, offer))

    def push_news(self, token: str, *, urgent: bool) -> None:
        self._post(self.news(token, urgent=urgent))

    def _post(self, message: dict) -> None:
        import httpx

        r = httpx.post(f"https://fcm.googleapis.com/v1/projects/{self.project}/messages:send",
                       headers={"Authorization": f"Bearer {self._bearer()}"}, json=message, timeout=10)
        r.raise_for_status()
