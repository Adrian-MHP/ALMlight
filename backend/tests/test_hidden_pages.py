"""Pages a process template leaves out of the navigation (``hidden_pages``): the key is validated, the shipped templates
use it as intended, and hiding a page changes nothing in the API or the data behind it."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from almlight.modules.projects.metamodel import HIDEABLE_PAGES, available_templates


def test_the_master_template_hides_nothing(admin, project):
    assert available_templates()["systems_engineering"].hidden_pages == []
    assert admin.get(f"/projects/{project}/config")["config"]["hidden_pages"] == []


def test_the_function_oriented_template_hides_nothing_by_default(admin):
    template = available_templates()["function_oriented"]
    assert template.hidden_pages == []
    # the pages the function-oriented views are built on are pages that can be hidden by a customer template
    for page in ("evidence", "chains", "shelf", "traceability", "verification", "variants"):
        assert page in HIDEABLE_PAGES


def test_a_template_can_carry_hidden_pages_into_a_new_project(admin):
    from almlight.modules.projects.metamodel import ProjectTemplate

    base = available_templates()["function_oriented"].model_dump(by_alias=True)
    hidden = ["activity", "code", "connectors", "timeline", "boards", "timesheet"]
    trimmed = ProjectTemplate.model_validate({**base, "hidden_pages": hidden})
    assert trimmed.hidden_pages == hidden
    # a project made from the shipped template starts with every page offered
    admin.post("/projects", {"key": "HP1", "name": "Hidden pages", "template": "function_oriented"})
    assert admin.get("/projects/HP1/config")["config"]["hidden_pages"] == []
    cfg = admin.get("/projects/HP1/config")["config"]
    cfg["hidden_pages"] = hidden
    admin.put("/projects/HP1/config", {"config": cfg})
    assert admin.get("/projects/HP1/config")["config"]["hidden_pages"] == hidden


def test_a_manager_hides_and_shows_pages_again(admin, project):
    cfg = admin.get(f"/projects/{project}/config")["config"]
    cfg["hidden_pages"] = ["timesheet", "boards"]
    admin.put(f"/projects/{project}/config", {"config": cfg})
    assert admin.get(f"/projects/{project}/config")["config"]["hidden_pages"] == ["timesheet", "boards"]
    cfg["hidden_pages"] = []
    admin.put(f"/projects/{project}/config", {"config": cfg})
    assert admin.get(f"/projects/{project}/config")["config"]["hidden_pages"] == []


@pytest.mark.parametrize("pages", [["settings"], [""], ["items"], ["no_such_page"], ["boards", "boards"],
                                   ["Boards"]])
def test_pages_that_cannot_be_hidden_are_refused(admin, project, pages):
    cfg = admin.get(f"/projects/{project}/config")["config"]
    before = admin.get(f"/projects/{project}/config")["version"]
    cfg["hidden_pages"] = pages
    resp = admin.put(f"/projects/{project}/config", {"config": cfg}, expect=422)
    assert any(e["loc"][0] == "hidden_pages" for e in resp["error"]["details"]["errors"]), resp
    after = admin.get(f"/projects/{project}/config")
    assert after["version"] == before and after["config"]["hidden_pages"] == []


def test_the_dashboard_items_and_settings_are_never_hideable():
    assert not {"", "items", "settings"} & HIDEABLE_PAGES
    with pytest.raises(ValidationError):
        available_templates()["systems_engineering"].model_validate(
            {**available_templates()["systems_engineering"].model_dump(by_alias=True), "hidden_pages": ["settings"]})


def test_hiding_a_page_leaves_its_api_unchanged(admin, project):
    before = admin.get(f"/projects/{project}/timeline")
    cfg = admin.get(f"/projects/{project}/config")["config"]
    cfg["hidden_pages"] = ["timeline", "activity"]
    admin.put(f"/projects/{project}/config", {"config": cfg})
    assert admin.get(f"/projects/{project}/timeline") == before
    assert any(e["action"] == "project.config_changed" for e in admin.get(f"/projects/{project}/audit"))
