"""How careful to be with one tool of a connected app.

Four answers, and the strictest reason wins:

* `read`: looks something up. Runs straight away.
* `change`: adds or edits something of yours, the kind of thing you just asked for. Runs, and you hear what it did.
* `ask`: deletes, or reaches other people (sends, posts, shares, invites), or isn't clear. You're asked first.
* `never`: moves money. LifePilot refuses, whatever the app offers.

Apps describe their tools with hints ("read only", "destructive"). A hint can make LifePilot more careful but never
less: a tool called `delete_page` that claims to be read-only is still a delete.
"""
from __future__ import annotations

import re
from typing import Any

READ, CHANGE, ASK, NEVER = "read", "change", "ask", "never"

# What a connection may do. "auto" follows the table above.
MODES = {"auto": "Look things up, and add or change your own things. Ask before sending, sharing or deleting.",
         "ask": "Look things up. Ask before any change.",
         "read": "Only look things up."}

READS = frozenset("""get list search fetch read find query view show lookup look retrieve describe check count
    summarize summarise analyze analyse compare browse explain whoami status history overview preview ask
    discover resolve validate calculate""".split())
CHANGES = frozenset("""create add update edit append insert set move complete uncomplete reopen rename tag label
    star unstar pin unpin mark duplicate copy save schedule reschedule log start stop play pause resume skip next
    previous queue enqueue write make generate draft upload import turn toggle adjust patch put""".split())
ASKS = frozenset("""delete remove clear purge archive trash replace overwrite reset revoke cancel send post publish
    share invite reply comment email message dm sms notify forward submit merge deploy run execute grant approve
    reject book reserve call dial tweet broadcast unshare transfer close destroy erase drop disable commit push
    respond rsvp accept decline""".split())
MONEY = frozenset("""pay payment payments payout payouts purchase buy checkout refund refunds withdraw withdrawal
    deposit donate donation tip bet wager trade invest charge remit money funds upi""".split())
_ORDERING = frozenset("place create submit confirm make".split())
# Even in a tool that starts by looking ("find_and_delete"), these are never harmless.
_ALWAYS_ASK = frozenset("delete remove purge overwrite erase destroy send revoke".split())
# Who can see or use something: changing it is like sharing.
_ACCESS = frozenset("""password permission permissions role roles member members access visibility owner webhook
    webhooks token secret credential credentials billing subscription collaborator collaborators""".split())


def words(name: str) -> list[str]:
    """notion-update-page, createIssue and API-post-page as lists of lowercase words."""
    name = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", name)
    return [w for w in re.split(r"[^a-z0-9]+", name.lower()) if w]


def risk(name: str, hints: dict[str, Any] | None = None, *, mode: str = "auto") -> str:
    """read | change | ask | never for a tool, given how this connection is set up."""
    level = _level(words(name), hints or {})
    if level in (READ, NEVER):
        return level
    if mode == "read":
        return NEVER
    return ASK if mode == "ask" else level


def _level(ws: list[str], hints: dict[str, Any]) -> str:
    verbs = [w for w in ws if w in READS or w in CHANGES or w in ASKS]
    first = verbs[0] if verbs else ""
    looks = first in READS
    if not looks and (MONEY & set(ws) or (_ORDERING & set(ws) and {"order", "orders"} & set(ws))):
        return NEVER
    if _ALWAYS_ASK & set(ws) or (not looks and (any(w in ASKS for w in verbs) or _ACCESS & set(ws))):
        return ASK
    if looks:
        return ASK if hints.get("destructive") else READ
    if first in CHANGES:
        return ASK if hints.get("destructive") else CHANGE
    # No verb we know. A read-only hint is enough to look; otherwise ask.
    if hints.get("read_only") and not hints.get("destructive"):
        return READ
    return ASK
