"""Function orientation in the browser: evidence reuse per configuration, functional chains and the shelf of function
building blocks, on the fictional NIM demo project (the browser asks for German, so the German interface is what is
tested), and the not-enabled notice in the generic DEMO project.

The expected numbers are the hand-calculated ones of backend/tests/test_climate_seed.py (EXPECTED and EXPECTED_SHELF);
the test stack's database is fresh, so the demo data is exactly as seeded.
"""

import re
import uuid

import pytest
from playwright.sync_api import Page, expect

from playwright.sync_api import Browser

from conftest import ADMIN_PASSWORD, BASE_URL, choose, login, shot

PW = "demo1234"


@pytest.fixture(scope="session")
def browser_context_args(browser_context_args):
    """The demo users have no language of their own, so the browser's decides: this module tests the German pages."""
    return {**browser_context_args, "locale": "de-DE"}

# (applicable, available, in progress, recheck, missing, physical tests reused, physical tests open) per configuration,
# the table of test_climate_seed.EXPECTED — keyed by the configuration's key; the title proves the key is the right one
CONFIGURATIONS = {
    "VAR-1": ("Brightwell Homes (fictional) - EU, Pro without outdoor housing", (8, 8, 0, 0, 0, 14, 0)),
    "VAR-2": ("Cobalt Estates (fictional) - North America, Pro with outdoor housing", (11, 8, 3, 0, 0, 14, 5)),
    "VAR-3": ("Dunmore Retail (fictional) - UK, Pro with outdoor housing and 7-inch display", (11, 7, 1, 0, 3, 12, 7)),
    "VAR-4": ("Elmstead Hotels (fictional) - Japan, Essential pre-certified", (8, 8, 0, 0, 0, 12, 0)),
    "VAR-5": ("Brightwell Homes (fictional) - EU, Comfort", (8, 2, 3, 1, 2, 1, 11)),
    "VAR-6": ("Fenwick Facilities (fictional) - UK, Standard", (8, 8, 0, 0, 0, 14, 0)),
    "VAR-7": ("Garnet Properties (fictional) - Japan, Smart (offer)", (8, 0, 0, 0, 8, 0, 14)),
}
DUNMORE = "VAR-3"
DUNMORE_FEATURES = ["PLATFORM", "PRO", "MARKET", "UK", "OPTIONS", "OUTDOOR", "HUMIDITY", "METER", "DISPLAY", "DISP_XL"]

# the shelf: status of every offered cell, test_climate_seed.EXPECTED_SHELF (function title -> platform -> status)
EXPECTED_SHELF = {
    "Operate safely and compliantly": {"LITE": "none", "ESSENTIAL": "available", "STANDARD": "available",
                                       "COMFORT": "missing", "SMART": "missing", "PRO": "partial"},
    "Regulate the room temperature": {"LITE": "none", "ESSENTIAL": "available", "STANDARD": "available",
                                      "COMFORT": "missing", "SMART": "missing", "PRO": "available"},
    "Operate outdoors": {"PRO": "missing"},
    "Keep running during a power cut": {"COMFORT": "none", "SMART": "missing", "PRO": "available"},
    "Control the humidity": {"STANDARD": "available", "COMFORT": "missing", "SMART": "missing", "PRO": "available"},
    "Show the status on a display": {"ESSENTIAL": "none", "STANDARD": "available", "COMFORT": "none",
                                     "SMART": "missing", "PRO": "partial"},
    "Install the unit on site": {"LITE": "none", "ESSENTIAL": "available", "STANDARD": "available",
                                "COMFORT": "missing", "SMART": "missing", "PRO": "available"},
    "Report the energy use": {"ESSENTIAL": "available", "STANDARD": "available", "COMFORT": "missing",
                              "SMART": "missing", "PRO": "available"},
}
PLATFORMS = ["LITE", "ESSENTIAL", "STANDARD", "COMFORT", "SMART", "PRO"]


def reuse_pct(available: int, applicable: int) -> str:
    return f"{int(100 * available / applicable + 0.5)} %"  # rounded half up, as the engine does


def shot_top(page: Page, name: str) -> None:
    """A full-page screenshot from the top, the mouse out of the way (no hover state in the picture)."""
    page.mouse.move(2, 2)
    page.evaluate("window.scrollTo(0, 0)")
    page.wait_for_timeout(400)
    shot(page, name)


def open_evidence(page: Page, variant: str) -> None:
    page.goto(f"/p/NIM/evidence?variant={variant}")
    expect(page.get_by_test_id("ev-table")).to_be_visible()


def tile(page: Page, tile_id: str):
    return page.get_by_test_id(f"kpi-{tile_id}-value")


def expect_tiles(page: Page, expected: tuple[int, ...]) -> None:
    applicable, available, in_progress, recheck, missing, reused, opened = expected
    expect(tile(page, "requirements")).to_have_text(str(applicable))
    expect(tile(page, "available")).to_have_text(str(available))
    expect(tile(page, "in_progress")).to_have_text(str(in_progress))
    expect(tile(page, "recheck")).to_have_text(str(recheck))
    expect(tile(page, "missing")).to_have_text(str(missing))
    expect(tile(page, "reuse")).to_have_text(reuse_pct(available, applicable))
    expect(tile(page, "tests-reused")).to_have_text(str(reused))
    expect(tile(page, "tests-open")).to_have_text(str(opened))
    expect(page.locator('[data-testid^="ev-row-"]')).to_have_count(applicable)


def row_keys(page: Page, status: str | None = None) -> set[str]:
    selector = '[data-testid^="ev-row-"]' + (f'[data-status="{status}"]' if status else "")
    return {t.removeprefix("ev-row-") for t in (e.get_attribute("data-testid") for e in page.locator(selector).all())}


def tick_features(page: Page, codes: list[str]) -> None:
    for code in codes:
        page.get_by_test_id(f"feature-{code}").click()
        expect(page.get_by_test_id(f"feature-{code}")).to_be_checked()


# --- navigation ---------------------------------------------------------------------------------------------------


def test_navigation_group_with_the_three_entries(page: Page):
    login(page, "ines", PW)
    page.goto("/p/NIM")
    expect(page.get_by_test_id("project-switcher")).to_contain_text("NIM")  # the fiction is visible on every page
    expect(page.get_by_test_id("project-switcher")).to_contain_text("fictional demo")
    nav = page.locator("nav")
    expect(nav).to_contain_text("Funktionsorientierung")  # the group, after Engineering (Konstruktion)
    expect(page.get_by_test_id("nav-evidence")).to_contain_text("Nachweis-Wiederverwendung")
    expect(page.get_by_test_id("nav-chains")).to_contain_text("Wirkketten")
    expect(page.get_by_test_id("nav-shelf")).to_contain_text("Regal")
    labels = [t.strip().lower() for t in nav.inner_text().split("\n") if t.strip()]  # (the group titles are upper-cased)
    assert labels.index("funktionsorientierung") > labels.index("nachverfolgbarkeit")  # after the Engineering group
    assert labels.index("funktionsorientierung") < labels.index("verifikation")  # before Change & quality
    page.get_by_test_id("nav-evidence").click()
    expect(page).to_have_url(re.compile(r"/p/NIM/evidence$"))
    expect(page.get_by_role("heading", name="Nachweis-Wiederverwendung")).to_be_visible()
    page.get_by_test_id("nav-chains").click()
    expect(page).to_have_url(re.compile(r"/p/NIM/chains$"))
    expect(page.get_by_role("heading", name="Wirkketten")).to_be_visible()
    page.get_by_test_id("nav-shelf").click()
    expect(page).to_have_url(re.compile(r"/p/NIM/shelf$"))
    expect(page.get_by_role("heading", name="Regal")).to_be_visible()
    # the app launcher lists them with their hints
    page.get_by_test_id("app-launcher").click()
    expect(page.get_by_test_id("app-tile-evidence")).to_contain_text("Nachweis-Wiederverwendung")
    expect(page.get_by_test_id("app-tile-chains")).to_be_visible()
    expect(page.get_by_test_id("app-tile-shelf")).to_be_visible()


# the menu of a project that hides the pages its story does not need, in order (hidden_pages of the model)
TRIMMED_NAV = ["dashboard", "items", "documents", "structure", "structure-compare", "architecture", "traceability",
               "evidence", "chains", "shelf", "changes", "verification", "risks", "variants", "baselines", "plans", "reports", "settings"]
TRIMMED_HIDDEN = ["activity", "code", "connectors", "timeline", "boards", "timesheet"]


def _nav_entries(page: Page) -> list[str]:
    shown = page.locator("nav [data-testid^='nav-']").evaluate_all("els => els.map(e => e.dataset.testid)")
    return [t.removeprefix("nav-") for t in shown if t not in ("nav-home", "nav-projects", "nav-collapse")]


def test_the_template_offers_every_page_and_a_manager_can_trim_the_menu(page: Page):
    """The function-oriented template hides nothing. A manager trims the menu with ``hidden_pages`` (presentation
    only); the launcher and the in-page links follow, the pages still open by their address, and the menu entries are
    back after the undo."""
    login(page, "mona", PW)
    page.goto("/p/NIM")
    expect(page.get_by_test_id("nav-evidence")).to_be_visible()
    for entry in TRIMMED_HIDDEN:
        expect(page.get_by_test_id(f"nav-{entry}")).to_be_visible()
    cfg_url = "/api/v1/projects/NIM/config"
    stored = page.request.get(cfg_url).json()
    assert stored["config"]["hidden_pages"] == []
    trimmed = {**stored["config"], "hidden_pages": TRIMMED_HIDDEN}
    assert page.request.put(cfg_url, data={"config": trimmed}).ok
    try:
        page.goto("/p/NIM")
        expect(page.get_by_test_id("nav-evidence")).to_be_visible()
        assert _nav_entries(page) == TRIMMED_NAV, _nav_entries(page)
        nav = page.locator("nav")
        for group in ("Planung", "Auswertungen"):  # Planning keeps Plans, Insights keeps Reports
            expect(nav).to_contain_text(group, ignore_case=True)
        # the app launcher follows the same model
        page.get_by_test_id("app-launcher").click()
        expect(page.get_by_test_id("app-tile-plans")).to_be_visible()
        for hidden in TRIMMED_HIDDEN:
            expect(page.get_by_test_id(f"app-tile-{hidden}")).to_have_count(0)
        page.keyboard.press("Escape")
        # in-page links to hidden pages are gone: "all activity" on the dashboard, the timeline on Plans
        expect(page.get_by_role("heading", name="Letzte Aktivitäten")).to_be_visible()
        expect(page.get_by_role("link", name="Alle Aktivitäten")).to_have_count(0)
        page.goto("/p/NIM/plans")
        expect(page.get_by_test_id("new-release")).to_be_visible()
        expect(page.get_by_role("link", name="Zeitplan")).to_have_count(0)
        # a hidden page is only left out of the menu: reached by its address (a deep link) it works as before
        for hidden in TRIMMED_HIDDEN:
            page.goto(f"/p/NIM/{hidden}")
            expect(page.locator("main")).to_be_visible()
            expect(page.get_by_text("nicht angeboten")).to_have_count(0)
            expect(page.get_by_text("Nicht gefunden")).to_have_count(0)
        page.goto("/p/NIM/timesheet")
        expect(page.get_by_test_id("timesheet")).to_be_visible()
        # hiding is presentation only: the data behind a hidden page is still there for the API
        assert page.request.get("/api/v1/projects/NIM/timeline").ok
    finally:
        current = page.request.get(cfg_url).json()
        assert page.request.put(cfg_url, data={"config": {**current["config"], "hidden_pages": []}}).ok
    page.goto("/p/NIM")
    for entry in TRIMMED_HIDDEN:
        expect(page.get_by_test_id(f"nav-{entry}")).to_be_visible()


def test_a_page_that_cannot_be_hidden_is_refused(page: Page):
    login(page, "mona", PW)
    cfg_url = "/api/v1/projects/NIM/config"
    stored = page.request.get(cfg_url).json()
    refused = page.request.put(cfg_url, data={"config": {**stored["config"], "hidden_pages": ["settings"]}})
    assert refused.status == 422, refused.text()
    assert page.request.get(cfg_url).json()["config"]["hidden_pages"] == []


def test_the_confirm_action_follows_the_role_of_the_link_type(page: Page, browser: Browser):
    """The evidence link EV-1 -> CMP-1 is suspect and its type asks for a reviewer: a contributor does not get the
    action (the server refuses it as well), a reviewer does."""
    login(page, "ines", PW)  # a contributor
    page.goto("/p/NIM/traceability?tab=suspects")
    expect(page.get_by_test_id("suspects-table")).to_contain_text("EV-1")
    expect(page.get_by_test_id("confirm-suspect-EV-1-CMP-1")).to_have_count(0)
    other = browser.new_context(base_url=BASE_URL, locale="de-DE")
    try:
        reviewer = other.new_page()
        login(reviewer, "vera", PW)
        reviewer.goto("/p/NIM/traceability?tab=suspects")
        expect(reviewer.get_by_test_id("confirm-suspect-EV-1-CMP-1")).to_be_visible()
    finally:
        other.close()


def test_an_unknown_configuration_says_so_instead_of_a_blank_page(page: Page):
    login(page, "ines", PW)
    for route in ("/p/NIM/evidence?variant=VAR-99", "/p/NIM/chains?variant=VAR-99", "/p/NIM/chains/FC-1?variant=VAR-99"):
        page.goto(route)
        expect(page.get_by_test_id("variant-not-found")).to_contain_text("VAR-99")
        expect(page.get_by_text("Wirkkette FC-1 wurde in diesem Projekt nicht gefunden")).to_have_count(0)
    page.get_by_test_id("variant-not-found-clear").click()
    expect(page).not_to_have_url(re.compile(r"variant="))
    expect(page.get_by_test_id("chain-graph")).to_be_visible()  # the chain itself is there
    page.goto("/p/NIM/chains/FC-99?variant=VAR-1")  # a chain that does not exist is still a missing chain
    expect(page.get_by_text("Nicht gefunden").first).to_be_visible()
    expect(page.get_by_test_id("variant-not-found")).to_have_count(0)


def test_the_generic_demo_project_keeps_every_page(page: Page):
    login(page, "admin", ADMIN_PASSWORD)
    page.goto("/p/DEMO")
    for entry in TRIMMED_HIDDEN:
        expect(page.get_by_test_id(f"nav-{entry}")).to_be_visible()
    # the project's model binds none of the function-orientation views: the group is not in the menu or the launcher
    for entry in ("evidence", "chains", "shelf"):
        expect(page.get_by_test_id(f"nav-{entry}")).to_have_count(0)
    page.wait_for_load_state("networkidle")  # the project's model is known now
    expect(page.locator("nav")).not_to_contain_text("Funktionsorientierung")
    expect(page.locator("nav")).not_to_contain_text("Function orientation")
    page.get_by_test_id("app-launcher").click()
    expect(page.get_by_test_id("app-tile-traceability")).to_be_visible()
    for entry in ("evidence", "chains", "shelf"):
        expect(page.get_by_test_id(f"app-tile-{entry}")).to_have_count(0)
    page.keyboard.press("Escape")
    page.goto("/p/DEMO/timesheet")
    expect(page.get_by_test_id("timesheet")).to_be_visible()


# --- evidence reuse -----------------------------------------------------------------------------------------------


def test_evidence_landing_lists_every_configuration_and_choosing_one_shows_the_headline_case(page: Page):
    login(page, "ines", PW)
    page.goto("/p/NIM/evidence")
    overview = page.get_by_test_id("ev-overview")
    expect(overview).to_be_visible()
    for key, (title, expected) in CONFIGURATIONS.items():
        row = page.get_by_test_id(f"ev-config-{key}")
        expect(row).to_contain_text(title)
        expect(row).to_contain_text(reuse_pct(expected[1], expected[0]))
    expect(page.locator('[data-testid^="ev-config-VAR-"]')).to_have_count(len(CONFIGURATIONS))

    choose(page, "ev-variant", "Dunmore")
    expect(page).to_have_url(re.compile(r"variant=VAR-3"))
    expect(page.get_by_test_id("ev-table")).to_be_visible()
    expect(page.get_by_test_id("ev-overview")).to_have_count(0)
    expect_tiles(page, CONFIGURATIONS[DUNMORE][1])
    # German labels on purpose
    expect(page.get_by_test_id("kpi-missing")).to_contain_text("Neu nachweisen")
    expect(page.get_by_test_id("kpi-available")).to_contain_text("Vorhanden")
    expect(page.get_by_test_id("kpi-in_progress")).to_contain_text("In Arbeit")
    expect(page.get_by_test_id("kpi-recheck")).to_contain_text("Prüfen")
    expect(page.get_by_test_id("kpi-tests-reused")).to_contain_text("Physische Tests wiederverwendet")
    expect(page.get_by_test_id("kpi-tests-open")).to_contain_text("Physische Tests offen")
    expect(page.get_by_test_id("ev-table").locator("thead")).to_contain_text("Nachweisstatus")
    expect(page.get_by_test_id("ev-table").locator("thead")).to_contain_text("Nachweise")

    # the answer at a glance: three requirements to be demonstrated anew, one in work, seven in place
    assert row_keys(page, "missing") == {"CMP-4", "CMP-10", "CMP-11"}
    assert row_keys(page, "in_progress") == {"CMP-7"}
    assert len(row_keys(page, "available")) == 7
    for key in ("CMP-4", "CMP-10", "CMP-11"):
        expect(page.get_by_test_id(f"ev-status-{key}")).to_have_text("Neu nachweisen")
    expect(page.get_by_test_id("ev-status-CMP-7")).to_have_text("In Arbeit")
    expect(page.get_by_test_id("ev-status-CMP-1")).to_have_text("Vorhanden")

    # no unscoped evidence, no invalid selection in the demo data: neither warning shows
    expect(page.get_by_test_id("ev-unscoped")).to_have_count(0)
    expect(page.get_by_test_id("ev-errors")).to_have_count(0)
    shot_top(page, "80-evidence-reuse")


def test_missing_rows_show_evidence_that_exists_but_does_not_apply(page: Page):
    login(page, "ines", PW)
    open_evidence(page, DUNMORE)
    # head injury (HIC) for the 24-inch monitor: the report for monitors up to 18 inch exists, but only for PRO and DISP_STD
    hic = page.get_by_test_id("ev-row-CMP-4")
    expect(hic).to_have_attribute("data-status", "missing")
    expect(hic).to_contain_text("Elektromagnetische Verträglichkeit")  # the regulation fields of the requirement
    expect(hic).to_contain_text("EU")
    ev6 = hic.get_by_test_id("evidence-EV-6")
    expect(ev6).to_have_attribute("data-applicable", "false")
    expect(ev6.get_by_test_id("evidence-scope-EV-6")).to_contain_text("gibt es, gilt aber nur für")
    expect(ev6.get_by_test_id("evidence-scope-EV-6")).to_contain_text("PRO and DISP_STD")
    # the tests: the old monitor's test does not apply, the 24-inch test is open (2 physical tests)
    tc4, tc5 = hic.get_by_test_id("test-TC-4"), hic.get_by_test_id("test-TC-5")
    expect(tc4).to_have_attribute("data-applicable", "false")
    expect(tc4).to_contain_text("DISP_STD")
    expect(tc5).to_have_attribute("data-counted", "open")
    expect(tc5.get_by_test_id("test-counted-TC-5")).to_have_text("offen")
    expect(tc5).to_contain_text("2 physische Tests")
    expect(hic.get_by_test_id("ev-functions-CMP-4")).to_contain_text("FN-4")
    # the outdoor housing: the evidence is for North America only
    for req, ev in (("CMP-10", "EV-11"), ("CMP-11", "EV-10")):
        row = page.get_by_test_id(f"ev-row-{req}")
        expect(row.get_by_test_id(f"evidence-{ev}")).to_have_attribute("data-applicable", "false")
        expect(row.get_by_test_id(f"evidence-scope-{ev}")).to_contain_text("PRO and OUTDOOR and NA")
        expect(row.locator('[data-counted="open"]')).to_have_count(1)
    # the door's heat-release report applies and is in review: in work, not available
    cert7 = page.get_by_test_id("ev-row-CMP-7")
    expect(cert7.get_by_test_id("evidence-EV-9")).to_have_attribute("data-applicable", "true")
    expect(cert7.get_by_test_id("test-counted-TC-8")).to_have_text("offen")
    # where the requirement is in place, the evidence of other configurations is folded away — one click shows it
    cert1 = page.get_by_test_id("ev-row-CMP-1")
    expect(cert1.get_by_test_id("evidence-EV-3")).to_have_attribute("data-applicable", "true")
    expect(cert1.get_by_test_id("evidence-EV-1")).to_have_count(0)
    cert1.get_by_test_id("ev-others-CMP-1").click()
    ev1 = cert1.get_by_test_id("evidence-EV-1")
    expect(ev1).to_have_attribute("data-applicable", "false")
    expect(ev1.get_by_test_id("evidence-scope-EV-1")).to_contain_text("COMFORT")
    expect(ev1).to_contain_text("verdächtig")  # its link is suspect


def test_evidence_numbers_per_configuration(page: Page):
    login(page, "ines", PW)
    for key, (title, expected) in CONFIGURATIONS.items():
        open_evidence(page, key)
        expect(page.get_by_test_id("ev-variant")).to_have_value(f"{key} — {title}")
        expect_tiles(page, expected)
        assert len(row_keys(page, "missing")) == expected[4], key


def test_recheck_and_the_suspect_link(page: Page):
    login(page, "ines", PW)
    open_evidence(page, "VAR-5")  # Comfort platform: the static report's link is suspect
    expect(page.get_by_test_id("ev-status-CMP-1")).to_have_text("Prüfen")
    assert row_keys(page, "recheck") == {"CMP-1"}
    row = page.get_by_test_id("ev-row-CMP-1")
    expect(row.get_by_test_id("evidence-EV-1")).to_have_attribute("data-applicable", "true")
    expect(row.get_by_test_id("evidence-EV-1")).to_contain_text("verdächtig")
    assert row.get_by_test_id("test-TC-3").get_attribute("data-counted") == "open"  # a recheck is not reuse


def test_a_tile_filters_the_table(page: Page):
    login(page, "ines", PW)
    open_evidence(page, DUNMORE)
    page.get_by_test_id("kpi-missing").click()
    expect(page.locator('[data-testid^="ev-row-"]')).to_have_count(3)
    assert row_keys(page) == {"CMP-4", "CMP-10", "CMP-11"}
    expect(page.get_by_test_id("kpi-missing")).to_have_attribute("data-active", "true")
    expect(page.get_by_test_id("ev-filter-clear")).to_contain_text("Neu nachweisen")
    page.get_by_test_id("kpi-in_progress").click()
    assert row_keys(page) == {"CMP-7"}
    page.get_by_test_id("kpi-tests-open").click()  # rows that hold the open physical tests (7 of them)
    assert row_keys(page) == {"CMP-4", "CMP-7", "CMP-10", "CMP-11"}
    page.get_by_test_id("kpi-tests-reused").click()
    assert row_keys(page) == {"CMP-1", "CMP-2", "CMP-3", "CMP-5", "CMP-6", "CMP-8", "CMP-9"}
    page.get_by_test_id("kpi-tests-reused").click()  # the same tile again clears the filter
    expect(page.locator('[data-testid^="ev-row-"]')).to_have_count(11)
    page.get_by_test_id("kpi-available").click()
    expect(page.locator('[data-testid^="ev-row-"]')).to_have_count(7)
    page.get_by_test_id("kpi-requirements").click()
    expect(page.locator('[data-testid^="ev-row-"]')).to_have_count(11)
    # a tile with nothing behind it filters to an empty table, with a sentence instead of a blank page
    page.get_by_test_id("kpi-recheck").click()
    expect(page.get_by_test_id("ev-no-rows")).to_contain_text("Keine Anforderung passt zum Filter")
    page.get_by_test_id("ev-filter-clear").click()
    expect(page.locator('[data-testid^="ev-row-"]')).to_have_count(11)


def test_nearest_configurations_say_where_to_start(page: Page):
    login(page, "ines", PW)
    open_evidence(page, DUNMORE)
    panel = page.get_by_test_id("nearest-panel")
    expect(panel).to_contain_text("Nächstliegende Konfigurationen")
    ordered = [e.get_attribute("data-testid") for e in panel.locator(".nearest-item").all()]
    assert ordered == ["nearest-VAR-2", "nearest-VAR-6", "nearest-VAR-1", "nearest-VAR-7", "nearest-VAR-5"]
    expect(page.get_by_test_id("nearest-VAR-2-similarity")).to_have_text("67 %")  # 8 shared of 12 features
    expect(page.get_by_test_id("nearest-VAR-2-reuse")).to_contain_text("73 %")
    diff = page.get_by_test_id("nearest-VAR-2-diff")
    expect(diff.locator('[data-side="selected"]')).to_have_text(["+DISP_XL", "+UK"])
    expect(diff.locator('[data-side="other"]')).to_have_text(["−DISP_STD", "−NA"])
    expect(page.get_by_test_id("nearest-VAR-6-reuse")).to_contain_text("100 %")
    # show that configuration here
    page.get_by_test_id("nearest-VAR-2-open").click()
    expect(page).to_have_url(re.compile(r"variant=VAR-2"))
    expect_tiles(page, CONFIGURATIONS["VAR-2"][1])
    # ... or take its features as the start of a free selection and change one
    page.goto(f"/p/NIM/evidence?variant={DUNMORE}")
    page.get_by_test_id("nearest-VAR-2-start").click()
    expect(page).to_have_url(re.compile(r"mode=free"))
    expect(page.get_by_test_id("feature-NA")).to_be_checked()
    expect(page.get_by_test_id("feature-UK")).not_to_be_checked()
    expect_tiles(page, CONFIGURATIONS["VAR-2"][1])


def test_free_selection_gives_the_numbers_of_the_stored_configuration(page: Page):
    login(page, "ines", PW)
    page.goto("/p/NIM/evidence")
    page.get_by_test_id("ev-mode").get_by_text("Freie Auswahl").click()
    expect(page.get_by_test_id("ev-features")).to_be_visible()
    expect(page.get_by_test_id("ev-empty")).to_contain_text("Wählen Sie die Merkmale")
    tick_features(page, DUNMORE_FEATURES)  # Dunmore's features, ticked one by one: nothing is stored
    expect_tiles(page, CONFIGURATIONS[DUNMORE][1])
    expect(page.get_by_test_id("ev-errors")).to_have_count(0)  # a valid selection has no errors
    assert row_keys(page, "missing") == {"CMP-4", "CMP-10", "CMP-11"}
    expect(page.get_by_test_id("nearest-VAR-3")).to_contain_text("100 %")  # the identical stored one is the nearest
    # the stored configuration is not changed by it
    stored = page.request.get("/api/v1/projects/NIM/functional/evidence?variant=VAR-3").json()
    assert stored["summary"]["missing"] == 3 and stored["variant"]["key"] == "VAR-3"
    # changing one feature changes the answer: without the door, the three open door requirements do not apply
    page.get_by_test_id("feature-OUTDOOR").click()
    expect(tile(page, "requirements")).to_have_text("8")
    # a stored configuration can be taken over and edited as a free selection
    page.goto(f"/p/NIM/evidence?variant={DUNMORE}")
    page.get_by_test_id("ev-edit-as-free").click()
    expect(page.get_by_test_id("feature-DISP_XL")).to_be_checked()
    expect_tiles(page, CONFIGURATIONS[DUNMORE][1])
    page.get_by_test_id("ev-clear").click()
    expect(page.get_by_test_id("ev-empty")).to_be_visible()


def test_an_invalid_selection_shows_the_errors_and_the_result_all_the_same(page: Page):
    login(page, "ines", PW)
    page.goto("/p/NIM/evidence?mode=free")
    page.get_by_test_id("feature-OUTDOOR").click()  # the door requires PRO and its parent feature
    errors = page.get_by_test_id("ev-errors")
    expect(errors).to_be_visible()
    expect(errors).to_contain_text("OUTDOOR")
    expect(errors).to_contain_text("PRO")
    expect(errors).to_contain_text("Ungültige Konfiguration")
    # the view is computed for the selection as it is: the tiles and the table are there
    expect(tile(page, "requirements")).to_have_text(re.compile(r"^\d+$"))
    assert len(row_keys(page)) == int(tile(page, "requirements").inner_text())
    expect(page.locator('[data-testid^="ev-row-"]').first).to_be_visible()
    # fixing the selection makes the errors go away
    tick_features(page, ["OPTIONS", "PLATFORM", "PRO", "MARKET", "UK"])
    expect(errors).to_have_count(0)


def test_evidence_without_a_scope_is_flagged_and_never_counts_as_reusable(page: Page):
    """A negative test of the rule of docs/21 §21.5.1: an evidence item without an applicability expression is listed
    and warned about, but it does not make a requirement available (or in progress)."""
    login(page, "mona", PW)  # a manager: may create and delete
    created = page.request.post("/api/v1/projects/NIM/items", data={"type": "compliance_evidence",
                                                                    "title": f"UI-Test Nachweis ohne Scope {uuid.uuid4().hex[:4]}"})
    assert created.ok, created.text()
    key = created.json()["key"]
    try:
        link = page.request.post("/api/v1/projects/NIM/links", data={"type": "demonstrates", "source": key, "target": "CMP-4"})
        assert link.ok, link.text()
        open_evidence(page, DUNMORE)
        warning = page.get_by_test_id("ev-unscoped")
        expect(warning).to_be_visible()
        expect(warning).to_contain_text("ohne Anwendbarkeitsausdruck")
        expect(warning).to_contain_text("1")
        row = page.get_by_test_id("ev-row-CMP-4")
        expect(row.get_by_test_id(f"evidence-unscoped-{key}")).to_have_text("ohne Geltungsbereich")
        expect(row.get_by_test_id(f"evidence-{key}")).to_have_attribute("data-applicable", "false")
        expect(row.get_by_test_id(f"evidence-{key}")).to_have_attribute("data-unscoped", "true")
        # still to be demonstrated anew: it did not count
        expect(page.get_by_test_id("ev-status-CMP-4")).to_have_text("Neu nachweisen")
        expect_tiles(page, CONFIGURATIONS[DUNMORE][1])
    finally:
        assert page.request.delete(f"/api/v1/projects/NIM/items/{key}").ok
    open_evidence(page, DUNMORE)
    expect(page.get_by_test_id("ev-unscoped")).to_have_count(0)


def test_a_defective_applicability_expression_is_flagged_and_not_hidden(page: Page):
    """A typo in an applicability expression (a feature code that does not exist) must not make anything vanish from a
    view: requirements and tests still count, evidence with one is never applicable — and every page says so."""
    login(page, "mona", PW)
    tag = uuid.uuid4().hex[:4]
    created: list[str] = []

    def make(body: dict) -> str:
        resp = page.request.post("/api/v1/projects/NIM/items", data=body)
        assert resp.ok, resp.text()
        created.append(resp.json()["key"])
        return created[-1]

    def link(link_type: str, source: str, target: str) -> None:
        resp = page.request.post("/api/v1/projects/NIM/links", data={"type": link_type, "source": source, "target": target})
        assert resp.ok, resp.text()

    try:
        ev = make({"type": "compliance_evidence", "title": f"UI-Test Nachweis mit Tippfehler {tag}", "applicability": "OUTDOR and PRO"})
        req = make({"type": "compliance_requirement", "title": f"UI-Test Anforderung mit Tippfehler {tag}",
                    "fields": {"regulation": "other"}, "applicability": "OUTDOORX"})
        link("demonstrates", ev, "CMP-4")
        link("demonstrates", ev, "CMP-7")  # CMP-7 is part of the door chain FC-3 ...
        link("satisfies", "SE-22", req)  # ... and so is the new requirement (SE-22 is a step of FC-3, and not frozen)
        open_evidence(page, DUNMORE)
        # the summary warns; the requirement still counts (12 instead of 11) and still needs evidence
        expect(page.get_by_test_id("ev-invalid")).to_contain_text("1 Konformitätsanforderung(en)")
        expect(tile(page, "requirements")).to_have_text("12")
        flag = page.get_by_test_id(f"ev-applicability-error-{req}")
        expect(flag).to_have_text("unbekannter Merkmalscode")
        expect(flag).to_have_attribute("data-issue", "unknown_code")
        expect(flag).to_have_attribute("data-codes", "OUTDOORX")
        expect(page.get_by_test_id(f"ev-status-{req}")).to_have_text("Neu nachweisen")
        # the evidence with the typo is listed, flagged, and does not count
        flagged = page.get_by_test_id("ev-row-CMP-4").get_by_test_id(f"evidence-applicability-error-{ev}")
        expect(flagged).to_have_attribute("data-codes", "OUTDOR")
        expect(page.get_by_test_id("ev-row-CMP-4").get_by_test_id(f"evidence-{ev}")).to_have_attribute("data-applicable", "false")
        expect(page.get_by_test_id("ev-status-CMP-4")).to_have_text("Neu nachweisen")
        expect(page.get_by_test_id("ev-unscoped")).to_have_count(0)  # it has an expression, only a defective one
        # the chain: a gap for each, with the expression and the consequence in plain words
        page.goto(f"/p/NIM/chains/FC-3?variant={DUNMORE}")
        expect(page.get_by_test_id(f"node-applicability-error-{ev}")).to_be_visible()
        gap = page.get_by_test_id(f"gap-applicability_invalid-{ev}")
        expect(gap).to_contain_text("OUTDOR and PRO")
        expect(gap).to_contain_text("nennt unbekannte Merkmalscodes: OUTDOR")
        expect(gap).to_contain_text("Der Nachweis zählt nie als anwendbar")
        gap = page.get_by_test_id(f"gap-applicability_invalid-{req}")
        expect(gap).to_contain_text("OUTDOORX")
        expect(gap).to_contain_text("Das Objekt gilt für jede Konfiguration")
        expect(page.get_by_test_id(f"chain-node-{req}")).to_be_visible()  # kept in the picture
    finally:
        for key in reversed(created):
            assert page.request.delete(f"/api/v1/projects/NIM/items/{key}").ok
    open_evidence(page, DUNMORE)
    expect(page.get_by_test_id("ev-invalid")).to_have_count(0)
    expect_tiles(page, CONFIGURATIONS[DUNMORE][1])


# --- functional chains --------------------------------------------------------------------------------------------


def test_chain_list_shows_every_chain_with_its_roll_up(page: Page):
    login(page, "ines", PW)
    page.goto("/p/NIM/chains")
    expect(page.locator('[data-testid^="chain-FC-"]')).to_have_count(4)
    # gaps and suspect links as the engine reports them (FC-3: 1 + 2 + 3)
    expect(page.get_by_test_id("chain-gaps-FC-1")).to_have_text("2 Lücken")
    expect(page.get_by_test_id("chain-suspect-FC-1")).to_contain_text("1 verdächtige Verknüpfung")
    expect(page.get_by_test_id("chain-gaps-FC-2")).to_have_text("keine Lücken")
    expect(page.get_by_test_id("chain-suspect-FC-2")).to_have_count(0)
    expect(page.get_by_test_id("chain-gaps-FC-3")).to_have_text("6 Lücken")
    expect(page.get_by_test_id("chain-gaps-FC-4")).to_have_text("1 Lücke")
    # the two roll-up statuses
    for key, verification, evidence in (("FC-1", "not_run", "available"), ("FC-2", "passed", "available"),
                                        ("FC-3", "failed", "in_progress"), ("FC-4", "not_run", "available")):
        expect(page.get_by_test_id(f"chain-verification-{key}")).to_have_attribute("data-status", verification)
        expect(page.get_by_test_id(f"chain-evidence-{key}")).to_have_attribute("data-status", evidence)
    expect(page.get_by_test_id("chain-evidence-FC-3")).to_contain_text("In Arbeit")
    expect(page.get_by_test_id("chain-verification-FC-3")).to_contain_text("Fehlgeschlagen")
    # kind (model label, translated), owner, delivered functions
    expect(page.get_by_test_id("chain-kind-FC-1")).to_have_text("Energie")
    expect(page.get_by_test_id("chain-owner-FC-1")).to_contain_text("Ines")
    expect(page.get_by_test_id("chain-FC-4")).to_contain_text("FN-20")
    expect(page.get_by_test_id("chain-FC-4")).to_contain_text("FN-15")
    expect(page.get_by_test_id("chain-FC-3")).to_contain_text("OUTDOOR")  # the chain's own applicability
    # totals
    expect(page.get_by_test_id("chains-kpi-chains")).to_contain_text("4")
    expect(page.get_by_test_id("chains-kpi-with-gaps")).to_contain_text("3")
    expect(page.get_by_test_id("chains-kpi-gaps")).to_contain_text("9")
    expect(page.get_by_test_id("chains-kpi-suspect")).to_contain_text("1")
    shot_top(page, "83-chain-list")


def test_chain_list_configuration_filter(page: Page):
    login(page, "ines", PW)
    page.goto("/p/NIM/chains")
    choose(page, "chains-variant", "EU, Pro without")  # Brightwell Homes without the door
    expect(page).to_have_url(re.compile(r"variant=VAR-1"))
    expect(page.get_by_test_id("chains-config-note")).to_contain_text("Brightwell Homes")
    expect(page.get_by_test_id("chain-FC-3")).to_have_attribute("data-applicable", "false")  # the door chain does not apply
    expect(page.get_by_test_id("chain-FC-3")).to_contain_text("nicht diese Konfiguration")
    expect(page.get_by_test_id("chain-FC-1")).to_have_attribute("data-applicable", "true")
    expect(page.get_by_test_id("chain-gaps-FC-1")).to_have_text("1 Lücke")  # only the suspect link is left: TC-5 (24-inch IFE) does not apply
    expect(page.get_by_test_id("chain-evidence-FC-1")).to_have_attribute("data-status", "available")
    # on the 24-inch configuration the same chain has no evidence for the head-injury requirement
    choose(page, "chains-variant", "Dunmore")
    expect(page.get_by_test_id("chain-evidence-FC-1")).to_have_attribute("data-status", "missing")
    expect(page.get_by_test_id("chain-FC-3")).to_have_attribute("data-applicable", "true")


def test_chain_detail_has_ordered_steps_five_columns_and_gaps_in_plain_words(page: Page):
    login(page, "ines", PW)
    page.goto("/p/NIM/chains")
    page.get_by_test_id("chain-link-FC-3").click()
    expect(page).to_have_url(re.compile(r"/p/NIM/chains/FC-3$"))
    expect(page.get_by_role("heading", name="FC-3")).to_contain_text("Outdoor housing")
    expect(page.get_by_test_id("chain-kind")).to_have_text("Bedienung")
    # five columns left to right with the node counts of the chain
    cols = [e.get_attribute("data-testid") for e in page.locator('[data-testid^="chain-col-"]:not([data-testid^="chain-col-count"])').all()]
    assert cols == ["chain-col-requirements", "chain-col-functions", "chain-col-steps", "chain-col-tests", "chain-col-evidence"]
    for col, n in (("requirements", 9), ("functions", 3), ("steps", 4), ("tests", 3), ("evidence", 3)):
        expect(page.get_by_test_id(f"chain-col-count-{col}")).to_have_text(str(n))
    x = [page.get_by_test_id(c).bounding_box()["x"] for c in cols]
    assert x == sorted(x) and len(set(x)) == 5
    # the steps in order, with step number and role
    steps = page.get_by_test_id("chain-col-steps").locator(".chain-node")
    assert [s.get_attribute("data-testid") for s in steps.all()] == [f"chain-node-SE-{n}" for n in (21, 22, 23, 24)]
    for no, key in enumerate(("SE-21", "SE-22", "SE-23", "SE-24"), start=1):
        expect(page.get_by_test_id(f"step-no-{key}")).to_have_text(str(no))
    expect(page.get_by_test_id("step-role-SE-24")).to_have_text("re-seals after service")
    # nodes link to the item
    expect(page.get_by_test_id("chain-node-link-TC-9")).to_have_attribute("href", "/p/NIM/items/TC-9")
    expect(page.get_by_test_id("chain-node-FN-8")).to_contain_text("Funktion")
    expect(page.get_by_test_id("chain-node-FN-8")).to_contain_text("geliefert")  # the function the chain delivers
    # status of the nodes
    expect(page.get_by_test_id("node-status-TC-9")).to_have_attribute("data-status", "failed")
    expect(page.get_by_test_id("node-evidence-CMP-11")).to_have_attribute("data-status", "in_progress")
    # the gaps panel: codes as plain sentences, pointing at the node
    expect(page.get_by_test_id("chain-gaps-count")).to_have_text("6")
    kinds = sorted(e.get_attribute("data-gap-kind") for e in page.locator(".gap-entry").all())
    assert kinds == sorted(["requirement_without_test"] + ["test_not_passed"] * 2 + ["evidence_in_progress"] * 3)
    expect(page.get_by_test_id("gap-requirement_without_test-STK-3")).to_contain_text("Für die Anforderung STK-3 gibt es keinen Testfall.")
    expect(page.get_by_test_id("gap-test_not_passed-TC-9")).to_contain_text("Der Test TC-9 ist nicht bestanden: Fehlgeschlagen.")
    expect(page.get_by_test_id("gap-test_not_passed-TC-10")).to_contain_text("Nicht ausgeführt")
    expect(page.get_by_test_id("gap-evidence_in_progress-CMP-7")).to_contain_text("noch in Arbeit (EV-9)")
    expect(page.get_by_test_id("node-gaps-TC-9")).to_have_text("1")  # the node carries a mark
    expect(page.get_by_test_id("node-gaps-TC-8")).to_have_count(0)  # TC-8 passed: no gap, no mark
    page.get_by_test_id("gap-show-test_not_passed-TC-10").click()
    page.mouse.move(2, 2)  # the page scrolls to the node: no other node may be under the pointer
    expect(page.get_by_test_id("chain-node-TC-10")).to_have_attribute("data-state", "active")


def test_clicking_a_node_traces_its_relationships(page: Page):
    login(page, "ines", PW)
    page.goto("/p/NIM/chains/FC-3")
    expect(page.get_by_test_id("chain-node-TC-9")).to_be_visible()
    # nothing selected: every link is drawn faintly, none highlighted
    expect(page.locator('path[data-active="true"]')).to_have_count(0)
    expect(page.get_by_test_id("edge-TC-8-CMP-7")).to_have_attribute("opacity", "0.4")
    page.get_by_test_id("chain-node-TC-9").click()
    expect(page.get_by_test_id("chain-node-TC-9")).to_have_attribute("data-state", "active")
    related = {"STK-6", "CMP-11", "MRQ-2", "MRQ-3", "SYS-10", "EV-10"}  # what TC-9 verifies and what rests on it
    for key in related:
        expect(page.get_by_test_id(f"chain-node-{key}")).to_have_attribute("data-state", "related")
    expect(page.get_by_test_id("chain-node-TC-8")).to_have_attribute("data-state", "dim")
    active = {e.get_attribute("data-testid") for e in page.locator('path[data-active="true"]').all()}
    assert active == {"edge-TC-9-STK-6", "edge-TC-9-CMP-11", "edge-TC-9-MRQ-2", "edge-TC-9-MRQ-3", "edge-TC-9-SYS-10", "edge-EV-10-TC-9"}
    expect(page.get_by_test_id("edge-TC-8-CMP-7")).to_have_attribute("opacity", "0.05")
    # the other mode draws only the selected node's lines
    page.get_by_test_id("chain-connections").get_by_text("Nur gewählter Knoten").click()
    expect(page.get_by_test_id("edge-TC-8-CMP-7")).to_have_attribute("opacity", "0.05")
    page.get_by_test_id("chain-node-TC-9").click()  # deselect
    page.mouse.move(2, 2)  # (while the pointer is on a node, hovering shows its relationships)
    expect(page.get_by_test_id("chain-node-TC-9")).to_have_attribute("data-state", "idle")
    expect(page.get_by_test_id("edge-TC-8-CMP-7")).to_have_attribute("opacity", "0")
    # a real line has a path
    assert page.get_by_test_id("edge-TC-8-CMP-7").get_attribute("d").startswith("M ")
    # selected again for the picture of the documentation
    page.get_by_test_id("chain-connections").get_by_text("Alle Verknüpfungen").click()
    page.get_by_test_id("chain-node-TC-9").click()
    shot_top(page, "81-functional-chain")


def test_suspect_link_is_marked_in_the_chain(page: Page):
    login(page, "ines", PW)
    page.goto("/p/NIM/chains/FC-1")
    expect(page.get_by_test_id("chain-kpi-suspect")).to_contain_text("1")
    expect(page.get_by_test_id("edge-EV-1-CMP-1")).to_have_attribute("data-suspect", "true")
    expect(page.locator('path[data-suspect="true"]')).to_have_count(1)
    expect(page.get_by_test_id("gap-suspect_link-EV-1")).to_contain_text("verdächtig")
    expect(page.get_by_test_id("gap-suspect_link-EV-1")).to_contain_text("EV-1 nach CMP-1")
    expect(page.get_by_test_id("chain-legend")).to_contain_text("verdächtige Verknüpfung")
    expect(page.get_by_test_id("node-evidence-CMP-1")).to_have_attribute("data-status", "available")
    expect(page.get_by_test_id("node-status-EV-1")).to_have_attribute("data-status", "recheck")  # released, but its link is suspect


def test_configuration_picker_changes_the_chain_view(page: Page):
    login(page, "ines", PW)
    page.goto("/p/NIM/chains/FC-1")
    expect(page.get_by_test_id("chain-gaps-count")).to_have_text("2")
    expect(page.get_by_test_id("chain-rollup-evidence")).to_have_attribute("data-status", "available")
    expect(page.get_by_test_id("chain-excluded")).to_have_count(0)  # nothing is filtered without a configuration
    expect(page.get_by_test_id("gap-compliance_without_evidence-CMP-4")).to_have_count(0)
    assert page.get_by_test_id("chain-node-EV-1").get_attribute("data-applicable") == "true"  # without a configuration all counts

    choose(page, "chain-variant", "Dunmore")
    expect(page).to_have_url(re.compile(r"/chains/FC-1\?variant=VAR-3"))
    expect(page.get_by_test_id("chain-excluded")).to_contain_text("2 Objekt(e) weggelassen")
    # the evidence for the 24-inch monitor is missing: a new gap, and the roll-up turns
    expect(page.get_by_test_id("gap-compliance_without_evidence-CMP-4")).to_contain_text("neu nachweisen")
    expect(page.get_by_test_id("chain-gaps-count")).to_have_text("3")
    expect(page.get_by_test_id("chain-rollup-evidence")).to_have_attribute("data-status", "missing")
    # evidence that does not apply stays visible, marked, with its expression
    for key in ("EV-1", "EV-6", "EV-12", "EV-13", "EV-14", "EV-16"):
        expect(page.get_by_test_id(f"chain-node-{key}")).to_have_attribute("data-applicable", "false")
        expect(page.get_by_test_id(f"node-status-{key}")).to_contain_text("Nicht anwendbar")
    for key in ("EV-2", "EV-3", "EV-8"):
        expect(page.get_by_test_id(f"chain-node-{key}")).to_have_attribute("data-applicable", "true")
    expect(page.get_by_test_id("node-scope-EV-6")).to_contain_text("gibt es, gilt aber nur für")
    expect(page.get_by_test_id("node-scope-EV-6")).to_contain_text("PRO and DISP_STD")
    # left out: what does not apply is counted above and gone from the columns
    expect(page.get_by_test_id("chain-col-count-requirements")).to_have_text("11")

    choose(page, "chain-variant", "EU, Comfort")  # Brightwell Homes on Comfort: the static report's link is suspect
    expect(page.get_by_test_id("gap-evidence_recheck-CMP-1")).to_contain_text("zu prüfen")
    expect(page.get_by_test_id("chain-node-EV-1")).to_have_attribute("data-applicable", "true")
    expect(page.get_by_test_id("node-status-EV-1")).to_have_attribute("data-status", "recheck")

    # the door chain does not exist without the door: the page says so
    page.goto("/p/NIM/chains/FC-3?variant=VAR-1")
    expect(page.get_by_test_id("chain-not-applicable")).to_contain_text("gilt nicht für")
    expect(page.get_by_test_id("chain-not-applicable")).to_contain_text("OUTDOOR")
    expect(page.get_by_test_id("chain-col-count-requirements")).to_have_text("0")
    expect(page.get_by_test_id("chain-gaps-count")).to_have_text("0")
    # and without a configuration it is all there again
    page.goto("/p/NIM/chains/FC-3")
    expect(page.get_by_test_id("chain-gaps-count")).to_have_text("6")


def test_a_chain_that_does_not_exist_is_not_found(page: Page):
    login(page, "ines", PW)
    page.goto("/p/NIM/chains/FC-99")
    expect(page.get_by_text("Nicht gefunden").first).to_be_visible()
    page.goto("/p/NIM/chains/FN-1")  # an item that is not a chain
    expect(page.get_by_text("Nicht gefunden").first).to_be_visible()
    expect(page.get_by_test_id("chain-graph")).to_have_count(0)


# --- the shelf ----------------------------------------------------------------------------------------------------


def shelf_cell(page: Page, title: str, platform: str):
    row = page.locator('[data-testid^="shelf-row-"]').filter(has_text=title)
    expect(row).to_have_count(1)
    return row.locator(f'[data-testid^="shelf-cell-"][data-testid$="-{platform}"]')


def test_shelf_matrix_cells_follow_the_intended_picture(page: Page):
    login(page, "ines", PW)
    page.goto("/p/NIM/shelf")
    matrix = page.get_by_test_id("shelf-matrix")
    expect(matrix).to_be_visible()
    # rows = the function building blocks, columns = the platforms of the feature model (in its order)
    expect(page.locator('[data-testid^="shelf-row-"]')).to_have_count(len(EXPECTED_SHELF))
    cols = [e.get_attribute("data-testid") for e in page.locator('[data-testid^="shelf-col-"]').all()]
    assert cols == [f"shelf-col-{p}" for p in PLATFORMS]
    # every cell: offered or not, and its computed status
    for title, cells in EXPECTED_SHELF.items():
        for platform in PLATFORMS:
            cell = shelf_cell(page, title, platform)
            if platform in cells:
                expect(cell).to_have_attribute("data-offered", "true")
                expect(cell).to_have_attribute("data-status", cells[platform])
            else:
                expect(cell).to_have_attribute("data-offered", "false")
    # the legend counts the same cells as the table
    for status in ("available", "partial", "missing", "none"):
        n = sum(1 for cells in EXPECTED_SHELF.values() for s in cells.values() if s == status)
        expect(page.get_by_test_id(f"shelf-count-{status}")).to_have_text(str(n))
    expect(page.locator('[data-offered="true"]')).to_have_count(sum(len(c) for c in EXPECTED_SHELF.values()))
    # no horizontal scrolling needed at 1440 px
    scroller = page.locator(".mantine-ScrollArea-viewport").filter(has=matrix)
    if scroller.count():
        assert scroller.first.evaluate("e => e.scrollWidth <= e.clientWidth + 1")


def test_shelf_cells_show_the_offering_and_the_evidence_figures(page: Page):
    login(page, "ines", PW)
    page.goto("/p/NIM/shelf")
    # safe operation on PRO: standard, evidenced in 2 of the 3 configurations
    cell = page.get_by_test_id("shelf-cell-FN-1-PRO")
    expect(cell).to_have_attribute("data-status", "partial")
    expect(cell).to_have_attribute("data-offering", "standard")
    expect(cell.get_by_test_id("shelf-offering-FN-1-PRO")).to_have_text("Standard")
    expect(cell.get_by_test_id("shelf-figure-FN-1-PRO")).to_have_text("2/3")
    # the door: an option on PRO, evidenced in none of the 2 configurations; and offered nowhere else
    door = page.get_by_test_id("shelf-cell-FN-8-PRO")
    expect(door).to_have_attribute("data-status", "missing")
    expect(door.get_by_test_id("shelf-offering-FN-8-PRO")).to_have_text("Option")
    expect(door.get_by_test_id("shelf-figure-FN-8-PRO")).to_have_text("0/2")
    for platform in ("LITE", "ESSENTIAL", "STANDARD", "COMFORT", "SMART"):
        expect(page.get_by_test_id(f"shelf-cell-FN-8-{platform}")).to_have_attribute("data-offered", "false")
    # control: premium on PRO, available in all 3; standard on Essential (1 of 1)
    expect(page.get_by_test_id("shelf-offering-FN-5-PRO")).to_have_text("Premium")
    expect(page.get_by_test_id("shelf-figure-FN-5-PRO")).to_have_text("3/3")
    expect(page.get_by_test_id("shelf-figure-FN-5-ESSENTIAL")).to_have_text("1/1")
    # Lite has no configuration to judge: nothing to judge, 0/0
    expect(page.get_by_test_id("shelf-cell-FN-1-LITE")).to_have_attribute("data-status", "none")
    expect(page.get_by_test_id("shelf-figure-FN-1-LITE")).to_have_text("0/0")
    # the maintained shelf status next to the computed one: pre-certified by hand, but partly evidenced
    expect(page.get_by_test_id("shelf-status-FN-1")).to_have_text("Vorzertifiziert")
    expect(page.get_by_test_id("shelf-status-FN-1")).to_have_attribute("data-value", "pre_certified")
    expect(page.get_by_test_id("shelf-evidence-FN-1")).to_have_attribute("data-status", "partial")
    expect(page.get_by_test_id("shelf-evidence-FN-1")).to_contain_text("Teilweise nachgewiesen")
    expect(page.get_by_test_id("shelf-evidence-FN-8")).to_have_attribute("data-status", "missing")
    # title links to the item, kind and owner
    expect(page.get_by_test_id("shelf-fn-FN-1")).to_have_attribute("href", "/p/NIM/items/FN-1")
    expect(page.get_by_test_id("shelf-kind-FN-1")).to_have_text("Kundenfunktion")
    expect(page.get_by_test_id("shelf-owner-FN-1")).to_be_visible()


def test_shelf_legend_explains_both_encodings_and_highlights(page: Page):
    login(page, "ines", PW)
    page.goto("/p/NIM/shelf")
    legend = page.get_by_test_id("shelf-legend")
    expect(legend).to_contain_text("So lesen Sie eine Zelle")  # readable for someone who has never seen it
    expect(legend).to_contain_text("Angeboten als")
    expect(legend).to_contain_text("eine leere Zelle heißt: nicht angeboten")
    expect(legend).to_contain_text("2/3")
    for offering in ("standard", "option", "premium"):
        expect(page.get_by_test_id(f"legend-offering-{offering}")).to_be_visible()
    for status, text in (("available", "Nachgewiesen"), ("partial", "Teilweise nachgewiesen"),
                         ("missing", "Nicht nachgewiesen"), ("none", "Nichts zu beurteilen")):
        expect(page.get_by_test_id(f"legend-status-{status}")).to_contain_text(text)
    # clicking a status in the legend dims every other cell
    page.get_by_test_id("legend-status-missing").click()
    expect(page.get_by_test_id("shelf-cell-FN-1-COMFORT")).to_have_css("opacity", "1")  # missing
    expect(page.get_by_test_id("shelf-cell-FN-1-ESSENTIAL")).to_have_css("opacity", "0.28")  # available
    page.get_by_test_id("legend-status-missing").click()
    expect(page.get_by_test_id("shelf-cell-FN-1-ESSENTIAL")).to_have_css("opacity", "1")
    page.mouse.move(2, 2)
    shot_top(page, "82-shelf")


# --- not enabled in a project whose model has no bindings (the generic DEMO project) ---------------------------------


@pytest.mark.parametrize("route,sentence", [
    ("/p/DEMO/evidence", "does not bind evidence reuse"),
    ("/p/DEMO/chains", "has no functional chain type"),
    ("/p/DEMO/chains/FC-1", "has no functional chain type"),
    ("/p/DEMO/shelf", "has no shelf link"),
])
def test_pages_say_not_enabled_in_a_project_without_the_bindings(browser: Browser, route: str, sentence: str):
    context = browser.new_context(base_url=BASE_URL, locale="en-US")  # this module's default is German
    page = context.new_page()
    login(page, "alex", PW)
    page.goto(route)
    notice = page.get_by_test_id("functional-disabled")
    expect(notice).to_be_visible()
    expect(notice).to_contain_text(sentence)
    for gone in ("ev-table", "ev-config", "chain-graph", "shelf-matrix", "shelf-legend"):
        expect(page.get_by_test_id(gone)).to_have_count(0)
    # the API says the same, without data
    for path in ("evidence", "chains", "chains/FC-1", "shelf"):
        assert page.request.get(f"/api/v1/projects/DEMO/functional/{path}").json() == {"enabled": False}
    assert page.request.post("/api/v1/projects/DEMO/functional/evidence", data={"selection": ["X"]}).json() == {"enabled": False}
    context.close()


# --- the wording without a configuration, and the flags of the engine ---------------------------------------------------


def test_chain_pages_word_the_evidence_status_by_scope(page: Page):
    """Without a configuration "available" only means that accepted, scoped evidence exists for at least one
    configuration — the chain pages must not say it is valid for a particular one (docs/21 §21.5.1)."""
    login(page, "ines", PW)
    page.goto("/p/NIM/chains")
    hint = page.get_by_test_id("evidence-scope-hint")
    expect(hint).to_be_visible()
    expect(hint).to_contain_text("Keine Konfiguration gewählt")
    expect(hint).to_contain_text("für mindestens eine Konfiguration")
    expect(page.get_by_test_id("chain-evidence-FC-1")).to_have_text("Nachweis vorhanden – für mindestens eine Konfiguration")
    expect(page.get_by_test_id("chain-evidence-FC-1")).to_have_attribute("data-status", "available")
    expect(page.get_by_test_id("chain-evidence-FC-3")).to_have_text("In Arbeit")  # the other statuses claim no validity
    page.get_by_test_id("chain-evidence-FC-1").hover()
    expect(page.get_by_role("tooltip")).to_contain_text("nicht zwingend für eine bestimmte")
    # with a configuration the wording is the old one and the hint is gone
    choose(page, "chains-variant", "Dunmore")
    expect(page.get_by_test_id("evidence-scope-hint")).to_have_count(0)
    expect(page.get_by_test_id("chain-evidence-FC-2")).to_have_text("Vorhanden")
    expect(page.get_by_test_id("chain-FC-2")).not_to_contain_text("mindestens eine")
    expect(page.get_by_test_id("chain-evidence-FC-1")).to_have_text("Neu nachweisen")

    page.goto("/p/NIM/chains/FC-1")
    expect(page.get_by_test_id("evidence-scope-hint")).to_be_visible()
    expect(page.get_by_test_id("chain-kpi-evidence")).to_contain_text("Nachweis für mindestens eine Konfiguration")
    expect(page.get_by_test_id("chain-kpi-evidence")).not_to_contain_text("Nachweise vorhanden")
    expect(page.get_by_test_id("chain-rollup-evidence")).to_contain_text("Nachweis vorhanden")
    expect(page.get_by_test_id("node-evidence-CMP-1")).to_have_text("Nachweis vorhanden")
    page.get_by_test_id("chain-rollup-evidence").hover()
    expect(page.get_by_role("tooltip")).to_contain_text("Wählen Sie eine Konfiguration")
    choose(page, "chain-variant", "Dunmore")
    expect(page.get_by_test_id("evidence-scope-hint")).to_have_count(0)
    expect(page.get_by_test_id("chain-kpi-evidence")).to_contain_text("Nachweise vorhanden")
    expect(page.get_by_test_id("chain-kpi-evidence")).not_to_contain_text("mindestens eine")
    expect(page.get_by_test_id("node-evidence-CMP-1")).to_have_text("Vorhanden")
    expect(page.get_by_test_id("chain-rollup-evidence")).not_to_contain_text("Nachweis vorhanden")
    expect(page.get_by_test_id("gap-compliance_without_evidence-CMP-4")).to_contain_text("neu nachweisen")


def test_a_basis_that_changed_after_the_link_is_flagged(page: Page):
    """Evidence rests on a test case; when the test case changes after the link was made, the link is suspect, and
    the pages show it (`basis_suspect`)."""
    login(page, "mona", PW)
    created: list[str] = []

    def make(body: dict) -> str:
        resp = page.request.post("/api/v1/projects/NIM/items", data=body)
        assert resp.ok, resp.text()
        created.append(resp.json()["key"])
        return created[-1]

    def link(link_type: str, source: str, target: str) -> None:
        assert page.request.post("/api/v1/projects/NIM/links", data={"type": link_type, "source": source, "target": target}).ok

    tag = uuid.uuid4().hex[:4]
    try:
        tc = make({"type": "test_case", "title": f"UI-Test Prüfung {tag} (fictional)"})
        ev = make({"type": "compliance_evidence", "title": f"UI-Test Nachweis auf Prüfung {tag} (fictional)", "applicability": "PRO"})
        link("demonstrates", ev, "CMP-4")
        link("based_on", ev, tc)
        open_evidence(page, DUNMORE)
        expect(page.get_by_test_id(f"evidence-basis-suspect-{ev}")).to_have_count(0)  # nothing changed yet
        assert page.request.patch(f"/api/v1/projects/NIM/items/{tc}", data={"title": f"UI-Test Prüfung {tag} geändert (fictional)"}).ok
        open_evidence(page, DUNMORE)
        badge = page.get_by_test_id("ev-row-CMP-4").get_by_test_id(f"evidence-basis-suspect-{ev}")
        expect(badge).to_have_text("Grundlage geändert")
        page.get_by_test_id(f"evidence-basis-suspect-{ev}").hover()
        expect(page.get_by_role("tooltip")).to_contain_text("auf dem dieser Nachweis beruht")
        # the chain that contains CMP-4 shows the evidence node with the same mark
        page.goto(f"/p/NIM/chains/FC-1?variant={DUNMORE}")
        expect(page.get_by_test_id(f"node-basis-suspect-{ev}")).to_have_text("Grundlage geändert")
        # the evidence that rests on nothing that changed carries no mark
        expect(page.get_by_test_id("node-basis-suspect-EV-3")).to_have_count(0)
    finally:
        for key in reversed(created):
            assert page.request.delete(f"/api/v1/projects/NIM/items/{key}").ok
    open_evidence(page, DUNMORE)
    expect(page.get_by_test_id("evidence-basis-suspect-" + ev)).to_have_count(0)
    expect_tiles(page, CONFIGURATIONS[DUNMORE][1])


def test_a_configuration_that_violates_the_feature_model_is_marked_everywhere(page: Page):
    login(page, "mona", PW)
    # the demo data has none: no mark anywhere, no warning above the matrix
    page.goto("/p/NIM/evidence")
    expect(page.get_by_test_id("ev-overview")).to_be_visible()
    expect(page.locator('[data-testid^="ev-config-invalid-"]')).to_have_count(0)
    page.goto("/p/NIM/shelf")
    expect(page.get_by_test_id("shelf-matrix")).to_be_visible()
    expect(page.get_by_test_id("shelf-invalid")).to_have_count(0)
    resp = page.request.post("/api/v1/projects/NIM/items", data={"type": "variant", "title": "UI-Test Konfiguration ohne Plattform (fictional)",
                                                                  "fields": {"selection": ["OUTDOOR"]}})
    assert resp.ok, resp.text()
    key = resp.json()["key"]
    try:
        page.goto("/p/NIM/shelf")
        expect(page.get_by_test_id("shelf-invalid")).to_contain_text("1 der 8 gespeicherten Konfigurationen verletzen das Merkmalmodell")
        expect(page.get_by_test_id("shelf-matrix")).to_be_visible()  # the matrix is there all the same
        page.goto("/p/NIM/evidence")
        expect(page.get_by_test_id(f"ev-config-invalid-{key}")).to_have_text("ungültig")
        expect(page.locator('[data-testid^="ev-config-invalid-"]')).to_have_count(1)  # only the broken one
        page.get_by_test_id("ev-variant").click()
        expect(page.get_by_role("option", name=re.compile("ungültig"))).to_have_count(1)
        page.keyboard.press("Escape")
        # the evidence page computes it all the same and lists the violations
        open_evidence(page, key)
        expect(page.get_by_test_id("ev-errors")).to_contain_text("OUTDOOR")
        expect(tile(page, "requirements")).to_have_text(re.compile(r"^\d+$"))
        # and so do the chain pages, which have a list of errors of their own
        page.goto(f"/p/NIM/chains?variant={key}")
        expect(page.get_by_test_id("chains-errors")).to_contain_text("OUTDOOR")
        expect(page.get_by_test_id("chains-errors")).to_contain_text("Ungültige Konfiguration")
        expect(page.get_by_test_id("chain-FC-1")).to_be_visible()
        page.goto(f"/p/NIM/chains/FC-1?variant={key}")
        expect(page.get_by_test_id("chain-errors")).to_contain_text("OUTDOOR")
        expect(page.get_by_test_id("chain-graph")).to_be_visible()
        page.get_by_test_id("chain-variant").click()
        expect(page.get_by_role("option", name=re.compile("ungültig"))).to_have_count(1)
        page.keyboard.press("Escape")
        # a valid configuration shows no list of errors
        page.goto(f"/p/NIM/chains?variant={DUNMORE}")
        expect(page.get_by_test_id("chain-FC-1")).to_be_visible()
        expect(page.get_by_test_id("chains-errors")).to_have_count(0)
    finally:
        assert page.request.delete(f"/api/v1/projects/NIM/items/{key}").ok
    page.goto("/p/NIM/shelf")
    expect(page.get_by_test_id("shelf-matrix")).to_be_visible()
    expect(page.get_by_test_id("shelf-invalid")).to_have_count(0)


def test_an_obsolete_configuration_says_so(page: Page, browser: Browser):
    """The last test of the file: a released configuration cannot be deleted, only made obsolete — so this one leaves an
    obsolete configuration behind (it is in no list and counts nowhere)."""
    login(page, "mona", PW)
    resp = page.request.post("/api/v1/projects/NIM/items", data={
        "type": "variant", "title": "UI-Test Konfiguration auslaufend (fictional)",
        "fields": {"selection": ["PLATFORM", "PRO", "MARKET", "EU", "OPTIONS", "HUMIDITY"]}})
    assert resp.ok, resp.text()
    key = resp.json()["key"]
    assert page.request.post(f"/api/v1/projects/NIM/items/{key}/transitions/freeze", data={}).ok
    requested = page.request.post(f"/api/v1/projects/NIM/items/{key}/transitions/release", data={})
    assert requested.ok and requested.json()["status"] == "approval_requested", requested.text()
    reviewer_ctx = browser.new_context(base_url=BASE_URL)
    try:
        reviewer = reviewer_ctx.new_page()
        login(reviewer, "vera", PW)  # four eyes: a second person approves with a signature
        voted = reviewer.request.post(f"/api/v1/projects/NIM/approvals/{requested.json()['request_id']}/vote",
                                      data={"decision": "approve", "password": PW})
        assert voted.ok and voted.json()["state"] == "released", voted.text()
    finally:
        reviewer_ctx.close()
    assert page.request.post(f"/api/v1/projects/NIM/items/{key}/transitions/make_obsolete",
                             data={"comment": "UI-Test: ausgelaufen"}).ok
    # it is in no list of configurations ...
    page.goto("/p/NIM/evidence")
    expect(page.get_by_test_id("ev-overview")).to_be_visible()
    expect(page.locator('[data-testid^="ev-config-VAR-"]')).to_have_count(len(CONFIGURATIONS))
    expect(page.get_by_test_id(f"ev-config-{key}")).to_have_count(0)
    # ... but it can still be asked for, and every page says that it is obsolete
    page.goto(f"/p/NIM/evidence?variant={key}")
    expect(page.get_by_test_id("ev-obsolete")).to_contain_text("obsolet")
    expect(page.get_by_test_id("ev-obsolete")).to_contain_text("UI-Test Konfiguration auslaufend")
    expect(page.get_by_test_id("ev-table")).to_be_visible()
    page.goto(f"/p/NIM/chains?variant={key}")
    expect(page.get_by_test_id("chains-obsolete")).to_contain_text("obsolet")
    page.goto(f"/p/NIM/chains/FC-1?variant={key}")
    expect(page.get_by_test_id("chain-obsolete")).to_contain_text("obsolet")
    # a configuration that is not obsolete has no such line
    page.goto(f"/p/NIM/chains/FC-1?variant={DUNMORE}")
    expect(page.get_by_test_id("chain-graph")).to_be_visible()
    expect(page.get_by_test_id("chain-obsolete")).to_have_count(0)
    # the shelf does not count it
    page.goto("/p/NIM/shelf")
    expect(page.get_by_test_id("shelf-summary")).to_contain_text("7 gespeicherte Konfigurationen")
