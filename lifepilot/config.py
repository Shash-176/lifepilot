"""Settings, read once from environment variables (or a .env file)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo


FROM_DOTENV: set[str] = set()      # names read from .env: LifePilot's own, never passed on to other programs


def _load_dotenv(path: Path) -> None:
    """Tiny .env loader so we don't need python-dotenv. Existing env wins."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        FROM_DOTENV.add(key.strip())
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def _parse_time(value: str, default: time) -> time:
    try:
        h, m = value.split(":")
        return time(int(h), int(m))
    except (ValueError, AttributeError):
        return default


def _bool(value: str | None, default: bool) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


@dataclass
class Settings:
    db_path: Path = Path("data/lifepilot.db")
    timezone: ZoneInfo = field(default_factory=lambda: ZoneInfo("Asia/Kolkata"))

    telegram_token: str = ""
    telegram_user_id: int | None = None  # only this Telegram user may talk to the bot

    # Router: "rules" (free, offline), "claude" (Anthropic API) or "ollama" (local model)
    router: str = "rules"
    claude_model: str = "claude-opus-5-5"
    ollama_url: str = "http://localhost:11434"
    ollama_model: str = "qwen3.5:4b"   # fits a 4 GB graphics card; see docs/local-models.md

    # The conversation (chat page, Telegram free text): auto | gemini | claude | ollama | off
    chat: str = "auto"                 # auto = Gemini if GOOGLE_API_KEY is set, else no model (rules only)
    chat_model: str = ""               # default per provider; Gemini's are in chatmodels.py

    search: str = "free"               # the web: free (services that need no key) | google (needs a paid key) | off

    # Voice notes -> text (faster-whisper, runs locally)
    whisper_model: str = "small"

    # Chief of staff
    shadow_mode: bool = False  # practice: its own suggestions are only written down, for you to grade
    debrief_time: time = time(22, 0)
    morning_time: time = time(8, 0)      # the starting routines; change them later in the chat
    checkin_time: time = time(14, 0)
    weekly_time: time = time(19, 0)      # Sundays
    wrapup_time: time = time(21, 0)      # the evening wrap-up call, only when something is still open
    language: str = "auto"               # auto | english | hindi | hinglish: how the assistant talks to you
    distractions: str = ""               # apps/sites that count as drifting; empty = a built-in list
    distraction_min: int = 8             # minutes on one before a nudge, while a timebox runs
    quiet_start: time = time(23, 0)
    quiet_end: time = time(7, 30)
    interruption_budget: int = 4  # max proactive pings per day
    check_every_min: int = 1      # how often it looks at your deadlines; it speaks up once per step (agents/chief.py)
    day_end: time = time(22, 0)        # the planner doesn't schedule work past this
    deep_work_min: int = 40            # this long in one app = deep work; low-stakes pings wait

    # Senses and voice
    activitywatch_url: str = "http://localhost:5600"
    use_activitywatch: bool = True
    piper_model: str = ""              # path to a Piper voice for the voice-note rung

    # Server (python -m lifepilot serve)
    api_token: str = ""                # bearer token every API client must send
    trust_my_devices: bool = True      # let this computer and your own Tailscale devices in without the token (pair.py)
    host: str = "127.0.0.1"            # 0.0.0.0 inside Docker; keep it private (see docs/deploy.md)
    port: int = 8080
    public_url: str = ""               # how the phone reaches the server, e.g. https://pc.tailnet.ts.net

    # Voice calls (v0.4)
    user_name: str = ""                # how the assistant addresses you
    google_api_key: str = ""           # Gemini Live, for the voice concierge
    voice_model: str = ""              # empty: LifePilot's own choice (voice/models.py)
    voice_name: str = "Charon"
    call_max_silence_s: int = 90       # it called you: hang up after this long with nobody speaking
    talk_max_silence_s: int = 45       # you started the talk: stop listening after this long
    browser_channel: str = "auto"      # the laptop browser: auto (Edge on Windows), msedge, chrome, or "" for Chromium
    google_client_file: str = ""       # OAuth client JSON for Calendar and Gmail; default data/google-client.json
    fcm_service_account: str = ""      # path to a Firebase service-account JSON, to ring the phone
    fcm_project_id: str = ""           # defaults to the one in the JSON
    # Empty: over Tailscale or the home network no STUN server is needed, and waiting for one
    # that doesn't answer delays every call by 5 seconds.
    ice_servers: list[str] = field(default_factory=list)

    @classmethod
    def from_env(cls, env_file: str | Path = ".env") -> "Settings":
        _load_dotenv(Path(env_file))
        e = os.environ.get
        s = cls()
        s.db_path = Path(e("LIFEPILOT_DB", str(s.db_path)))
        s.timezone = ZoneInfo(e("LIFEPILOT_TZ", "Asia/Kolkata"))
        s.telegram_token = e("TELEGRAM_BOT_TOKEN", "")
        uid = e("TELEGRAM_USER_ID", "").strip()
        s.telegram_user_id = int(uid) if uid.isdigit() else None
        s.router = e("LIFEPILOT_ROUTER", s.router).lower()
        s.claude_model = e("LIFEPILOT_CLAUDE_MODEL", s.claude_model)
        s.ollama_url = e("OLLAMA_URL", s.ollama_url)
        s.ollama_model = e("OLLAMA_MODEL", s.ollama_model)
        s.chat = e("LIFEPILOT_CHAT", s.chat).lower()
        s.chat_model = e("LIFEPILOT_CHAT_MODEL", s.chat_model)
        s.search = e("LIFEPILOT_SEARCH", s.search).lower()
        s.whisper_model = e("WHISPER_MODEL", s.whisper_model)
        s.shadow_mode = _bool(e("SHADOW_MODE"), s.shadow_mode)
        s.debrief_time = _parse_time(e("DEBRIEF_TIME", ""), s.debrief_time)
        s.morning_time = _parse_time(e("MORNING_TIME", ""), s.morning_time)
        s.checkin_time = _parse_time(e("CHECKIN_TIME", ""), s.checkin_time)
        s.weekly_time = _parse_time(e("WEEKLY_TIME", ""), s.weekly_time)
        s.wrapup_time = _parse_time(e("WRAPUP_TIME", ""), s.wrapup_time)
        s.language = e("LIFEPILOT_LANGUAGE", s.language).lower()
        s.distractions = e("DISTRACTIONS", s.distractions)
        s.distraction_min = int(e("DISTRACTION_MIN", s.distraction_min))
        s.quiet_start = _parse_time(e("QUIET_START", ""), s.quiet_start)
        s.quiet_end = _parse_time(e("QUIET_END", ""), s.quiet_end)
        s.interruption_budget = int(e("INTERRUPTION_BUDGET", s.interruption_budget))
        s.check_every_min = int(e("CHECK_EVERY_MIN", s.check_every_min))
        s.day_end = _parse_time(e("DAY_END", ""), s.day_end)
        s.deep_work_min = int(e("DEEP_WORK_MIN", s.deep_work_min))
        s.activitywatch_url = e("ACTIVITYWATCH_URL", s.activitywatch_url)
        s.use_activitywatch = _bool(e("USE_ACTIVITYWATCH"), s.use_activitywatch)
        s.piper_model = e("PIPER_MODEL", s.piper_model)
        s.api_token = e("LIFEPILOT_API_TOKEN", s.api_token)
        s.trust_my_devices = _bool(e("LIFEPILOT_TRUST_MY_DEVICES"), s.trust_my_devices)
        s.host = e("LIFEPILOT_HOST", s.host)
        s.port = int(e("LIFEPILOT_PORT", s.port))
        s.public_url = e("LIFEPILOT_PUBLIC_URL", s.public_url).rstrip("/")
        s.user_name = e("LIFEPILOT_USER_NAME", s.user_name)
        s.google_api_key = e("GOOGLE_API_KEY", s.google_api_key)
        s.voice_model = e("LIFEPILOT_VOICE_MODEL", s.voice_model)
        s.voice_name = e("LIFEPILOT_VOICE", s.voice_name)
        s.call_max_silence_s = int(e("CALL_MAX_SILENCE_S", s.call_max_silence_s))
        s.talk_max_silence_s = int(e("TALK_MAX_SILENCE_S", s.talk_max_silence_s))
        s.google_client_file = e("GOOGLE_CLIENT_FILE", s.google_client_file)
        s.browser_channel = e("LIFEPILOT_BROWSER", s.browser_channel)
        s.fcm_service_account = e("FCM_SERVICE_ACCOUNT", s.fcm_service_account)
        s.fcm_project_id = e("FCM_PROJECT_ID", s.fcm_project_id)
        if e("ICE_SERVERS"):
            s.ice_servers = [u.strip() for u in e("ICE_SERVERS", "").split(",") if u.strip()]
        return s

    def in_quiet_hours(self, t: time) -> bool:
        if self.quiet_start <= self.quiet_end:
            return self.quiet_start <= t < self.quiet_end
        return t >= self.quiet_start or t < self.quiet_end

    def quiet_minutes(self, start: datetime, end: datetime) -> float:
        """How many of the minutes between two times are quiet hours."""
        night = datetime.combine(start.date() - timedelta(days=1), self.quiet_start, start.tzinfo)
        length = datetime.combine(night.date(), self.quiet_end, start.tzinfo) - night
        if length <= timedelta(0):
            length += timedelta(days=1)
        total = 0.0
        while night < end:
            total += max(0.0, (min(end, night + length) - max(start, night)).total_seconds() / 60)
            night += timedelta(days=1)
        return total
