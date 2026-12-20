from lifepilot.config import Settings
from lifepilot.core import LifePilot
from lifepilot.ledger import Ledger


def test_compare_writes_a_report_even_without_ollama(tmp_path):
    lp = LifePilot(Settings(use_activitywatch=False, db_path=tmp_path / "lp.db",
                            ollama_url="http://127.0.0.1:9"), Ledger(":memory:"))
    lp.capture("submit DBMS assignment by 5pm, paid 240 at Sharma Kirana", source="test")
    from lifepilot.router.compare import compare
    msg = compare(lp, 5, tmp_path / "out.md")
    text = (tmp_path / "out.md").read_text(encoding="utf-8")
    assert "Is Ollama running?" in msg and "DBMS" in text and "failed" in text
