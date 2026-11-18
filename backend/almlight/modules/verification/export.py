"""Export of a test run: one model, four formats (Excel, CSV, JSON; the PDF report follows).

``run_export_model`` is the single source — the formats only differ in how they write it, so they never disagree.
Text that came from outside (JUnit messages, comments, titles) is neutralised in Excel and CSV cells so that a value
such as ``=HYPERLINK(...)`` is shown, never calculated (``safe_cell``).
"""

from __future__ import annotations

import csv
import io
import json
import re
from datetime import UTC, datetime
from typing import Any

from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from sqlalchemy.orm import Session

from almlight.core import i18n
from almlight.core.db import utcnow
from almlight.core.errors import ValidationFailed
from almlight.modules.items.models import Item
from almlight.modules.projects.models import Project
from almlight.modules.verification import metrics, service

FORMAT = "ariadne-test-run/1"
RECORD_COLUMNS = ["#", "test_case", "title", "type", "test_level", "source", "specification", "baseline", "pinned",
                  "tested_version", "current_version", "outdated", "result", "comment", "duration_s", "executed_by",
                  "executed_at", "defect", "verifies"]
STEP_COLUMNS = ["test_case", "step", "action", "expected", "result", "actual", "comment"]
REQUIREMENT_COLUMNS = ["requirement", "title", "run_status", "overall", "test_cases"]
DEFECT_COLUMNS = ["defect", "title", "state", "open", "test_cases"]
_DANGEROUS = ("=", "+", "-", "@", "\t", "\r")
_SHEET_NAME = re.compile(r"[\[\]:*?/\\]")
MAX_STEP_ROWS = 50_000  # more step rows than this are refused (export with steps=false instead)
MAX_CELL = 32000  # Excel holds at most 32 767 characters in a cell


def safe_cell(value: Any) -> Any:
    """A cell value that no spreadsheet will evaluate: text starting with ``= + - @`` or a tab / carriage return gets
    a leading apostrophe; control characters Excel cannot store are dropped. Numbers and booleans pass unchanged."""
    if not isinstance(value, str):
        return value
    value = ILLEGAL_CHARACTERS_RE.sub("", value)[:MAX_CELL]
    return "'" + value if value.startswith(_DANGEROUS) else value


def _utc(stamp: str | None) -> str | None:
    return datetime.fromisoformat(stamp).astimezone(UTC).isoformat() if stamp else None


def run_export_model(db: Session, project: Project, run: Item, *, steps: bool = True) -> dict[str, Any]:
    """Run properties, summary, records (with step results), requirements and defects of one run."""
    summary = metrics.run_summary(db, project, run, coverage_limit=None)
    views = service.records_view(db, project, run)
    if steps and sum(len(v["steps"]) for v in views) > MAX_STEP_ROWS:
        raise ValidationFailed(f"The run has more than {MAX_STEP_ROWS} step rows — export without steps (steps=false)")
    verifies: dict[str, list[str]] = {}
    for row in summary["coverage"]["rows"]:
        for case in row["cases"]:
            verifies.setdefault(case, []).append(row["key"])
    records = []
    for n, v in enumerate(views, 1):
        rec: dict[str, Any] = {
            "#": n, "test_case": v["test_case"], "title": v["title"], "type": v["type"],
            "test_level": v["test_level"], "source": v["source"],
            "specification": v["document"]["key"] if v["document"] else None,
            "baseline": v["baseline"]["name"] if v["baseline"] else None, "pinned": v["pinned"],
            "tested_version": v["tested_version_label"], "current_version": v["current_version"],
            "outdated": v["outdated"], "result": v["result"], "comment": v["comment"],
            "duration_s": round(v["duration_ms"] / 1000, 3) if v["duration_ms"] is not None else None,
            "executed_by": v["executed_by"]["username"] if v["executed_by"] else None,
            "executed_at": _utc(v["executed_at"]), "defect": v["defect"],
            "verifies": verifies.get(v["test_case"], []),
        }
        if steps:
            done = v["step_results"]
            rec["steps"] = [{"step": i, "action": s.get("step", ""), "expected": s.get("expected", ""),
                             "result": (done[i - 1] if i <= len(done) else {}).get("result", "not_run"),
                             "actual": (done[i - 1] if i <= len(done) else {}).get("actual", ""),
                             "comment": (done[i - 1] if i <= len(done) else {}).get("comment", "")}
                            for i, s in enumerate(v["steps"], 1)]
        records.append(rec)
    cov = summary["coverage"]
    return {
        "format": FORMAT, "exported_at": utcnow().astimezone(UTC).isoformat(),
        "project": {"key": project.key, "name": project.name}, "run": summary["run"],
        "summary": {k: v for k, v in summary.items() if k not in ("run", "defects", "coverage")} | {
            "defects": {k: v for k, v in summary["defects"].items() if k != "items"},
            "coverage": {k: v for k, v in cov.items() if k != "rows"}},
        "records": records,
        "requirements": [{"requirement": r["key"], "title": r["title"], "run_status": r["run_status"],
                          "overall": r["overall"], "test_cases": r["cases"]} for r in cov["rows"]],
        "defects": [{"defect": d["key"], "title": d["title"], "state": d["state"], "open": d["open"],
                     "test_cases": d["records"]} for d in summary["defects"]["items"]],
        "steps_included": steps,
    }


def export_json(model: dict[str, Any]) -> bytes:
    return json.dumps(model, ensure_ascii=False, indent=2).encode("utf-8")


def _flat(value: Any, *, csv_text: bool = False) -> Any:
    if isinstance(value, list):
        return ", ".join(map(str, value))
    if csv_text and isinstance(value, bool):
        return "true" if value else "false"
    return "" if value is None else value


def _table(rows: list[dict[str, Any]], columns: list[str], *, csv_text: bool = False) -> list[list[Any]]:
    return [[safe_cell(_flat(r.get(c), csv_text=csv_text)) for c in columns] for r in rows]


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


def _sheet(wb: Workbook, title: str, header: list[str], rows: list[list[Any]], first: bool = False) -> None:
    ws = wb.active if first else wb.create_sheet()
    ws.title = _SHEET_NAME.sub("", title)[:31]
    ws.append(header)
    for row in rows:
        ws.append(row)
    ws.freeze_panes = "A2"


def export_xlsx(model: dict[str, Any], locale: str | None = None) -> bytes:
    """Sheets Summary, Records, Steps (unless left out), Requirements and Defects."""
    wb = Workbook()
    summary = [[safe_cell(a), safe_cell(_flat(b))] for a, b in _summary_rows(model, locale)]
    _sheet(wb, "Summary", [i18n.t(locale, "Property"), i18n.t(locale, "Value")], summary, first=True)
    _sheet(wb, "Records", RECORD_COLUMNS, _table(model["records"], RECORD_COLUMNS))
    if model["steps_included"]:
        steps = [[safe_cell(rec["test_case"]), *[safe_cell(_flat(s[c])) for c in STEP_COLUMNS[1:]]]
                 for rec in model["records"] for s in rec.get("steps", [])]
        _sheet(wb, "Steps", STEP_COLUMNS, steps)
    _sheet(wb, "Requirements", REQUIREMENT_COLUMNS, _table(model["requirements"], REQUIREMENT_COLUMNS))
    _sheet(wb, "Defects", DEFECT_COLUMNS, _table(model["defects"], DEFECT_COLUMNS))
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
