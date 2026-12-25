"""Rules and approvals: what the assistant may do on its own, what it must ask about, and what it never does.

Every typed command passes through `Policy.decide` before it runs. The decision comes from,
in order:

1. **Hard limits** in code that no rule can lift: LifePilot never moves money.
2. **Your standing rules** (`rules` table), set in the app or by saying so on a call
   ("from now on, you can mark tasks done without asking").
3. **Defaults** below: you can do anything yourself (dropping a task still asks you to confirm);
   the assistant does everyday things, and asks before marking work done or dropping it.

"Ask" means different things depending on whether you are there. In a live conversation
(a call, the app, Telegram, the command line) the assistant asks you there and then, and runs the
command once you say yes. When nobody is talking to it (a background sweep or routine), it leaves
an approval card with a recommendation instead, and nothing happens until you answer it.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:  # pragma: no cover
    from .commands import Commands, Spec

DECISIONS = ("do", "ask", "never")
ACTORS = ("you", "assistant")

# Things LifePilot never does, whatever a rule or a model says. Money is only ever recorded.
HARD_NEVER = frozenset({"send_money", "transfer_money", "pay", "make_payment", "pay_bill", "trade"})

# The assistant asks before these; you are asked to confirm the destructive ones yourself.
ASSISTANT_ASKS = frozenset({"complete_task", "drop_task", "set_rule"})

# Doors where a person is present and can say yes on the spot.
LIVE_SOURCES = frozenset({"app", "telegram", "cli", "api", "web", "voice"})

APPROVAL_TTL = timedelta(hours=24)


def actor_class(actor: str) -> str:
    return "you" if actor in ("user", "you") else "assistant"


def is_live(source: str | None) -> bool:
    if not source:
        return False
    return source in LIVE_SOURCES or source.split(":", 1)[0] in ("call", "chat")


class Policy:
    def __init__(self, commands: "Commands"):
        self.commands = commands
        self.lp = commands.lp

    # ----------------------------------------------------------- deciding
    def default(self, spec: "Spec", who: str) -> str:
        if not spec.writes:
            return "do"
        if who == "you":
            return "ask" if spec.destructive else "do"
        return "ask" if (spec.destructive or spec.name in ASSISTANT_ASKS) else "do"

    def rule(self, command: str, who: str) -> str | None:
        row = self.lp.ledger.one("SELECT decision FROM rules WHERE command=? AND actor=?", command, who) \
            or self.lp.ledger.one("SELECT decision FROM rules WHERE command='*' AND actor=?", who)
        return row["decision"] if row else None

    def decide(self, spec: "Spec", actor: str) -> str:
        if spec.name in HARD_NEVER or spec.moves_money:
            return "never"
        who = actor_class(actor)
        decided = self.rule(spec.name, who) or self.default(spec, who)
        # A destructive command always gets a yes from you first, even with a "do" rule.
        if spec.destructive and decided == "do":
            return "ask"
        return decided

    def table(self) -> list[dict[str, Any]]:
        """Every command with what happens for you and for the assistant, and whether a rule set it."""
        out = []
        for spec in self.commands.specs.values():
            if spec.hidden:
                continue
            row = {"command": spec.name, "description": spec.description, "writes": spec.writes}
            for who in ACTORS:
                row[who] = self.decide(spec, "user" if who == "you" else "assistant")
                row[f"{who}_rule"] = self.rule(spec.name, who) is not None
            out.append(row)
        return out

    # ------------------------------------------------------------- rules
    def set_rule(self, command: str, who: str, decision: str, *, said: str | None = None,
                 actor: str = "user", cause: int | None = None, now: datetime | None = None) -> int:
        if command != "*" and (command not in self.commands.specs or self.commands.specs[command].hidden):
            raise ValueError(f"unknown command {command!r}")
        if who not in ACTORS or decision not in DECISIONS:
            raise ValueError("who is you or assistant; decision is do, ask or never")
        return self.lp.ledger.record("rule.set", actor, {"command": command, "actor": who,
                                                          "decision": decision, "said": said},
                                     ts=now or self.lp.now(), cause=cause)

    def clear_rule(self, command: str, who: str, *, actor: str = "user", now: datetime | None = None) -> int:
        return self.lp.ledger.record("rule.cleared", actor, {"command": command, "actor": who},
                                     ts=now or self.lp.now())

    # --------------------------------------------------------- approvals
    def request(self, spec: "Spec", args: dict[str, Any], *, actor: str, source: str | None,
                utterance: str | None, now: datetime) -> int:
        summary = self.commands.describe(spec, args)
        rec = ("check it first: it reaches other people or deletes something" if spec.hidden
               else "deny: this can't be undone easily" if spec.destructive
               else "allow: it's an everyday change and easy to undo")
        return self.lp.ledger.record("approval.requested", actor, {
            "command": spec.name, "args": args, "actor": actor, "source": source,
            "utterance": utterance, "summary": summary, "recommendation": rec}, ts=now)

    def expire(self, now: datetime | None = None) -> None:
        now = now or self.lp.now()
        cutoff = (now - APPROVAL_TTL).isoformat()
        for row in self.lp.ledger.query("SELECT id, created, args FROM approvals WHERE status='pending'"):
            task = json.loads(row["args"]).get("task_id")
            stale = task is not None and not self.lp.ledger.one(
                "SELECT 1 FROM tasks WHERE id=? AND status='open'", task)
            if row["created"] < cutoff or stale:
                self.lp.ledger.record("approval.resolved", "system", {
                    "approval": row["id"], "status": "expired",
                    "why": "the task is already closed" if stale else "nobody answered in time"}, ts=now, cause=row["id"])

    def pending(self, now: datetime | None = None) -> list[dict[str, Any]]:
        self.expire(now)
        rows = self.lp.ledger.query("SELECT * FROM approvals WHERE status='pending' ORDER BY created")
        return [dict(r) | {"args": json.loads(r["args"])} for r in rows]

    @staticmethod
    def can_always(spec: "Spec | None") -> bool:
        """Whether "from now on" is on offer. Never for what can't be undone, nor for one exact step in an app."""
        return spec is not None and not spec.destructive and not spec.hidden

    def _why_expired(self, approval_id: int) -> str:
        row = self.lp.ledger.one("SELECT payload FROM events WHERE type='approval.resolved' AND "
                                 "json_extract(payload, '$.approval')=? ORDER BY id DESC LIMIT 1", approval_id)
        return "task" if row and "task" in json.loads(row["payload"]).get("why", "") else "time"

    def resolve(self, approval_id: int, answer: str, *, now: datetime | None = None):
        """answer: allow_once | always | deny. Returns the command's Result when it ran, else None."""
        from .commands import Result
        now = now or self.lp.now()
        self.expire(now)
        row = self.lp.ledger.one("SELECT * FROM approvals WHERE id=?", approval_id)
        if row is None:
            raise LookupError(f"no approval {approval_id}")
        if row["status"] != "pending":
            raise ValueError("that one is already answered" if row["status"] in ("allowed", "denied")
                             else "that one has expired" + (", the task is already closed"
                                                            if self._why_expired(approval_id) == "task" else ""))
        if answer not in ("allow_once", "always", "deny"):
            raise ValueError("answer is allow_once, always or deny")
        status = "denied" if answer == "deny" else "allowed"
        self.lp.ledger.record("approval.resolved", "user", {"approval": approval_id, "status": status,
                                                            "answer": answer}, ts=now, cause=approval_id)
        if answer == "deny":
            return Result(True, "Okay, I won't.")
        if answer == "always":
            spec = self.commands.specs[row["command"]]
            if self.can_always(spec):
                self.set_rule(row["command"], actor_class(row["actor"]), "do", actor="user",
                              cause=approval_id, now=now)
        return self.commands.execute(row["command"], json.loads(row["args"]), actor=row["actor"],
                                     source=f"approval:{approval_id}", utterance=row["utterance"], now=now)
