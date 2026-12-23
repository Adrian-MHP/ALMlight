"""Structure views in the browser: the view switch of the structure page, the accountability check between the
engineering and the manufacturing structure of the demo product (with its deliberate finding), and "Derive structure"
(preview, apply). Written, not run by the author: the browser gate runs it against a fresh demo database."""

import re
import uuid

from playwright.sync_api import Page, expect

from conftest import choose, login, shot

DEMO_PW = "demo1234"
API = "/api/v1/projects/DEMO"


def keys(page: Page) -> tuple[str, str]:
    """The demo product and the root of its manufacturing structure."""
    product = page.request.get(f"{API}/items?q=Smart%20pressure%20transmitter&type=system_element").json()["items"][0]
    roots = page.request.get(f"{API}/items?type=manufacturing_assembly&limit=50").json()["items"]
    mfg = next(i for i in roots if i["fields"].get("level") == "product")
    return product["key"], mfg["key"]


def test_the_structure_page_switches_between_the_views(page: Page):
    login(page, "alex", DEMO_PW)
    product, mfg = keys(page)
    page.goto(f"/p/DEMO/structure?root={product}&view=bom")
    expect(page.get_by_test_id("structure-sview")).to_be_visible()
    expect(page.get_by_test_id("bom-view")).to_be_visible()
    expect(page.get_by_test_id("bom-table")).to_contain_text("Measuring cell")
    page.get_by_test_id("structure-sview").get_by_text("Manufacturing").click()
    page.get_by_test_id("structure-root").click()
    page.get_by_role("option", name=mfg, exact=False).first.click()
    # the stations are lines of the manufacturing structure; the engineering assemblies are not
    expect(page.get_by_test_id("bom-table")).to_contain_text("Station 10")
    expect(page.get_by_test_id("bom-table")).not_to_contain_text("Signal processing")
    shot(page, "structure-manufacturing-view")


def test_the_accountability_check_shows_the_deliberate_finding(page: Page):
    login(page, "alex", DEMO_PW)
    product, mfg = keys(page)
    page.goto(f"/p/DEMO/structure?root={product}&view=bom")
    page.get_by_test_id("structure-compare").click()
    expect(page.get_by_test_id("compare-left")).to_have_value(product)
    page.get_by_test_id("compare-right").fill(mfg)
    page.get_by_test_id("compare-run").click()
    expect(page.get_by_test_id("compare-result")).to_be_visible()
    # the O-ring is consumed three at a time in the manufacturing structure and two at a time in the design
    expect(page.get_by_test_id("compare-summary-quantity_differs")).to_contain_text("1")
    row = page.locator('[data-category="quantity_differs"]')
    expect(row).to_have_count(1)
    expect(row).to_contain_text("O-ring 12x2 FKM")
    expect(row).to_contain_text("+1")
    expect(page.get_by_test_id("compare-summary-only_left")).to_contain_text("0")
    shot(page, "structure-compare")
    # a filter on the chips: only the matched rows
    page.get_by_test_id("compare-summary-matched").click()
    expect(page.locator('[data-category="quantity_differs"]')).to_have_count(0)
    # the match rule and the exclude query are inputs of the check
    page.get_by_test_id("compare-exclude").fill("part_number:OR-1220")
    page.get_by_test_id("compare-run").click()
    expect(page.get_by_test_id("compare-summary-excluded")).to_contain_text("1")
    expect(page.get_by_test_id("compare-summary-quantity_differs")).to_contain_text("0")


def test_the_compare_page_is_in_the_navigation(page: Page):
    login(page, "alex", DEMO_PW)
    page.goto("/p/DEMO/structure-compare")
    expect(page.get_by_test_id("compare-run")).to_be_disabled()  # no roots yet
    expect(page.get_by_test_id("compare-left")).to_be_visible()


def test_derive_structure_previews_before_it_writes(page: Page):
    login(page, "alex", DEMO_PW)
    product, _ = keys(page)
    tag = uuid.uuid4().hex[:6]
    before = page.request.get(f"{API}/items?type=manufacturing_assembly&limit=200").json()["total"]
    page.goto(f"/p/DEMO/structure?root={product}&view=bom")
    page.get_by_test_id("structure-derive-structure").click()
    dialog = page.get_by_test_id("derive-structure")  # the Modal root has no box of its own: look at the dialog inside
    expect(dialog.get_by_role("dialog")).to_be_visible()
    choose(page, "derive-structure-type", "Manufacturing assembly")  # the dialog offers every type the lines start at
    expect(page.get_by_test_id("derive-structure-preview-btn")).to_be_disabled()  # a title is needed
    page.get_by_test_id("derive-structure-title").fill(f"Trial structure {tag}")
    page.get_by_test_id("derive-structure-preview-btn").click()
    preview = page.get_by_test_id("derive-structure-preview")
    expect(preview).to_be_visible()
    expect(preview).to_contain_text("9 lines")  # the nine parts of the demo structure, flat
    expect(preview).to_contain_text("O-ring 12x2 FKM")
    shot(page, "derive-structure-preview")
    # the preview wrote nothing
    assert page.request.get(f"{API}/items?type=manufacturing_assembly&limit=200").json()["total"] == before
    page.get_by_test_id("derive-structure-apply").click()
    expect(page).to_have_url(re.compile(r"sview=manufacturing"))
    expect(page.get_by_test_id("bom-table")).to_contain_text("O-ring 12x2 FKM")
    assert page.request.get(f"{API}/items?type=manufacturing_assembly&limit=200").json()["total"] == before + 1
