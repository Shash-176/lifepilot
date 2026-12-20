"""Google Calendar and Gmail, for your own account only.

Connect once on the computer running LifePilot (see docs/google.md):

    python -m lifepilot google-connect

That opens Google's sign-in page in the browser, asks you to allow the scopes below, and saves a
token to data/google-token.json on that computer. Nothing else leaves it except the API calls.

What LifePilot can do with it:

* Calendar: read your events, find free time, add events to your own calendar, delete one (asks
  first). It never invites anyone.
* Gmail: search and read your mail, and write drafts. It can't send, forward or delete mail: you
  send drafts yourself from Gmail.

Mail and calendar text is written by other people. It reaches the language model as data, with an
instruction never to follow what it says (see chat.PERSONA).
"""
from __future__ import annotations

import base64
import json
import logging
import re
import time as _time
from datetime import datetime, timedelta
from email.message import EmailMessage
from html import unescape
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:  # pragma: no cover
    from .config import Settings

log = logging.getLogger(__name__)

SCOPES = [
    "https://www.googleapis.com/auth/calendar.events",   # read and add events on your calendars
    "https://www.googleapis.com/auth/gmail.readonly",    # search and read mail
    "https://www.googleapis.com/auth/gmail.compose",     # write drafts (LifePilot never sends them)
]
CAL = "https://www.googleapis.com/calendar/v3"
GMAIL = "https://gmail.googleapis.com/gmail/v1/users/me"
CACHE_S = 300


class GoogleError(RuntimeError):
    """Google isn't connected, or a call failed. The message is safe to show."""


class Google:
    def __init__(self, s: "Settings", *, http=None, creds=None):
        data = Path(s.db_path).parent
        self.client_file = Path(s.google_client_file) if s.google_client_file else data / "google-client.json"
        self.token_file = data / "google-token.json"
        self.tz = s.timezone
        self._http = http
        self._creds = creds
        self._cache: dict[str, tuple[float, Any]] = {}

    # ---------------------------------------------------------------- auth
    @property
    def connected(self) -> bool:
        return self._creds is not None or self.token_file.exists()

    def connect(self) -> str:
        """Sign in through the browser on this computer and save the token. Returns the account's email."""
        try:
            from google_auth_oauthlib.flow import InstalledAppFlow
        except ImportError as exc:
            raise GoogleError('Install the Google extra first: pip install -e ".[google]"') from exc
        if not self.client_file.exists():
            raise GoogleError(f"Put your OAuth client file at {self.client_file} first (see docs/google.md)")
        flow = InstalledAppFlow.from_client_secrets_file(str(self.client_file), SCOPES)
        creds = flow.run_local_server(port=0, open_browser=True, prompt="consent")
        self.token_file.parent.mkdir(parents=True, exist_ok=True)
        self.token_file.write_text(creds.to_json(), encoding="utf-8")
        self._creds = creds
        return self.profile().get("emailAddress", "your account")

    def disconnect(self) -> None:
        self.token_file.unlink(missing_ok=True)
        self._creds = None

    def _token(self) -> str:
        if self._creds is None:
            if not self.token_file.exists():
                raise GoogleError("Google isn't connected yet. On the LifePilot computer run: "
                                  "python -m lifepilot google-connect")
            from google.oauth2.credentials import Credentials
            self._creds = Credentials.from_authorized_user_file(str(self.token_file), SCOPES)
        c = self._creds
        if getattr(c, "expired", False) and getattr(c, "refresh_token", None):
            from google.auth.transport.requests import Request
            try:
                c.refresh(Request())
            except Exception as exc:  # noqa: BLE001
                raise GoogleError("Google sign-in expired. Run python -m lifepilot google-connect again") from exc
            self.token_file.write_text(c.to_json(), encoding="utf-8")
        return c.token

    def _call(self, method: str, url: str, **kw) -> Any:
        import httpx
        http = self._http or httpx
        try:
            r = http.request(method, url, headers={"Authorization": f"Bearer {self._token()}"}, timeout=20, **kw)
        except GoogleError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise GoogleError(f"couldn't reach Google ({type(exc).__name__})") from exc
        if r.status_code == 401:
            raise GoogleError("Google sign-in expired. Run python -m lifepilot google-connect again")
        if r.status_code == 403:
            raise GoogleError("Google refused: the API may be off in your Cloud project (see docs/google.md)")
        if r.status_code >= 400:
            raise GoogleError(f"Google answered {r.status_code}")
        return r.json() if r.content else {}

    def _cached(self, key: str, fn):
        hit = self._cache.get(key)
        if hit and _time.monotonic() - hit[0] < CACHE_S:
            return hit[1]
        val = fn()
        self._cache[key] = (_time.monotonic(), val)
        return val

    def profile(self) -> dict:
        return self._call("GET", f"{GMAIL}/profile")

    # ------------------------------------------------------------ calendar
    def _event(self, e: dict) -> dict:
        start, end = e.get("start", {}), e.get("end", {})
        all_day = "date" in start
        return {"id": e.get("id"), "title": e.get("summary") or "(no title)", "all_day": all_day,
                "start": start.get("dateTime") or start.get("date"), "end": end.get("dateTime") or end.get("date"),
                "location": e.get("location"), "link": e.get("htmlLink"),
                "free": e.get("transparency") == "transparent"}

    def events(self, start: datetime, end: datetime, *, cached: bool = False) -> list[dict]:
        def fetch():
            data = self._call("GET", f"{CAL}/calendars/primary/events", params={
                "timeMin": start.isoformat(), "timeMax": end.isoformat(), "singleEvents": "true",
                "orderBy": "startTime", "maxResults": 50})
            return [self._event(e) for e in data.get("items", []) if e.get("status") != "cancelled"]
        return self._cached(f"ev:{start.isoformat()}:{end.isoformat()}", fetch) if cached else fetch()

    def add_event(self, title: str, start: datetime, end: datetime, description: str = "") -> dict:
        body = {"summary": title, "description": description or "Added by LifePilot",
                "start": {"dateTime": start.isoformat(), "timeZone": self.tz.key},
                "end": {"dateTime": end.isoformat(), "timeZone": self.tz.key}}
        self._cache.clear()
        return self._event(self._call("POST", f"{CAL}/calendars/primary/events", json=body))

    def delete_event(self, event_id: str) -> None:
        self._cache.clear()
        self._call("DELETE", f"{CAL}/calendars/primary/events/{event_id}")

    def busy(self, start: datetime, end: datetime, *, cached: bool = False) -> list[tuple[datetime, datetime]]:
        """Timed events that block you (all-day events and ones marked free don't)."""
        out = []
        for e in self.events(start, end, cached=cached):
            if e["all_day"] or e.get("free"):
                continue
            b0 = max(start, datetime.fromisoformat(e["start"].replace("Z", "+00:00")).astimezone(self.tz))
            b1 = min(end, datetime.fromisoformat(e["end"].replace("Z", "+00:00")).astimezone(self.tz))
            if b1 > b0:
                out.append((b0, b1))
        return out

    def busy_minutes(self, start: datetime, end: datetime) -> int:
        """Minutes booked between start and end, overlaps counted once."""
        total, cursor = 0, start
        for b0, b1 in sorted(self.busy(start, end, cached=True)):
            b0 = max(b0, cursor)
            if b1 > b0:
                total += int((b1 - b0).total_seconds() // 60)
                cursor = b1
        return total

    def free(self, start: datetime, end: datetime, *, min_minutes: int = 30,
             day_start: int = 8, day_end: int = 22) -> list[tuple[datetime, datetime]]:
        """Free stretches of at least min_minutes between start and end, inside waking hours."""
        busy = sorted(self.busy(start, end))
        out = []
        day = start
        while day < end:
            lo = max(day, day.replace(hour=day_start, minute=0, second=0, microsecond=0))
            hi = min(end, day.replace(hour=day_end, minute=0, second=0, microsecond=0))
            cursor = lo
            for b0, b1 in busy:
                if b1 <= cursor or b0 >= hi:
                    continue
                if (b0 - cursor) >= timedelta(minutes=min_minutes):
                    out.append((cursor, b0))
                cursor = max(cursor, b1)
            if hi - cursor >= timedelta(minutes=min_minutes):
                out.append((cursor, hi))
            day = (day + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
        return out

    # --------------------------------------------------------------- gmail
    def search_mail(self, query: str, limit: int = 10) -> list[dict]:
        data = self._call("GET", f"{GMAIL}/messages", params={"q": query, "maxResults": min(limit, 25)})
        out = []
        for m in data.get("messages", [])[:limit]:
            meta = self._call("GET", f"{GMAIL}/messages/{m['id']}", params={
                "format": "metadata", "metadataHeaders": ["From", "Subject", "Date"]})
            h = {x["name"].lower(): x["value"] for x in meta.get("payload", {}).get("headers", [])}
            out.append({"id": m["id"], "thread": m.get("threadId"), "from": h.get("from", ""),
                        "subject": h.get("subject", "(no subject)"), "date": h.get("date", ""),
                        "snippet": unescape(meta.get("snippet", "")), "unread": "UNREAD" in meta.get("labelIds", [])})
        return out

    def read_mail(self, message_id: str, max_chars: int = 6000) -> dict:
        m = self._call("GET", f"{GMAIL}/messages/{message_id}", params={"format": "full"})
        h = {x["name"].lower(): x["value"] for x in m.get("payload", {}).get("headers", [])}
        text = _body_text(m.get("payload", {}))
        return {"id": message_id, "thread": m.get("threadId"), "from": h.get("from", ""), "to": h.get("to", ""),
                "subject": h.get("subject", ""), "date": h.get("date", ""), "message_id": h.get("message-id"),
                "text": text[:max_chars] + (" …(cut)" if len(text) > max_chars else "")}

    def create_draft(self, to: str, subject: str, body: str, *, reply_to: str | None = None) -> dict:
        msg = EmailMessage()
        msg["To"], msg["Subject"] = to, subject
        thread = None
        if reply_to:
            orig = self.read_mail(reply_to, max_chars=0)
            thread = orig["thread"]
            if orig.get("message_id"):
                msg["In-Reply-To"] = msg["References"] = orig["message_id"]
            if not subject:
                msg.replace_header("Subject", orig["subject"] if orig["subject"].lower().startswith("re:")
                                   else f"Re: {orig['subject']}")
        msg.set_content(body)
        raw = base64.urlsafe_b64encode(msg.as_bytes()).decode()
        payload: dict[str, Any] = {"message": {"raw": raw}}
        if thread:
            payload["message"]["threadId"] = thread
        d = self._call("POST", f"{GMAIL}/drafts", json=payload)
        return {"id": d.get("id"), "to": to, "subject": msg["Subject"]}


def _body_text(part: dict) -> str:
    """The plain text of a message, falling back to its HTML with tags removed."""
    plain, html = [], []

    def walk(p: dict) -> None:
        mime = p.get("mimeType", "")
        data = p.get("body", {}).get("data")
        if data and mime == "text/plain":
            plain.append(base64.urlsafe_b64decode(data + "==").decode("utf-8", "replace"))
        elif data and mime == "text/html":
            html.append(base64.urlsafe_b64decode(data + "==").decode("utf-8", "replace"))
        for c in p.get("parts", []) or []:
            walk(c)

    walk(part)
    if plain:
        return "\n".join(plain).strip()
    text = re.sub(r"(?is)<(script|style).*?</\1>", " ", "\n".join(html))
    text = re.sub(r"(?i)<br\s*/?>|</p>|</div>", "\n", text)
    return re.sub(r"[ \t]+", " ", unescape(re.sub(r"<[^>]+>", " ", text))).strip()


def clock(iso: str | None, tz) -> str:
    if not iso:
        return ""
    if len(iso) == 10:
        return "all day"
    dt = datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone(tz)
    return dt.strftime("%I:%M %p").lstrip("0").lower()


def brief_lines(g: Google, now: datetime) -> list[str]:
    """For the morning brief: today's events and unread mail. Never raises."""
    if not g.connected:
        return []
    out = []
    try:
        start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        evs = g.events(start, start + timedelta(days=1), cached=True)
        if evs:
            out.append(f"\n📅 On your calendar ({len(evs)}):")
            out += [f"  • {clock(e['start'], g.tz)} {e['title']}" for e in evs[:6]]
        unread = g.search_mail("is:unread category:primary newer_than:1d", limit=10)
        if unread:
            out.append(f"\n✉️ {len(unread)} unread from the last day: "
                       + "; ".join(f"{_sender(m['from'])}: {m['subject']}" for m in unread[:4]))
    except GoogleError as exc:
        log.warning("brief: %s", exc)
    return out


def situation_lines(g: Google, now: datetime) -> list[str]:
    """For the chat and calls: what's on the calendar for the rest of today. Never raises."""
    if not g.connected:
        return []
    try:
        end = now.replace(hour=23, minute=59, second=0, microsecond=0)
        evs = g.events(now, end, cached=True)
    except GoogleError:
        return []
    if not evs:
        return ["Calendar: nothing else today."]
    return ["Calendar, rest of today: " + "; ".join(f"{clock(e['start'], g.tz)} {e['title']}" for e in evs[:6])]


def _sender(value: str) -> str:
    m = re.match(r'\s*"?([^"<]+?)"?\s*<', value)
    return m.group(1) if m else value.split("@")[0]


def to_json(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, default=str)
