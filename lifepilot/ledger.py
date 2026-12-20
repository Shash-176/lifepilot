"""The life ledger: one append-only event log that every agent reads and writes.

Every change is an event first. The other tables (tasks, transactions, ideas, ...)
are *projections*: a convenient current view built by replaying events. They can be
dropped and rebuilt at any time with `Ledger.rebuild()`, which is what makes
explanations, undo and cross-agent insights cheap.
"""
from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Iterable

SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    ts      TEXT NOT NULL,           -- ISO 8601 with offset
    type    TEXT NOT NULL,           -- e.g. task.created
    actor   TEXT NOT NULL,           -- user | router | focus | money | muse | chief | coach
    payload TEXT NOT NULL,           -- JSON
    cause   INTEGER REFERENCES events(id)  -- event that led to this one (for "why")
);
CREATE INDEX IF NOT EXISTS events_type_ts ON events(type, ts);

CREATE TRIGGER IF NOT EXISTS events_no_update BEFORE UPDATE ON events
BEGIN SELECT RAISE(ABORT, 'the ledger is append-only'); END;
CREATE TRIGGER IF NOT EXISTS events_no_delete BEFORE DELETE ON events
BEGIN SELECT RAISE(ABORT, 'the ledger is append-only'); END;
"""

PROJECTIONS = """
CREATE TABLE IF NOT EXISTS tasks (
    id INTEGER PRIMARY KEY,          -- = id of the task.created event
    title TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'open',   -- open | done | dropped
    priority TEXT NOT NULL,          -- high | medium | low
    due TEXT,                        -- ISO or NULL
    est_min INTEGER NOT NULL,
    reason TEXT,
    raw TEXT,
    created TEXT NOT NULL,
    started TEXT,
    finished TEXT,
    actual_min INTEGER,
    snoozes INTEGER NOT NULL DEFAULT 0,
    breadcrumb TEXT,
    kind TEXT,                       -- coding | writing | study | errand | call | ... (for estimates)
    worked_min INTEGER NOT NULL DEFAULT 0,   -- finished sessions only
    timebox_min INTEGER              -- current session's timebox, NULL when not running
);
CREATE TABLE IF NOT EXISTS transactions (
    id INTEGER PRIMARY KEY,
    amount_paise INTEGER NOT NULL,
    merchant TEXT,
    category TEXT,
    confidence REAL NOT NULL,
    needs_label INTEGER NOT NULL,
    source TEXT NOT NULL,            -- capture | sms | statement:<bank>
    upi_ref TEXT UNIQUE,
    account TEXT,
    ts TEXT NOT NULL,
    note TEXT,
    reason TEXT
);
CREATE TABLE IF NOT EXISTS merchants (
    name TEXT PRIMARY KEY,           -- normalised merchant name
    category TEXT NOT NULL,
    learned TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS ideas (
    id INTEGER PRIMARY KEY,
    verbatim TEXT NOT NULL,          -- your words, never rewritten
    summary TEXT,                    -- optional AI summary, labelled as such
    tags TEXT,
    created TEXT NOT NULL,
    heat INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS notes (
    id INTEGER PRIMARY KEY,
    text TEXT NOT NULL,
    created TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS followups (
    id INTEGER PRIMARY KEY,          -- = id of the followup.scheduled event
    about TEXT NOT NULL,             -- what to check on, in plain words
    task INTEGER,                    -- related task, if any
    due TEXT NOT NULL,               -- when to check in (ISO)
    status TEXT NOT NULL DEFAULT 'pending',  -- pending | done | cancelled
    created TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS devices (
    id TEXT PRIMARY KEY,             -- chosen by the app, stable per install
    name TEXT,
    platform TEXT NOT NULL,          -- android | web
    push_token TEXT,                 -- FCM registration token, if any
    registered TEXT NOT NULL,
    active INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS calls (
    id TEXT PRIMARY KEY,             -- call id (random, shared with the phone)
    reason TEXT NOT NULL,            -- why LifePilot is calling, or "you called"
    direction TEXT NOT NULL,         -- outgoing (LifePilot rang you) | incoming (you started it)
    task INTEGER,
    notice INTEGER,                  -- the notice.sent event that led to it
    status TEXT NOT NULL,            -- ringing | answered | declined | missed | ended
    offered TEXT NOT NULL,
    answered TEXT,
    ended TEXT,
    duration_s INTEGER,
    rating INTEGER                   -- 1 worth it, 0 not worth it, NULL not rated
);
CREATE TABLE IF NOT EXISTS rules (
    command TEXT NOT NULL,           -- a command name, or * for every command
    actor TEXT NOT NULL,             -- who acts: assistant (any agent or the concierge) | you
    decision TEXT NOT NULL,          -- do | ask | never
    said TEXT,                       -- the words that set it, if spoken
    created TEXT NOT NULL,
    PRIMARY KEY (command, actor)
);
CREATE TABLE IF NOT EXISTS approvals (
    id INTEGER PRIMARY KEY,          -- = id of the approval.requested event
    command TEXT NOT NULL,
    args TEXT NOT NULL,              -- JSON
    actor TEXT NOT NULL,
    source TEXT,
    utterance TEXT,
    summary TEXT NOT NULL,           -- what it would do, in plain words
    recommendation TEXT,             -- allow | deny, and why
    status TEXT NOT NULL DEFAULT 'pending',  -- pending | allowed | denied | expired
    created TEXT NOT NULL,
    resolved TEXT
);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY,          -- = id of the event that put it in the thread
    ts TEXT NOT NULL,
    channel TEXT NOT NULL DEFAULT 'main',
    role TEXT NOT NULL,              -- you | assistant
    kind TEXT NOT NULL,              -- chat | notice | call | approval
    text TEXT NOT NULL,
    source TEXT,                     -- which door: web, telegram, app, or what sent it (tether, chief, call id)
    meta TEXT                        -- JSON: tools used, a question waiting for a yes, call or approval id
);
CREATE INDEX IF NOT EXISTS messages_channel ON messages(channel, id);
CREATE TABLE IF NOT EXISTS routines (
    id INTEGER PRIMARY KEY,          -- = id of the routine.created event
    name TEXT NOT NULL,
    action TEXT NOT NULL,            -- remind | call | check_in | morning_brief | weekly_review
    text TEXT,                       -- what to say, ask about, or do
    at TEXT,                         -- HH:MM, for a time of day
    days TEXT,                       -- weekdays it runs on, 0=Mon: "0,1,2,3,4"
    every_min INTEGER,               -- or every N minutes...
    win_start TEXT,                  -- ...inside this window
    win_end TEXT,
    once TEXT,                       -- YYYY-MM-DD for a one-off
    enabled INTEGER NOT NULL DEFAULT 1,
    deleted INTEGER NOT NULL DEFAULT 0,
    builtin TEXT,                    -- morning | checkin | weekly for the starting routines
    created TEXT NOT NULL,
    last_run TEXT,
    next_run TEXT,
    runs INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS memories (
    id INTEGER PRIMARY KEY,          -- = id of the memory.saved event
    text TEXT NOT NULL,              -- one sentence, as you'd say it
    kind TEXT NOT NULL,              -- about_me | preference | person | goal | place | health | work | other
    source TEXT,                     -- where it was learned: chat:web, call:<id>, app…
    created TEXT NOT NULL,
    updated TEXT,
    forgotten TEXT
);
CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY,          -- = id of the job.created event
    title TEXT NOT NULL,
    instructions TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'queued',   -- queued | running | done | failed | cancelled
    source TEXT,
    created TEXT NOT NULL,
    started TEXT,
    finished TEXT,
    summary TEXT,
    error TEXT
);
CREATE TABLE IF NOT EXISTS outputs (
    id INTEGER PRIMARY KEY,          -- = id of the output.saved event
    title TEXT NOT NULL,
    body TEXT NOT NULL,              -- Markdown
    job INTEGER,
    created TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS predictions (
    id INTEGER PRIMARY KEY,
    agent TEXT NOT NULL,
    subject TEXT,                    -- e.g. task:12
    action TEXT NOT NULL,            -- what the agent would have done
    reason TEXT NOT NULL,
    created TEXT NOT NULL,
    grade INTEGER,                   -- 1 good, 0 bad, NULL ungraded
    graded TEXT
);
"""

PROJECTION_VERSION = 9  # bump when PROJECTIONS change; old views are rebuilt from the ledger

PROJECTION_TABLES = ("tasks", "transactions", "merchants", "ideas", "notes", "followups", "devices", "calls",
                     "rules", "approvals", "predictions", "messages", "messages_fts", "routines", "memories", "jobs", "outputs")

# Full-text search over the conversation. Marks (M*) count as letters so Hindi words stay whole.
FTS = ("CREATE VIRTUAL TABLE IF NOT EXISTS messages_fts USING fts5(text, "
       "tokenize = \"unicode61 categories 'L* N* Co M*'\")")
FTS_PLAIN = "CREATE VIRTUAL TABLE IF NOT EXISTS messages_fts USING fts5(text)"

_WORDS = re.compile(r"[^\w\u0900-\u0DFF]+")  # keep Indic letters and marks together


def words(text: str) -> list[str]:
    """Search words in a query, in order, without punctuation."""
    return [w for w in _WORDS.split(text.lower()) if w]


@dataclass
class Event:
    id: int
    ts: str
    type: str
    actor: str
    payload: dict[str, Any]
    cause: int | None


class DuplicateTransaction(Exception):
    pass


class Ledger:
    def __init__(self, path: str | Path = ":memory:"):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path), check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(SCHEMA)
        self.db.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)")
        self.fts = True
        row = self.db.execute("SELECT value FROM meta WHERE key='projection_version'").fetchone()
        if row is None or int(row[0]) != PROJECTION_VERSION:
            self.rebuild()
        else:
            self.db.executescript(PROJECTIONS)
            self._create_fts()

    def _create_fts(self) -> None:
        """Create the search index. A Python whose SQLite lacks FTS5 falls back to LIKE searches."""
        for sql in (FTS, FTS_PLAIN):
            try:
                self.db.execute(sql)
                self.fts = True
                return
            except sqlite3.OperationalError:
                continue
        self.fts = False

    # ------------------------------------------------------------------ write
    def record(self, type: str, actor: str, payload: dict[str, Any], *,
               ts: datetime | str, cause: int | None = None) -> int:
        """Append one event and update the projections. Returns the event id."""
        ts_s = ts.isoformat(timespec="seconds") if isinstance(ts, datetime) else ts
        with self.db:
            cur = self.db.execute(
                "INSERT INTO events(ts, type, actor, payload, cause) VALUES (?,?,?,?,?)",
                (ts_s, type, actor, json.dumps(payload, ensure_ascii=False), cause),
            )
            ev = Event(cur.lastrowid, ts_s, type, actor, payload, cause)
            self._apply(ev)
        return ev.id

    # ----------------------------------------------------------- projections
    def _apply(self, ev: Event) -> None:
        p, x = ev.payload, self.db.execute
        t = ev.type
        if t == "task.created":
            x("INSERT INTO tasks(id,title,priority,due,est_min,reason,raw,created,kind) "
              "VALUES (?,?,?,?,?,?,?,?,?)",
              (ev.id, p["title"], p["priority"], p.get("due"), p["est_min"],
               p.get("reason"), p.get("raw"), ev.ts, p.get("kind")))
        elif t == "task.started":
            x("UPDATE tasks SET started=?, timebox_min=? WHERE id=?",
              (ev.ts, p.get("timebox_min"), p["task"]))
        elif t == "task.paused":
            x("UPDATE tasks SET started=NULL, timebox_min=NULL, worked_min=worked_min+? WHERE id=?",
              (p.get("session_min", 0), p["task"]))
        elif t == "task.extended":
            x("UPDATE tasks SET timebox_min=timebox_min+? WHERE id=?", (p["minutes"], p["task"]))
        elif t == "task.completed":
            x("UPDATE tasks SET status='done', finished=?, actual_min=?, started=NULL, timebox_min=NULL, "
              "worked_min=worked_min+? WHERE id=?",
              (ev.ts, p.get("actual_min"), p.get("session_min", 0), p["task"]))
        elif t == "task.dropped":
            x("UPDATE tasks SET status='dropped', finished=?, started=NULL, timebox_min=NULL WHERE id=?",
              (ev.ts, p["task"]))
        elif t == "task.snoozed":
            x("UPDATE tasks SET snoozes=snoozes+1 WHERE id=?", (p["task"],))
        elif t == "task.rescheduled":
            x("UPDATE tasks SET due=? WHERE id=?", (p.get("due"), p["task"]))
        elif t == "task.breadcrumb":
            x("UPDATE tasks SET breadcrumb=? WHERE id=?", (p["text"], p["task"]))
        elif t == "txn.logged":
            x("INSERT INTO transactions(id,amount_paise,merchant,category,confidence,"
              "needs_label,source,upi_ref,account,ts,note,reason) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
              (ev.id, p["amount_paise"], p.get("merchant"), p.get("category"),
               p["confidence"], int(p["needs_label"]), p["source"], p.get("upi_ref"),
               p.get("account"), p.get("when", ev.ts), p.get("note"), p.get("reason")))
        elif t == "txn.labeled":
            x("UPDATE transactions SET category=?, confidence=1.0, needs_label=0 WHERE id=?",
              (p["category"], p["txn"]))
        elif t == "merchant.learned":
            x("INSERT INTO merchants(name,category,learned) VALUES (?,?,?) "
              "ON CONFLICT(name) DO UPDATE SET category=excluded.category, learned=excluded.learned",
              (p["merchant"], p["category"], ev.ts))
        elif t == "idea.captured":
            x("INSERT INTO ideas(id,verbatim,summary,tags,created) VALUES (?,?,?,?,?)",
              (ev.id, p["verbatim"], p.get("summary"), ",".join(p.get("tags", [])), ev.ts))
        elif t == "idea.revisited":
            x("UPDATE ideas SET heat=heat+1 WHERE id=?", (p["idea"],))
        elif t == "note.captured":
            x("INSERT INTO notes(id,text,created) VALUES (?,?,?)", (ev.id, p["text"], ev.ts))
        elif t == "rule.set":
            x("INSERT INTO rules(command,actor,decision,said,created) VALUES (?,?,?,?,?) "
              "ON CONFLICT(command,actor) DO UPDATE SET decision=excluded.decision, said=excluded.said, "
              "created=excluded.created", (p["command"], p["actor"], p["decision"], p.get("said"), ev.ts))
        elif t == "rule.cleared":
            x("DELETE FROM rules WHERE command=? AND actor=?", (p["command"], p["actor"]))
        elif t == "approval.requested":
            x("INSERT INTO approvals(id,command,args,actor,source,utterance,summary,recommendation,created) "
              "VALUES (?,?,?,?,?,?,?,?,?)", (ev.id, p["command"], json.dumps(p.get("args", {})), p["actor"],
                                             p.get("source"), p.get("utterance"), p["summary"],
                                             p.get("recommendation"), ev.ts))
            self._message(ev, "assistant", "approval", f"I need your OK first: {p['summary']}.",
                          source=p.get("source"), meta={"approval": ev.id, "recommendation": p.get("recommendation")})
        elif t == "approval.resolved":
            x("UPDATE approvals SET status=?, resolved=? WHERE id=?", (p["status"], ev.ts, p["approval"]))
        elif t == "followup.scheduled":
            x("INSERT INTO followups(id,about,task,due,created) VALUES (?,?,?,?,?)",
              (ev.id, p["about"], p.get("task"), p["due"], ev.ts))
        elif t in ("followup.fired", "followup.cancelled"):
            x("UPDATE followups SET status=? WHERE id=?",
              ("done" if t == "followup.fired" else "cancelled", p["followup"]))
        elif t == "device.registered":
            x("INSERT INTO devices(id,name,platform,push_token,registered) VALUES (?,?,?,?,?) "
              "ON CONFLICT(id) DO UPDATE SET name=excluded.name, platform=excluded.platform, "
              "push_token=excluded.push_token, registered=excluded.registered, active=1",
              (p["device"], p.get("name"), p["platform"], p.get("push_token"), ev.ts))
        elif t == "device.removed":
            x("UPDATE devices SET active=0 WHERE id=?", (p["device"],))
        elif t == "call.offered":
            x("INSERT INTO calls(id,reason,direction,task,notice,status,offered) VALUES (?,?,?,?,?,?,?)",
              (p["call"], p["reason"], p.get("direction", "outgoing"), p.get("task"), p.get("notice"),
               "ringing", ev.ts))
        elif t == "call.answered":
            x("UPDATE calls SET status='answered', answered=? WHERE id=?", (ev.ts, p["call"]))
        elif t in ("call.declined", "call.missed"):
            x("UPDATE calls SET status=?, ended=? WHERE id=? AND status='ringing'",
              (t.split(".")[1], ev.ts, p["call"]))
        elif t == "call.ended":
            x("UPDATE calls SET status='ended', ended=?, duration_s=? WHERE id=?",
              (ev.ts, p.get("duration_s"), p["call"]))
            call = x("SELECT reason, answered FROM calls WHERE id=?", (p["call"],)).fetchone()
            lines = [f"{'You' if m.get('role') == 'user' else 'LifePilot'}: {m.get('text', '')}"
                     for m in p.get("transcript") or [] if m.get("text")]
            if lines or (call and call["answered"]):
                mins = round((p.get("duration_s") or 0) / 60)
                head = f"📞 Call, {mins} min" + (f": {call['reason']}" if call and call["reason"] else "")
                self._message(ev, "assistant", "call", "\n".join([head] + lines), source=f"call:{p['call']}",
                              meta={"call": p["call"], "duration_s": p.get("duration_s")})
        elif t == "call.rated":
            x("UPDATE calls SET rating=? WHERE id=?", (int(p["rating"]), p["call"]))
        elif t == "message.posted":
            self._message(ev, p.get("role", "you"), "chat", p["text"], channel=p.get("channel", "main"),
                          source=p.get("source"), meta=p.get("meta"))
        elif t == "notice.sent":
            self._message(ev, "assistant", "notice", p["text"], source=p.get("kind"),
                          meta={k: p[k] for k in ("rung", "reason", "task_id") if p.get(k) is not None})
        elif t == "routine.created":
            x("INSERT INTO routines(id,name,action,text,at,days,every_min,win_start,win_end,once,builtin,created,"
              "next_run) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
              (ev.id, p["name"], p["action"], p.get("text"), p.get("at"), p.get("days"), p.get("every_min"),
               p.get("start"), p.get("end"), p.get("once"), p.get("builtin"), ev.ts, p.get("next_run")))
        elif t == "routine.changed":
            cols = {"name": "name", "text": "text", "enabled": "enabled", "at": "at", "days": "days",
                    "every_min": "every_min", "start": "win_start", "end": "win_end", "once": "once",
                    "next_run": "next_run"}
            sets = [(cols[k], int(v) if k == "enabled" else v) for k, v in p.items() if k in cols]
            if sets:
                x(f"UPDATE routines SET {', '.join(c + '=?' for c, _ in sets)} WHERE id=?",
                  (*[v for _, v in sets], p["routine"]))
        elif t == "routine.deleted":
            x("UPDATE routines SET deleted=1, next_run=NULL WHERE id=?", (p["routine"],))
        elif t == "routine.fired":
            x("UPDATE routines SET last_run=?, next_run=?, runs=runs+?, "
              "enabled=CASE WHEN ? IS NULL THEN 0 ELSE enabled END WHERE id=?",
              (ev.ts, p.get("next_run"), 0 if p.get("missed") else 1, p.get("next_run"), p["routine"]))
        elif t == "memory.saved":
            x("INSERT INTO memories(id,text,kind,source,created) VALUES (?,?,?,?,?)",
              (ev.id, p["text"], p.get("kind", "other"), p.get("source"), ev.ts))
        elif t == "memory.changed":
            x("UPDATE memories SET text=?, kind=COALESCE(?, kind), updated=? WHERE id=?",
              (p["text"], p.get("kind"), ev.ts, p["memory"]))
        elif t == "memory.forgotten":
            x("UPDATE memories SET forgotten=? WHERE id=?", (ev.ts, p["memory"]))
        elif t == "job.created":
            x("INSERT INTO jobs(id,title,instructions,source,created) VALUES (?,?,?,?,?)",
              (ev.id, p["title"], p["instructions"], p.get("source"), ev.ts))
        elif t == "job.started":
            x("UPDATE jobs SET status='running', started=? WHERE id=?", (ev.ts, p["job"]))
        elif t in ("job.finished", "job.failed", "job.cancelled"):
            status = {"job.finished": "done", "job.failed": "failed", "job.cancelled": "cancelled"}[t]
            x("UPDATE jobs SET status=?, finished=?, summary=COALESCE(?, summary), error=? WHERE id=?",
              (status, ev.ts, p.get("summary"), p.get("error"), p["job"]))
        elif t == "output.saved":
            x("INSERT INTO outputs(id,title,body,job,created) VALUES (?,?,?,?,?)",
              (ev.id, p["title"], p["body"], p.get("job"), ev.ts))
        elif t == "prediction.made":
            x("INSERT INTO predictions(id,agent,subject,action,reason,created) VALUES (?,?,?,?,?,?)",
              (ev.id, p["agent"], p.get("subject"), p["action"], p["reason"], ev.ts))
        elif t == "prediction.graded":
            x("UPDATE predictions SET grade=?, graded=? WHERE id=?",
              (int(p["grade"]), ev.ts, p["prediction"]))
        # Unknown types (capture.received, txn.duplicate, ...) are history only.

    def _message(self, ev: Event, role: str, kind: str, text: str, *, channel: str = "main",
                 source: str | None = None, meta: dict | None = None) -> None:
        """Put one entry in the conversation thread (and its search index)."""
        self.db.execute("INSERT INTO messages(id,ts,channel,role,kind,text,source,meta) VALUES (?,?,?,?,?,?,?,?)",
                        (ev.id, ev.ts, channel, role, kind, text, source,
                         json.dumps(meta, ensure_ascii=False) if meta else None))
        if self.fts:
            self.db.execute("INSERT INTO messages_fts(rowid, text) VALUES (?,?)", (ev.id, text))

    def rebuild(self) -> int:
        """Drop every projection and replay the whole ledger. Returns events replayed."""
        with self.db:
            for table in PROJECTION_TABLES:
                self.db.execute(f"DROP TABLE IF EXISTS {table}")
            self.db.executescript(PROJECTIONS)
            self._create_fts()
            n = 0
            for ev in self.events():
                self._apply(ev)
                n += 1
            self.db.execute("INSERT INTO meta(key,value) VALUES ('projection_version',?) "
                            "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (str(PROJECTION_VERSION),))
        return n

    # ------------------------------------------------------------------ read
    def events(self, type: str | None = None, since: str | None = None) -> Iterable[Event]:
        q, args = "SELECT * FROM events WHERE 1=1", []
        if type:
            q += " AND type=?"
            args.append(type)
        if since:
            q += " AND ts>=?"
            args.append(since)
        for r in self.db.execute(q + " ORDER BY id", args):
            yield Event(r["id"], r["ts"], r["type"], r["actor"], json.loads(r["payload"]), r["cause"])

    def event(self, event_id: int) -> Event | None:
        r = self.db.execute("SELECT * FROM events WHERE id=?", (event_id,)).fetchone()
        if not r:
            return None
        return Event(r["id"], r["ts"], r["type"], r["actor"], json.loads(r["payload"]), r["cause"])

    def query(self, sql: str, *args: Any) -> list[sqlite3.Row]:
        return self.db.execute(sql, args).fetchall()

    def one(self, sql: str, *args: Any) -> sqlite3.Row | None:
        return self.db.execute(sql, args).fetchone()

    # ------------------------------------------------------- money helpers
    def find_duplicate_txn(self, amount_paise: int, upi_ref: str | None,
                           account: str | None, when: datetime) -> sqlite3.Row | None:
        """The dedupe rule: same UPI reference = same payment. With no reference,
        the same amount from the same account within three minutes."""
        if upi_ref:
            return self.one("SELECT * FROM transactions WHERE upi_ref=?", upi_ref)
        if account:
            lo = (when - timedelta(minutes=3)).isoformat(timespec="seconds")
            hi = (when + timedelta(minutes=3)).isoformat(timespec="seconds")
            return self.one(
                "SELECT * FROM transactions WHERE amount_paise=? AND account=? AND ts BETWEEN ? AND ?",
                amount_paise, account, lo, hi)
        return None

    def search(self, query: str, limit: int = 10) -> list[dict[str, Any]]:
        """Everything said or saved that matches all the words: the thread first, then tasks, ideas, notes."""
        ws = words(query)[:8]
        if not ws:
            return []
        hits: list[dict[str, Any]] = []
        if self.fts:
            expr = " ".join('"' + w.replace('"', '""') + '"*' for w in ws)
            rows = self.query("SELECT m.id, m.ts, m.kind, m.role, m.text FROM messages_fts f "
                              "JOIN messages m ON m.id = f.rowid WHERE messages_fts MATCH ? ORDER BY rank LIMIT ?",
                              expr, limit)
        else:
            like = " AND ".join("lower(text) LIKE ?" for _ in ws)
            rows = self.query(f"SELECT id, ts, kind, role, text FROM messages WHERE {like} ORDER BY id DESC LIMIT ?",
                              *[f"%{w}%" for w in ws], limit)
        thread = [{"kind": r["kind"], "id": r["id"], "ts": r["ts"], "role": r["role"], "text": r["text"]} for r in rows]
        for kind, sql in (("task", "SELECT id, created AS ts, title || COALESCE(' (' || status || ')', '') AS text "
                                   "FROM tasks WHERE {w} ORDER BY id DESC LIMIT ?"),
                          ("idea", "SELECT id, created AS ts, verbatim AS text FROM ideas WHERE {w} "
                                   "ORDER BY id DESC LIMIT ?"),
                          ("note", "SELECT id, created AS ts, text FROM notes WHERE {w} ORDER BY id DESC LIMIT ?"),
                          ("output", "SELECT id, created AS ts, title || ': ' || substr(body, 1, 300) AS text "
                                     "FROM outputs WHERE {w} ORDER BY id DESC LIMIT ?"),
                          ("memory", "SELECT id, created AS ts, text FROM memories WHERE forgotten IS NULL AND {w} "
                                     "ORDER BY id DESC LIMIT ?"),
                          ("payment", "SELECT id, ts, COALESCE(merchant, '') || ' ' || COALESCE(note, '') || ' ₹' || "
                                      "printf('%.2f', amount_paise / 100.0) AS text FROM transactions WHERE {w} "
                                      "ORDER BY id DESC LIMIT ?")):
            col = {"task": "lower(title || ' ' || COALESCE(raw, ''))", "idea": "lower(verbatim)",
                   "note": "lower(text)", "memory": "lower(text)", "output": "lower(title || ' ' || body)",
                   "payment": "lower(COALESCE(merchant, '') || ' ' || COALESCE(note, '') || ' ' || "
                              "COALESCE(category, ''))"}[kind]
            cond = " AND ".join(f"{col} LIKE ?" for _ in ws)
            for r in self.query(sql.format(w=cond), *[f"%{w}%" for w in ws], limit):
                hits.append({"kind": kind, "id": r["id"], "ts": r["ts"], "role": None, "text": r["text"]})
        hits.sort(key=lambda h: h["ts"], reverse=True)
        saved = hits[:max(limit // 2, limit - len(thread))]       # newest saved things, half the room at least
        return thread[:limit - len(saved)] + saved

    def merchant_category(self, merchant: str) -> str | None:
        r = self.one("SELECT category FROM merchants WHERE name=?", normalise_merchant(merchant))
        return r["category"] if r else None


def normalise_merchant(name: str) -> str:
    return " ".join(name.lower().replace(".", " ").split())
