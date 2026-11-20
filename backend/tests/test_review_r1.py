"""Code-review round R1: a CSV is never cut, the test-case export never loses cases to a cap, the body cap answers 413
on a real multipart endpoint, rows behind a gap are reported, the step-number error code, the PDF count check, run-scoped
record lookups and one read of the items per matrix type."""

import csv
import io
import json
import uuid

import connector_fixtures as fx
import pytest
from conftest import ADMIN_PASSWORD, Api, new_item
from fastapi.testclient import TestClient
from openpyxl import Workbook, load_workbook
from sqlalchemy import select
from test_matrix import mx  # noqa: F401  (a project with a type that has three matrix fields)

from almlight.core.bodylimit import BodyLimitMiddleware
from almlight.core.errors import NotFound
from almlight.modules.identity.models import User
from almlight.modules.io import xlsx_safe
from almlight.modules.items import service as items_svc
from almlight.modules.projects.models import Project
from almlight.modules.ratings import service as ratings_service
from almlight.modules.verification import case_exchange, export, offline, report_pdf


def reason(res):
    return res["error"]["details"].get("reason")


def raw(api, url):
    return api.c.get("/api/v1" + url)


def mk_case(c, project, title="Alpha", parent=None, description="", **fields):
    return new_item(c, project, "test_case", title, parent=parent, description=description,
                    fields={"test_steps": [{"step": "s", "expected": "e"}], **fields})


def post_cases(c, project, content, name="cases.csv", dry=True, expect=200, **data):
    return c.post(f"/projects/{project}/test-cases/import",
                  files={"file": (name, io.BytesIO(content), "application/octet-stream")},
                  data={"dry_run": "true" if dry else "false", **data}, expect=expect)


def xlsx_bytes(wb):
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# --- 1: a CSV is never cut --------------------------------------------------------------------------------------------


def test_r1_1_a_csv_round_trips_a_long_text_and_only_excel_is_cut(team, project):
    c = team["contributor"]
    p = f"/projects/{project}"
    long = "word " * 8000  # 40 000 characters: more than an Excel cell holds
    case = mk_case(c, project, preconditions=long.strip(), description=long.strip())
    # the generic CSV export carries all of it and imports back unchanged
    generic = raw(c, f"{p}/export.csv?type=test_case").content
    assert b"[cut]" not in generic and generic.count(b"word word") > 1000
    res = c.post(f"{p}/import", files={"file": ("g.csv", generic, "text/csv")}, data={"dry_run": "false"})
    assert res["applied"] is True and res["summary"] == {"unchanged": 1}
    # the test-case CSV the same
    cases_csv = raw(c, f"{p}/test-cases/export.csv").content
    assert b"[cut]" not in cases_csv
    assert post_cases(c, project, cases_csv, dry=False)["summary"]["unchanged"] == 1
    assert c.get(f"{p}/items/{case['key']}")["fields"]["preconditions"] == long.strip()
    # Excel keeps the visible marker, and importing such a cell is still refused
    xlsx = raw(c, f"{p}/test-cases/export.xlsx").content
    res = post_cases(c, project, xlsx, name="c.xlsx", dry=False)
    assert res["applied"] is False and res["results"][0]["code"] == "truncated_cell"
    assert xlsx_safe.escape_formula(long) == long and xlsx_safe.escape_formula("=1") == "'=1"
    assert xlsx_safe.escape_cell(long).endswith("[cut]") and len(xlsx_safe.escape_cell(long)) == xlsx_safe.MAX_CELL


# --- 2: the export selection never loses cases to a cap ---------------------------------------------------------------


def obsolete(team, project, key):
    r = team["reviewer"]
    r.post(f"/projects/{project}/items/{key}/transitions/mark_ready", {})
    r.post(f"/projects/{project}/items/{key}/transitions/make_obsolete", {})


def keys_in(content):
    rows = list(csv.reader(io.StringIO(content.decode("utf-8-sig"))))
    return [r[0] for r in rows[1:] if r[1]]


def test_r1_2_obsolete_cases_are_dropped_before_the_cap_and_filters_are_never_capped(team, project, monkeypatch):
    c = team["contributor"]
    p = f"/projects/{project}"
    old = [mk_case(c, project, f"Case old {i}") for i in range(4)]  # the lowest keys, all obsolete
    for x in old:
        obsolete(team, project, x["key"])
    spec = new_item(c, project, "specification", "Spec")
    live = [mk_case(c, project, f"Case live {i}", parent=spec["key"] if i < 2 else None) for i in range(3)]
    monkeypatch.setattr(case_exchange, "MAX_CASES", 3)
    monkeypatch.setattr(case_exchange, "PAGE", 2)  # several pages: the real count, not the first page
    # three live cases fit the cap of three, although four obsolete ones come first by key
    assert keys_in(raw(c, f"{p}/test-cases/export.csv").content) == [x["key"] for x in live]
    # ... and a fourth does not: refused, never silently cut
    mk_case(c, project, "Case live 3")
    res = raw(c, f"{p}/test-cases/export.csv")
    assert res.status_code == 422 and res.json()["error"]["details"]["reason"] == "too_large"
    # a document narrowed by a filter that matches more cases than the cap keeps all of its own cases
    narrowed = raw(c, f"{p}/test-cases/export.csv?document={spec['key']}&q=Case")
    assert narrowed.status_code == 200 and keys_in(narrowed.content) == [live[0]["key"], live[1]["key"]]
    # obsolete cases stay out of the count unless asked for
    assert raw(c, f"{p}/test-cases/export.csv?include_obsolete=true").status_code == 422


# --- 3: the body cap answers 413 on a real multipart endpoint -----------------------------------------------------------


@pytest.fixture
def capped(app):
    """The real application behind a body cap of 4000 bytes, signed in as the administrator."""
    api = Api(TestClient(BodyLimitMiddleware(app, 4000)))
    api.post("/auth/login", {"username": "admin", "password": ADMIN_PASSWORD}, expect=200)
    return api


def test_r1_3_a_chunked_multipart_body_over_the_cap_is_a_413_with_the_app_error_body(capped, team, project):
    c = team["contributor"]
    case = mk_case(c, project)
    run = new_item(c, project, "test_run", "Run")
    c.post(f"/projects/{project}/test-runs/{run['key']}/records", {"test_cases": [case["key"]]})
    boundary = "xBOUNDARYx"
    head = (f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="r.csv"\r\n'
            "Content-Type: text/csv\r\n\r\n").encode()
    tail = f"\r\n--{boundary}--\r\n".encode()

    def chunks():  # no Content-Length: a chunked upload
        yield head
        yield b"test_case,result\n"
        for _ in range(20):
            yield b"TC-1,passed\n" * 40
        yield tail

    res = capped.c.post(f"/api/v1/projects/{project}/test-runs/{run['key']}/import-results", content=chunks(),
                        headers={"content-type": f"multipart/form-data; boundary={boundary}",
                                 "accept-language": "de"})
    assert res.status_code == 413
    err = res.json()["error"]
    assert err["code"] == "payload_too_large" and err["details"]["reason"] == "payload_too_large"
    assert err["message"] == "Die Anfrage ist zu groß" and err["details"]["max_bytes"] == 4000
    # nothing was imported
    assert c.get(f"/projects/{project}/test-runs/{run['key']}/records")[0]["result"] == "not_run"


def test_r1_3_a_declared_content_length_over_the_cap_and_a_small_body_on_the_same_endpoint(capped, team, project):
    c = team["contributor"]
    case = mk_case(c, project)
    run = new_item(c, project, "test_run", "Run")
    c.post(f"/projects/{project}/test-runs/{run['key']}/records", {"test_cases": [case["key"]]})
    url = f"/api/v1/projects/{project}/test-runs/{run['key']}/import-results"
    big = capped.c.post(url, files={"file": ("r.csv", b"test_case,result\n" + b"TC-1,passed\n" * 1000, "text/csv")})
    assert big.status_code == 413 and big.json()["error"]["code"] == "payload_too_large"
    small = capped.c.post(url, files={"file": ("r.csv", b"test_case,result\nTC-1,passed\n", "text/csv")},
                          data={"dry_run": "true"})
    assert small.status_code == 200 and small.json()["counts"]["update"] == 1


# --- 4: rows behind a gap are reported, a gap of 1 200 rows is read -----------------------------------------------------


def sheet_with(title, header, first_rows, far_row=None, gap_to=None):
    wb = Workbook()
    ws = wb.active
    ws.title = title
    ws.append(header)
    for r in first_rows:
        ws.append(r)
    if far_row:
        for i, v in enumerate(far_row, start=1):
            ws.cell(gap_to, i, v)
    return xlsx_bytes(wb)


def test_r1_4_data_behind_a_gap_of_10000_rows_is_reported_and_behind_1200_is_read(team, project):
    c = team["contributor"]
    p = f"/projects/{project}"
    rows = [["", "test_case", f"Near {i}"] for i in range(2, 50)]
    far = sheet_with("Items", ["key", "type", "title"], rows, ["", "test_case", "Far away"], 12_100)
    res = c.post(f"{p}/import", files={"file": ("a.xlsx", far, "x")}, data={"dry_run": "true"})
    assert res["summary"] == {"created": 48} and "rows_after_gap_not_read" in res["warnings"]
    assert res["rows_after_gap_not_read"] == {"after_row": 49, "sheet_rows": 12_100}
    near = sheet_with("Items", ["key", "type", "title"], rows, ["", "test_case", "A bit further"], 1_250)
    res = c.post(f"{p}/import", files={"file": ("a.xlsx", near, "x")}, data={"dry_run": "true"})
    assert res["summary"] == {"created": 49} and "rows_after_gap_not_read" not in res.get("warnings", [])
    # the same in the test-case import
    case = mk_case(c, project)
    far_cases = sheet_with("Test cases", ["key", "title"], [[case["key"], "Renamed"]], ["", "Far case"], 12_100)
    res = post_cases(c, project, far_cases, name="c.xlsx")
    assert "rows_after_gap_not_read" in res["warnings"] and res["rows_after_gap_not_read"]["after_row"] == 2
    assert res["summary"]["created"] == 0
    # ... in the offline results import (the sheet named in the detail) ...
    run = new_item(c, project, "test_run", "Run")
    c.post(f"{p}/test-runs/{run['key']}/records", {"test_cases": [case["key"]]})
    far_results = sheet_with("Records", ["test_case", "result"], [[case["key"], "passed"]], [case["key"], "failed"],
                             12_100)
    res = c.post(f"{p}/test-runs/{run['key']}/import-results", files={"file": ("r.xlsx", far_results, "x")})
    assert "rows_after_gap_not_read" in res["warnings"] and res["rows_after_gap_not_read"]["sheet"] == "Records"
    # ... and in the medini import (a warning text)
    wb_bytes = fx.hara_xlsx()

    wb = load_workbook(io.BytesIO(wb_bytes))
    wb.active.cell(12_100, 1, "HE-999")
    res = c.post(f"{p}/connectors/medini/import", files={"file": ("h.xlsx", xlsx_bytes(wb), "x")},
                 data={"kind": "hara", "dry_run": "true"})
    assert any("Rows after row" in w for w in res["warnings"])


# --- 5: the step-number error has its own code --------------------------------------------------------------------------


def test_r1_5_unordered_step_numbers_are_step_numbers_not_a_count_mismatch(team, project):
    c = team["contributor"]
    case = new_item(c, project, "test_case", "Two", fields={"test_steps": [{"step": "a", "expected": "x"},
                                                                           {"step": "b", "expected": "y"}]})
    run = new_item(c, project, "test_run", "Run")
    c.post(f"/projects/{project}/test-runs/{run['key']}/records", {"test_cases": [case["key"]]})
    doc = json.loads(raw(c, f"/projects/{project}/test-runs/{run['key']}/export.json").content)
    doc["records"][0]["steps"][0].update(step=1, result="passed")
    doc["records"][0]["steps"][1].update(step=1, result="passed")
    res = c.post(f"/projects/{project}/test-runs/{run['key']}/import-results",
                 files={"file": ("r.json", json.dumps(doc).encode(), "x")})
    assert res["results"][0]["code"] == "step_numbers" and "1 to 2" in res["results"][0]["error"]
    doc["records"][0]["steps"] = doc["records"][0]["steps"][:1]
    res = c.post(f"/projects/{project}/test-runs/{run['key']}/import-results",
                 files={"file": ("r.json", json.dumps(doc).encode(), "x")})
    assert res["results"][0]["code"] == "step_count_mismatch"


# --- 6: the PDF counts before it builds ---------------------------------------------------------------------------------


def pdf(c, project, run, qs=""):
    return raw(c, f"/projects/{project}/test-runs/{run['key']}/export.pdf{qs}")


def test_r1_6_the_pdf_checks_the_record_count_before_building_and_names_steps_none(team, project, monkeypatch):
    c = team["contributor"]
    case = mk_case(c, project)
    run = new_item(c, project, "test_run", "Run")
    c.post(f"/projects/{project}/test-runs/{run['key']}/records", {"test_cases": [case["key"]]})
    monkeypatch.setattr(report_pdf, "MAX_RUN_PDF", 0)

    def boom(*a, **kw):
        raise AssertionError("the export model must not be built for a run that is too big")

    monkeypatch.setattr(export, "run_export_model", boom)
    res = pdf(c, project, run)
    assert res.status_code == 422 and res.json()["error"]["details"]["reason"] == "too_large"
    monkeypatch.undo()
    # too many step rows: the message names the PDF's own parameter, and steps=none still works
    monkeypatch.setattr(export, "MAX_STEP_ROWS", 0)
    res = pdf(c, project, run, "?steps=all")
    assert res.status_code == 422 and "steps=none" in res.json()["error"]["message"]
    assert "steps=false" not in res.json()["error"]["message"]
    de = raw(c, f"/projects/{project}/test-runs/{run['key']}/export.pdf?steps=all")
    assert de.status_code == 422
    german = c.c.get(f"/api/v1/projects/{project}/test-runs/{run['key']}/export.pdf?steps=all",
                     headers={"Accept-Language": "de"}).json()["error"]["message"]
    assert "Schrittzeilen" in german and "steps=none" in german
    assert pdf(c, project, run, "?steps=none").content.startswith(b"%PDF")
    assert raw(c, f"/projects/{project}/test-runs/{run['key']}/export.xlsx").status_code == 422  # as before: steps=false
    assert "steps=false" in raw(c, f"/projects/{project}/test-runs/{run['key']}/export.xlsx").json()["error"]["message"]


# --- 7: a record is looked up in its run --------------------------------------------------------------------------------


def test_r1_7_apply_looks_a_record_up_in_its_run(team, project, db):
    c = team["contributor"]
    case = mk_case(c, project)
    run_a = new_item(c, project, "test_run", "A")
    run_b = new_item(c, project, "test_run", "B")
    for run in (run_a, run_b):
        c.post(f"/projects/{project}/test-runs/{run['key']}/records", {"test_cases": [case["key"]]})
    foreign = c.get(f"/projects/{project}/test-runs/{run_b['key']}/records")[0]["id"]
    proj = db.execute(select(Project).where(Project.key == project)).scalar_one()
    user = db.execute(select(User).where(User.username == "carla")).scalar_one()
    item_a = items_svc.get_item(db, proj, run_a["key"])

    row = offline.RowPlan(2, case["key"], "update", record_id=uuid.UUID(foreign), keep_attribution=True,
                          call={"comment": "x"})
    parsed = offline.ParsedFile("csv")
    plan = offline.Plan(parsed, [row], False)
    with pytest.raises(NotFound):
        offline.apply(db, proj, user, item_a, plan, filename="x.csv", sha256="0" * 64, skip_invalid=False)
    db.rollback()


# --- 8: one read of the items per matrix type ---------------------------------------------------------------------------


def test_r1_8_the_matrix_overview_reads_the_items_of_a_type_once(admin, mx, monkeypatch):  # noqa: F811
    p = f"/projects/{mx}"
    for i in range(3):
        new_item(admin, mx, "rating", f"R{i}", fields={"impact": "major", "feasibility": "low"})
    calls = []
    original = ratings_service._items

    def counting(db, project, t, include_obsolete):
        calls.append(t.key)
        return original(db, project, t, include_obsolete)

    monkeypatch.setattr(ratings_service, "_items", counting)
    res = admin.get(f"{p}/matrices")
    matrices = [m for m in res["matrices"] if m["type"] == "rating"]
    assert len(matrices) >= 2 and calls.count("rating") == 1  # several matrix fields, one read
    assert all(m["rated"] + m["unrated"] == 3 for m in matrices)
    assert next(m for m in matrices if m["field"] == "risk_value")["rated"] == 3
