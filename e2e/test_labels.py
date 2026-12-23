"""Item labels in the browser: two selected items are printed as labels (a PDF arrives), the dialog offers the label
stocks and the extra lines, and the item page and the BOM have their own entry. The data is built through the API."""

import uuid

from playwright.sync_api import Page, expect

from conftest import login, shot

DEMO_PW = "demo1234"
API = "/api/v1/projects/DEMO"


def make(page: Page, title: str) -> str:
    resp = page.request.post(f"{API}/items", data={"type": "system_element", "title": title,
                                                   "fields": {"level": "component"}})
    assert resp.ok, resp.text()
    return resp.json()["key"]


def test_print_labels_for_two_selected_items(page: Page):
    login(page, "alex", DEMO_PW)
    tag = uuid.uuid4().hex[:5]
    for n in range(2):
        make(page, f"E2E label {tag} {n}")
    page.goto("/p/DEMO/items")
    page.get_by_test_id("items-search").fill(f"E2E label {tag}")
    expect(page.get_by_test_id("items-table").locator("tbody tr")).to_have_count(2)
    page.get_by_test_id("select-page").check()
    expect(page.get_by_test_id("bulk-count")).to_have_text("2 selected")
    page.get_by_test_id("bulk-labels").click()
    dialog = page.get_by_test_id("labels-dialog")
    expect(dialog).to_be_visible()
    expect(page.get_by_test_id("labels-layout")).to_have_value("A4 sheet, 3 x 8 labels (63.5 x 33.9 mm)")
    shot(page, "labels-dialog")
    with page.expect_download() as download:
        page.get_by_test_id("labels-print").click()
    saved = download.value
    assert saved.suggested_filename.startswith("DEMO-labels-") and saved.suggested_filename.endswith(".pdf")
    with open(saved.path(), "rb") as f:
        assert f.read(5) == b"%PDF-"
    expect(dialog).to_have_count(0)


def test_a_single_item_has_a_label_action(page: Page):
    login(page, "alex", DEMO_PW)
    key = make(page, f"E2E single label {uuid.uuid4().hex[:5]}")
    page.goto(f"/p/DEMO/items/{key}")
    page.get_by_test_id("workflow-bar").get_by_role("button").last.click()
    page.get_by_test_id("item-print-label").click()
    expect(page.get_by_test_id("labels-dialog")).to_contain_text(f"Label for {key}")
    with page.expect_download() as download:
        page.get_by_test_id("labels-print").click()
    assert download.value.suggested_filename.endswith(".pdf")


def test_the_bom_prints_its_structure(page: Page):
    login(page, "alex", DEMO_PW)
    tag = uuid.uuid4().hex[:5]
    top, part = make(page, f"E2E label product {tag}"), make(page, f"E2E label part {tag}")
    resp = page.request.post(f"{API}/links", data={"type": "contains", "source": top, "target": part,
                                                   "attributes": {"quantity": 2}})
    assert resp.ok, resp.text()
    page.goto(f"/p/DEMO/structure?root={top}&view=bom")
    expect(page.get_by_test_id("bom-view")).to_be_visible()
    page.get_by_test_id("bom-labels").click()
    expect(page.get_by_test_id("labels-dialog")).to_contain_text(f"The structure below {top}")
    with page.expect_download() as download:
        page.get_by_test_id("labels-print").click()
    assert download.value.suggested_filename.endswith(".pdf")
