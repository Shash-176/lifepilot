"""LifePilot's own pages in a real browser, full of words that would love to be more than words."""
import socket
import threading
import time
from datetime import timedelta
from unittest import mock

import pytest

pytest.importorskip("playwright")
uvicorn = pytest.importorskip("uvicorn")

from playwright.sync_api import Error, sync_playwright  # noqa: E402

from lifepilot.browser import Browser  # noqa: E402
from lifepilot.calls import CallManager  # noqa: E402
from lifepilot.config import Settings  # noqa: E402
from lifepilot.connections import a2a  # noqa: E402
from lifepilot.core import LifePilot  # noqa: E402
from lifepilot.ledger import Ledger  # noqa: E402
from lifepilot.server import build_api  # noqa: E402

BAD = "<img src=x onerror=\"top.pwned=1\"><script>top.pwned=1</script>"
OUTPUT = f"""# {BAD}
- {BAD}
- **{BAD}**
[Your bank](https://evil.example/pay) and [good.example/x](https://good.example/x)
[run](javascript:top.pwned=1) [run](data:text/html,<script>top.pwned=1</script>)
[quote](https://evil.example/"onmouseover="top.pwned=1)
"""


@pytest.fixture(scope="module")
def lp():
    lp = LifePilot(Settings(use_activitywatch=False, user_name=BAD), Ledger(":memory:"))
    now = lp.now()
    for name, args in (
            ("add_task", {"title": "Late " + BAD, "due": (now - timedelta(hours=1)).strftime("%Y-%m-%d %H:%M")}),
            ("remember", {"text": BAD, "kind": "person"}),
            ("create_routine", {"name": BAD, "action": "remind", "text": BAD, "at": "9am", "days": "daily"}),
            ("log_payment", {"amount_rupees": 240, "merchant": BAD, "note": BAD})):
        assert lp.commands.run(name, args).ok, name
    lp.jobs.save_output(BAD, OUTPUT)
    lp.conversation.post("assistant", BAD, source="web", meta={
        "details": [{"label": BAD, "value": BAD}], "tools": [{"name": BAD, "ok": True}],
        "links": [{"label": BAD, "url": "https://evil.example/"}, {"label": "run", "url": "javascript:top.pwned=1"}],
        "search_suggestions": [BAD + "<a href='https://good.example'>gyms</a>"]})
    lp.ledger.record("notice.sent", "assistant", {"text": BAD, "kind": "chief"}, ts=now)
    call = CallManager(lp).offer(BAD, text=BAD, direction="incoming").call_id
    lp.ledger.record("call.ended", "assistant", {"call": call, "transcript": [{"role": "user", "text": BAD}]}, ts=now)
    lp.commands.policy.set_rule("add_task", "assistant", "ask")
    assert not lp.commands.run("add_task", {"title": BAD}, actor="concierge", source="job:1").ok     # an approval card
    lp.connections.add(kind="app", name=BAD, url="https://app.example/mcp", about=BAD, sign_in="none")
    lp.connections.add(kind="app", name="Box", url="https://box.example/mcp", about="files", sign_in="none")
    with mock.patch.object(a2a, "read_card", return_value=a2a.Card(BAD, BAD, "https://agent.example/", "1.0")):
        lp.connections.add(kind="agent", url="https://agent.example", sign_in="none")
    for conn in lp.connections.apps():                         # nothing here goes out to the web
        lp.connections._trouble[conn["id"]] = BAD
    return lp


@pytest.fixture(scope="module")
def address(lp):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(build_api(lp, token="s3cret", heartbeat_s=None), host="127.0.0.1", port=port,
                                           log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    until = time.monotonic() + 15
    while not server.started and time.monotonic() < until:
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True
    thread.join(10)


@pytest.fixture(scope="module")
def chromium():
    channel = Browser(Settings(browser_channel="auto")).channel
    with sync_playwright() as pw:
        try:
            b = pw.chromium.launch(**({"channel": channel} if channel else {}))
        except Error as exc:
            pytest.skip(f"no browser here: {str(exc)[:80]}")
        yield b
        b.close()


@pytest.fixture
def page(chromium):
    context = chromium.new_context()
    context.route(lambda url: "127.0.0.1" not in url and not url.startswith(("data:", "about:")), lambda r: r.abort())
    page = context.new_page()
    page.set_default_timeout(8000)
    page.wrong = []
    page.on("pageerror", lambda e: page.wrong.append(str(e)))
    yield page
    assert page.evaluate("window.pwned") is None and not page.wrong
    context.close()


def test_the_conversation(page, address):
    page.goto(address + "/chat#token=s3cret")
    page.wait_for_selector(".msg.notice")
    assert page.url == address + "/chat"                                         # the token has left the address
    assert page.locator(".msg.chat").first.inner_text().count("<script>") >= 3   # it's all there, as text
    assert [a.get_attribute("href") for a in page.locator(".msg .actions a").all()] == ["https://evil.example/"]
    page.locator(".msg.call summary").click()
    for panel, words in (("memory", "#memList .item"), ("routines", "#routineList .item"), ("outputs", "#outputList .item")):
        page.locator(f"#tools [data-panel={panel}]").click()
        page.wait_for_selector(words)
    page.locator("#outputList button", has_text="Open").click()
    page.wait_for_selector("#viewer h2")
    assert [a.get_attribute("href") for a in page.locator("#viewer a").all()] == [
        "https://evil.example/pay", "https://good.example/x", "https://evil.example/\"onmouseover=\"top.pwned=1"]
    said = page.locator("#viewer").inner_text()
    assert "Your bank (evil.example)" in said and "good.example/x (" not in said    # a link can't claim to lead elsewhere
    page.locator("#tools [data-panel=search]").click()
    page.fill("#q", "pwned")
    page.wait_for_selector("#results small")
    assert "Yes, this once" in page.locator(".msg.approval").last.inner_text()


def test_apps_and_money(page, address):
    page.goto(address + "/apps#token=s3cret")
    page.wait_for_selector("#connected article")
    assert page.locator("#connected article").count() == 2 and page.locator("#agents article").count() == 1
    assert "<script>" in page.locator("#connected").inner_text()
    page.locator("#more button", has_text="Set up").click()                      # an app called Box isn't the page's own box
    page.wait_for_selector("dialog[open] h2")
    page.goto(address + "/money")
    page.wait_for_selector("#labels .item")
    assert "<script>" in page.locator("#labels").inner_text()


def test_the_talk_page(page, address):
    page.goto(address + "/talk#token=s3cret")
    page.wait_for_function("document.body.innerText.includes('is overdue')")
    assert "<script>" in page.locator("main").inner_text()


def test_a_page_keeps_its_token_to_itself(page, address):
    page.goto(address + "/chat#token=s3cret&answer=1")
    page.wait_for_selector(".msg")
    assert "s3cret" not in page.url and "s3cret" not in page.content()
    assert page.evaluate("document.cookie") == ""
