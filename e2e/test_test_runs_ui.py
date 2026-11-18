"""Test runs in the browser (ADR-0037): adding test cases from the project / a specification / a baseline, pinned versions,
the overview metrics, exports, run templates and run parameters. Every test builds its own data through the API."""

import csv
import io
import json
import re
import uuid
import zipfile

from playwright.sync_api import Page, expect

from conftest import add_filter, choose, login, shot

DEMO_PW = "demo1234"
API = "/api/v1/projects/DEMO"


# --- fixtures through the API ---------------------------------------------------------------------------------------

def _post(page: Page, path: str, data: dict) -> dict:
    resp = page.request.post(f"{API}{path}", data=data)
    assert resp.ok, f"{path}: {resp.status} {resp.text()}"
    return resp.json()


def _cases(page: Page, tag: str, n: int, *, parent: str | None = None) -> list[str]:
    """n draft test cases with two steps each; the title carries the tag so a search finds exactly these."""
    keys = []
    for i in range(1, n + 1):
        fields = {"test_level": "system", "test_steps": [{"step": f"Original step {i}.1", "expected": "ok"},
                                                          {"step": f"Original step {i}.2", "expected": "ok"}]}
        body = {"type": "test_case", "title": f"E2E {tag} case {i}", "fields": fields}
        if parent:
            body["parent"] = parent
        keys.append(_post(page, "/items", body)["key"])
    return keys


def _spec(page: Page, tag: str, n: int) -> tuple[str, list[str]]:
    spec = _post(page, "/items", {"type": "specification", "title": f"E2E {tag} test specification"})["key"]
    return spec, _cases(page, tag, n, parent=spec)


def _run(page: Page, title: str, **fields) -> str:
    return _post(page, "/items", {"type": "test_run", "title": title, "fields": fields})["key"]


def _baseline(page: Page, name: str, scope: str) -> dict:
    return _post(page, "/baselines", {"name": name, "scope": scope})


def _records(page: Page, run: str) -> list[dict]:
    resp = page.request.get(f"{API}/test-runs/{run}/records")
    assert resp.ok, resp.text()
    return resp.json()


def _result(page: Page, run: str, record_id: str, result: str, **extra) -> None:
    resp = page.request.patch(f"{API}/test-runs/{run}/records/{record_id}", data={"result": result, **extra})
    assert resp.ok, resp.text()


def _pick_spec(page: Page, spec: str) -> None:
    box = page.get_by_test_id("spec-picker")
    box.click()
    box.fill(spec)
    page.get_by_role("option", name=re.compile(rf"^{spec} ")).first.click()


def _open_dialog(page: Page, run: str, tab: str = "records") -> None:
    page.goto(f"/p/DEMO/items/{run}?tab={tab}")
    page.get_by_test_id("add-cases").click()
    expect(page.get_by_test_id("add-cases-dialog")).to_be_visible()


# --- adding test cases ----------------------------------------------------------------------------------------------

def test_add_test_cases_from_the_project_picker(page: Page):
    login(page, "max", DEMO_PW)
    tag = uuid.uuid4().hex[:6]
    cases = _cases(page, tag, 3)
    run = _run(page, f"E2E picker run {tag}")
    _open_dialog(page, run)

    page.get_by_test_id("items-search").fill(tag)
    for key in cases:
        expect(page.get_by_test_id(f"pick-row-{key}")).to_be_visible()
    add_filter(page, "state", options=("draft",))  # the filter chip narrows the picker; the drafts are still there
    expect(page.get_by_test_id(f"pick-row-{cases[0]}")).to_be_visible()

    page.get_by_test_id(f"pick-select-{cases[0]}").check()
    page.get_by_test_id(f"pick-select-{cases[1]}").check()
    expect(page.get_by_test_id("pick-count")).to_contain_text("2")
    expect(page.get_by_test_id("add-apply")).to_be_disabled()  # nothing is written before the preview
    page.get_by_test_id("add-preview").click()
    preview = page.get_by_test_id("preview-table")
    expect(preview).to_be_visible()
    expect(preview.locator("[data-testid^=preview-row-]")).to_have_count(2)
    shot(page, "test-run-add-picker-preview")
    assert _records(page, run) == []  # a dry run writes nothing
    page.get_by_test_id("add-apply").click()
    expect(page.get_by_text("Added 2 test case(s)")).to_be_visible()
    table = page.get_by_test_id("records-table")
    expect(table.locator("tbody tr")).to_have_count(2)
    assert {r["test_case"] for r in _records(page, run)} == set(cases[:2])

    # the same cases are offered again, but marked "in run" and not selectable
    page.get_by_test_id("add-cases").click()
    page.get_by_test_id("items-search").fill(tag)
    expect(page.get_by_test_id(f"pick-inrun-{cases[0]}")).to_be_visible()
    expect(page.get_by_test_id(f"pick-select-{cases[0]}")).to_be_disabled()
    expect(page.get_by_test_id(f"pick-inrun-{cases[2]}")).to_have_count(0)
    expect(page.get_by_test_id(f"pick-select-{cases[2]}")).to_be_enabled()


def test_add_test_cases_from_a_specification_in_document_order(page: Page):
    login(page, "max", DEMO_PW)
    tag = uuid.uuid4().hex[:6]
    spec, cases = _spec(page, tag, 3)
    run = _run(page, f"E2E document run {tag}")
    _open_dialog(page, run)

    page.get_by_test_id("add-tab-spec").click()
    _pick_spec(page, spec)
    page.get_by_test_id("add-preview").click()
    preview = page.get_by_test_id("preview-table")
    expect(preview.locator("[data-testid^=preview-row-]")).to_have_count(3)
    shot(page, "test-run-add-document-preview")
    ids = preview.locator("[data-testid^=preview-row-]").evaluate_all("els => els.map(e => e.dataset.testid)")
    assert [i.removeprefix("preview-row-") for i in ids] == cases  # document order, not alphabetical or by key
    page.get_by_test_id("add-apply").click()
    expect(page.get_by_text("Added 3 test case(s)")).to_be_visible()
    records = _records(page, run)
    assert [r["test_case"] for r in records] == cases
    assert {r["source"] for r in records} == {"document"} and not any(r["pinned"] for r in records)
    expect(page.get_by_test_id(f"source-{cases[0]}")).to_have_attribute("data-source", "document")
    expect(page.get_by_test_id(f"pinned-{cases[0]}")).to_have_count(0)  # a live selection is not frozen


def test_add_test_cases_from_a_baseline_pins_the_versions(page: Page):
    login(page, "max", DEMO_PW)
    tag = uuid.uuid4().hex[:6]
    spec, cases = _spec(page, tag, 2)
    baseline = _baseline(page, f"E2E baseline {tag}", spec)
    # after the baseline: the first case gets a third step and new wording, and a third case appears in the document
    edited = {"test_steps": [{"step": "Rewritten step", "expected": "changed"}, {"step": "Original step 1.2", "expected": "ok"},
                             {"step": "A new third step", "expected": "ok"}]}
    assert page.request.patch(f"{API}/items/{cases[0]}", data={"fields": edited}).ok
    late = _cases(page, f"{tag}late", 1, parent=spec)[0]
    run = _run(page, f"E2E baseline run {tag}")
    _open_dialog(page, run)

    page.get_by_test_id("add-tab-spec").click()
    _pick_spec(page, spec)
    page.get_by_test_id("spec-mode").get_by_text("Baseline", exact=True).click()
    choose(page, "spec-baseline", baseline["name"])
    expect(page.get_by_test_id("add-pin")).to_be_checked()  # a baseline always freezes
    expect(page.get_by_test_id("add-pin")).to_be_disabled()
    page.get_by_test_id("add-preview").click()
    preview = page.get_by_test_id("preview-table")
    expect(preview.locator("[data-testid^=preview-row-]")).to_have_count(2)  # the case added later is not in the baseline
    expect(preview.get_by_test_id(f"preview-row-{late}")).to_have_count(0)
    expect(preview.get_by_test_id(f"preview-version-{cases[0]}")).to_have_text("A.1")  # not the head, which is A.2
    expect(preview.get_by_test_id(f"preview-row-{cases[0]}")).to_contain_text("now A.2")
    shot(page, "test-run-add-baseline-preview")
    page.get_by_test_id("add-apply").click()
    expect(page.get_by_text("Added 2 test case(s)")).to_be_visible()

    expect(page.get_by_test_id(f"pinned-{cases[0]}")).to_be_visible()
    expect(page.get_by_test_id(f"pinned-{cases[1]}")).to_be_visible()
    expect(page.get_by_test_id(f"outdated-{cases[0]}")).to_be_visible()  # edited since: the record executes the older version
    expect(page.get_by_test_id(f"outdated-{cases[1]}")).to_have_count(0)
    expect(page.get_by_test_id(f"version-{cases[0]}")).to_contain_text("A.1")
    expect(page.get_by_test_id(f"source-{cases[0]}")).to_have_attribute("data-source", "baseline")
    shot(page, "test-run-baseline-records")

    # executing shows the steps of the pinned version, not the rewritten ones
    page.get_by_test_id(f"execute-{cases[0]}").click()
    drawer = page.get_by_test_id("execute-drawer")
    expect(drawer.locator("[data-testid^=exec-step-]")).to_have_count(2)
    expect(drawer.get_by_test_id("exec-step-1")).to_contain_text("Original step 1.1")
    expect(drawer).not_to_contain_text("Rewritten step")
    expect(drawer.get_by_test_id("execute-pinned")).to_contain_text(baseline["name"])
    expect(drawer.get_by_test_id("execute-outdated")).to_contain_text("now A.2")
    shot(page, "test-run-execute-pinned")


def test_remove_records_keeps_results(page: Page):
    login(page, "max", DEMO_PW)
    tag = uuid.uuid4().hex[:6]
    cases = _cases(page, tag, 2)
    run = _run(page, f"E2E remove run {tag}")
    assert _post(page, f"/test-runs/{run}/records", {"test_cases": cases})
    executed = next(r for r in _records(page, run) if r["test_case"] == cases[0])
    _result(page, run, executed["id"], "passed")

    page.goto(f"/p/DEMO/items/{run}?tab=records")
    expect(page.get_by_test_id("records-table").locator("tbody tr")).to_have_count(2)  # loaded, so "select all" has rows
    page.get_by_test_id("records-select-all").check()
    page.get_by_test_id("remove-selected").click()
    expect(page.get_by_text("Removed 1 test case(s)")).to_be_visible()
    expect(page.get_by_text("results are kept as evidence", exact=False)).to_be_visible()  # the executed record is refused
    expect(page.get_by_test_id("records-table").locator("tbody tr")).to_have_count(1)
    assert [r["test_case"] for r in _records(page, run)] == [cases[0]]


def test_completed_run_cannot_change(page: Page):
    login(page, "max", DEMO_PW)
    tag = uuid.uuid4().hex[:6]
    cases = _cases(page, tag, 1)
    run = _run(page, f"E2E frozen run {tag}")
    _post(page, f"/test-runs/{run}/records", {"test_cases": cases})
    _result(page, run, _records(page, run)[0]["id"], "passed")
    _post(page, f"/items/{run}/transitions/start", {})
    _post(page, f"/items/{run}/transitions/complete", {})

    page.goto(f"/p/DEMO/items/{run}?tab=records")
    expect(page.get_by_test_id("records-locked")).to_be_visible()
    expect(page.get_by_test_id("records-locked")).to_contain_text("locked")
    expect(page.get_by_test_id("add-cases")).to_have_count(0)
    expect(page.get_by_test_id("remove-selected")).to_have_count(0)
    page.get_by_test_id(f"execute-{cases[0]}").click()
    expect(page.get_by_test_id("execute-locked")).to_be_visible()
    # the API refuses as well
    resp = page.request.post(f"{API}/test-runs/{run}/records", data={"test_cases": _cases(page, tag + "x", 1)})
    assert resp.status == 423, resp.text()


# --- overview and exports -------------------------------------------------------------------------------------------

def test_run_overview_shows_the_metrics(page: Page):
    login(page, "max", DEMO_PW)
    tag = uuid.uuid4().hex[:6]
    cases = _cases(page, tag, 3)
    run = _run(page, f"E2E overview run {tag}")
    _post(page, f"/test-runs/{run}/records", {"test_cases": cases})
    by_case = {r["test_case"]: r["id"] for r in _records(page, run)}
    _result(page, run, by_case[cases[0]], "passed", duration_ms=60_000)
    _result(page, run, by_case[cases[1]], "failed", duration_ms=120_000)

    page.goto(f"/p/DEMO/items/{run}")
    expect(page.get_by_test_id("run-overview")).to_be_visible()
    progress = page.get_by_test_id("run-progress")
    expect(progress).to_contain_text("2/3")
    expect(progress).to_contain_text("67 %")
    expect(page.get_by_test_id("run-results-chart")).to_be_visible()
    expect(page.get_by_test_id("run-count-passed")).to_contain_text("1")
    expect(page.get_by_test_id("run-count-failed")).to_contain_text("1")
    expect(page.get_by_test_id("run-count-not_run")).to_contain_text("1")
    expect(page.get_by_test_id("run-pass-rate")).to_contain_text("50 %")  # not-run records carry no verdict
    expect(page.get_by_test_id("run-attention")).to_contain_text("1")
    expect(page.get_by_test_id("run-time")).to_contain_text("3 min")
    expect(page.get_by_test_id("run-testers").locator("tbody tr")).to_have_count(1)
    shot(page, "test-run-overview")

    # the same figures appear as progress in the run list of the verification page
    page.goto("/p/DEMO/verification")
    expect(page.get_by_test_id(f"run-progress-{run}")).to_contain_text("2/3")


def test_export_a_run_as_excel_csv_and_json(page: Page):
    login(page, "max", DEMO_PW)
    tag = uuid.uuid4().hex[:6]
    cases = _cases(page, tag, 2)
    run = _run(page, f"E2E export run {tag}")
    _post(page, f"/test-runs/{run}/records", {"test_cases": cases})
    first = _records(page, run)[0]
    _result(page, run, first["id"], "passed", comment="=HYPERLINK(\"http://example.invalid\")")

    page.goto(f"/p/DEMO/items/{run}?tab=records")
    page.get_by_test_id("run-export").click()
    with page.expect_download() as dl:
        page.get_by_test_id("export-json").click()
    assert dl.value.suggested_filename == f"{run}-results.json"
    data = json.loads(open(dl.value.path(), encoding="utf-8").read())
    assert data["format"] == "ariadne-test-run/1"
    assert len(data["records"]) == 2 and all(c in json.dumps(data) for c in cases)

    page.get_by_test_id("run-export").click()
    with page.expect_download() as dl:
        page.get_by_test_id("export-xlsx").click()
    assert dl.value.suggested_filename == f"{run}-results.xlsx"
    with zipfile.ZipFile(dl.value.path()) as book:  # an Excel file is a zip of XML parts
        workbook = book.read("xl/workbook.xml").decode()
        sheets = {n for n in book.namelist() if n.startswith("xl/worksheets/")}
        formulas = "".join(book.read(n).decode() for n in sheets)
        strings = formulas + (book.read("xl/sharedStrings.xml").decode() if "xl/sharedStrings.xml" in book.namelist() else "")
    assert "Records" in workbook and "Summary" in workbook
    assert all(c in strings for c in cases)
    assert "<f>" not in formulas  # a comment starting with "=" is stored as text, never as a formula

    page.get_by_test_id("run-export").click()
    with page.expect_download() as dl:
        page.get_by_test_id("export-csv").click()
    assert dl.value.suggested_filename == f"{run}-results.csv"
    rows = list(csv.reader(io.StringIO(open(dl.value.path(), encoding="utf-8-sig").read())))
    assert "test_case" in rows[0] and {r[rows[0].index("test_case")] for r in rows[1:]} == set(cases)


# --- templates and parameters ---------------------------------------------------------------------------------------

def test_create_a_run_from_a_template(page: Page):
    login(page, "max", DEMO_PW)
    tag = uuid.uuid4().hex[:6]
    spec, cases = _spec(page, tag, 2)
    baseline = _baseline(page, f"E2E template baseline {tag}", spec)
    late = _cases(page, f"{tag}late", 1, parent=spec)[0]  # in the live document, not in the baseline
    template = _post(page, "/items", {"type": "test_run_template", "title": f"E2E template {tag}", "fields": {
        "selection_document": spec, "run_kind": "regression", "build": "1.0.0",
        "parameters": [{"key": "OS", "value": "Linux"}]}})["key"]

    page.goto("/p/DEMO/verification")
    page.get_by_test_id("tab-templates").click()
    expect(page.get_by_test_id(f"template-{template}")).to_contain_text(spec)
    page.get_by_test_id("tab-runs").click()

    # 1. as the template says: the live document
    page.get_by_test_id("new-run").click()
    page.get_by_test_id("new-run-template").click()
    choose(page, "template-select", f"E2E template {tag}")
    page.get_by_test_id("template-run-build").fill("2.0.1")
    shot(page, "test-run-from-template")
    page.get_by_test_id("template-create").click()
    page.wait_for_url(re.compile(r"/items/TR-\d+\?tab=records"))
    live_run = page.url.split("/items/")[1].split("?")[0]
    expect(page.get_by_test_id("records-table").locator("tbody tr")).to_have_count(3)
    expect(page.get_by_test_id(f"record-{late}")).to_be_visible()
    run = {r["test_case"]: r for r in _records(page, live_run)}
    assert set(run) == {*cases, late} and not any(r["pinned"] for r in run.values())
    detail = page.request.get(f"{API}/items/{live_run}").json()
    assert detail["fields"]["build"] == "2.0.1" and detail["fields"]["run_kind"] == "regression"  # own value, copied kind
    assert detail["fields"]["parameters"] == [{"key": "OS", "value": "Linux"}]
    page.get_by_role("tab", name="Overview").click()
    expect(page.get_by_test_id("run-parameters")).to_contain_text("OS = Linux")
    expect(page.get_by_test_id("run-template")).to_contain_text(template)

    # 2. with a baseline override: frozen on what the baseline holds
    page.goto("/p/DEMO/verification")
    page.get_by_test_id("new-run").click()
    page.get_by_test_id("new-run-template").click()
    choose(page, "template-select", f"E2E template {tag}")
    choose(page, "template-baseline", baseline["name"])
    page.get_by_test_id("template-create").click()
    page.wait_for_url(re.compile(r"/items/TR-\d+\?tab=records"))
    frozen_run = page.url.split("/items/")[1].split("?")[0]
    assert frozen_run != live_run
    expect(page.get_by_test_id("records-table").locator("tbody tr")).to_have_count(2)
    expect(page.get_by_test_id(f"pinned-{cases[0]}")).to_be_visible()
    assert {r["test_case"] for r in _records(page, frozen_run)} == set(cases)

    # the template page lists both runs
    page.goto(f"/p/DEMO/items/{template}?tab=rule")
    expect(page.get_by_text(live_run, exact=True)).to_be_visible()
    expect(page.get_by_text(frozen_run, exact=True)).to_be_visible()


def test_run_parameters_are_edited_as_key_value_pairs(page: Page):
    login(page, "max", DEMO_PW)
    run = _run(page, f"E2E parameters run {uuid.uuid4().hex[:4]}")
    page.goto(f"/p/DEMO/items/{run}")
    page.get_by_test_id("edit-item").click()
    editor = page.get_by_test_id("field-parameters")
    editor.get_by_test_id("kv-add").click()
    editor.get_by_test_id("kv-key-0").fill("OS")
    editor.get_by_test_id("kv-value-0").fill("Linux")
    editor.get_by_test_id("kv-add").click()
    editor.get_by_test_id("kv-key-1").fill("Fixture")
    editor.get_by_test_id("kv-value-1").fill("B")
    page.get_by_test_id("item-save").click()
    expect(page.get_by_test_id("run-parameters")).to_contain_text("OS = Linux")
    expect(page.get_by_test_id("run-parameters")).to_contain_text("Fixture = B")
    assert page.request.get(f"{API}/items/{run}").json()["fields"]["parameters"] == [
        {"key": "OS", "value": "Linux"}, {"key": "Fixture", "value": "B"}]
    # a key twice is refused by the server and shown to the user
    page.get_by_test_id("edit-item").click()
    editor = page.get_by_test_id("field-parameters")
    editor.get_by_test_id("kv-key-1").fill("OS")
    page.get_by_test_id("item-save").click()
    expect(page.get_by_text("Action failed")).to_be_visible()
    assert page.request.get(f"{API}/items/{run}").json()["fields"]["parameters"][1]["key"] == "Fixture"


# --- fix round F1: pinning existing records, partial saves, export errors ---------------------------------------------

def _wait_for(check, what: str, seconds: float = 8.0):
    """Poll an API condition (the UI saves on blur, asynchronously)."""
    import time
    end = time.time() + seconds
    while time.time() < end:
        value = check()
        if value:
            return value
        time.sleep(0.25)
    raise AssertionError(f"timed out: {what}")


def test_baseline_pins_records_that_only_follow_the_head(page: Page):
    login(page, "max", DEMO_PW)
    tag = uuid.uuid4().hex[:6]
    spec, cases = _spec(page, tag, 2)
    baseline = _baseline(page, f"E2E pin baseline {tag}", spec)
    edited = {"test_steps": [{"step": "Rewritten", "expected": "changed"}]}
    assert page.request.patch(f"{API}/items/{cases[0]}", data={"fields": edited}).ok  # head A.2, baseline A.1
    run = _run(page, f"E2E pin existing run {tag}")
    _post(page, f"/test-runs/{run}/records", {"test_cases": cases})  # picked by hand: they follow the head
    assert not any(r["pinned"] for r in _records(page, run))

    _open_dialog(page, run)
    page.get_by_test_id("add-tab-spec").click()
    _pick_spec(page, spec)
    page.get_by_test_id("spec-mode").get_by_text("Baseline", exact=True).click()
    choose(page, "spec-baseline", baseline["name"])
    page.get_by_test_id("add-preview").click()
    preview = page.get_by_test_id("preview-table")
    expect(preview.get_by_test_id(f"preview-row-{cases[0]}")).to_contain_text("will be pinned to the baseline")
    expect(preview.get_by_test_id("preview-count-pinned_existing")).to_contain_text("2")
    expect(page.get_by_test_id("add-apply")).to_be_enabled()  # nothing is new, but two records get pinned
    expect(page.get_by_test_id(f"preview-select-{cases[0]}")).to_be_checked()
    page.get_by_test_id("add-apply").click()
    expect(page.get_by_text("2 existing record(s) pinned", exact=False)).to_be_visible()

    expect(page.get_by_test_id(f"pinned-{cases[0]}")).to_be_visible()
    expect(page.get_by_test_id(f"version-{cases[0]}")).to_contain_text("A.1")  # the baseline's version, not the head
    expect(page.get_by_test_id(f"outdated-{cases[0]}")).to_be_visible()
    records = {r["test_case"]: r for r in _records(page, run)}
    assert all(r["pinned"] and r["source"] == "baseline" and r["baseline"]["name"] == baseline["name"] for r in records.values())
    assert len(records) == 2  # nobody was added twice


def test_editing_a_comment_keeps_result_and_time(page: Page):
    login(page, "max", DEMO_PW)
    tag = uuid.uuid4().hex[:6]
    case = _cases(page, tag, 1)[0]
    run = _run(page, f"E2E comment run {tag}")
    _post(page, f"/test-runs/{run}/records", {"test_cases": [case]})
    rec = _records(page, run)[0]
    _result(page, run, rec["id"], "passed", duration_ms=90_000)
    before = _records(page, run)[0]

    page.goto(f"/p/DEMO/items/{run}?tab=records")
    box = page.get_by_test_id(f"record-{case}").get_by_role("textbox")
    box.fill("Observed a slight drift")
    box.blur()
    after = _wait_for(lambda: next((r for r in _records(page, run) if r["comment"] == "Observed a slight drift"), None), "comment saved")
    assert after["result"] == "passed" and after["duration_ms"] == 90_000
    assert after["executed_at"] == before["executed_at"] and after["executed_by"] == before["executed_by"]


def test_opening_the_drawer_does_not_downgrade_a_result(page: Page):
    login(page, "max", DEMO_PW)
    tag = uuid.uuid4().hex[:6]
    case = _cases(page, tag, 1)[0]  # two steps
    run = _run(page, f"E2E drawer run {tag}")
    _post(page, f"/test-runs/{run}/records", {"test_cases": [case]})
    _result(page, run, _records(page, run)[0]["id"], "passed")  # set in the table: no step results exist

    page.goto(f"/p/DEMO/items/{run}?tab=records")
    page.get_by_test_id(f"execute-{case}").click()
    drawer = page.get_by_test_id("execute-drawer")
    drawer.get_by_test_id("execute-save").click()  # no step touched
    expect(page.get_by_text("Saved — passed")).to_be_visible()
    rec = _records(page, run)[0]
    assert rec["result"] == "passed" and rec["step_results"] == []

    # touching a step applies the result derived from the steps
    drawer.get_by_test_id("exec-step-1").get_by_text("Fail", exact=True).click()
    drawer.get_by_test_id("exec-step-2").get_by_text("Pass", exact=True).click()
    drawer.get_by_test_id("execute-save").click()
    expect(page.get_by_text("Saved — failed")).to_be_visible()
    assert _records(page, run)[0]["result"] == "failed"


def test_a_refused_export_shows_a_message_and_offers_the_export_without_steps(page: Page):
    login(page, "max", DEMO_PW)
    tag = uuid.uuid4().hex[:6]
    cases = _cases(page, tag, 1)
    run = _run(page, f"E2E export error run {tag}")
    _post(page, f"/test-runs/{run}/records", {"test_cases": cases})
    refusal = {"error": {"code": "validation_failed", "message": "The run has 60000 step rows", "details": {}}}
    page.route(re.compile(r"/export\.xlsx$"), lambda route: route.fulfill(status=422, content_type="application/json", body=json.dumps(refusal)))

    page.goto(f"/p/DEMO/items/{run}?tab=records")
    url = page.url
    page.get_by_test_id("run-export").click()
    page.get_by_test_id("export-xlsx").click()
    expect(page.get_by_text("The run has 60000 step rows", exact=False)).to_be_visible()
    expect(page.get_by_text("without the step results", exact=False)).to_be_visible()
    assert page.url == url  # the browser did not navigate to the raw error answer

    page.get_by_test_id("run-export").click()
    with page.expect_download() as dl:
        page.get_by_test_id("export-xlsx-nosteps").click()
    assert dl.value.suggested_filename == f"{run}-results.xlsx"
    with zipfile.ZipFile(dl.value.path()) as book:
        assert "xl/workbook.xml" in book.namelist()
