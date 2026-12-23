"""Structure import in the browser: a parts list (CSV with a level column and line columns) is previewed, applied, and
the BOM shows the lines with their quantities and rolled-up totals. The data is built through the API."""

import uuid

from playwright.sync_api import Page, expect

from conftest import login, shot

DEMO_PW = "demo1234"
API = "/api/v1/projects/DEMO"


def test_import_a_parts_list_into_the_bom(page: Page):
    login(page, "alex", DEMO_PW)
    tag = uuid.uuid4().hex[:6]
    resp = page.request.post(f"{API}/items", data={"type": "system_element", "title": f"E2E import product {tag}",
                                                   "fields": {"level": "product"}})
    assert resp.ok, resp.text()
    root = resp.json()["key"]
    parts = (
        "level,key,type,title,line.quantity,line.unit,line.find_number\n"
        f"1,#a,system_element,E2E gearbox {tag},2,pcs,10\n"
        f"2,#b,system_element,E2E bearing {tag},4,pcs,20\n"
        f"1,#c,system_element,E2E cable {tag},5,m,30\n"
        f"2,#b,system_element,E2E bearing {tag},1,pcs,40\n"  # the same part again, under the cable
    )
    page.goto(f"/p/DEMO/structure?root={root}&view=bom")
    expect(page.get_by_test_id("bom-view")).to_be_visible()
    page.get_by_test_id("bom-import-open").click()
    page.locator("input[type=file]").last.set_input_files(
        files=[{"name": "parts.csv", "mimeType": "text/csv", "buffer": parts.encode()}])
    expect(page.get_by_test_id("bom-import-parent")).to_have_value(root)

    # preview: nothing is written yet
    page.get_by_test_id("bom-import-preview").click()
    result = page.get_by_test_id("bom-import-result")
    expect(result).to_contain_text("Preview")
    expect(page.get_by_test_id("bom-import-lines")).to_have_text("lines: 4")
    expect(result).to_contain_text("created: 3")
    expect(page.get_by_test_id("bom-import-error-row")).to_have_count(0)
    shot(page, "bom-import-preview")

    # apply: the dialog closes and the BOM shows the lines with quantities and totals
    page.get_by_test_id("bom-import-apply").click()
    table = page.get_by_test_id("bom-table")
    expect(table).to_contain_text(f"E2E gearbox {tag}")
    expect(table).to_contain_text(f"E2E cable {tag}")
    expect(table.get_by_text(f"E2E bearing {tag}")).to_have_count(2)
    totals = [t.strip() for t in table.locator("[data-testid^=bom-total-]").all_inner_texts()]
    # gearbox 2, its bearing 2 x 4 = 8, cable 5, the same bearing under the cable 5 x 1 = 5
    assert sorted(totals) == ["2", "5", "5", "8"], totals
    shot(page, "bom-import-applied")


def test_a_file_with_a_level_jump_is_not_applied(page: Page):
    login(page, "alex", DEMO_PW)
    resp = page.request.post(f"{API}/items", data={"type": "system_element", "title": "E2E import product jump",
                                                   "fields": {"level": "product"}})
    root = resp.json()["key"]
    bad = "level,type,title,line.quantity\n1,system_element,E2E first,1\n3,system_element,E2E too deep,1\n"
    page.goto(f"/p/DEMO/structure?root={root}&view=bom")
    page.get_by_test_id("bom-import-open").click()
    page.locator("input[type=file]").last.set_input_files(
        files=[{"name": "bad.csv", "mimeType": "text/csv", "buffer": bad.encode()}])
    page.get_by_test_id("bom-import-preview").click()
    expect(page.get_by_test_id("bom-import-error-row")).to_contain_text("Row 3")
    expect(page.get_by_test_id("bom-import-apply")).to_be_disabled()
