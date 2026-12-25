"""A copy of everything LifePilot knows, made once a day and kept for a week, for the day the original breaks.

The heartbeat makes it at night or, when the computer slept then, as soon as it's awake again. The copies are in `backups`,
next to the ledger. docs/deploy.md says how to go back to one.
"""
from __future__ import annotations

import contextlib
import errno
import logging
import re
import shutil
import sqlite3
import threading
import time
from datetime import date, datetime, timedelta
from pathlib import Path

log = logging.getLogger(__name__)

KEEP = 7                 # copies
NIGHT_H = 3              # from this hour on, a day needs its copy
ROOM = 200 << 20         # bytes that a copy has to leave free on the disk
AGAIN_S = 3600           # after one that failed

_one = threading.Lock()


def copy(ledger: Path, to: Path) -> None:
    """Copy the ledger as it is right now, also while it's in use, and make sure that the copy is sound."""
    to.parent.mkdir(parents=True, exist_ok=True)
    with contextlib.closing(sqlite3.connect(ledger)) as source, contextlib.closing(sqlite3.connect(to)) as target:
        source.backup(target)
        found = target.execute("PRAGMA quick_check(1)").fetchone()[0]
    if found != "ok":
        raise sqlite3.DatabaseError(f"the copy is damaged: {found}")


def keep(ledger: Path, now: datetime) -> date:
    """Make the day's copy, unless it's there already, and let go of the oldest. Returns the day it's from.

    When the copy fails, the older ones stay, however old they are."""
    folder, day = ledger.parent / "backups", (now - timedelta(hours=NIGHT_H)).date()
    with _one:
        if day not in _copies(folder):
            if shutil.disk_usage(ledger.parent).free - ledger.stat().st_size < ROOM:
                raise OSError(errno.ENOSPC, "the disk has too little room for it")
            unfinished = folder / f"lifepilot-{day}.part"
            try:
                copy(ledger, unfinished)
                unfinished.replace(folder / f"lifepilot-{day}.db")
            finally:
                unfinished.unlink(missing_ok=True)
            copies = _copies(folder)
            for old in sorted(copies)[:-KEEP]:
                copies[old].unlink()
    return day


def _copies(folder: Path) -> dict[date, Path]:
    found = ((re.fullmatch(r"lifepilot-(\d{4}-\d\d-\d\d)\.db", p.name), p) for p in folder.glob("lifepilot-*.db"))
    return {date.fromisoformat(m[1]): p for m, p in found if m}


class Nightly:
    """`keep`, for a heartbeat that comes by every minute: after a failure it waits a while before it tries again."""

    def __init__(self, ledger: Path):
        self.ledger = ledger
        self._next = float("-inf")

    def __call__(self, now: datetime) -> None:
        if time.monotonic() < self._next:
            return
        try:
            keep(self.ledger, now)
        except (OSError, sqlite3.Error):
            log.exception("couldn't copy the ledger")
            self._next = time.monotonic() + AGAIN_S
