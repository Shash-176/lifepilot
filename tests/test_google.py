"""Google Calendar and Gmail, against a fake Google."""
import base64
import email
import json
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import httpx
import pytest

from lifepilot.commands import CommandError
from lifepilot.config import Settings
from lifepilot.core import LifePilot
from lifepilot.google_api import Google, _body_text
from lifepilot.ledger import Ledger

IST = ZoneInfo("Asia/Kolkata")
NOW = datetime(2026, 12, 21, 9, 0, tzinfo=IST)


class Creds:
    token, expired, refresh_token = "tok", False, None


def b64(text: str) -> str:
    return base64.urlsafe_b64encode(text.encode()).decode().rstrip("=")


class FakeGoogle:
    def __init__(self):
        self.events = [
            {"id": "e1", "summary": "Standup", "start": {"dateTime": "2026-12-21T10:00:00+05:30"},
             "end": {"dateTime": "2026-12-21T10:30:00+05:30"}},
            {"id": "e2", "summary": "Dentist", "location": "Saket", "start": {"dateTime": "2026-12-21T15:00:00+05:30"},
             "end": {"dateTime": "2026-12-21T16:00:00+05:30"}},
            {"id": "e3", "summary": "Holiday", "start": {"date": "2026-12-21"}, "end": {"date": "2026-12-22"}},
        ]
        self.drafts, self.calls = [], []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        assert request.headers["Authorization"] == "Bearer tok"
        path = request.url.path
        if path.endswith("/calendars/primary/events") and request.method == "GET":
            return httpx.Response(200, json={"items": self.events})
        if path.endswith("/calendars/primary/events") and request.method == "POST":
            body = json.loads(request.content)
            ev = {"id": "new1", **body}
            self.events.append(ev)
            return httpx.Response(200, json=ev)
        if "/calendars/primary/events/" in path and request.method == "DELETE":
            return httpx.Response(204)
        if path.endswith("/messages"):
            return httpx.Response(200, json={"messages": [{"id": "m1", "threadId": "t1"}]})
        if path.endswith("/messages/m1"):
            if request.url.params.get("format") == "metadata":
                return httpx.Response(200, json={"id": "m1", "labelIds": ["UNREAD", "INBOX"],
                                                 "snippet": "Your interview is on Friday &amp; we&#39;d like…",
                                                 "payload": {"headers": [{"name": "From", "value": "\"Priya HR\" <priya@acme.in>"},
                                                                         {"name": "Subject", "value": "Interview"}]}})
            return httpx.Response(200, json={"id": "m1", "threadId": "t1", "payload": {
                "mimeType": "multipart/alternative", "headers": [
                    {"name": "From", "value": "Priya <priya@acme.in>"}, {"name": "Subject", "value": "Interview"},
                    {"name": "Message-ID", "value": "<abc@acme.in>"}],
                "parts": [{"mimeType": "text/html", "body": {"data": b64("<p>Hi,<br>Friday at <b>3pm</b>?</p>")}}]}})
        if path.endswith("/drafts"):
            self.drafts.append(json.loads(request.content))
            return httpx.Response(200, json={"id": "d1"})
        return httpx.Response(404)


@pytest.fixture
def fake():
    return FakeGoogle()


@pytest.fixture
def lp(fake):
    lp = LifePilot(Settings(use_activitywatch=False, shadow_mode=False), Ledger(":memory:"))
    lp.google = Google(lp.s, http=httpx.Client(transport=httpx.MockTransport(fake)), creds=Creds())
    return lp


def test_tools_are_offered_only_once_google_is_connected():
    lp = LifePilot(Settings(use_activitywatch=False), Ledger(":memory:"))
    names = {t["name"] for t in lp.commands.schemas()}
    assert "calendar_agenda" not in names and "draft_email" not in names and "add_task" in names
    with pytest.raises(CommandError, match="google-connect"):
        lp.commands.run("check_inbox", now=NOW)


def test_agenda_free_time_and_adding_an_event(lp, fake):
    assert {"calendar_agenda", "find_free_time", "add_event", "check_inbox"} <= {t["name"] for t in lp.commands.schemas()}
    r = lp.commands.run("calendar_agenda", now=NOW)
    assert r.message.splitlines() == ["10:00 am Standup", "3:00 pm Dentist (Saket)", "all day Holiday"]
    r = lp.commands.run("find_free_time", {"minutes": 60}, now=NOW)
    assert r.message == ("Free: today 9:00 am to 10:00 am (60 min); today 10:30 am to 3:00 pm (270 min); "
                         "today 4:00 pm to 10:00 pm (360 min)")
    r = lp.commands.run("add_event", {"title": "Essay focus block", "start": "today 11am", "minutes": 90},
                        actor="assistant", source="chat:web", now=NOW)
    assert r.ok and r.message == "On your calendar: Essay focus block, today 11:00 am for 90 min."
    sent = json.loads(fake.calls[-1].content)
    assert sent["start"] == {"dateTime": "2026-12-21T11:00:00+05:30", "timeZone": "Asia/Kolkata"}
    assert "attendees" not in sent
    assert next(lp.ledger.events("calendar.event_added")).payload["title"] == "Essay focus block"


def test_deleting_an_event_asks_first(lp, fake):
    r = lp.commands.run("delete_event", {"event_id": "e2", "title": "Dentist"}, actor="assistant", source="chat:web",
                        now=NOW)
    assert r.needs_confirmation and "Dentist" in r.message
    assert not any(c.method == "DELETE" for c in fake.calls)
    assert lp.commands.run("delete_event", {"event_id": "e2", "title": "Dentist", "confirm": True},
                           actor="assistant", source="chat:web", now=NOW).ok
    assert any(c.method == "DELETE" and c.url.path.endswith("/e2") for c in fake.calls)


def test_inbox_reading_and_a_reply_draft(lp, fake):
    r = lp.commands.run("check_inbox", now=NOW)
    assert r.message == "Priya HR: Interview · Your interview is on Friday & we'd like…"
    assert lp.commands.run("read_email", {"email_id": "m1"}, now=NOW).message.endswith("Hi,\nFriday at 3pm ?")
    r = lp.commands.run("draft_email", {"reply_to": "m1", "body": "Friday 3pm works. Thanks!"}, actor="assistant",
                        source="chat:web", now=NOW)
    assert r.ok and "Review and send it from there" in r.message
    d = fake.drafts[0]["message"]
    msg = email.message_from_bytes(base64.urlsafe_b64decode(d["raw"]))
    assert d["threadId"] == "t1" and msg["To"] == "Priya <priya@acme.in>" and msg["Subject"] == "Re: Interview"
    assert msg["In-Reply-To"] == "<abc@acme.in>" and "Friday 3pm works" in msg.get_payload()
    with pytest.raises(CommandError, match="who it's to"):
        lp.commands.run("draft_email", {"body": "hi"}, now=NOW)


def test_morning_brief_and_chat_context_include_the_calendar_and_the_plan_counts_busy_time(lp):
    from lifepilot.routines import morning_brief
    from lifepilot.voice.brief import situation
    text = morning_brief(lp, NOW)
    assert "📅 On your calendar (3):" in text and "  • 3:00 pm Dentist" in text
    assert "✉️ 1 unread from the last day: Priya HR: Interview" in text
    assert any(line.startswith("Calendar, rest of today: 10:00 am Standup; 3:00 pm Dentist") for line in situation(lp, NOW))
    # 13 hours to 22:00, minus 30 + 60 minutes of timed events (the all-day one doesn't count)
    assert lp.planner.plan(NOW).free_min == 13 * 60 - 90


def test_google_errors_become_words(lp):
    lp.google._http = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(403)))
    lp.google._cache.clear()
    with pytest.raises(CommandError, match="API may be off"):
        lp.commands.run("calendar_agenda", now=NOW)
    assert lp.planner.plan(NOW).free_min == 13 * 60          # planning carries on without the calendar


def test_html_mail_becomes_text():
    part = {"mimeType": "text/html", "body": {"data": b64("<style>x{}</style><div>One</div><div>Two &amp; three</div>")}}
    assert _body_text(part) == "One\n Two & three"
