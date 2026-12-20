"""Every test runs in its own empty folder, so a real data/ folder (tokens, logs, the ledger) on the
computer running the tests is never read or written."""
import pytest


@pytest.fixture(autouse=True)
def _isolated_folder(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for key in ("GOOGLE_API_KEY", "LIFEPILOT_API_TOKEN", "TELEGRAM_BOT_TOKEN", "LIFEPILOT_CHAT"):
        monkeypatch.delenv(key, raising=False)
