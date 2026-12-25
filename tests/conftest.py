"""Every test runs in its own empty folder, so a real data/ folder (tokens, logs, the ledger) on the
computer running the tests is never read or written. Nothing is looked up on the real web either."""
import dataclasses

import pytest

from lifepilot import search


@pytest.fixture(autouse=True)
def _isolated_folder(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for key in ("GOOGLE_API_KEY", "LIFEPILOT_API_TOKEN", "TELEGRAM_BOT_TOKEN", "LIFEPILOT_CHAT"):
        monkeypatch.delenv(key, raising=False)


@pytest.fixture(autouse=True)
def _no_real_searches(monkeypatch):
    monkeypatch.setattr(search, "SERVICES", tuple(dataclasses.replace(s, url="http://127.0.0.1:9/mcp") for s in search.SERVICES))
