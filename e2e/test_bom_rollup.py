"""BOM roll-up in the browser: the model's columns (mass and unit cost in the demo), the sum in the footer, the measured
mass of an assembly next to the sum of its parts, and the flag on a part without a value. Written, not run by the
author: the browser gate runs it against a fresh demo database."""

import uuid

from playwright.sync_api import Page, expect

from conftest import login, shot

DEMO_PW = "demo1234"
API = "/api/v1/projects/DEMO"


def make(page: Page, title: str, mass: float | None = None, level: str = "component") -> str:
    fields = {"level": level, **({"mass_g": mass} if mass is not None else {})}
    resp = page.request.post(f"{API}/items", data={"type": "system_element", "title": title, "fields": fields})
    assert resp.ok, resp.text()
    return resp.json()["key"]


def line(page: Page, source: str, target: str, quantity: float) -> None:
    resp = page.request.post(f"{API}/links", data={"type": "contains", "source": source, "target": target,
                                                   "attributes": {"quantity": quantity}})
    assert resp.ok, resp.text()


def test_the_demo_bom_shows_the_mass_column_and_the_totals_footer(page: Page):
    login(page, "alex", DEMO_PW)
    found = page.request.get(f"{API}/items?q=Smart%20pressure%20transmitter&type=system_element").json()["items"]
    product = found[0]["key"]
    page.goto(f"/p/DEMO/structure?root={product}&view=bom")
    expect(page.get_by_test_id("bom-view")).to_be_visible()
    expect(page.get_by_test_id("bom-col-mass_g")).to_contain_text("Mass [g]")
    expect(page.get_by_test_id("bom-col-unit_cost")).to_be_visible()
    footer = page.get_by_test_id("bom-totals")
    expect(footer).to_be_visible()
    expect(page.get_by_test_id("bom-sum-mass_g")).to_contain_text(" g")
    # the measuring cell has no mass declared: the total says so instead of counting it as zero
    expect(page.get_by_test_id("bom-incomplete-mass_g")).to_contain_text("1 lines without a value")
    # an assembly with a measured mass shows it next to the sum of its parts
    proc = page.request.get(f"{API}/items?q=Signal%20processing&type=system_element").json()["items"][0]["key"]
    expect(page.get_by_test_id(f"bom-{proc}-mass_g-delta")).to_contain_text("measured 41.5")
    expect(page.get_by_test_id(f"bom-{proc}-mass_g-delta")).to_contain_text("+13.2")
    shot(page, "bom-rollup")


def test_a_structure_sums_mass_with_quantities_and_flags_what_is_missing(page: Page):
    login(page, "alex", DEMO_PW)
    tag = uuid.uuid4().hex[:6]
    top = make(page, f"E2E roll-up product {tag}", level="product")
    part = make(page, f"E2E part {tag}", 2.5)
    bare = make(page, f"E2E bare part {tag}")
    line(page, top, part, 3)
    page.goto(f"/p/DEMO/structure?root={top}&view=bom")
    expect(page.get_by_test_id("bom-sum-mass_g")).to_have_text("7.5 g")
    expect(page.get_by_test_id("bom-incomplete-mass_g")).to_have_count(0)
    line(page, top, bare, 1)
    page.reload()
    expect(page.get_by_test_id("bom-sum-mass_g")).to_have_text("7.5 g")  # the part without a mass is not zero, it is missing
    expect(page.get_by_test_id("bom-incomplete-mass_g")).to_contain_text("1 lines without a value")
    expect(page.get_by_test_id(f"bom-{bare}-mass_g-incomplete")).to_be_visible()
