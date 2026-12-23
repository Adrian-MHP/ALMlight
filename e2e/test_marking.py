"""Information classification in the browser: a manager marks a project, the banner shows on top and at the bottom of
its pages, the document export says which marking the file will carry and the downloaded file carries it. The data is
built through the API; the project is the test's own."""

import json
import uuid
import zipfile

from playwright.sync_api import Page, expect

from conftest import ADMIN_PASSWORD, choose, login, shot


def make_project(page: Page) -> str:
    key = "MK" + uuid.uuid4().hex[:6].upper()
    created = page.request.post("/api/v1/projects", data={"key": key, "name": "Marking test", "template": "systems_engineering"})
    assert created.ok, created.text()
    spec = page.request.post(f"/api/v1/projects/{key}/items", data={"type": "specification", "title": "Marked specification"})
    assert spec.ok, spec.text()
    return key


def test_a_manager_marks_the_project_and_the_banner_and_the_export_show_it(page: Page):
    login(page, "admin", ADMIN_PASSWORD)
    key = make_project(page)

    page.goto(f"/p/{key}")
    expect(page.get_by_test_id("marking-banner-top")).to_have_count(0)  # unmarked: nothing is shown

    page.goto(f"/p/{key}/settings")
    page.get_by_test_id("tab-model").click()
    expect(page.get_by_test_id("marking-note")).to_contain_text("Labelling, not access control")
    choose(page, "marking-select", "Confidential")
    expect(page.get_by_text("Marking updated")).to_be_visible()

    page.goto(f"/p/{key}/items")
    top, bottom = page.get_by_test_id("marking-banner-top"), page.get_by_test_id("marking-banner-bottom")
    expect(top).to_be_visible()
    expect(bottom).to_be_visible()
    expect(top).to_have_text("Confidential")
    expect(top).to_have_attribute("data-marking", "confidential")
    shot(page, "marking-banner")

    page.goto(f"/p/{key}/documents/SPEC-1")
    page.get_by_test_id("doc-export").click()
    page.get_by_test_id("export-pdf").click()
    expect(page.get_by_test_id("export-marking")).to_contain_text("Confidential")
    shot(page, "marking-export-dialog")
    with page.expect_download() as download:
        page.get_by_test_id("export-download").click()
    assert download.value.suggested_filename.startswith("CONFIDENTIAL_SPEC-1")
    with open(download.value.path(), "rb") as f:
        assert f.read(5) == b"%PDF-"

    # unmarked again: the banner goes and the export says nothing
    page.goto(f"/p/{key}/settings")
    page.get_by_test_id("tab-model").click()
    choose(page, "marking-select", "Not marked")
    expect(page.get_by_text("Marking updated")).to_be_visible()
    page.goto(f"/p/{key}/items")
    expect(page.get_by_test_id("marking-banner-top")).to_have_count(0)
    audit = page.request.get(f"/api/v1/projects/{key}/audit?action=export.marked").json()
    assert len(audit) == 1 and audit[0]["details"]["marking"] == "confidential"


# --- the name a download is saved under is the name the server gave it: the level prefix stays ---------------------


def make_marked_project(page: Page, level: str = "confidential") -> str:
    key = make_project(page)
    res = page.request.put(f"/api/v1/projects/{key}/marking", data={"marking": level})
    assert res.ok, res.text()
    return key


def make_element(page: Page, key: str, title: str, **fields) -> str:
    resp = page.request.post(f"/api/v1/projects/{key}/items", data={"type": "system_element", "title": title,
                                                                    "fields": fields})
    assert resp.ok, resp.text()
    return resp.json()["key"]


def test_the_erp_handover_download_keeps_the_level_prefix(page: Page):
    login(page, "admin", ADMIN_PASSWORD)
    key = make_marked_project(page)
    tag = uuid.uuid4().hex[:6]
    root = make_element(page, key, f"Handover machine {tag}", level="product")
    part = make_element(page, key, f"Handover part {tag}", level="component", part_number=f"PN-{tag}")
    link = page.request.post(f"/api/v1/projects/{key}/links", data={"type": "contains", "source": root, "target": part,
                                                                    "attributes": {"quantity": 2}})
    assert link.ok, link.text()

    page.goto(f"/p/{key}/connectors")
    page.get_by_test_id("erp-open").click()
    expect(page.get_by_test_id("erp-modal")).to_be_visible()
    page.get_by_test_id("erp-root").click()
    page.get_by_test_id("erp-root").fill(tag)
    page.get_by_role("option", name=root, exact=False).first.click()
    page.get_by_test_id("erp-released").uncheck()  # nothing is released here; the marking is what this test is about
    with page.expect_download() as download:
        page.get_by_test_id("erp-download").click()
    name = download.value.suggested_filename
    assert name.startswith("CONFIDENTIAL_") and name.endswith(".zip"), name
    with zipfile.ZipFile(download.value.path()) as zf:
        assert {"materials.csv", "bom.csv", "manifest.json"} <= set(zf.namelist())
    shot(page, "marking-erp-handover")
    audit = page.request.get(f"/api/v1/projects/{key}/audit?action=export.marked").json()
    assert [a["details"]["marking"] for a in audit] == ["confidential"]
    assert audit[0]["details"]["filename"] == name


def test_the_labels_download_keeps_the_level_prefix(page: Page):
    login(page, "admin", ADMIN_PASSWORD)
    key = make_marked_project(page, "internal")
    tag = uuid.uuid4().hex[:5]
    for n in range(2):
        make_element(page, key, f"Label {tag} {n}", level="component")
    page.goto(f"/p/{key}/items")
    page.get_by_test_id("items-search").fill(f"Label {tag}")
    expect(page.get_by_test_id("items-table").locator("tbody tr")).to_have_count(2)
    page.get_by_test_id("select-page").check()
    page.get_by_test_id("bulk-labels").click()
    expect(page.get_by_test_id("labels-dialog")).to_be_visible()
    with page.expect_download() as download:
        page.get_by_test_id("labels-print").click()
    name = download.value.suggested_filename
    assert name.startswith("INTERNAL_") and f"{key}-labels-" in name and name.endswith(".pdf"), name
    with open(download.value.path(), "rb") as f:
        assert f.read(5) == b"%PDF-"
    expect(page.locator(".mantine-Notification-root")).to_have_count(0)


def test_a_document_with_a_title_in_another_script_downloads_marked_and_without_an_error(page: Page):
    login(page, "admin", ADMIN_PASSWORD)
    key = make_marked_project(page)
    title = "Спецификация системы — Σύστημα"
    spec = page.request.post(f"/api/v1/projects/{key}/items", data={"type": "specification", "title": title})
    assert spec.ok, spec.text()
    spec_key = spec.json()["key"]
    req = page.request.post(f"/api/v1/projects/{key}/items", data={
        "type": "system_requirement", "title": "Μέγιστη θερμοκρασία", "parent": spec_key})
    assert req.ok, req.text()

    page.goto(f"/p/{key}/documents/{spec_key}")
    expect(page.get_by_text(title).first).to_be_visible()
    page.get_by_test_id("doc-export").click()
    page.get_by_test_id("export-pdf").click()
    expect(page.get_by_test_id("export-marking")).to_contain_text("Confidential")
    with page.expect_download() as download:
        page.get_by_test_id("export-download").click()
    name = download.value.suggested_filename
    assert name.startswith(f"CONFIDENTIAL_{spec_key}") and name.endswith(".pdf"), name
    with open(download.value.path(), "rb") as f:
        assert f.read(5) == b"%PDF-"
    expect(page.locator(".mantine-Notification-root")).to_have_count(0)


def test_a_collection_named_in_another_script_downloads_with_its_name_and_the_prefix(page: Page):
    login(page, "admin", ADMIN_PASSWORD)
    key = make_marked_project(page)
    name = "Έκδοση Релиз " + uuid.uuid4().hex[:4]
    made = page.request.post(f"/api/v1/projects/{key}/collections", data={"name": name})
    assert made.ok, made.text()
    added = page.request.post(f"/api/v1/projects/{key}/collections/{made.json()['id']}/documents",
                              data={"document": "SPEC-1"})
    assert added.ok, added.text()

    page.goto(f"/p/{key}/baselines")
    page.get_by_test_id("tab-collections").click()
    page.get_by_test_id(f"collection-{name}").click()
    detail = page.get_by_test_id("collection-detail")
    expect(detail).to_contain_text("SPEC-1")
    detail.get_by_role("button", name="Export").click()
    with page.expect_download() as download:
        page.get_by_role("menuitem", name="All documents as PDF (zip)").click()
    saved = download.value.suggested_filename
    assert saved.startswith(f"CONFIDENTIAL_{key}-") and saved.endswith(".zip"), saved
    assert "Έκδοση" in saved and "Релиз" in saved, saved  # the real name arrives, not a row of underscores
    with zipfile.ZipFile(download.value.path()) as zf:
        assert any(n.endswith(".pdf") for n in zf.namelist())
    expect(page.locator(".mantine-Notification-root")).to_have_count(0)
    audit = page.request.get(f"/api/v1/projects/{key}/audit?action=export.marked").json()
    assert [a["details"]["kind"] for a in audit] == ["collection.zip"]


def bind_marking_field(page: Page, key: str) -> None:
    """Give the requirement type a choice field with the model's levels and bind it, as a manager would."""
    cfg = page.request.get(f"/api/v1/projects/{key}/config").json()["config"]
    levels = [m["key"] for m in cfg["markings"]]
    for t in cfg["item_types"]:
        if t["key"] == "system_requirement":
            t["fields"].append({"key": "marking", "label": "Marking", "type": "enum",
                                "options": [{"key": k, "label": k} for k in levels]})
    cfg["semantics"]["marking_field"] = "marking"
    res = page.request.put(f"/api/v1/projects/{key}/config", data={"config": cfg})
    assert res.ok, res.text()


def edit_model_json(page: Page, key: str, edit) -> None:
    """Open the information model, the advanced JSON editor, apply ``edit`` to the model and press Validate & save."""
    cfg = page.request.get(f"/api/v1/projects/{key}/config").json()["config"]
    edit(cfg)
    page.goto(f"/p/{key}/settings")
    page.get_by_test_id("tab-model").click()
    page.get_by_role("button", name="Edit", exact=True).click()
    page.locator("textarea:visible").fill(json.dumps(cfg, ensure_ascii=False))
    page.get_by_role("button", name="Validate & save").click()


def test_a_level_still_in_use_cannot_be_dropped_from_the_model_and_the_user_is_told(page: Page):
    login(page, "admin", ADMIN_PASSWORD)
    key = make_project(page)
    bind_marking_field(page, key)
    item = page.request.post(f"/api/v1/projects/{key}/items", data={
        "type": "system_requirement", "title": "Marked requirement", "fields": {"marking": "internal"}})
    assert item.ok, item.text()
    before = page.request.get(f"/api/v1/projects/{key}/config").json()["version"]

    def drop_internal(cfg: dict) -> None:
        cfg["markings"] = [m for m in cfg["markings"] if m["key"] != "internal"]
        for t in cfg["item_types"]:
            for f in t["fields"]:
                if f["key"] == "marking":
                    f["options"] = [o for o in f["options"] if o["key"] != "internal"]

    edit_model_json(page, key, drop_internal)
    note = page.locator(".mantine-Notification-root")
    expect(note).to_contain_text("The configuration is not compatible with existing data")
    expect(note).to_contain_text("Marking level 'internal' is in use by items and cannot be removed")
    shot(page, "marking-level-in-use")
    assert page.request.get(f"/api/v1/projects/{key}/config").json()["version"] == before
    levels = [m["key"] for m in page.request.get(f"/api/v1/projects/{key}").json()["markings"]]
    assert "internal" in levels


def test_the_projects_own_level_cannot_be_dropped_from_the_model_and_the_user_is_told(page: Page):
    login(page, "admin", ADMIN_PASSWORD)
    key = make_marked_project(page, "confidential")
    before = page.request.get(f"/api/v1/projects/{key}/config").json()["version"]

    edit_model_json(page, key, lambda cfg: cfg.__setitem__(
        "markings", [m for m in cfg["markings"] if m["key"] != "confidential"]))
    expect(page.locator(".mantine-Notification-root")).to_contain_text(
        "Marking level 'confidential' is the project's marking and cannot be removed")
    assert page.request.get(f"/api/v1/projects/{key}/config").json()["version"] == before
    assert page.request.get(f"/api/v1/projects/{key}").json()["marking"] == "confidential"


def test_the_ea_write_back_download_keeps_the_level_prefix(page: Page):
    login(page, "admin", ADMIN_PASSWORD)
    key = make_marked_project(page)
    made = page.request.post(f"/api/v1/projects/{key}/items", data={
        "type": "system_requirement", "title": "Written back requirement"})
    assert made.ok, made.text()

    page.goto(f"/p/{key}/connectors")
    page.get_by_test_id("conn-ea-writeback").click()
    modal = page.get_by_test_id("conn-writeback")
    page.set_input_files("input[type=file]", "/samples/enterprise-architect/pressure-transmitter.qea")
    expect(page.get_by_test_id("wb-package")).to_be_visible()
    choose(page, "wb-package", "")
    with page.expect_download() as download:
        modal.get_by_test_id("wb-run").click()
    name = download.value.suggested_filename
    assert name.startswith("CONFIDENTIAL_") and name.endswith(".qea"), name
    audit = page.request.get(f"/api/v1/projects/{key}/audit?action=export.marked").json()
    assert [a["details"]["kind"] for a in audit] == ["ea.writeback"]
