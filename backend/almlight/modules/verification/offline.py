"""Offline execution: read a filled-in results file and apply it to the test run it was exported from.

The tester exports a run (Excel, CSV or JSON, ``export.py``), fills in ``result``, ``comment``, ``duration_s`` and
``defect`` (Records sheet) and, per step, ``result``, ``actual`` and ``comment`` (Steps sheet), and imports the file
into the same run. Rows are matched by test case key; nothing else identifies a record.

The hazard of working offline is a stale file that overwrites a result somebody entered online in the meantime. An
export therefore carries *origin hashes* (what every input field held at export time). Per field the import compares
three values: the file ``F``, the origin ``E`` and the database ``D`` (a two-way compare of ``F`` and ``D`` for files
without origin - CSV, hand-made workbooks):

* ``F`` blank, or ``F == E`` (the tester did not touch it), or ``F == D``: nothing to do;
* ``D == E`` (nobody changed it meanwhile; two-way: ``D`` holds no evidence): a clean update;
* otherwise a conflict. A row with a conflict is left untouched unless ``overwrite`` is set.

Nothing is ever cleared by a blank cell. Results are written through ``service.set_result``, the one writer of
results, so every rule of the UI holds (frozen run, pinned version, step validation, defect type, audit entry per
record). The origin hashes only decide *conflict or update*, they never authorise anything: a forged file can do
nothing the importing user could not do through ``PATCH records/{id}``.
"""

from __future__ import annotations

import hashlib
import uuid
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.orm import Session

from almlight.core import i18n
from almlight.core.errors import NotFound, ValidationFailed
from almlight.modules.audit import service as audit
from almlight.modules.identity.models import User
from almlight.modules.io import xlsx_safe
from almlight.modules.items import service as items_svc
from almlight.modules.items.models import Item
from almlight.modules.projects.models import Project
from almlight.modules.verification import export, service
from almlight.modules.verification.limits import MAX_PREVIEW, MAX_RESULT_ROWS
from almlight.modules.verification.models import RESULTS

MAX_COMMENT = 5000
MAX_STEP_ACTUAL = 5000
MAX_STEP_COMMENT = 2000
MAX_DURATION_MS = 2**31 - 1
MAX_AUDIT_KEYS = 200
_ORDER = {"error": 0, "conflict": 1, "update": 2, "unchanged": 3}

# English templates of the row errors (``{}`` = a variable part); the German texts are in locales/de.json.
TEXTS = {
    "missing_key": "The row has no test case key",
    "unknown_case": "{} is not part of {}",
    "duplicate_row": "{} appears in more than one row",
    "case_deleted": "{} has been deleted",
    "version_mismatch": "{} was exported at version {} but is now at version {} - export the run again",
    "invalid_result": "'{}' is not a valid result",
    "invalid_duration": "'{}' is not a valid duration (seconds, 0 or more)",
    "unknown_defect": "Defect {} not found",
    "not_a_defect": "{} is not a defect (problem report)",
    "step_count_mismatch": "{} has {} steps in the run, but the file has {}",
    "step_numbers": "The step numbers of {} are not 1 to {}",
    "invalid_step_result": "Step {}: '{}' is not a valid result",
    "too_long": "{}: the comment is longer than {} characters",
    "too_long_actual": "{}: the actual result of step {} is longer than {} characters",
    "too_long_step_comment": "{}: the comment of step {} is longer than {} characters",
}


def _msg(code: str, *args: Any) -> str:
    """``TEXTS[code]`` with the ``{}`` parts filled in (a value that contains ``{}`` is left alone)."""
    parts = TEXTS[code].split("{}")
    return "".join(p + (str(args[i]) if i < len(args) else "") for i, p in enumerate(parts))


# --- the parsed file ------------------------------------------------------------------------------------------------


@dataclass
class StepIn:
    number: int | None
    result: str | None
    actual: str | None
    comment: str | None


@dataclass
class FileRow:
    row: int
    key: str
    tested_version: str = ""
    result: str | None = None
    comment: str | None = None
    duration_ms: int | None = None
    defect: str | None = None
    steps: list[StepIn] | None = None
    origin: dict[str, str | None] | None = None
    errors: list[tuple[str, str]] = field(default_factory=list)


@dataclass
class ParsedFile:
    format: str
    project: str | None = None
    run: str | None = None
    rows: list[FileRow] = field(default_factory=list)
    warnings: set[str] = field(default_factory=set)
    notes: dict[str, Any] = field(default_factory=dict)  # what a reader reports (xlsx_safe.GAP_WARNING)

    @property
    def origin_checked(self) -> bool:
        return any(r.origin for r in self.rows)


def _blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _result_value(raw: Any) -> str | None:
    return None if _blank(raw) else xlsx_safe.clean_text(raw).lower().replace(" ", "_").replace("-", "_")


def _long(row: FileRow, text: str | None, kind: str, limit: int, step: int | None = None) -> None:
    """A text longer than the application stores is refused, never cut (``kind``: a key of ``TEXTS``)."""
    if text is not None and len(text) > limit:
        row.errors.append(("too_long", _msg(kind, *((row.key, step, limit) if step else (row.key, limit)))))


def _fill_row(row: FileRow, get: Any) -> None:
    """The statements of one Records row; ``get(name)`` is the raw cell / value (or ``None``)."""
    row.tested_version = xlsx_safe.clean_text(get("tested_version"))
    row.result = _result_value(get("result"))
    if row.result is not None and row.result not in RESULTS:
        row.errors.append(("invalid_result", _msg("invalid_result", xlsx_safe.clean_text(get("result"))[:40])))
    comment = get("comment")
    row.comment = None if _blank(comment) else xlsx_safe.clean_text(comment)
    _long(row, row.comment, "too_long", MAX_COMMENT)
    duration = get("duration_s")
    if not _blank(duration):
        seconds = xlsx_safe.parse_decimal(duration)
        ms = round(seconds * 1000) if seconds is not None and seconds <= MAX_DURATION_MS else None
        if ms is None or not 0 <= ms <= MAX_DURATION_MS:
            row.errors.append(("invalid_duration", _msg("invalid_duration", xlsx_safe.clean_text(duration)[:40])))
        else:
            row.duration_ms = ms
    defect = get("defect")
    row.defect = None if _blank(defect) else xlsx_safe.clean_text(defect).upper()


def _step_in(row: FileRow, position: int, number: Any, result: Any, actual: Any, comment: Any) -> StepIn:
    """One step of the file; faults are noted on the row (``position`` is the step's place in the file)."""
    n = xlsx_safe.parse_decimal(number)
    step = StepIn(int(n) if n is not None and n == int(n) else None, _result_value(result),
                  None if _blank(actual) else xlsx_safe.clean_text(actual),
                  None if _blank(comment) else xlsx_safe.clean_text(comment))
    label = step.number or position
    if step.result is not None and step.result not in RESULTS:
        row.errors.append(("invalid_step_result",
                           _msg("invalid_step_result", label, xlsx_safe.clean_text(result)[:40])))
    _long(row, step.actual, "too_long_actual", MAX_STEP_ACTUAL, label)
    _long(row, step.comment, "too_long_step_comment", MAX_STEP_COMMENT, label)
    return step


def _columns(header_cells: list[Any]) -> dict[str, int]:
    out: dict[str, int] = {}
    for i, h in enumerate(header_cells):
        name = xlsx_safe.clean_text(h).lower()
        if name and name not in out:
            out[name] = i
    return out


def _cell(cells: list[Any], cols: dict[str, int], name: str) -> Any:
    i = cols.get(name)
    return cells[i] if i is not None and i < len(cells) else None


def _records_from_table(rows: list[tuple[int, list[Any]]]) -> tuple[list[FileRow], dict[str, int]]:
    if not rows:
        raise xlsx_safe.refuse("missing_column", "The file has no column 'test_case'")
    cols = _columns(rows[0][1])
    if "test_case" not in cols:
        raise xlsx_safe.refuse("missing_column", "The file has no column 'test_case'")
    out = []
    for n, cells in rows[1:]:
        row = FileRow(n, xlsx_safe.clean_text(_cell(cells, cols, "test_case")).upper())
        _fill_row(row, lambda name, c=cells: _cell(c, cols, name))
        out.append(row)
    return out, cols


def _attach_steps(rows: list[FileRow], by_key: dict[str, list[tuple[int, StepIn]]], parsed: ParsedFile) -> None:
    known = {r.key for r in rows}
    if any(k not in known for k in by_key):
        parsed.warnings.add("steps_ignored")
    for r in rows:
        if r.key in by_key:
            r.steps = [s for _, s in by_key[r.key]]


# --- readers --------------------------------------------------------------------------------------------------------


def _parse_xlsx(content: bytes) -> ParsedFile:
    wb = xlsx_safe.open_workbook(content)
    ws = xlsx_safe.sheet_by_name(wb, "Records")
    if ws is None:
        raise xlsx_safe.refuse("wrong_format", "The workbook has no Records sheet")
    parsed = ParsedFile("xlsx")
    rows, cols = _records_from_table(xlsx_safe.sheet_rows(ws, max_rows=MAX_RESULT_ROWS, notes=parsed.notes))
    parsed.rows = rows
    if xlsx_safe.GAP_WARNING in parsed.notes:
        parsed.notes[xlsx_safe.GAP_WARNING]["sheet"] = "Records"
    steps_ws = xlsx_safe.sheet_by_name(wb, "Steps")
    has_steps = False
    if steps_ws is not None:
        steps_notes: dict[str, Any] = {}
        table = xlsx_safe.sheet_rows(steps_ws, max_rows=export.MAX_STEP_ROWS, notes=steps_notes)
        if xlsx_safe.GAP_WARNING in steps_notes and xlsx_safe.GAP_WARNING not in parsed.notes:
            parsed.notes[xlsx_safe.GAP_WARNING] = {**steps_notes[xlsx_safe.GAP_WARNING], "sheet": "Steps"}
        scols = _columns(table[0][1]) if table else {}
        if "test_case" not in scols:
            raise xlsx_safe.refuse("missing_column", "The Steps sheet has no column 'test_case'")
        if {"result", "actual", "comment"} & set(scols):
            has_steps = True
            by_key: dict[str, list[tuple[int, StepIn]]] = {}
            by_row = {r.key: r for r in rows if r.key}
            for n, cells in table[1:]:
                key = xlsx_safe.clean_text(_cell(cells, scols, "test_case")).upper()
                owner = by_row.get(key)
                position = len(by_key.get(key, [])) + 1
                step = _step_in(owner if owner else FileRow(n, key), position, _cell(cells, scols, "step"),
                                _cell(cells, scols, "result"), _cell(cells, scols, "actual"),
                                _cell(cells, scols, "comment"))
                by_key.setdefault(key, []).append((n, step))
            _attach_steps(rows, by_key, parsed)
    if not ({"result", "comment", "duration_s", "defect"} & set(cols)) and not has_steps:
        raise xlsx_safe.refuse("no_importable_columns", "The file has no column to import (result, comment, "
                               "duration_s, defect) and no steps")
    origin = xlsx_safe.sheet_by_name(wb, export.ORIGIN_SHEET)
    if origin is not None:
        _read_origin(origin, parsed)
    return parsed


def _read_origin(ws: Any, parsed: ParsedFile) -> None:
    """Identity (rows 1-5) and origin hashes (header in row 7) of the hidden sheet; anything unreadable is ignored
    (the import then works two-way)."""
    table = xlsx_safe.sheet_rows(ws, max_rows=MAX_RESULT_ROWS + 10)
    head = {xlsx_safe.clean_text(c[0]).lower(): c[1] if len(c) > 1 else None for _, c in table if c and c[0]}
    fmt = xlsx_safe.clean_text(head.get("format"))
    if fmt and fmt != export.FORMAT:
        raise xlsx_safe.refuse("wrong_format", "The file is not a test run export of this version")
    parsed.project = xlsx_safe.clean_text(head.get("project")).upper() or None
    parsed.run = xlsx_safe.clean_text(head.get("run")).upper() or None
    start = next((i for i, (_, c) in enumerate(table) if c and xlsx_safe.clean_text(c[0]).lower() == "test_case"), None)
    if start is None:
        return
    cols = _columns(table[start][1])
    by_key = {}
    for _, cells in table[start + 1:]:
        key = xlsx_safe.clean_text(_cell(cells, cols, "test_case")).upper()
        if key:
            by_key[key] = {n: (xlsx_safe.clean_text(_cell(cells, cols, n)) or None) for n in export.ORIGIN_COLUMNS[1:]}
    for r in parsed.rows:
        r.origin = by_key.get(r.key)


def _parse_csv(content: bytes) -> ParsedFile:
    parsed = ParsedFile("csv")
    rows, cols = _records_from_table(xlsx_safe.read_csv(content, max_rows=MAX_RESULT_ROWS))
    if not {"result", "comment", "duration_s", "defect"} & set(cols):
        raise xlsx_safe.refuse("no_importable_columns", "The file has no column to import (result, comment, "
                               "duration_s, defect) and no steps")
    parsed.rows = rows
    return parsed


def _parse_json(content: bytes) -> ParsedFile:
    try:
        data = xlsx_safe.load_json(content.decode("utf-8-sig").replace("\x00", ""))
    except (ValueError, RecursionError):  # includes UnicodeDecodeError and JSONDecodeError
        raise xlsx_safe.refuse("unreadable_file", "Cannot read the JSON file") from None
    if not isinstance(data, dict) or data.get("format") != export.FORMAT:
        raise xlsx_safe.refuse("wrong_format", "The file is not a test run export (ariadne-test-run/1)")
    records = data.get("records")
    if not isinstance(records, list):
        raise xlsx_safe.refuse("missing_column", "The file has no list 'records'")
    if len(records) > MAX_RESULT_ROWS:
        raise xlsx_safe.refuse("too_many_rows", f"At most {MAX_RESULT_ROWS} rows per import")
    parsed = ParsedFile("json")
    for section, attr in (("project", "project"), ("run", "run")):
        part = data.get(section)
        key = part.get("key") if isinstance(part, dict) else None
        setattr(parsed, attr, xlsx_safe.clean_text(key).upper() or None if isinstance(key, str) else None)
    for n, rec in enumerate(records, 1):
        rec = rec if isinstance(rec, dict) else {}
        row = FileRow(n, xlsx_safe.clean_text(rec.get("test_case")).upper() if isinstance(rec.get("test_case"), str)
                      else "")
        _fill_row(row, rec.get)
        steps = rec.get("steps")
        if isinstance(steps, list):
            row.steps = [_step_in(row, i, s.get("step"), s.get("result"), s.get("actual"), s.get("comment"))
                         for i, s in enumerate(steps, 1) if isinstance(s, dict)]
        origin = rec.get("origin")
        if isinstance(origin, dict):
            row.origin = {k: (origin[k] if isinstance(origin.get(k), str) and origin[k] else None)
                          for k in export.ORIGIN_COLUMNS[1:]}
        parsed.rows.append(row)
    return parsed


def parse_file(filename: str, content: bytes) -> ParsedFile:
    kind = xlsx_safe.detect_format(filename, content)
    return {"xlsx": _parse_xlsx, "csv": _parse_csv, "json": _parse_json}[kind](content)


# --- the plan -------------------------------------------------------------------------------------------------------


@dataclass
class RowPlan:
    row: int
    key: str
    status: str  # update | unchanged | conflict | error
    code: str | None = None
    error: str | None = None
    changes: dict[str, Any] = field(default_factory=dict)
    conflicts: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    overwritten: bool = False
    record_id: uuid.UUID | None = None
    call: dict[str, Any] = field(default_factory=dict)  # arguments of set_result
    keep_attribution: bool = False
    previous: dict[str, Any] = field(default_factory=dict)

    def to_json(self, locale: str | None) -> dict[str, Any]:
        out: dict[str, Any] = {"row": self.row, "test_case": self.key, "status": self.status}
        if self.status == "error":
            out |= {"code": self.code, "error": i18n.tr(self.error, locale)}
            return out
        out |= {"overwritten": self.overwritten, "warnings": self.warnings, "changes": self.changes}
        if self.conflicts:
            out["conflicts"] = self.conflicts
        return out


@dataclass
class Plan:
    parsed: ParsedFile
    rows: list[RowPlan]
    overwrite: bool

    @property
    def counts(self) -> dict[str, int]:
        c = Counter(r.status for r in self.rows)
        return {k: c.get(k, 0) for k in _ORDER}


def _decide(file_hash: str | None, origin: str | None, db_hash: str, db_empty: bool) -> str | None:
    """``None`` (nothing to do), ``update`` or ``conflict`` for one field (see the module text)."""
    if file_hash is None or file_hash == db_hash or (origin is not None and file_hash == origin):
        return None
    if (origin is not None and db_hash == origin) or (origin is None and db_empty):
        return "update"
    return "conflict"


def _merge_steps(rows: list[StepIn], db_steps: list[dict[str, Any]]) -> list[dict[str, str]]:
    """The file's steps in step order, a blank cell taking the database's value (a blank is no statement)."""
    out = []
    for i, s in enumerate(rows):
        d = db_steps[i] if i < len(db_steps) else {}
        out.append({"result": s.result or d.get("result") or "not_run",
                    "actual": s.actual if s.actual is not None else export.norm_text(d.get("actual")),
                    "comment": s.comment if s.comment is not None else export.norm_text(d.get("comment"))})
    return out


def _raw_steps(rows: list[StepIn]) -> list[dict[str, str]]:
    return [{"result": s.result or "not_run", "actual": s.actual or "", "comment": s.comment or ""} for s in rows]


def _lookup_defect(db: Session, project: Project, key: str, cache: dict[str, Any]) -> Item:
    if key not in cache:
        try:
            item = items_svc.get_item(db, project, key)
            if item.type_key != project.model.semantics.defect_type:
                cache[key] = ("not_a_defect", _msg("not_a_defect", item.key))
            else:
                cache[key] = item
        except NotFound:
            cache[key] = ("unknown_defect", _msg("unknown_defect", key))
    found = cache[key]
    if isinstance(found, tuple):
        raise ValidationFailed(found[1], {"code": found[0]})
    return found


def _error(fr: FileRow, code: str, text: str) -> RowPlan:
    return RowPlan(fr.row, fr.key, "error", code, text)


def plan(db: Session, project: Project, run: Item, parsed: ParsedFile, *, overwrite: bool) -> Plan:
    """What the file would do to the run. Pure: reads, never writes (preview and apply run the same function)."""
    views = {v["test_case"]: v for v in service.records_view(db, project, run)}
    seen = Counter(r.key for r in parsed.rows if r.key)
    defects: dict[str, Any] = {}
    plans = [_plan_row(db, project, run, fr, views, seen, defects, overwrite) for fr in parsed.rows]
    return Plan(parsed, plans, overwrite)


def _plan_row(db: Session, project: Project, run: Item, fr: FileRow, views: dict[str, dict[str, Any]],
              seen: Counter[str], defects: dict[str, Any], overwrite: bool) -> RowPlan:
    if not fr.key:
        return _error(fr, "missing_key", _msg("missing_key"))
    if seen[fr.key] > 1:
        return _error(fr, "duplicate_row", _msg("duplicate_row", fr.key))
    v = views.get(fr.key)
    if v is None:
        return _error(fr, "unknown_case", _msg("unknown_case", fr.key, run.key))
    if v["deleted"]:
        return _error(fr, "case_deleted", _msg("case_deleted", fr.key))
    if fr.errors:
        return _error(fr, *fr.errors[0])

    origin = fr.origin or {}
    d_steps = export.padded_steps(v)
    d_result, d_comment, d_defect = v["result"], v["comment"], v["defect"]
    d_duration = v["duration_ms"]
    d_step_empty = all(s["result"] == "not_run" and not s["actual"] and not s["comment"] for s in d_steps)
    h = export.hash8
    decisions: dict[str, str | None] = {}

    def decide(name: str, file_hash: str | None, db_hash: str, db_empty: bool) -> None:
        decisions[name] = _decide(file_hash, origin.get(name) or None, db_hash, db_empty)

    decide("result", h(fr.result) if fr.result is not None else None, h(d_result), d_result == "not_run")
    decide("comment", h(fr.comment) if fr.comment is not None else None, h(export.norm_text(d_comment)),
           not d_comment)
    decide("duration", h(str(fr.duration_ms)) if fr.duration_ms is not None else None,
           h("" if d_duration is None else str(d_duration)), d_duration is None)
    decide("defect", h(fr.defect) if fr.defect else None, h(export.norm_text(d_defect).upper()), d_defect is None)
    merged: list[dict[str, str]] | None = None
    if fr.steps is not None:
        ordered = _ordered(fr.steps)
        merged = _merge_steps(ordered, d_steps)
        if len(merged) == len(d_steps) and export.step_signature(merged) == export.step_signature(d_steps):
            decisions["steps"] = None  # nothing differs from the database (a blank cell is no statement)
        else:
            decide("steps", h(export.step_signature(_raw_steps(ordered))), h(export.step_signature(d_steps)),
                   d_step_empty)

    # the file proposes a change: then it must have been made for the version the record executes now
    if any(decisions.values()) and fr.tested_version and fr.tested_version != v["tested_version_label"]:
        return _error(fr, "version_mismatch", _msg("version_mismatch", fr.key, fr.tested_version,
                                                   v["tested_version_label"]))
    if decisions.get("steps") and merged is not None:
        if len(merged) != len(d_steps):
            return _error(fr, "step_count_mismatch", _msg("step_count_mismatch", fr.key, len(d_steps), len(merged)))
        numbers = [s.number for s in fr.steps or []]
        if all(n is not None for n in numbers) and sorted(numbers) != list(range(1, len(numbers) + 1)):
            return _error(fr, "step_numbers", _msg("step_numbers", fr.key, len(d_steps)))
    defect_item = None
    if decisions.get("defect") and fr.defect:
        try:
            defect_item = _lookup_defect(db, project, fr.defect, defects)
        except ValidationFailed as exc:
            return _error(fr, exc.details["code"], exc.message)

    conflicts = [name for name, d in decisions.items() if d == "conflict"]
    changed = [name for name, d in decisions.items() if d in ("update", "conflict")]
    rp = RowPlan(fr.row, fr.key, "unchanged", record_id=uuid.UUID(v["id"]))
    if not changed:
        return rp
    if conflicts and not overwrite:
        rp.status, rp.conflicts = "conflict", conflicts
    else:
        rp.status, rp.overwritten = "update", bool(conflicts)
        rp.conflicts = []
    names = {"duration": "duration_s"}
    for name in changed:
        if name == "result":
            rp.changes["result"] = {"from": d_result, "to": fr.result}
        elif name == "comment":
            rp.changes["comment"] = {"from": d_comment, "to": fr.comment}
        elif name == "duration":
            rp.changes[names[name]] = {"from": None if d_duration is None else d_duration / 1000,
                                       "to": (fr.duration_ms or 0) / 1000}
        elif name == "defect":
            rp.changes["defect"] = {"from": d_defect, "to": fr.defect}
        elif name == "steps" and merged is not None:
            executed = lambda steps: sum(1 for s in steps if s["result"] != "not_run")  # noqa: E731
            rp.changes["steps"] = {"from": executed(d_steps), "to": executed(merged),
                                   "changed": sum(1 for a, b in zip(merged, d_steps, strict=False) if a != {
                                       "result": b["result"], "actual": export.norm_text(b["actual"]),
                                       "comment": export.norm_text(b["comment"])})}
    if conflicts and not overwrite:
        return rp
    _build_call(rp, fr, v, decisions, merged, d_steps, defect_item,
                result_moved=bool(origin.get("result")) and h(d_result) != origin["result"])
    if rp.conflicts or rp.overwritten:
        rp.previous = {"result": d_result, "comment": (d_comment or "")[:500] or None, "duration_ms": d_duration,
                       "defect": d_defect, "steps": [s["result"] for s in d_steps][:50]}
    return rp


def _ordered(steps: list[StepIn]) -> list[StepIn]:
    """Steps by their number when every step has one, else in file order."""
    if steps and all(s.number is not None for s in steps):
        return sorted(steps, key=lambda s: s.number or 0)
    return steps


def _build_call(rp: RowPlan, fr: FileRow, v: dict[str, Any], decisions: dict[str, str | None],
                merged: list[dict[str, str]] | None, d_steps: list[dict[str, Any]], defect_item: Any,
                result_moved: bool) -> None:
    """The arguments of ``set_result`` for a row that is applied. ``result_moved``: the result in the database is no
    longer the one the file was exported with (somebody set it meanwhile)."""
    call: dict[str, Any] = {}
    steps_changed = decisions.get("steps") in ("update", "conflict") and merged is not None
    if decisions.get("comment"):
        call["comment"] = fr.comment
    if decisions.get("duration"):
        call["duration_ms"] = fr.duration_ms
    if decisions.get("defect"):
        call["defect"] = defect_item
    if steps_changed:
        call["step_results"] = merged
    effective = merged if steps_changed else d_steps
    if decisions.get("result"):
        call["result"] = fr.result
        derived = service.derive_result(effective)
        if derived != "not_run" and derived != fr.result:
            rp.warnings.append("result_contradicts_steps")
    elif steps_changed:
        if result_moved:  # the result somebody entered meanwhile stays - and so does who gave it
            call["result"] = v["result"]
            rp.keep_attribution = True
        else:
            call["result"] = None  # derived from the steps, as the UI does
    rp.call = call


# --- apply ----------------------------------------------------------------------------------------------------------


def file_sha256(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def apply(db: Session, project: Project, actor: User, run: Item, plan_: Plan, *, filename: str, sha256: str,
          skip_invalid: bool) -> int:
    """Write the rows of the plan through ``service.set_result`` (one savepoint: all of it or nothing) and the summary
    audit entry. The run must be locked by the caller. Returns the number of records written."""
    todo = [r for r in plan_.rows if r.status == "update" and r.call is not None]
    if not todo:
        return 0
    with db.begin_nested():
        for rp in todo:
            record = service._record_in_run(db, run, rp.record_id) if rp.keep_attribution else None  # run-scoped
            kept = (record.executed_by, record.executed_at) if record is not None else None
            rec = service.set_result(db, project, actor, run, rp.record_id, **rp.call)
            if kept is not None:
                rec.executed_by, rec.executed_at = kept
        counts = plan_.counts
        overwritten = {r.key: r.previous for r in todo if r.overwritten}
        audit.record(
            db, actor=actor, action="testrun.results_imported", entity_type="item", entity_id=run.id,
            project_id=project.id, summary=f"Imported results into {run.key}: {len(todo)} test case(s) updated",
            details={"importer": actor.username, "file": filename[:200], "sha256": sha256,
                     "format": plan_.parsed.format, "counts": counts, "skip_invalid": skip_invalid,
                     "overwrite": plan_.overwrite, "origin_checked": plan_.parsed.origin_checked,
                     "test_cases": [r.key for r in todo][:MAX_AUDIT_KEYS],
                     "overwritten": dict(list(overwritten.items())[:MAX_AUDIT_KEYS])},
            related_ids=[run.id])
    return len(todo)


def to_json(plan_: Plan, *, dry_run: bool, applied: bool, blocked: bool, run: Item, locale: str | None,
            parsed_identity_checked: bool) -> dict[str, Any]:
    ordered = sorted(plan_.rows, key=lambda r: (_ORDER[r.status], r.row))
    warnings = sorted(plan_.parsed.warnings)
    if not parsed_identity_checked:
        warnings.append("run_not_verified")
    if not plan_.parsed.origin_checked:
        warnings.append("no_origin")
    out = {"dry_run": dry_run, "applied": applied, "format": plan_.parsed.format, "run": run.key,
           "run_verified": parsed_identity_checked, "origin_checked": plan_.parsed.origin_checked,
           "rows": len(plan_.rows), "counts": plan_.counts,
           "will_apply": sum(1 for r in plan_.rows if r.status == "update"), "blocked": blocked,
           "warnings": warnings, "truncated": len(ordered) > MAX_PREVIEW,
           "results": [r.to_json(locale) for r in ordered[:MAX_PREVIEW]]}
    return xlsx_safe.add_notes(out, plan_.parsed.notes)


def check_identity(project: Project, run: Item, parsed: ParsedFile) -> bool:
    """``True`` when the file names this project and this run; a file of another run or project is refused."""
    if parsed.project is not None and parsed.project != project.key:
        raise xlsx_safe.refuse("run_mismatch", f"The file belongs to project {parsed.project}, not to {project.key}",
                               file={"project": parsed.project, "run": parsed.run},
                               expected={"project": project.key, "run": run.key})
    if parsed.run is not None and parsed.run != run.key:
        raise xlsx_safe.refuse("run_mismatch", f"The file belongs to test run {parsed.run}, not to {run.key}",
                               file={"project": parsed.project, "run": parsed.run},
                               expected={"project": project.key, "run": run.key})
    return parsed.project is not None and parsed.run is not None
