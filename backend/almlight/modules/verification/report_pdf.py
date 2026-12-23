"""PDF test report of one run: what an audit or a review asks for.

Header block (project, run, build, environment, variant, parameters, dates, testers, who exported it when), summary
table, one row per test case with its result, the *findings* (every failed or blocked test with its comment, the steps
that failed - expected against actual - and its defect), the coverage of the requirements and a sign-off block. It is
written from ``export.run_export_model`` - the same model as the Excel and JSON exports, so the formats never
disagree - with ReportLab and the fonts of the document export. No charts, no templates, no signatures.
"""

from __future__ import annotations

from html import escape
from typing import Any

from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from almlight import PRODUCT, __version__
from almlight.core import i18n
from almlight.modules.identity.models import User
from almlight.modules.io import document_export, xlsx_safe
from almlight.modules.items.models import Item
from almlight.modules.projects import marking as marking_mod
from almlight.modules.projects.marking import Stamp
from almlight.modules.projects.models import Project
from almlight.modules.verification import export
from almlight.modules.verification.limits import MAX_RUN_PDF
from almlight.modules.verification.models import TestRecord

_COLOURS = {"passed": "#15803d", "failed": "#b91c1c", "blocked": "#c2410c", "skipped": "#6b7280", "not_run": "#9ca3af",
            "retest": "#b45309"}
_LABELS = {"passed": "Passed", "failed": "Failed", "blocked": "Blocked", "skipped": "Skipped", "not_run": "Not run",
           "retest": "Re-test"}


MAX_CELL_TEXT = 800  # characters of one text in the report; the full text is in the Excel / JSON export
MAX_NARROW_TEXT = 60  # ... in a narrow column (a long unbroken word there would be taller than a page)


def _text(value: Any, limit: int = MAX_CELL_TEXT, marker: str = "") -> str:
    """Text for a ReportLab paragraph: cut at ``limit`` characters (with ``marker``), escaped, no control characters,
    line breaks kept."""
    if value is None or value == "":
        return "–"
    text = ILLEGAL_CHARACTERS_RE.sub("", str(value))
    if len(text) > limit:
        text = text[:limit] + " " + marker
    return escape(text).replace("\n", "<br/>")


def render_run_report(db: Session, project: Project, run: Item, *, steps: str = "failed", locale: str | None = None,
                      user: User) -> bytes:
    """The report as PDF bytes. ``steps``: ``failed`` (steps of failed and blocked tests), ``all`` or ``none``."""
    return render_run_report_marked(db, project, run, steps=steps, locale=locale, user=user)[0]


def render_run_report_marked(db: Session, project: Project, run: Item, *, steps: str = "failed",
                             locale: str | None = None, user: User) -> tuple[bytes, Stamp | None, int]:
    """The report and the information classification it carries (a band across the top and bottom of every page):
    ``(PDF bytes, marking or None, test cases in the report)``."""
    import io

    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
    from reportlab.platypus.doctemplate import LayoutError

    # count first: the export model reads every record, step and coverage row, which a run that is too big for the
    # report must not cost
    records = db.execute(select(func.count()).select_from(TestRecord).where(TestRecord.run_id == run.id)).scalar_one()
    if records > MAX_RUN_PDF:
        raise xlsx_safe.refuse("too_large", f"The run has more than {MAX_RUN_PDF} test cases - export it as Excel")
    model = export.run_export_model(db, project, run, steps=steps != "none", for_pdf=True, viewer=user)
    stamp = export.marking_stamp(db, project, model, locale)
    t = lambda text, **kw: i18n.t(locale, text, **kw)  # noqa: E731
    document_export._register_fonts()  # noqa: SLF001 — shared with the document export
    f = document_export._FONT  # noqa: SLF001
    base = getSampleStyleSheet()
    s = {
        "title": ParagraphStyle("RTitle", parent=base["Title"], fontName=f["bold"], fontSize=18, leading=22),
        "h1": ParagraphStyle("RH1", parent=base["Heading1"], fontName=f["bold"], fontSize=13, spaceBefore=12),
        "h2": ParagraphStyle("RH2", parent=base["Heading2"], fontName=f["bold"], fontSize=10.5, spaceBefore=8),
        "body": ParagraphStyle("RBody", parent=base["BodyText"], fontName=f["regular"], fontSize=9, leading=12),
        "cell": ParagraphStyle("RCell", parent=base["BodyText"], fontName=f["regular"], fontSize=8, leading=10),
        "head": ParagraphStyle("RHead", parent=base["BodyText"], fontName=f["bold"], fontSize=8, leading=10),
        "meta": ParagraphStyle("RMeta", parent=base["BodyText"], fontName=f["regular"], fontSize=8, leading=10,
                               textColor=colors.HexColor("#6b7280")),
    }
    run_info, summary = model["run"], model["summary"]
    res = summary["results"]
    exported_by = (user.display_name or user.username) if user else "–"

    def txt(value: Any, limit: int = MAX_CELL_TEXT) -> str:
        return _text(value, limit, "… (" + t("full text in the Excel/JSON export") + ")")

    def cell(value: Any, style: str = "cell", limit: int = MAX_CELL_TEXT) -> Paragraph:
        return Paragraph(txt(value, limit), s[style])

    def result_cell(result: str) -> Paragraph:
        return Paragraph(f'<font color="{_COLOURS.get(result, "#000000")}"><b>{escape(t(_LABELS.get(result, result)))}'
                         "</b></font>", s["cell"])

    def table(rows: list[list[Any]], widths: list[float], header: bool = True) -> Table:
        tbl = Table(rows, colWidths=widths, repeatRows=1 if header else 0)
        style = [("VALIGN", (0, 0), (-1, -1), "TOP"), ("LINEBELOW", (0, 0), (-1, -1), 0.25, colors.HexColor("#d1d5db"))]
        if header:
            style.append(("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#f3f4f6")))
        tbl.setStyle(TableStyle(style))
        return tbl

    def pair_table(pairs: list[tuple[str, Any]]) -> Table:
        return table([[cell(a, "head"), cell(b)] for a, b in pairs if b not in (None, "")], [45 * mm, 129 * mm],
                     header=False)

    story: list[Any] = [Paragraph(escape(f"{t('Test report')} {run_info['key']}"), s["title"]),
                        Paragraph(txt(run_info["title"]), s["body"]), Spacer(1, 4 * mm)]
    testers = ", ".join(x["user"]["display_name"] for x in summary["testers"] if x.get("user")) or None
    header_rows: list[tuple[str, Any]] = [
        (t("Project"), f"{project.key} - {project.name}"), (t("Test run"), f"{run_info['key']} {run_info['title']}"),
        (t("State"), run_info["state_label"]), (t("Run kind"), run_info["run_kind"]), (t("Build"), run_info["build"]),
        (t("Environment"), run_info["environment"]), (t("Variant"), run_info["variant"]),
        (t("Planned date"), run_info["planned_date"]),
        (t("Template"), run_info["template"]["key"] if run_info["template"] else None)]
    header_rows += [(t("Selection"), f"run {x['origin']['key']} ({x['count']})")  # test cases taken from earlier runs
                    for x in summary["sources"] if x.get("origin")]
    header_rows += [(t("Parameter {name}", name=p["key"]), p["value"]) for p in run_info["parameters"]]
    header_rows += [(t("Started"), export._utc(summary["time"]["started_at"])),  # noqa: SLF001
                    (t("Finished"), export._utc(summary["time"]["finished_at"])),  # noqa: SLF001
                    (t("Testers"), testers), (t("Exported"), model["exported_at"]), (t("Exported by"), exported_by)]
    story.append(pair_table(header_rows))

    story.append(Paragraph(escape(t("Summary")), s["h1"]))
    progress = summary["progress"]
    story.append(pair_table([
        (t("Test cases"), progress["total"]), (t("Executed"), progress["executed"]),
        (t("Progress (%)"), progress["pct"]),
        (t("Passed"), res["passed"]), (t("Failed"), res["failed"]), (t("Blocked"), res["blocked"]),
        (t("Skipped"), res["skipped"]), (t("Not run"), res["not_run"]), (t("Pass rate (%)"), summary["pass_rate_pct"]),
        (t("Defects"), f"{summary['defects']['count']} ({summary['defects']['open_count']} {t('open')})"),
        (t("Outdated"), summary["outdated"]),
        (t("Execution time (s)"), round(summary["time"]["total_ms"] / 1000, 3))]))

    story.append(Paragraph(escape(t("Test cases")), s["h1"]))
    rows: list[list[Any]] = [[cell(h, "head") for h in (t("Test case"), t("Title"), t("Version"), t("Result"),
                                                         t("Executed by"), t("Executed at"), t("Defect"))]]
    for rec in model["records"]:
        narrow = lambda v: cell(v, limit=MAX_NARROW_TEXT)  # noqa: E731
        rows.append([cell(rec["test_case"]), cell(rec["title"]), narrow(rec["tested_version"]),
                     result_cell(rec["result"]), narrow(rec["executed_by"]),
                     narrow((rec["executed_at"] or "")[:16].replace("T", " ") or None), narrow(rec["defect"])])
    story.append(table(rows, [20 * mm, 56 * mm, 14 * mm, 18 * mm, 22 * mm, 26 * mm, 18 * mm]))

    findings = [r for r in model["records"] if r["result"] in ("failed", "blocked")]
    if findings:
        story.append(Paragraph(escape(t("Findings")), s["h1"]))
    for rec in findings:
        block: list[Any] = [Paragraph(f"{txt(rec['test_case'])} {txt(rec['title'])} - "
                                      f'<font color="{_COLOURS[rec["result"]]}">{escape(t(_LABELS[rec["result"]]))}'
                                      "</font>", s["h2"])]
        if rec["comment"]:
            block.append(Paragraph(f"<b>{escape(t('Comment'))}:</b> {txt(rec['comment'])}", s["body"]))
        if rec["defect"]:
            block.append(Paragraph(f"<b>{escape(t('Defect'))}:</b> {txt(rec['defect'])}", s["body"]))
        shown = [x for x in rec.get("steps", []) if steps == "all" or x["result"] in ("failed", "blocked")] \
            if steps != "none" else []
        if shown:
            srows: list[list[Any]] = [[cell(h, "head") for h in (t("Step"), t("Action"), t("Expected"),
                                                                  t("Result"), t("Actual"))]]
            srows += [[cell(x["step"], limit=MAX_NARROW_TEXT), cell(x["action"]), cell(x["expected"]),
                       result_cell(x["result"]), cell(x["actual"])] for x in shown]
            block.append(table(srows, [10 * mm, 50 * mm, 46 * mm, 18 * mm, 50 * mm]))
        story.append(KeepTogether(block[:2]))  # the heading never stands alone at the foot of a page
        story.extend(block[2:])

    if model["requirements"]:
        story.append(Paragraph(escape(t("Requirement coverage")), s["h1"]))
        reqs = [[cell(h, "head") for h in (t("Requirement"), t("Title"), t("In this run"), t("Overall"),
                                          t("Test cases"))]]
        reqs += [[cell(r["requirement"]), cell(r["title"]), result_cell(r["run_status"]),
                  result_cell(r["overall"]), cell(", ".join(r["test_cases"]))]
                 for r in model["requirements"]]
        story.append(table(reqs, [22 * mm, 56 * mm, 20 * mm, 20 * mm, 56 * mm]))

    sign = [[cell(t("Prepared by"), "head"), cell(""), cell(t("Reviewed by"), "head"), cell("")],
            [cell(t("Date"), "head"), cell(""), cell(t("Date"), "head"), cell("")]]
    signature = Table(sign, colWidths=[28 * mm, 55 * mm, 28 * mm, 55 * mm], rowHeights=[12 * mm, 8 * mm])
    signature.setStyle(TableStyle([("LINEBELOW", (1, 0), (1, -1), 0.5, colors.black),
                                   ("LINEBELOW", (3, 0), (3, -1), 0.5, colors.black),
                                   ("VALIGN", (0, 0), (-1, -1), "BOTTOM")]))
    story += [Spacer(1, 10 * mm), KeepTogether([Paragraph(escape(t("Sign-off")), s["h1"]), signature])]

    def on_page(canvas: Any, doc: Any) -> None:
        canvas.saveState()
        canvas.setFont(f["regular"], 8)
        canvas.setFillColor(colors.HexColor("#6b7280"))
        canvas.drawString(18 * mm, 287 * mm, f"{project.key} - {run_info['key']} - {t('Test report')}")
        canvas.drawRightString(192 * mm, 10 * mm, f"{PRODUCT} {__version__} - " + t("page {n}", n=doc.page))
        canvas.restoreState()
        marking_mod.draw_page_bands(canvas, stamp, f["bold"], 210 * mm, 297 * mm)

    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=18 * mm,
                            bottomMargin=16 * mm, title=f"{run_info['key']} {t('Test report')}", author=exported_by)
    try:
        doc.build(story, onFirstPage=on_page, onLaterPages=on_page)
    except LayoutError:  # a cell that no page can hold: the report cannot be laid out, say so instead of failing
        raise xlsx_safe.refuse("too_large", "The report cannot be laid out - export the run as Excel") from None
    return buf.getvalue(), stamp, len(model["records"])
