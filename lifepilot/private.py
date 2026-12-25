"""Files that hold something of yours: your day, your money, your sign-ins and keys."""
from __future__ import annotations

import logging
import os
import re
import subprocess
from pathlib import Path

log = logging.getLogger(__name__)

_WINDOWS_ITSELF = ("S-1-5-18", "S-1-5-32-544")      # the system and the administrators, who can read everything anyway


def keep(path: Path, text: str) -> None:
    """Writes a file with a sign-in or a key: readable only by you, and never half written."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fresh = path.with_name(path.name + ".new")
    fresh.unlink(missing_ok=True)
    with os.fdopen(os.open(fresh, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(fresh, path)


def only_yours(path: Path) -> None:
    """Keeps the other accounts on this computer out of a file, or out of a folder with everything in it.

    On Windows a second drive is open to every account unless a folder says otherwise. Best effort: some drives can't
    keep anyone out, and a folder that belongs to someone else stays as it is.
    """
    here = path.resolve()
    if not here.exists():
        return
    try:
        if os.name == "nt":
            _only_yours_on_windows(here)
        else:
            here.chmod(0o700 if here.is_dir() else 0o600)
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        log.warning("Other accounts on this computer may be able to read %s (%s).", here, type(exc).__name__)


def _only_yours_on_windows(path: Path) -> None:
    if "(I)" not in _run("icacls", str(path)):       # nothing comes from the drive or the folder above any more
        return
    you = _run("whoami", "/user", "/fo", "csv", "/nh").strip().rpartition(",")[2].strip('"')
    if not re.fullmatch(r"S-1-[\d-]+", you):
        raise ValueError("no account")
    everything = "(OI)(CI)F" if path.is_dir() else "F"
    # First let you in, and only when that worked close it to the rest.
    _run("icacls", str(path), "/grant:r", *(f"*{who}:{everything}" for who in (you, *_WINDOWS_ITSELF)))
    _run("icacls", str(path), "/inheritance:r")


def _run(*command: str) -> str:
    return subprocess.run(command, capture_output=True, text=True, errors="replace", timeout=60, check=True,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
