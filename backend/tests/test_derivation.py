"""Derivation rules: engineering knowledge as data in the process template, evaluated over a structure or a query.

The shipped ``systems_engineering`` template carries three example rules; the tests use them where they can and put
their own rules into a project's model (``PUT /config``) where a rule has to say something special. Everything runs
through the API against a real PostgreSQL."""

import json

import pytest
from conftest import new_item
from sqlalchemy import func, select

from almlight.modules.audit.models import AuditEntry
from almlight.modules.derivation import service
from almlight.modules.derivation.rules import placeholders
from almlight.modules.integrations.models import ExternalRef
from almlight.modules.items.models import Item, ItemVersion
from almlight.modules.links.models import Link
from almlight.modules.notifications.models import Notification

RUN = "/projects/{}/derivation/run"
TITLE = "{} ({}) shall withstand the specified environmental conditions"


def parts(api, project="PX", numbers=("HS-1", "OR-2", "CG-3", "CG-4")):
    """A product with one mechanical component per part number, one electronics module and a software module."""
    product = new_item(api, project, "system_element", "Coffee machine", fields={"level": "product"})["key"]
    keys = [new_item(api, project, "system_element", f"Part {n}", parent=product,
                     fields={"level": "component", "discipline": "mechanical", "part_number": n})["key"]
            for n in numbers]
    board = new_item(api, project, "system_element", "Control board", parent=product,
                     fields={"level": "module", "discipline": "hardware", "part_number": "CB-9"})["key"]
    new_item(api, project, "system_element", "Firmware", parent=product,
             fields={"level": "module", "discipline": "software"})
    return product, keys, board


AUTO = object()


def run(api, project, scope, *, dry_run=True, rules=None, exclude=None, expect=200, confirm=AUTO):
    """Preview (default) or apply. An apply confirms what a preview made just before showed, like the dialog does;
    pass ``confirm=`` to send something else (``None`` leaves the field out)."""
    body = {"scope": scope, "dry_run": dry_run}
    if rules is not None:
        body["rules"] = rules
    if exclude is not None:
        body["exclude"] = exclude
    if not dry_run and confirm is not None:
        if confirm is AUTO:
            seen = api.post(RUN.format(project), {**body, "dry_run": True, "exclude": []}, expect=None)
            confirm = {p["id"]: p["digest"] for p in seen.get("proposals", [])}
        body["confirm"] = confirm
    return api.post(RUN.format(project), body, expect=expect)


def by_action(result, action):
    return [p for p in result["proposals"] if p["action"] == action]


def set_rules(admin, project, rules, expect=200):
    cfg = admin.get(f"/projects/{project}/config")["config"]
    cfg["derivation_rules"] = rules
    return admin.put(f"/projects/{project}/config", {"config": cfg}, expect=expect)


def counts(db):
    db.rollback()
    return {"items": db.scalar(select(func.count()).select_from(Item)),
            "versions": db.scalar(select(func.count()).select_from(ItemVersion)),
            "links": db.scalar(select(func.count()).select_from(Link)),
            "refs": db.scalar(select(func.count()).select_from(ExternalRef)),
            "audit": db.scalar(select(func.count()).select_from(AuditEntry)),
            "notifications": db.scalar(select(func.count()).select_from(Notification))}


def linked(api, project, key, direction="outgoing"):
    """The (link type, other key) pairs of an item in one direction."""
    return {(lk["type"], lk["other"]["key"]) for lk in api.get(f"/projects/{project}/items/{key}/links")
            if lk["direction"] == direction}


# --- the example rule -----------------------------------------------------------------------------------------------


def test_the_example_rule_creates_one_function_for_four_components_and_four_requirements(team, project, db):
    c = team["contributor"]
    product, comps, _board = parts(c)
    before = counts(db)

    preview = run(c, project, {"root": product}, rules=["mechanical_component"])
    assert preview["dry_run"] and not preview["applied"]
    assert preview["summary"]["sources"] == 4 and preview["summary"]["create"] == 5
    fn = next(p for p in preview["proposals"] if p["type"] == "function")
    assert fn["action"] == "create" and fn["title"] == "Protect the enclosed parts"
    assert fn["fields"] == {}
    assert sorted(s["key"] for s in fn["sources"]) == sorted(comps)
    assert [(lk["type"], lk["from"]["key"]) for lk in fn["links"]] == [("realizes", k) for k in comps]
    assert all(p["source"] == "rule" and p["model"] is None for p in preview["proposals"])
    assert counts(db) == before  # a dry run writes, audits and notifies nothing

    done = run(c, project, {"root": product}, dry_run=False, rules=["mechanical_component"])
    assert done["applied"] and done["done"] == {"created": 5, "updated": 0, "links": 8, "records": 0} and not done["errors"]
    titles = {i["title"]: i for i in c.get(f"/projects/{project}/items?limit=100")["items"]}
    functions = [i for i in titles.values() if i["type_key"] == "function"]
    assert [f["title"] for f in functions] == ["Protect the enclosed parts"]
    reqs = {n: titles[TITLE.format(f"Part {n}", n)] for n in ("HS-1", "OR-2", "CG-3", "CG-4")}
    assert all(r["type_key"] == "element_requirement" and r["fields"]["discipline"] == "mechanical"
               for r in reqs.values())
    for comp, number in zip(comps, ("HS-1", "OR-2", "CG-3", "CG-4"), strict=True):
        assert linked(c, project, comp) == {("realizes", functions[0]["key"]), ("satisfies", reqs[number]["key"])}
    assert not by_action(run(c, project, {"root": product}, rules=["mechanical_component"]), "create")

    # provenance: the rule, the sources with their versions, who confirmed — and a change note that names the rule
    req = reqs["HS-1"]
    ref = db.execute(select(ExternalRef).join(Item, Item.id == ExternalRef.item_id)
                     .where(Item.key == req["key"], ExternalRef.system == "derive")).scalar_one()
    assert ref.external_id == "mechanical_component:req:environment:" + comps[0]
    assert ref.data["rule"] == "mechanical_component" and ref.data["confirmed_by"] == "carla"
    assert ref.data["sources"] == [{"key": comps[0], "version": "A.1", "version_no": 1}]
    assert ref.data["version"] == 1 and len(ref.data["hash"]) == 64
    version = db.execute(select(ItemVersion).join(Item, Item.id == ItemVersion.item_id)
                         .where(Item.key == req["key"])).scalar_one()
    assert version.kind == "derive" and "mechanical_component" in version.change_note and comps[0] in version.change_note
    fn_ref = db.execute(select(ExternalRef).join(Item, Item.id == ExternalRef.item_id)
                        .where(Item.key == functions[0]["key"])).scalar_one()
    assert sorted(s["key"] for s in fn_ref.data["sources"]) == sorted(comps)
    entry = db.execute(select(AuditEntry).where(AuditEntry.action == "derivation.applied")).scalar_one()
    assert entry.actor_name == "carla" and entry.details["rules"] == ["mechanical_component"]
    assert entry.details["counts"] == {"created": 5, "updated": 0, "links": 8, "records": 0}


def test_a_rerun_is_all_unchanged_and_writes_nothing(team, project, db):
    c = team["contributor"]
    product, _comps, _board = parts(c)
    run(c, project, {"root": product}, dry_run=False)
    before = counts(db)
    again = run(c, project, {"root": product}, dry_run=False)
    assert again["applied"] and again["done"] == {"created": 0, "updated": 0, "links": 0, "records": 0}
    assert set(p["action"] for p in again["proposals"]) <= {"unchanged", "skipped"}
    assert again["summary"]["create"] == 0 and again["summary"]["update"] == 0 and again["summary"]["unchanged"] > 0
    assert all(lk["action"] != "create" for p in again["proposals"] for lk in p["links"])
    assert counts(db) == before  # not even an audit entry: nothing was derived


def test_a_changed_source_updates_the_derived_requirement(team, project, db):
    c = team["contributor"]
    product, comps, _board = parts(c)
    run(c, project, {"root": product}, dry_run=False, rules=["mechanical_component"])
    c.patch(f"/projects/{project}/items/{comps[0]}", {"fields": {"part_number": "HS-77"}})

    preview = run(c, project, {"root": product}, rules=["mechanical_component"])
    assert [p["title"] for p in by_action(preview, "update")] == [TITLE.format("Part HS-1", "HS-77")]
    assert preview["summary"]["update"] == 1 and preview["summary"]["unchanged"] == 4
    done = run(c, project, {"root": product}, dry_run=False, rules=["mechanical_component"])
    assert done["done"]["updated"] == 1
    key = by_action(done, "update")[0]["key"]
    item = c.get(f"/projects/{project}/items/{key}")
    assert item["title"] == TITLE.format("Part HS-1", "HS-77") and item["version"] == "A.2"
    versions = c.get(f"/projects/{project}/items/{key}/versions")
    assert {v["kind"] for v in versions} == {"derive"} and len(versions) == 2
    ref = db.execute(select(ExternalRef).join(Item, Item.id == ExternalRef.item_id)
                     .where(Item.key == key, ExternalRef.system == "derive")).scalar_one()
    assert ref.data["version"] == 2  # our own update is not "edited by a person"
    again = run(c, project, {"root": product}, rules=["mechanical_component"])
    assert again["summary"]["update"] == 0 and again["summary"]["conflict"] == 0


def test_an_item_a_person_edited_is_a_conflict_and_never_overwritten(team, project):
    c = team["contributor"]
    product, comps, _board = parts(c)
    first = run(c, project, {"root": product}, dry_run=False, rules=["mechanical_component"])
    req = next(p for p in first["proposals"] if p["type"] == "element_requirement" and comps[0] in
               [s["key"] for s in p["sources"]])["key"]
    c.patch(f"/projects/{project}/items/{req}", {"title": "Housing shall survive 1 m drops"})
    c.patch(f"/projects/{project}/items/{comps[0]}", {"fields": {"part_number": "HS-88"}})

    for dry in (True, False):
        result = run(c, project, {"root": product}, dry_run=dry, rules=["mechanical_component"])
        conflict = by_action(result, "conflict")
        assert [p["key"] for p in conflict] == [req] and "not overwritten" in conflict[0]["reason"]
        assert result["summary"]["conflict"] == 1 and result["summary"]["update"] == 0
    assert c.get(f"/projects/{project}/items/{req}")["title"] == "Housing shall survive 1 m drops"


def test_a_frozen_derived_item_is_reported_not_changed(team, project):
    c = team["contributor"]
    product, comps, _board = parts(c)
    first = run(c, project, {"root": product}, dry_run=False, rules=["mechanical_component"])
    req = next(p for p in first["proposals"] if p["type"] == "element_requirement" and comps[1] in
               [s["key"] for s in p["sources"]])["key"]
    c.post(f"/projects/{project}/items/{req}/transitions/submit", {})  # in review: frozen
    assert c.get(f"/projects/{project}/items/{req}")["lifecycle"]["frozen"]
    c.patch(f"/projects/{project}/items/{comps[1]}", {"fields": {"part_number": "OR-99"}})
    result = run(c, project, {"root": product}, dry_run=False, rules=["mechanical_component"])
    frozen = by_action(result, "frozen")
    assert [p["key"] for p in frozen] == [req] and "frozen" in frozen[0]["reason"]
    assert result["summary"]["frozen"] == 1 and result["applied"]
    assert c.get(f"/projects/{project}/items/{req}")["title"] == TITLE.format("Part OR-2", "OR-2")


# --- missing values, matches, exclusions ------------------------------------------------------------------------------


def test_a_missing_placeholder_value_skips_the_proposal_with_a_reason(team, project):
    c = team["contributor"]
    product, comps, _ = parts(c, numbers=("HS-1",))
    nameless = new_item(c, project, "system_element", "Seal", parent=product,
                        fields={"level": "component", "discipline": "mechanical"})["key"]
    preview = run(c, project, {"root": product}, rules=["mechanical_component"])
    skipped = by_action(preview, "skipped")
    assert len(skipped) == 1 and skipped[0]["reason"] == f"No value for {{field.part_number}} on {nameless}"
    assert skipped[0]["sources"][0]["key"] == nameless
    link = next(lk for p in preview["proposals"] for lk in p["links"] if lk["from"]["key"] == nameless
                and lk["type"] == "satisfies")
    assert link["action"] == "skipped"
    done = run(c, project, {"root": product}, dry_run=False, rules=["mechanical_component"])
    assert done["applied"]
    titles = [i["title"] for i in c.get(f"/projects/{project}/items?type=element_requirement")["items"]]
    assert titles == [TITLE.format("Part HS-1", "HS-1")]  # never "Seal ( ) shall …"
    assert comps


def test_an_existing_item_with_the_same_code_is_reused_not_duplicated(team, project):
    c = team["contributor"]
    product, comps, _ = parts(c, numbers=("HS-1", "OR-2"))
    mine = new_item(c, project, "function", "Protect the enclosed parts")["key"]  # a person's, same title
    preview = run(c, project, {"root": product}, rules=["mechanical_component"])
    reuse = by_action(preview, "reuse")
    assert [p["key"] for p in reuse] == [mine] and preview["summary"]["reuse"] == 1
    run(c, project, {"root": product}, dry_run=False, rules=["mechanical_component"])
    functions = c.get(f"/projects/{project}/items?type=function")["items"]
    assert [f["key"] for f in functions] == [mine]
    assert functions[0]["version"] == "A.1"  # the person's item is linked, never changed
    for comp in comps:
        assert ("realizes", mine) in linked(c, project, comp)


def test_an_ambiguous_match_is_reported_and_never_guessed(team, project):
    c = team["contributor"]
    product, comps, _ = parts(c, numbers=("HS-1", "OR-2"))
    a = new_item(c, project, "function", "Protect the enclosed parts")["key"]
    b = new_item(c, project, "function", "Protect the enclosed parts")["key"]
    preview = run(c, project, {"root": product}, rules=["mechanical_component"])
    ambiguous = by_action(preview, "ambiguous")
    assert len(ambiguous) == 1 and a in ambiguous[0]["reason"] and b in ambiguous[0]["reason"]
    assert "nothing is guessed" in ambiguous[0]["reason"]
    assert all(lk["action"] == "skipped" for lk in ambiguous[0]["links"])
    done = run(c, project, {"root": product}, dry_run=False, rules=["mechanical_component"])
    assert done["applied"] and done["done"]["created"] == 2  # the two requirements, no function
    assert len(c.get(f"/projects/{project}/items?type=function")["items"]) == 2
    for comp in comps:
        assert not any(t == "realizes" for t, _ in linked(c, project, comp))


def test_excluded_proposals_are_not_applied_and_their_links_are_skipped(team, project):
    c = team["contributor"]
    product, comps, _ = parts(c, numbers=("HS-1", "OR-2"))
    preview = run(c, project, {"root": product}, rules=["mechanical_component"])
    ids = {p["title"]: p["id"] for p in preview["proposals"]}
    # stable between the dry run and the apply, and between two dry runs
    assert ids == {p["title"]: p["id"] for p in run(c, project, {"root": product},
                                                    rules=["mechanical_component"])["proposals"]}
    leave_out = [ids["Protect the enclosed parts"], ids[TITLE.format("Part OR-2", "OR-2")]]
    previewed = run(c, project, {"root": product}, rules=["mechanical_component"], exclude=leave_out)
    assert previewed["summary"]["excluded"] == 2 and previewed["summary"]["create"] == 1
    done = run(c, project, {"root": product}, dry_run=False, rules=["mechanical_component"], exclude=leave_out)
    assert done["done"] == {"created": 1, "updated": 0, "links": 1, "records": 0}
    assert [i["title"] for i in c.get(f"/projects/{project}/items?type=element_requirement")["items"]] == \
        [TITLE.format("Part HS-1", "HS-1")]
    assert c.get(f"/projects/{project}/items?type=function")["items"] == []
    assert not any(t == "realizes" for t, _ in linked(c, project, comps[0]))
    stray = run(c, project, {"root": product}, rules=["mechanical_component"], exclude=["nosuchid"])
    assert any("nosuchid" in w for w in stray["warnings"])


def test_a_link_from_a_frozen_source_is_reported(team, project, admin):
    c = team["contributor"]
    rule = {"key": "fn_satisfies", "label": "Function satisfies a requirement", "scope_types": ["system_element"],
            "when": "field.discipline:mechanical",
            "propose": [{"id": "fn", "type": "function", "identity": "fn:x", "title": "Keep tight",
                         "match": {"field": "title"}},
                        {"id": "req", "type": "element_requirement", "identity": "req:{key}",
                         "title": "{title} shall be tight", "fields": {}},
                        {"link": "satisfies", "from": "fn", "to": "req"}]}
    set_rules(admin, project, [rule])
    product, _comps, _ = parts(c, numbers=("HS-1",))
    fn = new_item(c, project, "function", "Keep tight")["key"]
    c.post(f"/projects/{project}/items/{fn}/transitions/freeze", {})
    result = run(c, project, {"root": product}, dry_run=False)
    link = next(lk for p in result["proposals"] for lk in p["links"] if lk["type"] == "satisfies")
    assert link["action"] == "skipped" and "frozen" in link["reason"] and result["applied"]


def test_two_proposals_of_one_run_with_the_same_match_value_are_not_both_created(team, project, admin):
    c = team["contributor"]
    rule = {"key": "twins", "label": "Two functions with one code", "scope_types": ["system_element"],
            "when": "field.discipline:mechanical",
            "propose": [{"id": "fn", "type": "function", "identity": "fn:{key}", "title": "Same function",
                         "match": {"field": "title"}}]}
    set_rules(admin, project, [rule])
    product, _, _ = parts(c, numbers=("A-1", "B-2"))
    result = run(c, project, {"root": product}, dry_run=False)
    assert result["summary"]["create"] == 1 and result["summary"]["ambiguous"] == 1
    assert "same title 'Same function'" in by_action(result, "ambiguous")[0]["reason"]
    assert len(c.get(f"/projects/{project}/items?type=function")["items"]) == 1


def test_identical_identity_with_different_renderings_warns(team, project, admin):
    c = team["contributor"]
    rule = {"key": "shared", "label": "One shared item", "scope_types": ["system_element"],
            "when": "field.discipline:mechanical",
            "propose": [{"id": "fn", "type": "function", "identity": "fn:shared", "title": "Shared by {title}"}]}
    set_rules(admin, project, [rule])
    product, _, _ = parts(c, numbers=("A-1", "B-2"))
    result = run(c, project, {"root": product})
    assert len(result["proposals"]) == 1 and result["proposals"][0]["title"] == "Shared by Part A-1"
    assert any("renders" in w for w in result["warnings"])


# --- scopes ----------------------------------------------------------------------------------------------------------


def test_scope_by_query_by_keys_and_through_a_link(team, project, admin):
    c = team["contributor"]
    reqs = [new_item(c, project, "system_requirement", f"The range shall be {n} m",
                     fields={"verification_method": "test"})["key"] for n in (10, 20)]
    new_item(c, project, "system_requirement", "Inspect the label", fields={"verification_method": "inspection"})
    by_query = run(c, project, {"query": "type:system_requirement"}, rules=["requirement_test"])
    assert by_query["summary"]["create"] == 2  # the inspection requirement does not match the rule's condition
    by_object = run(c, project, {"query": {"types": ["system_requirement"]}}, rules=["requirement_test"])
    assert by_object["summary"]["create"] == 2
    by_keys = run(c, project, {"keys": [reqs[0].lower()]}, rules=["requirement_test"])
    assert by_keys["summary"]["create"] == 1
    done = run(c, project, {"keys": reqs}, dry_run=False, rules=["requirement_test"])
    assert done["done"]["created"] == 2 and done["done"]["links"] == 2
    case = c.get(f"/projects/{project}/items?type=test_case&q=10 m")["items"][0]
    assert case["title"] == "Verify: The range shall be 10 m"
    detail = c.get(f"/projects/{project}/items/{case['key']}")
    assert detail["fields"]["test_steps"][0] == {"step": f"Prepare the item under test as required for {reqs[0]}",
                                                 "expected": "The item is ready for the check"}
    assert detail["fields"]["test_steps"][1]["expected"] == f"{reqs[0]} is met"
    assert linked(c, project, reqs[0], "incoming") == {("verifies", case["key"])}

    # through: from the structure to the functions its elements realise
    product, _comps, _ = parts(c, numbers=("HS-1",))
    run(c, project, {"root": product}, dry_run=False, rules=["mechanical_component"])
    through_rule = {"key": "per_function", "label": "A requirement per function", "scope_types": ["function"],
                    "propose": [{"id": "r", "type": "element_requirement", "identity": "r:{key}",
                                 "title": "{title} shall be verified", "fields": {}},
                                {"link": "satisfies", "from": "source", "to": "r"}]}
    set_rules(admin, project, [through_rule])
    nothing = run(c, project, {"root": product})
    assert nothing["proposals"] == []  # the structure holds no function; they are one `realizes` step away
    stepped = run(c, project, {"root": product, "through": "realizes"})
    assert [p["title"] for p in stepped["proposals"]] == ["Protect the enclosed parts shall be verified"]
    run(c, project, {"root": product, "through": "realizes"}, dry_run=False)
    run(c, project, {"keys": [reqs[0]], "through": "satisfies:in"}, expect=200)  # the backwards direction parses
    run(c, project, {"root": product, "through": "nosuchlink"}, expect=422)


# --- refusals --------------------------------------------------------------------------------------------------------


def test_viewers_and_outsiders_are_refused(team, project, make_user, db):
    product, _, _ = parts(team["contributor"])
    for dry in (True, False):
        assert run(team["viewer"], project, {"root": product}, dry_run=dry, expect=403)["error"]["code"] == "forbidden"
    outsider, _ = make_user()
    run(outsider, project, {"root": product}, expect=404)
    outsider.get(f"/projects/{project}/derivation/rules", expect=404)
    rules = team["viewer"].get(f"/projects/{project}/derivation/rules")  # the rules are part of the readable model
    assert [r["key"] for r in rules["rules"]] == ["electronics_module", "mechanical_component", "requirement_test"]
    assert all(r["state"] == "valid" and r["problems"] == [] for r in rules["rules"])
    assert counts(db)["refs"] == 0
    assert run(team["contributor"], project, {"root": product}, rules=["mechanical_component"])["summary"]["create"]


def test_a_root_or_keys_of_another_project_are_not_found(team, project, admin):
    c = team["contributor"]
    admin.post("/projects", {"key": "PY", "name": "Other", "template": "systems_engineering"})
    other = new_item(admin, "PY", "function", "Elsewhere")["key"]  # FN-1: PX has no function yet
    run(c, project, {"root": other}, expect=404)
    run(c, project, {"keys": [other]}, expect=404)
    run(c, project, {"root": "SE-9999"}, expect=404)
    run(c, project, {"root": other}, dry_run=False, expect=404)
    assert [i["title"] for i in admin.get("/projects/PY/items?type=function")["items"]] == ["Elsewhere"]


def test_a_scope_needs_exactly_one_source_and_known_rules(team, project):
    c = team["contributor"]
    product, _, _ = parts(c)
    run(c, project, {}, expect=422)
    run(c, project, {"root": product, "keys": [product]}, expect=422)
    assert "nosuch" in run(c, project, {"root": product}, rules=["nosuch"], expect=422)["error"]["message"]


def test_a_project_without_rules_says_so(admin, make_user):
    admin.post("/projects", {"key": "LR", "name": "Lean", "template": "lean_requirements"})
    c, _ = make_user("contributor", "LR")
    rules = c.get("/projects/LR/derivation/rules")
    assert rules["rules"] == []
    assert "no derivation rules" in run(c, "LR", {"keys": ["REQ-1"]}, expect=422)["error"]["message"]


def test_more_proposals_than_the_cap_are_refused(team, project, monkeypatch):
    c = team["contributor"]
    product, _, _ = parts(c)
    monkeypatch.setattr(service, "MAX_PROPOSALS", 4)
    refused = run(c, project, {"root": product}, rules=["mechanical_component"], expect=422)
    assert "more than 4 proposals" in refused["error"]["message"]
    run(c, project, {"root": product}, dry_run=False, rules=["mechanical_component"], expect=422)
    assert c.get(f"/projects/{project}/items?type=function")["items"] == []
    monkeypatch.setattr(service, "MAX_PROPOSALS", 2000)
    monkeypatch.setattr(service, "MAX_SCOPE", 3)
    assert "more than 3 items" in run(c, project, {"root": product}, expect=422)["error"]["message"]


def test_invalid_field_values_skip_the_proposal(team, project, admin):
    c = team["contributor"]
    rule = {"key": "estimates", "label": "Estimate from the part number", "scope_types": ["system_element"],
            "when": "field.discipline:mechanical",
            "propose": [{"id": "r", "type": "element_requirement", "identity": "r:{key}", "title": "{title}",
                         "fields": {"estimate": "{field.part_number}"}}]}
    set_rules(admin, project, [rule])
    product, _, _ = parts(c, numbers=("12", "HS-1"))
    result = run(c, project, {"root": product})
    assert result["summary"]["create"] == 1 and result["summary"]["skipped"] == 1
    assert by_action(result, "skipped")[0]["reason"].startswith("Invalid values:")
    assert by_action(result, "create")[0]["fields"] == {"estimate": 12.0}


def test_the_derivation_record_cannot_be_removed(team, project):
    c = team["contributor"]
    product, comps, _ = parts(c, numbers=("HS-1",))
    done = run(c, project, {"root": product}, dry_run=False, rules=["mechanical_component"])
    req = next(p["key"] for p in done["proposals"] if p["type"] == "element_requirement")
    refs = c.get(f"/projects/{project}/items/{req}/external-refs")
    ref = next(r for r in refs if r["system"] == "derive")
    assert ref["data"]["rule"] == "mechanical_component" and ref["status"] == "derived"
    assert c.delete(f"/projects/{project}/items/{req}/external-refs/{ref['id']}", expect=409)["error"]["code"] \
        == "conflict"
    assert any(r["system"] == "derive" for r in c.get(f"/projects/{project}/items/{req}/external-refs"))
    assert comps


def test_a_deleted_derived_item_is_not_created_again(team, project):
    c = team["contributor"]
    product, _, _ = parts(c, numbers=("HS-1",))
    done = run(c, project, {"root": product}, dry_run=False, rules=["mechanical_component"])
    req = next(p["key"] for p in done["proposals"] if p["type"] == "element_requirement")
    team["manager"].delete(f"/projects/{project}/items/{req}")
    again = run(c, project, {"root": product}, dry_run=False, rules=["mechanical_component"])
    skipped = by_action(again, "skipped")
    assert len(skipped) == 1 and "was deleted" in skipped[0]["reason"] and again["done"]["created"] == 0


def test_german_reasons(team, project):
    c = team["contributor"]
    product, _, _ = parts(c, numbers=("HS-1",))
    nameless = new_item(c, project, "system_element", "Seal", parent=product,
                        fields={"level": "component", "discipline": "mechanical"})["key"]
    result = c.post(RUN.format(project), {"scope": {"root": product}, "rules": ["mechanical_component"]},
                    headers={"Accept-Language": "de"})
    assert by_action(result, "skipped")[0]["reason"] == f"Kein Wert für {{field.part_number}} bei {nameless}"


# --- the rules in the model ------------------------------------------------------------------------------------------


def rule(**changes):
    base = {"key": "r1", "label": "Rule one", "scope_types": ["system_element"], "when": "field.discipline:hardware",
            "propose": [{"id": "fn", "type": "function", "identity": "fn:a", "title": "A function",
                         "match": {"field": "title"}},
                        {"link": "realizes", "from": "source", "to": "fn"}]}
    base.update(changes)
    return base


def entry(**changes):
    return {"id": "fn", "type": "function", "identity": "fn:a", "title": "A function", **changes}


@pytest.mark.parametrize("bad, fragment", [
    (rule(propose=[entry(type="gadget")]), "unknown item type 'gadget'"),
    (rule(scope_types=["gadget"]), "unknown item type 'gadget' in scope_types"),
    (rule(propose=[entry(fields={"colour": "red"})]), "unknown field 'colour'"),
    (rule(propose=[entry(), {"link": "inspires", "from": "source", "to": "fn"}]), "unknown link type 'inspires'"),
    (rule(propose=[entry(), {"link": "verifies", "from": "source", "to": "fn"}]),
     "link type 'verifies' does not allow system_element -> function"),
    (rule(propose=[entry(), {"link": "realizes", "from": "fn", "to": "source"}]),
     "link type 'realizes' does not allow function -> system_element"),
    (rule(propose=[entry(title="Function of {owner}")]), "placeholder '{owner}' is not allowed"),
    (rule(propose=[entry(title="Function of {field.nosuchfield}")]), "names a field that no scope type has"),
    (rule(propose=[entry(title="Function {title")]), "single '{'"),
    (rule(propose=[entry(), {"link": "realizes", "from": "source", "to": "ghost"}]), "'ghost', which is neither"),
    (rule(propose=[entry(), {"link": "realizes", "from": "source", "to": "source"}]), "'from' and 'to' are the same"),
    (rule(when="field.nosuch:1"), "when: Unknown field 'nosuch'"),
    (rule(when="just words"), "when: free text"),
    (rule(propose=[entry(type="element_requirement", fields={"priority": "must"}, match={"field": "discipline"})]),
     "match field 'discipline' must be set in fields"),
    (rule(propose=[entry(fields={"function_kind": "x"})]), "unknown field 'function_kind'"),
    (rule(propose=[entry(), entry(identity="fn:b")]), "the id is used twice"),
    (rule(propose=[entry(), entry(id="fn2")]), "the identity 'fn:a' is used by another entry"),
    (rule(propose=[entry(id="source")]), "'source' is reserved"),
    (rule(propose=[]), "propose"),
    (rule(extra="x"), "extra"),
])
def test_invalid_rules_are_refused_on_save_with_the_rule_key(admin, project, bad, fragment):
    refused = set_rules(admin, project, [bad], expect=422)
    messages = " | ".join(e["msg"] for e in refused["error"]["details"]["errors"])
    assert "r1" in messages and fragment in messages, messages
    assert admin.get(f"/projects/{project}/config")["config"]["derivation_rules"][0]["key"] == "electronics_module"


def test_duplicate_rule_keys_and_too_many_rules_are_refused(admin, project):
    messages = lambda r: " | ".join(e["msg"] for e in r["error"]["details"]["errors"])  # noqa: E731
    assert "duplicate derivation rule key 'r1'" in messages(set_rules(admin, project, [rule(), rule()], expect=422))
    many = [rule(key=f"r{n}") for n in range(51)]
    assert "too many derivation rules: 51 (at most 50)" in messages(set_rules(admin, project, many, expect=422))
    assert set_rules(admin, project, [rule(key=f"r{n}") for n in range(50)])["config"]["derivation_rules"]


def test_a_rule_that_stops_fitting_the_model_stays_invalid_and_is_not_run(team, project, admin):
    """Changing the model, or taking over a template's additions, never fails because of a rule that was already there:
    the rule is kept, listed as invalid with its reason, and not run."""
    c = team["contributor"]
    cfg = admin.get(f"/projects/{project}/config")["config"]
    cfg["link_types"] = [lt for lt in cfg["link_types"] if lt["key"] != "verifies"]
    for t in cfg["item_types"]:
        if t["key"] == "test_case":
            t["fields"] = [f for f in t["fields"] if f["key"] != "test_steps"]
    saved = admin.put(f"/projects/{project}/config", {"config": cfg})  # the rules were there before: not refused
    assert [r["key"] for r in saved["config"]["derivation_rules"]] == [
        "electronics_module", "mechanical_component", "requirement_test"]
    listed = {r["key"]: r for r in c.get(f"/projects/{project}/derivation/rules")["rules"]}
    assert listed["requirement_test"]["state"] == "invalid"
    assert "unknown field 'test_steps'" in " ".join(listed["requirement_test"]["problems"])
    assert listed["mechanical_component"]["state"] == "valid"

    product, _, _ = parts(c, numbers=("HS-1",))
    named = run(c, project, {"root": product}, rules=["requirement_test"], expect=422)
    assert "does not fit this project's model" in named["error"]["message"]
    every = run(c, project, {"root": product})
    assert any("requirement_test" in w and "was not run" in w for w in every["warnings"])
    assert every["proposals"] and "requirement_test" not in {p["rule"] for p in every["proposals"]}

    # a manager who changes the broken rule, or adds a new broken one, is refused with its key
    cfg2 = json.loads(json.dumps(saved["config"]))
    cfg2["derivation_rules"] = [{**r, "label": "Renamed"} if r["key"] == "requirement_test" else r
                              for r in cfg2["derivation_rules"]]
    refused = admin.put(f"/projects/{project}/config", {"config": cfg2}, expect=422)
    assert "derivation rule 'requirement_test'" in " ".join(e["msg"] for e in refused["error"]["details"]["errors"])
    admin.put(f"/projects/{project}/config", {"config": saved["config"]})  # the unchanged rule is accepted again

    # taking over the template's additions does not fail either (it brings the link and the field back)
    admin.post(f"/projects/{project}/template-updates", {})
    listed = {r["key"]: r for r in c.get(f"/projects/{project}/derivation/rules")["rules"]}
    assert listed["requirement_test"]["state"] == "valid"


def test_a_valid_rule_round_trips_through_the_model(admin, project):
    saved = set_rules(admin, project, [rule()])["config"]["derivation_rules"][0]
    assert saved["propose"][1] == {"link": "realizes", "from": "source", "to": "fn", "attributes": {}}
    again = admin.get(f"/projects/{project}/config")["config"]["derivation_rules"]
    assert again == [saved]
    cfg = admin.get(f"/projects/{project}/config")["config"]
    admin.put(f"/projects/{project}/config", {"config": cfg})  # the dumped form is valid input


def test_placeholders_outside_the_whitelist_and_braces():
    assert placeholders("{key} {title} {field.part_number} {{literal}}") == ["key", "title", "field.part_number"]
    for bad in ("{owner}", "{field.}", "{Field.x}", "{field.a b}", "{}", "x } y", "{ key }"):
        with pytest.raises(ValueError):
            placeholders(bad)


# --- gate additions: limits and checks the chapter promises ------------------------------------------------------------


def test_more_than_20_entries_in_one_rule_are_refused(admin, project):
    many = [entry(id=f"f{n}", identity=f"fn:{n}") for n in range(21)]
    refused = set_rules(admin, project, [rule(propose=many)], expect=422)
    assert "r1" in " | ".join(e["msg"] for e in refused["error"]["details"]["errors"]) or refused["error"]
    ok = [entry(id=f"f{n}", identity=f"fn:{n}") for n in range(20)]
    assert set_rules(admin, project, [rule(propose=ok)])["config"]["derivation_rules"]


@pytest.mark.parametrize("fields, fragment", [
    ({"priority": "urgent"}, "priority"),                      # an option the field does not have
    ({"discipline": "alchemy"}, "discipline"),                 # likewise
    ({"estimate": -1}, "estimate"),                            # below the field's minimum
])
def test_a_constant_the_field_would_refuse_is_refused_on_save(admin, project, fields, fragment):
    bad = rule(propose=[entry(type="element_requirement", fields=fields)])
    refused = set_rules(admin, project, [bad], expect=422)
    messages = " | ".join(e["msg"] for e in refused["error"]["details"]["errors"])
    assert "r1" in messages and fragment in messages, messages


def test_only_a_manager_can_put_rules_into_the_model(team, project, admin):
    cfg = admin.get(f"/projects/{project}/config")["config"]
    cfg["derivation_rules"] = [rule()]
    for role in ("contributor", "viewer"):
        team[role].put(f"/projects/{project}/config", {"config": cfg}, expect=403)
    assert admin.get(f"/projects/{project}/config")["config"]["derivation_rules"][0]["key"] == "electronics_module"


def test_an_unknown_through_link_type_is_refused_and_nothing_is_written(team, project, db):
    c = team["contributor"]
    product, _, _ = parts(c)
    before = counts(db)
    for through in ("inspires", "realizes:sideways"):
        refused = run(c, project, {"root": product, "through": through}, dry_run=False, expect=422)
        assert "Unknown link type" in refused["error"]["message"]
    assert counts(db) == before


# --- an apply is bound to what the person previewed ---------------------------------------------------------------


def _confirmed(preview):
    return {p["id"]: p["digest"] for p in preview["proposals"]}


def test_an_apply_without_the_confirmed_preview_is_refused(team, project, db):
    c = team["contributor"]
    product, _, _ = parts(c)
    before = counts(db)
    refused = run(c, project, {"root": product}, dry_run=False, confirm=None, expect=422)
    assert "confirm" in refused["error"]["message"]
    assert counts(db) == before


def test_what_changed_since_the_preview_is_not_applied_and_answers_409(team, project, db):
    c = team["contributor"]
    product, comps, _ = parts(c, numbers=("HS-1", "OR-2"))
    preview = run(c, project, {"root": product}, rules=["mechanical_component"])
    confirmed = _confirmed(preview)
    # a component that appeared under the root after the preview: nobody confirmed what it would derive
    new_item(c, project, "system_element", "Part LID-5", parent=product,
             fields={"level": "component", "discipline": "mechanical", "part_number": "LID-5"})
    before = counts(db)
    stale = run(c, project, {"root": product}, dry_run=False, rules=["mechanical_component"], confirm=confirmed,
                expect=409)
    assert "preview is out of date" in stale["error"]["message"] and stale["error"]["details"]["stale"]
    assert counts(db) == before and c.get(f"/projects/{project}/items?type=function")["items"] == []
    # a fresh preview of what is there now is applied
    run(c, project, {"root": product}, dry_run=False, rules=["mechanical_component"])
    assert len(c.get(f"/projects/{project}/items?type=element_requirement")["items"]) == 3


def test_a_changed_part_number_after_the_preview_is_refused(team, project, db):
    c = team["contributor"]
    product, comps, _ = parts(c, numbers=("HS-1",))
    confirmed = _confirmed(run(c, project, {"root": product}, rules=["mechanical_component"]))
    c.patch(f"/projects/{project}/items/{comps[0]}", {"fields": {"part_number": "HS-99"}})
    before = counts(db)
    run(c, project, {"root": product}, dry_run=False, rules=["mechanical_component"], confirm=confirmed, expect=409)
    assert counts(db) == before


def test_a_rule_edited_under_the_same_key_after_the_preview_is_refused(team, project, admin, db):
    c = team["contributor"]
    product, _, _ = parts(c, numbers=("HS-1",))
    confirmed = _confirmed(run(c, project, {"root": product}, rules=["mechanical_component"]))
    cfg = admin.get(f"/projects/{project}/config")["config"]
    rule_ = next(r for r in cfg["derivation_rules"] if r["key"] == "mechanical_component")
    for entry in rule_["propose"]:
        if entry.get("id") == "req":
            entry["fields"]["priority"] = "must"  # the same key, other content
    admin.put(f"/projects/{project}/config", {"config": cfg})
    before = counts(db)
    run(c, project, {"root": product}, dry_run=False, rules=["mechanical_component"], confirm=confirmed, expect=409)
    assert counts(db) == before


def test_a_partial_confirmation_applies_nothing_it_does_not_cover(team, project, db):
    c = team["contributor"]
    product, _, _ = parts(c, numbers=("HS-1", "OR-2"))
    confirmed = _confirmed(run(c, project, {"root": product}, rules=["mechanical_component"]))
    some = dict(list(confirmed.items())[:1])
    before = counts(db)
    run(c, project, {"root": product}, dry_run=False, rules=["mechanical_component"], confirm=some, expect=409)
    assert counts(db) == before
    # what is left out on purpose needs no confirmation
    preview = run(c, project, {"root": product}, rules=["mechanical_component"])
    only = next(p for p in preview["proposals"] if p["type"] == "element_requirement" and "OR-2" in p["title"])
    keep = {only["id"]: only["digest"]}
    leave = [p["id"] for p in preview["proposals"] if p["id"] not in keep]
    done = run(c, project, {"root": product}, dry_run=False, rules=["mechanical_component"], confirm=keep,
               exclude=leave)
    assert done["done"]["created"] == 1


def test_a_changed_source_is_not_hidden_by_an_unchanged_digest_elsewhere(team, project, db):
    """Identical preview and apply are applied; the digest of one proposal does not stand in for another."""
    c = team["contributor"]
    product, _, _ = parts(c, numbers=("HS-1", "OR-2"))
    preview = run(c, project, {"root": product}, rules=["mechanical_component"])
    again = run(c, project, {"root": product}, rules=["mechanical_component"])
    assert _confirmed(preview) == _confirmed(again)  # deterministic
    assert len(set(_confirmed(preview).values())) == len(preview["proposals"])
    done = run(c, project, {"root": product}, dry_run=False, rules=["mechanical_component"], confirm=_confirmed(preview))
    assert done["applied"] and done["done"]["created"] == 3


# --- caps, audit of record updates, rule checks, strict scope -------------------------------------------------------


def test_links_and_evaluations_count_against_the_caps(team, project, monkeypatch):
    c = team["contributor"]
    product, _, _ = parts(c)
    monkeypatch.setattr(service, "MAX_LINKS", 3)
    assert "more than 3 links" in run(c, project, {"root": product}, rules=["mechanical_component"],
                                      expect=422)["error"]["message"]
    monkeypatch.setattr(service, "MAX_LINKS", 5000)
    monkeypatch.setattr(service, "MAX_EVALUATIONS", 5)
    assert "more than 5 entries" in run(c, project, {"root": product}, rules=["mechanical_component"],
                                        expect=422)["error"]["message"]
    monkeypatch.setattr(service, "MAX_EVALUATIONS", 20000)
    monkeypatch.setattr(service, "MAX_SCOPE", 3)  # checked right after the structure is read, also with 'through'
    assert "more than 3 items" in run(c, project, {"root": product, "through": "realizes"},
                                      expect=422)["error"]["message"]


def test_a_new_source_on_an_unchanged_item_is_audited(team, project, admin, db):
    c = team["contributor"]
    only_fn = {"key": "only_fn", "label": "A shared function", "scope_types": ["system_element"],
               "when": "field.discipline:mechanical",
               "propose": [{"id": "fn", "type": "function", "identity": "fn:shared", "title": "Shared function"}]}
    set_rules(admin, project, [only_fn])
    product, _, _ = parts(c, numbers=("HS-1",))
    run(c, project, {"root": product}, dry_run=False)
    new_item(c, project, "system_element", "Part OR-2", parent=product,
             fields={"level": "component", "discipline": "mechanical", "part_number": "OR-2"})
    audits = db.scalar(select(func.count()).select_from(AuditEntry).where(AuditEntry.action == "derivation.applied"))
    db.rollback()
    done = run(c, project, {"root": product}, dry_run=False)
    assert done["done"] == {"created": 0, "updated": 0, "links": 0, "records": 1}
    after = db.scalar(select(func.count()).select_from(AuditEntry).where(AuditEntry.action == "derivation.applied"))
    assert after == audits + 1


def test_a_user_typed_link_attribute_in_a_rule_is_refused_not_a_500(admin, project):
    cfg = admin.get(f"/projects/{project}/config")["config"]
    for lt in cfg["link_types"]:
        if lt["key"] == "realizes":
            lt["attributes"].append({"key": "steward", "label": "Steward", "type": "user"})
    admin.put(f"/projects/{project}/config", {"config": cfg})
    bad = rule(key="stewarded")
    bad["propose"][1]["attributes"] = {"steward": "somebody"}
    refused = set_rules(admin, project, [bad], expect=422)
    text = " ".join(e["msg"] for e in refused["error"]["details"]["errors"])
    assert "derivation rule 'stewarded'" in text and "attribute 'steward' cannot be set by a rule" in text


def test_an_unknown_key_in_the_scope_is_refused_not_dropped(team, project):
    c = team["contributor"]
    parts(c)
    for scope in ({"query": {"keys": ["SE-1"]}}, {"query": {"q": "x", "bogus": 1}}, {"keys": ["SE-1"], "bogus": 1}):
        assert run(c, project, scope, expect=422)["error"]["code"] == "validation_failed"
    ok = run(c, project, {"query": {"types": ["system_element"], "conditions": []}})
    assert ok["summary"]["sources"] > 0


def test_an_apply_near_the_caps_needs_no_savepoint_per_link(team, project, db):
    """A thousand components -> about a thousand requirements and two thousand links in one apply."""
    import time

    from sqlalchemy import event

    from almlight.core.db import get_engine

    c = team["contributor"]
    product, _, _ = parts(c, numbers=())
    for n in range(1000):
        new_item(c, project, "system_element", f"Part {n}", parent=product,
                 fields={"level": "component", "discipline": "mechanical", "part_number": f"P-{n}"})
    savepoints: list[str] = []

    def count(conn, cursor, statement, *_):  # noqa: ANN001
        if statement.startswith("SAVEPOINT"):
            savepoints.append(statement)

    preview = run(c, project, {"root": product}, rules=["mechanical_component"])
    assert preview["summary"]["create"] == 1001
    event.listen(get_engine(), "before_cursor_execute", count)
    try:
        start = time.monotonic()
        done = run(c, project, {"root": product}, dry_run=False, rules=["mechanical_component"],
                   confirm=_confirmed(preview))
        seconds = time.monotonic() - start
    finally:
        event.remove(get_engine(), "before_cursor_execute", count)
    print(f"\n[measured] apply of {done['done']['created']} items and {done['done']['links']} links: "
          f"{seconds:.1f} s, {len(savepoints)} savepoint(s)")
    assert done["done"]["created"] == 1001 and done["done"]["links"] == 2000
    assert len(savepoints) <= 2  # the apply's own, not one per link


# --- template updates offer the shipped rules ----------------------------------------------------------------------


def _drop_rules(admin, project, keep=()):
    cfg = admin.get(f"/projects/{project}/config")["config"]
    cfg["derivation_rules"] = [r for r in cfg["derivation_rules"] if r["key"] in keep]
    admin.put(f"/projects/{project}/config", {"config": cfg})
    return cfg


def test_template_updates_offer_and_take_over_the_shipped_rules(admin, project):
    """A project made from an older template has no rules: the additions include them, and taking them over works."""
    _drop_rules(admin, project)
    offered = admin.get(f"/projects/{project}/template-updates")
    assert [r["key"] for r in offered["derivation_rules"]] == ["electronics_module", "mechanical_component",
                                                              "requirement_test"]
    assert offered["count"] >= 3
    admin.post(f"/projects/{project}/template-updates", {})
    cfg = admin.get(f"/projects/{project}/config")["config"]
    assert [r["key"] for r in cfg["derivation_rules"]] == ["electronics_module", "mechanical_component",
                                                          "requirement_test"]
    assert admin.get(f"/projects/{project}/template-updates")["count"] == 0
    listed = admin.get(f"/projects/{project}/derivation/rules")["rules"]
    assert all(r["state"] == "valid" for r in listed)


def test_template_updates_never_replace_a_rule_the_project_has(admin, project):
    cfg = _drop_rules(admin, project, keep=("mechanical_component",))
    cfg["derivation_rules"][0]["label"] = "Our own housing rule"
    admin.put(f"/projects/{project}/config", {"config": cfg})
    offered = admin.get(f"/projects/{project}/template-updates")
    assert [r["key"] for r in offered["derivation_rules"]] == ["electronics_module", "requirement_test"]
    assert any("mechanical_component" in s and "kept" in s for s in offered["skipped"])
    admin.post(f"/projects/{project}/template-updates", {})
    rules = {r["key"]: r for r in admin.get(f"/projects/{project}/config")["config"]["derivation_rules"]}
    assert rules["mechanical_component"]["label"] == "Our own housing rule" and len(rules) == 3


def test_a_shipped_rule_that_does_not_fit_the_model_is_skipped_with_a_reason(admin, project):
    """The takeover brings missing types back, but not where the prefix is taken: the rule that needs it is skipped."""
    cfg = admin.get(f"/projects/{project}/config")["config"]
    cfg["derivation_rules"] = []
    for t in cfg["item_types"]:
        if t["key"] == "test_case":
            t["key"], t["label"] = "tc_other", "Other test case"  # keeps the prefix TC
    for lt in cfg["link_types"]:
        lt["sources"] = ["tc_other" if x == "test_case" else x for x in lt["sources"]]
        lt["targets"] = ["tc_other" if x == "test_case" else x for x in lt["targets"]]
    admin.put(f"/projects/{project}/config", {"config": cfg})
    offered = admin.get(f"/projects/{project}/template-updates")
    assert "requirement_test" not in [r["key"] for r in offered["derivation_rules"]]
    assert {"electronics_module", "mechanical_component"} <= {r["key"] for r in offered["derivation_rules"]}
    assert any("requirement_test" in s and "does not fit the model" in s for s in offered["skipped"])
    admin.post(f"/projects/{project}/template-updates", {})  # the takeover itself is not refused
    keys = {r["key"] for r in admin.get(f"/projects/{project}/config")["config"]["derivation_rules"]}
    assert "requirement_test" not in keys and "mechanical_component" in keys


# --- a person's edit at the same moment -------------------------------------------------------------------------------


def test_an_edit_made_between_the_plan_and_the_write_wins_over_the_rerun(team, project, db):
    """The plan saw the derived item as untouched; a person saved it before the write. The re-run must not overwrite
    that edit: the conflict is reported, and nothing of the run is kept."""
    from almlight.core.db import session_factory
    from almlight.modules.identity.models import User
    from almlight.modules.projects.models import Project

    c = team["contributor"]
    product, comps, _board = parts(c)
    first = run(c, project, {"root": product}, dry_run=False, rules=["mechanical_component"])
    req = next(p for p in first["proposals"] if p["type"] == "element_requirement" and comps[0] in
               [s["key"] for s in p["sources"]])["key"]
    c.patch(f"/projects/{project}/items/{comps[0]}", {"fields": {"part_number": "HS-77"}})  # the source changed
    scope = service.Scope(root=product)
    with session_factory()() as s:
        proj = s.scalars(select(Project).where(Project.key == project)).one()
        user = s.scalars(select(User).where(User.username == "carla")).one()
        plan = service.build_plan(s, proj, user, scope, ["mechanical_component"], [], None)
        assert [g.item.key for g in plan.groups if g.action == "update"] == [req]  # the plan would update it
        c.patch(f"/projects/{project}/items/{req}", {"title": "Housing shall survive 1 m drops"})  # a person, now
        result = service.apply_plan(s, proj, user, plan, scope)
        s.rollback()
    assert result["applied"] is False and result["counts"]["updated"] == 0
    assert any("changed by someone else" in e for e in result["errors"])
    item = c.get(f"/projects/{project}/items/{req}")
    assert item["title"] == "Housing shall survive 1 m drops"
    assert len(c.get(f"/projects/{project}/items/{req}/versions")) == 2  # the creation and the person's edit only
    # and the next preview reports the person's edit as a conflict, as before
    assert run(c, project, {"root": product}, rules=["mechanical_component"])["summary"]["conflict"] == 1
