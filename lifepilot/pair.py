"""Pair a phone: show a QR code that opens the chat with your server token filled in.

    python -m lifepilot pair            # opens a page with the QR code, deletes it when you press Enter
    python -m lifepilot pair --ascii    # prints the QR code in the terminal instead

The link is <server address>/chat#token=<token>. The part after # never leaves the phone: the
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
from urllib.parse import quote

from .config import Settings


def server_address(s: Settings) -> str:
    """LIFEPILOT_PUBLIC_URL, else this computer's Tailscale name, else localhost."""
    if s.public_url:
        return s.public_url
    exe = shutil.which("tailscale")
    if exe:
        try:
            out = subprocess.run([exe, "status", "--json"], capture_output=True, text=True, timeout=10)
            name = (json.loads(out.stdout).get("Self") or {}).get("DNSName", "").rstrip(".")
            if name:
                return f"https://{name}"
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
    return f"http://127.0.0.1:{s.port}"


def link(s: Settings, page: str = "chat") -> str:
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
<p>Turn Tailscale on on your phone, then scan this with the phone's camera. The chat opens with your token
already filled in.</p>
<div class="qr">{svg}</div>
<p>It opens {escape(address)}/chat</p>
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
        print(f"Scan this with your phone. It opens {server_address(s)}/chat with your token filled in.")
        return 0
    path = Path(s.db_path).parent / "pair.html"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(page(server_address(s), qr_svg(url)), encoding="utf-8")
    try:
        webbrowser.open(path.resolve().as_uri())
        print("A page with the QR code is open in your browser. Scan it with your phone.")
        try:
            input("Press Enter when your phone shows the chat, and I'll delete the page… ")
        except EOFError:
            time.sleep(120)
    finally:
        time.sleep(1)   # let the browser finish reading the file
        path.unlink(missing_ok=True)
    print("Deleted. Your phone remembers the token.")
    return 0
