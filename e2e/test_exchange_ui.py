"""Verification exchange in the browser: offline results (export, fill in Excel, import with preview, conflicts, errors),
CI result formats with a preview, the test-case exchange with steps, the PDF report, and the German labels.
Every test builds its own data through the API."""

import csv
import io
import uuid

import openpyxl
from playwright.sync_api import Page, expect

from conftest import ADMIN_PASSWORD, BASE_URL, choose, login, shot

DEMO_PW = "demo1234"
API = "/api/v1/projects/DEMO"
VIEWER_PW = "reader-password-3"


# --- fixtures through the API ---------------------------------------------------------------------------------------

def _post(page: Page, path: str, data: dict) -> dict:
    resp = page.request.post(f"{API}{path}", data=data)
    assert resp.ok, f"{path}: {resp.status} {resp.text()}"
    return resp.json()


def _cases(page: Page, tag: str, n: int) -> list[str]:
    keys = []
    for i in range(1, n + 1):
        fields = {"test_level": "system", "test_steps": [{"step": f"Step {i}.1 {tag}", "expected": "ok"},
                                                          {"step": f"Step {i}.2 {tag}", "expected": "ok"}]}
        keys.append(_post(page, "/items", {"type": "test_case", "title": f"E2E exchange {tag} case {i}", "fields": fields})["key"])
    return keys


def _run(page: Page, tag: str, cases: list[str]) -> str:
    run = _post(page, "/items", {"type": "test_run", "title": f"E2E exchange run {tag}"})["key"]
    _post(page, f"/test-runs/{run}/records", {"test_cases": cases})
    return run


def _records(page: Page, run: str) -> dict[str, dict]:
    resp = page.request.get(f"{API}/test-runs/{run}/records")
    assert resp.ok, resp.text()
    return {r["test_case"]: r for r in resp.json()}


def _set(page: Page, run: str, case: str, result: str, **extra) -> None:
    rec = _records(page, run)[case]
    resp = page.request.patch(f"{API}/test-runs/{run}/records/{rec['id']}", data={"result": result, **extra})
    assert resp.ok, resp.text()


def _open_records(page: Page, run: str) -> None:
    page.goto(f"/p/DEMO/items/{run}?tab=records")
    expect(page.get_by_test_id("records-table")).to_be_visible()


def _export_xlsx(page: Page, run: str, tmp_path) -> str:
    _open_records(page, run)
    page.get_by_test_id("run-export").click()
    with page.expect_download() as dl:
        page.get_by_test_id("export-xlsx").click()
    path = tmp_path / f"{run}-exported.xlsx"
    dl.value.save_as(str(path))
    return str(path)


def _fill(src: str, dst, edits: dict[str, dict[str, str]]) -> str:
    """Types into the Records sheet like a tester offline: edits = {test case key: {column: value}}."""
    wb = openpyxl.load_workbook(src)
    ws = wb["Records"]
    header = {str(c.value).strip(): c.column for c in ws[1] if c.value}
    for row in ws.iter_rows(min_row=2):
        key = row[header["test_case"] - 1].value
        for column, value in edits.get(key, {}).items():
            ws.cell(row=row[0].row, column=header[column]).value = value
    wb.save(str(dst))
    return str(dst)


def _choose_file(page: Page, test_id: str, path: str) -> None:
    with page.expect_file_chooser() as fc:
        page.get_by_test_id(test_id).click()
    fc.value.set_files(path)


def _open_import(page: Page) -> None:
    page.get_by_test_id("import-results").click()
    expect(page.get_by_test_id("import-results-dialog")).to_be_visible()


def _viewer(playwright) -> None:
    """A project reader named exviewer (created once through the admin API)."""
    admin = playwright.request.new_context(base_url=BASE_URL)
    assert admin.post("/api/v1/auth/login", data={"username": "admin", "password": ADMIN_PASSWORD}).ok
    created = admin.post("/api/v1/users", data={"username": "exviewer", "display_name": "Ex Viewer", "password": VIEWER_PW})
    if created.ok:
        assert admin.put("/api/v1/projects/DEMO/members", data={"user_id": created.json()["id"], "role": "viewer"}).ok
    admin.dispose()


# --- offline results ------------------------------------------------------------------------------------------------

def test_offline_round_trip_through_excel(page: Page, tmp_path):
    login(page, "max", DEMO_PW)
    tag = uuid.uuid4().hex[:6]
    a, b, c = _cases(page, tag, 3)
    run = _run(page, tag, [a, b, c])
    _set(page, run, c, "passed")  # evidence that exists before the export: the file must leave it alone

    source = _export_xlsx(page, run, tmp_path)
    filled = _fill(source, tmp_path / "filled.xlsx", {a: {"result": "failed", "comment": "19.2 mA"}, b: {"result": "passed"}})

    _open_records(page, run)
    _open_import(page)
    _choose_file(page, "ir-file", filled)  # the dry run starts by itself
    expect(page.get_by_test_id("ir-count-update")).to_contain_text("2")
    expect(page.get_by_test_id("ir-count-unchanged")).to_contain_text("1")
    expect(page.get_by_test_id("ir-count-conflict")).to_contain_text("0")
    expect(page.get_by_test_id("ir-count-error")).to_contain_text("0")
    expect(page.get_by_test_id(f"ir-row-{a}")).to_contain_text("19.2 mA")
    expect(page.get_by_test_id(f"ir-row-{a}")).to_have_attribute("data-status", "update")
    shot(page, "exchange-import-results-preview")
    assert _records(page, run)[a]["result"] == "not_run"  # a preview writes nothing
    page.get_by_test_id("ir-apply").click()
    expect(page.get_by_text("Imported 2 result row(s)")).to_be_visible()
    expect(page.get_by_test_id("import-results-dialog")).to_have_count(0)

    records = _records(page, run)
    assert records[a]["result"] == "failed" and records[a]["comment"] == "19.2 mA"
    assert records[b]["result"] == "passed" and records[c]["result"] == "passed"
    expect(page.get_by_test_id(f"record-{a}").locator("input").last).to_have_value("19.2 mA")  # refetched, no reload

    # the same file once more: nothing is left to do
    _open_import(page)
    _choose_file(page, "ir-file", filled)
    expect(page.get_by_test_id("ir-count-unchanged")).to_contain_text("3")
    expect(page.get_by_test_id("ir-count-update")).to_contain_text("0")
    expect(page.get_by_test_id("ir-apply")).to_be_disabled()


def test_conflict_stays_untouched_until_overwrite_is_ticked(page: Page, tmp_path):
    login(page, "max", DEMO_PW)
    tag = uuid.uuid4().hex[:6]
    a, b = _cases(page, tag, 2)
    run = _run(page, tag, [a, b])
    filled = _fill(_export_xlsx(page, run, tmp_path), tmp_path / "filled.xlsx", {a: {"result": "failed"}, b: {"result": "passed"}})
    _set(page, run, a, "passed")  # somebody executed it online while the file was on the road

    _open_records(page, run)
    _open_import(page)
    _choose_file(page, "ir-file", filled)
    expect(page.get_by_test_id("ir-count-conflict")).to_contain_text("1")
    expect(page.get_by_test_id("ir-count-update")).to_contain_text("1")
    expect(page.get_by_test_id(f"ir-row-{a}")).to_have_attribute("data-status", "conflict")
    expect(page.get_by_test_id(f"ir-row-{a}")).to_contain_text("Changed in the meantime")
    shot(page, "exchange-import-results-conflict")
    page.get_by_test_id("ir-apply").click()
    expect(page.get_by_test_id("import-results-dialog")).to_have_count(0)
    records = _records(page, run)
    assert records[a]["result"] == "passed"  # the online result was kept
    assert records[b]["result"] == "passed"

    _open_import(page)
    _choose_file(page, "ir-file", filled)
    expect(page.get_by_test_id("ir-count-conflict")).to_contain_text("1")
    expect(page.get_by_test_id("ir-apply")).to_be_disabled()  # only a conflict is left: nothing to apply
    page.get_by_test_id("ir-overwrite").check()
    expect(page.get_by_test_id(f"ir-row-{a}")).to_have_attribute("data-status", "update")
    expect(page.get_by_test_id("ir-apply")).to_be_enabled()
    page.get_by_test_id("ir-apply").click()
    expect(page.get_by_test_id("import-results-dialog")).to_have_count(0)
    assert _records(page, run)[a]["result"] == "failed"


def test_an_error_row_blocks_apply_until_valid_rows_only_is_ticked(page: Page, tmp_path):
    login(page, "max", DEMO_PW)
    tag = uuid.uuid4().hex[:6]
    a, b = _cases(page, tag, 2)
    run = _run(page, tag, [a, b])
    filled = _fill(_export_xlsx(page, run, tmp_path), tmp_path / "filled.xlsx", {a: {"result": "failed"}, b: {"result": "bogus"}})

    _open_records(page, run)
    _open_import(page)
    _choose_file(page, "ir-file", filled)
    expect(page.get_by_test_id("ir-count-error")).to_contain_text("1")
    expect(page.get_by_test_id("ir-count-update")).to_contain_text("1")
    expect(page.get_by_test_id(f"ir-row-{b}")).to_have_attribute("data-status", "error")
    expect(page.get_by_test_id(f"ir-row-{b}")).to_contain_text("bogus")  # the server's message names the value
    expect(page.get_by_test_id("ir-apply")).to_be_disabled()
    shot(page, "exchange-import-results-error")
    page.get_by_test_id("ir-skip-invalid").check()
    expect(page.get_by_test_id("ir-apply")).to_be_enabled()
    page.get_by_test_id("ir-apply").click()
    expect(page.get_by_test_id("import-results-dialog")).to_have_count(0)
    records = _records(page, run)
    assert records[a]["result"] == "failed" and records[b]["result"] == "not_run"


def test_a_file_of_another_run_shows_the_server_message(page: Page, tmp_path):
    login(page, "max", DEMO_PW)
    tag = uuid.uuid4().hex[:6]
    a, = _cases(page, tag, 1)
    run1, run2 = _run(page, tag, [a]), _run(page, tag + "b", [a])
    other = _export_xlsx(page, run1, tmp_path)

    _open_records(page, run2)
    _open_import(page)
    _choose_file(page, "ir-file", other)
    expect(page.get_by_test_id("ir-error")).to_be_visible()
    expect(page.get_by_test_id("ir-error")).to_contain_text(run1)  # the message names both runs, no raw JSON
    expect(page.get_by_test_id("ir-error")).not_to_contain_text('"error"')
    expect(page.get_by_test_id("ir-apply")).to_be_disabled()
    assert page.url.endswith("tab=records")  # still on the run


def test_a_reader_and_a_frozen_run_have_no_import_button(page: Page, playwright):
    _viewer(playwright)
    login(page, "max", DEMO_PW)
    tag = uuid.uuid4().hex[:6]
    a, = _cases(page, tag, 1)
    open_run = _run(page, tag, [a])
    frozen_run = _run(page, tag + "f", [a])
    _set(page, frozen_run, a, "passed")
    _post(page, f"/items/{frozen_run}/transitions/start", {})
    _post(page, f"/items/{frozen_run}/transitions/complete", {})

    _open_records(page, open_run)
    expect(page.get_by_test_id("import-results")).to_be_visible()
    _open_records(page, frozen_run)
    expect(page.get_by_test_id("records-locked")).to_be_visible()
    expect(page.get_by_test_id("import-results")).to_have_count(0)
    # the API refuses a frozen run as well, also for a preview
    resp = page.request.post(f"{API}/test-runs/{frozen_run}/import-results",
                             multipart={"file": {"name": "r.csv", "mimeType": "text/csv", "buffer": b"test_case,result\n"}})
    assert resp.status == 423, resp.text()

    page.get_by_test_id("user-menu").click()
    page.get_by_test_id("logout").click()
    login(page, "exviewer", VIEWER_PW)
    _open_records(page, open_run)
    expect(page.get_by_test_id("import-results")).to_have_count(0)
    resp = page.request.post(f"{API}/test-runs/{open_run}/import-results",
                             multipart={"file": {"name": "r.csv", "mimeType": "text/csv", "buffer": b"test_case,result\n"}})
    assert resp.status == 403, resp.text()
    page.goto("/p/DEMO/verification")
    page.get_by_test_id("tab-cases").click()
    expect(page.get_by_test_id("cx-export-csv")).to_be_visible()  # a reader may export test cases
    expect(page.get_by_test_id("cx-dry")).to_have_count(0)  # but not import them


# --- PDF report -----------------------------------------------------------------------------------------------------

def test_pdf_report_from_the_run_export_menu(page: Page):
    login(page, "max", DEMO_PW)
    tag = uuid.uuid4().hex[:6]
    a, b = _cases(page, tag, 2)
    run = _run(page, tag, [a, b])
    _set(page, run, a, "failed", comment="19.2 mA")
    _open_records(page, run)
    for test_id in ("export-pdf", "export-pdf-all", "export-pdf-none"):
        page.get_by_test_id("run-export").click()
        with page.expect_download() as dl:
            page.get_by_test_id(test_id).click()
        assert dl.value.suggested_filename == f"{run}-report.pdf"
        with open(dl.value.path(), "rb") as f:
            assert f.read(5) == b"%PDF-"


# --- CI formats -----------------------------------------------------------------------------------------------------

def _nunit(cases: list[str]) -> str:
    tests = "".join(
        f'<test-case id="0-{i}" name="Test_{c}_Case" fullname="Sensor.Range.Test_{c}_Case" classname="Sensor.Range" '
        f'result="{"Passed" if i % 2 else "Failed"}" duration="0.1">'
        + ('' if i % 2 else '<failure><message>expected 20.0, got 19.2</message></failure>') + "</test-case>"
        for i, c in enumerate(cases, 1))
    return ('<?xml version="1.0" encoding="utf-8"?><test-run id="2" testcasecount="3" result="Failed" total="3">'
            '<test-suite type="Assembly" id="0-1" name="sensor.dll" fullname="sensor.dll" result="Failed">'
            f'<test-suite type="TestFixture" id="0-2" name="Range" fullname="Sensor.Range">{tests}'
            '<test-case id="0-9" name="Unmapped" fullname="Sensor.Other.Unmapped" classname="Sensor.Other" result="Passed" duration="0.1"/>'
            '</test-suite></test-suite></test-run>')


def test_ci_import_with_format_select_preview_and_import(page: Page, tmp_path):
    login(page, "max", DEMO_PW)
    tag = uuid.uuid4().hex[:6]
    a, b = _cases(page, tag, 2)
    nunit = tmp_path / "TestResult.xml"
    nunit.write_text(_nunit([a, b]), encoding="utf-8")

    page.goto("/p/DEMO/verification")
    page.get_by_test_id("tab-ci").click()
    choose(page, "ci-format", "NUnit")
    _choose_file(page, "ci-file", str(nunit))
    page.get_by_test_id("ci-preview").click()
    expect(page.get_by_test_id("ci-matched")).to_contain_text("2")
    expect(page.get_by_test_id("ci-unmatched")).to_contain_text("1")
    expect(page.get_by_test_id("ci-detected")).to_contain_text("NUnit 3")
    expect(page.get_by_test_id(f"ci-preview-row-{a}")).to_contain_text("passed")
    expect(page.get_by_test_id(f"ci-preview-row-{b}")).to_contain_text("failed")
    shot(page, "exchange-ci-preview")
    runs_before = page.request.get(f"{API}/items?type=test_run&limit=1").json()["total"]
    page.get_by_test_id("ci-import-run").click()  # opens the new run
    expect(page.get_by_test_id("records-table")).to_be_visible()
    assert "/items/TR-" in page.url and "tab=records" in page.url
    run = page.url.split("/items/")[1].split("?")[0]
    records = _records(page, run)
    assert {k: r["result"] for k, r in records.items()} == {a: "passed", b: "failed"}
    assert page.request.get(f"{API}/items?type=test_run&limit=1").json()["total"] == runs_before + 1  # the preview made none

    # a wrong format is an error alert with the server's message; the page stays
    page.goto("/p/DEMO/verification")
    page.get_by_test_id("tab-ci").click()
    choose(page, "ci-format", "Cucumber")
    _choose_file(page, "ci-file", str(nunit))
    page.get_by_test_id("ci-preview").click()
    expect(page.get_by_test_id("ci-error")).to_be_visible()
    expect(page.get_by_test_id("ci-error")).not_to_contain_text('"error"')
    assert page.url.endswith("/verification")
    expect(page.get_by_test_id("ci-preview-result")).to_have_count(0)

    # JUnit keeps working (format detected by the server)
    junit = tmp_path / "junit.xml"
    junit.write_text(f'<testsuites><testsuite name="s" tests="1"><testcase classname="x.y" name="test_{a}_range" time="0.1"/>'
                     "</testsuite></testsuites>", encoding="utf-8")
    choose(page, "ci-format", "Detect")
    _choose_file(page, "ci-file", str(junit))
    page.get_by_test_id("ci-preview").click()
    expect(page.get_by_test_id("ci-matched")).to_contain_text("1")
    expect(page.get_by_test_id("ci-detected")).to_contain_text("JUnit")


# --- test-case exchange ---------------------------------------------------------------------------------------------

def _download_csv(page: Page, trigger, tmp_path, name: str) -> list[list[str]]:
    with page.expect_download() as dl:
        trigger()
    path = tmp_path / name
    dl.value.save_as(str(path))
    return list(csv.reader(io.StringIO(path.read_text(encoding="utf-8-sig"))))


def _write_csv(rows: list[list[str]], path) -> str:
    buf = io.StringIO()
    csv.writer(buf).writerows(rows)
    path.write_text(buf.getvalue(), encoding="utf-8")
    return str(path)


def test_test_case_exchange_export_edit_dry_run_apply_and_reimport(page: Page, tmp_path):
    login(page, "max", DEMO_PW)
    tag = uuid.uuid4().hex[:6]
    cases = _cases(page, tag, 3)

    # the item list offers the export of test cases with steps only for a test case list
    page.goto(f"/p/DEMO/items?type=test_case&q={tag}")
    expect(page.get_by_test_id(f"row-{cases[0]}")).to_be_visible()
    page.get_by_test_id("items-export").click()
    expect(page.get_by_test_id("export-cases-xlsx")).to_be_visible()
    expect(page.get_by_test_id("export-cases-json")).to_be_visible()
    rows = _download_csv(page, lambda: page.get_by_test_id("export-cases-csv").click(), tmp_path, "cases.csv")
    header = rows[0]
    assert {"key", "title", "step_no", "step_action", "step_expected"} <= set(header)
    assert {r[header.index("key")] for r in rows[1:]} == set(cases)
    page.keyboard.press("Escape")
    page.goto("/p/DEMO/items")
    page.get_by_test_id("items-export").click()
    expect(page.get_by_test_id("export-cases-xlsx")).to_have_count(0)  # an all-items list does not
    page.keyboard.press("Escape")

    # edit offline: a third step for the first case and one new case
    def row(**cells) -> list[str]:
        out = [""] * len(header)
        for k, v in cells.items():
            out[header.index(k)] = v
        return out

    last = max(i for i, r in enumerate(rows) if r[header.index("key")] == cases[0])
    edited = rows[:last + 1] + [row(key=cases[0], step_no="3", step_action=f"Third step {tag}", step_expected="done")] + rows[last + 1:]
    edited.append(row(type="test_case", title=f"E2E exchange {tag} new case", step_no="1", step_action="Only step", step_expected="fine"))
    edited_path = _write_csv(edited, tmp_path / "edited.csv")

    page.goto("/p/DEMO/verification")
    page.get_by_test_id("tab-cases").click()
    _choose_file(page, "cx-file", edited_path)
    page.get_by_test_id("cx-dry").click()
    expect(page.get_by_test_id("cx-count-created")).to_contain_text("1")
    expect(page.get_by_test_id("cx-count-updated")).to_contain_text("1")
    expect(page.get_by_test_id("cx-count-unchanged")).to_contain_text("2")
    expect(page.get_by_test_id(f"cx-row-{cases[0]}")).to_contain_text("2 → 3")
    shot(page, "exchange-test-cases-dry-run")
    assert len(page.request.get(f"{API}/items/{cases[0]}").json()["fields"]["test_steps"]) == 2  # a dry run writes nothing
    page.get_by_test_id("cx-apply").click()
    expect(page.get_by_text("Test cases imported")).to_be_visible()
    steps = page.request.get(f"{API}/items/{cases[0]}").json()["fields"]["test_steps"]
    assert [s["step"] for s in steps][-1] == f"Third step {tag}" and len(steps) == 3
    found = page.request.get(f"{API}/items?q={tag}&type=test_case&limit=50").json()
    assert found["total"] == 4

    # export what is there now (filtered by text) and import it again: nothing changes
    page.get_by_test_id("cx-query").fill(tag)
    again = _download_csv(page, lambda: page.get_by_test_id("cx-export-csv").click(), tmp_path, "again.csv")
    assert len({r[again[0].index("key")] for r in again[1:]}) == 4
    _choose_file(page, "cx-file", _write_csv(again, tmp_path / "again-copy.csv"))
    page.get_by_test_id("cx-dry").click()
    expect(page.get_by_test_id("cx-count-unchanged")).to_contain_text("4")
    expect(page.get_by_test_id("cx-count-created")).to_contain_text("0")
    expect(page.get_by_test_id("cx-count-updated")).to_contain_text("0")


def test_test_case_import_error_row_blocks_apply(page: Page, tmp_path):
    login(page, "max", DEMO_PW)
    tag = uuid.uuid4().hex[:6]
    a, = _cases(page, tag, 1)
    rows = [["key", "title", "step_no", "step_action", "step_expected"],
            ["", "", "1", "Orphan step: no test case above it", "x"],  # a step row before any test case
            [a, "", "1", "Changed", "ok"]]
    page.goto("/p/DEMO/verification")
    page.get_by_test_id("tab-cases").click()
    _choose_file(page, "cx-file", _write_csv(rows, tmp_path / "bad.csv"))
    page.get_by_test_id("cx-dry").click()
    expect(page.get_by_test_id("cx-count-error")).to_contain_text("1")
    expect(page.get_by_test_id("cx-apply")).to_be_disabled()
    # a file that is no test case file at all: the server message in an alert, no raw JSON
    junk = tmp_path / "junk.csv"
    junk.write_text("alpha,beta\n1,2\n", encoding="utf-8")
    _choose_file(page, "cx-file", str(junk))
    page.get_by_test_id("cx-dry").click()
    expect(page.get_by_test_id("cx-error")).to_be_visible()
    expect(page.get_by_test_id("cx-error")).not_to_contain_text('"error"')


# --- German ---------------------------------------------------------------------------------------------------------

def test_german_labels_of_the_exchange(page: Page, tmp_path):
    login(page, "max", DEMO_PW)
    tag = uuid.uuid4().hex[:6]
    a, = _cases(page, tag, 1)
    run = _run(page, tag, [a])
    export = page.request.get(f"{API}/test-runs/{run}/export.csv")
    assert export.ok
    csv_path = tmp_path / "results.csv"
    csv_path.write_bytes(export.body())
    try:
        assert page.request.put("/api/v1/auth/me/locale", data={"locale": "de"}).ok
        _open_records(page, run)
        expect(page.get_by_test_id("import-results")).to_contain_text("Ergebnisse importieren")
        page.get_by_test_id("run-export").click()
        expect(page.get_by_text("PDF-Testbericht")).to_be_visible()
        page.keyboard.press("Escape")
        _open_import(page)
        expect(page.get_by_role("dialog")).to_contain_text(f"Ergebnisse in {run} importieren")
        _choose_file(page, "ir-file", str(csv_path))
        expect(page.get_by_label("Zwischenzeitlich geänderte Ergebnisse überschreiben")).to_be_visible()
        expect(page.get_by_label("Nur gültige Zeilen anwenden")).to_be_visible()
        expect(page.get_by_test_id("ir-warnings")).to_contain_text("Kennung des Testlaufs")  # warning code translated
        page.keyboard.press("Escape")
        page.goto("/p/DEMO/verification")
        page.get_by_test_id("tab-ci").click()
        expect(page.get_by_test_id("ci-format")).to_have_value("Automatisch erkennen")
        page.get_by_test_id("tab-cases").click()
        expect(page.get_by_text("Testfälle exportieren")).to_be_visible()
        expect(page.get_by_text("Testfälle importieren")).to_be_visible()
        shot(page, "exchange-german")
    finally:
        page.request.put("/api/v1/auth/me/locale", data={"locale": None})
