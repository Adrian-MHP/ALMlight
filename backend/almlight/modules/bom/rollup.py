"""Roll-up of numeric item fields (mass, cost, power ...) over a BOM, and the columns of the BOM table.

Pure functions over the rows ``bom_rows`` returns (no database): the rule is written down once, here, and in
``docs/12-engineering-backbone.md``.

* A line that is a **leaf** (nothing visible below it) contributes its item's own value x the line quantity.
* An **assembly** (it has lines below it) is the sum of its lines, each x its quantity. Its own value, if it has one, is
  shown as "measured" next to the sum; ``delta`` = measured - sum (what the parts do not account for: cables, adhesive,
  missing pieces). The measured value never replaces the sum.
* A value that is missing (empty, or not a number) is **incomplete**, never zero: the sum is of what is known and
  every assembly above is flagged. An empty ``total`` means nothing below it has a value.
* A line of a project the reader cannot read contributes **nothing** and is only counted (``hidden_lines``): the value
  of an item that is hidden is never read. A total that has hidden lines is partial, and so is its ``delta`` (omitted).
* Quantities multiply, units are not converted: a value is "per one of the line's unit" and the unit of the value
  lives in the field label ("Mass [g]").
"""

from __future__ import annotations

import math
import re
from typing import Any

from almlight.modules.projects.metamodel import ProjectTemplate

_UNIT = re.compile(r"[\[(]([^\[\]()]{1,16})[\])]\s*$")
DECIMALS = 6


def unit_hint(label: str) -> str | None:
    """The unit a field label ends with: "Mass [g]" -> "g", "Unit cost (EUR)" -> "EUR"."""
    m = _UNIT.search(label.strip())
    return m.group(1).strip() if m else None


def columns(model: ProjectTemplate) -> list[dict[str, Any]]:
    """The BOM's field columns as the API returns them (``key``, ``label``, ``type``, ``unit``, ``rollup``)."""
    return [{"key": f.key, "label": f.label, "type": f.type, "unit": unit_hint(f.label), "rollup": summed}
            for f, summed in model.bom_fields()]


def number(value: Any) -> float | None:
    """A usable number: not a boolean, not text, and finite - an integer too large for a float (hundreds of digits) or a
    non-finite value is "no value", exactly like a missing one."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        out = float(value)
    except OverflowError:
        return None
    return out if math.isfinite(out) else None


def finite(value: float | None) -> float | None:
    """``value`` when it is a finite number, else None (a sum or a product that overflowed)."""
    return value if value is not None and math.isfinite(value) else None


def _quantity(row: dict[str, Any]) -> float:
    q = number(row.get("quantity"))
    return 1.0 if q is None else q


def _round(value: float | None) -> float | None:
    if value is None or not math.isfinite(value):
        return None
    value = round(value, DECIMALS)
    return int(value) if value.is_integer() and abs(value) < 1e15 else value


def apply(rows: list[dict[str, Any]], names: list[str]) -> dict[str, dict[str, Any]]:
    """Add ``rollup`` to every readable row (``{field: {own, total, children_sum, delta, incomplete, hidden_lines}}``)
    and return the totals of the whole structure (``{field: {value, incomplete_lines, hidden_lines}}``).

    ``total`` is per one piece of the line (multiply by ``total_quantity`` for what the line contributes to the root).
    The private ``_own`` values ``bom_rows`` reads are removed from the rows."""
    kids: list[list[int]] = [[] for _ in rows]
    top: list[int] = []
    stack: list[tuple[int, int]] = []  # (level, row index) of the open ancestors
    for i, r in enumerate(rows):
        level = r.get("level") or 1
        while stack and stack[-1][0] >= level:
            stack.pop()
        (kids[stack[-1][1]] if stack else top).append(i)
        stack.append((level, i))
    totals: dict[str, dict[str, Any]] = {}
    for name in names:
        # per row: (total per piece, incomplete, hidden lines below)
        state: list[tuple[float | None, bool, int]] = [(None, False, 0)] * len(rows)
        sums: list[float | None] = [None] * len(rows)
        for i in range(len(rows) - 1, -1, -1):
            r = rows[i]
            if r.get("redacted"):
                continue
            own = number((r.get("_own") or {}).get(name))
            if not kids[i]:
                state[i] = (own, own is None, 0)
                continue
            acc, incomplete, hidden = _sum(rows, kids[i], state)
            sums[i] = acc
            state[i] = (acc, incomplete or acc is None, hidden)
        for i, r in enumerate(rows):
            if r.get("redacted"):
                continue
            own = number((r.get("_own") or {}).get(name))
            total, incomplete, hidden = state[i]
            assembly = bool(kids[i])
            delta = own - sums[i] if assembly and own is not None and sums[i] is not None and not incomplete \
                and not hidden else None
            r.setdefault("rollup", {})[name] = {
                "own": _round(own), "total": _round(total), "children_sum": _round(sums[i]) if assembly else None,
                "delta": _round(delta), "incomplete": incomplete, "hidden_lines": hidden}
        value, _, _ = _sum(rows, top, state)
        totals[name] = {"value": _round(value), "incomplete_lines": sum(
            1 for i, r in enumerate(rows) if not kids[i] and not r.get("redacted") and state[i][0] is None),
            "hidden_lines": sum(1 for r in rows if r.get("redacted"))}
    for r in rows:
        r.pop("_own", None)
        if not r.get("redacted"):
            r.setdefault("rollup", {})
    return totals


def _sum(rows: list[dict[str, Any]], lines: list[int], state: list[tuple[float | None, bool, int]]
         ) -> tuple[float | None, bool, int]:
    """The sum over some lines x their quantities: (value or None if nothing is known, incomplete, hidden lines)."""
    acc: float | None = None
    incomplete = False
    hidden = 0
    overflow = False
    for i in lines:
        if rows[i].get("redacted"):
            hidden += 1
            continue
        total, inc, hid = state[i]
        incomplete = incomplete or inc
        hidden += hid
        if total is not None and not overflow:
            acc = (acc or 0.0) + total * _quantity(rows[i])
            if not math.isfinite(acc):  # the sum does not fit a number: it is unknown, and so is everything above it
                acc, overflow = None, True
    return acc, incomplete or overflow, hidden
