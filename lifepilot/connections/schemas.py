"""App tools describe their arguments in full JSON Schema; language models accept a smaller part of it.

`for_model` rewrites a schema into the plain part that Gemini, Claude and local models all take: references are
written out in place, "one of" becomes "any of", and keywords a model API might refuse are left out (what they said
moves into the description where it helps).
"""
from __future__ import annotations

from typing import Any

MAX_DEPTH = 8
DESCRIPTION_CHARS = 500
_KEEP = ("minimum", "maximum", "minItems", "maxItems")


def for_model(schema: dict[str, Any] | None) -> dict[str, Any]:
    """An object schema a model API accepts, with the same properties and required list."""
    root = schema if isinstance(schema, dict) else {}
    out = _clean(root, root, (), 0)
    if out.get("type") != "object":
        out = {"type": "object", "properties": {}}
    out.setdefault("properties", {})
    out["required"] = [r for r in out.get("required", []) if r in out["properties"]]
    return out


def _clean(s: Any, root: dict[str, Any], seen: tuple[str, ...], depth: int) -> dict[str, Any]:
    if not isinstance(s, dict):          # `true` and `{}` both mean "anything"
        return {"type": "string"}
    if "$ref" in s:
        ref = s["$ref"]
        target = _lookup(ref, root)
        if target is None or ref in seen or depth > MAX_DEPTH:
            return _described({"type": "object", "properties": {}}, s)
        return _described(_clean({**target, **{k: v for k, v in s.items() if k != "$ref"}}, root, (*seen, ref),
                                 depth + 1), s)
    if depth > MAX_DEPTH:
        return _described({"type": "string"}, s)
    if isinstance(s.get("allOf"), list):
        s = _merge(s, root)
    options = s.get("anyOf") or s.get("oneOf")
    if isinstance(options, list) and options:
        real = [o for o in options if not (isinstance(o, dict) and o.get("type") == "null")]
        if len(real) == 1:
            return _described(_clean(real[0], root, seen, depth + 1), s)
        if "properties" not in s:
            return _described({"anyOf": [_clean(o, root, seen, depth + 1) for o in real]}, s)
    kind = s.get("type")
    if isinstance(kind, list):
        kinds = [k for k in kind if k != "null"] or ["string"]
        if len(kinds) > 1:
            return _described({"anyOf": [_clean({**s, "type": k, "description": ""}, root, seen, depth + 1)
                                         for k in kinds]}, s)
        kind = kinds[0]
    if "const" in s:
        s = {**s, "enum": [s["const"]]}
    values = [v for v in s.get("enum") or [] if v is not None]
    if kind is None:
        kind = "object" if "properties" in s else "array" if "items" in s else _type_of(values)
    out: dict[str, Any] = {"type": kind}
    if values and kind == "string" and all(isinstance(v, str) for v in values):
        out["enum"] = values
    if kind == "object":
        out["properties"] = {k: _clean(v, root, seen, depth + 1) for k, v in (s.get("properties") or {}).items()}
        required = [r for r in s.get("required") or [] if r in out["properties"]]
        if required:
            out["required"] = required
    elif kind == "array":
        out["items"] = _clean(s.get("items") or {"type": "string"}, root, seen, depth + 1)
    for k in _KEEP:
        if isinstance(s.get(k), (int, float)) and not isinstance(s.get(k), bool):
            out[k] = s[k]
    return _described(out, s)


def _described(out: dict[str, Any], s: dict[str, Any]) -> dict[str, Any]:
    """Carry the description over, with what the kept keywords can't say."""
    text = s.get("description") if isinstance(s.get("description"), str) else out.get("description", "")
    extra = []
    if isinstance(s.get("format"), str):
        extra.append(f"format {s['format']}")
    if s.get("default") not in (None, "", [], {}):
        extra.append(f"default {s['default']}")
    values = [v for v in s.get("enum") or [] if v is not None]
    if values and "enum" not in out:
        extra.append("one of " + ", ".join(map(str, values[:20])))
    if extra and not text.endswith(")"):
        text = f"{text} ({'; '.join(extra)})".strip()
    if text:
        out["description"] = text[:DESCRIPTION_CHARS]
    return out


def _lookup(ref: Any, root: dict[str, Any]) -> dict[str, Any] | None:
    if not isinstance(ref, str) or not ref.startswith("#/"):
        return None
    node: Any = root
    for part in ref[2:].split("/"):
        node = node.get(part.replace("~1", "/").replace("~0", "~")) if isinstance(node, dict) else None
    return node if isinstance(node, dict) else None


def _merge(s: dict[str, Any], root: dict[str, Any]) -> dict[str, Any]:
    """allOf as one schema: properties and required lists together, the rest from whichever has it."""
    out = {k: v for k, v in s.items() if k != "allOf"}
    props, required = dict(s.get("properties") or {}), list(s.get("required") or [])
    for part in s["allOf"]:
        if isinstance(part, dict) and "$ref" in part:
            part = _lookup(part["$ref"], root) or {}
        if not isinstance(part, dict):
            continue
        props.update(part.get("properties") or {})
        required += part.get("required") or []
        for k, v in part.items():
            out.setdefault(k, v)
    if props:
        out["type"], out["properties"], out["required"] = "object", props, list(dict.fromkeys(required))
    return out


def _type_of(values: list[Any]) -> str:
    if values and all(isinstance(v, bool) for v in values):
        return "boolean"
    if values and all(isinstance(v, int) and not isinstance(v, bool) for v in values):
        return "integer"
    return "string"
