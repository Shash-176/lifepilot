"""Google Calendar and Gmail, for your own account only.

Connect once (see docs/google.md): on the Apps page, from any of your devices, or on the computer running
LifePilot with

    python -m lifepilot google-connect

Google's own sign-in page asks you to allow the scopes below, and a token is saved to
data/google-token.json on that computer. Nothing else leaves it except the API calls.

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
from urllib.parse import parse_qs, urlsplit

from . import private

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
SIGN_IN_S = 600          # a sign-in page left open longer than this has to be started again
CALLBACK = "/oauth/google/callback"
TITLE_CHARS = 80         # of an event, in what the model is told about today
_LINK = re.compile(r"(?i)\b(?:https?://|www\.)\S+")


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
        self._signing_in: dict[str, tuple[Any, str, float]] = {}     # state -> flow, browser session, until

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
        private.keep(self.token_file, creds.to_json())
        self._creds = creds
        return self.profile().get("emailAddress", "your account")

    def disconnect(self) -> None:
        self.token_file.unlink(missing_ok=True)
        self._creds = None
        self._cache.clear()

    # ------------------------------------------------- signing in from the Apps page
    @property
    def has_client(self) -> bool:
        """Whether it knows your own Google project well enough to sign in from any browser."""
        return bool(self._web_client())

    def _web_client(self) -> dict[str, Any]:
        try:
            client = json.loads(self.client_file.read_text(encoding="utf-8")).get("web") or {}
        except (OSError, ValueError, AttributeError):
            return {}
        return client if client.get("client_id") and client.get("client_secret") else {}

    def set_client(self, client_id: str, client_secret: str) -> None:
        """Save the ID and secret of your own Google project's web client. They stay on this computer."""
        client_id, client_secret = client_id.strip(), client_secret.strip()
        if not re.fullmatch(r"[\w-]+\.apps\.googleusercontent\.com", client_id):
            raise GoogleError("The client ID ends in .apps.googleusercontent.com. Copy it again from Google")
        if not re.fullmatch(r"[\w-]{10,200}", client_secret):
            raise GoogleError("That doesn't look like the client secret. Copy it again from Google")
        private.keep(self.client_file, json.dumps({"web": {
            "client_id": client_id, "client_secret": client_secret,
            "auth_uri": "https://accounts.google.com/o/oauth2/auth",
            "token_uri": "https://oauth2.googleapis.com/token"}}))

    def begin_sign_in(self, *, session: str, base: str) -> str:
        """Google's own sign-in address. `base` is how the browser reached LifePilot, and where it comes back to."""
        client = self._web_client()
        if not client:
            raise GoogleError("Google needs setting up first. The Apps page shows how")
        try:
            from google_auth_oauthlib.flow import Flow
        except ImportError as exc:
            raise GoogleError('Install the Google extra first: pip install -e ".[google]"') from exc
        flow = Flow.from_client_config({"web": client}, SCOPES, redirect_uri=base.rstrip("/") + CALLBACK)
        url, state = flow.authorization_url(access_type="offline", prompt="consent")
        now = _time.monotonic()
        self._signing_in = {k: v for k, v in self._signing_in.items() if v[2] > now}
        self._signing_in[state] = (flow, session, now + SIGN_IN_S)
        return url

    def finish_sign_in(self, url: str, *, session: str) -> str:
        """Google sent the browser back. Saves the sign-in and returns the account's address."""
        q = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
        flow, started_in, until = self._signing_in.pop(q.get("state", ""), (None, "", 0.0))
        if flow is None or until < _time.monotonic():
            raise GoogleError("That sign-in ran out or was already used. Start again from the Apps page")
        if started_in != session:
            raise GoogleError("That was started in a different browser. Start again from the Apps page")
        if not q.get("code"):
            raise GoogleError("You didn't allow it, so nothing changed" if q.get("error") == "access_denied"
                              else "Google didn't finish the sign-in. Start again from the Apps page")
        try:
            flow.fetch_token(code=q["code"])
        except Warning as exc:                       # how the library says that some boxes were left unticked
            raise GoogleError("Google shared only part of what LifePilot needs. Sign in again and tick every "
                              "box") from exc
        except Exception as exc:  # noqa: BLE001
            log.warning("google sign-in failed: %s", type(exc).__name__)
            raise GoogleError("Google didn't accept the client ID and secret. Check them on the Apps page") from exc
        if not flow.credentials.refresh_token:
            raise GoogleError("Google didn't give a lasting sign-in. Start again from the Apps page")
        private.keep(self.token_file, flow.credentials.to_json())
        self._creds = flow.credentials
        self._cache.clear()
        return self.profile().get("emailAddress", "your account")

    def _token(self) -> str:
        if self._creds is None:
            if not self.token_file.exists():
                raise GoogleError("Google isn't connected yet. Connect it on the Apps page")
            from google.oauth2.credentials import Credentials
            self._creds = Credentials.from_authorized_user_file(str(self.token_file), SCOPES)
        c = self._creds
        if getattr(c, "expired", False) and getattr(c, "refresh_token", None):
            from google.auth.transport.requests import Request
            try:
                c.refresh(Request())
            except Exception as exc:  # noqa: BLE001
                raise GoogleError("The Google sign-in has expired. Sign in again on the Apps page") from exc
            private.keep(self.token_file, c.to_json())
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
            raise GoogleError("The Google sign-in has expired. Sign in again on the Apps page")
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
        host = e.get("organizer") or {}
        return {"id": e.get("id"), "title": e.get("summary") or "(no title)", "all_day": all_day,
                "start": start.get("dateTime") or start.get("date"), "end": end.get("dateTime") or end.get("date"),
                "location": e.get("location"), "link": e.get("htmlLink"),
                "free": e.get("transparency") == "transparent",
                "invited_by": None if host.get("self") else host.get("displayName") or host.get("email"),
                "unanswered": _answer(e) == "needsAction"}

    def events(self, start: datetime, end: datetime, *, cached: bool = False) -> list[dict]:
        """What's on in that time, without what was cancelled or what you declined."""
        def fetch():
            data = self._call("GET", f"{CAL}/calendars/primary/events", params={
                "timeMin": start.isoformat(), "timeMax": end.isoformat(), "singleEvents": "true",
                "orderBy": "startTime", "maxResults": 50})
            return [self._event(e) for e in data.get("items", [])
                    if e.get("status") != "cancelled" and _answer(e) != "declined"]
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


def _answer(event: dict) -> str:
    """What you answered to an invitation: accepted, tentative, declined or needsAction. Empty for your own events."""
    return next((str(a.get("responseStatus") or "") for a in event.get("attendees") or [] if a.get("self")), "")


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
        return ["Their calendar and email aren't connected, so you can't see meetings, events or mail. If they ask about "
                "those, say so, and offer to connect them (connect_app with google)."]
    try:
        end = now.replace(hour=23, minute=59, second=0, microsecond=0)
        evs = g.events(now, end, cached=True)
    except GoogleError:
        return []
    if not evs:
        return ["Calendar: nothing else today."]
    return ["Calendar, rest of today: " + "; ".join(f"{clock(e['start'], g.tz)} {_in_short(e)}" for e in evs[:6])]


def _in_short(e: dict) -> str:
    """An event's title for the model, which reads it before every answer. Anyone can send an invitation and write what
    they like in it, so one you haven't answered goes without its title. calendar_agenda has it, as other people's words."""
    if e["unanswered"]:
        return "(an invitation they haven't answered yet)"
    title = " ".join(_LINK.sub("", e["title"]).split()) or "(no title)"
    return title if len(title) <= TITLE_CHARS else title[:TITLE_CHARS].rstrip() + "…"


def _sender(value: str) -> str:
    m = re.match(r'\s*"?([^"<]+?)"?\s*<', value)
    return m.group(1) if m else value.split("@")[0]


def to_json(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, default=str)
