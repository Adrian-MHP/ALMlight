"""Rating matrices, scored options and template categories in the browser.

The data is built through the API in a project of its own (template ``systems_engineering``, whose ``hazard`` type has the
live ASIL calculation); the configuration is extended with a small rating type, so nothing here depends on the shipped
Safety & Security templates except the picker test, which looks at whatever the server offers. The test engineer extends
it once the five templates have landed (design section 8.3).
"""

import re
import uuid

import pytest
from playwright.sync_api import Browser, Page, expect

from conftest import ADMIN_PASSWORD, BASE_URL, choose, login, shot

IMPACT = ["negligible", "moderate", "major", "severe"]
FEAS = ["very_low", "low", "medium", "high"]
RISK = [("r1", "1", "gray"), ("r2", "2", "green"), ("r3", "3", "yellow"), ("r4", "4", "orange"), ("r5", "5", "red")]
# an example table (organisation policy, not a standard's table)
TABLE = {
    "negligible": {"very_low": "r1", "low": "r1", "medium": "r1", "high": "r1"},
    "moderate": {"very_low": "r1", "low": "r2", "medium": "r2", "high": "r3"},
    "major": {"very_low": "r1", "low": "r2", "medium": "r3", "high": "r4"},
    "severe": {"very_low": "r1", "low": "r3", "medium": "r4", "high": "r5"},
}


def _enum(key: str, label: str, keys: list[str], **extra) -> dict:
    return {"key": key, "label": label, "type": "enum", "options": [{"key": k, "label": k.replace("_", " ").title()} for k in keys],
            **extra}


def rating_type() -> dict:
    risk_options = [{"key": k, "label": label, "color": color} for k, label, color in RISK]
    return {"key": "rating", "label": "Rating", "prefix": "RAT", "category": "risk", "fields": [
        _enum("impact", "Impact", IMPACT),
        _enum("feasibility", "Feasibility", FEAS),
        {"key": "risk_value", "label": "Risk value", "type": "enum", "options": risk_options,
         "help": "Own example table, not a standard's: calibrate before use.",
         "matrix": {"rows": "impact", "cols": "feasibility", "table": TABLE, "after": "residual_value"}},
        _enum("residual_feasibility", "Residual feasibility", FEAS),
        {"key": "residual_value", "label": "Residual value", "type": "enum", "options": risk_options,
         "matrix": {"rows": "impact", "cols": "residual_feasibility", "table": TABLE}},
    ]}


@pytest.fixture
def safety_project(page: Page):
    """A fresh project from systems_engineering with the rating type added; the admin is signed in the browser."""
    login(page, "admin", ADMIN_PASSWORD)
    key = "SA" + uuid.uuid4().hex[:5].upper()
    api = f"/api/v1/projects/{key}"
    assert page.request.post("/api/v1/projects", data={"key": key, "name": f"Rating demo {key}",
                                                       "template": "systems_engineering"}).ok
    cfg = page.request.get(f"{api}/config").json()["config"]
    cfg["item_types"].append(rating_type())
    resp = page.request.put(f"{api}/config", data={"config": cfg})
    assert resp.ok, resp.text()
    return key


def _make(page: Page, key: str, impact: str | None, feasibility: str | None, residual: str | None = None, title: str = "R") -> dict:
    fields = {k: v for k, v in (("impact", impact), ("feasibility", feasibility), ("residual_feasibility", residual)) if v}
    resp = page.request.post(f"/api/v1/projects/{key}/items", data={"type": "rating", "title": title, "fields": fields})
    assert resp.ok, resp.text()
    return resp.json()


SAFETY_TEMPLATES = ["iso26262_functional_safety", "iso21434_cybersecurity", "iec62443_industrial_security",
                    "iec61508_functional_safety", "automotive_safety_security"]


def pick(page: Page, label: str) -> None:
    """Choose an option of the Mantine Select by its exact label ("Low" must not match "Very low")."""
    page.get_by_role("option", name=label, exact=True).click()


def select_value(page: Page, test_id: str, label: str) -> None:
    """Make a Mantine Select show `label`; a value that is already chosen (a model default) is left alone, because
    clicking the chosen option again clears a clearable Select."""
    field = page.get_by_test_id(test_id)
    if field.input_value() == label:
        return
    field.click()
    pick(page, label)
    expect(field).to_have_value(label)


def new_item_of_type(page: Page, key: str, type_label: str) -> None:
    page.goto(f"/p/{key}/items")
    page.get_by_test_id("new-item").click()
    page.get_by_test_id("item-type").click()
    pick(page, type_label)


def create_project_from_template(page: Page, key: str, template_label: str) -> None:
    page.goto("/projects")
    page.get_by_test_id("new-project").click()
    page.get_by_test_id("project-key").fill(key)
    page.get_by_test_id("project-name").fill(f"Safety E2E {key}")
    page.get_by_test_id("template-select").click()
    pick(page, template_label)
    page.get_by_test_id("project-create").click()
    page.wait_for_url(re.compile(rf"/p/{key}"))


def test_new_project_picker_is_grouped_and_names_the_standards(page: Page):
    login(page, "admin", ADMIN_PASSWORD)
    templates = page.request.get("/api/v1/templates").json()
    by_key = {t["key"]: t for t in templates}
    assert {"systems_engineering"} <= set(by_key)
    assert set(SAFETY_TEMPLATES) <= set(by_key), "all five safety templates are offered by the API"
    assert all(t["category"] in ("general", "safety_security") for t in templates)
    assert all(by_key[k]["category"] == "safety_security" for k in SAFETY_TEMPLATES)
    page.goto("/projects")
    page.get_by_test_id("new-project").click()
    page.get_by_test_id("template-select").click()
    listbox = page.get_by_role("listbox")
    expect(listbox.get_by_text("General", exact=True)).to_be_visible()
    expect(listbox.get_by_text("Safety & Security", exact=True)).to_be_visible()
    expect(page.get_by_role("option", name="Systems Engineering (generic)", exact=True)).to_be_visible()
    for k in SAFETY_TEMPLATES:
        expect(page.get_by_role("option", name=by_key[k]["label"], exact=True)).to_be_attached()
    shot(page, "70-safety-templates")
    # every safety template shows its standards and the "does not make a product compliant" note; a general one has none
    for k in SAFETY_TEMPLATES:
        pick(page, by_key[k]["label"])
        expect(page.get_by_test_id("template-safety-note")).to_contain_text("do not make a product compliant")
        expect(page.get_by_test_id("template-standards")).to_contain_text(by_key[k]["standards"][0])
        page.get_by_test_id("template-select").click()
    pick(page, "Systems Engineering (generic)")
    expect(page.get_by_test_id("template-safety-note")).to_have_count(0)


def test_create_a_project_from_the_26262_template_and_see_a_live_asil(page: Page):
    login(page, "admin", ADMIN_PASSWORD)
    label = {t["key"]: t["label"] for t in page.request.get("/api/v1/templates").json()}["iso26262_functional_safety"]
    key = "FS" + uuid.uuid4().hex[:5].upper()
    create_project_from_template(page, key, label)
    assert page.request.get(f"/api/v1/projects/{key}").json()["template_key"] == "iso26262_functional_safety"
    new_item_of_type(page, key, "Hazard")
    page.get_by_test_id("item-title").fill("Unintended liftgate movement")
    page.get_by_test_id("field-s").fill("3")
    page.get_by_test_id("field-e").fill("4")
    page.get_by_test_id("field-c").fill("2")
    expect(page.get_by_test_id("field-asil_score")).to_have_value("9")
    expect(page.get_by_test_id("field-asil")).to_have_value("ASIL C")
    page.get_by_test_id("field-c").fill("3")
    expect(page.get_by_test_id("field-asil")).to_have_value("ASIL D")
    page.get_by_test_id("item-save").click()
    expect(page.get_by_test_id("item-title-heading")).to_have_text("Unintended liftgate movement")
    expect(page.get_by_test_id("value-asil")).to_have_text("ASIL D")
    shot(page, "76-26262-hazard-asil")
    # negative: a class outside its range is refused by the API, no ASIL is stored
    bad = page.request.post(f"/api/v1/projects/{key}/items", data={"type": "hazard", "title": "Bad", "fields": {"s": 9, "e": 4, "c": 3}})
    assert bad.status == 422, bad.text()


def test_21434_ratings_chain_in_the_item_forms(page: Page):
    login(page, "admin", ADMIN_PASSWORD)
    label = {t["key"]: t["label"] for t in page.request.get("/api/v1/templates").json()}["iso21434_cybersecurity"]
    key = "CS" + uuid.uuid4().hex[:5].upper()
    create_project_from_template(page, key, label)
    # damage scenario: four impact categories -> overall impact (highest) -> impact level
    new_item_of_type(page, key, "Damage Scenario")
    page.get_by_test_id("item-title").fill("Liftgate opens while driving")
    # (the form pre-fills the model's "negligible" default: clicking the chosen option again would clear the field)
    for field in ("safety", "financial", "operational", "privacy"):
        select_value(page, f"field-impact_{field}", "Negligible")
    expect(page.get_by_test_id("field-impact_overall")).to_have_value("0")
    expect(page.get_by_test_id("field-impact_level")).to_have_value("Negligible")
    page.get_by_test_id("field-impact_financial").click()
    pick(page, "Moderate")
    expect(page.get_by_test_id("field-impact_overall")).to_have_value("1")
    expect(page.get_by_test_id("field-impact_level")).to_have_value("Moderate")
    page.get_by_test_id("field-impact_safety").click()
    pick(page, "Severe")
    expect(page.get_by_test_id("field-impact_overall")).to_have_value("3")  # the highest category, not the sum
    expect(page.get_by_test_id("field-impact_level")).to_have_value("Severe")
    page.get_by_test_id("item-save").click()
    expect(page.get_by_test_id("item-title-heading")).to_have_text("Liftgate opens while driving")
    expect(page.get_by_test_id("value-impact_level")).to_have_text("Severe")
    # the server fills the defaults: only one category sent, the other three count as negligible
    api = page.request.post(f"/api/v1/projects/{key}/items", data={"type": "damage_scenario", "title": "API",
                                                                     "fields": {"impact_privacy": "major"}})
    assert api.ok, api.text()
    assert api.json()["fields"]["impact_overall"] == 2 and api.json()["fields"]["impact_level"] == "major"
    # attack path: five factors -> attack potential -> feasibility (a higher potential means a harder attack)
    new_item_of_type(page, key, "Attack Path")
    page.get_by_test_id("item-title").fill("Relay attack on the key")
    for field, option in (("elapsed_time", "Up to one day"), ("expertise", "Layman"), ("knowledge", "Public"),
                          ("window", "Unlimited"), ("equipment", "Standard")):
        select_value(page, f"field-{field}", option)
    expect(page.get_by_test_id("field-attack_potential")).to_have_value("0")
    expect(page.get_by_test_id("field-attack_feasibility_ap")).to_have_value("High")
    for field, option in (("elapsed_time", "More than six months"), ("expertise", "Multiple experts"),
                          ("knowledge", "Strictly confidential"), ("window", "Difficult"),
                          ("equipment", "Multiple bespoke")):
        page.get_by_test_id(f"field-{field}").click()
        pick(page, option)
    expect(page.get_by_test_id("field-attack_potential")).to_have_value("16")
    expect(page.get_by_test_id("field-attack_feasibility_ap")).to_have_value("Very low")
    page.get_by_test_id("field-elapsed_time").click()
    pick(page, "Up to one day")
    expect(page.get_by_test_id("field-attack_potential")).to_have_value("12")  # 16 - 4
    expect(page.get_by_test_id("field-attack_feasibility_ap")).to_have_value("Low")
    page.get_by_test_id("item-save").click()
    expect(page.get_by_test_id("item-title-heading")).to_have_text("Relay attack on the key")
    expect(page.get_by_test_id("value-attack_feasibility_ap")).to_have_text("Low")
    # cybersecurity risk: impact level x attack feasibility -> risk value badge (the template's example table)
    new_item_of_type(page, key, "Cybersecurity Risk")
    page.get_by_test_id("item-title").fill("Risk of a relay attack")
    expect(page.get_by_test_id("field-risk_value")).to_contain_text("Needs: Impact level, Attack feasibility")
    page.get_by_test_id("field-impact_level").click()
    pick(page, "Severe")
    page.get_by_test_id("field-attack_feasibility").click()
    pick(page, "High")
    expect(page.get_by_test_id("calc-risk_value")).to_have_text("5")  # severe x high
    page.get_by_test_id("field-attack_feasibility").click()
    pick(page, "Low")
    expect(page.get_by_test_id("calc-risk_value")).to_have_text("3")  # severe x low, not "very low"
    shot(page, "77-21434-risk-value")
    page.get_by_test_id("item-save").click()
    expect(page.get_by_test_id("item-title-heading")).to_have_text("Risk of a relay attack")
    expect(page.get_by_test_id("value-risk_value")).to_have_text("3")
    # the Rating matrices page of the 21434 project: before / after switch is offered, the risk lands in severe x low
    page.goto(f"/p/{key}/matrices")
    expect(page.get_by_test_id("matrix-help")).to_be_visible()
    expect(page.get_by_test_id("matrix-cell-severe-low")).to_have_attribute("data-count", "1")
    expect(page.get_by_test_id("matrix-view")).to_be_visible()


def test_new_item_form_prefills_model_defaults_so_calculated_fields_show_at_once(page: Page):
    """The server applies the model's field defaults on create; the form shows them from the start, so the live
    calculation needs only the categories that differ from the default."""
    login(page, "admin", ADMIN_PASSWORD)
    label = {t["key"]: t["label"] for t in page.request.get("/api/v1/templates").json()}["iso21434_cybersecurity"]
    key = "CD" + uuid.uuid4().hex[:5].upper()
    create_project_from_template(page, key, label)
    new_item_of_type(page, key, "Damage Scenario")
    page.get_by_test_id("item-title").fill("Defaults are visible")
    # nothing chosen yet: the four categories show "Negligible" and the calculation already has a value
    for field in ("safety", "financial", "operational", "privacy"):
        expect(page.get_by_test_id(f"field-impact_{field}")).to_have_value("Negligible")
    expect(page.get_by_test_id("field-impact_overall")).to_have_value("0")
    expect(page.get_by_test_id("field-impact_level")).to_have_value("Negligible")
    # ONE category chosen: overall impact and impact level follow live
    page.get_by_test_id("field-impact_privacy").click()
    pick(page, "Major")
    expect(page.get_by_test_id("field-impact_overall")).to_have_value("2")
    expect(page.get_by_test_id("field-impact_level")).to_have_value("Major")
    # switching the type resets to the defaults of the new type (no value of the previous type is carried over)
    page.get_by_test_id("item-type").click()
    pick(page, "Attack Path")
    page.get_by_test_id("item-type").click()
    pick(page, "Damage Scenario")
    expect(page.get_by_test_id("field-impact_privacy")).to_have_value("Negligible")
    page.get_by_test_id("field-impact_safety").click()
    pick(page, "Severe")
    shot(page, "78-new-item-defaults")
    page.get_by_test_id("item-save").click()
    expect(page.get_by_test_id("item-title-heading")).to_have_text("Defaults are visible")
    expect(page.get_by_test_id("value-impact_level")).to_have_text("Severe")  # what the form showed is what was stored


def test_hazard_form_shows_the_asil_live_and_saves_it(page: Page, safety_project: str):
    page.goto(f"/p/{safety_project}/items")
    page.get_by_test_id("new-item").click()
    choose(page, "item-type", "Hazard")
    page.get_by_test_id("item-title").fill("Unintended movement")
    page.get_by_test_id("field-s").fill("3")
    page.get_by_test_id("field-e").fill("4")
    expect(page.get_by_test_id("field-asil")).to_have_value("–")  # controllability still missing
    page.get_by_test_id("field-c").fill("3")
    expect(page.get_by_test_id("field-asil")).to_have_value("ASIL D")
    expect(page.get_by_test_id("field-asil_score")).to_have_value("10")
    page.get_by_test_id("item-save").click()
    expect(page.get_by_test_id("item-title-heading")).to_have_text("Unintended movement")
    expect(page.get_by_test_id("value-asil")).to_have_text("ASIL D")
    shot(page, "71-live-asil")


def test_rating_form_computes_the_risk_value_from_a_table(page: Page, safety_project: str):
    page.goto(f"/p/{safety_project}/items")
    page.get_by_test_id("new-item").click()
    choose(page, "item-type", "Rating")
    page.get_by_test_id("item-title").fill("Remote unlock")
    expect(page.get_by_test_id("field-risk_value")).to_contain_text("Needs: Impact, Feasibility")
    choose(page, "field-impact", "Severe")
    expect(page.get_by_test_id("field-risk_value")).to_contain_text("Needs: Feasibility")
    choose(page, "field-feasibility", "High")
    expect(page.get_by_test_id("field-risk_value")).to_contain_text("Calculated from Impact x Feasibility")
    expect(page.get_by_test_id("calc-risk_value")).to_have_text("5")
    page.get_by_test_id("field-feasibility").click()
    page.get_by_role("option", name="Low", exact=True).click()  # not "Very Low"
    expect(page.get_by_test_id("calc-risk_value")).to_have_text("3")  # severe x low
    page.get_by_test_id("item-save").click()
    expect(page.get_by_test_id("item-title-heading")).to_have_text("Remote unlock")
    expect(page.get_by_test_id("value-risk_value")).to_have_text("3")
    shot(page, "72-rating-form")


def test_rating_matrices_page_counts_before_after_and_click_through(page: Page, safety_project: str):
    key = safety_project
    # severe x high: 2 items; major x low: 1; moderate x medium: 1 (with a residual rating that lowers it); one unrated
    for n in range(2):
        _make(page, key, "severe", "high", "low", title=f"Severe {n}")
    major = _make(page, key, "major", "low", title="Major")
    _make(page, key, "moderate", "medium", "very_low", title="Moderate")
    _make(page, key, "major", None, title="Unrated")
    assert major["fields"]["risk_value"] == "r2"
    page.goto(f"/p/{key}/matrices")
    expect(page.get_by_test_id("matrix-risk_value")).to_be_visible()
    expect(page.get_by_test_id("matrix-help")).to_contain_text("calibrate before use")
    expect(page.get_by_test_id("matrix-cell-severe-high")).to_have_attribute("data-count", "2")
    expect(page.get_by_test_id("matrix-cell-severe-high")).to_have_attribute("data-result", "r5")
    expect(page.get_by_test_id("matrix-cell-major-low")).to_have_attribute("data-count", "1")
    expect(page.get_by_test_id("matrix-cell-negligible-high")).to_have_attribute("data-count", "0")
    expect(page.get_by_test_id("matrix-total-r5")).to_have_text("2")
    expect(page.get_by_test_id("matrix-total-r2")).to_have_text("2")  # major x low and moderate x medium both give 2
    expect(page.get_by_test_id("matrix-unrated")).to_have_text("1")
    expect(page.get_by_test_id("matrix-stale")).to_have_count(0)
    shot(page, "73-rating-matrix")
    # after treatment: the residual rating of the same items
    page.get_by_test_id("matrix-view").get_by_text("After treatment").click()
    expect(page.get_by_test_id("matrix-residual_value")).to_be_visible()
    expect(page.get_by_test_id("matrix-cell-severe-low")).to_have_attribute("data-count", "2")
    expect(page.get_by_test_id("matrix-cell-severe-high")).to_have_attribute("data-count", "0")
    page.get_by_test_id("matrix-view").get_by_text("Initial").click()
    # a click on a cell lists exactly the items in it
    page.get_by_test_id("matrix-cell-severe-high").click()
    page.wait_for_url(re.compile(rf"/p/{key}/items\?cond="))
    rows = page.get_by_test_id("items-table").locator("tbody tr[data-testid^='row-']")
    expect(rows).to_have_count(2)
    expect(page.get_by_test_id("items-table")).to_contain_text("Severe 0")
    expect(page.get_by_test_id("items-table")).not_to_contain_text("Major")
    # the navigation offers the page because the model has a matrix field
    expect(page.get_by_test_id("nav-matrices")).to_be_visible()


def test_a_project_without_a_matrix_does_not_offer_the_page(page: Page):
    login(page, "alex", "demo1234")
    page.goto("/p/DEMO")
    expect(page.get_by_test_id("nav-risks")).to_be_visible()
    expect(page.get_by_test_id("nav-matrices")).to_have_count(0)
    page.goto("/p/DEMO/matrices")  # still served: the not-enabled notice
    expect(page.get_by_test_id("matrices-empty")).to_be_visible()


def test_settings_shows_the_rating_tables_read_only(page: Page, safety_project: str):
    page.goto(f"/p/{safety_project}/settings?tab=model")
    panel = page.get_by_test_id("rating-tables")
    expect(panel).to_be_visible()
    card = page.get_by_test_id("rating-table-rating-risk_value")
    expect(card).to_contain_text("Rating: Risk value")
    expect(card.get_by_test_id("matrix-cell-severe-high")).to_have_attribute("data-result", "r5")
    expect(card.get_by_test_id("matrix-cell-major-low")).to_have_attribute("data-result", "r2")
    shot(page, "74-rating-tables")


def test_the_german_interface_has_the_new_texts(browser: Browser, safety_project: str):
    ctx = browser.new_context(base_url=BASE_URL, viewport={"width": 1440, "height": 900}, locale="de-DE")
    de = ctx.new_page()
    login(de, "admin", ADMIN_PASSWORD)
    _make(de, safety_project, "severe", "high")
    de.goto("/projects")
    de.get_by_test_id("new-project").click()
    de.get_by_test_id("template-select").click()
    listbox = de.get_by_role("listbox")
    expect(listbox.get_by_text("Allgemein", exact=True)).to_be_visible()
    expect(listbox.get_by_text("Safety & Security", exact=True)).to_be_visible()
    # the API request context does not inherit the browser locale: ask in German explicitly (the SPA does the same)
    german = {t["key"]: t["label"] for t in de.request.get("/api/v1/templates", headers={"Accept-Language": "de-DE"}).json()}
    assert german["iso26262_functional_safety"] == "Funktionale Sicherheit (ISO 26262, mit SOTIF)"
    for k in SAFETY_TEMPLATES:
        expect(de.get_by_role("option", name=german[k], exact=True)).to_be_attached()
    de.get_by_role("option", name=german["iso26262_functional_safety"], exact=True).click()
    expect(de.get_by_test_id("template-safety-note")).to_contain_text("machen ein Produkt nicht konform")
    expect(de.get_by_test_id("template-standards")).to_contain_text("Normen")
    shot(de, "78-safety-templates-de")
    de.goto(f"/p/{safety_project}/matrices")
    expect(de.get_by_role("heading", name="Bewertungsmatrizen")).to_be_visible()
    expect(de.get_by_test_id("matrix-summary")).to_contain_text("Objekte je Bewertung")
    expect(de.get_by_test_id("matrix-view").get_by_text("Nach Behandlung")).to_be_visible()
    de.goto(f"/p/{safety_project}/settings?tab=model")
    expect(de.get_by_text("Bewertungstabellen")).to_be_visible()
    shot(de, "75-rating-matrices-de")
    ctx.close()


def test_hlg_demo_project_heat_map_and_the_gap_query(page: Page):
    """The seeded fictional liftgate project (demo data is on in the e2e stack): five rated risks, one without a goal."""
    login(page, "admin", ADMIN_PASSWORD)
    assert page.request.get("/api/v1/projects/HLG").json()["template_key"] == "automotive_safety_security"
    page.goto("/p/HLG/matrices")
    expect(page.get_by_test_id("matrix-select")).to_be_visible()
    expect(page.get_by_test_id("matrix-help")).to_be_visible()
    # the risk value matrix: five rated cybersecurity risks, every risk value in the story is used
    grid = page.get_by_test_id("matrix-risk_value")
    expect(grid).to_be_visible()
    expect(page.get_by_test_id("matrix-unrated")).to_have_text("0")
    total = 0
    for r in ("r1", "r2", "r3", "r4", "r5"):
        total += int(page.get_by_test_id(f"matrix-total-{r}").inner_text())
    assert total == 5, f"risk value matrix has {total} rated items, expected 5"
    shot(page, "72-hlg-heatmap")
    # after treatment: the residual ratings of the same risks
    page.get_by_test_id("matrix-view").get_by_text("After treatment").click()
    expect(page.get_by_test_id("matrix-residual_risk_value")).to_be_visible()
    # the gap query: a risk to be reduced that no cybersecurity goal addresses -> exactly one item
    query = "type:cs_risk treatment:reduce NOT link.addresses.in:*"
    api_total = page.request.get("/api/v1/projects/HLG/items", params={"ql": query, "limit": 1}).json()["total"]
    assert api_total == 1
    page.goto("/p/HLG/items")
    page.get_by_test_id("qtext-toggle").click()
    # the text box is filled from the server (query/format) when it opens; typing before that answer arrives is overwritten
    page.wait_for_load_state("networkidle")
    page.get_by_test_id("qtext").fill(query)
    expect(page.get_by_test_id("qtext")).to_have_value(query)
    page.get_by_test_id("qtext-apply").click()
    expect(page.get_by_text("1 item(s)")).to_be_visible()
    rows = page.get_by_test_id("items-table").locator("tbody tr[data-testid^='row-']")
    expect(rows).to_have_count(1)
    expect(page.get_by_test_id("items-table")).to_contain_text("Risk of an owner data read-out")
    shot(page, "79-hlg-gap-query")
