"""Work handed to other agents: waits a moment for a quick answer, and otherwise lets it carry on in the background.

Each request is a job like any other (`jobs.py`), marked with the agent that has it, so it shows up in the job list
and can be stopped from there. Up to `AT_ONCE` run side by side, on their own threads. Asking the same agent again
within `KEEP_H` hours carries on the same conversation, if that agent can.
"""
from __future__ import annotations

import json
import logging
import threading
from concurrent.futures import Future, ThreadPoolExecutor, TimeoutError as TookTooLong
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any, Mapping

from . import agents
from .helper import Reply

if TYPE_CHECKING:  # pragma: no cover
    from ..core import LifePilot

log = logging.getLogger(__name__)

AT_ONCE = 3
KEEP_H = 12
WAIT_LIVE_S = 25          # you're waiting: a quick answer comes back in the same breath
WAIT_BACKGROUND_S = 540   # a background job can wait for the whole thing
SAY_CHARS = 6000


class Desk:
    def __init__(self, lp: "LifePilot"):
        self.lp = lp
        self._pool: ThreadPoolExecutor | None = None
        self._lock = threading.Lock()
        self._waiting: dict[int, bool] = {}       # job -> someone is still waiting for the answer here
        self._closing = False

    def ask(self, agent: Mapping[str, Any], request: str, *, fresh: bool, live: bool, source: str | None,
            actor: str, now: datetime, cause: int | None) -> Reply:
        title = f"{agent['name']}: {' '.join(request.split())[:70]}"
        jid = self.lp.jobs.create(title, request, actor=actor, source=source, now=now, cause=cause, agent=agent["id"])
        session = None if fresh else self._session(agent["id"], now)
        with self._lock:
            if self._pool is None:
                self._pool = ThreadPoolExecutor(AT_ONCE, thread_name_prefix="lifepilot-agent")
            self._waiting[jid] = True
        job: Future[Reply] = self._pool.submit(self._work, jid, dict(agent), request, session)
        try:
            return job.result(WAIT_LIVE_S if live else WAIT_BACKGROUND_S)
        except TookTooLong:
            pass
        with self._lock:
            if self._waiting.pop(jid, None) is None:       # it finished in this very moment
                return job.result(5)
        return Reply(True, f"{agent['name']} is working on it. I'll message you when it's done.",
                     data={"job_id": jid, "agent": agent["id"], "working": True})

    def _session(self, agent_id: str, now: datetime) -> str | None:
        row = self.lp.ledger.one("SELECT ts, payload FROM events WHERE type='job.finished' AND "
                                 "json_extract(payload, '$.agent')=? ORDER BY id DESC LIMIT 1", agent_id)
        if row is None or datetime.fromisoformat(row["ts"]) < now - timedelta(hours=KEEP_H):
            return None
        return json.loads(row["payload"]).get("session")

    def _work(self, jid: int, agent: dict[str, Any], request: str, session: str | None) -> Reply:
        lp, name = self.lp, agent["name"]
        if lp.jobs.cancelled(jid):
            return self._done(jid, Reply(False, f"Stopped {name}."), quiet=True)
        lp.ledger.record("job.started", agent["id"], {"job": jid}, ts=lp.now(), cause=jid)
        folder = lp.connections.folder.parent / "agents" / agent["id"]
        try:
            a = agents.ask(agent, request, folder=folder, session=session,
                           cancelled=lambda: self._closing or lp.jobs.cancelled(jid))
        except agents.AgentError as exc:
            if lp.jobs.cancelled(jid):
                return self._done(jid, Reply(False, f"Stopped {name}."), quiet=True)
            return self._failed(jid, name, "the server was stopping" if self._closing else str(exc))
        except Exception as exc:  # noqa: BLE001 - whatever an agent does, say so instead of going quiet
            log.exception("%s failed", name)
            return self._failed(jid, name, type(exc).__name__)
        long = len(a.text) >= lp.jobs.AUTO_SAVE_CHARS
        outputs = [lp.jobs.save_output(lp.jobs.get(jid)["title"], a.text, job=jid, actor=agent["id"], cause=jid)
                   ] if long else []
        lp.ledger.record("job.finished", agent["id"], {
            "job": jid, "summary": a.text[:1000], "outputs": outputs, "agent": agent["id"], "session": a.session,
            "files": a.files}, ts=lp.now(), cause=jid)
        said = a.text if len(a.text) <= SAY_CHARS else a.text[:SAY_CHARS] + " …"
        extra = []
        if a.files:
            extra.append(f"Files it made or changed in {folder}: {', '.join(a.files[:8])}")
        if long:
            extra.append("The full answer is saved in Outputs.")
        text = "\n".join([f"{name} {'asks' if a.asks else 'says'}: {said}" if said else f"{name} is done.", *extra])
        note = f"{'❓' if a.asks else '✅'} {name} {'has a question' if a.asks else 'is done'}: {request.strip()[:80]}\n" + \
            "\n".join([said if not long else said[:300].rsplit(' ', 1)[0] + " …", *extra])
        return self._done(jid, Reply(True, text, data={"job_id": jid, "agent": agent["id"], "outputs": outputs,
                                                       "files": a.files}), note=note)

    def _failed(self, jid: int, name: str, why: str) -> Reply:
        why = why.rstrip(". ")
        self.lp.ledger.record("job.failed", "system", {"job": jid, "error": why}, ts=self.lp.now(), cause=jid)
        about_it = why.startswith(name)           # "Claude isn't signed in": that says it all
        return self._done(jid, Reply(False, f"{why}." if about_it else f"{name} couldn't do that: {why}."),
                          note=f"{why}." if about_it else f"{name} couldn't do what you asked: {why}.")

    def _done(self, jid: int, reply: Reply, *, note: str = "", quiet: bool = False) -> Reply:
        """Hand the answer to whoever is waiting, or send it as a message when nobody is any more."""
        with self._lock:
            waited = self._waiting.pop(jid, None) is not None
        if not waited and not quiet and not self._closing:
            self.lp.jobs.tell(note or reply.text, "what you asked another agent to do")
        return reply

    def close(self) -> None:
        """The server is stopping: end the programs, so nothing keeps running without it."""
        self._closing = True
        with self._lock:
            pool, self._pool = self._pool, None
        if pool is not None:
            pool.shutdown(wait=True, cancel_futures=True)
