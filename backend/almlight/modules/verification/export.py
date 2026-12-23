"""Export of a test run: one model, four formats (Excel, CSV, JSON; the PDF report is ``report_pdf``).

``run_export_model`` is the single source — the formats only differ in how they write it, so they never disagree.
Text that came from outside (JUnit messages, comments, titles) is neutralised in Excel and CSV cells so that a value
such as ``=HYPERLINK(...)`` is shown, never calculated (``safe_cell``; the import gives the text back exactly).

The export is also the form of the offline execution (docs/12): the Records and Steps sheets have shaded input
columns, and every record carries *origin hashes* of what it held at export time (``origin``; a hidden sheet in
Excel). ``offline`` uses them to tell "the tester changed it" from "the file is stale".
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import re
from datetime import UTC, datetime
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation
from sqlalchemy.orm import Session

from almlight.core import i18n
from almlight.core.db import utcnow
from almlight.core.errors import ValidationFailed
from almlight.modules.io import xlsx_safe
from almlight.modules.items.models import Item
from almlight.modules.projects import marking as marking_mod
from almlight.modules.projects.access import Viewer
from almlight.modules.projects.marking import Stamp, stamp_workbook
from almlight.modules.projects.models import Project
from almlight.modules.verification import metrics, service
from almlight.modules.verification.models import RESULTS

FORMAT = "ariadne-test-run/1"
RECORD_COLUMNS = ["#", "test_case", "title", "type", "test_level", "source", "specification", "baseline", "pinned",
                  "tested_version", "current_version", "outdated", "result", "comment", "duration_s", "executed_by",
                  "executed_at", "defect", "verifies", "source_run"]  # (appended: readers by position keep working)
STEP_COLUMNS = ["test_case", "step", "action", "expected", "result", "actual", "comment"]
REQUIREMENT_COLUMNS = ["requirement", "title", "run_status", "overall", "test_cases"]
DEFECT_COLUMNS = ["defect", "title", "state", "open", "test_cases"]
RECORD_INPUT = ["result", "comment", "duration_s", "defect"]  # the columns a tester fills in (Records sheet)
STEP_INPUT = ["result", "actual", "comment"]  # ... and in the Steps sheet
ORIGIN_SHEET = "_ariadne"
ORIGIN_COLUMNS = ["test_case", "result", "comment", "duration", "defect", "steps"]
_SHEET_NAME = re.compile(r"[\[\]:*?/\\]")
MAX_STEP_ROWS = 50_000  # more step rows than this are refused (export with steps=false instead)
MAX_CELL = xlsx_safe.MAX_CELL  # Excel holds at most 32 767 characters in a cell


def safe_cell(value: Any) -> Any:
    """A cell value that no spreadsheet will evaluate (see ``xlsx_safe.escape_cell``): text starting with
    ``= + - @`` or a tab / carriage return gets a leading apostrophe, as does text that already starts with
    apostrophes before such a character (so the import can undo it exactly); control characters Excel cannot store
    are dropped. Numbers and booleans pass unchanged."""
    return xlsx_safe.escape_cell(value)


# --- origin hashes --------------------------------------------------------------------------------------------------


def norm_text(value: Any) -> str:
    """A text as compared between a file and the database: no NUL, ``\\n`` line breaks, no surrounding space."""
    return xlsx_safe.clean_text(value)


def hash8(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:8]


def step_signature(steps: list[dict[str, Any]]) -> str:
    """What the offline file may change in a record's steps: per step ``result \\x1e actual \\x1e comment``."""
    return "\x1f".join("\x1e".join((norm_text(s.get("result") or "not_run"), norm_text(s.get("actual")),
                                    norm_text(s.get("comment")))) for s in steps)


def field_hashes(*, result: str, comment: str | None, duration_ms: int | None, defect: str | None,
                 steps: list[dict[str, Any]] | None) -> dict[str, str]:
    """Eight hex digits per input field of a record (``steps`` blank when the export had no steps)."""
    return {"result": hash8(norm_text(result)), "comment": hash8(norm_text(comment)),
            "duration": hash8("" if duration_ms is None else str(int(duration_ms))),
            "defect": hash8(norm_text(defect).upper()), "steps": "" if steps is None else hash8(step_signature(steps))}


def _utc(stamp: str | None) -> str | None:
    return datetime.fromisoformat(stamp).astimezone(UTC).isoformat() if stamp else None


def padded_steps(view: dict[str, Any]) -> list[dict[str, Any]]:
    """The steps of a record's executed version with their results (a step without a result is ``not_run``)."""
    done = view["step_results"]
    out = []
    for i, s in enumerate(view["steps"], 1):
        d = done[i - 1] if i <= len(done) and isinstance(done[i - 1], dict) else {}
        out.append({"step": i, "action": s.get("step", ""), "expected": s.get("expected", ""),
                    "result": d.get("result", "not_run"), "actual": d.get("actual", ""),
                    "comment": d.get("comment", "")})
    return out


def _ref(row: dict[str, Any]) -> str:
    """How an exported requirement is named: ``PROJ:KEY`` for one of another project (ADR-0041 decision 3)."""
    return f"{row['project']}:{row['key']}" if row.get("project") else row["key"]


def run_export_model(db: Session, project: Project, run: Item, *, steps: bool = True, for_pdf: bool = False,
                     viewer: Viewer) -> dict[str, Any]:
    """Run properties, summary, records (with step results), requirements and defects of one run."""
    summary = metrics.run_summary(db, project, run, coverage_limit=None, viewer=viewer)
    views = service.records_view(db, project, run)
    if steps and sum(len(v["steps"]) for v in views) > MAX_STEP_ROWS:
        if for_pdf:  # the PDF has no steps=false: its parameter is steps=none
            raise xlsx_safe.refuse("too_large", f"The run has more than {MAX_STEP_ROWS} step rows - use steps=none")
        raise ValidationFailed(f"The run has more than {MAX_STEP_ROWS} step rows — export without steps (steps=false)")
    verifies: dict[str, list[str]] = {}
    for row in summary["coverage"]["rows"]:
        for case in row["cases"]:
            verifies.setdefault(case, []).append(_ref(row))
    records = []
    for n, v in enumerate(views, 1):
        rec: dict[str, Any] = {
            "#": n, "test_case": v["test_case"], "title": v["title"], "type": v["type"],
            "test_level": v["test_level"], "source": v["source"],
            "specification": v["document"]["key"] if v["document"] else None,
            "source_run": v["origin"]["key"] if v.get("origin") else None,  # ("origin" below is the field hashes)
            "baseline": v["baseline"]["name"] if v["baseline"] else None, "pinned": v["pinned"],
            "tested_version": v["tested_version_label"], "current_version": v["current_version"],
            "outdated": v["outdated"], "result": v["result"], "comment": v["comment"],
            "duration_s": round(v["duration_ms"] / 1000, 3) if v["duration_ms"] is not None else None,
            "executed_by": v["executed_by"]["username"] if v["executed_by"] else None,
            "executed_at": _utc(v["executed_at"]), "defect": v["defect"],
            "verifies": verifies.get(v["test_case"], []),
        }
        if steps:
            rec["steps"] = padded_steps(v)
        rec["origin"] = field_hashes(result=v["result"], comment=v["comment"], duration_ms=v["duration_ms"],
                                     defect=v["defect"], steps=rec["steps"] if steps else None)
        records.append(rec)
    cov = summary["coverage"]
    return {
        "format": FORMAT, "exported_at": utcnow().astimezone(UTC).isoformat(),
        "project": {"key": project.key, "name": project.name}, "run": summary["run"],
        "summary": {k: v for k, v in summary.items() if k not in ("run", "defects", "coverage")} | {
            "defects": {k: v for k, v in summary["defects"].items() if k != "items"},
            "coverage": {k: v for k, v in cov.items() if k != "rows"}},
        "records": records,
        "requirements": [{"requirement": _ref(r), "title": r["title"], "run_status": r["run_status"],
                          "overall": r["overall"], "test_cases": r["cases"]} for r in cov["rows"]],
        "defects": [{"defect": d["key"], "title": d["title"], "state": d["state"], "open": d["open"],
                     "test_cases": d["records"]} for d in summary["defects"]["items"]],
        "steps_included": steps,
    }


def marking_stamp(db: Session, project: Project, model: dict[str, Any], locale: str | None = None) -> Stamp | None:
    """The information classification of a run export: the highest of the project's default and the run, the test
    cases, the requirements and the defects the export names (by key, in this project)."""
    keys = [model["run"]["key"], *(r["test_case"] for r in model["records"]),
            *(r["requirement"] for r in model["requirements"]), *(d["defect"] for d in model["defects"])]
    return marking_mod.effective(db, project, ids=marking_mod.ids_for_keys(db, project, keys), locale=locale)


def export_json(model: dict[str, Any], marking: Stamp | None = None) -> bytes:
    """``marking`` is a top-level key of the file; a reader of the format (the offline import) ignores keys it does
    not know."""
    if marking is not None:
        model = {**model, "marking": marking.as_dict()}
    return json.dumps(model, ensure_ascii=False, indent=2).encode("utf-8")


def _flat(value: Any, *, csv_text: bool = False) -> Any:
    if isinstance(value, list):
        return ", ".join(map(str, value))
    if csv_text and isinstance(value, bool):
        return "true" if value else "false"
    return "" if value is None else value


def _table(rows: list[dict[str, Any]], columns: list[str], *, csv_text: bool = False) -> list[list[Any]]:
    escape = xlsx_safe.escape_formula if csv_text else safe_cell  # a CSV has no cell limit: never cut
    return [[escape(_flat(r.get(c), csv_text=csv_text)) for c in columns] for r in rows]


def export_csv(model: dict[str, Any]) -> bytes:
    """The Records sheet only, UTF-8 with a BOM (as the item export), comma separated."""
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(RECORD_COLUMNS)
    writer.writerows(_table(model["records"], RECORD_COLUMNS, csv_text=True))
    return ("﻿" + buf.getvalue()).encode("utf-8")


def _summary_rows(model: dict[str, Any], locale: str | None) -> list[tuple[str, Any]]:
    t = lambda text, **kw: i18n.t(locale, text, **kw)  # noqa: E731
    run, s = model["run"], model["summary"]
    rows: list[tuple[str, Any]] = [
        (t("Project"), model["project"]["key"]), (t("Test run"), run["key"]), (t("Title"), run["title"]),
        (t("State"), run["state_label"]), (t("Run kind"), run["run_kind"]), (t("Build"), run["build"]),
        (t("Environment"), run["environment"]), (t("Variant"), run["variant"]),
        (t("Planned date"), run["planned_date"]),
        (t("Template"), run["template"]["key"] if run["template"] else None),
        (t("Planned in"), ", ".join(run["planned_in"]) or None),
    ]
    rows += [(t("Parameter {name}", name=p["key"]), p["value"]) for p in run["parameters"]]
    for src in s["sources"]:
        where = " ".join(x for x in (src["document"]["key"] if src["document"] else "",
                                     f"{src['origin']['key']}" if src.get("origin") else "",
                                     f"@ {src['baseline']['name']}" if src["baseline"] else "") if x)
        rows.append((t("Selection"), f"{src['source']} {where} ({src['count']})".replace("  ", " ")))
    res = s["results"]
    rows += [
        (t("Test cases"), s["progress"]["total"]), (t("Executed"), s["progress"]["executed"]),
        (t("Progress (%)"), s["progress"]["pct"]), (t("Passed"), res["passed"]), (t("Failed"), res["failed"]),
        (t("Blocked"), res["blocked"]), (t("Skipped"), res["skipped"]), (t("Not run"), res["not_run"]),
        (t("Pass rate (%)"), s["pass_rate_pct"]), (t("Defects"), s["defects"]["count"]),
        (t("Open defects"), s["defects"]["open_count"]), (t("Outdated"), s["outdated"]),
        (t("Execution time (s)"), round(s["time"]["total_ms"] / 1000, 3)),
        (t("Started"), _utc(s["time"]["started_at"])), (t("Finished"), _utc(s["time"]["finished_at"])),
        (t("Exported"), model["exported_at"]),
    ]
    return rows


_INPUT_FILL = PatternFill("solid", start_color="FFF8DC", end_color="FFF8DC")  # the cells a tester fills in


def _sheet(wb: Workbook, title: str, header: list[str], rows: list[list[Any]], first: bool = False) -> Any:
    ws = wb.active if first else wb.create_sheet()
    ws.title = _SHEET_NAME.sub("", title)[:31]
    ws.append(header)
    for row in rows:
        ws.append(row)
    ws.freeze_panes = "A2"
    return ws


def _input_columns(ws: Any, header: list[str], names: list[str], rows: int, *, validation: dict[str, DataValidation]
                   ) -> None:
    """Shade the input columns of a sheet and attach their data validation (a list of results, a duration >= 0)."""
    if rows:  # a validation without a range makes the file invalid for Excel
        for dv in validation.values():
            ws.add_data_validation(dv)
    for name in names:
        letter = get_column_letter(header.index(name) + 1)
        for r in range(2, rows + 2):
            ws[f"{letter}{r}"].fill = _INPUT_FILL
        if name in validation and rows:
            validation[name].add(f"{letter}2:{letter}{rows + 1}")


def _validations() -> dict[str, DataValidation]:
    result = DataValidation(type="list", formula1='"' + ",".join(RESULTS[1:] + RESULTS[:1]) + '"', allow_blank=True)
    duration = DataValidation(type="decimal", operator="greaterThanOrEqual", formula1="0", allow_blank=True)
    return {"result": result, "duration_s": duration}


def _origin_sheet(wb: Workbook, model: dict[str, Any]) -> None:
    """The hidden sheet ``_ariadne``: run identity (locale independent) and one row of origin hashes per record."""
    ws = wb.create_sheet(ORIGIN_SHEET)
    for row in (["format", model["format"]], ["project", model["project"]["key"]], ["run", model["run"]["key"]],
                ["exported_at", model["exported_at"]], ["steps_included", bool(model["steps_included"])], []):
        ws.append(row)
    ws.append(ORIGIN_COLUMNS)
    for rec in model["records"]:
        o = rec["origin"]
        ws.append([rec["test_case"], o["result"], o["comment"], o["duration"], o["defect"], o["steps"]])
    ws.sheet_state = "hidden"


def export_xlsx(model: dict[str, Any], locale: str | None = None, marking: Stamp | None = None) -> bytes:
    """Sheets Summary, Records, Steps (unless left out), Requirements and Defects, and the hidden ``_ariadne`` sheet.
    The shaded columns of Records and Steps are the form of the offline execution."""
    t = lambda text: i18n.t(locale, text)  # noqa: E731
    wb = Workbook()
    summary = [[safe_cell(a), safe_cell(_flat(b))] for a, b in _summary_rows(model, locale)]
    summary.append([t("Offline execution"), t("Fill in the shaded columns, then import the file in the run")])
    if marking is not None:  # on the Summary sheet, which the offline import does not read; never in Records
        summary.append([t("Information classification"), safe_cell(marking.text)])
    _sheet(wb, "Summary", [t("Property"), t("Value")], summary, first=True)
    records = model["records"]
    ws = _sheet(wb, "Records", RECORD_COLUMNS, _table(records, RECORD_COLUMNS))
    _input_columns(ws, RECORD_COLUMNS, RECORD_INPUT, len(records), validation=_validations())
    if model["steps_included"]:
        steps = [[safe_cell(rec["test_case"]), *[safe_cell(_flat(s[c])) for c in STEP_COLUMNS[1:]]]
                 for rec in records for s in rec.get("steps", [])]
        ws = _sheet(wb, "Steps", STEP_COLUMNS, steps)
        _input_columns(ws, STEP_COLUMNS, STEP_INPUT, len(steps), validation={
            k: v for k, v in _validations().items() if k == "result"})
    _sheet(wb, "Requirements", REQUIREMENT_COLUMNS, _table(model["requirements"], REQUIREMENT_COLUMNS))
    _sheet(wb, "Defects", DEFECT_COLUMNS, _table(model["defects"], DEFECT_COLUMNS))
    _origin_sheet(wb, model)
    stamp_workbook(wb, marking)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
