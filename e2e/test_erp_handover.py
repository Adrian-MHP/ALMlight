"""ERP handover in the browser: open the panel on the Connectors page, choose a structure, preview what would be handed
over, download the zip, and take ERP numbers back. The data is built through the API (nothing is released here, so the
refusal of unreleased items is part of the path)."""

import io
import json
import uuid
import zipfile

from playwright.sync_api import Page, expect

from conftest import login, shot

DEMO_PW = "demo1234"
API = "/api/v1/projects/DEMO"


def make_product(page: Page, tag: str) -> tuple[str, str, str]:
    def item(title: str, **fields) -> str:
        resp = page.request.post(f"{API}/items", data={"type": "system_element", "title": title, "fields": fields})
        assert resp.ok, resp.text()
        return resp.json()["key"]

    root = item(f"E2E handover machine {tag}", level="product")
    pump = item(f"E2E handover pump {tag}", level="component", part_number=f"PN-{tag}")
    seal = item(f"E2E handover seal {tag}", level="component")
    for child, qty in ((pump, 1), (seal, 4)):
        resp = page.request.post(f"{API}/links", data={"type": "contains", "source": root, "target": child,
                                                       "attributes": {"quantity": qty}})
        assert resp.ok, resp.text()
    return root, pump, seal


def open_panel(page: Page, root: str, tag: str) -> None:
    page.goto("/p/DEMO/connectors")
    page.get_by_test_id("erp-open").click()
    expect(page.get_by_test_id("erp-modal")).to_be_visible()
    page.get_by_test_id("erp-root").click()
    page.get_by_test_id("erp-root").fill(tag)
    page.get_by_role("option", name=root, exact=False).first.click()


def test_preview_refuses_unreleased_then_downloads_the_zip(page: Page):
    login(page, "alex", DEMO_PW)
    tag = uuid.uuid4().hex[:6]
    root, pump, seal = make_product(page, tag)
    open_panel(page, root, tag)

    # released items only is the default: the preview names what is not released
    page.get_by_test_id("erp-preview").click()
    expect(page.get_by_test_id("erp-error")).to_contain_text("not released")
    expect(page.get_by_test_id("erp-error")).to_contain_text(pump)
    shot(page, "erp-handover-refused")

    # asked for otherwise, the preview shows the counts and the first rows, and the items are flagged
    page.get_by_test_id("erp-released").uncheck()
    page.get_by_test_id("erp-preview").click()
    expect(page.get_by_test_id("erp-counts")).to_contain_text("3 materials, 2 BOM lines")
    expect(page.get_by_test_id("erp-unreleased")).to_contain_text(root)
    expect(page.get_by_test_id("erp-preview-box")).to_contain_text("Part number")
    shot(page, "erp-handover-preview")

    # the SAP-like headings and a decimal comma change the files, not the structure
    page.get_by_test_id("erp-preset").click()
    page.get_by_role("option", name="SAP-like headings").click()
    page.get_by_test_id("erp-preview").click()
    expect(page.get_by_test_id("erp-preview-box")).to_contain_text("Material Description")

    with page.expect_download() as dl:
        page.get_by_test_id("erp-download").click()
    path = dl.value.path()
    assert dl.value.suggested_filename.endswith(".zip")
    with zipfile.ZipFile(path) as zf:
        assert {"materials.csv", "bom.csv", "manifest.json"} <= set(zf.namelist())
        manifest = json.loads(zf.read("manifest.json"))
        assert manifest["counts"]["materials"] == 3 and manifest["preset"] == "sap_like"
        assert manifest["root"]["key"] == root and len(manifest["unreleased"]) == 3
        assert io.StringIO(zf.read("bom.csv").decode()).readline().startswith("Header Material")


def test_numbers_come_back_with_a_preview_and_a_refusal(page: Page):
    login(page, "alex", DEMO_PW)
    tag = uuid.uuid4().hex[:6]
    root, pump, seal = make_product(page, tag)
    page.goto("/p/DEMO/connectors")
    page.get_by_test_id("erp-numbers-open").click()
    number = f"9{uuid.uuid4().int % 10**8:08d}"

    bad = f"key,erp_number\n{pump},{number}\nNOPE-1,{number}1\n"
    page.locator("input[type=file]").last.set_input_files(
        files=[{"name": "numbers.csv", "mimeType": "text/csv", "buffer": bad.encode()}])
    page.get_by_test_id("erp-numbers-preview-run").click()
    expect(page.get_by_test_id("erp-numbers-error")).to_contain_text("NOPE-1")
    expect(page.get_by_test_id("erp-numbers-apply")).to_be_disabled()

    good = f"key,erp_number\n{pump},{number}\n"
    page.locator("input[type=file]").last.set_input_files(
        files=[{"name": "numbers.csv", "mimeType": "text/csv", "buffer": good.encode()}])
    page.get_by_test_id("erp-numbers-preview-run").click()
    expect(page.get_by_test_id("erp-numbers-preview")).to_contain_text("1 to assign")
    shot(page, "erp-numbers-preview")
    page.get_by_test_id("erp-numbers-apply").click()
    expect(page.get_by_test_id("erp-numbers-modal")).to_have_count(0)
    shown = page.request.get(f"{API}/items/{pump}/external-refs").json()
    assert [(r["system"], r["kind"], r["external_id"]) for r in shown] == [("erp", "material", number)]
