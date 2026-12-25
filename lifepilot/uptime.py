"""Uptime log for a home server (a laptop): one line every few minutes while the server runs.

The v0.5 gate asks whether the laptop stays up while plugged in. The server appends
`<ISO time> <ac|battery|unknown>` to data/uptime.log every BEAT_MIN minutes; `report()` turns
that into coverage and a list of gaps, so outages show up with their times.
"""
from __future__ import annotations

import ctypes
import sys
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

BEAT_MIN = 5
GAP_MIN = 2 * BEAT_MIN + 1   # two missed beats in a row count as a gap


def power_source() -> str:
    """'ac', 'battery' or 'unknown' — without any extra packages."""
    try:
        if sys.platform == "win32":
            class SPS(ctypes.Structure):
                _fields_ = [("ACLineStatus", ctypes.c_ubyte), ("BatteryFlag", ctypes.c_ubyte),
                            ("BatteryLifePercent", ctypes.c_ubyte), ("SystemStatusFlag", ctypes.c_ubyte),
                            ("BatteryLifeTime", ctypes.c_ulong), ("BatteryFullLifeTime", ctypes.c_ulong)]
            s = SPS()
            if ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(s)):
                return {0: "battery", 1: "ac"}.get(s.ACLineStatus, "unknown")
            return "unknown"
        supplies = Path("/sys/class/power_supply")
        mains = [p for p in supplies.glob("*") if (p / "type").exists() and (p / "type").read_text().strip() == "Mains"]
        if mains:
            return "ac" if any((p / "online").read_text().strip() == "1" for p in mains) else "battery"
    except Exception:  # noqa: BLE001 - power info is best effort
        pass
    return "unknown"


class UptimeLog:
    def __init__(self, path: Path):
        self.path = path
        self._last: datetime | None = None

    def beat(self, now: datetime, source: str | None = None) -> bool:
        """Append a line if BEAT_MIN minutes passed since the last one. Returns whether it wrote."""
        if self._last and now - self._last < timedelta(minutes=BEAT_MIN):
            return False
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as f:
            f.write(f"{now.isoformat(timespec='seconds')} {source or power_source()}\n")
        self._last = now
        return True

    def read(self, since: datetime) -> list[tuple[datetime, str]]:
        if not self.path.exists():
            return []
        out = []
        for line in self.path.read_text(encoding="utf-8").splitlines():
            parts = line.split()
            if len(parts) != 2:
                continue
            try:
                t = datetime.fromisoformat(parts[0])
            except ValueError:
                continue
            if t >= since:
                out.append((t, parts[1]))
        return out


@dataclass
class UptimeReport:
    since: datetime
    until: datetime
    log_started: datetime | None
    coverage: float                    # share of the window with the server up
    on_ac: float | None                # share of beats taken on mains power
    gaps: list[tuple[datetime, datetime]] = field(default_factory=list)

    def text(self) -> str:
        start = self.since
        note = ""
        if self.log_started and self.log_started > self.since:
            start, note = self.log_started, " (when the uptime log began)"
        lines = [f"Server up {self.coverage:.0%} of the time since {start:%a %d %b %H:%M}{note}."]
        if self.on_ac is not None:
            lines.append(f"Plugged in for {self.on_ac:.0%} of that.")
        if self.gaps:
            lines.append(f"{len(self.gaps)} gap(s):")
            for a, b in self.gaps[-15:]:
                mins = int((b - a).total_seconds() // 60)
                end = f"{b:%H:%M}" if b.date() == a.date() else f"{b:%a %d %b %H:%M}"
                lines.append(f"  {a:%a %d %b %H:%M} to {end} ({mins} min)")
        else:
            lines.append("No gaps.")
        return "\n".join(lines)


def report(log: UptimeLog, now: datetime, days: int = 7) -> UptimeReport:
    since = now - timedelta(days=days)
    beats = log.read(since)
    if not beats:
        return UptimeReport(since, now, None, 0.0, None, [(since, now)])
    first = beats[0][0]
    started = log.read(datetime.min.replace(tzinfo=since.tzinfo))[0][0]
    # Time before the log existed isn't downtime: measure from whichever is later.
    start = max(since, started)
    window = max((now - start).total_seconds(), 1.0)
    gaps: list[tuple[datetime, datetime]] = []
    if first - start > timedelta(minutes=GAP_MIN):
        gaps.append((start, first))
    for (a, _), (b, _) in zip(beats, beats[1:]):
        if b - a > timedelta(minutes=GAP_MIN):
            gaps.append((a, b))
    if now - beats[-1][0] > timedelta(minutes=GAP_MIN):
        gaps.append((beats[-1][0], now))
    down = sum((b - a).total_seconds() for a, b in gaps)
    known = [s for _, s in beats if s != "unknown"]
    on_ac = (sum(s == "ac" for s in known) / len(known)) if known else None
    return UptimeReport(since, now, started, max(0.0, 1 - down / window), on_ac, gaps)
