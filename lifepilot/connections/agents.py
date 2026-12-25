"""Handing work to another AI agent and bringing its answer back.

Four kinds, all used with whatever sign-in you already have there:

* Claude Code, Codex and Antigravity, when their command-line program is on the LifePilot computer. LifePilot runs
  the program as you would, in a folder of its own (`data/agents/<name>`), and never sees or handles its sign-in.
* an agent on the network that speaks A2A (a2a.py), added by its address;
* any other program, listed in `data/connections/local.json` on the LifePilot computer. That file is the only way to
  add one, so nobody can use the API to run a program there.

The request goes in through standard input, never as part of a command, and LifePilot's own keys are left out of
the program's environment.
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import signal
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping

from .. import config
from . import a2a

log = logging.getLogger(__name__)

TIMEOUT_S = 15 * 60
WINDOWS = sys.platform == "win32"
ANSWER_CHARS = 60_000
# Names that are LifePilot's own, or that would make another agent bill an API key instead of using your sign-in.
_PRIVATE = ("LIFEPILOT_", "TELEGRAM_", "FCM_", "CLAUDE_CODE_")
_PRIVATE_NAMES = {"GOOGLE_API_KEY", "GEMINI_API_KEY", "ANTHROPIC_API_KEY", "OPENAI_API_KEY", "CLAUDECODE"}


class AgentError(RuntimeError):
    """The agent couldn't do it. The message is safe to show or say."""


@dataclass
class Answer:
    text: str
    session: str | None = None          # how to carry on the same conversation next time
    files: list[str] = field(default_factory=list)
    asks: bool = False                  # it's waiting for more from you


def program(name: str) -> str | None:
    """Where a command-line agent is installed, also when the server runs without your usual PATH."""
    found = shutil.which(name)
    if found:
        return found
    home = Path.home()
    places = [home / ".local/bin", home / ".claude/local", home / ".npm-global/bin", Path("/opt/homebrew/bin"),
              Path("/usr/local/bin")]
    if WINDOWS:
        places += [Path(os.environ.get("APPDATA", home / "AppData/Roaming")) / "npm",
                   Path(os.environ.get("LOCALAPPDATA", home / "AppData/Local")) / "Programs" / name]
    return shutil.which(name, path=os.pathsep.join(map(str, places)))


def clean_env() -> dict[str, str]:
    """This computer's environment without LifePilot's keys."""
    return {k: v for k, v in os.environ.items()
            if k not in config.FROM_DOTENV and k not in _PRIVATE_NAMES and not k.startswith(_PRIVATE)}


# ------------------------------------------------------------------ running a program
def run_program(argv: list[str], text: str, *, folder: Path, timeout: float,
                cancelled: Callable[[], bool] = lambda: False) -> tuple[int, str, str]:
    """Run it with `text` as its input. Stops the whole process tree when cancelled or out of time."""
    folder.mkdir(parents=True, exist_ok=True)
    extra: dict[str, Any] = {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)} if WINDOWS \
        else {"start_new_session": True}
    try:
        p = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             cwd=folder, env=clean_env(), text=True, encoding="utf-8", errors="replace", **extra)
    except OSError as exc:
        raise AgentError("its program couldn't be started") from exc
    until = time.monotonic() + timeout
    given: str | None = text
    try:
        while True:
            try:
                out, err = p.communicate(given, timeout=0.5)
                return p.returncode, out, err
            except subprocess.TimeoutExpired:
                given = None
                if cancelled():
                    raise AgentError("stopped") from None
                if time.monotonic() > until:
                    raise AgentError(f"it took longer than {round(timeout / 60)} minutes") from None
    finally:
        if p.poll() is None:
            _stop(p)


def _stop(p: subprocess.Popen) -> None:
    try:
        if WINDOWS:
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True, timeout=10, check=False)
        else:
            os.killpg(p.pid, signal.SIGKILL)
    except (OSError, subprocess.SubprocessError):
        p.kill()
    try:
        p.communicate(timeout=5)
    except (subprocess.TimeoutExpired, ValueError):
        pass


# ------------------------------------------------------------------ the agents
def ask(agent: Mapping[str, Any], request: str, *, folder: Path, session: str | None = None,
        timeout: float = TIMEOUT_S, cancelled: Callable[[], bool] = lambda: False) -> Answer:
    """Ask one agent. `agent` has `how`: claude | codex | antigravity | a2a | program."""
    before = _files(folder)
    how = agent["how"]
    if how == "a2a":
        return _ask_a2a(agent, request, session, timeout, cancelled)
    argv0 = program(agent["program"])
    if argv0 is None:
        raise AgentError(f"{agent['name']} isn't installed on the LifePilot computer")
    run = lambda argv, text: run_program([argv0, *argv], text, folder=folder, timeout=timeout,  # noqa: E731
                                         cancelled=cancelled)
    answer = {"claude": _ask_claude, "codex": _ask_codex, "antigravity": _ask_antigravity,
              "program": _ask_program}[how](run, argv0, agent, request, session)
    answer.text = answer.text.strip()[:ANSWER_CHARS]
    answer.files = sorted(name for name, at in _files(folder).items() if before.get(name) != at)[:20]
    if not answer.text and not answer.files:
        raise AgentError("it finished without an answer")
    return answer


def _ask_claude(run, _argv0, agent, request, session) -> Answer:
    argv = ["-p", "--output-format", "json", "--permission-mode", "acceptEdits", "--allowedTools", "WebSearch,WebFetch"]
    code, out, err = run([*argv, *(["--resume", session] if session else [])], request)
    data = _last_json(out)
    if data is None and session:        # the earlier conversation is gone: start a new one
        code, out, err = run(argv, request)
        data = _last_json(out)
    if data is None:
        raise AgentError(_why(agent, code, out, err))
    if data.get("is_error"):
        raise AgentError(_why(agent, code, str(data.get("result") or ""), err))
    return Answer(str(data.get("result") or ""), data.get("session_id"))


def _ask_codex(run, _argv0, agent, request, _session) -> Answer:
    code, out, err = run(["exec", "--sandbox", "workspace-write", "--skip-git-repo-check", "-"], request)
    if code != 0:
        raise AgentError(_why(agent, code, out, err))
    return Answer(out)


def _ask_antigravity(run, argv0, agent, request, _session) -> Answer:
    # It takes the request as an argument. A Windows batch file would let the text run commands, so that's refused.
    if argv0.lower().endswith((".cmd", ".bat")):
        raise AgentError("its program is a batch file, which I can't pass your words to safely")
    code, out, err = run(["-p", request[:20_000], "--output-format", "json"], "")
    data = _last_json(out)
    if data is None:
        raise AgentError(_why(agent, code, out, err))
    text = str(data.get("response") or "")
    if code != 0 or (not text and str(data.get("status", "")).lower() not in ("", "success", "completed")):
        raise AgentError(_why(agent, code, text, err))
    return Answer(text)


def _ask_program(run, _argv0, agent, request, _session) -> Answer:
    code, out, err = run(list(agent.get("args") or []), request)
    if code != 0:
        raise AgentError(_why(agent, code, out, err))
    return Answer(out)


def _ask_a2a(agent, request, session, timeout, cancelled) -> Answer:
    headers = {"Authorization": f"Bearer {agent['key']}"} if agent.get("key") else {}
    try:
        card = a2a.read_card(agent["url"], headers=headers)
        r = a2a.ask(card, request, context=session, headers=headers, timeout=timeout, cancelled=cancelled)
    except a2a.A2AError as exc:
        raise AgentError(str(exc)) from exc
    if r.state in ("failed", "rejected", "canceled", "auth_required"):
        words = {"failed": "it couldn't finish", "rejected": "it declined", "canceled": "stopped",
                 "auth_required": "it needs a sign-in I can't do from here"}[r.state]
        raise AgentError(f"{words}: {r.text[:200]}" if r.text else words)
    return Answer(r.text[:ANSWER_CHARS], r.context, asks=r.state == "input_required")


def _last_json(out: str) -> dict[str, Any] | None:
    """The JSON object a program printed, ignoring anything it printed before."""
    for text in (out.strip(), *reversed(out.strip().splitlines())):
        try:
            data = json.loads(text)
        except ValueError:
            continue
        if isinstance(data, dict):
            return data
    return None


def _why(agent: Mapping[str, Any], code: int, out: str, err: str) -> str:
    said = " ".join((out.strip() or err.strip()).split())
    low = (out + err).lower()
    if any(w in low for w in ("not logged in", "log in", "login", "sign in", "unauthorized", "authenticate", "api key")):
        return f"{agent['name']} isn't signed in on the LifePilot computer. Open it there once and sign in"
    if any(w in low for w in ("usage limit", "rate limit", "limit reached", "quota")):
        return f"{agent['name']} has reached its usage limit for now"
    log.info("%s ended with code %s: %s", agent["name"], code, said[:500])
    return f"it stopped with an error: {said[:200]}" if said else f"it stopped with an error (code {code})"


def _files(folder: Path) -> dict[str, float]:
    """Files in the agent's folder and when each was last changed (hidden folders and packages left out)."""
    out: dict[str, float] = {}
    if not folder.is_dir():
        return out
    for base, dirs, names in os.walk(folder):
        dirs[:] = [d for d in dirs if not d.startswith(".") and d not in ("node_modules", "__pycache__", "venv")]
        for n in names:
            if n.startswith("."):
                continue
            p = Path(base) / n
            try:
                out[p.relative_to(folder).as_posix()] = p.stat().st_mtime
            except OSError:
                continue
        if len(out) > 5000:
            break
    return out
