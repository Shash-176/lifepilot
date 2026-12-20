from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from lifepilot.uptime import BEAT_MIN, UptimeLog, power_source, report

IST = ZoneInfo("Asia/Kolkata")


def test_beats_are_spaced_and_gaps_reported(tmp_path):
    log = UptimeLog(tmp_path / "uptime.log")
    start = datetime(2026, 12, 20, 9, 0, tzinfo=IST)
    t = start
    while t < start + timedelta(hours=10):
        if not (start + timedelta(hours=3) <= t < start + timedelta(hours=4)):   # one hour down
            log.beat(t, "ac" if t < start + timedelta(hours=8) else "battery")
        t += timedelta(minutes=1)
    lines = (tmp_path / "uptime.log").read_text().splitlines()
    assert len(lines) < 10 * 60 // BEAT_MIN + 2          # one line per BEAT_MIN, not per minute
    r = report(log, start + timedelta(hours=10), days=1)
    assert len([g for g in r.gaps if g[0] > start]) == 1  # the hour down (plus the time before the log began)
    a, b = [g for g in r.gaps if g[0] > start][0]
    assert timedelta(minutes=55) <= b - a <= timedelta(minutes=70)
    assert 0.75 < r.on_ac < 0.85
    assert "gap" in r.text()


def test_empty_log_is_all_down(tmp_path):
    r = report(UptimeLog(tmp_path / "none.log"), datetime(2026, 12, 20, tzinfo=IST), days=1)
    assert r.coverage == 0 and r.on_ac is None


def test_power_source_never_raises():
    assert power_source() in ("ac", "battery", "unknown")


def test_uptime_route(tmp_path):
    from fastapi.testclient import TestClient

    from lifepilot.config import Settings
    from lifepilot.core import LifePilot
    from lifepilot.ledger import Ledger
    from lifepilot.server import build_api
    lp = LifePilot(Settings(use_activitywatch=False, db_path=tmp_path / "lp.db"), Ledger(":memory:"))
    with TestClient(build_api(lp, token="t", heartbeat_s=None)) as c:
        r = c.get("/v1/uptime", headers={"Authorization": "Bearer t"})
        assert r.status_code == 200 and "coverage" in r.json()
