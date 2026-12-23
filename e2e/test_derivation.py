"""Derivation rules in the browser: on a structure root of the DEMO project the Derive dialog previews what the
template's rules propose, the person applies it, and the derived items exist with their provenance. The structure is
built through the API (unique names, so repeated runs do not collide)."""

import uuid

from playwright.sync_api import Page, expect

from conftest import login, shot

DEMO_PW = "demo1234"
API = "/api/v1/projects/DEMO"


def create(page: Page, **body) -> dict:
    resp = page.request.post(f"{API}/items", data=body)
    assert resp.ok, resp.text()
    return resp.json()


def test_derive_from_a_structure_root_previews_applies_and_shows_provenance(page: Page):
    login(page, "alex", DEMO_PW)
    tag = uuid.uuid4().hex[:6].upper()
    product = create(page, type="system_element", title=f"E2E derive product {tag}", fields={"level": "product"})["key"]
    numbers = [f"E2E-{tag}-1", f"E2E-{tag}-2"]
    for n in numbers:
        create(page, type="system_element", title=f"E2E bracket {n}", parent=product,
               fields={"level": "component", "discipline": "mechanical", "part_number": n})

    page.goto(f"/p/DEMO/structure?root={product}")
    page.get_by_test_id("structure-derive").click()
    dialog = page.get_by_test_id("derive-dialog")
    expect(dialog).to_be_visible()
    # the preview runs on its own; the two components give two new requirements (and a function: new or reused)
    expect(page.get_by_test_id("derive-preview")).to_be_visible()
    group = page.get_by_test_id("derive-group-create")
    expect(group).to_contain_text(f"E2E bracket {numbers[0]} ({numbers[0]}) shall withstand")
    expect(group).to_contain_text(f"E2E bracket {numbers[1]} ({numbers[1]}) shall withstand")
    expect(page.get_by_test_id("derive-count-links")).to_contain_text("4")
    shot(page, "derive-preview")

    # leave one proposal out: its requirement and its link are not created
    second = page.get_by_test_id("derive-group-create").locator("tr", has_text=numbers[1])
    second.get_by_role("checkbox").uncheck()
    page.get_by_test_id("derive-apply").click()
    expect(page.get_by_test_id("derive-result")).to_contain_text("2")  # at least the first requirement and its links
    shot(page, "derive-applied")

    titles = [i["title"] for i in page.request.get(f"{API}/items?type=element_requirement&limit=200&q={tag}").json()["items"]]
    assert any(numbers[0] in t for t in titles) and not any(numbers[1] in t for t in titles), titles

    # provenance on the derived item's Development tab
    req = next(i for i in page.request.get(f"{API}/items?type=element_requirement&limit=200&q={numbers[0]}").json()["items"])
    page.goto(f"/p/DEMO/items/{req['key']}?tab=development")
    expect(page.get_by_test_id("derived-from")).to_contain_text("mechanical_component")

    # a second run on the same root proposes the left-out requirement and leaves the derived one unchanged
    page.goto(f"/p/DEMO/structure?root={product}")
    page.get_by_test_id("structure-derive").click()
    expect(page.get_by_test_id("derive-group-create")).to_contain_text(numbers[1])
    expect(page.get_by_test_id("derive-group-create")).not_to_contain_text(numbers[0])


def test_a_language_model_proposes_what_the_template_fixes_and_the_person_applies_it(page: Page):
    """The template's derivation_model block: the model (the stub) only writes the text slots; the dialog shows who
    suggested what, and nothing is written before Apply."""
    login(page, "alex", DEMO_PW)
    tag = uuid.uuid4().hex[:6].upper()
    product = create(page, type="system_element", title=f"E2E model product {tag}", fields={"level": "product"})["key"]
    module = create(page, type="system_element", title=f"E2E controller software {tag}", parent=product,
                    fields={"level": "module", "discipline": "software"})["key"]  # no rule covers software

    page.goto(f"/p/DEMO/structure?root={product}")
    page.get_by_test_id("structure-derive").click()
    expect(page.get_by_test_id("derive-dialog")).to_be_visible()
    page.get_by_test_id("derive-source").get_by_text("Language model").click()
    expect(page.get_by_test_id("derive-model")).to_contain_text("sends the key, type, title")
    page.get_by_test_id("derive-model-pick").click()
    page.get_by_role("option", name="qwen3:8b (local)").click()
    page.get_by_test_id("derive-ask-model").click()
    group = page.get_by_test_id("derive-group-create")
    expect(group).to_contain_text(f"Stub function for E2E controller software {tag}")
    expect(group).to_contain_text(f"Stub requirement for E2E controller software {tag}")
    expect(group).to_contain_text("suggested by qwen3:8b")
    shot(page, "derive-model-preview")
    assert not page.request.get(f"{API}/items?type=function&limit=200&q={tag}").json()["items"]  # the preview wrote nothing

    page.get_by_test_id("derive-apply").click()
    expect(page.get_by_test_id("derive-result")).to_be_visible()
    reqs = page.request.get(f"{API}/items?type=element_requirement&limit=200&q={tag}").json()["items"]
    # the product is not covered by a rule either (the model block has no level filter): both elements get a proposal
    assert sorted(r["title"] for r in reqs) == [f"Stub requirement for E2E controller software {tag}",
                                                f"Stub requirement for E2E model product {tag}"]

    mine = next(r for r in reqs if "controller software" in r["title"])
    page.goto(f"/p/DEMO/items/{mine['key']}?tab=development")
    expect(page.get_by_test_id("derived-model")).to_contain_text("qwen3:8b")
    assert module in str(page.request.get(f"{API}/items/{mine['key']}/external-refs").json())
