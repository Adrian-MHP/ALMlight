"""Cross-project links in the browser: a user who cannot read the other project sees "An item in project X" and
nothing of the far end (no key, no title); a user who reads both sees it in full (docs/04 4.4, docs/09 9.17)."""

import re
import uuid

from playwright.sync_api import Page, Playwright, expect

from conftest import ADMIN_PASSWORD, BASE_URL, login, shot

PASSWORD = "outsider-password-1"
REDACTED_ROW = re.compile(r"^link-.+-redacted$")  # a row of the Links tab whose far end is hidden
SECRET = "BSECRETTITLE"  # in the title of every item of project B: a leak shows as this word


def _ok(response):
    assert response.ok, f"{response.url} -> {response.status}: {response.text()[:300]}"
    return response.json()


def _item(admin, project: str, type_: str, title: str, fields: dict | None = None) -> dict:
    body = {"type": type_, "title": title}
    if fields:
        body["fields"] = fields
    return _ok(admin.post(f"/api/v1/projects/{project}/items", data=body))


def _link(admin, project: str, type_: str, source: str, target: str, **extra) -> dict:
    return _ok(admin.post(f"/api/v1/projects/{project}/links", data={"type": type_, "source": source,
                                                                      "target": target, **extra}))


def _world(playwright: Playwright) -> dict:
    """Projects A and B, a user who is a member of A only, and the links that cross between them."""
    suffix = uuid.uuid4().hex[:4].upper()
    a, b = f"CPA{suffix}", f"CPB{suffix}"
    admin = playwright.request.new_context(base_url=BASE_URL)
    _ok(admin.post("/api/v1/auth/login", data={"username": "admin", "password": ADMIN_PASSWORD}))
    for key, name in ((a, "Alpha"), (b, "Beta")):
        _ok(admin.post("/api/v1/projects", data={"key": key, "name": f"{name} {suffix}", "template": "systems_engineering"}))
    assert _ok(admin.get(f"/api/v1/projects/{b}"))["open_role"] is None  # nobody outside B reads B through an open role
    for type_ in ("stakeholder_requirement", "system_requirement", "test_case", "system_element"):
        for i in range(6):  # fillers: the keys of B's items differ from those of A's
            _item(admin, b, type_, f"{SECRET} filler {type_} {i}")
    w: dict = {"a": a, "b": b, "admin": admin}
    w["ra"] = _item(admin, a, "system_requirement", "Alpha requirement")
    w["el"] = _item(admin, a, "system_element", "Alpha product", {"level": "product"})
    w["srb"] = _item(admin, b, "stakeholder_requirement", f"{SECRET} stakeholder need")
    w["tb"] = _item(admin, b, "test_case", f"{SECRET} verifying test",
                    {"test_steps": [{"step": "s", "expected": "e"}]})
    w["mod"] = _item(admin, b, "system_element", f"{SECRET} gearbox module", {"level": "module"})
    _link(admin, b, "verifies", w["tb"]["key"], f"{a}:{w['ra']['key']}")  # B's test verifies A's requirement
    _link(admin, a, "derives_from", w["ra"]["key"], f"{b}:{w['srb']['key']}")  # A's requirement derives from B's need
    _link(admin, a, "contains", w["el"]["key"], f"{b}:{w['mod']['key']}", attributes={"quantity": 2})
    w["bkeys"] = [w[k]["key"] for k in ("srb", "tb", "mod")]
    assert not {w["ra"]["key"], w["el"]["key"]} & set(w["bkeys"])  # a key is told apart from the other project's
    user = _ok(admin.post("/api/v1/users", data={"username": f"ola{suffix.lower()}", "display_name": "Ola Outsider",
                                                  "password": PASSWORD}))
    _ok(admin.put(f"/api/v1/projects/{a}/members", data={"user_id": user["id"], "role": "contributor"}))
    w["user"] = f"ola{suffix.lower()}"
    return w


def _watch(page: Page) -> list[str]:
    problems: list[str] = []
    page.on("pageerror", lambda e: problems.append(f"pageerror: {e}"))
    page.on("console", lambda m: problems.append(f"console.{m.type}: {m.text}") if m.type == "error" else None)
    return problems


def _clean(page: Page, w: dict, problems: list[str], *, hidden: bool = True) -> None:
    """Nothing of project B's items on the page - neither title nor key - and nothing broken."""
    page.wait_for_load_state("networkidle")
    text = page.locator("body").inner_text()
    assert "undefined" not in text and "[object Object]" not in text and "null" not in text.split(), text[:400]
    if hidden:
        assert SECRET not in text, text[:600]
        for key in w["bkeys"]:
            assert not re.search(rf"(?<![A-Za-z0-9-]){re.escape(key)}(?![A-Za-z0-9-])", text), (key, text[:600])
    assert problems == [], problems


def test_user_without_access_to_the_other_project_sees_a_marker_not_the_item(page: Page, playwright: Playwright):
    w = _world(playwright)
    a, b, ra, el = w["a"], w["b"], w["ra"]["key"], w["el"]["key"]
    marker = f"An item in project {b}"
    problems = _watch(page)
    login(page, w["user"], PASSWORD)
    assert page.request.get(f"/api/v1/projects/{b}").status == 404  # B does not exist for her

    # Links tab: both far ends (the verifying test, the stakeholder need) are markers; the links stay
    page.goto(f"/p/{a}/items/{ra}?tab=links")
    expect(page.get_by_test_id(REDACTED_ROW)).to_have_count(2)
    expect(page.get_by_test_id("redacted-item")).to_have_count(2)
    expect(page.get_by_test_id("redacted-item").first).to_have_text(marker)
    # the link B's test owns cannot be removed from here; the one A's requirement owns can
    expect(page.get_by_test_id("link-verifies-redacted").get_by_test_id("remove-link")).to_have_count(0)
    expect(page.get_by_test_id("link-derives_from-redacted").get_by_test_id("remove-link")).to_have_count(1)
    _clean(page, w, problems)
    shot(page, "80-cross-project-redacted")

    # Verification tab: the hidden test counts as not run, shown with the marker
    page.goto(f"/p/{a}/items/{ra}?tab=verification")
    expect(page.get_by_test_id("redacted-item")).to_have_text(marker)
    expect(page.get_by_text("Not run", exact=True).first).to_be_visible()
    expect(page.get_by_text("Verified", exact=True)).to_have_count(0)
    _clean(page, w, problems)

    # Impact tab: the hidden verifying test is counted and shown as a marker
    page.goto(f"/p/{a}/items/{ra}?tab=impact")
    expect(page.get_by_test_id("impact-table").get_by_test_id("redacted-item").first).to_have_text(marker)
    _clean(page, w, problems)

    # the element that contains B's module: the structure tab shows the place of the module, not the module
    page.goto(f"/p/{a}/items/{el}?tab=structure")
    expect(page.get_by_test_id("tree-redacted")).to_have_count(1)
    expect(page.get_by_test_id("tree-redacted")).to_contain_text(marker)
    expect(page.get_by_test_id("tree-redacted")).to_contain_text("× 2")
    _clean(page, w, problems)
    page.goto(f"/p/{a}/structure?root={el}")
    expect(page.get_by_test_id("tree-redacted")).to_have_count(1)
    _clean(page, w, problems)

    # the change of B's need makes A's link suspect; editing A's requirement makes B's verifying link suspect
    admin = w["admin"]
    _ok(admin.patch(f"/api/v1/projects/{b}/items/{w['srb']['key']}", data={"title": f"{SECRET} stakeholder need, changed"}))
    _ok(admin.patch(f"/api/v1/projects/{a}/items/{ra}", data={"title": "Alpha requirement, changed"}))
    page.goto(f"/p/{a}/traceability?tab=suspects")
    table = page.get_by_test_id("suspects-table")
    expect(table).to_contain_text(ra)
    expect(table.get_by_test_id("redacted-item")).to_have_text(marker)
    _clean(page, w, problems)
    shot(page, "80-cross-project-redacted-suspects")
    page.goto(f"/p/{a}/items/{ra}?tab=links")
    expect(page.get_by_test_id(REDACTED_ROW)).to_have_count(2)
    expect(page.get_by_test_id(REDACTED_ROW).filter(has_text="suspect")).to_have_count(2)  # both links are suspect now
    # the outgoing row (A's own link) still offers confirm and remove; the incoming row (owned by B) offers neither
    outgoing, incoming = page.get_by_test_id("link-derives_from-redacted"), page.get_by_test_id("link-verifies-redacted")
    expect(outgoing.get_by_test_id("confirm-link")).to_have_count(1)
    expect(outgoing.get_by_test_id("remove-link")).to_have_count(1)
    expect(incoming.get_by_test_id("confirm-link")).to_have_count(0)
    expect(incoming.get_by_test_id("remove-link")).to_have_count(0)
    _clean(page, w, problems)
    page.goto(f"/p/{a}/items/{ra}?tab=verification")
    expect(page.get_by_test_id("redacted-item")).to_have_text(marker)
    _clean(page, w, problems)
    # confirming the outgoing link through the hidden row works and clears its suspect mark
    page.goto(f"/p/{a}/items/{ra}?tab=links")
    page.get_by_test_id("link-derives_from-redacted").get_by_test_id("confirm-link").click()
    expect(page.get_by_test_id("link-derives_from-redacted")).not_to_contain_text("suspect")
    expect(page.get_by_test_id("link-verifies-redacted")).to_contain_text("suspect")  # B's link is not ours to confirm
    _clean(page, w, problems)

    # the item preview (list of items, hover/side panel) and the activity feed name nothing of B either
    page.goto(f"/p/{a}/items")
    _clean(page, w, problems)
    page.goto(f"/p/{a}/activity")
    _clean(page, w, problems)
    w["admin"].dispose()


def test_member_of_both_projects_sees_the_other_end_in_full(page: Page, playwright: Playwright):
    w = _world(playwright)
    a, ra, tb, srb = w["a"], w["ra"]["key"], w["tb"], w["srb"]
    problems = _watch(page)
    login(page, "admin", ADMIN_PASSWORD)  # an administrator reads both projects
    page.goto(f"/p/{a}/items/{ra}?tab=links")
    expect(page.get_by_test_id("redacted-item")).to_have_count(0)
    expect(page.get_by_test_id(f"link-verifies-{tb['key']}")).to_contain_text(f"{SECRET} verifying test")
    expect(page.get_by_test_id(f"link-derives_from-{srb['key']}")).to_contain_text(f"{SECRET} stakeholder need")
    _clean(page, w, problems, hidden=False)
    page.goto(f"/p/{a}/items/{ra}?tab=verification")
    expect(page.get_by_text(f"{SECRET} verifying test")).to_be_visible()
    expect(page.get_by_test_id("redacted-item")).to_have_count(0)
    page.goto(f"/p/{a}/items/{ra}?tab=impact")
    expect(page.get_by_test_id("impact-table")).to_contain_text(f"{SECRET} verifying test")
    expect(page.get_by_test_id("redacted-item")).to_have_count(0)
    page.goto(f"/p/{a}/items/{w['el']['key']}?tab=structure")
    expect(page.get_by_test_id(f"tree-{w['mod']['key']}")).to_contain_text(f"{SECRET} gearbox module")
    expect(page.get_by_test_id("tree-redacted")).to_have_count(0)
    _ok(w["admin"].patch(f"/api/v1/projects/{w['b']}/items/{srb['key']}", data={"title": f"{SECRET} need, changed"}))
    page.goto(f"/p/{a}/traceability?tab=suspects")
    expect(page.get_by_test_id("suspects-table")).to_contain_text(srb["key"])
    expect(page.get_by_test_id("suspects-table")).to_contain_text(f"{SECRET} need, changed")
    expect(page.get_by_test_id("redacted-item")).to_have_count(0)
    _clean(page, w, problems, hidden=False)
    shot(page, "80-cross-project-full")
    w["admin"].dispose()


def test_redacted_marker_is_translated_to_german(page: Page, playwright: Playwright):
    w = _world(playwright)
    a, b, ra = w["a"], w["b"], w["ra"]["key"]
    problems = _watch(page)
    login(page, w["user"], PASSWORD)
    try:
        page.goto(f"/p/{a}/items/{ra}?tab=links")
        page.get_by_test_id("user-menu").click()
        page.get_by_test_id("lang-de").click()  # the page reloads in German
        expect(page.get_by_role("tab", name="Übersicht")).to_be_visible()
        page.goto(f"/p/{a}/items/{ra}?tab=links")
        expect(page.get_by_test_id("redacted-item").first).to_have_text(f"Ein Objekt in Projekt {b}")
        _clean(page, w, problems)
        page.goto(f"/p/{a}/items/{ra}?tab=verification")
        expect(page.get_by_test_id("redacted-item")).to_have_text(f"Ein Objekt in Projekt {b}")
        expect(page.get_by_text("Nicht ausgeführt", exact=True).first).to_be_visible()
        _clean(page, w, problems)
        shot(page, "80-cross-project-redacted-de")
    finally:
        page.request.put("/api/v1/auth/me/locale", data={"locale": None})
        w["admin"].dispose()
