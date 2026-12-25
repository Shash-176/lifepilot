"""Searching the public MCP registry, for apps that aren't in LifePilot's own short list.

Anyone can publish there, so a result says who published it (the registry checks that the publisher owns the web
address or GitHub account in its name), and nothing is connected until you choose it.
"""
from __future__ import annotations

from typing import Any
from urllib.parse import urlsplit

import httpx

REGISTRY = "https://registry.modelcontextprotocol.io/v0.1/servers"


class RegistryError(RuntimeError):
    """The registry couldn't be searched. The message is safe to show."""


def search(query: str, *, limit: int = 12, client: httpx.Client | None = None) -> list[dict[str, Any]]:
    own = client is None
    http = client or httpx.Client(timeout=15)
    try:
        r = http.get(REGISTRY, params={"search": query, "limit": 50, "version": "latest"})
        r.raise_for_status()
        rows = r.json().get("servers") or []
    except (httpx.HTTPError, ValueError, AttributeError) as exc:
        raise RegistryError("I couldn't search the app directory right now") from exc
    finally:
        if own:
            http.close()
    out, seen = [], set()
    for row in rows:
        found = _entry(row)
        if found and found["url"] not in seen:
            seen.add(found["url"])
            out.append(found)
    return out[:limit]


def _entry(row: dict[str, Any]) -> dict[str, Any] | None:
    """One result, or None when it can't be used from here (it runs as a local program, or needs filling in)."""
    s = row.get("server") or {}
    meta = (row.get("_meta") or {}).get("io.modelcontextprotocol.registry/official") or {}
    if meta.get("status") not in (None, "active"):
        return None
    for remote in s.get("remotes") or []:
        url = str(remote.get("url") or "")
        if remote.get("type") != "streamable-http" or urlsplit(url).scheme != "https" or "{" in url:
            continue
        needed = [h for h in remote.get("headers") or [] if h.get("isRequired") or h.get("isSecret")]
        if len(needed) > 1:
            continue
        name = str(s.get("name") or "")
        return {"name": str(s.get("title") or name.split("/")[-1])[:60], "about": str(s.get("description") or "")[:200],
                "url": url, "publisher": publisher(name), "sign_in": "key" if needed else "auto",
                "header": str(needed[0].get("name") or "Authorization") if needed else "",
                "key_help": str(needed[0].get("description") or "")[:200] if needed else ""}
    return None


def publisher(name: str) -> str:
    """com.notion/mcp is published by whoever owns notion.com; io.github.asha/x by the GitHub user asha."""
    space = name.split("/")[0]
    if space.startswith("io.github."):
        return f"{space.removeprefix('io.github.')} on GitHub"
    return ".".join(reversed(space.split(".")))
