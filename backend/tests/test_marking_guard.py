"""Guard: every route of the application that returns a file is in the export registry below, and every registered
export carries the marking of a marked project. A new export route that nobody registered fails the first test; a
registered one that forgets the marking fails the second.

The registry is explicit on purpose. Adding an export means adding a line here, and that line says how the route is
called for a marked project: the test then proves the header ``X-Ariadne-Marking``, a file-name prefix where the file
can take one, and the audit entry ``export.marked``.
"""

from __future__ import annotations

import inspect
import io
import json
import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any

import pytest
from conftest import new_item
from fastapi import FastAPI
from fastapi.responses import Response
from fastapi.routing import APIRoute

# ---------------------------------------------------------------------------------------------------------------------
# finding the routes that return a file


FILE_PATH = re.compile(r"(export|download|archive|reqif|labels|/raw$|\.(csv|xlsx|pdf|docx|zip|json|xml|xmi|svg|png|jpg))")
NOT_A_FILE = ("JSONResponse", "RedirectResponse")
API_DOCS = {"/api/v1/docs", "/api/v1/redoc", "/api/v1/openapi.json", "/api/v1/docs/oauth2-redirect"}  # the API's own pages


def iter_routes(app: FastAPI) -> Iterator[tuple[str, str, Callable[..., Any]]]:
    """``(method, path, endpoint)`` of every route; includes routers that FastAPI resolves lazily."""
    def walk(node: Any) -> Iterator[Any]:
        if hasattr(node, "effective_candidates"):
            for child in node.effective_candidates():
                yield from walk(child)
        else:
            yield node

    for top in app.routes:
        for r in walk(top):
            if isinstance(r, APIRoute):
                for method in sorted(r.methods or ()):
                    yield method, r.path, r.endpoint
            elif getattr(r, "endpoint", None) is not None and getattr(r, "path", None) and getattr(r, "methods", None):
                for method in sorted(r.methods):
                    yield method, r.path, r.endpoint


def returns_a_file(path: str, endpoint: Callable[..., Any]) -> bool:
    """A route is taken for a file download when it is declared to return a Response (not JSON, not a redirect), builds
    an attachment header, or its path looks like an export. Deliberately wide: a false hit costs one registry line, a
    miss is an unmarked leak."""
    annotation = str(inspect.signature(endpoint).return_annotation)
    if "Response" in annotation and not any(n in annotation for n in NOT_A_FILE):
        return True
    try:
        source = inspect.getsource(endpoint)
    except (OSError, TypeError):
        source = ""
    return "Content-Disposition" in source or "FileResponse(" in source or bool(FILE_PATH.search(path))


def file_routes(app: FastAPI) -> set[tuple[str, str]]:
    return {(m, p) for m, p, ep in iter_routes(app)
            if p.startswith("/api/v1/") and "{path:path}" not in p and p not in API_DOCS and m != "HEAD"
            and "import" not in p and returns_a_file(p, ep)}


# ---------------------------------------------------------------------------------------------------------------------
# the registry


@dataclass(frozen=True)
class Export:
    method: str
    path: str  # as FastAPI knows it, under /api/v1
    kind: str  # the `kind` of the audit entry; None where the route is header-only
    name_prefix: bool = True  # the file name carries the level as a prefix
    audited: bool = True


P = "/api/v1/projects/{project_key}"
STAMPED = [
    Export("GET", f"{P}/export.csv", "items.csv"),
    Export("GET", f"{P}/export.xlsx", "items.xlsx"),
    Export("POST", f"{P}/labels.pdf", "labels.pdf"),
    Export("GET", f"{P}/archive", "archive"),
    Export("GET", f"{P}/reqif", "reqif"),
    Export("GET", f"{P}/items/{{item_key}}/reqif", "reqif"),
    Export("GET", f"{P}/items/{{item_key}}/export.docx", "document.docx"),
    Export("GET", f"{P}/items/{{item_key}}/export.pdf", "document.pdf"),
    Export("GET", f"{P}/test-runs/{{run_key}}/export.xlsx", "test-run.xlsx"),
    Export("GET", f"{P}/test-runs/{{run_key}}/export.csv", "test-run.csv"),
    Export("GET", f"{P}/test-runs/{{run_key}}/export.json", "test-run.json"),
    Export("GET", f"{P}/test-runs/{{run_key}}/export-junit", "test-run.junit"),
    Export("GET", f"{P}/test-runs/{{run_key}}/export.pdf", "test-run.pdf"),
    Export("GET", f"{P}/test-cases/export.xlsx", "test-cases.xlsx"),
    Export("GET", f"{P}/test-cases/export.csv", "test-cases.csv"),
    Export("GET", f"{P}/test-cases/export.json", "test-cases.json"),
    Export("GET", f"{P}/reports/{{report_id}}/export.xlsx", "report.xlsx"),
    Export("GET", f"{P}/collections/{{collection_id}}/export.zip", "collection.zip"),
    Export("GET", f"{P}/connectors/ea/export.xmi", "ea.xmi"),
    Export("POST", f"{P}/connectors/ea/writeback", "ea.writeback"),
    Export("GET", f"{P}/connectors/medini/{{kind}}.xlsx", "medini.hara"),
    Export("POST", f"{P}/connectors/erp/export", "erp-handover"),
    Export("GET", f"{P}/repositories/{{repo_id}}/raw", "repository-file"),
    Export("GET", f"{P}/items/{{item_key}}/bom.{{fmt}}", "bom"),
    Export("GET", f"{P}/structure-compare.{{fmt}}", "structure-compare"),
    # originals stay byte-identical: the header and the audit, no new name
    Export("GET", f"{P}/items/{{item_key}}/attachments/{{attachment_id}}", "attachment", name_prefix=False),
    # shown inline all the time: the header (and a band inside the picture), no audit entry per view
    Export("GET", f"{P}/items/{{item_key}}/attachments/{{attachment_id}}/thumbnail", "", False, False),
    Export("GET", f"{P}/diagrams/{{diagram_key}}.svg", "", False, False),
]

# Routes that still return a file without the marking. Empty: every export route is stamped. A route waiting for the
# helper goes here (never silently into EXEMPT) and `test_no_route_is_pending` keeps the list honest.
PENDING_PHASE_2: list[tuple[str, str]] = []

# Routes that return a file but no project content, with the reason.
EXEMPT = {
    ("GET", "/api/v1/images/{sha256}"): "an image embedded in item text, addressed by its hash and shared between "
                                        "projects; the page that shows it carries the banner",
    ("GET", f"{P}/doc-templates/sample.docx"): "a sample layout with placeholders, no item content",
    ("GET", f"{P}/doc-templates/{{template_id}}/download"): "the customer's own Word layout, no item content",
    ("POST", f"{P}/assistant/threads/{{thread_id}}/stream"): "an event stream of the assistant, not a file",
    ("POST", f"{P}/assistant/threads/{{thread_id}}/confirm-stream"): "an event stream of the assistant, not a file",
}


def registered() -> set[tuple[str, str]]:
    return ({(e.method, e.path) for e in STAMPED} | set(PENDING_PHASE_2) | set(EXEMPT))


def unregistered(found: set[tuple[str, str]]) -> list[tuple[str, str]]:
    return sorted(found - registered())


# ---------------------------------------------------------------------------------------------------------------------
# the guard itself


def test_every_route_that_returns_a_file_is_registered(app):
    missing = unregistered(file_routes(app))
    assert not missing, (
        "These routes return a file and are not in the marking registry (tests/test_marking_guard.py): "
        f"{missing}. Stamp the export (projects.marking.deliver) and register it in STAMPED.")


def test_the_registry_has_no_stale_entries(app):
    found = file_routes(app)
    stale = sorted(registered() - found)
    assert not stale, f"registered but no longer a file route (rename or removal?): {stale}"


def test_no_route_is_pending():
    """Every export route of the application carries the marking: the list of routes still waiting is empty."""
    assert PENDING_PHASE_2 == []


def test_a_new_unregistered_export_route_is_found_and_fails_the_guard():
    """The guard catches the leak it exists for: a route that returns a file and is not in the registry."""
    fake = FastAPI()

    @fake.get("/api/v1/projects/{project_key}/brand-new-export.csv")
    def brand_new(project_key: str) -> Response:
        return Response(b"a,b", media_type="text/csv", headers={"Content-Disposition": 'attachment; filename="x.csv"'})

    @fake.get("/api/v1/projects/{project_key}/plain-json")
    def plain(project_key: str) -> dict:
        return {"ok": True}

    found = file_routes(fake)
    assert ("GET", "/api/v1/projects/{project_key}/brand-new-export.csv") in found
    assert ("GET", "/api/v1/projects/{project_key}/plain-json") not in found
    assert unregistered(found) == [("GET", "/api/v1/projects/{project_key}/brand-new-export.csv")]


def test_a_route_with_an_export_looking_path_but_a_dict_return_is_still_caught():
    fake = FastAPI()

    @fake.get("/api/v1/projects/{project_key}/things/export.json")
    def sneaky(project_key: str) -> dict:
        return {"items": []}

    assert unregistered(file_routes(fake)) == [("GET", "/api/v1/projects/{project_key}/things/export.json")]


# ---------------------------------------------------------------------------------------------------------------------
# a world in which every registered export can be called


class Raw:
    def __init__(self, api):
        self.api = api

    def get(self, url, **kw):
        return self.api.c.get("/api/v1" + url, **kw)

    def post(self, url, json=None, **kw):
        return self.api.c.post("/api/v1" + url, json=json, **kw)


class World:
    def __init__(self, team, project, admin, monkeypatch):
        c = team["contributor"]
        self.c, self.admin, self.project = c, admin, project
        self.raw = Raw(admin)
        self.root = new_item(c, project, "system_element", "Root", fields={"level": "product"})
        self.child = new_item(c, project, "system_element", "Child", fields={"level": "component"})
        c.post(f"/projects/{project}/links", {"type": "contains", "source": self.root["key"],
                                               "target": self.child["key"]})
        self.spec = new_item(c, project, "specification", "Spec")
        new_item(c, project, "system_requirement", "A requirement", parent=self.spec["key"])
        self.run = new_item(c, project, "test_run", "Run")
        self.case = new_item(c, project, "test_case", "Case")
        c.post(f"/projects/{project}/test-runs/{self.run['key']}/selection?dry_run=false",
               {"source": "keys", "keys": [self.case["key"]]})
        self.report = admin.post(f"/projects/{project}/reports", {"title": "R", "widgets": [
            {"id": "w1", "type": "markdown", "title": "Note", "text": "hi"}]}, expect=201)
        self.collection = team["reviewer"].post(f"/projects/{project}/collections", {"name": "C"}, expect=201)
        team["reviewer"].post(f"/projects/{project}/collections/{self.collection['id']}/documents",
                              {"document": self.spec["key"]})
        item = new_item(c, project, "system_requirement", "With file")
        c.post(f"/projects/{project}/items/{item['key']}/attachments",
               files={"file": ("e.pdf", io.BytesIO(b"%PDF-1.4 x"), "application/pdf")})
        self.attach_item = item["key"]
        self.attachment = c.get(f"/projects/{project}/items/{item['key']}")["attachments"][0]["id"]
        self.diagram = new_item(c, project, "diagram", "D", fields={"viewpoint": "internal"})["key"]
        self.repo_id = "00000000-0000-0000-0000-000000000001"
        from almlight.modules.connectors import ea
        from almlight.modules.vcs import router as vcs_router
        from almlight.modules.vcs import service as vcs_service

        monkeypatch.setattr(vcs_service, "get_repo", lambda db, project, rid: object())
        monkeypatch.setattr(vcs_service, "raw_file", lambda repo, ref, path: (b"int x;\n", "x.c"))
        monkeypatch.setattr(ea, "writeback_qea", lambda db, project, data, items, package: (
            b"qea-bytes", {"created": 0, "updated": 0, "connectors": 0}))
        assert vcs_router.service is vcs_service
        # a real thumbnail needs a real image
        from PIL import Image

        buf = io.BytesIO()
        Image.new("RGB", (8, 8), "red").save(buf, "PNG")
        img = new_item(c, project, "system_requirement", "With picture")
        c.post(f"/projects/{project}/items/{img['key']}/attachments",
               files={"file": ("p.png", io.BytesIO(buf.getvalue()), "image/png")})
        self.image_item = img["key"]
        self.image = c.get(f"/projects/{project}/items/{img['key']}")["attachments"][0]["id"]

    def call(self, e: Export):
        """The raw response of the export (the Api helper would parse a JSON file and hide its headers)."""
        call = self._call(e)
        return call

    def _call(self, e: Export):
        p = f"/projects/{self.project}"
        i = f"{p}/items"
        fill = {
            "items.csv": ("GET", f"{p}/export.csv", {}), "items.xlsx": ("GET", f"{p}/export.xlsx", {}),
            "labels.pdf": ("POST", f"{p}/labels.pdf", {"json": {"keys": [self.root["key"]], "layout": "a4_3x8"}}),
            "archive": ("GET", f"{p}/archive", {}),
            "reqif": None, "document.docx": None, "document.pdf": None,
        }
        if e.path.endswith("/reqif") and "{item_key}" in e.path:
            return self.raw.get(f"{i}/{self.spec['key']}/reqif")
        if e.path.endswith("/reqif"):
            return self.raw.get(f"{p}/reqif")
        if e.kind == "document.docx":
            return self.raw.get(f"{i}/{self.spec['key']}/export.docx")
        if e.kind == "document.pdf":
            return self.raw.get(f"{i}/{self.spec['key']}/export.pdf")
        if e.kind in fill and fill[e.kind]:
            method, url, kw = fill[e.kind]
            return (self.raw.post if method == "POST" else self.raw.get)(url, **kw)
        run = f"{p}/test-runs/{self.run['key']}"
        table = {
            "test-run.xlsx": f"{run}/export.xlsx", "test-run.csv": f"{run}/export.csv",
            "test-run.json": f"{run}/export.json", "test-run.junit": f"{run}/export-junit",
            "test-run.pdf": f"{run}/export.pdf", "test-cases.xlsx": f"{p}/test-cases/export.xlsx",
            "test-cases.csv": f"{p}/test-cases/export.csv", "test-cases.json": f"{p}/test-cases/export.json",
            "report.xlsx": f"{p}/reports/{self.report['id']}/export.xlsx",
            "collection.zip": f"{p}/collections/{self.collection['id']}/export.zip?format=pdf",
            "ea.xmi": f"{p}/connectors/ea/export.xmi", "medini.hara": f"{p}/connectors/medini/hara.xlsx",
            "repository-file": f"{p}/repositories/{self.repo_id}/raw?path=x.c",
            "attachment": f"{i}/{self.attach_item}/attachments/{self.attachment}",
            "bom": f"{i}/{self.root['key']}/bom.csv",
            "structure-compare": f"{p}/structure-compare.xlsx?left={self.root['key']}&right={self.child['key']}",
        }
        if e.kind in table:
            return self.raw.get(table[e.kind])
        if e.kind == "erp-handover":
            return self.raw.post(f"{p}/connectors/erp/export", {"root": self.root["key"], "only_released": False})
        if e.kind == "ea.writeback":
            return self.raw.post(f"{p}/connectors/ea/writeback", files={"file": ("m.qea", io.BytesIO(b"x"))},
                                   data={"package": "Ariadne"})
        if e.path.endswith("/thumbnail"):
            return self.raw.get(f"{i}/{self.image_item}/attachments/{self.image}/thumbnail?size=128")
        if e.path.endswith(".svg"):
            return self.raw.get(f"{p}/diagrams/{self.diagram}.svg")
        raise AssertionError(f"no way to call {e}")


@pytest.fixture
def world(team, project, admin, monkeypatch):
    return World(team, project, admin, monkeypatch)


def audit_rows(admin, project):
    return admin.get(f"/projects/{project}/audit?action=export.marked&limit=500")


@pytest.mark.parametrize("export", STAMPED, ids=lambda e: f"{e.method} {e.path.replace(P, '')}")
def test_a_registered_export_of_a_marked_project_carries_the_marking(export, world, team, project, admin):
    """Unmarked first: no header, no audit entry, today's file name. Then marked: header, name, audit, as registered."""
    before = world.call(export)
    assert before.status_code == 200, before.text
    assert "x-ariadne-marking" not in before.headers, "an unmarked project stamps nothing"
    assert audit_rows(admin, project) == [], "an unmarked export writes no export.marked entry"
    plain_name = before.headers.get("content-disposition", "")
    team["manager"].put(f"/projects/{project}/marking", {"marking": "confidential"})
    after = world.call(export)
    assert after.status_code == 200, after.text
    assert after.headers["x-ariadne-marking"] == "confidential"
    name = after.headers.get("content-disposition", "")
    if export.name_prefix:
        assert 'filename="CONFIDENTIAL_' in name, name
    elif name:
        assert "CONFIDENTIAL" not in name, "evidence keeps its own name"
    if plain_name and export.name_prefix:
        assert "CONFIDENTIAL" not in plain_name
    rows = audit_rows(admin, project)
    if export.audited:
        assert len(rows) == 1 and rows[0]["details"]["marking"] == "confidential", rows
        assert rows[0]["details"]["kind"] == export.kind and rows[0]["action"] == "export.marked"
    else:
        assert rows == [], "a view that is shown inline all the time writes no entry per request"


def test_the_exemptions_carry_no_project_content():
    """The list is short and every entry has its reason; a new exemption needs a sentence here."""
    assert len(EXEMPT) == 5 and all(len(reason) > 20 for reason in EXEMPT.values())


# ---------------------------------------------------------------------------------------------------------------------
# an export that holds items of another project marks and audits that project too

# The exports whose file can hold items (key, title, fields) of a project other than the one it was exported from. Each
# is called below with a structure that reaches into a second project. A new export of this kind is added here.
REACHES_INTO_OTHER_PROJECTS = {"bom", "structure-compare", "labels.pdf", "document.docx", "document.pdf",
                               "collection.zip", "reqif", "medini.hara"}


def test_the_exports_that_can_reach_into_other_projects_are_registered():
    kinds = {e.kind for e in STAMPED}
    assert kinds >= REACHES_INTO_OTHER_PROJECTS, sorted(REACHES_INTO_OTHER_PROJECTS - kinds)


def _part(api, project, title, level="component"):
    return new_item(api, project, "system_element", title, fields={"level": level})["key"]


def _link(api, project, source, target, link_type="contains", **attrs):
    return api.post(f"/projects/{project}/links", {"type": link_type, "source": source, "target": target,
                                                   "attributes": attrs}, expect=201)


@pytest.fixture
def two(admin, make_user):
    """AAA (the exporting project) and BBB (strictly confidential), a structure of AAA that reaches into BBB, and a
    reader who belongs to AAA only."""
    admin.post("/projects", {"key": "AAA", "name": "Alpha", "template": "systems_engineering"})
    admin.post("/projects", {"key": "BBB", "name": "Beta", "template": "systems_engineering"})
    w = {"admin": admin}
    w["a_only"], _ = make_user("contributor", "AAA", "ann")
    w["b1"] = _part(admin, "BBB", "Beta part one")
    w["b2"] = _part(admin, "BBB", "Beta part two")
    w["root"] = new_item(admin, "AAA", "manufacturing_assembly", "Alpha line", fields={"level": "product"})["key"]
    w["own"] = _part(admin, "AAA", "Alpha part")
    _link(admin, "AAA", w["root"], w["own"], "assembled_from", quantity=1)
    _link(admin, "AAA", w["root"], f"BBB:{w['b1']}", "assembled_from", quantity=2)
    w["spec"] = new_item(admin, "AAA", "specification", "Alpha spec")["key"]
    req = new_item(admin, "AAA", "system_requirement", "Alpha requirement", parent=w["spec"])["key"]
    _link(admin, "AAA", req, f"BBB:{new_item(admin, 'BBB', 'stakeholder_requirement', 'Beta need')['key']}",
          "derives_from")
    # a specification of AAA that reuses a requirement of BBB (ReqIF follows structural links), and a hazard and a risk
    # of AAA that are mitigated by one (the medini tables name it)
    w["reuse"] = new_item(admin, "BBB", "system_requirement", "Beta reused requirement")["key"]
    w["rspec"] = new_item(admin, "AAA", "specification", "Alpha reqif spec")["key"]
    _link(admin, "AAA", w["rspec"], f"BBB:{w['reuse']}", "contains")
    for kind, title in (("hazard", "Alpha hazard"), ("risk", "Alpha: failure")):
        _link(admin, "AAA", new_item(admin, "AAA", kind, title)["key"], f"BBB:{w['reuse']}", "mitigated_by")
    admin.put("/projects/BBB/marking", {"marking": "strictly_confidential"})
    return w


def foreign_calls(w, admin_api):
    c = admin_api.c

    def get(url, **kw):
        return c.get("/api/v1" + url, **kw)

    bom = get(f"/projects/AAA/items/{w['root']}/bom.csv?view=manufacturing")
    cmp_ = get(f"/projects/AAA/structure-compare.csv?left=BBB:{w['b1']}&right=BBB:{w['b2']}")
    labels = c.post("/api/v1/projects/AAA/labels.pdf", json={"bom_root": w["root"], "view": "manufacturing",
                                                              "layout": "a4_3x8"})
    docx = get(f"/projects/AAA/items/{w['spec']}/export.docx")
    pdf = get(f"/projects/AAA/items/{w['spec']}/export.pdf")
    coll = admin_api.post("/projects/AAA/collections", {"name": "C"}, expect=201)
    admin_api.post(f"/projects/AAA/collections/{coll['id']}/documents", {"document": w["spec"]})
    zip_ = get(f"/projects/AAA/collections/{coll['id']}/export.zip?format=pdf")
    reqif = get(f"/projects/AAA/items/{w['rspec']}/reqif")
    hara = get("/projects/AAA/connectors/medini/hara.xlsx")
    return {"bom": bom, "structure-compare": cmp_, "labels.pdf": labels, "document.docx": docx,
            "document.pdf": pdf, "collection.zip": zip_, "reqif": reqif, "medini.hara": hara}


def test_a_file_that_holds_items_of_another_project_carries_its_marking_and_is_audited_there(two, admin):
    got = foreign_calls(two, admin)
    for kind, resp in got.items():
        assert resp.status_code == 200, (kind, resp.text)
        # AAA is not marked, BBB is: the file says so, naming the project the level belongs to
        assert resp.headers["x-ariadne-marking"] == "BBB=strictly_confidential", kind
        assert 'filename="STRICTLY-CONFIDENTIAL_' in resp.headers["content-disposition"], kind
    theirs = admin.get("/projects/BBB/audit?action=export.marked&limit=500")
    assert sorted(r["details"]["kind"] for r in theirs) == sorted(REACHES_INTO_OTHER_PROJECTS)
    # an entry records its own project's share only (ADR-0050, ADR-0041): never the exporting project
    assert all(r["details"]["items"] >= 1 and r["details"]["marking"] == "strictly_confidential" for r in theirs), theirs
    assert all(set(r["details"]) == {"kind", "marking", "items", "from_items"} for r in theirs), theirs
    mine = admin.get("/projects/AAA/audit?action=export.marked&limit=500")
    assert len(mine) == len(REACHES_INTO_OTHER_PROJECTS)
    # AAA is unmarked: its own entry says so and names no other project (the file's composite is not in it)
    assert all(r["details"]["marking"] is None and set(r["details"]) == {"kind", "marking", "items", "from_items"}
               for r in mine), mine
    assert "BBB" not in json.dumps(mine) and "strictly" not in json.dumps(mine).lower(), mine


def _entries(api, project):
    return api.get(f"/projects/{project}/audit?action=export.marked&limit=500")


def test_a_reader_of_the_other_project_learns_nothing_of_the_exporting_project(two, admin, make_user):
    """BBB's trail is read by BBB's members, who have no role in AAA: no key, level, root item or file name of AAA."""
    admin.put("/projects/AAA/marking", {"marking": "internal"})
    foreign_calls(two, admin)
    bea, _ = make_user("viewer", "BBB", "bea")
    seen = _entries(bea, "BBB")
    assert len(seen) == len(REACHES_INTO_OTHER_PROJECTS)
    text = json.dumps(seen)
    for secret in ("AAA", "internal", "Alpha", two["root"], two["spec"], two["rspec"], "via", "filename", "projects"):
        assert secret not in text, (secret, seen)
    assert all(r["summary"].startswith("Exported ") and "of BBB marked Strictly confidential" in r["summary"]
               for r in seen), seen
    assert "AAA" not in json.dumps(bea.get("/projects/BBB/audit?limit=500"))
    # and the other direction: the reader of AAA who may not read BBB sees only AAA's own share
    ann = two["a_only"]
    own = _entries(ann, "AAA")
    assert len(own) == len(REACHES_INTO_OTHER_PROJECTS)
    text = json.dumps(own)
    assert "BBB" not in text and "strictly" not in text.lower() and "Strictly" not in text, own
    assert all(r["details"]["marking"] == "internal" for r in own), own


def test_a_member_of_both_projects_reads_each_entry_in_its_project(two, admin, make_user):
    admin.put("/projects/AAA/marking", {"marking": "internal"})
    foreign_calls(two, admin)
    both, user = make_user("viewer", "AAA", "bob")
    admin.put("/projects/BBB/members", {"user_id": user["id"], "role": "viewer"})
    mine, theirs = _entries(both, "AAA"), _entries(both, "BBB")
    assert len(mine) == len(theirs) == len(REACHES_INTO_OTHER_PROJECTS)
    assert all(r["summary"].startswith("Exported ") and "of AAA marked Internal" in r["summary"] for r in mine)
    assert all("of BBB marked Strictly confidential" in r["summary"] for r in theirs)
    assert all(r["details"]["marking"] == "internal" for r in mine)
    assert all(r["details"]["marking"] == "strictly_confidential" for r in theirs)


def test_the_live_push_of_an_export_entry_carries_the_reduced_text(two, admin, db):
    from sqlalchemy import select

    from almlight.core import events
    from almlight.modules.items.models import Item
    from almlight.modules.projects import marking
    from almlight.modules.projects.models import Project

    aaa = db.execute(select(Project).where(Project.key == "AAA")).scalar_one()
    bbb = db.execute(select(Project).where(Project.key == "BBB")).scalar_one()
    item = db.execute(select(Item).where(Item.project_id == bbb.id, Item.key == two["b1"])).scalar_one()
    stamp, shares = marking.of_projects(db, aaa, [(aaa, []), (bbb, [item.id])])
    marking.record_export(db, None, aaa, stamp, kind="bom", count=1, filename="STRICTLY-CONFIDENTIAL_x.csv",
                          shares=shares)
    pushed = [e for e in db.info[events._LISTS[0]] if e.get("action") == "export.marked"]
    by_project = {e["project_id"]: e for e in pushed}
    assert set(by_project) == {str(aaa.id), str(bbb.id)}
    assert by_project[str(bbb.id)]["summary"] == "Exported bom of BBB marked Strictly confidential (1 items)"
    assert by_project[str(aaa.id)]["summary"] == "Exported bom of AAA (0 items)"
    for e in pushed:
        other = "AAA" if e["project_id"] == str(bbb.id) else "BBB"
        assert other not in json.dumps(e) and "x.csv" not in json.dumps(e), e
    db.rollback()


def test_the_stamp_of_a_structure_compare_of_foreign_roots_names_every_marked_project(two, admin):
    from openpyxl import load_workbook

    admin.put("/projects/AAA/marking", {"marking": "internal"})
    r = admin.c.get(f"/api/v1/projects/AAA/structure-compare.xlsx?left=BBB:{two['b1']}&right=BBB:{two['b2']}")
    assert r.headers["x-ariadne-marking"] == "AAA=internal, BBB=strictly_confidential"
    sheet = load_workbook(io.BytesIO(r.content)).active
    assert sheet.oddHeader.center.text == (
        "BBB: Strictly confidential - do not pass on; AAA: Internal")  # the one standing higher in its model first
    assert not any("Strictly" in str(c.value) for row in sheet.iter_rows() for c in row), "never in a cell"


def test_levels_of_two_models_are_not_ranked_against_each_other(two, admin):
    """BBB has its own two levels. Its top level and AAA's second of four are both named, neither lowers the other."""
    cfg = admin.get("/projects/BBB/config")["config"]
    admin.put("/projects/BBB/marking", {"marking": None})
    cfg["markings"] = [{"key": "low", "label": "Low", "color": "green"}, {"key": "high", "label": "High", "color": "red"}]
    admin.put("/projects/BBB/config", cfg)
    admin.put("/projects/BBB/marking", {"marking": "low"})  # the lowest of BBB's two levels
    admin.put("/projects/AAA/marking", {"marking": "internal"})  # the second of AAA's four
    r = admin.c.get(f"/api/v1/projects/AAA/structure-compare.csv?left=BBB:{two['b1']}&right=BBB:{two['b2']}")
    assert r.headers["x-ariadne-marking"] == "AAA=internal, BBB=low"
    admin.put("/projects/BBB/marking", {"marking": "high"})
    r = admin.c.get(f"/api/v1/projects/AAA/structure-compare.csv?left=BBB:{two['b1']}&right=BBB:{two['b2']}")
    assert r.headers["x-ariadne-marking"] == "AAA=internal, BBB=high"
    assert r.headers["content-disposition"].startswith('attachment; filename="HIGH_')  # the top of its own model


def test_a_line_the_reader_cannot_read_is_not_in_the_file_and_marks_nothing_there(two, admin):
    a_only = Raw(two["a_only"])
    r = a_only.get(f"/projects/AAA/items/{two['root']}/bom.csv?view=manufacturing")
    assert r.status_code == 200 and "x-ariadne-marking" not in r.headers  # the BBB line is redacted, AAA is unmarked
    assert admin.get("/projects/BBB/audit?action=export.marked&limit=500") == []
    r = a_only.get(f"/projects/AAA/structure-compare.csv?left=BBB:{two['b1']}&right=BBB:{two['b2']}")
    assert r.status_code == 404  # a project the reader cannot read is not found: nothing is exported or audited
    assert admin.get("/projects/BBB/audit?action=export.marked&limit=500") == []


def test_reqif_and_medini_of_a_reader_without_access_to_the_other_project_stamp_and_audit_nothing_of_it(two, admin):
    a_only = Raw(two["a_only"])
    for url in (f"/projects/AAA/items/{two['rspec']}/reqif", "/projects/AAA/connectors/medini/hara.xlsx",
                "/projects/AAA/connectors/medini/fmea.xlsx"):
        r = a_only.get(url)
        assert r.status_code == 200 and "x-ariadne-marking" not in r.headers, url  # BBB's content is not in the file
        if url.endswith("reqif"):
            assert "Beta reused requirement" not in r.text
    assert admin.get("/projects/BBB/audit?action=export.marked&limit=500") == []


def test_the_medini_fmea_sheet_is_stamped_and_audited_for_the_project_its_actions_come_from(two, admin):
    r = admin.c.get("/api/v1/projects/AAA/connectors/medini/fmea.xlsx")
    assert r.status_code == 200 and r.headers["x-ariadne-marking"] == "BBB=strictly_confidential"
    theirs = admin.get("/projects/BBB/audit?action=export.marked&limit=500")
    assert [e["details"]["kind"] for e in theirs] == ["medini.fmea"] and theirs[0]["details"]["items"] == 1


def test_a_foreign_project_without_a_marking_adds_no_part_but_is_still_told(two, admin):
    admin.put("/projects/BBB/marking", {"marking": None})
    admin.put("/projects/AAA/marking", {"marking": "confidential"})
    r = admin.c.get(f"/api/v1/projects/AAA/items/{two['root']}/bom.csv?view=manufacturing")
    assert r.headers["x-ariadne-marking"] == "confidential"  # only the exporting project is marked: its plain key
    theirs = admin.get("/projects/BBB/audit?action=export.marked&limit=500")
    assert len(theirs) == 1 and theirs[0]["details"]["marking"] is None and "via" not in theirs[0]["details"]
    assert theirs[0]["summary"].startswith("Exported bom of BBB (") and "AAA" not in json.dumps(theirs)
