"""Security round SEC1: one negative test per finding of the audit (formula injection in the older exports, hostile
xlsx / JSON / TRX files, reserved columns, PDF layout, request body cap, strict yes/no flags, cut cells, non-finite
numbers). The finding ids (S1 ... N7) are the ones of the security review."""

import asyncio
import io
import json
import time
import zipfile

import connector_fixtures as fx
import pytest
from conftest import new_item
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from sqlalchemy import select

from almlight.core.bodylimit import BodyLimitMiddleware
from almlight.modules.audit.models import AuditEntry
from almlight.modules.io import xlsx_safe
from almlight.modules.projects.metamodel import EnumOption
from almlight.modules.verification import report_pdf

EVIL = '=HYPERLINK("http://x","y")'
FIXTURES = __import__("pathlib").Path(__file__).parent / "fixtures" / "ci"


def reason(res):
    return res["error"]["details"].get("reason")


def raw(api, url):
    return api.c.get("/api/v1" + url)


def formula_free(content, expect_escaped=True):
    """No cell of the workbook is a formula, and no text cell starts with a character a spreadsheet evaluates."""
    wb = load_workbook(io.BytesIO(content))
    cells = [c for ws in wb for row in ws.iter_rows() for c in row if c.value is not None]
    assert cells and all(c.data_type != "f" for c in cells)
    assert not [c.value for c in cells if isinstance(c.value, str) and c.value.startswith(("=", "+", "-", "@"))]
    if expect_escaped:
        assert any(isinstance(c.value, str) and c.value.startswith("'=") for c in cells)
    return cells


def post_cases(c, project, content, name="cases.csv", dry=True, expect=200, **data):
    return c.post(f"/projects/{project}/test-cases/import",
                  files={"file": (name, io.BytesIO(content), "application/octet-stream")},
                  data={"dry_run": "true" if dry else "false", **data}, expect=expect)


def mk_case(c, project, title="Alpha", **fields):
    return new_item(c, project, "test_case", title, fields={"test_steps": [{"step": "s", "expected": "e"}], **fields})


# --- S1: formula injection in the older exports ---------------------------------------------------------------------


def test_s1_bom_export_escapes_text_in_csv_and_xlsx(team, project):
    c = team["contributor"]
    p = f"/projects/{project}"
    top = new_item(c, project, "system_element", "Top", fields={"level": "product"})
    part = new_item(c, project, "system_element", EVIL, fields={"level": "component"})
    c.post(f"{p}/links", {"type": "contains", "source": top["key"], "target": part["key"],
                          "attributes": {"quantity": 2, "find_number": "=1+1"}})
    csv_text = raw(c, f"{p}/items/{top['key']}/bom.csv").content.decode("utf-8-sig")
    assert "'" + EVIL.replace('"', '""') in csv_text and ',=HYPERLINK' not in csv_text and ',=1+1' not in csv_text
    formula_free(raw(c, f"{p}/items/{top['key']}/bom.xlsx").content)


def test_s1_report_workbook_escapes_text(team, project):
    c = team["contributor"]
    p = f"/projects/{project}"
    new_item(c, project, "system_requirement", EVIL, fields={"priority": "must"})
    rep = c.post(f"{p}/reports", {"title": "=cmd|' /C calc'!A0", "template": "requirements_status"}, expect=201)
    cells = formula_free(raw(c, f"{p}/reports/{rep['id']}/export.xlsx").content)
    assert cells[0].value == "'=cmd|' /C calc'!A0"


def test_s1_medini_exports_escape_text_and_reimport_unescapes(team, project):
    c = team["contributor"]
    p = f"/projects/{project}"
    ok = c.post(f"{p}/connectors/medini/import", files={"file": ("hara.xlsx", fx.hara_xlsx(), "x")},
                data={"kind": "hara", "dry_run": "false"})
    assert ok["summary"]["created"] == 4
    hazard = c.get(f"{p}/items?type=hazard")["items"][0]
    c.patch(f"{p}/items/{hazard['key']}", {"fields": {"malfunction": EVIL}})
    hara = raw(c, f"{p}/connectors/medini/hara.xlsx").content
    formula_free(hara)
    again = c.post(f"{p}/connectors/medini/import", files={"file": ("hara.xlsx", hara, "x")},
                   data={"kind": "hara", "dry_run": "false"})
    assert again["summary"]["created"] == 0
    assert c.get(f"{p}/items/{hazard['key']}")["fields"]["malfunction"] == EVIL  # back as it was, not "'=..."
    req = new_item(c, project, "system_requirement", "Compensate drift")["key"]
    c.post(f"{p}/connectors/medini/import", files={"file": ("fmea.csv", fx.fmea_csv(req), "x")},
           data={"kind": "fmea", "dry_run": "false"})
    risk = c.get(f"{p}/items?type=risk")["items"][0]
    c.patch(f"{p}/items/{risk['key']}", {"fields": {"effect": "+SUM(1)", "mitigation": "@x"}})
    formula_free(raw(c, f"{p}/connectors/medini/fmea.xlsx").content, expect_escaped=False)


# --- S2: xlsx parts the byte search could not see --------------------------------------------------------------------


def case_workbook(c, project):
    mk_case(c, project)
    return raw(c, f"/projects/{project}/test-cases/export.xlsx").content


def with_part(xlsx, name, data):
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(xlsx)) as src, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as dst:
        for info in src.infolist():
            dst.writestr(info, data if info.filename == name else src.read(info.filename))
    return out.getvalue()


@pytest.mark.parametrize("encoding", ["utf-16", "utf-16-be", "utf-32"])
def test_s2_wide_encoded_xml_part_with_a_doctype_is_refused(team, project, encoding):
    c = team["contributor"]
    book = case_workbook(c, project)
    with zipfile.ZipFile(io.BytesIO(book)) as zf:
        sheet = zf.read("xl/worksheets/sheet1.xml").decode("utf-8")
    body = sheet.split("?>", 1)[1] if sheet.startswith("<?xml") else sheet
    bomb = '<?xml version="1.0"?><!DOCTYPE d [<!ENTITY e "x">]>' + body
    data = bomb.encode(encoding)
    res = post_cases(c, project, with_part(book, "xl/worksheets/sheet1.xml", data), name="c.xlsx", expect=422)
    assert reason(res) == "unreadable_file"


def test_s2_doctype_after_a_long_preamble_is_refused(team, project):
    c = team["contributor"]
    book = case_workbook(c, project)
    with zipfile.ZipFile(io.BytesIO(book)) as zf:
        body = zf.read("xl/worksheets/sheet1.xml").decode("utf-8")
        body = body.split("?>", 1)[1] if body.startswith("<?xml") else body
    padded = ('<?xml version="1.0"?><!--' + "a" * (1_100_000) + '--><!DOCTYPE d [<!ENTITY e "x">]>' + body).encode()
    res = post_cases(c, project, with_part(book, "xl/worksheets/sheet1.xml", padded), name="c.xlsx", expect=422)
    assert reason(res) == "unreadable_file"
    # the entity word split by a chunk boundary is found as well
    edge = ('<?xml version="1.0"?><!--' + "a" * (65536 - 30) + '--><!DOCTYPE d []>' + body).encode()
    assert reason(post_cases(c, project, with_part(book, "xl/worksheets/sheet1.xml", edge), name="c.xlsx",
                             expect=422)) == "unreadable_file"
    # a plain workbook still reads
    assert post_cases(c, project, book, name="c.xlsx")["summary"]["unchanged"] == 1


# --- S3: duplicate step numbers / too many steps ----------------------------------------------------------------------


def test_s3_a_case_with_more_than_300_step_rows_is_refused_fast(team, project):
    c = team["contributor"]
    a = mk_case(c, project)
    lines = ["key,step_no,step_action,step_expected"] + [f"{a['key']},1,step,x"] * 50_000
    started = time.monotonic()
    res = post_cases(c, project, "\n".join(lines).encode())
    assert time.monotonic() - started < 15  # no quadratic duplicate search
    err = res["results"][0]
    assert err["action"] == "error" and err["code"] == "too_many_steps" and "300" in err["error"]
    ok = ["key,step_no,step_action,step_expected"] + [f"{a['key']},{i},s{i},x" for i in range(1, 301)]
    assert post_cases(c, project, "\n".join(ok).encode())["summary"]["error"] == 0
    dup = ["key,step_no,step_action,step_expected", f"{a['key']},1,a,", f"{a['key']},1,b,"]
    assert post_cases(c, project, "\n".join(dup).encode())["results"][0]["code"] == "duplicate_step_no"


# --- S4: huge numbers -------------------------------------------------------------------------------------------------


def test_s4_huge_numbers_are_row_errors_not_a_crash(team, project):
    from openpyxl import Workbook

    c = team["contributor"]
    p = f"/projects/{project}"
    case = mk_case(c, project)
    run = new_item(c, project, "test_run", "Run")
    c.post(f"{p}/test-runs/{run['key']}/records", {"test_cases": [case["key"]]})
    big = 10 ** 400
    marker = 987654321  # openpyxl cannot write a number this big: write a marker and swap it in the sheet XML

    def workbook_with_big(rows, title):
        wb = Workbook()
        ws = wb.active
        ws.title = title
        for r in rows:
            ws.append(r)
        buf = io.BytesIO()
        wb.save(buf)
        with zipfile.ZipFile(io.BytesIO(buf.getvalue())) as zf:
            sheet = zf.read("xl/worksheets/sheet1.xml").decode()
        assert f"<v>{marker}</v>" in sheet
        return with_part(buf.getvalue(), "xl/worksheets/sheet1.xml",
                         sheet.replace(f"<v>{marker}</v>", f"<v>{big}</v>").encode())

    book = workbook_with_big([["test_case", "duration_s"], [case["key"], marker]], "Records")
    res = c.post(f"{p}/test-runs/{run['key']}/import-results",
                 files={"file": ("r.xlsx", book, "x")}, data={"dry_run": "true"})
    assert res["results"][0]["code"] == "invalid_duration"
    doc = {"format": "ariadne-test-run/1", "records": [{"test_case": case["key"], "duration_s": big}]}
    res = c.post(f"{p}/test-runs/{run['key']}/import-results",
                 files={"file": ("r.json", json.dumps(doc).encode(), "x")}, data={"dry_run": "true"})
    assert res["results"][0]["code"] == "invalid_duration"
    doc["records"][0]["duration_s"] = 1e308  # finite, but far more than the database holds
    res = c.post(f"{p}/test-runs/{run['key']}/import-results",
                 files={"file": ("r.json", json.dumps(doc).encode(), "x")}, data={"dry_run": "true"})
    assert res["results"][0]["code"] == "invalid_duration"
    # a step number of 400 digits (xlsx): file order is used, nothing breaks
    book = workbook_with_big([["key", "step_no", "step_action", "step_expected"],
                              [case["key"], marker, "go", "ok"]], "Test cases")
    assert post_cases(c, project, book, name="c.xlsx")["summary"]["error"] == 0
    assert xlsx_safe.parse_decimal(big) is None and xlsx_safe.parse_decimal("1" * 400) is None


def test_s4_trx_durations_out_of_range_are_unknown_not_an_error(team, project):
    c = team["contributor"]
    doc = ('<TestRun xmlns="http://microsoft.com/schemas/VisualStudio/TeamTest/2010"><Results>'
           '<UnitTestResult testId="a" testName="Test_TC-1_a" outcome="Passed" duration="' + "9" * 400 + ':00:00"/>'
           '<UnitTestResult testId="b" testName="Test_TC-2_b" outcome="Passed" duration="999999999.999999999:99:99.9"/>'
           '<UnitTestResult testId="c" testName="Test_TC-3_c" outcome="Passed" duration="00:00:01.5000000"/>'
           '</Results></TestRun>')
    for i in range(3):
        mk_case(c, project, f"Case {i}")
    res = c.post(f"/projects/{project}/test-runs/import-ci", files={"file": ("a.trx", doc.encode(), "x")})
    assert res["matched"] == 3 and res["format"] == "trx"
    recs = {r["test_case"]: r for r in c.get(f"/projects/{project}/test-runs/{res['run']}/records")}
    assert [recs[k]["duration_ms"] for k in ("TC-1", "TC-2", "TC-3")] == [None, None, 1500]


# --- S5: reserved column names ----------------------------------------------------------------------------------------


@pytest.mark.parametrize("column", ["__fields__", "__links__", "__error__", "__steps__", "__row__"])
def test_s5_reserved_headers_are_refused_by_both_readers(team, project, column):
    c = team["contributor"]
    a = mk_case(c, project)
    csv_bytes = f"key,title,{column}\n{a['key']},Renamed,x\n".encode()
    res = c.post(f"/projects/{project}/import", files={"file": ("a.csv", csv_bytes, "text/csv")},
                 data={"dry_run": "true"}, expect=422)
    assert reason(res) == "reserved_column" and column in res["error"]["details"]["columns"]
    assert reason(post_cases(c, project, csv_bytes, expect=422)) == "reserved_column"
    assert c.get(f"/projects/{project}/items/{a['key']}")["title"] == "Alpha"


# --- S6: PDF layout ---------------------------------------------------------------------------------------------------


def run_with_long_text(c, project, text):
    case = mk_case(c, project, "Alpha")
    run = new_item(c, project, "test_run", "Run")
    c.post(f"/projects/{project}/test-runs/{run['key']}/records", {"test_cases": [case["key"]]})
    rec = c.get(f"/projects/{project}/test-runs/{run['key']}/records")[0]
    c.patch(f"/projects/{project}/test-runs/{run['key']}/records/{rec['id']}",
            {"result": "failed", "comment": text, "step_results": [{"result": "failed", "actual": text,
                                                                     "comment": text}]})
    return run


def test_s6_a_5000_character_unbroken_text_cannot_break_the_report(team, project):
    c = team["contributor"]
    run = run_with_long_text(c, project, "A" * 5000)
    for steps in ("failed", "all", "none"):
        res = raw(c, f"/projects/{project}/test-runs/{run['key']}/export.pdf?steps={steps}")
        assert res.status_code == 200 and res.content.startswith(b"%PDF")
    de = raw(c, f"/projects/{project}/test-runs/{run['key']}/export.pdf")
    assert de.status_code == 200


def test_s6_text_is_cut_with_a_marker_and_a_layout_error_is_a_422(team, project, monkeypatch):
    assert report_pdf._text("B" * 900, 800, "[more]").endswith("[more]")
    assert len(report_pdf._text("B" * 900, 800, "[more]")) == 800 + len(" [more]")
    assert report_pdf._text("short", 800, "[more]") == "short"
    c = team["contributor"]
    run = run_with_long_text(c, project, "C" * 5000)
    monkeypatch.setattr(report_pdf, "MAX_CELL_TEXT", 10**6)  # lift the cut: now nothing can hold the cell
    monkeypatch.setattr(report_pdf, "MAX_NARROW_TEXT", 10**6)
    res = raw(c, f"/projects/{project}/test-runs/{run['key']}/export.pdf?steps=all")
    assert res.status_code == 422 and res.json()["error"]["details"]["reason"] == "too_large"


# --- S7: global request body cap ---------------------------------------------------------------------------------------


def small_app(limit):
    app = FastAPI()
    app.add_middleware(BodyLimitMiddleware, max_bytes=limit)

    @app.post("/up")
    async def up(request: Request) -> dict:
        return {"size": len(await request.body())}

    return TestClient(app)


def test_s7_declared_content_length_above_the_cap_is_refused_before_reading():
    called = []

    async def inner(scope, receive, send):
        called.append(1)

    sent = []

    async def send(message):
        sent.append(message)

    async def receive():
        raise AssertionError("the body must not be read")

    scope = {"type": "http", "headers": [(b"content-length", b"999999999"), (b"accept-language", b"de")]}
    asyncio.run(BodyLimitMiddleware(inner, 1000)(scope, receive, send))
    assert not called and sent[0]["status"] == 413
    body = json.loads(sent[1]["body"])
    assert body["error"]["code"] == "payload_too_large" and body["error"]["message"] == "Die Anfrage ist zu groß"


def test_s7_a_chunked_body_is_counted_on_the_stream():
    client = small_app(1000)
    assert client.post("/up", content=b"x" * 900).json() == {"size": 900}

    def chunks():
        for _ in range(10):
            yield b"y" * 400  # no Content-Length: the bytes are counted

    res = client.post("/up", content=chunks())
    assert res.status_code == 413 and res.json()["error"]["code"] == "payload_too_large"
    assert client.post("/up", content=b"x" * 1001).status_code == 413  # declared
    assert client.post("/up", content=b"x" * 1000).status_code == 200  # exactly the cap is fine


def test_s7_the_application_has_the_middleware(app):
    assert any(m.cls is BodyLimitMiddleware for m in app.user_middleware)


# --- S8: JSON node count ----------------------------------------------------------------------------------------------


def test_s8_json_files_with_too_many_nodes_are_refused_by_every_importer(team, project):
    c = team["contributor"]
    p = f"/projects/{project}"
    run = new_item(c, project, "test_run", "Run")
    hostile = ('{"format": "ariadne-test-run/1", "records": [' + "[]," * 1_000_001 + "[]]}").encode()
    res = c.post(f"{p}/test-runs/{run['key']}/import-results", files={"file": ("r.json", hostile, "x")}, expect=422)
    assert reason(res) == "json_too_complex"
    hostile_cases = hostile.replace(b"ariadne-test-run/1", b"ariadne-test-cases/1").replace(b"records", b"cases")
    assert reason(post_cases(c, project, hostile_cases, name="c.json", expect=422)) == "json_too_complex"
    res = c.post(f"{p}/test-runs/import-ci", files={"file": ("r.json", b"[" + b"[]," * 1_000_001 + b"[]]", "x")},
                 expect=422)
    assert reason(res) == "json_too_complex"


# --- S9: medini import reads through xlsx_safe -----------------------------------------------------------------------


def test_s9_medini_import_refuses_a_zip_bomb_and_reads_sparse_sheets(team, project):
    c = team["contributor"]
    p = f"/projects/{project}"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", "<Types/>")
        zf.writestr("xl/worksheets/sheet1.xml", b"0" * (6 * 1024 * 1024))
    res = c.post(f"{p}/connectors/medini/import", files={"file": ("h.xlsx", buf.getvalue(), "x")},
                 data={"kind": "hara"}, expect=422)
    assert reason(res) == "unreadable_file"
    assert reason(c.post(f"{p}/connectors/medini/import", files={"file": ("h.xlsx", b"PKjunk", "x")},
                         data={"kind": "hara"}, expect=422)) == "unreadable_file"
    # a normal file still reads
    assert c.post(f"{p}/connectors/medini/import", files={"file": ("h.xlsx", fx.hara_xlsx(), "x")},
                  data={"kind": "hara"})["summary"]["created"] == 4


# --- N3: non-finite numbers --------------------------------------------------------------------------------------------


def test_n3_enum_scores_and_number_fields_refuse_nan_and_infinity(team, project):
    for bad in (float("nan"), float("inf"), float("-inf")):
        with pytest.raises(ValueError):
            EnumOption(key="a", label="A", value=bad)
    assert EnumOption(key="a", label="A", value=2.5).value == 2.5
    c, m = team["contributor"], team["manager"]
    cfg = m.get(f"/projects/{project}/config")["config"]
    next(t for t in cfg["item_types"] if t["key"] == "test_case")["fields"][0]["options"][0]["value"] = "@@NAN@@"
    text = json.dumps({"config": cfg}).replace('"@@NAN@@"', "NaN")  # JSON the standard does not know, Python reads
    res = m.c.put(f"/api/v1/projects/{project}/config", content=text, headers={"content-type": "application/json"})
    assert res.status_code == 422
    for bad in ("nan", "inf", "-inf", "Infinity", 10 ** 400):
        res = c.post(f"/projects/{project}/items", {"type": "test_case", "title": "T", "fields": {"estimate": bad}},
                     expect=422)
        assert "estimate" in json.dumps(res["error"]["details"]).lower() or "Estimate" in json.dumps(res["error"])
    assert c.post(f"/projects/{project}/items", {"type": "test_case", "title": "T", "fields": {"estimate": "2.5"}},
                  expect=201)["fields"]["estimate"] == 2.5


# --- N7: audit evidence, strict flags, error detail, cut cells ----------------------------------------------------------


def audit_details(db, action):
    return [e.details for e in db.execute(select(AuditEntry).where(AuditEntry.action == action)).scalars()]


def test_n7a_ci_import_audit_names_the_file_and_its_hash(team, project, db):
    import hashlib

    c = team["contributor"]
    mk_case(c, project, "Case", automation_id="sensor.range.FullScale")
    junit = (FIXTURES / "junit.xml").read_bytes()
    c.post(f"/projects/{project}/test-runs/import-ci", files={"file": ("ci-results.xml", junit, "x")})
    c.post(f"/projects/{project}/test-runs/import-junit", files={"file": ("old.xml", junit, "x")})
    details = audit_details(db, "testrun.imported")
    assert {d["file"] for d in details} == {"ci-results.xml", "old.xml"}
    assert {d["sha256"] for d in details} == {hashlib.sha256(junit).hexdigest()}


def test_n7b_a_typo_in_a_yes_no_flag_is_refused_and_nothing_is_imported(team, project):
    c = team["contributor"]
    junit = (FIXTURES / "junit.xml").read_bytes()
    res = c.post(f"/projects/{project}/test-runs/import-ci", files={"file": ("a.xml", junit, "x")},
                 data={"dry_run": "ture"}, expect=422)
    assert "ture" in res["error"]["message"]
    assert c.get(f"/projects/{project}/test-runs")["total"] == 0
    csv_bytes = b"key,type,title\n,test_case,Typo\n"
    c.post(f"/projects/{project}/import", files={"file": ("a.csv", csv_bytes, "text/csv")},
           data={"dry_run": "flase"}, expect=422)
    assert c.get(f"/projects/{project}/items")["total"] == 0
    de = c.post(f"/projects/{project}/import", files={"file": ("a.csv", csv_bytes, "text/csv")},
                data={"dry_run": "flase"}, expect=422, headers={"Accept-Language": "de"})
    assert "kein Ja/Nein-Wert" in de["error"]["message"]
    for word in ("true", "1", "yes", "on", "false", "0", "no", "off", " TRUE "):
        c.post(f"/projects/{project}/import", files={"file": ("a.csv", csv_bytes, "text/csv")},
               data={"dry_run": word}, expect=200)
    assert c.get(f"/projects/{project}/items")["total"] == 4  # true-ish words dry-run, false-ish ones create


def test_n7c_import_junit_too_large_has_the_reason(team, project):
    c = team["contributor"]
    res = c.post(f"/projects/{project}/test-runs/import-junit",
                 files={"file": ("big.xml", b"<testsuite>" + b" " * (21 * 1024 * 1024), "x")}, expect=422)
    assert reason(res) == "file_too_large"


def test_n7d_cells_cut_by_the_export_carry_a_marker_and_are_refused_on_import(team, project):
    c = team["contributor"]
    p = f"/projects/{project}"
    long = "x" * 40_000
    case = mk_case(c, project, preconditions=long)
    cut = xlsx_safe.escape_cell(long)
    assert len(cut) == xlsx_safe.MAX_CELL and cut.endswith("[cut]") and xlsx_safe.is_cut(cut)
    assert xlsx_safe.escape_cell("y" * xlsx_safe.MAX_CELL) == "y" * xlsx_safe.MAX_CELL  # exactly the limit: no cut
    assert not xlsx_safe.is_cut("short [cut]")
    # Excel (generic export and case export) shows the marker; a CSV is never cut (review round R1)
    assert b"[cut]" not in raw(c, f"{p}/export.csv?type=test_case").content
    assert b"[cut]" not in raw(c, f"{p}/test-cases/export.csv").content
    generic_xlsx = raw(c, f"{p}/export.xlsx?type=test_case").content
    cases_xlsx = raw(c, f"{p}/test-cases/export.xlsx").content
    sheet = load_workbook(io.BytesIO(cases_xlsx)).active
    assert "[cut]" in json.dumps([[c_.value for c_ in r] for r in sheet.iter_rows()])
    # ... and importing a cut Excel cell is a row error: the case is never silently shortened
    res = c.post(f"{p}/import", files={"file": ("g.xlsx", generic_xlsx, "x")}, data={"dry_run": "false"})
    assert res["applied"] is False and res["results"][0]["code"] == "truncated_cell"
    res = post_cases(c, project, cases_xlsx, name="c.xlsx", dry=False)
    assert res["applied"] is False and res["results"][0]["code"] == "truncated_cell", res["results"]
    assert c.get(f"{p}/items/{case['key']}")["fields"]["preconditions"] == long
