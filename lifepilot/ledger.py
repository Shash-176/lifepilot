"""The life ledger: one append-only event log that every agent reads and writes.

Every change is an event first. The other tables (tasks, transactions, ideas, ...)
are *projections*: a convenient current view built by replaying events. They can be
dropped and rebuilt at any time with `Ledger.rebuild()`, which is what makes
explanations, undo and cross-agent insights cheap.
"""
from __future__ import annotations

import contextlib
import json
import re
import sqlite3
import threading
import zlib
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
    timebox_min INTEGER,             -- current session's timebox, NULL when not running
    fixed INTEGER NOT NULL DEFAULT 0,    -- 1: it happens at that time (a class), 0: it's to be done by then
    touched TEXT,                    -- when you last added, moved or paused it, so you know about it
    snoozed_until TEXT               -- "not now": what LifePilot says about it waits until then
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
    reason TEXT,
    day_only INTEGER NOT NULL DEFAULT 0,   -- the source gave a date without a time
    seen_in TEXT NOT NULL DEFAULT '[]',    -- JSON: which feeds reported it (manual, sms, statement:<account>)
    maybe_of INTEGER,                      -- might be the same payment as this one; you decide
    excluded TEXT,                         -- why it doesn't count as spending, e.g. a transfer to yourself
    import_id INTEGER                      -- the statement.imported event it came from
);
CREATE INDEX IF NOT EXISTS transactions_ts ON transactions(ts);
CREATE INDEX IF NOT EXISTS transactions_amount ON transactions(amount_paise);
CREATE TABLE IF NOT EXISTS txn_keys (      -- statement rows already imported, so a file can be imported again
    key TEXT PRIMARY KEY,
    txn INTEGER NOT NULL,
    import_id INTEGER
);
CREATE TABLE IF NOT EXISTS income (
    id INTEGER PRIMARY KEY,
    amount_paise INTEGER NOT NULL,
    payer TEXT,
    source TEXT NOT NULL,
    upi_ref TEXT UNIQUE,
    account TEXT,
    ts TEXT NOT NULL,
    note TEXT,
    key TEXT UNIQUE,
    import_id INTEGER
);
CREATE TABLE IF NOT EXISTS statements (
    id INTEGER PRIMARY KEY,                -- = id of the statement.imported event
    name TEXT NOT NULL,
    account TEXT,
    ts TEXT NOT NULL,
    undone TEXT
);
CREATE TABLE IF NOT EXISTS budgets (
    category TEXT PRIMARY KEY,             -- a category, or "everything"
    monthly_paise INTEGER NOT NULL,
    created TEXT NOT NULL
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
    rating INTEGER,                  -- 1 worth it, 0 not worth it, NULL not rated
    tries INTEGER NOT NULL DEFAULT 1,    -- 2: the second ring for the same thing
    followed TEXT                    -- what came after a missed call: again | note | moot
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
    error TEXT,
    agent TEXT                       -- the other agent that has it, or NULL when LifePilot does it itself
);
CREATE TABLE IF NOT EXISTS connections (
    id TEXT PRIMARY KEY,             -- short name, e.g. notion
    kind TEXT NOT NULL,              -- app | agent
    name TEXT NOT NULL,
    url TEXT NOT NULL DEFAULT '',
    about TEXT NOT NULL DEFAULT '',  -- what it's good for
    sign_in TEXT NOT NULL,           -- oauth | key | none | auto (not known yet). Never the sign-in itself
    header TEXT NOT NULL DEFAULT '', -- where its key goes, if not the usual place
    how TEXT NOT NULL DEFAULT '',    -- agents: claude | codex | antigravity | a2a | program
    program TEXT NOT NULL DEFAULT '',
    args TEXT NOT NULL DEFAULT '[]',
    source TEXT NOT NULL,            -- catalogue | registry | address | file
    mode TEXT NOT NULL DEFAULT 'auto',   -- auto | ask | read
    enabled INTEGER NOT NULL DEFAULT 1,
    created TEXT NOT NULL,
    removed TEXT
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

PROJECTION_VERSION = 12  # bump when _apply changes; old views are rebuilt from the ledger
# A changed table rebuilds by itself, so two branches can't both claim the same version number.
PROJECTION_STAMP = f"{PROJECTION_VERSION}.{zlib.crc32(PROJECTIONS.encode()):08x}"

PROJECTION_TABLES = ("tasks", "transactions", "merchants", "ideas", "notes", "followups", "devices", "calls",
                     "rules", "approvals", "predictions", "messages", "messages_fts", "routines", "memories",
                     "jobs", "outputs", "txn_keys", "income", "statements", "budgets", "connections")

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
        self.path = None if str(path) == ":memory:" else Path(path)
        if self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        # One connection for every thread (apps and other agents work on their own). The lock keeps a write, or a
        # whole batch of them, in one piece, and is what makes sharing the connection safe.
        self.db = sqlite3.connect(str(path), check_same_thread=False)
        self._lock = threading.RLock()
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(SCHEMA)
        self.db.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)")
        self.fts = True
        self._batching = False
        row = self.db.execute("SELECT value FROM meta WHERE key='projection_version'").fetchone()
        if row is None or row[0] != PROJECTION_STAMP:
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
    @contextlib.contextmanager
    def batch(self):
        """Record many events as one: fast, and if anything fails none of them happened."""
        with self._lock:
            if self._batching:
                yield
                return
            self._batching = True
            try:
                with self.db:
                    yield
            finally:
                self._batching = False

    def record(self, type: str, actor: str, payload: dict[str, Any], *,
               ts: datetime | str, cause: int | None = None) -> int:
        """Append one event and update the projections. Returns the event id."""
        ts_s = ts.isoformat(timespec="seconds") if isinstance(ts, datetime) else ts
        with self._lock, contextlib.nullcontext() if self._batching else self.db:
            cur = self.db.execute(
                "INSERT INTO events(ts, type, actor, payload, cause) VALUES (?,?,?,?,?)",
                (ts_s, type, actor, json.dumps(payload, ensure_ascii=False), cause),
            )
            ev = Event(cur.lastrowid, ts_s, type, actor, payload, cause)
            self._apply(ev)
        return ev.id

    def keep(self, key: str, value: Any | None) -> None:
        """Hold on to something for a while that isn't part of the log. None lets go of it."""
        with self._lock, contextlib.nullcontext() if self._batching else self.db:
            if value is None:
                self.db.execute("DELETE FROM meta WHERE key=?", (f"kept:{key}",))
            else:
                self.db.execute("INSERT INTO meta(key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                                (f"kept:{key}", json.dumps(value, ensure_ascii=False)))

    def kept(self, key: str) -> Any | None:
        row = self.one("SELECT value FROM meta WHERE key=?", f"kept:{key}")
        return json.loads(row["value"]) if row else None

    # ----------------------------------------------------------- projections
    def _apply(self, ev: Event) -> None:
        p, x = ev.payload, self.db.execute
        t = ev.type
        if t == "task.created":
            x("INSERT INTO tasks(id,title,priority,due,est_min,reason,raw,created,kind,fixed,touched) "
              "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
              (ev.id, p["title"], p["priority"], p.get("due"), p["est_min"],
               p.get("reason"), p.get("raw"), ev.ts, p.get("kind"), int(p.get("fixed", False)), ev.ts))
        elif t == "task.started":
            x("UPDATE tasks SET started=?, timebox_min=? WHERE id=?",
              (ev.ts, p.get("timebox_min"), p["task"]))
        elif t == "task.paused":
            x("UPDATE tasks SET started=NULL, timebox_min=NULL, worked_min=worked_min+?, touched=? WHERE id=?",
              (p.get("session_min", 0), ev.ts, p["task"]))
        elif t == "task.extended":
            x("UPDATE tasks SET timebox_min=timebox_min+? WHERE id=?", (p["minutes"], p["task"]))
        elif t == "task.completed":
            x("UPDATE tasks SET status='done', finished=?, actual_min=?, started=NULL, timebox_min=NULL, "
              "worked_min=worked_min+? WHERE id=?",
              (ev.ts, p.get("actual_min"), p.get("session_min", 0), p["task"]))
        elif t == "task.dropped":
            x("UPDATE tasks SET status='dropped', finished=?, started=NULL, timebox_min=NULL WHERE id=?",
              (ev.ts, p["task"]))
        elif t == "task.reopened":
            x("UPDATE tasks SET status='open', finished=NULL, actual_min=NULL, touched=? WHERE id=?", (ev.ts, p["task"]))
        elif t == "task.snoozed":
            until = datetime.fromisoformat(ev.ts) + timedelta(minutes=p.get("minutes", 0))
            x("UPDATE tasks SET snoozes=snoozes+1, snoozed_until=? WHERE id=?",
              (until.isoformat(timespec="seconds"), p["task"]))
        elif t == "task.rescheduled":
            x("UPDATE tasks SET due=?, touched=?, snoozed_until=NULL WHERE id=?", (p.get("due"), ev.ts, p["task"]))
        elif t == "task.breadcrumb":
            x("UPDATE tasks SET breadcrumb=? WHERE id=?", (p["text"], p["task"]))
        elif t == "txn.logged":
            x("INSERT INTO transactions(id,amount_paise,merchant,category,confidence,"
              "needs_label,source,upi_ref,account,ts,note,reason,day_only,seen_in,maybe_of,import_id) "
              "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
              (ev.id, p["amount_paise"], p.get("merchant"), p.get("category"),
               p["confidence"], int(p["needs_label"]), p["source"], p.get("upi_ref"),
               p.get("account"), p.get("when", ev.ts), p.get("note"), p.get("reason"), int(p.get("day_only", False)),
               json.dumps([feed_family(p["source"])]), p.get("maybe_of"), p.get("import")))
            self._txn_key(p, ev.id)
        elif t == "txn.duplicate":       # another feed reported a payment we have: keep what it adds
            self._txn_seen(p["of"], [feed_family(p.get("source") or "")], p.get("upi_ref"), p.get("account"),
                           p.get("merchant"))
            self._txn_key(p, p["of"])
        elif t == "txn.excluded":
            x("UPDATE transactions SET excluded=? WHERE id=?", (p["reason"], p["txn"]))
        elif t == "txn.included":
            x("UPDATE transactions SET excluded=NULL WHERE id=?", (p["txn"],))
        elif t == "txn.distinct":
            x("UPDATE transactions SET maybe_of=NULL WHERE id=?", (p["txn"],))
        elif t == "txn.merged":
            gone = x("SELECT * FROM transactions WHERE id=?", (p["txn"],)).fetchone()
            x("UPDATE transactions SET excluded='duplicate', maybe_of=NULL, needs_label=0, upi_ref=NULL WHERE id=?",
              (p["txn"],))
            self._txn_seen(p["of"], json.loads(gone["seen_in"]), gone["upi_ref"], gone["account"], gone["merchant"])
            x("UPDATE txn_keys SET txn=? WHERE txn=?", (p["of"], p["txn"]))
        elif t == "income.logged":
            x("INSERT INTO income(id,amount_paise,payer,source,upi_ref,account,ts,note,key,import_id) "
              "VALUES (?,?,?,?,?,?,?,?,?,?)",
              (ev.id, p["amount_paise"], p.get("from"), p["source"], p.get("upi_ref"), p.get("account"),
               p["when"], p.get("note"), p.get("key"), p.get("import")))
        elif t == "statement.imported":
            x("INSERT INTO statements(id,name,account,ts) VALUES (?,?,?,?)",
              (ev.id, p["name"], p.get("account"), ev.ts))
        elif t == "statement.undone":
            x("UPDATE statements SET undone=? WHERE id=?", (ev.ts, p["import"]))
            x("DELETE FROM txn_keys WHERE import_id=?", (p["import"],))
            x("DELETE FROM income WHERE import_id=?", (p["import"],))
            x("DELETE FROM transactions WHERE import_id=? AND json_array_length(seen_in)=1", (p["import"],))
            x("UPDATE transactions SET maybe_of=NULL WHERE maybe_of IS NOT NULL "
              "AND maybe_of NOT IN (SELECT id FROM transactions)")
        elif t == "budget.set":
            x("INSERT INTO budgets(category,monthly_paise,created) VALUES (?,?,?) ON CONFLICT(category) "
              "DO UPDATE SET monthly_paise=excluded.monthly_paise, created=excluded.created",
              (p["category"], p["monthly_paise"], ev.ts))
        elif t == "budget.cleared":
            x("DELETE FROM budgets WHERE category=?", (p["category"],))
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
            x("INSERT INTO calls(id,reason,direction,task,notice,status,offered,tries) VALUES (?,?,?,?,?,?,?,?)",
              (p["call"], p["reason"], p.get("direction", "outgoing"), p.get("task"), p.get("notice"),
               "ringing", ev.ts, p.get("tries", 1)))
        elif t == "call.answered":
            x("UPDATE calls SET status='answered', answered=? WHERE id=?", (ev.ts, p["call"]))
        elif t in ("call.declined", "call.missed"):       # missed after it was answered: the line never came up
            x("UPDATE calls SET status=?, ended=? WHERE id=? AND (status='ringing' OR ? AND status='answered')",
              (t.split(".")[1], ev.ts, p["call"], bool(p.get("broke"))))
        elif t == "call.ended":
            x("UPDATE calls SET status='ended', ended=?, duration_s=? WHERE id=?",
              (ev.ts, p.get("duration_s"), p["call"]))
            call = x("SELECT reason, answered FROM calls WHERE id=?", (p["call"],)).fetchone()
            said = [m for m in p.get("transcript") or [] if m.get("text")]
            who = {"user": "You: ", "did": "✓ "}
            lines = [f"{who.get(m.get('role'), 'LifePilot: ')}{m['text']}" for m in said]
            secs = p.get("duration_s") or 0
            length = f"{round(secs / 60)} min" if secs >= 60 else "under a minute"
            if call and call["reason"] == "you called":     # a talk you started: only worth keeping if it had words
                head = f"🎙 Talk, {length}"
                keep = any(m.get("role") in ("user", "did") for m in said)
            else:
                head = f"📞 Call, {length}" + (f": {call['reason']}" if call and call["reason"] else "")
                keep = bool(lines or call and call["answered"])
            if keep:
                self._message(ev, "assistant", "call", "\n".join([head, *lines]), source=f"call:{p['call']}",
                              meta={"call": p["call"], "duration_s": p.get("duration_s")}
                              | ({"others": True} if p.get("others") else {}))
        elif t == "call.followed":
            x("UPDATE calls SET followed=? WHERE id=?", (p["how"], p["call"]))
        elif t == "call.rated":
            x("UPDATE calls SET rating=? WHERE id=?", (int(p["rating"]), p["call"]))
        elif t == "message.posted":
            self._message(ev, p.get("role", "you"), "chat", p["text"], channel=p.get("channel", "main"),
                          source=p.get("source"), meta=p.get("meta"))
        elif t == "notice.sent":
            self._message(ev, "assistant", "notice", p["text"], source=p.get("kind"),
                          meta={k: p[k] for k in ("rung", "reason", "task_id") if p.get(k) is not None}
                          | ({"others": True} if p.get("others") else {}))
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
            x("INSERT INTO jobs(id,title,instructions,source,created,agent) VALUES (?,?,?,?,?,?)",
              (ev.id, p["title"], p["instructions"], p.get("source"), ev.ts, p.get("agent")))
        elif t == "job.started":
            x("UPDATE jobs SET status='running', started=? WHERE id=?", (ev.ts, p["job"]))
        elif t in ("job.finished", "job.failed", "job.cancelled"):
            status = {"job.finished": "done", "job.failed": "failed", "job.cancelled": "cancelled"}[t]
            x("UPDATE jobs SET status=?, finished=?, summary=COALESCE(?, summary), error=? WHERE id=?",
              (status, ev.ts, p.get("summary"), p.get("error"), p["job"]))
        elif t == "connection.added":
            x("INSERT OR REPLACE INTO connections(id,kind,name,url,about,sign_in,header,how,program,args,source,mode,"
              "created) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
              (p["id"], p["kind"], p["name"], p.get("url", ""), p.get("about", ""), p.get("sign_in", "none"),
               p.get("header", ""), p.get("how", ""), p.get("program", ""), json.dumps(p.get("args", [])),
               p.get("source", "address"), p.get("mode", "auto"), ev.ts))
        elif t == "connection.changed":
            for col in ("name", "about", "mode", "enabled", "sign_in"):
                if col in p:
                    x(f"UPDATE connections SET {col}=? WHERE id=?",
                      (int(p[col]) if col == "enabled" else p[col], p["id"]))
        elif t == "connection.removed":
            x("UPDATE connections SET removed=? WHERE id=?", (ev.ts, p["id"]))
        elif t == "output.saved":
            x("INSERT INTO outputs(id,title,body,job,created) VALUES (?,?,?,?,?)",
              (ev.id, p["title"], p["body"], p.get("job"), ev.ts))
        elif t == "prediction.made":
            x("INSERT INTO predictions(id,agent,subject,action,reason,created) VALUES (?,?,?,?,?,?)",
              (ev.id, p["agent"], p.get("subject"), p["action"], p["reason"], ev.ts))
        elif t == "prediction.graded":
            x("UPDATE predictions SET grade=?, graded=? WHERE id=?",
              (int(p["grade"]), ev.ts, p["prediction"]))
        # Unknown types (capture.received, budget.alerted, ...) are history only.

    def _txn_key(self, p: dict[str, Any], txn: int) -> None:
        if p.get("key"):
            self.db.execute("INSERT OR IGNORE INTO txn_keys(key,txn,import_id) VALUES (?,?,?)",
                            (p["key"], txn, p.get("import")))

    def _txn_seen(self, txn: int, families: list[str], upi_ref: str | None, account: str | None,
                  merchant: str | None) -> None:
        """Another feed reported this payment too: remember which, and fill in what was missing."""
        row = self.db.execute("SELECT seen_in FROM transactions WHERE id=?", (txn,)).fetchone()
        if row:
            seen = list(dict.fromkeys(json.loads(row["seen_in"]) + families))
            self.db.execute("UPDATE transactions SET seen_in=?, upi_ref=COALESCE(upi_ref, ?), "
                            "account=COALESCE(account, ?), merchant=COALESCE(merchant, ?) WHERE id=?",
                            (json.dumps(seen), upi_ref, account, merchant, txn))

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
        with self._lock, self.db:
            for table in PROJECTION_TABLES:
                self.db.execute(f"DROP TABLE IF EXISTS {table}")
            self.db.executescript(PROJECTIONS)
            self._create_fts()
            n = 0
            for ev in self.events():
                self._apply(ev)
                n += 1
            self.db.execute("INSERT INTO meta(key,value) VALUES ('projection_version',?) "
                            "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (PROJECTION_STAMP,))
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
        r = self.one("SELECT * FROM events WHERE id=?", event_id)
        if not r:
            return None
        return Event(r["id"], r["ts"], r["type"], r["actor"], json.loads(r["payload"]), r["cause"])

    def query(self, sql: str, *args: Any) -> list[sqlite3.Row]:
        with self._lock:
            return self.db.execute(sql, args).fetchall()

    def one(self, sql: str, *args: Any) -> sqlite3.Row | None:
        with self._lock:
            return self.db.execute(sql, args).fetchone()

    # ------------------------------------------------------- money helpers
    def find_duplicate_txn(self, amount_paise: int, upi_ref: str | None, account: str | None, when: datetime, *,
                           merchant: str | None = None, source: str = "", day_only: bool = False,
                           key: str | None = None) -> tuple[sqlite3.Row | None, bool]:
        """The payment this one repeats, if any, and whether that's certain.

        Certain: the same statement row, the same UPI reference, the same amount from the same account
        within three minutes, or the same amount to the same place around the same time from another
        feed. Uncertain: the same, but the names differ or are missing. Each feed reports a payment
        once, so two equal payments in one feed are two payments.
        """
        if key:
            row = self.one("SELECT t.* FROM txn_keys k JOIN transactions t ON t.id=k.txn WHERE k.key=?", key)
            if row:
                return row, True
        if upi_ref:
            row = self.one("SELECT * FROM transactions WHERE upi_ref=?", upi_ref)
            if row:
                return row, True
        family = feed_family(source)
        lo, hi = (when - timedelta(days=2)).isoformat()[:10], (when + timedelta(days=3)).isoformat()[:10]
        maybe = None
        for t in self.query("SELECT * FROM transactions WHERE amount_paise=? AND ts>=? AND ts<? "
                            "AND (excluded IS NULL OR excluded<>'duplicate') ORDER BY id", amount_paise, lo, hi):
            if upi_ref and t["upi_ref"]:
                continue                     # two references, two payments
            at = datetime.fromisoformat(t["ts"])
            vague = day_only or bool(t["day_only"])
            if account and t["account"] == account and not vague and abs(at - when) <= timedelta(minutes=3):
                return t, True
            if family in json.loads(t["seen_in"]) or _other_account(account, t["account"]):
                continue
            manual = "manual" in (family, feed_family(t["source"]))
            days = abs((at.date() - when.date()).days)
            if not (days <= 1 if vague else days == 0 if manual else abs(at - when) <= timedelta(minutes=10)):
                continue
            if merchant and t["merchant"]:
                if same_merchant(merchant, t["merchant"]):
                    return t, True
                if not manual:
                    continue
            maybe = maybe or t
        return maybe, False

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


def feed_family(source: str) -> str:
    """Which feed a payment came from: manual (you said it), sms, or statement:<account>."""
    return source if source == "sms" or source.startswith("statement:") else "manual"


def _other_account(a: str | None, b: str | None) -> bool:
    """True when both end in digits (a card or account number) and the numbers differ."""
    x, y = (re.search(r"(\d{3,})$", v or "") for v in (a, b))
    return bool(x and y and x.group(1)[-3:] != y.group(1)[-3:])


def same_merchant(a: str, b: str) -> bool:
    """Sharma Kirana and SHARMA KIRANA STORE are the same place; so are Swiggy and Swiggylimited."""
    x, y = ({w for w in words(v) if len(w) >= 3} for v in (a, b))
    if x & y:
        return True
    p, q = (re.sub(r"[^\w]", "", v.lower()) for v in (a, b))
    return min(len(p), len(q)) >= 4 and (p.startswith(q) or q.startswith(p))


def normalise_merchant(name: str) -> str:
    return " ".join(name.lower().replace(".", " ").split())
