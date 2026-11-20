"""Validation and normalisation of custom field values against the configured field definitions."""

from __future__ import annotations

import math
import re
import uuid
from datetime import date
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from almlight.core.errors import ValidationFailed
from almlight.modules.identity.models import User
from almlight.modules.projects.metamodel import FieldDef, eval_formula

MAX_STRING = 2000
MAX_TEXT = 200_000
MAX_STEPS = 300
MAX_PAIRS = 50
MAX_VALUE = 200
_KV_KEY = re.compile(r"^[A-Za-z][A-Za-z0-9_.-]{0,63}$")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


def keyvalue_pairs(value: Any) -> list[dict[str, str]]:
    """The ordered ``[{"key", "value"}]`` list of a ``keyvalue`` field value, validated.

    Accepts that list, a ``{key: value}`` object, or the text ``key=value; key=value`` (what the Excel / CSV export
    writes). Keys start with a letter and are unique (case-sensitive); at most 50 pairs; values are text of at most 200
    characters without control characters or ';'.
    """
    if isinstance(value, str):
        pairs: list[Any] = []
        for part in value.split(";"):
            if part.strip():
                k, eq, v = part.partition("=")
                if not eq:
                    raise ValueError(f"'{part.strip()[:40]}' is not written key=value")
                pairs.append({"key": k.strip(), "value": v.strip()})
        value = pairs
    elif isinstance(value, dict):
        value = [{"key": k, "value": v} for k, v in value.items()]
    if not isinstance(value, list):
        raise ValueError("must be a list of key/value pairs")
    if len(value) > MAX_PAIRS:
        raise ValueError(f"may have at most {MAX_PAIRS} pairs")
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for pair in value:
        if not isinstance(pair, dict) or set(pair) - {"key", "value"} or "key" not in pair:
            raise ValueError("pairs must be objects with 'key' and 'value'")
        key, val = pair["key"], pair.get("value", "")
        if not isinstance(key, str) or not _KV_KEY.fullmatch(key):
            raise ValueError("has a key that is not a name (a letter, then letters, digits, '_', '.' or '-'; at most "
                             "64 characters)")
        if key in seen:
            raise ValueError(f"has the key '{key}' twice")
        seen.add(key)
        if not isinstance(val, str):
            raise ValueError(f"has a value for '{key}' that is not text")
        val = val.strip()
        if len(val) > MAX_VALUE:
            raise ValueError(f"has a value for '{key}' longer than {MAX_VALUE} characters")
        if _CONTROL.search(val):
            raise ValueError(f"has a value for '{key}' with control characters")
        if ";" in val:
            raise ValueError(f"has a value for '{key}' with a ';' (it separates the pairs in the text form)")
        out.append({"key": key, "value": val})
    return out


def keyvalue_text(value: Any) -> str:
    """``key=value; key=value`` — how a keyvalue field is shown in a table cell or a document."""
    if not isinstance(value, list):
        return ""
    return "; ".join(f"{p.get('key', '')}={p.get('value', '')}" for p in value if isinstance(p, dict))


def _coerce(db: Session, f: FieldDef, value: Any) -> Any:
    t = f.type
    if t in ("string", "url"):
        if not isinstance(value, str):
            raise ValueError("must be a string")
        value = value.strip()
        if len(value) > MAX_STRING:
            raise ValueError(f"must be at most {MAX_STRING} characters")
        if t == "url" and value and not re.match(r"^https?://", value):
            raise ValueError("must start with http:// or https://")
        if f.pattern and value and not re.fullmatch(f.pattern, value):
            raise ValueError(f"must match {f.pattern}")
        return value
    if t == "text":
        if not isinstance(value, str):
            raise ValueError("must be a string")
        if len(value) > MAX_TEXT:
            raise ValueError("is too long")
        return value
    if t == "integer":
        if isinstance(value, bool):
            raise ValueError("must be an integer")
        if isinstance(value, str) and re.fullmatch(r"-?\d+", value.strip()):
            return _bounded(f, int(value))
        if isinstance(value, int) or (isinstance(value, float) and value.is_integer()):
            return _bounded(f, int(value))
        raise ValueError("must be an integer")
    if t == "number":
        if isinstance(value, bool):
            raise ValueError("must be a number")
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            raise ValueError("must be a number") from None
        if not math.isfinite(number):  # "nan", "inf": no number, and JSON / JSONB cannot hold them
            raise ValueError("must be a number")
        return _bounded(f, number)
    if t == "diagram":
        return _diagram(value)
    if t == "keyvalue":
        return keyvalue_pairs(value)
    if t == "steps":
        if not isinstance(value, list):
            raise ValueError("must be a list of steps")
        if len(value) > MAX_STEPS:
            raise ValueError(f"may have at most {MAX_STEPS} steps")
        steps = []
        for s in value:
            if isinstance(s, str):
                s = {"step": s, "expected": ""}
            if not isinstance(s, dict):
                raise ValueError("steps must be objects with 'step' and 'expected'")
            step, expected = str(s.get("step") or "").strip(), str(s.get("expected") or "").strip()
            if len(step) > 5000 or len(expected) > 5000:
                raise ValueError("a step text is too long")
            if step or expected:
                steps.append({"step": step, "expected": expected})
        return steps
    if t == "boolean":
        if isinstance(value, bool):
            return value
        if isinstance(value, str) and value.lower() in ("true", "false", "yes", "no", "1", "0"):
            return value.lower() in ("true", "yes", "1")
        raise ValueError("must be true or false")
    if t == "date":
        try:
            return date.fromisoformat(str(value)[:10]).isoformat()
        except ValueError:
            raise ValueError("must be a date (YYYY-MM-DD)") from None
    if t == "enum":
        if value not in f.option_keys():
            raise ValueError(f"must be one of {sorted(f.option_keys())}")
        return value
    if t == "multienum":
        values = value if isinstance(value, list) else [value]
        bad = [v for v in values if v not in f.option_keys()]
        if bad:
            raise ValueError(f"contains unknown options {bad}")
        return list(dict.fromkeys(values))
    if t == "tags":
        if isinstance(value, str):
            value = [v for v in re.split(r"[,\s]+", value) if v]
        if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
            raise ValueError("must be a list of strings")
        return list(dict.fromkeys(v.strip() for v in value if v.strip()))
    if t == "user":
        try:
            uid = uuid.UUID(str(value))
        except ValueError:
            raise ValueError("must be a user id") from None
        if not db.execute(select(User.id).where(User.id == uid, User.is_active.is_(True))).scalar():
            raise ValueError("unknown or inactive user")
        return str(uid)
    raise ValueError(f"unsupported field type {t}")


def _bounded(f: FieldDef, value: float) -> float:
    if f.min is not None and value < f.min:
        raise ValueError(f"must be at least {f.min:g}")
    if f.max is not None and value > f.max:
        raise ValueError(f"must be at most {f.max:g}")
    return value


def _scores(defs: list[FieldDef]) -> dict[str, dict[str, float]]:
    """Per enum field whose options all carry a score: option key -> score (what a formula computes with)."""
    return {f.key: {o.key: o.value for o in f.options if o.value is not None}
            for f in defs if f.type == "enum" and f.options and all(o.value is not None for o in f.options)}


def _numeric_view(scores: dict[str, dict[str, float]], values: dict[str, Any]) -> dict[str, Any]:
    """The values with every scored enum replaced by its option's score; others pass through."""
    if not scores:
        return values
    view = dict(values)
    for key, table in scores.items():
        if key in view:
            if view[key] in table:
                view[key] = table[view[key]]
            else:
                view.pop(key)  # an option that no longer exists is not rated
    return view


def apply_computed(defs: list[FieldDef], values: dict[str, Any]) -> dict[str, Any]:
    """Recompute formula, classification and matrix fields (in definition order) from the other values."""
    out = dict(values)
    scores = _scores(defs)
    for f in defs:
        if f.matrix:
            row, col = out.get(f.matrix.rows), out.get(f.matrix.cols)
            result = f.matrix.table.get(row, {}).get(col) if isinstance(row, str) and isinstance(col, str) else None
            if result is None or result not in f.option_keys():
                out.pop(f.key, None)
            else:
                out[f.key] = result
        elif f.formula:
            v = eval_formula(f.formula, _numeric_view(scores, out))
            if v is None:
                out.pop(f.key, None)
            else:
                out[f.key] = int(round(v)) if f.type == "integer" else round(float(v), 6)
        elif f.classify:
            base = out.get(f.classify.field)
            if isinstance(base, (int, float)) and not isinstance(base, bool):
                level = None
                for threshold, option in sorted(f.classify.bands):
                    if base >= threshold:
                        level = option
                if level is None:
                    out.pop(f.key, None)
                else:
                    out[f.key] = level
            else:
                out.pop(f.key, None)
    return out


MAX_NODES = 300
MAX_EDGES = 600
MAX_NOTE = 1000
_ID = re.compile(r"^[A-Za-z0-9_-]{1,40}$")


def _coord(value: Any, lo: float = -40_000, hi: float = 40_000) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ValueError("has a coordinate that is not a number") from None
    if number != number or number in (float("inf"), float("-inf")):  # noqa: PLR0124 — NaN check
        raise ValueError("has a coordinate that is not a number")
    return round(max(lo, min(hi, number)), 2)


def _diagram(value: Any) -> dict[str, Any]:
    """An architecture diagram: nodes that show items (or notes) and edges that show links.

    Everything a browser sends is checked here, because this is stored and rendered again later.
    """
    if not isinstance(value, dict):
        raise ValueError("must be a diagram")
    nodes_in = value.get("nodes") or []
    edges_in = value.get("edges") or []
    if not isinstance(nodes_in, list) or not isinstance(edges_in, list):
        raise ValueError("must have a list of nodes and a list of edges")
    if len(nodes_in) > MAX_NODES:
        raise ValueError(f"may show at most {MAX_NODES} elements")
    if len(edges_in) > MAX_EDGES:
        raise ValueError(f"may show at most {MAX_EDGES} relationships")
    nodes, seen = [], set()
    for n in nodes_in:
        if not isinstance(n, dict) or not _ID.match(str(n.get("id") or "")):
            raise ValueError("has a node without a usable id")
        if n["id"] in seen:
            raise ValueError(f"has the node '{n['id']}' twice")
        seen.add(n["id"])
        node = {"id": n["id"], "x": _coord(n.get("x", 0)), "y": _coord(n.get("y", 0)),
                "w": _coord(n.get("w", 180), 60, 2000), "h": _coord(n.get("h", 72), 40, 2000)}
        if n.get("kind") == "note":
            node["kind"] = "note"
            node["text"] = str(n.get("text") or "")[:MAX_NOTE]
        else:
            key = str(n.get("item") or "").strip().upper()
            if not key:
                raise ValueError(f"node '{n['id']}' shows no item")
            node["item"] = key[:32]
        nodes.append(node)
    edges, seen_edges = [], set()
    for e in edges_in:
        if not isinstance(e, dict) or not _ID.match(str(e.get("id") or "")):
            raise ValueError("has an edge without a usable id")
        if e["id"] in seen_edges:
            raise ValueError(f"has the relationship '{e['id']}' twice")
        seen_edges.add(e["id"])
        if e.get("from") not in seen or e.get("to") not in seen:
            raise ValueError(f"edge '{e['id']}' does not connect two of its nodes")
        edge = {"id": e["id"], "from": e["from"], "to": e["to"]}
        if e.get("type"):
            edge["type"] = str(e["type"])[:50]
        if not e.get("link"):
            # a relationship on a diagram *is* a link of the project; one is drawn through the connect
            # endpoint, which creates that link. A canvas may not carry a line that stands for nothing.
            raise ValueError(f"edge '{e['id']}' shows no link")
        try:
            edge["link"] = str(uuid.UUID(str(e["link"])))
        except ValueError:
            raise ValueError(f"edge '{e['id']}' has no usable link") from None
        edges.append(edge)
    return {"nodes": nodes, "edges": edges}


def _is_empty(value: Any) -> bool:
    return value is None or value == "" or value == []


def normalize_fields(
    db: Session,
    defs: list[FieldDef],
    values: dict[str, Any] | None,
    *,
    base: dict[str, Any] | None = None,
    apply_defaults: bool = False,
    what: str = "field",
) -> dict[str, Any]:
    """Merge ``values`` onto ``base`` (``None`` removes a value), validate and return the result."""
    by_key = {f.key: f for f in defs}
    result = dict(base or {})
    errors: dict[str, str] = {}
    for key, value in (values or {}).items():
        f = by_key.get(key)
        if f is None:
            errors[key] = f"unknown {what}"
            continue
        if f.computed:
            continue  # computed from other fields; input is ignored
        if _is_empty(value):
            result.pop(key, None)
            continue
        try:
            result[key] = _coerce(db, f, value)
        except ValueError as exc:
            errors[key] = f"{f.label} {exc}"
    if apply_defaults:
        for f in defs:
            if f.key not in result and f.default is not None:
                result[f.key] = f.default
    for f in defs:
        if f.required and _is_empty(result.get(f.key)) and f.key not in errors:
            errors[f.key] = f"{f.label} is required"
    # Drop values of fields that no longer exist in the configuration.
    result = {k: v for k, v in result.items() if k in by_key}
    if any(f.computed for f in defs):
        result = apply_computed(defs, result)
    if errors:
        raise ValidationFailed(f"Invalid {what} values", {"fields": errors})
    return result
