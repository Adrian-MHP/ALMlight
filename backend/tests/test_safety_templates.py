"""The Safety & Security template family: five process templates oriented to ISO 26262 (with SOTIF), ISO/SAE 21434,
IEC 62443, IEC 61508 and the combined automotive co-engineering template.

The templates structure work products; they ship no standard text and no official table. Every rating table is an
EXAMPLE per an organisation's policy. Generic checks run over all five; the hand-calculated items, the medini import and
the negative link/pattern/range tests follow below."""

from __future__ import annotations

import json
import re

import connector_fixtures as fx
import pytest
import yaml
from conftest import new_item

from almlight.modules.projects.metamodel import (
    TEMPLATES_DIR,
    ProjectTemplate,
    dump_config,
    load_template_file,
)

FILES = {
    "iso26262_functional_safety": "iso26262-functional-safety.yaml",
    "iso21434_cybersecurity": "iso21434-cybersecurity.yaml",
    "iec62443_industrial_security": "iec62443-industrial-security.yaml",
    "iec61508_functional_safety": "iec61508-functional-safety.yaml",
    "automotive_safety_security": "automotive-safety-security.yaml",
}
KEYS = list(FILES)
A, B, C, D, E = KEYS

# The registry of item types: the same key has the same prefix in every template, so the combined template is a union.
REGISTRY = {
    "item": "ITM", "hazard": "HAZ", "safety_goal": "SG", "functional_safety_requirement": "FSR",
    "technical_safety_requirement": "TSR", "hardware_safety_requirement": "HWSR",
    "software_safety_requirement": "SWSR", "safety_mechanism": "SM", "safety_validation": "SVAL",
    "triggering_condition": "TRC", "functional_insufficiency": "FIN", "sotif_scenario": "SCN", "risk": "RSK",
    "system_requirement": "SYS", "asset": "AST", "damage_scenario": "DMG", "threat_scenario": "THR",
    "attack_path": "ATK", "cs_risk": "CRK", "cybersecurity_goal": "CSG", "cybersecurity_claim": "CSC",
    "cybersecurity_requirement": "CSR", "cybersecurity_control": "CTL", "vulnerability": "VUL",
    "sbom_component": "SBOM", "system_under_consideration": "SUC", "zone": "ZON", "conduit": "CND",
    "cyber_risk": "CRR", "system_security_requirement": "SSRQ", "component_security_requirement": "CSRQ",
    "countermeasure": "CTM", "safety_function": "SF", "safety_requirement": "SRQ",
    # backbone
    "specification": "SPEC", "heading": "H", "test_case": "TC", "test_run": "TR", "test_run_template": "TRT",
    "problem_report": "PR", "change_request": "CR", "change_order": "CO", "document": "DOC", "release": "REL",
    "task": "TSK", "function": "FN", "system_element": "SE", "interface": "IF", "diagram": "DIA",
}
BACKBONE_TYPES = ["specification", "heading", "function", "system_element", "interface", "diagram", "test_case",
                  "test_run", "test_run_template", "problem_report", "change_request", "change_order", "document",
                  "release", "task"]
BACKBONE_LINKS = ["contains", "derives_from", "satisfies", "realizes", "connects", "verifies", "documented_by",
                  "affects", "implements", "escalates_to", "relates_to", "mitigated_by", "risk_for", "planned_in",
                  "created_from", "part_of", "depends_on"]
MARKER = "example per the organisation's risk policy"


class _UniqueKeys(yaml.SafeLoader):
    """Safe loader that refuses a repeated mapping key (PyYAML would silently keep the last one)."""


def _mapping(loader, node, deep=False):
    seen: set = set()
    for key_node, _ in node.value:
        key = loader.construct_object(key_node, deep=deep)
        if key in seen:
            raise yaml.constructor.ConstructorError(None, None, f"duplicate key {key!r}", key_node.start_mark)
        seen.add(key)
    return yaml.SafeLoader.construct_mapping(loader, node, deep)


_UniqueKeys.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _mapping)


def text_of(key: str) -> str:
    return (TEMPLATES_DIR / FILES[key]).read_text(encoding="utf-8")


def tpl(key: str) -> ProjectTemplate:
    return load_template_file(TEMPLATES_DIR / FILES[key])


def backbone() -> ProjectTemplate:
    return load_template_file(TEMPLATES_DIR / "systems-engineering.yaml")


def matrix_fields(t: ProjectTemplate):
    return [(it, f) for it in t.item_types for f in it.fields if f.matrix]


def scored_fields(t: ProjectTemplate):
    return [(it, f) for it in t.item_types for f in it.fields if f.type == "enum" and any(o.value is not None for o in f.options)]


def model_strings(t: ProjectTemplate) -> set[str]:
    """Every text of the model a user can see in a translatable place (labels, help, descriptions, options, states)."""
    out: set[str] = {t.label, t.description or ""}
    for it in t.item_types:
        out |= {it.label, it.description or ""}
        for f in it.fields:
            out |= {f.label, f.help or ""} | {o.label for o in f.options}
    for lt in t.link_types:
        out |= {lt.label, lt.reverse_label, lt.description or ""}
        for f in lt.attributes:
            out |= {f.label, f.help or ""} | {o.label for o in f.options}
    for w in t.workflows:
        out.add(w.label)
        out |= {s.label for s in w.states} | {x.label for x in w.transitions}
    return {s for s in out if re.search(r"[A-Za-z]", s)}


# --- generic checks over the five templates ---------------------------------------------------------------------------


@pytest.mark.parametrize("key", KEYS)
def test_template_loads_validates_and_has_no_repeated_yaml_key(key):
    yaml.load(text_of(key), Loader=_UniqueKeys)  # noqa: S506 - a safe loader subclass
    t = tpl(key)
    assert t.key == key and t.version == 1 and t.revision_scheme == "letters"
    assert t.label and t.description


@pytest.mark.parametrize("key", KEYS)
def test_category_and_standards(key):
    t = tpl(key)
    assert t.category == "safety_security" and t.standards
    assert len(t.standards) <= 8 and all(0 < len(s) <= 60 for s in t.standards)


def test_the_three_general_templates_say_so():
    for name in ("systems-engineering", "lean-requirements", "function-oriented"):
        raw = yaml.safe_load((TEMPLATES_DIR / f"{name}.yaml").read_text(encoding="utf-8"))
        assert raw["category"] == "general", name


@pytest.mark.parametrize("key", KEYS)
def test_registry_and_prefix_parity(key):
    t = tpl(key)
    unknown = [it.key for it in t.item_types if it.key not in REGISTRY]
    assert not unknown, f"item types missing in the registry: {unknown}"
    assert [(it.key, it.prefix) for it in t.item_types if it.prefix != REGISTRY[it.key]] == []
    assert len({it.prefix for it in t.item_types}) == len(t.item_types)


@pytest.mark.parametrize("key", KEYS)
def test_backbone_parity(key):
    t, se = tpl(key), backbone()
    types = BACKBONE_TYPES + (["risk"] if t.item_type("risk") else [])
    for tk in types:
        ours, ref = t.item_type(tk), se.item_type(tk)
        assert ours is not None, f"backbone type {tk} missing"
        assert (ours.prefix, ours.category, ours.change_controlled, ours.document) == \
               (ref.prefix, ref.category, ref.change_controlled, ref.document), tk
        if tk != "specification":  # the specification is released with two approvals here
            assert ours.workflow == ref.workflow, tk
        for f in ref.fields:
            mine = ours.field(f.key)
            assert mine is not None, f"{tk}.{f.key} missing"
            if tk != "specification":
                got, want = mine.model_dump(), f.model_dump()
                if tk == "risk" and f.key in ("risk_level", "residual_level"):
                    got.pop("help"), want.pop("help")  # the family adds "example bands, calibrate before use"
                assert got == want, f"{tk}.{f.key} differs from the backbone"
    for lk in BACKBONE_LINKS:
        assert t.link_type(lk) is not None, f"backbone link {lk} missing"
    for wf in se.workflows:
        assert t.workflow(wf.key).model_dump(by_alias=True) == wf.model_dump(by_alias=True), wf.key
    assert t.workflow("analysis") and t.workflow("assessed_document")
    assert t.item_type("specification").workflow == "assessed_document"
    spec = t.workflow("assessed_document")
    release = spec.transition("release")
    assert release.approval.count == 2 and release.approval.signature and not release.approval.allow_self_approval
    assert release.guards == ["contained_items_released"]
    approve = t.workflow("analysis").transition("approve")
    assert approve.approval.signature and not approve.approval.allow_self_approval


def test_combined_template_is_the_union_of_26262_and_21434_plus_the_interaction_links():
    a, b, e = tpl(A), tpl(B), tpl(E)
    for part in (a, b):
        for it in part.item_types:
            mine = e.item_type(it.key)
            assert mine is not None, f"type {it.key} missing in the combined template"
            assert mine.prefix == it.prefix and mine.workflow == it.workflow
            assert {f.key for f in it.fields} <= {f.key for f in mine.fields}, it.key
        for lt in part.link_types:
            mine = e.link_type(lt.key)
            assert mine is not None, f"link {lt.key} missing in the combined template"
            assert set(lt.sources) <= set(mine.sources) and set(lt.targets) <= set(mine.targets), lt.key
            assert {f.key for f in lt.attributes} <= {f.key for f in mine.attributes}, lt.key
        assert {w.key for w in part.workflows} <= {w.key for w in e.workflows}
    extra_links = {lt.key for lt in e.link_types} - {lt.key for lt in a.link_types} - {lt.key for lt in b.link_types}
    assert extra_links == {"safety_impact_on", "could_violate", "interacts_with"}
    extra_types = {it.key for it in e.item_types} - {it.key for it in a.item_types} - {it.key for it in b.item_types}
    assert extra_types == set()
    # the matrices of both parts are in the combined template unchanged
    for part in (a, b):
        for it, f in matrix_fields(part):
            assert e.item_type(it.key).field(f.key).matrix.model_dump() == f.matrix.model_dump()
    assert e.semantics.stakeholder_types == ["safety_goal", "cybersecurity_goal"] and e.semantics.risk_type == "risk"


@pytest.mark.parametrize("key", KEYS)
def test_semantics_point_at_existing_types_and_links(key):
    t = tpl(key)
    s = t.semantics
    for link in (s.affects_link, s.implements_link, s.verifies_link, s.satisfies_link, s.derives_link,
                 s.mitigation_link, s.planned_link, s.subplan_link, s.dependency_link, s.realizes_link,
                 s.test_run_template_link):
        assert t.link_type(link), link
    singles = [s.heading_type, s.test_run_type, s.test_run_template_type, s.defect_type, s.release_type, s.task_type]
    for tk in [*singles, *s.test_case_types, *s.stakeholder_types, *s.element_types, *s.function_types]:
        assert t.item_type(tk), tk
    if s.risk_type:
        assert t.item_type(s.risk_type)
    # the function-orientation views stay off
    assert s.chain_type is None and s.compliance_types == [] and s.evidence_types == []
    assert t.link_type(s.shelf_link) is None and t.link_type(s.requires_link) is None
    assert "variants" in t.hidden_pages
    assert ("risks" in t.hidden_pages) == (s.risk_type is None)
    # the test field of the steps exists on every test case type
    assert all(t.item_type(tc).field(s.test_steps_field) for tc in s.test_case_types)


@pytest.mark.parametrize("key", KEYS)
def test_every_rating_table_is_complete_monotone_and_marked_as_an_example(key):
    t = tpl(key)
    text = text_of(key)
    distinct = set()
    for it, f in matrix_fields(t):
        m = f.matrix
        rows, cols = it.field(m.rows), it.field(m.cols)
        res = [o.key for o in f.options]
        grid = [[res.index(m.table[r.key][c.key]) for c in cols.options] for r in rows.options]  # complete or KeyError
        for r, line in enumerate(grid):
            assert line == sorted(line), f"{it.key}.{f.key}: row {rows.options[r].key} falls along the columns"
        for c in range(len(cols.options)):
            col = [line[c] for line in grid]
            assert col == sorted(col), f"{it.key}.{f.key}: column {cols.options[c].key} falls along the rows"
        assert all(o.color for o in f.options), f"{it.key}.{f.key}: result options need a colour for the heat map"
        distinct.add(json.dumps(m.table, sort_keys=True))
    for it, f in scored_fields(t):
        values = [o.value for o in f.options]
        assert None not in values and values == sorted(values), f"{it.key}.{f.key}: scores must ascend with the options"
        distinct.add(json.dumps([[o.key, o.value] for o in f.options]))
    assert text.count(MARKER) >= len(distinct), "every table and scored enum needs the example comment"


@pytest.mark.parametrize("key", KEYS)
def test_translations_are_complete_both_ways(key):
    t = tpl(key)
    de = t.translations.get("de", {})
    used = model_strings(t)
    assert sorted(used - set(de)) == [], "texts without a German entry"
    assert sorted(set(de) - used) == [], "German entries that nothing uses"
    assert all(v.strip() for v in de.values())


@pytest.mark.parametrize("key", KEYS)
def test_public_repository_wording(key):
    text = text_of(key).lower()
    for word in ("siemens", "polarion", "teamcenter", "dassault", "certified", "compliant with"):
        assert word not in text, word
    assert "not" in text.split("key:")[0] and "compliance" in text.split("key:")[0]  # the orientation notice


@pytest.mark.parametrize("key", KEYS)
def test_project_creation_from_the_template(admin, key):
    p = admin.post("/projects", {"key": "SAFE", "name": "Safety", "template": key}, expect=201)
    assert p["config_version"] == 1 and p["template_key"] == key
    cfg = admin.get("/projects/SAFE/config")["config"]
    assert cfg == dump_config(tpl(key))
    listed = {x["key"]: x for x in admin.get("/templates")}[key]
    assert listed["category"] == "safety_security" and listed["standards"] == tpl(key).standards


def test_templates_api_offers_the_five_in_the_safety_group(admin):
    rows = admin.get("/templates")
    assert [r["key"] for r in rows if r["category"] == "safety_security"] and \
        {r["key"] for r in rows if r["category"] == "safety_security"} == set(KEYS)
    de = {r["key"]: r for r in admin.get("/templates", headers={"Accept-Language": "de"})}
    assert de[A]["label"] == "Funktionale Sicherheit (ISO 26262, mit SOTIF)"


# --- helpers for the item level -----------------------------------------------------------------------------------------


def make_project(admin, key: str, project: str = "SAFE") -> str:
    admin.post("/projects", {"key": project, "name": "Safety", "template": key}, expect=201)
    return project


def fields_of(api, project: str, type_: str, title: str, **fields) -> dict:
    item = new_item(api, project, type_, title, fields=fields)
    return api.get(f"/projects/{project}/items/{item['key']}")["fields"]


def link(api, project, type_, source, target, expect=201, **extra):
    return api.post(f"/projects/{project}/links", {"type": type_, "source": source, "target": target, **extra},
                    expect=expect)


# --- (a) ISO 26262 ----------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("key", [A, E])
@pytest.mark.parametrize("s,e,c,score,asil", [(3, 4, 3, 10, "d"), (2, 3, 2, 7, "a"), (3, 1, 1, 5, "qm"),
                                               (0, 4, 3, 0, "qm"), (3, 3, 3, 9, "c"), (2, 4, 2, 8, "b")])
def test_26262_hazard_asil_by_hand(admin, key, s, e, c, score, asil):
    project = make_project(admin, key)
    f = fields_of(admin, project, "hazard", "Unintended motion", s=s, e=e, c=c)
    assert (f["asil_score"], f["asil"]) == (score, asil)


@pytest.mark.parametrize("key", [A, E])
def test_26262_out_of_range_class_is_refused(admin, key):
    project = make_project(admin, key)
    for field, value in (("s", 4), ("e", 5), ("c", 4), ("s", -1)):
        res = admin.post(f"/projects/{project}/items", {"type": "hazard", "title": "x", "fields": {field: value}},
                         expect=(400, 422))
        assert field in json.dumps(res)


@pytest.mark.parametrize("key", [A, E])
def test_26262_fmea_risk_still_computes(admin, key):
    project = make_project(admin, key)
    f = fields_of(admin, project, "risk", "Drift", severity=8, occurrence=4, detection=5)
    assert f["rpn"] == 160 and f["risk_level"] == "medium"


@pytest.mark.parametrize("key", [A, E])
def test_26262_chain_links_and_refusals(admin, key):
    project = make_project(admin, key)
    mk = lambda t, n: new_item(admin, project, t, n)["key"]  # noqa: E731
    haz, sg, fsr, tsr = (mk("hazard", "H"), mk("safety_goal", "G"), mk("functional_safety_requirement", "F"),
                         mk("technical_safety_requirement", "T"))
    hw, tc, fn = mk("hardware_safety_requirement", "W"), mk("test_case", "C"), mk("function", "Fn")
    link(admin, project, "mitigated_by", haz, sg)
    link(admin, project, "derives_from", fsr, sg)
    link(admin, project, "derives_from", tsr, fsr)
    link(admin, project, "derives_from", hw, tsr)
    link(admin, project, "verifies", tc, hw)
    link(admin, project, "risk_for", haz, fn)
    # refused: the goal is the top, a test case is not a derived requirement, a hazard is not verified
    assert link(admin, project, "derives_from", sg, fsr, expect=422)
    assert link(admin, project, "verifies", tc, haz, expect=422)
    assert link(admin, project, "derives_from", fsr, hw, expect=422)  # nothing derives from a hardware requirement
    link(admin, project, "derives_from", tsr, fsr, expect=409)  # the same link twice


@pytest.mark.parametrize("key", [A, E])
def test_a_frozen_requirement_gains_no_link(admin, key):
    project = make_project(admin, key)
    sg = new_item(admin, project, "safety_goal", "G")["key"]
    fsr = new_item(admin, project, "functional_safety_requirement", "F")["key"]
    admin.post(f"/projects/{project}/items/{fsr}/transitions/submit", {})  # in review is frozen
    link(admin, project, "derives_from", fsr, sg, expect=423)


@pytest.mark.parametrize("key", [A, E])
def test_26262_medini_hara_and_fmea_import(admin, key):
    project = make_project(admin, key)

    def imp(kind, name, data, **form):
        body = {"kind": kind, **{k: str(v).lower() if isinstance(v, bool) else v for k, v in form.items()}}
        return admin.post(f"/projects/{project}/connectors/medini/import", files={"file": (name, data, "x")},
                          data=body, json=None, expect=200)

    preview = imp("hara", "hara.xlsx", fx.hara_xlsx())
    assert {t["kind"]: t["mapped"] for t in preview["analysis"]["types"]} == {
        "Hazardous event": "hazard", "Safety goal": "safety_goal"}
    done = imp("hara", "hara.xlsx", fx.hara_xlsx(), dry_run=False)
    assert done["summary"]["created"] == 4 and done["summary"]["links"] == 2, done
    haz = {i["title"]: i for i in admin.get(f"/projects/{project}/items?type=hazard")["items"]}
    he1 = admin.get(f"/projects/{project}/items/{haz['HE-001 Overpressure not detected, vessel bursts']['key']}")
    assert (he1["fields"]["s"], he1["fields"]["e"], he1["fields"]["c"], he1["fields"]["asil"]) == (3, 4, 3, "d")
    he2 = admin.get(f"/projects/{project}/items?type=hazard&q=Overfill")["items"][0]
    assert admin.get(f"/projects/{project}/items/{he2['key']}")["fields"]["asil"] == "b"
    goal = admin.get(f"/projects/{project}/items?type=safety_goal&q=overpressure")["items"][0]
    g = admin.get(f"/projects/{project}/items/{goal['key']}")
    assert g["fields"]["asil"] == "d" and g["fields"]["safe_state"] == "Alarm current < 3.6 mA"
    assert g["fields"]["ftti"] == "100 ms"
    links = admin.get(f"/projects/{project}/items/{goal['key']}/links")
    assert {lk["other"]["key"] for lk in links} >= {he1["key"]} and all(lk["type"] == "mitigated_by" for lk in links)
    req = new_item(admin, project, "system_requirement", "Compensate temperature drift")["key"]
    fm = imp("fmea", "fmea.csv", fx.fmea_csv(req), dry_run=False)
    assert fm["summary"]["created"] == 2 and fm["summary"]["links"] == 1, fm
    risk = admin.get(f"/projects/{project}/items?type=risk&q=Drift")["items"][0]
    rd = admin.get(f"/projects/{project}/items/{risk['key']}")["fields"]
    assert (rd["severity"], rd["occurrence"], rd["detection"], rd["rpn"]) == (8, 4, 5, 160)


# --- (b) ISO/SAE 21434 ------------------------------------------------------------------------------------------------

ATTACK_FACTORS = ("elapsed_time", "expertise", "knowledge", "window", "equipment")


@pytest.mark.parametrize("key", [B, E])
def test_21434_damage_scenario_impact_is_the_highest_category(admin, key):
    project = make_project(admin, key)
    f = fields_of(admin, project, "damage_scenario", "Loss of braking", impact_safety="negligible",
                  impact_financial="severe", impact_operational="moderate", impact_privacy="negligible")
    assert (f["impact_overall"], f["impact_level"]) == (3, "severe")
    # an unrated category counts as negligible (default), a category not affected does not lower the maximum
    g = fields_of(admin, project, "damage_scenario", "Fleet data exposed", impact_privacy="major")
    assert (g["impact_safety"], g["impact_overall"], g["impact_level"]) == ("negligible", 2, "major")
    h = fields_of(admin, project, "damage_scenario", "Nuisance")
    assert (h["impact_overall"], h["impact_level"]) == (0, "negligible")


@pytest.mark.parametrize("key", [B, E])
@pytest.mark.parametrize("factors,potential,feasibility", [
    (("t2", "layman", "public", "unlimited", "standard"), 1, "high"),
    (("t1", "proficient", "restricted", "easy", "specialized"), 4, "high"),
    (("t2", "proficient", "restricted", "easy", "specialized"), 5, "medium"),
    (("t5", "expert", "confidential", "easy", "standard"), 9, "medium"),
    (("t5", "expert", "confidential", "easy", "specialized"), 10, "low"),
    (("t5", "multiple_experts", "strictly_confidential", "difficult", "standard"), 13, "low"),
    (("t5", "multiple_experts", "strictly_confidential", "difficult", "specialized"), 14, "very_low"),
    (("t5", "multiple_experts", "strictly_confidential", "difficult", "multiple_bespoke"), 16, "very_low"),
])
def test_21434_attack_potential_and_feasibility_by_hand(admin, key, factors, potential, feasibility):
    project = make_project(admin, key)
    f = fields_of(admin, project, "attack_path", "Path", **dict(zip(ATTACK_FACTORS, factors, strict=True)))
    assert (f["attack_potential"], f["attack_feasibility_ap"]) == (potential, feasibility)


@pytest.mark.parametrize("key", [B, E])
def test_21434_attack_path_with_a_missing_factor_is_not_rated(admin, key):
    project = make_project(admin, key)
    f = fields_of(admin, project, "attack_path", "Path", elapsed_time="t2", expertise="layman", knowledge="public",
                  window="easy")
    assert "attack_potential" not in f and "attack_feasibility_ap" not in f


@pytest.mark.parametrize("key", [B, E])
@pytest.mark.parametrize("impact,feasibility,value", [
    ("severe", "high", "r5"), ("severe", "medium", "r4"), ("severe", "low", "r3"), ("severe", "very_low", "r2"),
    ("major", "high", "r4"), ("major", "medium", "r2"), ("major", "low", "r2"), ("moderate", "high", "r3"),
    ("moderate", "medium", "r2"), ("moderate", "low", "r1"), ("negligible", "high", "r2"),
    ("negligible", "very_low", "r1"),
])
def test_21434_risk_value_by_hand_and_residual(admin, key, impact, feasibility, value):
    project = make_project(admin, key)
    f = fields_of(admin, project, "cs_risk", "Risk", impact_level=impact, attack_feasibility=feasibility,
                  residual_feasibility="very_low")
    # the residual rating uses the same table with a very low feasibility: only a severe impact stays above 1
    assert f["risk_value"] == value and f["residual_risk_value"] == ("r2" if impact == "severe" else "r1")
    g = fields_of(admin, project, "cs_risk", "Half rated", impact_level=impact)
    assert "risk_value" not in g  # one axis missing: not rated, no error


@pytest.mark.parametrize("key", [B, E])
@pytest.mark.parametrize("impact,vector,cal", [("severe", "network", "cal4"), ("severe", "physical", "cal1"),
                                                ("moderate", "adjacent", "cal1"), ("moderate", "network", "cal2"),
                                                ("major", "local", "cal1"), ("major", "network", "cal3"),
                                                ("negligible", "network", "cal1"), ("negligible", "physical", "none")])
def test_21434_assurance_level_by_hand(admin, key, impact, vector, cal):
    project = make_project(admin, key)
    f = fields_of(admin, project, "cybersecurity_goal", "Goal", impact_level=impact, attack_vector=vector)
    assert f["cal"] == cal


@pytest.mark.parametrize("key", [B, E])
@pytest.mark.parametrize("score,severity", [(7.5, "high"), (0, "none"), (3.9, "low"), (4.0, "medium"),
                                            (6.9, "medium"), (9.0, "critical"), (10, "critical")])
def test_21434_cvss_severity_bands(admin, key, score, severity):
    project = make_project(admin, key)
    f = fields_of(admin, project, "vulnerability", "Weak parser", cvss_base=score, cve_id="CVE-2024-12345",
                  weakness_id="CWE-79")
    assert f["cvss_severity"] == severity


@pytest.mark.parametrize("key", [B, E])
def test_21434_identifier_pattern_and_range_violations_are_refused(admin, key):
    project = make_project(admin, key)
    for bad in ({"cve_id": "CVE-24-1"}, {"cve_id": "cve-2024-12345"}, {"weakness_id": "79"}, {"cvss_base": 11},
                {"cvss_base": -1}):
        admin.post(f"/projects/{project}/items", {"type": "vulnerability", "title": "x", "fields": bad},
                   expect=(400, 422))


@pytest.mark.parametrize("key", [B, E])
def test_21434_link_chain_and_refusals(admin, key):
    project = make_project(admin, key)
    mk = lambda t, n: new_item(admin, project, t, n)["key"]  # noqa: E731
    item, asset, dmg, thr, path = (mk("item", "I"), mk("asset", "A"), mk("damage_scenario", "D"),
                                   mk("threat_scenario", "T"), mk("attack_path", "P"))
    risk, goal, claim, req, ctl, tc = (mk("cs_risk", "R"), mk("cybersecurity_goal", "G"), mk("cybersecurity_claim", "C"),
                                       mk("cybersecurity_requirement", "Q"), mk("cybersecurity_control", "K"),
                                       mk("test_case", "TC"))
    vuln, comp = mk("vulnerability", "V"), mk("sbom_component", "S")
    link(admin, project, "belongs_to_item", asset, item)
    link(admin, project, "concerns_asset", dmg, asset)
    link(admin, project, "threatens", thr, asset)
    link(admin, project, "leads_to", thr, dmg)
    link(admin, project, "realizes_threat", path, thr)
    link(admin, project, "assesses", risk, thr)
    link(admin, project, "rated_for", risk, dmg)
    link(admin, project, "feasibility_from", risk, path)
    link(admin, project, "addresses", goal, risk)
    link(admin, project, "addresses", claim, risk)
    link(admin, project, "derives_from", req, goal)
    link(admin, project, "derives_from", req, claim)
    link(admin, project, "satisfies", ctl, req)
    link(admin, project, "verifies", tc, req)
    link(admin, project, "affects_component", vuln, comp)
    link(admin, project, "mitigated_by", vuln, ctl)
    # refused: wrong direction or wrong type
    link(admin, project, "threatens", dmg, asset, expect=422)
    link(admin, project, "leads_to", risk, dmg, expect=422)
    link(admin, project, "addresses", goal, thr, expect=422)
    link(admin, project, "verifies", tc, dmg, expect=422)
    link(admin, project, "derives_from", goal, req, expect=422)  # the goal is the top
    link(admin, project, "belongs_to_item", dmg, item, expect=422)


@pytest.mark.parametrize("key", [B, E])
def test_21434_the_rating_matrices_page_counts_the_items(admin, key):
    project = make_project(admin, key)
    fields_of(admin, project, "cs_risk", "R1", impact_level="severe", attack_feasibility="high")
    fields_of(admin, project, "cs_risk", "R2", impact_level="severe", attack_feasibility="high")
    fields_of(admin, project, "cs_risk", "R3", impact_level="moderate", attack_feasibility="low")
    overview = admin.get(f"/projects/{project}/matrices")
    assert overview["enabled"]
    fields = {m["field"] for m in overview["matrices"]}
    assert fields == {"risk_value", "residual_risk_value", "cal"}  # the page reaches the residual one via "after"
    detail = admin.get(f"/projects/{project}/matrices/cs_risk/risk_value")
    assert detail["cells"]["severe"]["high"]["count"] == 2 and detail["cells"]["moderate"]["low"]["count"] == 1
    assert detail["after"] == "residual_risk_value"


# --- (c) IEC 62443 ----------------------------------------------------------------------------------------------------

FRS = range(1, 8)


def levels(target: dict[int, int], achieved: dict[int, int | None], prefix_t="sl_t_fr", prefix_a="sl_a_fr") -> dict:
    out = {f"{prefix_t}{n}": v for n, v in target.items()}
    out.update({f"{prefix_a}{n}": v for n, v in achieved.items() if v is not None})
    return out


@pytest.mark.parametrize("kind", ["zone", "conduit"])
def test_62443_security_level_gap_by_hand(admin, kind):
    project = make_project(admin, C)
    target = {n: 1 for n in FRS} | {4: 3}
    # SL-T 3 against SL-A 2 on FR4: gap 1, the zone has a gap
    f = fields_of(admin, project, kind, "Z1", **levels(target, {n: 1 for n in FRS} | {4: 2}))
    assert (f["sl_t_max"], f["sl_gap"], f["sl_status"]) == (3, 1, "gap")
    # everything met exactly, or exceeded: no gap
    f = fields_of(admin, project, kind, "Z2", **levels(target, dict(target)))
    assert (f["sl_gap"], f["sl_status"]) == (0, "met")
    f = fields_of(admin, project, kind, "Z3", **levels(target, {n: 4 for n in FRS}))
    assert (f["sl_gap"], f["sl_status"]) == (-1, "met")
    # the worst foundational requirement counts, not the average
    f = fields_of(admin, project, kind, "Z4", **levels({n: 2 for n in FRS}, {n: 2 for n in FRS} | {6: 0, 1: 4}))
    assert (f["sl_gap"], f["sl_status"]) == (2, "gap")


def test_62443_gap_is_empty_until_every_achieved_level_is_given(admin):
    project = make_project(admin, C)
    f = fields_of(admin, project, "zone", "Z", **levels({n: 2 for n in FRS}, {n: 2 for n in FRS if n != 7}))
    assert f["sl_t_max"] == 2 and "sl_gap" not in f and "sl_status" not in f


def test_62443_component_capability_maximum(admin):
    project = make_project(admin, C)
    f = fields_of(admin, project, "system_element", "PLC", **{f"sl_c_fr{n}": n % 4 for n in FRS})
    assert f["sl_c_max"] == 3


@pytest.mark.parametrize("likelihood,consequence,rating", [
    ("l1", "c1", "low"), ("l3", "c3", "medium"), ("l4", "c3", "high"), ("l5", "c5", "critical"),
    ("l2", "c5", "high"), ("l1", "c4", "medium"), ("l4", "c5", "critical"), ("l2", "c2", "low"),
])
def test_62443_cyber_risk_rating_by_hand(admin, likelihood, consequence, rating):
    project = make_project(admin, C)
    f = fields_of(admin, project, "cyber_risk", "Risk", likelihood=likelihood, consequence=consequence,
                  residual_likelihood="l1", residual_consequence="c1")
    assert f["risk_rating"] == rating and f["residual_rating"] == "low"


def test_62443_requirement_id_pattern_and_level_range_are_refused(admin):
    project = make_project(admin, C)
    fields_of(admin, project, "system_security_requirement", "ok", sr_id="SR 1.1", foundational_requirement="fr1")
    fields_of(admin, project, "component_security_requirement", "ok", cr_id="CR 2.12", foundational_requirement="fr2")

    def refused(type_, **fields):
        admin.post(f"/projects/{project}/items", {"type": type_, "title": "x", "fields": fields},
                   expect=(400, 422))

    for bad in ("SR 8.1", "sr 1.1", "SR 1", "CR 1.1", "SR 1.x"):
        refused("system_security_requirement", sr_id=bad, foundational_requirement="fr1")
    for bad in ("CR 0.1", "SR 1.1", "CR 1.x"):
        refused("component_security_requirement", cr_id=bad, foundational_requirement="fr1")
    refused("system_security_requirement", foundational_requirement="fr9")
    refused("zone", sl_t_fr1=5)
    refused("zone", sl_a_fr3=-1)
    refused("system_element", sl_c_fr2=5)


def test_62443_link_chain_and_refusals(admin):
    project = make_project(admin, C)
    mk = lambda t, n, **f: new_item(admin, project, t, n, fields=f)["key"]  # noqa: E731
    suc, zone, zone2, conduit, asset, comp = (mk("system_under_consideration", "S"), mk("zone", "Z"), mk("zone", "Z2"),
                                              mk("conduit", "C"), mk("asset", "A"), mk("system_element", "E"))
    risk, ctm, ssrq, csrq, sys, tc = (
        mk("cyber_risk", "R"), mk("countermeasure", "M"),
        mk("system_security_requirement", "SR", foundational_requirement="fr1"),
        mk("component_security_requirement", "CR", foundational_requirement="fr1"),
        mk("system_requirement", "SY"), mk("test_case", "T"))
    for src in (zone, conduit, asset):
        link(admin, project, "belongs_to_suc", src, suc)
    link(admin, project, "in_zone", asset, zone)
    link(admin, project, "in_zone", comp, zone)
    link(admin, project, "connects_zone", conduit, zone)
    link(admin, project, "connects_zone", conduit, zone2)
    link(admin, project, "assesses", risk, zone)
    link(admin, project, "assesses", risk, conduit)
    link(admin, project, "addresses", ctm, risk)
    link(admin, project, "allocated_to", ssrq, zone)
    link(admin, project, "allocated_to", csrq, comp)
    link(admin, project, "derives_from", ssrq, sys)
    link(admin, project, "derives_from", csrq, ssrq)
    link(admin, project, "satisfies", ctm, csrq)
    link(admin, project, "satisfies", comp, csrq)
    link(admin, project, "verifies", tc, ssrq)
    # refused
    link(admin, project, "belongs_to_suc", risk, suc, expect=422)
    link(admin, project, "connects_zone", zone, zone2, expect=422)
    link(admin, project, "assesses", risk, asset, expect=422)
    link(admin, project, "allocated_to", ssrq, asset, expect=422)
    link(admin, project, "derives_from", ssrq, csrq, expect=422)
    link(admin, project, "addresses", risk, ctm, expect=422)
    link(admin, project, "verifies", tc, zone, expect=422)


# --- (d) IEC 61508 ----------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("consequence,frequency,avoidance,demand,path,node,sil", [
    ("c3", "f2", "p1", "w2", "x3", "n4", "sil2"),
    ("c4", "f2", "p2", "w3", "x4", "n6", "not_sufficient"),
    ("c1", "f1", "p1", "w1", "x1", "n1", "no_requirement"),
    ("c2", "f1", "p2", "w2", "x2", "n2", "no_special"),
    ("c4", "f1", "p1", "w1", "x1", "n3", "no_special"),
    ("c3", "f1", "p2", "w3", "x2", "n3", "sil2"),
])
def test_61508_risk_graph_by_hand(admin, consequence, frequency, avoidance, demand, path, node, sil):
    project = make_project(admin, D)
    f = fields_of(admin, project, "hazard", "Overpressure", consequence_class=consequence, frequency_class=frequency,
                  avoidance_class=avoidance, demand_rate=demand)
    assert (f["exposure_path"], f["risk_graph_node"], f["required_sil"]) == (path, node, sil)


def test_61508_risk_graph_without_the_demand_rate_stops_at_the_node(admin):
    project = make_project(admin, D)
    f = fields_of(admin, project, "hazard", "Overpressure", consequence_class="c3", frequency_class="f1",
                  avoidance_class="p1")
    assert f["risk_graph_node"] == "n2" and "required_sil" not in f
    g = fields_of(admin, project, "hazard", "Unrated", consequence_class="c3")
    assert "exposure_path" not in g and "risk_graph_node" not in g


@pytest.mark.parametrize("required,achieved,gap,status", [("sil3", "sil2", 1, "not_met"), ("sil2", "sil2", 0, "met"),
                                                          ("none", "sil1", -1, "met"), ("sil4", "none", 4, "not_met"),
                                                          ("sil1", "sil4", -3, "met")])
def test_61508_safety_integrity_gap_by_hand(admin, required, achieved, gap, status):
    project = make_project(admin, D)
    f = fields_of(admin, project, "safety_function", "Trip", required_sil=required, achieved_sil=achieved)
    assert (f["sil_gap"], f["sil_status"]) == (gap, status)
    g = fields_of(admin, project, "safety_function", "Not yet assessed", required_sil=required)
    assert "sil_gap" not in g and "sil_status" not in g


@pytest.mark.parametrize("sff,band", [(95, "sff_90_99"), (99, "sff_ge99"), (60, "sff_60_90"), (59.9, "sff_lt60"),
                                      (90, "sff_90_99"), (0, "sff_lt60"), (100, "sff_ge99")])
def test_61508_safe_failure_fraction_band(admin, sff, band):
    project = make_project(admin, D)
    assert fields_of(admin, project, "system_element", "Sensor", sff=sff)["sff_band"] == band
    admin.post(f"/projects/{project}/items", {"type": "system_element", "title": "x", "fields": {"sff": 101}},
               expect=(400, 422))


def test_61508_does_not_ship_the_architectural_constraint_tables():
    t = tpl(D)
    assert not [f.key for f in t.item_type("system_element").fields if f.key.startswith("max_sil")]
    assert len(matrix_fields(t)) == 3


def test_61508_link_chain_and_refusals(admin):
    project = make_project(admin, D)
    mk = lambda t, n: new_item(admin, project, t, n)["key"]  # noqa: E731
    item, haz, sf, srq, sys, el, tc, val = (mk("item", "EUC"), mk("hazard", "H"), mk("safety_function", "SF"),
                                            mk("safety_requirement", "SR"), mk("system_requirement", "SY"),
                                            mk("system_element", "E"), mk("test_case", "T"), mk("safety_validation", "V"))
    link(admin, project, "belongs_to_item", el, item)
    link(admin, project, "risk_for", haz, item)
    link(admin, project, "addresses", sf, haz)
    link(admin, project, "derives_from", srq, sf)
    link(admin, project, "derives_from", sys, srq)
    link(admin, project, "satisfies", el, sf)
    link(admin, project, "verifies", tc, srq)
    link(admin, project, "validates", val, sf)
    link(admin, project, "addresses", haz, sf, expect=422)
    link(admin, project, "verifies", tc, haz, expect=422)
    link(admin, project, "validates", val, haz, expect=422)
    link(admin, project, "derives_from", sf, srq, expect=422)
    link(admin, project, "satisfies", haz, sf, expect=422)


# --- the "example, calibrate before use" flag is visible to the user, not only a comment --------------------------------


@pytest.mark.parametrize("key", [B, C, D, E])
def test_rating_fields_and_description_say_example_calibrate_before_use(key):
    t = tpl(key)
    flagged = matrix_fields(t) + scored_fields(t)
    assert flagged
    for it, f in flagged:
        assert "calibrate before use" in (f.help or ""), f"{it.key}.{f.key} needs the example notice in its help"
    assert "examples per the organisation's risk policy: calibrate before use" in " ".join(t.description.split())
    assert t.translations["de"][t.description] and "kalibrieren" in t.translations["de"][t.description]


@pytest.mark.parametrize("key", KEYS)
def test_every_classified_field_carries_the_notice_in_its_help(key):
    """Bands are calibration too: example bands to calibrate, or (ASIL, safe failure fraction) the standard's rule
    reproduced as data, to be confirmed against the licensed text."""
    t = tpl(key)
    classified = [(it, f) for it in t.item_types for f in it.fields if f.classify]
    assert classified
    for it, f in classified:
        help_ = f.help or ""
        assert "calibrate before use" in help_ or "licensed text" in help_, f"{it.key}.{f.key} needs the notice"
    sff = t.item_type("system_element").field("sff_band") if key == D else None
    if sff:
        assert "licensed text" in sff.help


def test_own_example_notice_on_the_tables_that_could_be_mistaken_for_the_standards():
    for key in (B, E):
        t = tpl(key)
        for tk, fk in (("cs_risk", "risk_value"), ("cs_risk", "residual_risk_value"), ("cybersecurity_goal", "cal")):
            assert "Own example, not the standard's table: calibrate before use." in t.item_type(tk).field(fk).help
    hazard = tpl(D).item_type("hazard")
    for fk in ("exposure_path", "risk_graph_node", "required_sil"):
        assert "Own example, not the standard's table" in hazard.field(fk).help


def test_the_21434_and_61508_grids_are_not_the_published_example_rows():
    """The auditor's list of the informative example rows; none of them may appear as a full row of a shipped grid."""
    published_cal = [["cal2", "cal3", "cal4", "cal4"], ["cal1", "cal2", "cal3", "cal3"], ["cal1", "cal1", "cal2", "cal2"],
                     ["none", "none", "none", "none"]]
    published_risk = [["r1", "r1", "r1", "r1"], ["r1", "r2", "r3", "r4"]]
    for key in (B, E):
        t = tpl(key)
        cal = t.item_type("cybersecurity_goal").field("cal").matrix.table
        risk = t.item_type("cs_risk").field("risk_value").matrix.table
        assert not [r for r in cal.values() if list(r.values()) in published_cal]
        assert not [r for r in risk.values() if list(r.values()) in published_risk]


def test_61508_labels_do_not_use_the_standards_lettering_or_wording():
    hazard = tpl(D).item_type("hazard")
    labels = [o.label for fk in ("consequence_class", "frequency_class", "avoidance_class", "demand_rate",
                                 "required_sil") for o in hazard.field(fk).options]
    for old in ("C1 slight", "F1", "P1", "W1", "relatively high", "No special requirements",
                "One system is not sufficient"):
        assert not [x for x in labels if old in x], old
    assert "No risk reduction needed" in labels
    assert "Not covered by one safety function; extra measures needed" in labels


@pytest.mark.parametrize("key", [A, E])
def test_asil_rule_is_flagged_as_the_standards_rule_to_confirm(key):
    t = tpl(key)
    hazard = t.item_type("hazard")
    assert "confirm against the licensed text" in hazard.field("asil_score").help
    assert "licensed text" in t.description
    head = text_of(key).split("\nkey:")[0].lower()
    assert "no official table" not in head and "licensed text" in head
    # the class helps are short and in our own words, not the standard's class descriptions
    for f in ("s", "e", "c"):
        assert len(hazard.field(f).help) < 110


@pytest.mark.parametrize("key", KEYS)
def test_no_template_claims_to_ship_official_tables(key):
    assert "no official table" not in text_of(key).lower()


# --- (e) the combined template: the three interaction links ------------------------------------------------------------


def test_combined_interaction_links(admin):
    project = make_project(admin, E)
    mk = lambda t, n: new_item(admin, project, t, n)["key"]  # noqa: E731
    dmg, haz, thr, sg, csr, fsr, csg, tc = (mk("damage_scenario", "D"), mk("hazard", "H"), mk("threat_scenario", "T"),
                                            mk("safety_goal", "G"), mk("cybersecurity_requirement", "Q"),
                                            mk("functional_safety_requirement", "F"), mk("cybersecurity_goal", "CG"),
                                            mk("test_case", "TC"))
    link(admin, project, "safety_impact_on", dmg, haz)
    link(admin, project, "could_violate", thr, sg)
    link(admin, project, "interacts_with", csr, fsr, attributes={"interaction": "may_conflict",
                                                                "resolution": "Diagnostic session is time-boxed"})
    link(admin, project, "interacts_with", csg, sg)

    def attrs(item: str, other: str) -> dict:
        found = [lk for lk in admin.get(f"/projects/{project}/items/{item}/links")
                 if lk["type"] == "interacts_with" and lk["other"]["key"] == other]
        assert len(found) == 1
        return found[0]["attributes"]

    assert attrs(csr, fsr) == {"interaction": "may_conflict", "resolution": "Diagnostic session is time-boxed"}
    assert attrs(csg, sg)["interaction"] == "needs_review"  # the default
    link(admin, project, "interacts_with", sg, csg)  # both directions are allowed
    # refused: wrong direction, wrong type, unknown attribute value
    link(admin, project, "safety_impact_on", haz, dmg, expect=422)
    link(admin, project, "could_violate", thr, fsr, expect=422)
    link(admin, project, "could_violate", sg, thr, expect=422)
    link(admin, project, "interacts_with", tc, sg, expect=422)
    link(admin, project, "interacts_with", csr, sg, expect=(400, 422), attributes={"interaction": "bogus"})


def test_combined_stakeholder_goals_start_the_trace_for_both_disciplines(admin):
    t = tpl(E)
    assert t.semantics.stakeholder_types == ["safety_goal", "cybersecurity_goal"]
    assert t.item_type("safety_goal") and t.item_type("cybersecurity_goal")
    assert "risks" not in t.hidden_pages and "variants" in t.hidden_pages
