"""Regression testing across runs and releases in the browser (ADR-0042): the test history of a test case, the "From
earlier runs" source of the add-cases dialog, adding test cases to several runs at once and the verification roll-up
of a plan. The demo project tells one story - "Full-scale range test" passes in the lab run, fails in the regression
run after a firmware change and passes again in the re-test run - and the tests read it by key and title, never by
position. Everything else is built through the API with a tag in the title."""

import re
import uuid

from playwright.sync_api import Page, Playwright, expect

from conftest import ADMIN_PASSWORD, BASE_URL, choose, login, shot

DEMO_PW = "demo1234"
API = "/api/v1/projects/DEMO"
LAB, REG2, REG3 = "Lab verification run 1", "Regression run 2 — firmware 1.4.0", "Regression run 3 — firmware 1.4.1 re-test"
RANGE, TEMP = "Full-scale range test", "Temperature cycle test"
SPRINT1, RELEASE1 = "Sprint 1 — core measurement", "Release 1.0 — pilot customers"


# --- helpers ---------------------------------------------------------------------------------------------------------

def _ok(response):
    assert response.ok, f"{response.url} -> {response.status}: {response.text()[:300]}"
    return response.json()


def _item(c, project: str, type_: str, title: str, fields: dict | None = None) -> dict:
    body = {"type": type_, "title": title}
    if fields:
        body["fields"] = fields
    return _ok(c.post(f"/api/v1/projects/{project}/items", data=body))


def _case(c, project: str, title: str) -> str:
    return _item(c, project, "test_case", title, {"test_level": "system", "test_steps": [{"step": "s", "expected": "e"}]})["key"]


def _run_with(c, project: str, title: str, results: dict[str, str], **fields) -> str:
    """A run holding the given cases with their results entered one after the other."""
    run = _item(c, project, "test_run", title, fields or None)["key"]
    if results:
        _ok(c.post(f"/api/v1/projects/{project}/test-runs/{run}/records", data={"test_cases": list(results)}))
        by_case = {r["test_case"]: r["id"] for r in _ok(c.get(f"/api/v1/projects/{project}/test-runs/{run}/records"))}
        for case, result in results.items():
            if result != "not_run":
                _ok(c.patch(f"/api/v1/projects/{project}/test-runs/{run}/records/{by_case[case]}", data={"result": result}))
    return run


def _records(page: Page, run: str) -> dict[str, dict]:
    return {r["test_case"]: r for r in _ok(page.request.get(f"{API}/test-runs/{run}/records"))}


def _story(page: Page) -> dict[str, str]:
    """Keys of the demo story by title: the three runs, the two test cases and the two plans."""
    runs = {i["title"]: i["key"] for i in _ok(page.request.get(f"{API}/items?type=test_run&limit=200"))["items"]}
    cases = {i["title"]: i["key"] for i in _ok(page.request.get(f"{API}/items?type=test_case&limit=200"))["items"]}
    plans = {p["title"]: p["key"] for p in _ok(page.request.get(f"{API}/plans"))["releases"]}
    return {"lab": runs[LAB], "reg2": runs[REG2], "reg3": runs[REG3], "range": cases[RANGE], "temp": cases[TEMP],
            "sprint": plans[SPRINT1], "release": plans[RELEASE1]}


def _row_order(page: Page, runs: list[str]) -> list[str]:
    ids = page.get_by_test_id("history-table").locator("[data-testid^=history-row-]").evaluate_all("els => els.map(e => e.dataset.testid)")
    return [i.removeprefix("history-row-") for i in ids if i.removeprefix("history-row-") in runs]


# --- the test history of a test case ---------------------------------------------------------------------------------

def test_history_of_a_case_that_passes_fails_and_passes_again(page: Page):
    login(page, "alex", DEMO_PW)
    s = _story(page)
    page.goto(f"/p/DEMO/items/{s['range']}")
    page.get_by_test_id("tab-test-history").click()
    expect(page).to_have_url(re.compile(r"tab=test-history"))
    table = page.get_by_test_id("history-table")
    expect(table.get_by_test_id(f"history-row-{s['reg2']}")).to_be_visible()

    # newest first: the re-test passes, the regression run failed, the lab run passed
    assert _row_order(page, [s["lab"], s["reg2"], s["reg3"]]) == [s["reg3"], s["reg2"], s["lab"]]
    expect(table.get_by_test_id(f"history-result-{s['reg3']}")).to_have_text("Passed")
    expect(table.get_by_test_id(f"history-result-{s['reg2']}")).to_have_text("Failed")
    expect(table.get_by_test_id(f"history-result-{s['lab']}")).to_have_text("Passed")
    failed = table.get_by_test_id(f"history-row-{s['reg2']}")
    expect(failed).to_contain_text("regression")  # the kind of run
    expect(failed).to_contain_text("FW 1.4.0")  # the build it ran against
    defect = failed.get_by_test_id(f"history-defect-{s['reg2']}")
    expect(defect).to_be_visible()
    assert re.search(r"/items/[A-Z]+-\d+$", defect.get_attribute("href") or "")  # a link to the defect
    expect(table.get_by_test_id(f"history-defect-{s['lab']}")).to_have_count(0)
    expect(page.get_by_test_id("history-last")).to_contain_text("Last failed")
    expect(page.get_by_test_id("history-last")).not_to_contain_text("Last failed: –")
    shot(page, "regression-test-history")

    # the result chips filter the rows and keep their own counts (the summary does not follow the result filter)
    records_before = page.get_by_test_id("history-records").inner_text()
    page.get_by_test_id("history-chip-failed").click()
    expect(table.get_by_test_id(f"history-row-{s['reg2']}")).to_be_visible()
    expect(table.get_by_test_id(f"history-row-{s['lab']}")).to_have_count(0)
    expect(table.get_by_test_id(f"history-row-{s['reg3']}")).to_have_count(0)
    expect(page.get_by_test_id("history-records")).to_have_text(records_before)
    page.get_by_test_id("history-chip-failed").click()
    expect(table.get_by_test_id(f"history-row-{s['lab']}")).to_be_visible()


def test_history_filters_by_release_and_its_sub_releases(page: Page):
    login(page, "alex", DEMO_PW)
    s = _story(page)
    page.goto(f"/p/DEMO/items/{s['range']}?tab=test-history")
    table = page.get_by_test_id("history-table")
    expect(table.get_by_test_id(f"history-row-{s['lab']}")).to_be_visible()
    # the lab run and the regression run are planned into sprint 1, the re-test run only into the release itself
    choose(page, "history-release", "Sprint 1")
    expect(table.get_by_test_id(f"history-row-{s['reg3']}")).to_have_count(0)
    expect(table.get_by_test_id(f"history-row-{s['reg2']}")).to_be_visible()
    expect(table.get_by_test_id(f"history-row-{s['lab']}")).to_be_visible()
    expect(table.get_by_test_id(f"history-release-{s['sprint']}").first).to_be_visible()
    choose(page, "history-release", "Release 1.0")
    expect(table.get_by_test_id(f"history-row-{s['reg3']}")).to_be_visible()
    expect(table.get_by_test_id(f"history-row-{s['lab']}")).to_be_visible()  # through its sub-release
    page.get_by_test_id("history-subreleases").uncheck()
    expect(table.get_by_test_id(f"history-row-{s['lab']}")).to_have_count(0)  # only what is planned into the release itself
    expect(table.get_by_test_id(f"history-row-{s['reg3']}")).to_be_visible()


def test_the_history_tab_exists_for_test_cases_only(page: Page):
    login(page, "alex", DEMO_PW)
    s = _story(page)
    page.goto(f"/p/DEMO/items/{s['lab']}")  # a test run
    expect(page.get_by_test_id("tab-records")).to_be_visible()
    expect(page.get_by_test_id("tab-test-history")).to_have_count(0)
    req = _ok(page.request.get(f"{API}/items?type=system_requirement&limit=1"))["items"][0]["key"]
    page.goto(f"/p/DEMO/items/{req}")
    expect(page.get_by_test_id("tab-history")).to_be_visible()
    expect(page.get_by_test_id("tab-test-history")).to_have_count(0)
    # a case that was never run says so
    tag = uuid.uuid4().hex[:6]
    fresh = _case(page.request, "DEMO", f"E2E history {tag} untested")
    page.goto(f"/p/DEMO/items/{fresh}?tab=test-history")
    expect(page.get_by_test_id("history-empty")).to_contain_text("not been recorded in any test run")
    expect(page.get_by_test_id("history-records")).to_have_text("0 record(s)")


def test_the_history_tab_is_german(page: Page):
    login(page, "alex", DEMO_PW)
    try:
        s = _story(page)
        page.goto(f"/p/DEMO/items/{s['range']}")
        page.get_by_test_id("user-menu").click()
        page.get_by_test_id("lang-de").click()  # the page reloads in German
        expect(page.get_by_test_id("tab-test-history")).to_have_text("Testhistorie")
        page.get_by_test_id("tab-test-history").click()
        expect(page.get_by_test_id("history-last")).to_contain_text("Zuletzt bestanden")
        expect(page.get_by_test_id(f"history-result-{s['reg2']}")).to_have_text("Fehlgeschlagen")
    finally:
        page.request.put("/api/v1/auth/me/locale", data={"locale": None})


# --- a release of a project the reader cannot read -------------------------------------------------------------------

SECRET = "BSECRETRELEASE"


def _world(playwright: Playwright) -> dict:
    """Projects A and B and a user who is a member of A only. A's run is planned into A's release and into a release
    of B; B's run is planned into A's release (so A's plan has something hidden to count)."""
    suffix = uuid.uuid4().hex[:4].upper()
    a, b = f"RGA{suffix}", f"RGB{suffix}"
    admin = playwright.request.new_context(base_url=BASE_URL)
    _ok(admin.post("/api/v1/auth/login", data={"username": "admin", "password": ADMIN_PASSWORD}))
    for key, name in ((a, "Alpha"), (b, "Beta")):
        _ok(admin.post("/api/v1/projects", data={"key": key, "name": f"{name} {suffix}", "template": "systems_engineering"}))
    for type_ in ("test_case", "test_run", "release"):  # fillers: the keys of B's items differ from A's
        for i in range(3):
            _item(admin, b, type_, f"{SECRET} filler {type_} {i}", {"test_steps": [{"step": "s", "expected": "e"}]} if type_ == "test_case" else None)
    w: dict = {"a": a, "b": b, "admin": admin}
    w["ta"] = _case(admin, a, "Alpha case")
    w["rel_a"] = _item(admin, a, "release", "Alpha release")["key"]
    w["rel_b"] = _item(admin, b, "release", f"{SECRET} release")["key"]
    w["tb"] = _case(admin, b, f"{SECRET} case")
    w["run_a"] = _run_with(admin, a, "Alpha run", {w["ta"]: "passed"})
    w["run_b"] = _run_with(admin, b, f"{SECRET} run", {w["tb"]: "passed"})
    for run, plan in ((w["run_a"], w["rel_a"]), (w["run_a"], f"{b}:{w['rel_b']}")):
        _ok(admin.post(f"/api/v1/projects/{a}/links", data={"type": "planned_in", "source": run, "target": plan}))
    _ok(admin.post(f"/api/v1/projects/{b}/links", data={"type": "planned_in", "source": w["run_b"], "target": f"{a}:{w['rel_a']}"}))
    user = _ok(admin.post("/api/v1/users", data={"username": f"rgo{suffix.lower()}", "display_name": "Ola Outsider",
                                                  "password": "outsider-password-1"}))
    _ok(admin.put(f"/api/v1/projects/{a}/members", data={"user_id": user["id"], "role": "contributor"}))
    w["user"] = f"rgo{suffix.lower()}"
    return w


def test_a_release_in_a_project_the_reader_cannot_read_is_a_marker(page: Page, playwright: Playwright):
    w = _world(playwright)
    a, b = w["a"], w["b"]
    login(page, w["user"], "outsider-password-1")
    page.goto(f"/p/{a}/items/{w['ta']}?tab=test-history")
    row = page.get_by_test_id("history-table").get_by_test_id(f"history-row-{w['run_a']}")
    expect(row).to_be_visible()
    expect(row.get_by_test_id(f"history-release-{w['rel_a']}")).to_be_visible()  # the project's own release is named
    expect(row.get_by_test_id("redacted-item")).to_have_text(f"An item in project {b}")  # the other one is only a marker
    expect(page.get_by_test_id("history-records")).to_have_text("1 record(s)")  # the row and the counts stay honest
    page.wait_for_load_state("networkidle")
    body = page.locator("body").inner_text()
    assert SECRET not in body, body[:500]
    assert not re.search(rf"(?<![A-Za-z0-9-]){re.escape(w['rel_b'])}(?![A-Za-z0-9-])", body), body[:500]
    shot(page, "regression-history-redacted")

    # someone who reads both projects sees the release in full
    page.context.clear_cookies()
    login(page, "admin", ADMIN_PASSWORD)
    page.goto(f"/p/{a}/items/{w['ta']}?tab=test-history")
    row = page.get_by_test_id("history-table").get_by_test_id(f"history-row-{w['run_a']}")
    expect(row.get_by_test_id(f"history-release-{w['rel_b']}")).to_contain_text(f"{b}:{w['rel_b']}")
    expect(row.get_by_test_id("redacted-item")).to_have_count(0)


def test_the_plan_counts_what_the_reader_cannot_read_as_not_run(page: Page, playwright: Playwright):
    w = _world(playwright)
    a = w["a"]
    login(page, w["user"], "outsider-password-1")
    page.goto(f"/p/{a}/plans?release={w['rel_a']}")
    card = page.get_by_test_id("plan-verification")
    expect(card).to_be_visible()
    expect(page.get_by_test_id("plan-verification-hidden")).to_contain_text("0 test case(s) / 1 run(s)")
    expect(card).not_to_have_attribute("data-status", "passed")  # never "verified" while something is hidden
    expect(card.get_by_test_id(f"plan-run-{w['run_b']}")).to_have_count(0)
    page.wait_for_load_state("networkidle")
    assert SECRET not in page.locator("body").inner_text()
    shot(page, "regression-plan-hidden")

    page.context.clear_cookies()
    login(page, "admin", ADMIN_PASSWORD)
    page.goto(f"/p/{a}/plans?release={w['rel_a']}")
    card = page.get_by_test_id("plan-verification")
    expect(card).to_have_attribute("data-status", "passed")
    expect(page.get_by_test_id("plan-verification-hidden")).to_have_count(0)
    expect(card.get_by_test_id(f"plan-run-{w['run_b']}")).to_contain_text(w["run_b"])  # the run of the other project, in full


# --- the plan's verification roll-up ---------------------------------------------------------------------------------

def test_plan_rollup_of_a_sprint_and_of_the_release(page: Page):
    login(page, "alex", DEMO_PW)
    s = _story(page)
    page.goto(f"/p/DEMO/plans?release={s['sprint']}")
    card = page.get_by_test_id("plan-verification")
    expect(card).to_be_visible()
    # sprint 1 still fails two cases: the range test failed in the regression run, the temperature test never passed
    expect(card).to_have_attribute("data-status", "failed")
    expect(card.get_by_test_id("plan-verification-status")).to_have_text("Failed")
    expect(card.get_by_test_id(f"plan-run-{s['lab']}")).to_be_visible()
    expect(card.get_by_test_id(f"plan-run-{s['reg2']}")).to_be_visible()
    expect(card.get_by_test_id(f"plan-run-{s['reg3']}")).to_have_count(0)  # planned into the release, not into the sprint
    failing = card.get_by_test_id("plan-verification-failing")
    expect(failing.get_by_test_id(f"plan-failing-{s['range']}")).to_be_visible()
    expect(failing.get_by_test_id(f"plan-failing-{s['temp']}")).to_be_visible()
    expect(failing.get_by_test_id(f"plan-failing-{s['range']}")).to_contain_text(s["reg2"])  # the run that decided it
    expect(page.get_by_test_id("plan-verification-hidden")).to_have_count(0)
    shot(page, "regression-plan-sprint")

    # the release as a whole has the range test green again: only the temperature test is left failing
    page.goto(f"/p/DEMO/plans?release={s['release']}")
    card = page.get_by_test_id("plan-verification")
    expect(card).to_have_attribute("data-status", "failed")
    expect(card.get_by_test_id(f"plan-run-{s['reg3']}")).to_be_visible()
    expect(card.get_by_test_id(f"plan-run-{s['lab']}")).to_be_visible()  # a run of the sub-plan counts in the release
    failing = card.get_by_test_id("plan-verification-failing")
    expect(failing.get_by_test_id(f"plan-failing-{s['temp']}")).to_be_visible()
    expect(failing.get_by_test_id(f"plan-failing-{s['range']}")).to_have_count(0)
    # the sub-plans show their own status
    child = page.get_by_test_id("child-plans").get_by_test_id(f"child-verification-{s['sprint']}")
    expect(child).to_contain_text("Failed")
    shot(page, "regression-plan-release")


def test_a_plan_without_anything_planned_shows_no_verification_figures(page: Page):
    login(page, "alex", DEMO_PW)
    tag = uuid.uuid4().hex[:6]
    rel = _item(page.request, "DEMO", "release", f"E2E rollup {tag} empty release")["key"]
    page.goto(f"/p/DEMO/plans?release={rel}")
    expect(page.get_by_test_id("plan-verification")).to_be_visible()
    expect(page.get_by_test_id("plan-verification-empty")).to_be_visible()
    expect(page.get_by_test_id("plan-verification-bar")).to_have_count(0)  # no bar and no percentage for nothing
    expect(page.get_by_test_id("plan-verification-failing")).to_have_count(0)
    expect(page.get_by_test_id("plan-verification-status")).to_contain_text("No tests")


# --- the "From earlier runs" source ----------------------------------------------------------------------------------

def _open_add_dialog(page: Page, run: str) -> None:
    page.goto(f"/p/DEMO/items/{run}?tab=records")
    page.get_by_test_id("add-cases").click()
    expect(page.get_by_test_id("add-cases-dialog")).to_be_visible()
    page.get_by_test_id("add-tab-runs").click()


def _pick_runs(page: Page, *keys: str) -> None:
    box = page.get_by_test_id("runs-select")
    for key in keys:
        box.click()
        box.fill(key)
        page.get_by_role("option", name=re.compile(rf"^{key} ")).first.click()
    page.keyboard.press("Escape")


def test_add_the_failed_cases_of_earlier_runs(page: Page):
    login(page, "max", DEMO_PW)
    tag = uuid.uuid4().hex[:6]
    c = page.request
    ok, bad, blocked = (_case(c, "DEMO", f"E2E {tag} {n}") for n in ("green", "red", "blocked"))
    earlier = _run_with(c, "DEMO", f"E2E {tag} earlier", {ok: "passed", bad: "failed", blocked: "blocked"})
    new_run = _item(c, "DEMO", "test_run", f"E2E {tag} re-test", {"run_kind": "regression"})["key"]

    _open_add_dialog(page, new_run)
    expect(page.get_by_test_id("add-preview")).to_be_disabled()  # nothing chosen yet
    expect(page.get_by_test_id("runs-result-failed")).to_have_attribute("aria-pressed", "true")  # the regression default
    expect(page.get_by_test_id("runs-result-blocked")).to_have_attribute("aria-pressed", "true")
    expect(page.get_by_test_id("runs-result-passed")).to_have_attribute("aria-pressed", "false")
    _pick_runs(page, earlier)
    page.get_by_test_id("add-preview").click()
    preview = page.get_by_test_id("preview-table")
    expect(preview.locator("[data-testid^=preview-row-]")).to_have_count(2)  # the passed case is not taken over
    expect(preview.get_by_test_id(f"preview-row-{ok}")).to_have_count(0)
    expect(preview.get_by_test_id(f"preview-origin-{bad}")).to_contain_text(earlier)
    expect(preview.get_by_test_id(f"preview-origin-{bad}")).to_contain_text("Failed")
    expect(preview.get_by_test_id(f"preview-origin-{blocked}")).to_contain_text("Blocked")
    expect(preview.get_by_test_id(f"preview-from-{earlier}")).to_be_visible()
    shot(page, "regression-add-from-runs-preview")
    assert _records(page, new_run) == {}  # a dry run writes nothing
    page.get_by_test_id("add-apply").click()
    expect(page.get_by_text("Added 2 test case(s)")).to_be_visible()

    records = _records(page, new_run)
    assert set(records) == {bad, blocked}
    assert all(r["source"] == "run" and r["origin"]["key"] == earlier and r["document"] is None for r in records.values())
    # the records tab names the run instead of an empty specification, and the overview lists it among the sources
    expect(page.get_by_test_id(f"source-{bad}")).to_have_attribute("data-source", "run")
    page.get_by_test_id(f"source-{bad}").hover()
    expect(page.get_by_text(f"From run {earlier}")).to_be_visible()
    page.get_by_role("tab", name="Overview").click()
    expect(page.get_by_test_id("run-sources")).to_contain_text(f"From run {earlier}")

    # without a result filter every case is taken over - the dialog says so; those already in the run stay as they are
    page.get_by_role("tab", name="Test records").click()
    page.get_by_test_id("add-cases").click()
    page.get_by_test_id("add-tab-runs").click()
    expect(page.get_by_test_id("runs-no-filter")).to_have_count(0)
    page.get_by_test_id("runs-result-failed").click()
    page.get_by_test_id("runs-result-blocked").click()
    expect(page.get_by_test_id("runs-no-filter")).to_be_visible()
    _pick_runs(page, earlier)
    page.get_by_test_id("add-preview").click()
    preview = page.get_by_test_id("preview-table")
    expect(preview.get_by_test_id("preview-count-already_in_run")).to_contain_text("2")
    expect(preview.get_by_test_id("preview-count-new")).to_contain_text("1")
    page.get_by_test_id("add-apply").click()
    expect(page.get_by_text("Added 1 test case(s)")).to_be_visible()
    assert set(_records(page, new_run)) == {ok, bad, blocked}


def test_the_run_source_follows_the_release_tree(page: Page):
    """Sprint 1 still has the range test failing; for the release as a whole it passed again in the re-test run."""
    login(page, "max", DEMO_PW)
    s = _story(page)
    tag = uuid.uuid4().hex[:6]
    run = _item(page.request, "DEMO", "test_run", f"E2E {tag} release re-test")["key"]
    _open_add_dialog(page, run)
    page.get_by_test_id("runs-mode").get_by_text("Runs of a release", exact=True).click()
    choose(page, "runs-release", "Sprint 1")
    page.get_by_test_id("add-preview").click()
    preview = page.get_by_test_id("preview-table")
    expect(preview.get_by_test_id(f"preview-row-{s['range']}")).to_be_visible()
    expect(preview.get_by_test_id(f"preview-row-{s['temp']}")).to_be_visible()
    expect(preview.get_by_test_id(f"preview-origin-{s['range']}")).to_contain_text(s["reg2"])  # where it failed

    choose(page, "runs-release", "Release 1.0")  # the later re-test run is part of this release
    expect(page.get_by_test_id("preview-table")).to_have_count(0)  # a changed selection clears the preview
    page.get_by_test_id("add-preview").click()
    preview = page.get_by_test_id("preview-table")
    expect(preview.get_by_test_id(f"preview-row-{s['temp']}")).to_be_visible()
    expect(preview.get_by_test_id(f"preview-row-{s['range']}")).to_have_count(0)
    assert _records(page, run) == {}  # only previewed


# --- adding test cases to several runs at once -----------------------------------------------------------------------

def test_assign_selected_test_cases_to_several_runs(page: Page):
    login(page, "max", DEMO_PW)
    tag = uuid.uuid4().hex[:6]
    c = page.request
    cases = [_case(c, "DEMO", f"E2E {tag} case {n}") for n in range(1, 4)]
    first = _item(c, "DEMO", "test_run", f"E2E {tag} first")["key"]
    other = _case(c, "DEMO", f"E2E {tag} other")  # a run needs a test case to be completed
    second = _run_with(c, "DEMO", f"E2E {tag} second", {other: "passed"})
    closed = _run_with(c, "DEMO", f"E2E {tag} closed", {cases[0]: "passed"})
    _ok(c.post(f"{API}/items/{closed}/transitions/start", data={}))
    _ok(c.post(f"{API}/items/{closed}/transitions/complete", data={}))

    page.goto("/p/DEMO/items?type=test_case")
    page.get_by_test_id("items-search").fill(f"E2E {tag} case")
    expect(page.get_by_test_id("items-table").locator("tbody tr")).to_have_count(3)
    page.get_by_test_id("select-page").check()
    expect(page.get_by_test_id("bulk-count")).to_have_text("3 selected")
    page.get_by_test_id("bulk-assign-runs").click()
    dialog = page.get_by_test_id("assign-dialog")
    expect(dialog.get_by_test_id("assign-preview-run")).to_be_disabled()  # no run chosen
    expect(dialog.get_by_test_id("assign-apply")).to_be_disabled()  # and nothing previewed
    box = dialog.get_by_test_id("assign-runs")
    box.click()
    for run in (first, second):
        box.fill(run)
        page.get_by_role("option", name=re.compile(rf"^{run} ")).first.click()
    box.fill(closed)
    expect(page.get_by_role("option", name=re.compile(rf"^{closed} "))).to_have_count(0)  # a completed run is not offered
    page.keyboard.press("Escape")
    dialog.get_by_test_id("assign-preview-run").click()
    expect(dialog.get_by_test_id(f"assign-row-{first}")).to_have_attribute("data-status", "added")
    expect(dialog.get_by_test_id("assign-count-added")).to_contain_text("6 test case(s)")
    expect(dialog.get_by_test_id("assign-count-refused")).to_have_count(0)
    shot(page, "regression-assign-preview")
    assert _records(page, first) == {} and set(_records(page, second)) == {other}  # a dry run writes nothing

    # one of the runs is completed by someone else meanwhile: the preview shows the refusal, the other run is still filled
    _ok(c.post(f"{API}/items/{second}/transitions/start", data={}))
    _ok(c.post(f"{API}/items/{second}/transitions/complete", data={}))
    dialog.get_by_test_id("assign-preview-run").click()
    expect(dialog.get_by_test_id(f"assign-row-{second}")).to_have_attribute("data-status", "refused")
    expect(dialog.get_by_test_id(f"assign-error-{second}")).to_be_visible()
    expect(dialog.get_by_test_id(f"assign-row-{first}")).to_have_attribute("data-status", "added")
    expect(dialog.get_by_test_id("assign-count-refused")).to_contain_text("1")
    shot(page, "regression-assign-refused")
    dialog.get_by_test_id("assign-apply").click()
    expect(page.get_by_text("Added 3 test case(s) to 1 run(s)")).to_be_visible()
    assert set(_records(page, first)) == set(cases)
    assert set(_records(page, second)) == {other}  # the refused run was left alone


def test_assigning_to_runs_is_offered_for_test_cases_only(page: Page):
    login(page, "max", DEMO_PW)
    tag = uuid.uuid4().hex[:6]
    _item(page.request, "DEMO", "system_requirement", f"E2E {tag} requirement")
    page.goto("/p/DEMO/items")
    page.get_by_test_id("items-search").fill(f"E2E {tag} requirement")
    expect(page.get_by_test_id("items-table").locator("tbody tr")).to_have_count(1)
    page.get_by_test_id("select-page").check()
    expect(page.get_by_test_id("bulk-bar")).to_be_visible()
    expect(page.get_by_test_id("bulk-edit")).to_be_visible()
    expect(page.get_by_test_id("bulk-assign-runs")).to_have_count(0)  # a requirement cannot be added to a run
    # the API refuses the same thing
    resp = page.request.post(f"{API}/test-runs/assign?dry_run=true", data={
        "runs": [_item(page.request, "DEMO", "test_run", f"E2E {tag} run")["key"]],
        "selection": {"source": "keys", "keys": [_ok(page.request.get(f"{API}/items?q=E2E {tag} requirement"))["items"][0]["key"]]}})
    assert resp.status == 422, resp.text()
