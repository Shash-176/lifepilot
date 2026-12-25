"""Background jobs: bigger asks that LifePilot works on by itself and reports back on.

"Plan my exam week around my calendar", "go through my unread mail and draft replies",
"find three cheap gyms near Saket and compare them", "look at my spending this month and tell me
where it went". You ask in the chat or on a call (`start_job`), LifePilot says it's on it, works for
up to a few minutes with its tools (including web search when the model offers it), saves what it
made as an output you can open later, and messages you when it's done.

Jobs run one at a time on the server, outside the conversation, so the chat stays responsive.
Changes that need your yes become approval cards, as with any background work. A job stops after
`MAX_ROUNDS` model turns or `TIMEOUT_S`, and `cancel_job` stops it between turns. Work handed to another agent
(connections/desk.py) is a job too, marked with that agent, and runs on its own instead of waiting in this line.

Events: job.created, job.started, job.finished, job.failed, job.cancelled; output.saved for what it
made. A job still running when the server stopped is marked failed when it starts again.
"""
from __future__ import annotations

import asyncio
import contextlib
import logging
import queue
from datetime import datetime
from typing import TYPE_CHECKING, Any, Awaitable, Callable

from .chatmodels import ModelError
from .trust import Trust

if TYPE_CHECKING:  # pragma: no cover
    from .core import LifePilot
    from .scheduler import Notice

log = logging.getLogger(__name__)

MAX_ROUNDS = 15
TIMEOUT_S = 600
AUTO_SAVE_CHARS = 400   # a final answer this long is saved as an output even if the job didn't save one

JOB_PROMPT = """You are working on a background job they gave you: “{title}”.
Their instructions: {instructions}

Work it through on your own with your tools. Nobody is waiting on each step, so don't ask questions; make
sensible assumptions and state them. Use web_search and read_webpage for anything from the web, if you have
them. Save the finished result with save_output: a clear title and a body in plain Markdown (short headings,
lists, links to sources). Then answer with two or three sentences for the message that tells them it's done."""


class Jobs:
    AUTO_SAVE_CHARS = AUTO_SAVE_CHARS

    def __init__(self, lp: "LifePilot"):
        self.lp = lp
        self.outbox: queue.SimpleQueue["Notice"] = queue.SimpleQueue()   # from other threads, for the server to send

    def get(self, jid: int):
        return self.lp.ledger.one("SELECT * FROM jobs WHERE id=?", jid)

    def recent(self, limit: int = 20) -> list:
        return self.lp.ledger.query("SELECT * FROM jobs ORDER BY id DESC LIMIT ?", limit)

    def create(self, title: str, instructions: str, *, actor: str = "user", source: str | None = None,
               now: datetime | None = None, cause: int | None = None, agent: str | None = None) -> int:
        what = {"title": title, "instructions": instructions, "source": source} | ({"agent": agent} if agent else {})
        return self.lp.ledger.record("job.created", actor, what, ts=now or self.lp.now(), cause=cause)

    def cancel(self, jid: int, *, actor: str = "user", now: datetime | None = None, cause: int | None = None) -> bool:
        j = self.get(jid)
        if j is None or j["status"] not in ("queued", "running"):
            return False
        self.lp.ledger.record("job.cancelled", actor, {"job": jid}, ts=now or self.lp.now(), cause=cause)
        return True

    def recover(self, now: datetime | None = None) -> int:
        """Jobs left running by a stopped server are marked failed, so they don't look stuck."""
        rows = self.lp.ledger.query("SELECT id FROM jobs WHERE status='running' OR (status='queued' AND agent "
                                    "IS NOT NULL)")
        for r in rows:
            self.lp.ledger.record("job.failed", "system", {"job": r["id"], "error": "the server restarted while "
                                                           "it was running; ask again to retry"},
                                  ts=now or self.lp.now(), cause=r["id"])
        return len(rows)

    def next_queued(self):
        return self.lp.ledger.one("SELECT * FROM jobs WHERE status='queued' AND agent IS NULL ORDER BY id LIMIT 1")

    def save_output(self, title: str, body: str, *, job: int | None = None, actor: str = "assistant",
                    now: datetime | None = None, cause: int | None = None) -> int:
        return self.lp.ledger.record("output.saved", actor, {"title": title, "body": body, "job": job},
                                     ts=now or self.lp.now(), cause=cause)

    async def run(self, job, *, now: datetime | None = None) -> list["Notice"]:
        """Work on one job until it's done. Returns the notice to send (recorded already)."""
        from .scheduler import Notice
        now = now or self.lp.now()
        jid = job["id"]
        self.lp.ledger.record("job.started", "assistant", {"job": jid}, ts=now, cause=jid)
        conv = self.lp.conversation
        if conv.model is None:
            self.lp.ledger.record("job.failed", "assistant", {"job": jid, "error": "no language model is set up"},
                                  ts=self.lp.now(), cause=jid)
            return self._notify(Notice("job", "banner", f"I couldn't work on “{job['title']}”: background jobs "
                                       "need the chat model (see docs/conversation.md).", "the job you asked for"))
        system = conv.system(now) + "\n\n" + JOB_PROMPT.format(title=job["title"], instructions=job["instructions"])
        msgs = [{"role": "user", "text": f"Start the job: {job['title']}"}]
        before = self.lp.ledger.one("SELECT COALESCE(MAX(id), 0) AS m FROM outputs")["m"]
        try:
            answer, meta = await asyncio.wait_for(
                conv._loop(system, msgs, source=f"job:{jid}", utterance=job["instructions"], now=now,
                           trust=Trust(self.lp, [job["title"], job["instructions"]]), rounds=MAX_ROUNDS,
                           stop=lambda: self.cancelled(jid)),
                timeout=TIMEOUT_S)
        except (ModelError, asyncio.TimeoutError) as exc:
            why = str(exc) if isinstance(exc, ModelError) else f"it took longer than {TIMEOUT_S // 60} minutes"
            self.lp.ledger.record("job.failed", "assistant", {"job": jid, "error": why}, ts=self.lp.now(), cause=jid)
            return self._notify(Notice("job", "banner", f"I couldn't finish “{job['title']}”: {why}.",
                                       "the job you asked for"))
        if self.cancelled(jid):
            return []
        made = self.lp.ledger.query("SELECT id, title FROM outputs WHERE id>? AND job=? ORDER BY id", before, jid)
        if not made and len(answer) >= AUTO_SAVE_CHARS:
            self.save_output(job["title"], answer, job=jid, cause=jid)
            made = self.lp.ledger.query("SELECT id, title FROM outputs WHERE job=? ORDER BY id", jid)
        self.lp.ledger.record("job.finished", "assistant", {
            "job": jid, "summary": answer[:1000], "outputs": [m["id"] for m in made],
            "tools": [u["name"] for u in meta.get("tools", [])]}, ts=self.lp.now(), cause=jid)
        text = f"✅ Done: {job['title']}.\n{answer if len(answer) < AUTO_SAVE_CHARS or not made else ''}".strip()
        if made:
            text += "\n" + "\n".join(f"📄 Saved: {m['title']} (Outputs on the chat page)" for m in made)
        return self._notify(Notice("job", "chime", text, "the job you asked for", others=meta.get("others", False)))

    def cancelled(self, jid: int) -> bool:
        j = self.get(jid)
        return j is not None and j["status"] == "cancelled"

    def _notify(self, notice: "Notice") -> list["Notice"]:
        notice.id = self.lp.ledger.record("notice.sent", "assistant", {
            k: v for k, v in notice.as_dict().items() if k != "id"}, ts=self.lp.now())
        return [notice]

    def tell(self, text: str, reason: str) -> None:
        """Send a message from any thread. `keep_working` picks it up and delivers it."""
        from .scheduler import Notice
        self.outbox.put(self._notify(Notice("job", "chime", text, reason, others=True))[0])

    def told(self) -> list["Notice"]:
        """Messages other threads left to be delivered."""
        out = []
        while True:
            try:
                out.append(self.outbox.get_nowait())
            except queue.Empty:
                return out

    async def keep_working(self, deliver: Callable[["Notice"], Awaitable[None]], stop: asyncio.Event,
                           every_s: float = 2.0) -> None:
        """Runs jobs one at a time until `stop`, apart from the heartbeat so a long job doesn't hold up a nudge."""
        while not stop.is_set():
            notices = []
            try:
                notices = self.told() + await self.work()
                for notice in notices:
                    await deliver(notice)
            except Exception:  # noqa: BLE001 - keep going whatever happens
                log.exception("job runner failed")
            if not notices and self.next_queued() is None:
                with contextlib.suppress(asyncio.TimeoutError):
                    await asyncio.wait_for(stop.wait(), timeout=every_s)

    async def work(self) -> list["Notice"]:
        """Run the next queued job, if any."""
        job = self.next_queued()
        if job is None:
            return []
        try:
            return await self.run(job)
        except Exception as exc:  # noqa: BLE001 - one broken job must not stop the runner
            log.exception("job %s failed", job["id"])
            self.lp.ledger.record("job.failed", "system", {"job": job["id"], "error": type(exc).__name__},
                                  ts=self.lp.now(), cause=job["id"])
            return []


def describe(row: Any) -> str:
    state = {"queued": "waiting", "running": "working on it", "done": "done", "failed": "failed",
             "cancelled": "cancelled"}[row["status"]]
    return f"#{row['id']} {row['title']}: {state}" + (f" ({row['error']})" if row["error"] else "")
