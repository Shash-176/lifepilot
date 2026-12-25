"""Small pages the server writes itself: signing in to an app, and how that went.

They open in whatever browser you tapped the link with, so they carry no token and load nothing from elsewhere.
"""
from __future__ import annotations

from html import escape
from urllib.parse import urlsplit

from fastapi.responses import HTMLResponse

_HEADERS = {"Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; "
                                       "form-action 'none'; frame-ancestors 'none'",
            "Referrer-Policy": "no-referrer", "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}

_STYLE = """:root{color-scheme:dark;--bg:#0a0e14;--ink:#e8eef6;--dim:#93a1b3;--accent:#58c4dc}
*{box-sizing:border-box}body{margin:0;min-height:100vh;display:grid;place-items:center;background:var(--bg);
color:var(--ink);font:17px/1.55 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;padding:24px}
main{max-width:26rem;width:100%}h1{font-size:1.5rem;line-height:1.25;margin:0 0 .6rem;text-wrap:balance}
p{margin:0 0 1.4rem;color:var(--dim)}a.go{display:block;text-align:center;background:var(--accent);color:#04212a;
font-weight:600;text-decoration:none;padding:.95rem 1.2rem;border-radius:14px}a.back{color:var(--accent)}
a:focus-visible{outline:3px solid var(--ink);outline-offset:3px}"""


def _page(title: str, body: str, status: int = 200) -> HTMLResponse:
    return HTMLResponse(
        f'<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" '
        f'content="width=device-width,initial-scale=1"><title>{escape(title)}</title><style>{_STYLE}</style></head>'
        f"<body><main><h1>{escape(title)}</h1>{body}</main></body></html>", status_code=status, headers=_HEADERS)


def message(title: str, text: str, *, status: int = 200, back: str = "/chat") -> HTMLResponse:
    where = {"/apps": "Open Apps"}.get(back, "Back to LifePilot")
    return _page(title, f'<p>{escape(text)}</p><a class="back" href="{escape(back, quote=True)}">{where}</a>', status)


def sign_in(app: str, url: str) -> HTMLResponse:
    """The last page before the app's own sign-in. The address is shown, so you can see where you're going."""
    host = urlsplit(url).hostname or app
    if urlsplit(url).scheme not in ("http", "https"):
        return message(f"{app} can't be connected", "Its sign-in address isn't a web page.", status=502, back="/apps")
    return _page(f"Connect {app} to LifePilot", f"<p>You'll sign in on {escape(app)}'s own page ({escape(host)}) and "
                 "choose what LifePilot may see. Your password stays there; LifePilot only gets a key it can use, "
                 f'and you can take it back any time.</p><a class="go" rel="noreferrer" '
                 f'href="{escape(url, quote=True)}">Continue to {escape(app)}</a>')
