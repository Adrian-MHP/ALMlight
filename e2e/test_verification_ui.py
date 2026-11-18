"""Verification page in the browser: a test run can be exported as JUnit XML from the test runs table."""

import uuid
import xml.etree.ElementTree as ET

from playwright.sync_api import Page, expect

from conftest import login, shot

DEMO_PW = "demo1234"
API = "/api/v1/projects/DEMO"


def test_export_test_run_as_junit_xml(page: Page):
    login(page, "alex", DEMO_PW)
    title = f"E2E junit {uuid.uuid4().hex[:4]}"
    run = page.request.post(f"{API}/items", data={"type": "test_run", "title": title}).json()["key"]
    cases = ["TC-5", "TC-6"]
    assert page.request.post(f"{API}/test-runs/{run}/records", data={"test_cases": cases}).ok

    page.goto("/p/DEMO/verification")
    row = page.get_by_role("row").filter(has_text=run)
    expect(row).to_have_count(1)
    shot(page, "junit-export-runs-table")
    row.get_by_test_id("run-export").click()  # the export icon became a menu: Excel, CSV, JSON, JUnit XML
    with page.expect_download() as dl:
        page.get_by_test_id("export-junit").click()
    download = dl.value
    assert download.suggested_filename == f"{run}-junit.xml"

    root = ET.parse(download.path()).getroot()
    assert root.tag == "testsuites"
    suite = root.find("testsuite")
    assert suite is not None and title in suite.get("name")
    cases_xml = suite.findall("testcase")
    assert len(cases_xml) == len(cases)
    assert suite.get("tests") == str(len(cases)) and root.get("tests") == str(len(cases))
    # nothing has been executed yet: every record is exported as skipped, type "not_run" / "not run"
    assert [c.find("skipped").get("message") for c in cases_xml] == ["not run"] * len(cases)
    assert {c.find("skipped").get("type") for c in cases_xml} == {"not_run"}
    assert {p.get("name"): p.get("value") for p in suite.findall("properties/property")}["run"] == run
