"""Cross-project links must not show the other end to someone who cannot read the other project (docs/04, docs/09).

Two projects, AAA and BBB. Links run both ways: a test case of BBB verifies a requirement of AAA, a test case of AAA
verifies a requirement of BBB, requirements derive across, an element of AAA contains a module of BBB and a task of
BBB is planned into a release of AAA. A user who is a member of AAA only gets, for the other end, nothing but
``{"project": "BBB", "redacted": true}`` - no key, title, field, state or result - everywhere the far end could reach
a client; a member of both (or of AAA while BBB is open to every signed-in user) gets everything as before.
"""

import io
import json
import uuid
import zipfile

import pytest
from conftest import new_item
from sqlalchemy import select

from almlight.modules.assistant import tools
from almlight.modules.identity.models import User
from almlight.modules.projects.models import Project

SECRET = "BSECRET"  # in every title of AAA's neighbour: a leak shows as this word
MARK = {"project": "BBB", "redacted": True}


def link(api, project, type_, source, target, **extra):
    return api.post(f"/projects/{project}/links", {"type": type_, "source": source, "target": target, **extra})


def bump(api, project, type_, n=8):
    """Fillers, so that the keys of BBB's items differ from the keys of AAA's (a key is only unique per project)."""
    for i in range(n):
        new_item(api, project, type_, f"filler {type_} {i}")


@pytest.fixture
def world(app, admin, make_user):
    admin.post("/projects", {"key": "AAA", "name": "Alpha", "template": "systems_engineering"})
    admin.post("/projects", {"key": "BBB", "name": "Beta", "template": "systems_engineering"})
    for t in ("stakeholder_requirement", "system_requirement", "test_case", "task"):
        bump(admin, "BBB", t)
    bump(admin, "BBB", "system_element")
    w: dict = {}
    w["ra"] = new_item(admin, "AAA", "system_requirement", "Alpha requirement")
    w["ra2"] = new_item(admin, "AAA", "system_requirement", "Alpha second requirement")
    w["ta"] = new_item(admin, "AAA", "test_case", "Alpha test", fields={"test_steps": [{"step": "s", "expected": "e"}]})
    w["el"] = new_item(admin, "AAA", "system_element", "Alpha product", fields={"level": "product"})
    w["rel"] = new_item(admin, "AAA", "release", "Alpha release")
    w["spec"] = new_item(admin, "AAA", "specification", "Alpha specification")
    w["rb"] = new_item(admin, "BBB", "system_requirement", f"{SECRET} requirement")
    w["srb"] = new_item(admin, "BBB", "stakeholder_requirement", f"{SECRET} stakeholder need")
    w["tb"] = new_item(admin, "BBB", "test_case", f"{SECRET} test", fields={"test_steps": [{"step": "s", "expected": "e"}]})
    w["mod"] = new_item(admin, "BBB", "system_element", f"{SECRET} module", fields={"level": "module"})
    w["task"] = new_item(admin, "BBB", "task", f"{SECRET} task")
    bkeys = [w[k]["key"] for k in ("rb", "srb", "tb", "mod", "task")]
    assert not {w["ra"]["key"], w["ta"]["key"], w["el"]["key"]} & set(bkeys)  # the keys tell the projects apart
    # BBB -> AAA
    link(admin, "BBB", "verifies", w["tb"]["key"], f"AAA:{w['ra']['key']}")
    link(admin, "BBB", "derives_from", w["rb"]["key"], f"AAA:{w['ra']['key']}")
    link(admin, "BBB", "planned_in", w["task"]["key"], f"AAA:{w['rel']['key']}")
    # AAA -> BBB
    link(admin, "AAA", "verifies", w["ta"]["key"], f"BBB:{w['rb']['key']}")
    link(admin, "AAA", "derives_from", w["ra"]["key"], f"BBB:{w['srb']['key']}")
    link(admin, "AAA", "contains", w["el"]["key"], f"BBB:{w['mod']['key']}", attributes={"quantity": 2})
    link(admin, "AAA", "satisfies", w["el"]["key"], f"BBB:{w['rb']['key']}")
    link(admin, "AAA", "satisfies", w["el"]["key"], w["ra"]["key"])
    link(admin, "AAA", "contains", w["spec"]["key"], f"BBB:{w['rb']['key']}")
    link(admin, "AAA", "contains", w["spec"]["key"], w["ta"]["key"])
    # a result of BBB's own run for BBB's test case
    run = new_item(admin, "BBB", "test_run", "Beta run")
    rec = admin.post(f"/projects/BBB/test-runs/{run['key']}/records", {"test_cases": [w["tb"]["key"]]})[0]
    admin.patch(f"/projects/BBB/test-runs/{run['key']}/records/{rec['id']}", {"result": "passed"})
    # the three people
    w["a_only"], _ = make_user("contributor", "AAA", "ann")
    w["b_only"], _ = make_user("contributor", "BBB", "ben")
    w["both"], bob = make_user("contributor", "AAA", "bob")
    admin.put("/projects/BBB/members", {"user_id": bob["id"], "role": "viewer"})
    w["viewer"], _ = make_user("viewer", "AAA", "vera")
    w["bkeys"] = bkeys
    w["akeys"] = [w[k]["key"] for k in ("ra", "ra2", "ta", "el", "rel", "spec")]
    return w


def no_leak(payload, w):
    """Nothing of BBB's items: neither title nor key (keys are checked as whole words) - and the redaction is there."""
    text = payload if isinstance(payload, str) else json.dumps(payload)
    assert SECRET not in text, text[:600]
    for key in w["bkeys"]:
        assert f'"{key}"' not in text and f" {key} " not in text and f" {key}," not in text, (key, text[:600])


def test_links_of_an_item(world, admin):
    w = world
    ra = w["ra"]["key"]
    url = f"/projects/AAA/items/{ra}/links"
    seen = w["a_only"].get(url)
    no_leak(seen, w)
    assert len(seen) == 4  # the links stay: counts are honest (tb, rb, srb and the element)
    hidden = [x for x in seen if x["other"] == MARK]
    assert len(hidden) == 3  # tb verifies, rb derives from (incoming), srb (outgoing); the element is AAA's
    assert all(x["suspect_reason"] is None for x in hidden)
    assert all(x["attributes"] == {} for x in hidden if x["direction"] == "incoming")
    # a member of both sees all of it, as before
    full = w["both"].get(url)
    assert len(full) == len(seen)
    text = json.dumps(full)
    assert f"{SECRET} test" in text and f"{SECRET} requirement" in text and f"{SECRET} stakeholder need" in text
    assert all(x["other"].get("redacted") is None for x in full)
    # the other direction: BBB's member without access to AAA
    seen_b = w["b_only"].get(f"/projects/BBB/items/{w['tb']['key']}/links")
    assert [x["other"] for x in seen_b] == [{"project": "AAA", "redacted": True}]
    assert "Alpha" not in json.dumps(seen_b) and ra not in json.dumps(seen_b)
    # a link of the other project cannot be changed through this one
    incoming = next(x for x in hidden if x["direction"] == "incoming")
    w["a_only"].delete(f"/projects/AAA/links/{incoming['id']}", expect=404)


def test_verification_status_coverage_and_maturity(world, admin):
    w = world
    ra, rb = w["ra"]["key"], w["rb"]["key"]
    seen = w["a_only"].get(f"/projects/AAA/items/{ra}/verification")
    no_leak(seen, w)
    assert seen["tests"] == [{"project": "BBB", "redacted": True, "suspect": False, "status": "not_run"}]
    assert seen["status"] == "not_run"  # what the person cannot see never makes the item look verified
    full = w["both"].get(f"/projects/AAA/items/{ra}/verification")
    assert full["status"] == "passed"  # the result of BBB's own run counts, not "not run"
    (test,) = full["tests"]
    assert test["key"] == w["tb"]["key"] and test["title"] == f"{SECRET} test" and test["result"] == "passed"
    assert test["executed_at"] and test["tested_version"]

    cov = w["a_only"].get("/projects/AAA/coverage?type=system_requirement")
    no_leak(cov, w)
    row = next(r for r in cov["rows"] if r["key"] == ra)
    assert row["verified_by"] == 1 and row["verification"] == "not_run" and row["refined_by"] == 1  # honest counts
    assert next(r for r in w["both"].get("/projects/AAA/coverage?type=system_requirement")["rows"]
                if r["key"] == ra)["verification"] == "passed"

    mat = w["a_only"].get("/projects/AAA/maturity")
    no_leak(mat, w)
    el = next(m for m in mat if m["key"] == w["el"]["key"])
    assert el["requirements"] == 2 and el["verified"] != "done" and el["specified"] != "done"
    full_mat = w["both"].get("/projects/AAA/maturity")
    assert next(m for m in full_mat if m["key"] == w["el"]["key"])["requirements"] == 2

    # the status of a BBB item (read through BBB) with a test case of AAA: its member sees it redacted
    seen_b = w["b_only"].get(f"/projects/BBB/items/{rb}/verification")
    assert seen_b["tests"] == [{"project": "AAA", "redacted": True, "suspect": False, "status": "not_run"}]
    assert "Alpha" not in json.dumps(seen_b)


def test_impact_suspects_and_trace_matrix(world, admin):
    w = world
    ra = w["ra"]["key"]
    seen = w["a_only"].get(f"/projects/AAA/items/{ra}/impact")
    no_leak(seen, w)
    redacted = [x for x in seen["impacted"] if x["item"] == MARK]
    assert len(redacted) == 2 and seen["redacted"] == 2  # tb (verifies) and rb (derives from): counted, not named
    assert all(x["via_item"] is None or x["via_item"] in w["akeys"] for x in seen["impacted"])  # never a key of BBB
    assert sum(seen["by_type"].values()) + seen["redacted"] == seen["count"]  # a hidden item has no type to count
    full = w["both"].get(f"/projects/AAA/items/{ra}/impact")
    assert full["count"] == seen["count"] and full["redacted"] == 0
    assert {x["item"]["key"] for x in full["impacted"] if "key" in x["item"]} >= {w["tb"]["key"], w["rb"]["key"]}

    # a change of BBB's requirement makes AAA's link suspect; AAA's suspect list names no BBB item
    admin.patch(f"/projects/BBB/items/{w['rb']['key']}", {"title": f"{SECRET} requirement, changed"})
    suspects = w["a_only"].get("/projects/AAA/suspects")
    no_leak(suspects, w)
    assert {s["source"] for s in suspects} == {w["ta"]["key"], w["el"]["key"]}  # both links stay in the list
    assert all(s["target"] == MARK and s["target_title"] is None and s["reason"] is None for s in suspects)
    full_suspects = w["both"].get("/projects/AAA/suspects")
    assert len(full_suspects) == len(suspects)
    assert all(s["target"] == w["rb"]["key"] and SECRET in s["target_title"] for s in full_suspects)
    assert all(w["rb"]["key"] in s["reason"] for s in full_suspects)

    # the trace matrix only ever holds the project's own items
    m = w["a_only"].get("/projects/AAA/trace-matrix?rows=system_requirement&cols=test_case")
    no_leak(m, w)


def test_structure_bom_and_where_used(world):
    w = world
    el = w["el"]["key"]
    tree = w["a_only"].get(f"/projects/AAA/items/{el}/tree")
    no_leak(tree, w)
    hidden = [c for c in tree["children"] if c.get("redacted")]
    assert len(hidden) == 1 and hidden[0]["project"] == "BBB" and hidden[0]["children"] == []
    assert hidden[0]["link"]["attributes"]["quantity"] == 2 and "title" not in hidden[0] and "key" not in hidden[0]
    full = w["both"].get(f"/projects/AAA/items/{el}/tree")
    assert any(c.get("title") == f"{SECRET} module" for c in full["children"])

    bom = w["a_only"].get(f"/projects/AAA/items/{el}/bom")
    no_leak(bom, w)
    assert [r for r in bom["rows"] if r.get("redacted")] == [
        {**MARK, "level": 1, "quantity": 2, "unit": None, "find_number": None, "total_quantity": 2.0,
         "link_id": bom["rows"][0]["link_id"], "has_children": False}]
    assert bom["leaf_totals"] == []
    for fmt in ("csv", "xlsx"):
        raw = w["a_only"].c.get(f"/api/v1/projects/AAA/items/{el}/bom.{fmt}")
        assert raw.status_code == 200
        assert SECRET.encode() not in raw.content and w["mod"]["key"].encode() not in raw.content
    assert w["both"].get(f"/projects/AAA/items/{el}/bom")["rows"][0]["title"] == f"{SECRET} module"
    assert w["both"].get(f"/projects/AAA/items/{el}/bom")["rows"][0].get("redacted") is None


def test_history_audit_and_document_history(world, admin, db):
    from almlight.modules.audit.service import verify_chain

    w = world
    ra = w["ra"]["key"]
    entries = w["a_only"].get(f"/projects/AAA/items/{ra}/history")
    no_leak(entries, w)
    redacted = [e for e in entries if e.get("redacted")]
    assert redacted and all(e["project"] == "BBB" and e["details"] == {} and e["actor"] is None for e in redacted)
    assert all(e["action"].startswith("link.") for e in redacted)
    full = w["both"].get(f"/projects/AAA/items/{ra}/history")
    assert not any(e.get("redacted") for e in full)
    assert any(w["tb"]["key"] in e["summary"] for e in full)  # the member of both reads the entry as written

    trail = w["a_only"].get("/projects/AAA/audit?limit=500")
    no_leak(trail, w)
    assert any(e.get("redacted") and e["hash"] is None for e in trail)
    assert any(w["rb"]["key"] in e["summary"] for e in w["both"].get("/projects/AAA/audit?limit=500"))
    seen_de = w["a_only"].get("/projects/AAA/audit?limit=500", headers={"Accept-Language": "de"})
    assert any("auf das Sie keinen Zugriff haben" in e["summary"] for e in seen_de)

    hist = w["a_only"].get(f"/projects/AAA/items/{w['spec']['key']}/document-history")
    no_leak(hist, w)
    assert any(e.get("redacted") for e in hist["entries"])
    assert verify_chain(db)["ok"]  # the trail itself is as written: only its reading is redacted


def test_documents_and_exports(world):
    w = world
    spec, ta = w["spec"]["key"], w["ta"]["key"]
    doc = w["a_only"].get(f"/projects/AAA/items/{spec}/document")
    no_leak(doc, w)
    node = next(n for n in doc["root"]["children"] if n["key"] == ta)
    assert node["links"] == []  # a line of text with a key and title has no room for a marker: it is left out
    full = w["both"].get(f"/projects/AAA/items/{spec}/document")
    node = next(n for n in full["root"]["children"] if n["key"] == ta)
    assert [(x["key"], x["title"]) for x in node["links"]] == [(w["rb"]["key"], f"{SECRET} requirement")]

    for fmt in ("docx", "pdf"):
        a = w["a_only"].c.get(f"/api/v1/projects/AAA/items/{spec}/export.{fmt}")
        assert a.status_code == 200
        text = b"".join(zipfile.ZipFile(io.BytesIO(a.content)).read(n) for n in
                        zipfile.ZipFile(io.BytesIO(a.content)).namelist()) if fmt == "docx" else a.content
        assert SECRET.encode() not in text
    both_docx = w["both"].c.get(f"/api/v1/projects/AAA/items/{spec}/export.docx")
    z = zipfile.ZipFile(io.BytesIO(both_docx.content))
    assert SECRET.encode() in z.read("word/document.xml")

    cmp = w["a_only"].post("/projects/AAA/compare-documents", {"left": {"document": spec}, "right": {"document": spec}})
    no_leak(cmp, w)

    # items as CSV / Excel: a link column holds keys only, a hidden key is left out
    csv = w["a_only"].c.get("/api/v1/projects/AAA/export.csv").text
    assert SECRET not in csv and all(k not in csv for k in w["bkeys"]) and ta in csv
    assert w["rb"]["key"] in w["both"].c.get("/api/v1/projects/AAA/export.csv").text
    xlsx = w["a_only"].c.get("/api/v1/projects/AAA/export.xlsx")
    assert xlsx.status_code == 200 and SECRET.encode() not in b"".join(
        zipfile.ZipFile(io.BytesIO(xlsx.content)).read(n) for n in zipfile.ZipFile(io.BytesIO(xlsx.content)).namelist())

    # the verification exchange: test cases with their link columns
    for ext in ("csv", "json"):
        seen = w["a_only"].c.get(f"/api/v1/projects/AAA/test-cases/export.{ext}").text
        assert SECRET not in seen and w["rb"]["key"] not in seen and ta in seen
        assert w["rb"]["key"] in w["both"].c.get(f"/api/v1/projects/AAA/test-cases/export.{ext}").text
    xl = w["a_only"].c.get("/api/v1/projects/AAA/test-cases/export.xlsx")
    assert xl.status_code == 200 and w["rb"]["key"].encode() not in b"".join(
        zipfile.ZipFile(io.BytesIO(xl.content)).read(n) for n in zipfile.ZipFile(io.BytesIO(xl.content)).namelist())

    # ReqIF of a specification that holds a requirement of the other project (a reused module)
    rq = w["a_only"].c.get(f"/api/v1/projects/AAA/items/{spec}/reqif")
    assert rq.status_code == 200 and SECRET.encode() not in rq.content and w["rb"]["key"].encode() not in rq.content
    assert SECRET.encode() in w["both"].c.get(f"/api/v1/projects/AAA/items/{spec}/reqif").content


def test_baseline_compare_plans_reports(world, admin):
    w = world
    base = admin.post("/projects/AAA/baselines", {"name": "before"})
    link(admin, "AAA", "derives_from", w["ra2"]["key"], f"BBB:{w['srb']['key']}")
    cmp = w["a_only"].get(f"/projects/AAA/baselines/{base['id']}/compare")
    no_leak(cmp, w)
    # a baseline does not keep links that leave the project, so they all show as added; every end in BBB is redacted
    added = cmp["links"]["added"]
    assert {"type": "derives_from", "source": w["ra2"]["key"], "target": MARK} in added
    assert all(x["target"] == MARK or isinstance(x["target"], str) and x["target"] in w["akeys"] for x in added)
    full = w["both"].get(f"/projects/AAA/baselines/{base['id']}/compare")
    assert {"type": "derives_from", "source": w["ra2"]["key"], "target": w["srb"]["key"]} in full["links"]["added"]
    assert not any(isinstance(x["target"], dict) for x in full["links"]["added"])

    # plans: work of another project planned into AAA's release counts only for those who can read that project
    plan = w["a_only"].get(f"/projects/AAA/plans/{w['rel']['key']}")
    no_leak(plan, w)
    assert plan["total"] == 0 and plan["items"] == []
    full_plan = w["both"].get(f"/projects/AAA/plans/{w['rel']['key']}")
    assert full_plan["total"] == 1 and full_plan["items"][0]["title"] == f"{SECRET} task"
    listing = w["a_only"].get("/projects/AAA/plans")
    no_leak(listing, w)

    # report widgets: coverage and maturity read verification
    for body in ({"id": "w1", "type": "coverage", "coverage_type": "system_requirement"}, {"id": "w2", "type": "maturity"}):
        out = w["a_only"].post("/projects/AAA/reports/preview-widget", body)
        no_leak(out, w)
    cov = w["a_only"].post("/projects/AAA/reports/preview-widget",
                           {"id": "w1", "type": "coverage", "coverage_type": "system_requirement"})
    assert cov["ok"] and cov["verified_pct"] == 0
    cov_both = w["both"].post("/projects/AAA/reports/preview-widget",
                              {"id": "w1", "type": "coverage", "coverage_type": "system_requirement"})
    assert cov_both["verified_pct"] > 0


def test_open_project_shows_everything(world, admin):
    """The same links: AAA's member reads them all once BBB is open to every signed-in user."""
    w = world
    url = f"/projects/AAA/items/{w['ra']['key']}/links"
    assert any(x["other"] == MARK for x in w["a_only"].get(url))
    admin.patch("/projects/BBB", {"open_role": "viewer"})
    seen = w["a_only"].get(url)
    assert not any(x["other"].get("redacted") for x in seen)
    assert SECRET in json.dumps(seen)
    assert w["a_only"].get(f"/projects/AAA/items/{w['ra']['key']}/verification")["status"] == "passed"
    assert w["a_only"].get(f"/projects/AAA/items/{w['el']['key']}/bom")["rows"][0]["title"] == f"{SECRET} module"
    assert not any(e.get("redacted") for e in w["a_only"].get(f"/projects/AAA/items/{w['ra']['key']}/history"))
    # and hidden again when the open role is withdrawn
    admin.patch("/projects/BBB", {"open_role": None})
    assert any(x["other"] == MARK for x in w["a_only"].get(url))


def test_a_system_administrator_and_a_member_of_both_are_not_redacted(world, admin):
    w = world
    seen = admin.get(f"/projects/AAA/items/{w['ra']['key']}/links")
    assert not any(x["other"].get("redacted") for x in seen)
    assert admin.get(f"/projects/AAA/items/{w['ra']['key']}/impact")["redacted"] == 0


def test_assistant_tools_read_with_the_role_of_the_person(world, db):
    w = world
    project = db.execute(select(Project).where(Project.key == "AAA")).scalar_one()

    def run(username, name, args):
        user = db.execute(select(User).where(User.username == username)).scalar_one()
        db.info.clear()
        return tools.BY_NAME[name].run(tools.Context(db, project, user), args)

    a_only = {n: run("ann", n, a) for n, a in (("get_item", {"key": w["ra"]["key"]}),
                                                 ("impact", {"key": w["ra"]["key"]}),
                                                 ("coverage", {"type": "system_requirement"}),
                                                 ("bom", {"key": w["el"]["key"]}),
                                                 ("plans", {"key": w["rel"]["key"]}),
                                                 ("history", {"key": w["ra"]["key"]}),
                                                 ("documents", {"key": w["spec"]["key"]}))}
    for out in a_only.values():
        no_leak(out, w)
    assert any("an item in project BBB" in x["item"] for x in a_only["get_item"]["links"])
    assert sum("an item in project BBB" in x["key"] for x in a_only["impact"]["affected"]) == 2
    assert not a_only["plans"]["plans"][0].get("items")
    both = run("bob", "get_item", {"key": w["ra"]["key"]})
    assert SECRET in json.dumps(both)
    assert SECRET in json.dumps(run("bob", "impact", {"key": w["ra"]["key"]}))
    assert SECRET in json.dumps(run("bob", "bom", {"key": w["el"]["key"]}))


def test_guard_messages_do_not_name_items_of_other_projects(world, admin, db):
    from almlight.modules.items.models import Item
    from almlight.modules.workflow import engine

    w = world
    project = db.execute(select(Project).where(Project.key == "AAA")).scalar_one()
    spec = db.execute(select(Item).where(Item.project_id == project.id, Item.key == w["spec"]["key"])).scalar_one()
    users = {n: db.execute(select(User).where(User.username == n)).scalar_one() for n in ("ann", "bob")}
    # the specification holds a requirement of BBB (a reused module) that is not released
    hidden = engine._guard_failures(db, project, spec, "contained_items_released", viewer=users["ann"])
    assert "an item in project BBB is not released" in hidden and SECRET not in json.dumps(hidden)
    db.info.clear()
    seen = engine._guard_failures(db, project, spec, "contained_items_released", viewer=users["bob"])
    assert any(s.startswith(w["rb"]["key"]) for s in seen) and "BBB" not in json.dumps(seen)
    db.info.clear()
    assert engine._guard_failures(db, project, spec, "contained_items_released", viewer=None) == hidden  # fail closed
    db.info.clear()
    # and the German text of the reason is a message of the catalogue
    from almlight.core import i18n

    assert i18n.tr("an item in project BBB is not released", "de") == "ein Objekt in Projekt BBB ist nicht freigegeben"
    assert i18n.tr("an item in project BBB", "de") == "ein Objekt in Projekt BBB"


def test_live_events_and_notifications_do_not_name_the_other_end(world, admin, db):
    w = world
    # ann and bob watch the test case of AAA; a link to BBB is added to it
    for user in (w["a_only"], w["both"]):
        user.put(f"/projects/AAA/items/{w['ta']['key']}/watch", {})
    t2 = new_item(admin, "AAA", "test_case", "Alpha test 2")
    for user in (w["a_only"], w["both"]):
        user.put(f"/projects/AAA/items/{t2['key']}/watch", {})
    link(admin, "AAA", "verifies", t2["key"], f"BBB:{w['rb']['key']}")
    ann = w["a_only"].get("/notifications")["items"]
    bob = w["both"].get("/notifications")["items"]
    no_leak(ann, w)
    assert any("link to another project" in n["title"] for n in ann)
    assert any(w["rb"]["key"] in n["title"] for n in bob)

    from almlight.core import events
    from almlight.modules.audit import service as audit
    from almlight.modules.items.models import Item

    project = db.execute(select(Project).where(Project.key == "AAA")).scalar_one()
    src = db.execute(select(Item).where(Item.project_id == project.id, Item.key == t2["key"])).scalar_one()
    far = db.execute(select(Item).where(Item.title == f"{SECRET} requirement")).scalar_one()
    audit.record(db, actor=None, action="link.created", entity_type="link", entity_id=uuid.uuid4(), project_id=project.id,
                 summary=f"{src.key} verifies {far.key}", related_ids=[src.id, far.id])
    event = db.info[events._LISTS[0]][-1]
    assert far.key not in json.dumps(event) and str(far.id) not in json.dumps(event)
    assert event["summary"] == "A link to another project changed" and event["related_ids"] == [str(src.id)]
    from almlight.modules.audit.service import verify_chain

    assert verify_chain(db)["ok"]
    db.rollback()


def test_rules_that_refuse(world):
    """A viewer of AAA is redacted like a contributor, and the redacted far end gives nothing to follow."""
    w = world
    seen = w["viewer"].get(f"/projects/AAA/items/{w['ra']['key']}/links")
    assert [x["other"] for x in seen if x["other"].get("redacted")] == [MARK] * 3
    no_leak(seen, w)
    # an item of BBB cannot be opened through AAA, nor read in BBB by someone who is not a member
    w["a_only"].get(f"/projects/BBB/items/{w['tb']['key']}", expect=404)
    w["a_only"].get(f"/projects/BBB/items/{w['tb']['key']}/links", expect=404)
    w["a_only"].get(f"/projects/AAA/items/{w['tb']['key']}", expect=404)


# --- fix round X1 ------------------------------------------------------------------------------------------------


def _cells(content: bytes) -> str:
    from openpyxl import load_workbook

    wb = load_workbook(io.BytesIO(content))
    return "\n".join(str(c) for ws in wb for row in ws.iter_rows(values_only=True) for c in row if c is not None)


def test_medini_exports_do_not_name_items_of_other_projects(world, admin):
    w = world
    hazard = new_item(admin, "AAA", "hazard", "Alpha hazard")
    risk = new_item(admin, "AAA", "risk", "Alpha: failure")
    for item in (hazard, risk):
        link(admin, "AAA", "mitigated_by", item["key"], f"BBB:{w['rb']['key']}")
    for kind in ("hara", "fmea"):
        seen = _cells(w["viewer"].c.get(f"/api/v1/projects/AAA/connectors/medini/{kind}.xlsx").content)
        assert SECRET not in seen and w["rb"]["key"] not in seen
        assert "BBB:(hidden)" in seen  # a marker the import skips, not a name
        full = _cells(w["both"].c.get(f"/api/v1/projects/AAA/connectors/medini/{kind}.xlsx").content)
        assert w["rb"]["key"] in full and SECRET in full


def test_a_change_order_never_moves_items_of_another_project(world, admin, make_user, db):
    from conftest import approve

    w = world
    m1, u1 = make_user("manager", "AAA", "mona")
    m2, u2 = make_user("manager", "AAA", "milo")
    for user in (u1, u2):  # a viewer of BBB may link to its items, and reads the names
        admin.put("/projects/BBB/members", {"user_id": user["id"], "role": "viewer"})
    before = admin.get(f"/projects/BBB/items/{w['rb']['key']}")
    own = new_item(admin, "AAA", "system_requirement", "Alpha obsolete requirement")
    co = new_item(m1, "AAA", "change_order", "Retire things")
    link(m1, "AAA", "affects", co["key"], f"BBB:{w['rb']['key']}", attributes={"action": "obsolete"})
    link(m1, "AAA", "affects", co["key"], f"BBB:{w['srb']['key']}", attributes={"action": "revise"})
    link(m1, "AAA", "affects", co["key"], own["key"], attributes={"action": "obsolete"})
    p = f"/projects/AAA/items/{co['key']}"
    m1.post(f"{p}/transitions/start_work", {})
    m1.post(f"{p}/transitions/submit", {})  # a foreign item "to revise" does not block the order
    done = approve(co["key"], "AAA", m1, m2, transition="release")
    assert done["state"] == "released"
    left = {x["item"] for x in done["left_to_their_projects"]}
    assert left == {w["rb"]["key"], w["srb"]["key"]}  # the member of BBB reads who they are
    assert {x["reason"] for x in done["left_to_their_projects"]} == {"Release it in its own project"}
    # nothing happened to BBB's items, the order's own item was retired in its own project
    after = admin.get(f"/projects/BBB/items/{w['rb']['key']}")
    assert (after["lifecycle"]["state"], after["version"]) == (before["lifecycle"]["state"], before["version"])
    assert admin.get(f"/projects/BBB/items/{w['srb']['key']}")["lifecycle"]["released"] is False
    assert admin.get(f"/projects/AAA/items/{own['key']}")["lifecycle"]["category"] == "obsolete"
    trail = admin.get(f"/projects/BBB/items/{w['rb']['key']}/history")
    assert not any(e["action"] == "item.transitioned" for e in trail)
    # the audit lists them, and a reader of AAA without BBB sees no key
    entries = [e for e in w["a_only"].get("/projects/AAA/audit?limit=500") if e["action"] == "item.release_left"]
    assert entries and entries[0].get("redacted") and w["rb"]["key"] not in json.dumps(entries)
    full = [e for e in admin.get("/projects/AAA/audit?limit=500") if e["action"] == "item.release_left"]
    assert {x["key"] for x in full[0]["details"]["items"]} == {w["rb"]["key"], w["srb"]["key"]}
    from almlight.modules.audit.service import verify_chain

    assert verify_chain(db)["ok"]


def test_any_entry_naming_another_projects_item_is_generic_for_those_who_cannot_read_it(world, admin, make_user, db):
    from almlight.modules.audit import service as audit
    from almlight.modules.items.models import Item

    w = world
    # ben (BBB only) owns the BBB requirement; ann and bob watch the AAA test case
    ben = db.execute(select(User).where(User.username == "ben")).scalar_one()
    admin.patch(f"/projects/BBB/items/{w['rb']['key']}", {"owner_id": str(ben.id)})
    for user in (w["a_only"], w["both"]):
        user.put(f"/projects/AAA/items/{w['ta']['key']}/watch", {})
    project = db.execute(select(Project).where(Project.key == "AAA")).scalar_one()
    ta = db.execute(select(Item).where(Item.project_id == project.id, Item.key == w["ta"]["key"])).scalar_one()
    rb = db.execute(select(Item).where(Item.title == f"{SECRET} requirement")).scalar_one()
    audit.record(db, actor=None, action="item.transitioned", entity_type="item", entity_id=ta.id,
                 project_id=project.id, summary=f"{ta.key}: draft -> released via {rb.key}",
                 related_ids=[ta.id, rb.id])
    event = db.info["live_events"][-1]
    assert event["summary"] == "A change involving another project" and event["related_ids"] == [str(ta.id)]
    db.commit()
    ann = w["a_only"].get("/notifications")["items"]
    bob = w["both"].get("/notifications")["items"]
    assert [n["title"] for n in ann] == ["A change involving another project"] and ann[0]["item_key"] is None
    assert any(rb.key in n["title"] for n in bob)
    # the owner of BBB's item cannot read AAA: nobody tells them what happened there
    assert w["b_only"].get("/notifications")["items"] == []
    de = w["a_only"].get("/notifications", headers={"Accept-Language": "de"})["items"]
    assert de[0]["title"] == "Eine Änderung mit Bezug zu einem anderen Projekt"
    assert audit.verify_chain(db)["ok"]


def test_a_disabled_reader_gets_nothing(world, admin, db):
    from almlight.modules.projects.access import readable_project_ids

    ann = db.execute(select(User).where(User.username == "ann")).scalar_one()
    assert readable_project_ids(db, ann)
    ann.is_active = False
    db.flush()  # the listener drops what was cached before the flush
    assert readable_project_ids(db, ann) == frozenset()
    db.rollback()


def test_access_changes_are_seen_at_once_in_the_same_session(world, admin, db):
    from almlight.modules.projects import service as projects_svc
    from almlight.modules.projects.access import SYSTEM_READER, may_read, readable_project_ids

    ann = db.execute(select(User).where(User.username == "ann")).scalar_one()
    boss = db.execute(select(User).where(User.username == "admin")).scalar_one()
    a = db.execute(select(Project).where(Project.key == "AAA")).scalar_one()
    b = db.execute(select(Project).where(Project.key == "BBB")).scalar_one()
    assert not may_read(db, ann, b.id) and may_read(db, ann, a.id)  # cached now
    projects_svc.set_member(db, boss, b, ann, "viewer")
    assert may_read(db, ann, b.id)  # a member added
    projects_svc.remove_member(db, boss, b, ann.id)
    assert not may_read(db, ann, b.id)  # a member removed: no stale answer between the delete and the flush
    projects_svc.update_project(db, boss, b, open_role="viewer")
    assert may_read(db, ann, b.id)  # opened to everybody
    projects_svc.update_project(db, boss, b, open_role=None)
    assert not may_read(db, ann, b.id)  # and closed again
    assert readable_project_ids(db, boss) == {a.id, b.id} == readable_project_ids(db, SYSTEM_READER)  # an admin
    db.rollback()


def test_a_readable_cross_project_target_round_trips_through_the_exchange(world, admin, make_user):
    w = world
    rb, ra = w["rb"]["key"], w["ra"]["key"]
    ta = w["ta"]["key"]
    csv = w["both"].c.get("/api/v1/projects/AAA/export.csv").text
    assert f"BBB:{rb}" in csv  # not the bare key: that would mean the item of AAA with the same number
    cases = json.loads(w["both"].c.get("/api/v1/projects/AAA/test-cases/export.json").text)
    assert cases["cases"][0]["links"]["verifies"] == [f"BBB:{rb}"]
    # import it again into a fresh test case: the link is made to BBB's item, and only if the reader may read BBB
    row = "key,type,title,verifies\n,test_case,Round trip," + f"BBB:{rb}\n"
    res = w["both"].post("/projects/AAA/import", data={"dry_run": "false"}, files={"file": ("rt.csv", row.encode(), "text/csv")})
    assert res["applied"] and res["summary"]["links"] == 1, res
    new = next(r for r in res["results"] if r.get("key"))["key"]
    other = w["both"].get(f"/projects/AAA/items/{new}/links")
    assert [x["other"]["key"] for x in other] == [rb] and other[0]["other"]["project_key"] == "BBB"
    # without access to BBB the same cell is refused (not found), and nothing is linked
    row = "key,type,title,verifies\n,test_case,No access," + f"BBB:{rb}\n"
    res = w["a_only"].post("/projects/AAA/import", data={"dry_run": "false"}, files={"file": ("rt.csv", row.encode(), "text/csv")},
                           expect=(200, 422))
    assert not res.get("applied") and SECRET not in json.dumps(res) and "not found" in json.dumps(res)
    # a bare key never resolves to the other project; a PROJ:KEY of the own project is the same item
    row = f"key,type,title,verifies\n,test_case,Bare,{ra}\n"
    res = w["both"].post("/projects/AAA/import", data={"dry_run": "false"}, files={"file": ("rt.csv", row.encode(), "text/csv")})
    assert res["applied"]
    assert ta  # (the fixture's own test case is untouched)


def test_viewer_is_required_everywhere_it_matters():
    """A caller that forgets the reader fails at once (TypeError) instead of showing or hiding the wrong thing."""
    import inspect

    from almlight.modules.assistant import tools  # noqa: F401
    from almlight.modules.baselines import service as baselines
    from almlight.modules.bom.router import bom_rows
    from almlight.modules.connectors import medini
    from almlight.modules.doc_collections import service as collections
    from almlight.modules.documents import service as documents
    from almlight.modules.io import document_snapshot, reqif, tabular
    from almlight.modules.links import service as links
    from almlight.modules.planning import router as planning
    from almlight.modules.reports import service as reports
    from almlight.modules.verification import case_exchange, export, history, metrics, report_pdf, rollup
    from almlight.modules.verification import service as verification
    from almlight.modules.workflow import engine

    functions = [
        links.links_of, links.impact_analysis, document_snapshot.build_snapshot, documents.history,
        documents.snapshot_for, tabular.item_rows, tabular.export_csv, tabular.export_xlsx, reqif.export_reqif,
        reqif.export_package, reqif.build_reqif, bom_rows, baselines.compare, planning.plan_of, planning._schedule,
        reports.evaluate, reports.export_xlsx, verification.verification_status, verification.coverage,
        verification.maturity, metrics.coverage, metrics.run_summary, export.run_export_model,
        case_exchange.export_csv, case_exchange.export_xlsx, case_exchange.export_json, collections.export_zip,
        medini.export_hara, medini.export_fmea, engine._guard_failures, history.test_history,
        rollup.release_verification,
    ]
    for f in functions:
        p = inspect.signature(f).parameters["viewer"]
        assert p.kind is inspect.Parameter.KEYWORD_ONLY and p.default is inspect.Parameter.empty, f.__qualname__
    p = inspect.signature(report_pdf.render_run_report).parameters["user"]
    assert p.default is inspect.Parameter.empty


# --- fix round X2 ------------------------------------------------------------------------------------------------


def test_a_hidden_goal_survives_the_medini_round_trip(world, admin):
    import connector_fixtures as fx
    from openpyxl import Workbook, load_workbook
    from test_connectors import _medini

    w = world
    ann = w["a_only"]
    done = _medini(ann, "AAA", "hara", "hara.xlsx", fx.hara_xlsx(), dry_run=False)
    assert done["summary"]["created"] == 4
    hazard = ann.get("/projects/AAA/items?type=hazard&q=Overpressure")["items"][0]["key"]
    link(admin, "AAA", "mitigated_by", hazard, f"BBB:{w['rb']['key']}")
    items_before = ann.get("/projects/AAA/items?limit=500")["total"]
    # the AAA-only person exports: the goal of BBB is a marker, not a name
    sheet = load_workbook(io.BytesIO(ann.c.get("/api/v1/projects/AAA/connectors/medini/hara.xlsx").content)).active
    rows = [[c.value for c in row] for row in sheet.iter_rows()]
    assert any(r[8] == "BBB:(hidden)" and r[9] is None for r in rows[1:]) and SECRET not in json.dumps(rows)
    # they change S of that hazard and import the file again
    out = Workbook()
    ws = out.active
    for r in rows:
        r = list(r)
        if r[0] == "HE-001":
            r[4] = "S2"
        ws.append(r)
    buf = io.BytesIO()
    out.save(buf)
    again = _medini(ann, "AAA", "hara", "hara.xlsx", buf.getvalue(), dry_run=False)
    assert again["summary"].get("created", 0) == 0 and again["summary"]["updated"] >= 1, again
    assert any("(hidden)" in x for x in again["warnings"])  # reported as skipped
    assert ann.get("/projects/AAA/items?limit=500")["total"] == items_before  # no bogus goal
    assert ann.get(f"/projects/AAA/items/{hazard}")["fields"]["s"] == 2
    kept = {x["other"].get("key") for x in admin.get(f"/projects/AAA/items/{hazard}/links") if x["direction"] == "outgoing"}
    assert w["rb"]["key"] in kept  # the link to the hidden goal is as it was
    # the same for the actions of an FMEA
    risk = new_item(admin, "AAA", "risk", "Alpha: drift", fields={"mitigation": "Calibrate"})
    link(admin, "AAA", "mitigated_by", risk["key"], f"BBB:{w['rb']['key']}")
    sheet = load_workbook(io.BytesIO(ann.c.get("/api/v1/projects/AAA/connectors/medini/fmea.xlsx").content)).active
    rows = [[c.value for c in row] for row in sheet.iter_rows()]
    cell = next(r[9] for r in rows[1:] if r[10] == risk["key"])
    assert "BBB:(hidden)" in cell and "Calibrate" in cell
    out = Workbook()
    ws = out.active
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    out.save(buf)
    _medini(ann, "AAA", "fmea", "fmea.xlsx", buf.getvalue(), dry_run=False)
    assert admin.get(f"/projects/AAA/items/{risk['key']}")["fields"]["mitigation"] == "Calibrate"  # no marker in it
    assert w["rb"]["key"] in {x["other"].get("key") for x in admin.get(f"/projects/AAA/items/{risk['key']}/links")}


def test_every_blocked_reason_is_german_in_german(world, admin, make_user):
    ann = world["a_only"]
    co = new_item(ann, "AAA", "change_order", "Alpha change")  # nothing affected yet
    run = new_item(ann, "AAA", "test_run", "Alpha run")
    ann.post(f"/projects/AAA/items/{run['key']}/transitions/start", {})
    ann.post(f"/projects/AAA/test-runs/{run['key']}/records", {"test_cases": [world["ta"]["key"]]})
    ann.post(f"/projects/AAA/items/{world['spec']['key']}/transitions/freeze", {})  # holds drafts of BBB and AAA
    viewer = world["viewer"]
    seen = 0
    for api, key in ((ann, co["key"]), (ann, run["key"]), (ann, world["spec"]["key"]), (viewer, co["key"])):
        url = f"/projects/AAA/items/{key}/transitions"
        en = api.get(url)
        de = api.get(url, headers={"Accept-Language": "de"})
        for a, b in zip(en, de, strict=True):
            assert len(a["blocked_by"]) == len(b["blocked_by"])
            for x, y in zip(a["blocked_by"], b["blocked_by"], strict=True):
                assert x != y, f"{key}: '{x}' has no German text"
                seen += 1
    assert seen >= 5
    # the same texts in the 409 of a transition that is tried anyway
    err = ann.post(f"/projects/AAA/items/{co['key']}/transitions/start_work", {}, expect=409,
                   headers={"Accept-Language": "de"})
    assert err["error"]["details"]["blocked_by"] == ["Mindestens ein betroffenes Objekt auflisten"]


def test_reqif_stops_at_a_hidden_node(world, admin):
    w = world
    spec, mod, ra2 = w["spec"]["key"], w["mod"]["key"], w["ra2"]["key"]
    link(admin, "AAA", "contains", spec, f"BBB:{mod}")
    link(admin, "BBB", "contains", mod, f"AAA:{ra2}")  # a requirement of AAA below BBB's module
    seen = w["a_only"].c.get(f"/api/v1/projects/AAA/items/{spec}/reqif").content
    assert SECRET.encode() not in seen
    assert b"Alpha second requirement" not in seen  # below a hidden node: no orphan object without its place
    full = w["both"].c.get(f"/api/v1/projects/AAA/items/{spec}/reqif").content
    assert b"Alpha second requirement" in full and SECRET.encode() in full


class Statements:
    """The SQL a block of code runs."""

    def __init__(self, db):
        self.engine, self.sql = db.get_bind(), []

    def _on(self, conn, cursor, statement, *args):
        self.sql.append(" ".join(statement.split()))

    def __enter__(self):
        from sqlalchemy import event

        event.listen(self.engine, "before_cursor_execute", self._on)
        return self

    def __exit__(self, *exc):
        from sqlalchemy import event

        event.remove(self.engine, "before_cursor_execute", self._on)


def test_who_may_read_what_is_one_query_and_agrees_with_the_rules(world, admin, db):
    from almlight.modules.projects.access import readable_pairs, readable_project_ids

    users = list(db.execute(select(User)).scalars())
    projects = list(db.execute(select(Project)).scalars())
    with Statements(db) as q:
        pairs = readable_pairs(db, [u.id for u in users], [p.id for p in projects])
    assert len(q.sql) == 1
    for u in users:
        mine = readable_project_ids(db, u)
        assert {p for (x, p) in pairs if x == u.id} == {p.id for p in projects if p.id in mine}
    ann = next(u for u in users if u.username == "ann")
    b = next(p for p in projects if p.key == "BBB")
    assert (ann.id, b.id) not in pairs
    b.open_role = "viewer"
    db.flush()
    assert (ann.id, b.id) in readable_pairs(db, [ann.id], [b.id])
    ann.is_active = False
    db.flush()
    assert readable_pairs(db, [ann.id], [b.id]) == set()  # a disabled person reads nothing
    db.rollback()


def test_the_audit_lookup_of_the_projects_is_not_made_under_the_lock(world, db):
    from almlight.modules.audit import service as audit
    from almlight.modules.items.models import Item

    w = world
    project = db.execute(select(Project).where(Project.key == "AAA")).scalar_one()
    ta = db.execute(select(Item).where(Item.project_id == project.id, Item.key == w["ta"]["key"])).scalar_one()
    rb = db.execute(select(Item).where(Item.title == f"{SECRET} requirement")).scalar_one()
    lock = "pg_advisory_xact_lock"

    def run(**known):
        with Statements(db) as q:
            audit.record(db, actor=None, action="link.created", entity_type="link", entity_id=uuid.uuid4(),
                         project_id=project.id, summary="x", related_ids=[ta.id, rb.id], **known)
        return q.sql

    plain = run()
    at = next(i for i, s in enumerate(plain) if lock in s)
    assert any("FROM items" in s for s in plain[:at]) and not any("FROM items" in s for s in plain[at:])
    told = run(related_projects={ta.id: ta.project_id, rb.id: rb.project_id})  # a link knows both ends
    assert not any("FROM items" in s for s in told)
    db.rollback()


# --- fix round X3 ------------------------------------------------------------------------------------------------


def test_a_huge_cell_does_not_stall_the_medini_import():
    """The marker search must cost a scan: a contributor can upload a cell of any length (also on a dry run)."""
    import time

    from almlight.modules.connectors import medini

    big = "a" * 200_000
    cells = [big, big + " X:(hidden)", "; " * 100_000 + "X:(hidden)", "X:(hidden); " * 20_000 + big,
             "a-" * 100_000 + "(hidden)", ("a" * 40 + ":(hidden); ") * 3000]
    started = time.perf_counter()
    for cell in cells:
        text = ("ID,Failure mode,Recommended action\n" f'F1,Drift,"{cell}"\n').encode()
        model = medini.parse_fmea("fmea.csv", text)
        assert len(model.objects) == 1
        hara = medini.parse_hara("hara.csv", ("ID,Hazardous event,Safety goal ID\n" f"H1,Overpressure,{cell}\n").encode())
        assert hara.objects
    assert time.perf_counter() - started < 2
    # and the cleanup still does what it says
    assert medini._without_hidden("Calibrate; ; X:(hidden);; Check") == "Calibrate; Check"
    assert medini._without_hidden("line one\nline two; BBB:(hidden)") == "line one\nline two"
    assert medini._without_hidden("keep\nas it is") == "keep\nas it is"
    assert medini.count_hidden("a BBB:(hidden); P-1:(hidden); a-b-c-d-e-f:(hidden)") == 2  # a key is bounded, and anchored


def test_document_positions_count_the_kept_cases_only(world, admin):
    w = world
    spec, ta = w["spec"]["key"], w["ta"]["key"]
    tc2 = new_item(admin, "AAA", "test_case", "Alpha test 2", parent=spec, position=99)
    tc3 = new_item(admin, "AAA", "test_case", "Alpha test 3", parent=spec, position=100)
    link(admin, "AAA", "contains", spec, f"BBB:{w['tb']['key']}", position=50)  # a case of BBB between them
    run = new_item(admin, "AAA", "test_run", "Positions")
    res = admin.post(f"/projects/AAA/test-runs/{run['key']}/selection?dry_run=true", {"source": "document",
                                                                                      "document": spec})
    assert [c["key"] for c in res["candidates"]] == [ta, tc2["key"], tc3["key"]]
    assert [c["position"] for c in res["candidates"]] == [1, 2, 3]  # no gap where the other project's case is
    assert SECRET not in json.dumps(res)


def test_a_rolled_back_membership_leaves_no_stale_answer(world, admin, db):
    from almlight.modules.projects import service as projects_svc
    from almlight.modules.projects.access import may_read

    ann = db.execute(select(User).where(User.username == "ann")).scalar_one()
    boss = db.execute(select(User).where(User.username == "admin")).scalar_one()
    b = db.execute(select(Project).where(Project.key == "BBB")).scalar_one()
    assert not may_read(db, ann, b.id)
    savepoint = db.begin_nested()
    projects_svc.set_member(db, boss, b, ann, "viewer")
    assert may_read(db, ann, b.id)  # cached while the membership is in place
    savepoint.rollback()
    assert not may_read(db, ann, b.id)  # the savepoint took the membership with it: so must the answer
    projects_svc.set_member(db, boss, b, ann, "viewer")
    assert may_read(db, ann, b.id)
    db.rollback()
    assert not may_read(db, ann, b.id)  # and the transaction
