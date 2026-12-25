"""Letting your devices in.

Every request needs your server token. You rarely have to type it: `lets_in` hands it to the devices that are plainly
yours, which are

* a browser on the computer LifePilot runs on, opened at http://localhost or http://127.0.0.1;
* a device signed in to your own Tailscale account. Tailscale Serve puts the visitor's login on each request and
  strips any copy a visitor adds. It only counts from this computer's own Tailscale and under its own address, for the
  account the computer itself is signed in to. Someone you share the computer with has another login, and still needs
  the token.

`LIFEPILOT_TRUST_MY_DEVICES=false` turns that off. Any other browser can use a QR code:

    python -m lifepilot pair            # opens a page with the QR code, deletes it when you press Enter
    python -m lifepilot pair --ascii    # prints the QR code in the terminal instead

The link is <server address>/talk#token=<token>. The part after # never leaves the phone: the
browser reads it, saves the token, and removes it from the address bar. Anyone who scans the code
gets your token, so show it only to your own phone.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import time
import webbrowser
from html import escape
from pathlib import Path
from typing import Mapping
from urllib.parse import quote, urlsplit

from .config import Settings


HERE = frozenset({"127.0.0.1", "::1", "localhost"})
KEPT_S = 600
_kept: tuple[float, dict] = (float("-inf"), {})


def _tailscale() -> dict:
    """What Tailscale says about this computer, or nothing when it isn't running."""
    exe = shutil.which("tailscale")
    if not exe:
        return {}
    try:
        out = subprocess.run([exe, "status", "--json"], capture_output=True, text=True, timeout=10)
        status = json.loads(out.stdout)
    except (OSError, ValueError, subprocess.SubprocessError):
        return {}
    return status if isinstance(status, dict) else {}


def _status() -> dict:
    """The same, asked again only every ten minutes."""
    global _kept
    if not _kept[1] or time.monotonic() - _kept[0] > KEPT_S:
        _kept = (time.monotonic(), _tailscale())
    return _kept[1]


def _name(status: dict) -> str:
    return str((status.get("Self") or {}).get("DNSName") or "").rstrip(".").lower()


def server_address(s: Settings) -> str:
    """LIFEPILOT_PUBLIC_URL, else this computer's Tailscale name, else localhost."""
    if s.public_url:
        return s.public_url
    name = _name(_tailscale())
    return f"https://{name}" if name else f"http://127.0.0.1:{s.port}"


def owner() -> str:
    """The Tailscale login this computer is signed in with, or "" if there is none."""
    status = _status()
    user = (status.get("User") or {}).get(str((status.get("Self") or {}).get("UserID"))) or {}
    return str(user.get("LoginName") or "").lower()


def lets_in(s: Settings, client: str | None, headers: Mapping[str, str]) -> bool:
    """Whether a request plainly comes from a device of yours, so it may have the token.

    Only when the server listens to nothing but this computer, so that whatever arrives came through it. Only with a
    header that a page on another website can't send. And only under one of this computer's own names, because a website
    could point its own name here, and then its pages could send any header.
    """
    if not s.trust_my_devices or s.host not in HERE or headers.get("x-lifepilot") != "pair":
        return False
    try:
        asked = urlsplit("//" + headers.get("host", "")).hostname or ""
    except ValueError:
        return False
    login = headers.get("tailscale-user-login", "").strip().lower()
    if login:
        return login == owner() and asked.rstrip(".") in {_name(_status()), urlsplit(s.public_url).hostname} - {"", None}
    if any(h in headers for h in ("x-forwarded-for", "x-forwarded-host", "forwarded", "via")):
        return False
    return client in HERE and asked in HERE


def link(s: Settings, page: str = "talk") -> str:
    if not s.api_token:
        raise SystemExit("LIFEPILOT_API_TOKEN is empty. Set it in .env first (the Windows install script does).")
    return f"{server_address(s)}/{page}#token={quote(s.api_token, safe='')}"


def qr_svg(data: str) -> str:
    try:
        import qrcode
        import qrcode.image.svg
    except ImportError as exc:  # pragma: no cover - depends on the install
        raise SystemExit('The QR code needs one more package: pip install "lifepilot[server]"') from exc
    return qrcode.make(data, image_factory=qrcode.image.svg.SvgPathImage, box_size=10, border=2).to_string(
        encoding="unicode")


def page(address: str, svg: str) -> str:
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>Pair your phone with LifePilot</title>
<style>
  :root {{ color-scheme: light dark; }}
  body {{ font: 17px/1.5 system-ui, sans-serif; max-width: 34rem; margin: 2rem auto; padding: 0 1rem; text-align: center; }}
  .qr {{ background: white; display: inline-block; padding: 1rem; border-radius: 1rem; }}
  .qr svg {{ width: min(80vw, 22rem); height: auto; display: block; }}
  p {{ color: color-mix(in srgb, CanvasText 70%, Canvas); }}
</style></head><body>
<h1>Pair your phone</h1>
<p>Turn Tailscale on on your phone, then scan this with the phone's camera. LifePilot opens, already
let in.</p>
<div class="qr">{svg}</div>
<p>It opens {escape(address)}/talk</p>
<p>This code holds your server token. Show it only to your own phone, then close this page.</p>
</body></html>"""


def run(s: Settings, args: list[str]) -> int:
    url = link(s)
    if "--ascii" in args:
        try:
            import qrcode
        except ImportError:
            raise SystemExit('The QR code needs one more package: pip install "lifepilot[server]"')
        qr = qrcode.QRCode(border=2)
        qr.add_data(url)
        qr.print_ascii(invert=True)
        print(f"Scan this with your phone. It opens {server_address(s)}/talk with your token filled in.")
        return 0
    path = Path(s.db_path).parent / "pair.html"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(page(server_address(s), qr_svg(url)), encoding="utf-8")
    try:
        webbrowser.open(path.resolve().as_uri())
        print("A page with the QR code is open in your browser. Scan it with your phone.")
        try:
            input("Press Enter when your phone shows LifePilot, and I'll delete the page… ")
        except EOFError:
            time.sleep(120)
    finally:
        time.sleep(1)   # let the browser finish reading the file
        path.unlink(missing_ok=True)
    print("Deleted. Your phone remembers the token.")
    return 0
