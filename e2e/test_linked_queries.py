"""Queries over linked items and report sums in the browser: a nested link condition typed into the item list's query
text, the saved views of the demo, and a KPI widget that adds up a number field and reports the items without a value.
Written, not run by the author: the browser gate runs it against a fresh demo database."""

import uuid

from playwright.sync_api import Page, expect

from conftest import login, shot

DEMO_PW = "demo1234"
API = "/api/v1/projects/DEMO"


def make(page: Page, type_: str, title: str, fields: dict | None = None) -> str:
    resp = page.request.post(f"{API}/items", data={"type": type_, "title": title, "fields": fields or {}})
    assert resp.ok, resp.text()
    return resp.json()["key"]


def verifies(page: Page, test_case: str, requirement: str) -> None:
    resp = page.request.post(f"{API}/links", data={"type": "verifies", "source": test_case, "target": requirement})
    assert resp.ok, resp.text()


def world(page: Page) -> tuple[str, dict[str, str]]:
    """Three requirements verified by one test case (named by a tag), a fourth requirement without any test."""
    tag = f"LQ{uuid.uuid4().hex[:6]}"
    reqs = {
        "a": make(page, "system_requirement", f"{tag} range", {"estimate": 3}),
        "b": make(page, "system_requirement", f"{tag} accuracy", {"estimate": 2.5}),
        "c": make(page, "system_requirement", f"{tag} drift"),  # no estimate: reported as missing, not added as zero
        "d": make(page, "system_requirement", f"{tag} untested", {"estimate": 100}),
    }
    test_case = make(page, "test_case", f"{tag} bench test", {"method": "inspection"})
    for k in ("a", "b", "c"):
        verifies(page, test_case, reqs[k])
    return tag, reqs


def test_a_nested_link_condition_typed_into_the_item_list(page: Page):
    login(page, "alex", DEMO_PW)
    tag, reqs = world(page)
    page.goto("/p/DEMO/items")
    expect(page.get_by_test_id("items-table")).to_be_visible()
    page.get_by_test_id("qtext-toggle").click()
    page.get_by_test_id("qtext").fill(f"type:system_requirement link.verifies.in:{{field.method:inspection title:{tag}}}")
    page.get_by_test_id("qtext-apply").click()
    rows = page.get_by_test_id("items-table").locator("tbody tr")
    expect(rows).to_have_count(3)
    keys = set(page.get_by_test_id("items-table").locator("tbody tr td:nth-child(2)").all_inner_texts())
    assert keys == {reqs["a"], reqs["b"], reqs["c"]}
    # the structured view keeps the nested condition as one chip, and the text round-trips
    expect(page.get_by_test_id("query-bar").locator(".qchip")).to_have_count(2)  # the type and the link condition
    shot(page, "linked-query")
    # NOT includes the requirement without any link
    page.get_by_test_id("qtext").fill(f"type:system_requirement title:{tag} NOT link.verifies.in:{{field.method:inspection}}")
    page.get_by_test_id("qtext-apply").click()
    expect(rows).to_have_count(1)
    assert page.get_by_test_id("items-table").locator("tbody tr td:nth-child(2)").first.inner_text() == reqs["d"]
    # a query too deeply nested is refused with a message
    page.get_by_test_id("qtext").fill("link.satisfies.out:{link.verifies.in:{link.verifies.out:{state:draft}}}")
    page.get_by_test_id("qtext-apply").click()
    expect(page.get_by_test_id("qtext-error")).to_contain_text("at most 2 levels")


def test_the_demo_has_saved_views_over_linked_items(page: Page):
    login(page, "rita", DEMO_PW)
    page.goto("/p/DEMO/items")
    page.get_by_test_id("views-menu").click()
    expect(page.get_by_test_id("view-Verified by an automated test")).to_be_visible()
    page.get_by_test_id("view-Verified by an automated test").click()
    total = page.request.get(f"{API}/items?limit=1&ql=type:system_requirement%20link.verifies.in:%7Bfield.method:automated%7D")
    assert total.ok, total.text()
    assert total.json()["total"] >= 2  # the range test and the HART test of the demo
    expect(page.get_by_test_id("items-table").locator("tbody tr")).to_have_count(total.json()["total"])


def test_a_kpi_widget_sums_a_number_field_and_reports_the_missing_values(page: Page):
    login(page, "alex", DEMO_PW)
    tag, _ = world(page)
    widget = {"id": "sum", "type": "kpi", "title": "Estimate of the tested requirements", "width": 6, "metric": "sum",
              "value_field": "estimate", "filter": {"ql": f"type:system_requirement link.verifies.in:{{title:{tag}}}"}}
    resp = page.request.post(f"{API}/reports", data={"title": f"Sums {tag}", "widgets": [widget]})
    assert resp.ok, resp.text()
    page.goto(f"/p/DEMO/reports/{resp.json()['id']}")
    card = page.get_by_test_id("widget-sum")
    expect(card.get_by_test_id("kpi-value")).to_have_text("5.5")
    expect(card.get_by_test_id("kpi-basis")).to_contain_text("2 of 3 items have a value")
    expect(card.get_by_test_id("kpi-missing")).to_contain_text("1 items without a value")
    shot(page, "report-sum")
    # a sum over a field that is not a number is refused when the widget is saved
    bad = page.request.post(f"{API}/reports", data={"title": f"Bad {tag}", "widgets": [{**widget, "value_field": "priority"}]})
    assert bad.status == 422
