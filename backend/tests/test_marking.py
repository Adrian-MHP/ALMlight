"""Information classification (marking): labelling, not access control.

A project default marking, an optional marking per item through a bound choice field, the effective marking of an
export (the highest of the two), the stamps in every kind of file, and the audit of what was given out.
"""

from __future__ import annotations

import io
import json
import zipfile

import pytest
from conftest import new_item
from sqlalchemy import select, text

from almlight.modules.audit.models import AuditEntry

KEYS = ["public", "internal", "confidential", "strictly_confidential"]


def bind_field(admin, project, types=("system_requirement", "stakeholder_requirement", "test_case")):
    """Give the item types a choice field whose options are the marking levels and bind it."""
    cfg = admin.get(f"/projects/{project}/config")["config"]
    for t in cfg["item_types"]:
        if t["key"] in types:
            t["fields"].append({"key": "marking", "label": "Marking", "type": "enum",
                                "options": [{"key": k, "label": k} for k in KEYS]})
    cfg["semantics"]["marking_field"] = "marking"
    admin.put(f"/projects/{project}/config", cfg)


def set_marking(api, project, key, expect=200):
    return api.put(f"/projects/{project}/marking", {"marking": key}, expect=expect)


def marked_actions(admin, project, action="export.marked"):
    return admin.get(f"/projects/{project}/audit?action={action}&limit=200")


def fetch(api, url, method="GET", **kw):
    """The raw response (the Api helper turns a JSON file into its parsed content and hides the headers)."""
    return api.c.request(method, "/api/v1" + url, **kw)


def disposition_name(resp) -> str:
    return resp.headers["content-disposition"].split('filename="')[1].rstrip('"')


# --- the model ----------------------------------------------------------------------------------------------------


def test_the_shipped_template_has_the_four_levels_and_binds_nothing(admin, project):
    cfg = admin.get(f"/projects/{project}/config")["config"]
    assert [m["key"] for m in cfg["markings"]] == KEYS
    assert cfg["semantics"]["marking_field"] is None
    p = admin.get(f"/projects/{project}")
    assert p["marking"] is None and [m["key"] for m in p["markings"]] == KEYS
    assert p["marking_field"] is None
    assert {m["color"] for m in p["markings"]} <= {"gray", "blue", "teal", "green", "yellow", "orange", "red",
                                                   "grape", "violet", "dark"}


def test_a_project_without_markings_in_its_model_cannot_be_marked(admin):
    admin.post("/projects", {"key": "LN", "name": "Lean", "template": "lean_requirements"})
    p = admin.get("/projects/LN")
    assert p["markings"] == [] and p["marking"] is None
    res = set_marking(admin, "LN", "internal", expect=422)
    assert "no marking levels" in res["error"]["message"]
    assert set_marking(admin, "LN", None)["marking"] is None  # unmarked stays possible, nothing changes


@pytest.mark.parametrize("change,needle", [
    (lambda c: c["markings"].append({"key": "internal", "label": "Again", "color": "blue"}), "named twice"),
    (lambda c: c.__setitem__("markings", [{"key": f"l{i}", "label": f"L{i}", "color": "gray"} for i in range(11)]),
     "at most 10"),
    (lambda c: c["markings"][0].__setitem__("color", "hotpink"), "palette"),
    (lambda c: c["markings"][0].__setitem__("label", "x" * 41), "40"),
    (lambda c: c["markings"][0].__setitem__("label", "two\nlines"), "one line"),
    (lambda c: c["markings"][0].__setitem__("text", "y" * 121), "120"),
    (lambda c: c["markings"][0].__setitem__("key", "Not A Key"), "pattern"),
])
def test_invalid_levels_are_refused(admin, project, change, needle):
    cfg = admin.get(f"/projects/{project}/config")["config"]
    change(cfg)
    res = admin.put(f"/projects/{project}/config", cfg, expect=422)
    assert needle in json.dumps(res)


def test_the_marking_field_must_be_a_choice_field_with_level_options(admin, project):
    def attempt(field, expect=422):
        cfg = admin.get(f"/projects/{project}/config")["config"]
        for t in cfg["item_types"]:
            if t["key"] == "system_requirement":
                t["fields"].append(field)
        cfg["semantics"]["marking_field"] = field["key"]
        return admin.put(f"/projects/{project}/config", cfg, expect=expect)

    res = attempt({"key": "marking", "label": "M", "type": "string"})  # not a choice field
    assert "plain choice field" in json.dumps(res)
    res = attempt({"key": "marking", "label": "M", "type": "multienum", "options": [{"key": "internal", "label": "I"}]})
    assert "plain choice field" in json.dumps(res)
    res = attempt({"key": "marking", "label": "M", "type": "enum",
                   "options": [{"key": "internal", "label": "I"}, {"key": "secretish", "label": "S"}]})
    assert "not marking levels" in json.dumps(res)
    cfg = admin.get(f"/projects/{project}/config")["config"]
    cfg["semantics"]["marking_field"] = "nosuchfield"
    assert "no item type has a field" in json.dumps(admin.put(f"/projects/{project}/config", cfg, expect=422))
    cfg["markings"] = []
    cfg["semantics"]["marking_field"] = "priority"
    assert "needs the template's markings" in json.dumps(admin.put(f"/projects/{project}/config", cfg, expect=422))
    # a valid binding is accepted: only some of the levels as options is fine
    attempt({"key": "marking", "label": "M", "type": "enum", "options": [{"key": "internal", "label": "I"},
                                                                         {"key": "confidential", "label": "C"}]},
            expect=200)


# --- setting the project's marking ------------------------------------------------------------------------------------


def test_a_manager_sets_and_clears_the_project_marking_and_it_is_audited(team, project, admin):
    m = team["manager"]
    out = set_marking(m, project, "confidential")
    assert out["marking"] == "confidential"
    assert m.get(f"/projects/{project}")["marking"] == "confidential"
    rows = marked_actions(admin, project, "project.marking_changed")
    assert len(rows) == 1 and rows[0]["details"] == {"from": None, "to": "confidential"}
    assert rows[0]["actor"] == "mia"
    assert set_marking(m, project, "confidential")["marking"] == "confidential"  # unchanged: no second entry
    assert len(marked_actions(admin, project, "project.marking_changed")) == 1
    assert set_marking(m, project, None)["marking"] is None
    assert [r["details"]["to"] for r in marked_actions(admin, project, "project.marking_changed")] == [None,
                                                                                                      "confidential"]


def test_an_unknown_level_is_refused_with_422(team, project):
    res = set_marking(team["manager"], project, "top_level", expect=422)
    assert "Unknown marking" in res["error"]["message"]
    assert res["error"]["details"]["markings"] == KEYS
    assert team["manager"].get(f"/projects/{project}")["marking"] is None
    team["manager"].put(f"/projects/{project}/marking", {}, expect=422)  # the key is required, null is explicit


def test_only_a_manager_may_change_the_marking_and_a_stranger_does_not_see_the_project(team, project, make_user,
                                                                                         admin):
    for role in ("contributor", "reviewer", "viewer"):
        set_marking(team[role], project, "internal", expect=403)
    outsider, _ = make_user()
    set_marking(outsider, project, "internal", expect=404)
    assert admin.get(f"/projects/{project}")["marking"] is None
    assert marked_actions(admin, project, "project.marking_changed") == []


def test_marking_is_labelling_it_changes_nobody_s_access(team, project, admin):
    set_marking(admin, project, "strictly_confidential")
    v = team["viewer"]
    assert v.get(f"/projects/{project}")["role"] == "viewer"
    v.get(f"/projects/{project}/items")  # still readable
    v.get(f"/projects/{project}/export.csv")  # still exportable by a viewer (stamped)


def test_a_level_in_use_cannot_leave_the_model(admin, team, project):
    bind_field(admin, project)
    set_marking(team["manager"], project, "confidential")
    cfg = admin.get(f"/projects/{project}/config")["config"]
    cfg["markings"] = [m for m in cfg["markings"] if m["key"] != "confidential"]
    cfg["semantics"]["marking_field"] = None
    res = admin.put(f"/projects/{project}/config", cfg, expect=409)
    assert "is the project's marking" in json.dumps(res)
    set_marking(team["manager"], project, None)
    new_item(team["contributor"], project, "system_requirement", "R", fields={"marking": "strictly_confidential"})
    cfg = admin.get(f"/projects/{project}/config")["config"]
    cfg["markings"] = [m for m in cfg["markings"] if m["key"] != "strictly_confidential"]
    for t in cfg["item_types"]:
        t["fields"] = [f for f in t["fields"] if f["key"] != "marking"]
    cfg["semantics"]["marking_field"] = None
    res = admin.put(f"/projects/{project}/config", cfg, expect=409)
    assert "'strictly_confidential' is in use by items" in json.dumps(res)
    assert "cannot be unbound" in json.dumps(res)
    # the model is unchanged, and an unused level can go
    cfg = admin.get(f"/projects/{project}/config")["config"]
    assert [m["key"] for m in cfg["markings"]] == KEYS
    cfg["markings"] = [m for m in cfg["markings"] if m["key"] != "public"]
    for t in cfg["item_types"]:  # the field's options must stay levels of the model
        for f in t["fields"]:
            if f["key"] == "marking":
                f["options"] = [o for o in f["options"] if o["key"] != "public"]
    admin.put(f"/projects/{project}/config", cfg)


def test_a_level_that_only_an_old_version_holds_is_still_in_use(admin, team, project):
    bind_field(admin, project)
    c = team["contributor"]
    item = new_item(c, project, "system_requirement", "R", fields={"marking": "confidential"})
    c.patch(f"/projects/{project}/items/{item['key']}", {"fields": {"marking": "internal"}})
    cfg = admin.get(f"/projects/{project}/config")["config"]
    cfg["markings"] = [m for m in cfg["markings"] if m["key"] != "confidential"]
    for t in cfg["item_types"]:
        for f in t["fields"]:
            if f["key"] == "marking":
                f["options"] = [o for o in f["options"] if o["key"] != "confidential"]
    res = admin.put(f"/projects/{project}/config", cfg, expect=409)
    assert "'confidential' is in use by items" in json.dumps(res)


def test_template_updates_offer_the_levels_to_a_project_that_has_none(admin, project, db):
    from almlight.modules.projects.models import Project

    p = db.execute(select(Project).where(Project.key == project)).scalar_one()
    cfg = dict(p.config)
    cfg.pop("markings")
    p.config = cfg
    p.config_version += 1
    db.commit()
    diff = admin.get(f"/projects/{project}/template-updates")
    assert diff["markings"] == [{"count": 4}] and diff["count"] >= 1
    admin.post(f"/projects/{project}/template-updates", {})
    assert [m["key"] for m in admin.get(f"/projects/{project}")["markings"]] == KEYS
    assert admin.get(f"/projects/{project}/template-updates")["markings"] == []


# --- an unmarked project exports as before -------------------------------------------------------------------------------


def test_unmarked_exports_carry_nothing_and_write_no_audit(team, project, admin):
    new_item(team["contributor"], project, "system_requirement", "R")
    for url in ("export.csv", "export.xlsx", "archive", "reqif"):
        r = fetch(admin, f"/projects/{project}/{url}")
        assert "x-ariadne-marking" not in r.headers
        assert disposition_name(r).startswith(project)
    assert marked_actions(admin, project) == []


# --- marked exports ----------------------------------------------------------------------------------------------------


def test_a_marked_project_stamps_the_item_exports_and_audits_them(team, project, admin):
    c = team["contributor"]
    new_item(c, project, "system_requirement", "R1")
    new_item(c, project, "system_requirement", "R2")
    set_marking(team["manager"], project, "internal")
    r = c.get(f"/projects/{project}/export.csv")
    assert r.headers["x-ariadne-marking"] == "internal"
    assert disposition_name(r).startswith("INTERNAL_PX-") and disposition_name(r).endswith(".csv")
    assert b"internal" not in r.content.lower().replace(b"internal_", b"")  # not in a CSV cell
    rows = marked_actions(admin, project)
    assert len(rows) == 1
    d = rows[0]["details"]
    assert (d["kind"], d["marking"], d["items"], d["from_items"]) == ("items.csv", "internal", 2, False)
    assert rows[0]["actor"] == "carla"
    assert "marked Internal (2 items)" in rows[0]["summary"]
    r = c.get(f"/projects/{project}/export.xlsx")
    assert r.headers["x-ariadne-marking"] == "internal" and disposition_name(r).startswith("INTERNAL_")
    from openpyxl import load_workbook

    wb = load_workbook(io.BytesIO(r.content))
    ws = wb.active
    assert ws.oddHeader.center.text == "Internal" and ws.oddFooter.center.text == "Internal"
    assert wb.properties.category == "Internal"
    assert all("Internal" not in str(c.value) for row in ws.iter_rows() for c in row)  # never in a cell
    assert len(marked_actions(admin, project)) == 2


def test_an_item_marked_above_the_project_raises_the_marking_of_the_export(team, project, admin):
    bind_field(admin, project)
    c = team["contributor"]
    new_item(c, project, "system_requirement", "Plain")
    high = new_item(c, project, "stakeholder_requirement", "Marked high", fields={"marking": "strictly_confidential"})
    set_marking(team["manager"], project, "internal")
    r = c.get(f"/projects/{project}/export.csv")
    assert r.headers["x-ariadne-marking"] == "strictly_confidential"
    assert disposition_name(r).startswith("STRICTLY-CONFIDENTIAL_")
    assert marked_actions(admin, project)[0]["details"]["from_items"] is True
    # an export that leaves the item out stays at the project's marking
    r = c.get(f"/projects/{project}/export.csv?type=system_requirement")
    assert r.headers["x-ariadne-marking"] == "internal"
    # an item marked *below* the project's marking does not lower it
    c.patch(f"/projects/{project}/items/{high['key']}", {"fields": {"marking": "public"}})
    assert c.get(f"/projects/{project}/export.csv").headers["x-ariadne-marking"] == "internal"
    # an unmarked project: the item alone marks the export
    set_marking(team["manager"], project, None)
    c.patch(f"/projects/{project}/items/{high['key']}", {"fields": {"marking": "confidential"}})
    assert c.get(f"/projects/{project}/export.csv").headers["x-ariadne-marking"] == "confidential"
    assert "x-ariadne-marking" not in c.get(f"/projects/{project}/export.csv?type=system_requirement").headers


def test_the_highest_marking_is_one_aggregate_not_a_row_per_item(team, project, admin, db):
    from almlight.modules.projects import marking
    from almlight.modules.projects.models import Project

    bind_field(admin, project)
    c = team["contributor"]
    ids = [new_item(c, project, "system_requirement", f"R{i}", fields={"marking": "internal"})["id"]
           for i in range(3)]
    top = new_item(c, project, "stakeholder_requirement", "T", fields={"marking": "confidential"})
    p = db.execute(select(Project).where(Project.key == project)).scalar_one()
    import uuid

    assert marking.highest_item_key(db, p) == "confidential"
    assert marking.highest_item_key(db, p, ids=[uuid.UUID(i) for i in ids]) == "internal"
    assert marking.highest_item_key(db, p, ids=[]) is None
    assert marking.highest_item_key(db, p, type_keys=["system_requirement"]) == "internal"
    big = [uuid.UUID(i) for i in ids] + [uuid.UUID(top["id"])] + [uuid.uuid4() for _ in range(marking.ID_CHUNK + 5)]
    assert marking.highest_item_key(db, p, ids=big) == "confidential"  # more than one chunk of ids


def test_a_csv_with_a_marked_file_name_re_imports(team, project, admin):
    c = team["contributor"]
    new_item(c, project, "system_requirement", "Round trip", description="<p>text</p>")
    set_marking(team["manager"], project, "confidential")
    r = c.get(f"/projects/{project}/export.csv")
    name = disposition_name(r)
    assert name.startswith("CONFIDENTIAL_") and name.endswith(".csv")
    res = c.post(f"/projects/{project}/import", files={"file": (name, io.BytesIO(r.content), "text/csv")},
                 data={"dry_run": "true"})
    assert not res.get("errors"), res
    assert res["dry_run"] is True
    # and the marked xlsx with its header and footer reads back as well
    x = c.get(f"/projects/{project}/export.xlsx")
    res = c.post(f"/projects/{project}/import", files={"file": (disposition_name(x), io.BytesIO(x.content),
                                                              "application/octet-stream")},
                 data={"dry_run": "true"})
    assert not res.get("errors"), res


def test_the_archive_carries_the_marking_in_its_manifest_and_an_import_keeps_it(team, project, admin):
    bind_field(admin, project)
    c = team["contributor"]
    new_item(c, project, "system_requirement", "R", fields={"marking": "confidential"})
    set_marking(team["manager"], project, "internal")
    r = fetch(admin, f"/projects/{project}/archive")
    assert r.headers["x-ariadne-marking"] == "confidential"
    data = json.loads(r.content)
    assert data["marking"]["key"] == "confidential" and data["project"]["marking"] == "internal"
    admin.post("/projects/import-archive", files={"file": ("a.json", io.BytesIO(r.content), "application/json")},
               data={"key": "CP"})
    assert admin.get("/projects/CP")["marking"] == "internal"  # an import does not shed the label
    data["project"]["marking"] = "no_such_level"  # an unknown level in a file is dropped, not trusted
    admin.post("/projects/import-archive", files={"file": ("b.json", io.BytesIO(json.dumps(data).encode()),
                                                           "application/json")}, data={"key": "CQ"})
    assert admin.get("/projects/CQ")["marking"] is None


def test_the_archive_marking_counts_older_versions(team, project, admin):
    bind_field(admin, project)
    c = team["contributor"]
    item = new_item(c, project, "system_requirement", "R", fields={"marking": "strictly_confidential"})
    c.patch(f"/projects/{project}/items/{item['key']}", {"fields": {"marking": "public"}})
    assert fetch(admin, f"/projects/{project}/archive").headers["x-ariadne-marking"] == "strictly_confidential"
    # the item's head value counts for the item list; the archive also looks at its history
    assert fetch(admin, f"/projects/{project}/export.csv").headers["x-ariadne-marking"] == "public"


def test_reqif_and_documents_carry_the_marking(team, project, admin, monkeypatch):
    c = team["contributor"]
    set_marking(team["manager"], project, "confidential")
    new_item(c, project, "system_requirement", "R")
    spec = new_item(c, project, "specification", "Spec")
    r = c.get(f"/projects/{project}/reqif")
    assert r.headers["x-ariadne-marking"] == "confidential"
    assert "<COMMENT>Confidential [confidential]</COMMENT>" in r.content.decode("utf-8")
    assert disposition_name(r).startswith("CONFIDENTIAL_")
    r = c.get(f"/projects/{project}/items/{spec['key']}/reqif")
    assert r.headers["x-ariadne-marking"] == "confidential"
    from almlight.modules.io import document_export

    seen = []
    real = document_export.marking_mod.draw_page_bands
    monkeypatch.setattr(document_export.marking_mod, "draw_page_bands",
                        lambda canvas, stamp, *a, **k: (seen.append(stamp.key), real(canvas, stamp, *a, **k)))
    r = c.get(f"/projects/{project}/items/{spec['key']}/export.pdf")
    assert r.headers["x-ariadne-marking"] == "confidential" and r.content[:4] == b"%PDF"
    assert set(seen) == {"confidential"} and disposition_name(r).startswith("CONFIDENTIAL_")
    r = c.get(f"/projects/{project}/items/{spec['key']}/export.docx")
    assert r.headers["x-ariadne-marking"] == "confidential"
    from docx import Document

    doc = Document(io.BytesIO(r.content))
    section = doc.sections[0]
    assert any(p.text == "Confidential" for p in section.header.paragraphs)
    assert any(p.text == "Confidential" for p in section.footer.paragraphs)
    assert doc.core_properties.category == "Confidential"
    kinds = [row["details"]["kind"] for row in marked_actions(admin, project)]
    assert {"reqif", "document.pdf", "document.docx"} <= set(kinds)


def test_a_document_snapshot_is_marked_by_the_values_it_shows(team, project, admin):
    """A baseline shows the version at that time: a marking lowered since then still marks the old content."""
    bind_field(admin, project, types=("system_requirement", "specification", "test_case"))
    c = team["contributor"]
    spec = new_item(c, project, "specification", "Spec")
    req = new_item(c, project, "system_requirement", "Req", fields={"marking": "confidential"})
    c.post(f"/projects/{project}/links", {"type": "contains", "source": spec["key"], "target": req["key"]})
    base = admin.post(f"/projects/{project}/baselines", {"name": "B1", "scope": spec["key"]}, expect=201)
    c.patch(f"/projects/{project}/items/{req['key']}", {"fields": {"marking": "public"}})
    live = c.get(f"/projects/{project}/items/{spec['key']}/export.pdf")
    assert live.headers["x-ariadne-marking"] == "public"  # what the live document shows today
    old = c.get(f"/projects/{project}/items/{spec['key']}/export.pdf?baseline={base['id']}")
    assert old.headers["x-ariadne-marking"] == "confidential"


def test_a_word_template_with_the_placeholder_gets_it_filled_and_one_without_gets_a_band(team, project, admin):
    from docx import Document

    c = team["contributor"]
    spec = new_item(c, project, "specification", "Spec")
    sample = admin.get(f"/projects/{project}/doc-templates/sample.docx")
    assert "{{marking}}" in "".join(p.text for p in Document(io.BytesIO(sample.content)).sections[0].header.paragraphs)
    up = admin.post(f"/projects/{project}/doc-templates", files={"file": ("t.docx", io.BytesIO(sample.content),
                    "application/vnd.openxmlformats-officedocument.wordprocessingml.document")}, data={"name": "T"},
                    expect=201)
    set_marking(team["manager"], project, "strictly_confidential")
    r = c.get(f"/projects/{project}/items/{spec['key']}/export.docx?template={up['id']}")
    header = Document(io.BytesIO(r.content)).sections[0].header
    texts = [p.text for p in header.paragraphs]
    assert "Strictly confidential - do not pass on" in texts and "{{marking}}" not in " ".join(texts)
    # unmarked: the placeholder is replaced by nothing, no placeholder text is left
    set_marking(team["manager"], project, None)
    r = c.get(f"/projects/{project}/items/{spec['key']}/export.docx?template={up['id']}")
    assert "{{marking}}" not in "".join(p.text for p in Document(io.BytesIO(r.content)).sections[0].header.paragraphs)


def test_a_german_export_names_the_level_in_german(team, project, admin):
    set_marking(team["manager"], project, "confidential")
    r = admin.get(f"/projects/{project}/reqif", headers={"Accept-Language": "de"})
    assert "<COMMENT>Vertraulich [confidential]</COMMENT>" in r.content.decode("utf-8")
    assert r.headers["x-ariadne-marking"] == "confidential"  # the header is the key, never a translation


def test_labels_carry_the_marking_of_each_item(team, project, admin, monkeypatch):
    from almlight.modules.io import labels

    bind_field(admin, project)
    c = team["contributor"]
    plain = new_item(c, project, "system_requirement", "Plain")
    high = new_item(c, project, "stakeholder_requirement", "High", fields={"marking": "confidential"})
    seen: list = []
    real = labels.render_pdf
    monkeypatch.setattr(labels, "render_pdf", lambda items, layout: (seen.extend(items), real(items, layout))[1])
    r = c.post(f"/projects/{project}/labels.pdf", {"keys": [plain["key"], high["key"]], "layout": "a4_3x8"})
    assert r.content[:4] == b"%PDF" and r.headers["x-ariadne-marking"] == "confidential"  # the sheet: its highest
    assert seen[0].stamp is None and seen[1].stamp.key == "confidential"  # each label: its own item
    set_marking(team["manager"], project, "internal")
    seen.clear()
    r = c.post(f"/projects/{project}/labels.pdf", {"keys": [plain["key"], high["key"]], "layout": "25x50"})
    assert r.headers["x-ariadne-marking"] == "confidential"
    assert [x.stamp.key for x in seen] == ["internal", "confidential"]
    assert disposition_name(r).startswith("CONFIDENTIAL_")


def test_attachments_stay_byte_identical_and_get_the_header_and_the_audit(team, project, admin):
    c = team["contributor"]
    item = new_item(c, project, "system_requirement", "With file")
    data = b"%PDF-1.4 evidence \x00\x01 bytes"
    c.post(f"/projects/{project}/items/{item['key']}/attachments",
           files={"file": ("ev.pdf", io.BytesIO(data), "application/pdf")})
    att = c.get(f"/projects/{project}/items/{item['key']}")["attachments"][0]
    url = f"/projects/{project}/items/{item['key']}/attachments/{att['id']}"
    plain = c.get(url)
    assert "x-ariadne-marking" not in plain.headers and marked_actions(admin, project) == []
    set_marking(team["manager"], project, "confidential")
    r = c.get(url)
    assert r.content == data and r.headers["x-ariadne-marking"] == "confidential"
    assert "ev.pdf" in r.headers["content-disposition"] and "CONFIDENTIAL" not in r.headers["content-disposition"]
    rows = marked_actions(admin, project)
    assert len(rows) == 1 and rows[0]["details"]["kind"] == "attachment"


def test_verification_exports_carry_the_marking(team, project, admin):
    c = team["contributor"]
    run = new_item(c, project, "test_run", "Run")
    tc = new_item(c, project, "test_case", "Case")
    c.post(f"/projects/{project}/test-runs/{run['key']}/selection?dry_run=false",
           {"source": "keys", "keys": [tc["key"]]})
    base = f"/projects/{project}/test-runs/{run['key']}"
    for tail in ("export.xlsx", "export.csv", "export.json", "export-junit", "export.pdf"):
        assert "x-ariadne-marking" not in fetch(c, f"{base}/{tail}").headers
    assert marked_actions(admin, project) == []
    set_marking(team["manager"], project, "internal")
    for tail in ("export.xlsx", "export.csv", "export.json", "export-junit", "export.pdf"):
        r = fetch(c, f"{base}/{tail}")
        assert r.headers["x-ariadne-marking"] == "internal", tail
        assert disposition_name(r).startswith("INTERNAL_"), tail
    assert json.loads(fetch(c, f"{base}/export.json").content)["marking"]["key"] == "internal"
    assert "marking" not in json.dumps(fetch(c, f"{base}/export.csv").content.decode("utf-8-sig").splitlines()[0])
    from openpyxl import load_workbook

    wb = load_workbook(io.BytesIO(fetch(c, f"{base}/export.xlsx").content))
    assert wb["Records"].oddHeader.center.text == "Internal" and wb.properties.category == "Internal"
    for tail in ("export.xlsx", "export.csv", "export.json"):  # a marked run file still goes back in
        r = fetch(c, f"{base}/{tail}")
        res = c.post(f"{base}/import-results", files={"file": (disposition_name(r), io.BytesIO(r.content),
                                                              "application/octet-stream")}, data={"dry_run": "true"})
        assert res["dry_run"] is True, tail
    for tail in ("xlsx", "csv", "json"):
        r = fetch(c, f"/projects/{project}/test-cases/export.{tail}")
        assert r.headers["x-ariadne-marking"] == "internal" and disposition_name(r).startswith("INTERNAL_")


def test_a_marked_connector_export_carries_the_marking_and_audit(team, project, admin):
    c = team["contributor"]
    new_item(c, project, "system_element", "Part", fields={"level": "component"})
    set_marking(team["manager"], project, "internal")
    r = c.get(f"/projects/{project}/connectors/ea/export.xmi")
    assert r.headers["x-ariadne-marking"] == "internal"
    assert "<!-- information classification: Internal [internal] -->" in r.content.decode("utf-8")
    assert disposition_name(r).startswith("INTERNAL_")
    assert any(row["details"]["kind"] == "ea.xmi" for row in marked_actions(admin, project))


def test_the_erp_handover_carries_the_marking_in_the_manifest_never_in_a_csv_row(team, project, admin):
    c = team["contributor"]
    root = new_item(c, project, "system_element", "Root", fields={"level": "product"})
    child = new_item(c, project, "system_element", "Child", fields={"level": "component"})
    c.post(f"/projects/{project}/links", {"type": "contains", "source": root["key"], "target": child["key"]})
    body = {"root": root["key"], "only_released": False}
    plain = c.post(f"/projects/{project}/connectors/erp/export", body)
    assert "x-ariadne-marking" not in plain.headers
    plain_files = zipfile.ZipFile(io.BytesIO(plain.content))
    assert "marking" not in json.loads(plain_files.read("manifest.json"))
    set_marking(team["manager"], project, "confidential")
    r = c.post(f"/projects/{project}/connectors/erp/export", body)
    assert r.headers["x-ariadne-marking"] == "confidential" and disposition_name(r).startswith("CONFIDENTIAL_")
    z = zipfile.ZipFile(io.BytesIO(r.content))
    assert json.loads(z.read("manifest.json"))["marking"]["key"] == "confidential"
    for name in ("materials.csv", "bom.csv"):  # the CSV files are exactly what an unmarked export holds
        assert z.read(name) == plain_files.read(name)
        assert b"onfidential" not in z.read(name)
    x = c.post(f"/projects/{project}/connectors/erp/export", {**body, "format": "xlsx"})
    from openpyxl import load_workbook

    wb = load_workbook(io.BytesIO(x.content))
    assert wb["materials"].oddHeader.center.text == "Confidential" and wb.properties.category == "Confidential"
    assert x.headers["x-ariadne-marking"] == "confidential"


def test_the_reports_export_carries_the_marking(team, project, admin):
    c = team["contributor"]
    report = admin.post(f"/projects/{project}/reports", {"title": "R", "widgets": [
        {"id": "w1", "type": "markdown", "title": "Note", "text": "hello"}]}, expect=201)
    url = f"/projects/{project}/reports/{report['id']}/export.xlsx"
    assert "x-ariadne-marking" not in c.get(url).headers
    set_marking(team["manager"], project, "internal")
    r = c.get(url)
    assert r.headers["x-ariadne-marking"] == "internal" and disposition_name(r).startswith("INTERNAL_")
    from openpyxl import load_workbook

    wb = load_workbook(io.BytesIO(r.content))
    assert wb["Report"].oddHeader.center.text == "Internal"


# --- the migration ------------------------------------------------------------------------------------------------------


def test_the_migration_adds_one_nullable_column_and_downgrades_cleanly(team, project, admin):
    import os

    from alembic import command
    from alembic.config import Config
    from alembic.runtime.migration import MigrationContext
    from alembic.script import ScriptDirectory
    from sqlalchemy import inspect

    from almlight.core.db import get_engine

    root = os.path.join(os.path.dirname(__file__), "..")
    cfg = Config(os.path.join(root, "alembic.ini"))
    cfg.set_main_option("script_location", os.path.join(root, "migrations"))
    heads = ScriptDirectory.from_config(cfg).get_heads()
    assert len(heads) == 1
    rev = ScriptDirectory.from_config(cfg).get_revision("f8a9b0c1d2e3")
    assert rev.down_revision == "e3c4d5f6a7b8"
    set_marking(team["manager"], project, "internal")
    get_engine().dispose()
    try:
        command.downgrade(cfg, "e3c4d5f6a7b8")
        assert "marking" not in {c["name"] for c in inspect(get_engine()).get_columns("projects")}
        with get_engine().connect() as conn:
            assert conn.execute(text("select count(*) from projects")).scalar() == 1  # the project survives
    finally:
        command.upgrade(cfg, "head")
        get_engine().dispose()
        with get_engine().connect() as conn:
            assert MigrationContext.configure(conn).get_current_revision() == heads[0]
    cols = {c["name"]: c for c in inspect(get_engine()).get_columns("projects")}
    assert cols["marking"]["nullable"] is True and cols["marking"]["default"] is None
    with get_engine().connect() as conn:
        # an existing project reads as unmarked after the upgrade: no backfill, nothing stamped
        assert conn.execute(text("select marking from projects")).scalar() is None


def test_the_audit_chain_stays_valid_with_marking_entries(team, project, admin):
    set_marking(team["manager"], project, "internal")
    team["contributor"].get(f"/projects/{project}/export.csv")
    assert admin.get("/admin/audit/verify")["ok"] is True
    n = admin.get(f"/projects/{project}/audit?limit=200")
    assert {"project.marking_changed", "export.marked"} <= {r["action"] for r in n}
    from almlight.core.db import session_factory

    with session_factory()() as db:
        assert db.execute(select(AuditEntry).where(AuditEntry.action == "export.marked")).scalars().first() is not None


def test_the_bom_and_the_structure_compare_carry_the_marking_of_the_items_in_them(team, project, admin):
    bind_field(admin, project, types=("system_element",))
    c = team["contributor"]
    root = new_item(c, project, "system_element", "Root", fields={"level": "product"})
    plain = new_item(c, project, "system_element", "Plain", fields={"level": "component"})
    high = new_item(c, project, "system_element", "High", fields={"level": "component", "marking": "confidential"})
    other = new_item(c, project, "system_element", "Other", fields={"level": "product"})
    for child in (plain, high):
        c.post(f"/projects/{project}/links", {"type": "contains", "source": root["key"], "target": child["key"]})
    c.post(f"/projects/{project}/links", {"type": "contains", "source": other["key"], "target": plain["key"]})
    base = f"/projects/{project}/items"
    # a structure without a marked item and a project without a default: no header, no audit entry
    r = fetch(c, f"{base}/{other['key']}/bom.csv")
    assert "x-ariadne-marking" not in r.headers and disposition_name(r).startswith(other["key"])
    assert marked_actions(admin, project) == []
    # a structure that holds the marked item carries its level
    r = fetch(c, f"{base}/{root['key']}/bom.csv")
    assert r.headers["x-ariadne-marking"] == "confidential"
    assert disposition_name(r).startswith("CONFIDENTIAL_" + root["key"])
    assert marked_actions(admin, project)[0]["details"]["kind"] == "bom"
    # the project's default raises it, a lower item does not lower it
    set_marking(team["manager"], project, "strictly_confidential")
    assert fetch(c, f"{base}/{other['key']}/bom.xlsx").headers["x-ariadne-marking"] == "strictly_confidential"
    cmp_url = f"/projects/{project}/structure-compare.csv?left={root['key']}&right={other['key']}"
    r = fetch(c, cmp_url)
    assert r.headers["x-ariadne-marking"] == "strictly_confidential" and disposition_name(r).startswith("STRICTLY")
    assert marked_actions(admin, project)[0]["details"]["kind"] == "structure-compare"


def test_a_marked_bom_file_reads_back_as_unchanged_and_the_workbook_keeps_its_marking_out_of_the_cells(
        team, project, admin):
    c = team["contributor"]
    root = new_item(c, project, "system_element", "Root", fields={"level": "product"})
    child = new_item(c, project, "system_element", "Child", fields={"level": "component"})
    c.post(f"/projects/{project}/links", {"type": "contains", "source": root["key"], "target": child["key"]})
    set_marking(team["manager"], project, "confidential")
    r = fetch(c, f"/projects/{project}/items/{root['key']}/bom.csv")
    name = disposition_name(r)
    assert name.startswith("CONFIDENTIAL_") and name.endswith(".csv")
    res = c.post(f"/projects/{project}/import", files={"file": (name, io.BytesIO(r.content), "text/csv")},
                 data={"dry_run": "true", "parent": root["key"]})
    assert not res.get("errors"), res
    x = fetch(c, f"/projects/{project}/items/{root['key']}/bom.xlsx")
    from openpyxl import load_workbook

    wb = load_workbook(io.BytesIO(x.content))
    assert wb.properties.category == "Confidential"
    assert wb.active.oddHeader.center.text == "Confidential"
    assert "Confidential" not in [str(cell.value) for row in wb.active.iter_rows() for cell in row]


# --- the project lock: a change that waited decides on what the first one committed ----------------------------------


def _sessions(project):
    from almlight.core.db import session_factory
    from almlight.modules.identity.models import User
    from almlight.modules.projects.models import Project

    first, second = session_factory()(), session_factory()()
    loaded = []
    for s in (first, second):
        loaded.append((s, s.execute(select(Project).where(Project.key == project)).scalar_one(),
                       s.execute(select(User).where(User.username == "admin")).scalar_one()))
    return loaded


def test_a_change_that_waited_for_the_project_lock_decides_on_the_state_the_first_one_committed(admin, project):
    """The second request loaded the project before the first committed (levels low/high instead of four). It waits
    for the lock, is then handed the committed row, and refuses to make a level default that no longer exists."""
    import threading
    import time

    from almlight.core.errors import ValidationFailed
    from almlight.modules.projects import service

    cfg = admin.get(f"/projects/{project}/config")["config"]
    cfg["markings"] = [{"key": "low", "label": "Low", "color": "green"}, {"key": "high", "label": "High",
                                                                           "color": "red"}]
    (a, pa, ua), (b, pb, ub) = _sessions(project)
    stale = pa.config_version
    try:
        service.lock_project(b, pb)  # the first change holds the lock ...
        outcome: dict = {}

        def second():
            try:
                service.set_marking(a, ua, pa, "internal")  # ... the second was loaded with the four levels
                outcome["done"] = True
            except ValidationFailed as e:
                outcome["refused"] = e
            finally:
                a.rollback()

        t = threading.Thread(target=second)
        t.start()
        time.sleep(0.6)
        assert t.is_alive() and not outcome, "the second change waits for the lock"
        service.update_config(b, ub, pb, cfg)
        b.commit()
        t.join(10)
        assert not t.is_alive()
        assert "refused" in outcome and "internal" in str(outcome["refused"]), outcome
        assert pa.config_version == stale + 1  # it was handed the committed row
    finally:
        a.close()
        b.close()
    assert admin.get(f"/projects/{project}")["marking"] is None


def test_two_changes_of_the_model_one_after_the_other_count_the_version_twice(admin, project):
    import threading
    import time

    from almlight.modules.projects import service

    cfg = admin.get(f"/projects/{project}/config")["config"]
    start = admin.get(f"/projects/{project}")["config_version"]
    (a, pa, ua), (b, pb, ub) = _sessions(project)
    try:
        service.lock_project(b, pb)
        t = threading.Thread(target=lambda: (service.update_config(a, ua, pa, cfg), a.commit()))
        t.start()
        time.sleep(0.6)
        assert t.is_alive()
        service.update_config(b, ub, pb, cfg)
        b.commit()
        t.join(10)
        assert not t.is_alive()
    finally:
        a.close()
        b.close()
    assert admin.get(f"/projects/{project}")["config_version"] == start + 2, "the second one did not start from the old"


def test_taking_over_the_templates_additions_keeps_a_model_change_that_was_committed_meanwhile(admin, project):
    """The additions are built from the model under the lock: a change committed while the update waited stays."""
    import threading
    import time

    from almlight.modules.projects import service

    cfg = admin.get(f"/projects/{project}/config")["config"]
    old = json.loads(json.dumps(cfg))
    old["item_types"] = [t for t in old["item_types"] if t["key"] not in ("risk", "release", "hazard")]
    old["link_types"] = [lt for lt in old["link_types"]
                         if lt["key"] not in ("mitigated_by", "risk_for", "planned_in", "part_of", "depends_on")]
    old["workflows"] = [w for w in old["workflows"] if w["key"] not in ("risk", "release")]
    admin.put(f"/projects/{project}/config", {"config": old})
    assert admin.get(f"/projects/{project}/template-updates")["count"] > 0
    changed = json.loads(json.dumps(old))
    next(t for t in changed["item_types"] if t["key"] == "system_requirement")["label"] = "Renamed meanwhile"
    (a, pa, ua), (b, pb, ub) = _sessions(project)
    outcome: dict = {}
    try:
        service.lock_project(b, pb)  # the first change holds the lock; the update below was loaded before it

        def update():
            try:
                outcome["diff"] = service.apply_template_updates(a, ua, pa)
                a.commit()
            except Exception as exc:  # noqa: BLE001
                outcome["error"] = exc
                a.rollback()

        t = threading.Thread(target=update)
        t.start()
        time.sleep(0.6)
        assert t.is_alive() and not outcome, "the update waits for the lock"
        service.update_config(b, ub, pb, changed)
        b.commit()
        t.join(15)
        assert not t.is_alive() and "error" not in outcome, outcome
    finally:
        a.close()
        b.close()
    now = admin.get(f"/projects/{project}/config")["config"]
    types = {t["key"]: t for t in now["item_types"]}
    assert types["system_requirement"]["label"] == "Renamed meanwhile", "the concurrent change was lost"
    assert {"risk", "release", "hazard"} <= set(types), "and the template's additions were taken over"
