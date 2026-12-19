"""Text to speech for the voice-note rung, with Piper (local, free).

Optional. Set PIPER_MODEL to a downloaded voice (e.g. en_IN-...onnx or en_US-lessac-medium.onnx)
and have the `piper` command on PATH. With ffmpeg installed too, the note is sent as a
Telegram voice bubble; without it, as an audio file. With neither, the rung is sent as text.
"""
from __future__ import annotations

import logging
import shutil
import subprocess
import tempfile
from pathlib import Path

log = logging.getLogger(__name__)


def speak(text: str, model: str | None) -> tuple[Path, bool] | None:
    """Returns (file, is_ogg_voice) or None if speech isn't set up."""
    if not model or not shutil.which("piper"):
        return None
    out = Path(tempfile.mkdtemp()) / "note.wav"
    try:
        subprocess.run(["piper", "--model", model, "--output_file", str(out)],
                       input=text.encode("utf-8"), check=True, capture_output=True, timeout=60)
    except (subprocess.SubprocessError, OSError) as exc:
        log.warning("piper failed: %s", exc)
        return None
    if shutil.which("ffmpeg"):
        ogg = out.with_suffix(".ogg")
        try:
            subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(out), "-c:a", "libopus", str(ogg)],
                           check=True, capture_output=True, timeout=60)
            return ogg, True
        except (subprocess.SubprocessError, OSError):
            pass
    return out, False
