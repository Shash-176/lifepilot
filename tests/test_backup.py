"""The nightly copy: there when it's needed, sound, and never the reason that a good one is lost."""
import shutil
import sqlite3
import threading
import time
from collections import namedtuple
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from lifepilot import __main__ as cli, backup
from lifepilot.config import Settings
from lifepilot.core import LifePilot

NOW = datetime(2026, 12, 25, 15, 0, tzinfo=ZoneInfo("Asia/Kolkata"))
Room = namedtuple("Room", "total used free")


@pytest.fixture
def lp(tmp_path):
    lp = LifePilot(Settings(db_path=tmp_path / "data" / "lifepilot.db", use_activitywatch=False))
    lp.commands.run("add_task", {"title": "Essay"}, now=NOW)
    yield lp
    lp.ledger.db.close()


def names(lp):
    return sorted(p.name for p in (lp.ledger.path.parent / "backups").iterdir())


def test_the_copy_is_a_whole_lifepilot(lp, tmp_path):
    day = backup.keep(lp.ledger.path, NOW)
    assert day == NOW.date() and names(lp) == ["lifepilot-2026-12-25.db"]          # and nothing half done next to it
    lp.commands.run("add_task", {"title": "Later"}, now=NOW)
    back = tmp_path / "back" / "lifepilot.db"
    back.parent.mkdir()
    shutil.copy(lp.ledger.path.parent / "backups" / "lifepilot-2026-12-25.db", back)
    again = LifePilot(Settings(db_path=back, use_activitywatch=False))
    [essay] = again.focus.open_tasks()
    assert essay["title"] == "Essay"
    again.commands.run("complete_task", {"task_id": essay["id"]}, now=NOW)             # it goes on from there
    assert again.focus.open_tasks() == []
    again.ledger.db.close()


def test_once_a_day_from_three_at_night(lp):
    backup.keep(lp.ledger.path, NOW)
    copy = lp.ledger.path.parent / "backups" / "lifepilot-2026-12-25.db"
    made = copy.stat().st_mtime_ns
    lp.commands.run("add_task", {"title": "Later"}, now=NOW)
    midnight = NOW.replace(hour=0) + timedelta(days=1)
    for later in (NOW, midnight, midnight.replace(hour=2, minute=59)):
        assert backup.keep(lp.ledger.path, later) == NOW.date()
    assert copy.stat().st_mtime_ns == made
    backup.keep(lp.ledger.path, midnight.replace(hour=3))
    assert names(lp) == ["lifepilot-2026-12-25.db", "lifepilot-2026-12-26.db"]


def test_a_week_is_kept_and_nothing_else_is_touched(lp):
    folder = lp.ledger.path.parent / "backups"
    folder.mkdir()
    (folder / "lifepilot-before-the-update.db").write_text("mine")
    for i in range(10):
        backup.keep(lp.ledger.path, NOW + timedelta(days=i))
    assert names(lp) == ["lifepilot-2026-12-28.db", "lifepilot-2026-12-29.db", "lifepilot-2026-12-30.db", "lifepilot-2026-12-31.db",
                         "lifepilot-2027-01-01.db", "lifepilot-2027-01-02.db", "lifepilot-2027-01-03.db",
                         "lifepilot-before-the-update.db"]


def test_a_damaged_ledger_does_not_push_out_the_good_copies(lp):
    for i in range(backup.KEEP):
        backup.keep(lp.ledger.path, NOW - timedelta(days=8 - i))
    good = names(lp)
    lp.ledger.db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    size = lp.ledger.path.stat().st_size
    with open(lp.ledger.path, "r+b") as f:             # a bad patch on the disk, in the middle of the data
        f.seek(size // 2)
        f.write(b"\xff" * 20_000)
    with pytest.raises(sqlite3.DatabaseError):
        backup.keep(lp.ledger.path, NOW)
    assert names(lp) == good


def test_it_leaves_room_on_the_disk(lp, monkeypatch):
    monkeypatch.setattr(backup.shutil, "disk_usage", lambda p: Room(0, 0, backup.ROOM))
    with pytest.raises(OSError, match="too little room"):
        backup.keep(lp.ledger.path, NOW)
    assert not (lp.ledger.path.parent / "backups").exists()


def test_while_lifepilot_writes_and_two_ask_at_once(lp):
    done, writing = [], True

    def write():
        while writing:
            lp.commands.run("capture_idea", {"text": "an idea"}, now=NOW)
    writer = threading.Thread(target=write)
    writer.start()
    askers = [threading.Thread(target=lambda: done.append(backup.keep(lp.ledger.path, NOW))) for _ in range(3)]
    for t in askers:
        t.start()
    for t in askers:
        t.join()
    writing = False
    writer.join()
    assert done == [NOW.date()] * 3 and names(lp) == ["lifepilot-2026-12-25.db"]


def test_after_a_failure_the_heartbeat_waits_a_while(lp, monkeypatch, caplog):
    tried = []

    def broken(ledger, to):
        tried.append(to)
        raise sqlite3.OperationalError("disk I/O error")
    monkeypatch.setattr(backup, "copy", broken)
    nightly = backup.Nightly(lp.ledger.path)
    nightly(NOW)
    nightly(NOW + timedelta(minutes=1))
    assert len(tried) == 1 and "couldn't copy the ledger" in caplog.text
    nightly._next = time.monotonic()
    nightly(NOW + timedelta(hours=1))
    assert len(tried) == 2


def test_the_server_makes_it(lp):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from lifepilot.server import build_api
    folder = lp.ledger.path.parent / "backups"
    with TestClient(build_api(lp, token="t", heartbeat_s=60)):
        until = time.monotonic() + 5
        while not list(folder.glob("*.db")) and time.monotonic() < until:
            time.sleep(0.05)
    assert len(list(folder.glob("lifepilot-*.db"))) == 1


def test_by_hand(lp, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("LIFEPILOT_DB", str(lp.ledger.path))
    to = tmp_path / "elsewhere" / "copy.db"
    assert cli.main(["backup", str(to)]) == 0 and str(to) in capsys.readouterr().out
    with sqlite3.connect(to) as db:
        assert db.execute("SELECT COUNT(*) FROM tasks").fetchone()[0] == 1
