"""Queries over linked items, report filters and sums.

``link.<type>.<dir>:{ … }`` states conditions on the far end of a link; reports accept the query language in their
item filter and can sum or average a number field.

World (project PX), all hand-computed below:

    requirements   R1 must/3    R2 should/2.5    R3 could/3    R4 must/-   (priority / estimate)
    test cases     T1 manual verifies R1 | T2 analysis verifies R1 and R2 | T3 manual verifies R3
    elements       E1 satisfies R1       | E2 satisfies R3                  | E3 satisfies nothing
"""

from __future__ import annotations

import json
import urllib.parse

import pytest
from conftest import new_item

SECRET = "Hidden-Far-End-Marker"


def _keys(api, project, **params):
    qs = urllib.parse.urlencode({**params, "limit": 500}, doseq=True)
    return {i["key"] for i in api.get(f"/projects/{project}/items?{qs}")["items"]}


def _ql(api, project, text):
    return _keys(api, project, ql=text)


def _link(api, project, type_, source, target):
    return api.post(f"/projects/{project}/links", {"type": type_, "source": source, "target": target}, expect=201)


@pytest.fixture
def world(admin, project):
    w: dict = {}
    for name, prio, est in (("R1", "must", 3), ("R2", "should", 2.5), ("R3", "could", 3), ("R4", "must", None)):
        fields = {"priority": prio, **({"estimate": est} if est is not None else {})}
        w[name] = new_item(admin, project, "system_requirement", f"Requirement {name}", fields=fields)["key"]
    for name, method in (("T1", "manual"), ("T2", "analysis"), ("T3", "manual")):
        w[name] = new_item(admin, project, "test_case", f"Test {name}", fields={"method": method})["key"]
    for name in ("E1", "E2", "E3"):
        w[name] = new_item(admin, project, "system_element", f"Element {name}", fields={"level": "module"})["key"]
    for src, dst in (("T1", "R1"), ("T2", "R1"), ("T2", "R2"), ("T3", "R3")):
        _link(admin, project, "verifies", w[src], w[dst])
    _link(admin, project, "satisfies", w["E1"], w["R1"])
    _link(admin, project, "satisfies", w["E2"], w["R3"])
    w["project"] = project
    return w


def keys(w, *names):
    return {w[n] for n in names}


REQ = "type:system_requirement"


# --- the nested condition -----------------------------------------------------------------------------------


def test_a_condition_on_the_far_end_returns_exactly_the_hand_computed_set(admin, world):
    w, p = world, world["project"]
    assert _ql(admin, p, f"{REQ} link.verifies.in:{{field.method:analysis}}") == keys(w, "R1", "R2")
    assert _ql(admin, p, f"{REQ} link.verifies.in:{{field.method:manual}}") == keys(w, "R1", "R3")
    # two conditions inside the braces are AND-combined on the same far end: no single test is manual AND analysis
    assert _ql(admin, p, f"{REQ} link.verifies.in:{{field.method:manual field.method:analysis}}") == set()
    assert _ql(admin, p, f"{REQ} link.verifies.in:{{field.method:(manual OR analysis)}}") == keys(w, "R1", "R2", "R3")
    # the other direction: tests whose requirement is a 'must'
    assert _ql(admin, p, "type:test_case link.verifies.out:{priority:must}") == keys(w, "T1", "T2")
    # the structured form means the same
    cond = [{"field": "link.verifies.in", "op": "match", "match": [{"field": "field.method", "values": ["analysis"]}]}]
    assert _keys(admin, p, cond=json.dumps(cond), type="system_requirement") == keys(w, "R1", "R2")


def test_not_includes_items_without_any_such_link(admin, world):
    w, p = world, world["project"]
    # R4 has no verifying test at all and must be in the result of the negation
    assert _ql(admin, p, f"{REQ} NOT link.verifies.in:{{field.method:analysis}}") == keys(w, "R3", "R4")
    assert _ql(admin, p, f"{REQ} -link.verifies.in:{{field.method:analysis}}") == keys(w, "R3", "R4")
    # negation inside the braces is about the far end: R1 has a test (T1) that is not an analysis, R2 only has T2
    assert _ql(admin, p, f"{REQ} link.verifies.in:{{NOT field.method:analysis}}") == keys(w, "R1", "R3")
    # the structured form: not on the condition itself
    cond = [{"field": "link.verifies.in", "op": "match", "not": True,
             "match": [{"field": "field.method", "values": ["analysis"]}]}]
    assert _keys(admin, p, cond=json.dumps(cond), type="system_requirement") == keys(w, "R3", "R4")


def test_link_conditions_work_inside_or_and_and_groups(admin, world):
    w, p = world, world["project"]
    assert _ql(admin, p, f"{REQ} (link.verifies.in:{{field.method:analysis}} OR priority:could)") == keys(w, "R1", "R2", "R3")
    assert _ql(admin, p, f"{REQ} (link.verifies.in:{{field.method:manual}} AND priority:must)") == keys(w, "R1")
    assert _ql(admin, p, f"{REQ} NOT (link.verifies.in:{{field.method:manual}} OR priority:should)") == keys(w, "R4")
    # a group inside the braces
    assert _ql(admin, p, f"{REQ} link.verifies.in:{{(field.method:analysis OR key:{w['T3']})}}") == keys(w, "R1", "R2", "R3")
    # several link conditions side by side, each on its own link
    assert _ql(admin, p, f"{REQ} link.verifies.in:{{field.method:analysis}} NOT link.satisfies.in:*") == keys(w, "R2")


def test_a_link_condition_inside_a_link_condition(admin, world):
    w, p = world, world["project"]
    # elements that satisfy a requirement verified by an analysis: E1 (R1) only
    q = "type:system_element link.satisfies.out:{link.verifies.in:{field.method:analysis}}"
    assert _ql(admin, p, q) == keys(w, "E1")
    # ... and the elements for which that does NOT hold: E2 (R3 is only verified manually) and E3 (no link)
    assert _ql(admin, p, f"type:system_element NOT {q[len('type:system_element '):]}") == keys(w, "E2", "E3")
    # a plain condition beside the nested one
    assert _ql(admin, p, "type:system_element link.satisfies.out:{priority:must link.verifies.in:*}") == keys(w, "E1")


def test_deleted_far_ends_and_deleted_links_do_not_match(admin, world):
    w, p = world, world["project"]
    q = f"{REQ} link.verifies.in:{{field.method:analysis}}"
    assert _ql(admin, p, q) == keys(w, "R1", "R2")
    # the link T2 -> R2 is removed: R2 loses its analysis
    links = admin.get(f"/projects/{p}/items/{w['T2']}/links")
    gone = next(x for x in links if x["other"]["key"] == w["R2"])
    admin.delete(f"/projects/{p}/links/{gone['id']}")
    assert _ql(admin, p, q) == keys(w, "R1")
    # the test case itself is deleted: R1 loses it too
    admin.delete(f"/projects/{p}/items/{w['T2']}")
    assert _ql(admin, p, q) == set()


# --- limits and refusals ------------------------------------------------------------------------------------


def test_depth_three_is_refused(admin, world):
    p = world["project"]
    deep = "link.satisfies.out:{link.verifies.in:{link.verifies.out:{priority:must}}}"
    err = admin.get(f"/projects/{p}/items?ql={urllib.parse.quote(deep)}", expect=422)
    assert "at most 2 levels" in err["error"]["message"]
    # depth two is fine
    admin.get(f"/projects/{p}/items?ql={urllib.parse.quote('link.satisfies.out:{link.verifies.in:{priority:must}}')}")
    # the structured form has the same limit
    leaf = {"field": "link.verifies.out", "op": "match", "match": [{"field": "field.priority", "values": ["must"]}]}
    mid = {"field": "link.verifies.in", "op": "match", "match": [leaf]}
    top = {"field": "link.satisfies.out", "op": "match", "match": [mid]}
    three = {**mid, "match": [{**leaf, "match": [{"field": "link.verifies.in", "op": "match", "match": [
        {"field": "state", "values": ["draft"]}]}]}]}
    admin.get(f"/projects/{p}/items?cond={urllib.parse.quote(json.dumps([three]))}", expect=422)
    admin.get(f"/projects/{p}/items?cond={urllib.parse.quote(json.dumps([mid]))}")  # two levels
    admin.post(f"/projects/{p}/query/format", {"conditions": [top]}, expect=422)


def test_an_unknown_field_or_link_type_in_a_sub_query_is_refused_by_name(admin, world):
    p = world["project"]

    def refused(ql):
        err = admin.get(f"/projects/{p}/items?ql={urllib.parse.quote(ql)}", expect=422)
        return err["error"]["message"]

    assert "nonexistent_field" in refused("link.verifies.in:{field.nonexistent_field:1}")
    assert "nonexistent_field" in refused("link.verifies.in:{nonexistent_field:1}")
    assert "no_such_link" in refused("link.no_such_link.in:{state:draft}")
    assert "no_such_link" in refused("link.verifies.in:{link.no_such_link.out:*}")
    assert "nonexistent_field" in refused("link.satisfies.out:{link.verifies.in:{field.nonexistent_field:1}}")
    # structured: the same names the field, and a saved view is refused before it is stored
    bad = [{"field": "link.verifies.in", "op": "match", "match": [{"field": "field.nonexistent_field", "values": ["1"]}]}]
    err = admin.get(f"/projects/{p}/items?cond={urllib.parse.quote(json.dumps(bad))}", expect=422)
    assert "nonexistent_field" in err["error"]["message"]
    err = admin.post(f"/projects/{p}/queries", {"name": "bad", "query": {"conditions": bad}}, expect=422)
    assert "nonexistent_field" in err["error"]["message"]
    err = admin.post(f"/projects/{p}/query/format", {"conditions": bad}, expect=422)
    assert "nonexistent_field" in json.dumps(err)


def test_malformed_braces_are_refused(admin, world):
    p = world["project"]
    for ql in ("link.verifies.in:{}", "link.verifies.in:{state:draft", "state:{draft}", "link.verifies.in:{state:draft))",
               "priority:must }"):
        admin.get(f"/projects/{p}/items?ql={urllib.parse.quote(ql)}", expect=422)
    # 'match' needs a link field and conditions
    for bad in ({"field": "priority", "op": "match", "match": [{"field": "type", "values": ["task"]}]},
                {"field": "link.verifies.in", "op": "match"},
                {"field": "link.verifies.in", "op": "in", "match": [{"field": "type", "values": ["task"]}]}):
        admin.get(f"/projects/{p}/items?cond={urllib.parse.quote(json.dumps([bad]))}", expect=422)


def test_hostile_nesting_and_length_are_refused_not_crashed(admin, world):
    p = world["project"]

    def ql(text, expect=422):
        return admin.get(f"/projects/{p}/items?ql={urllib.parse.quote(text)}", expect=expect)

    # parentheses, NOT chains and braces: a message, never a 500 (the recursion limit of the parser is not reached)
    assert "nested too deeply" in ql("(" * 500 + "priority:must" + ")" * 500)["error"]["message"]
    assert "nested too deeply" in ql("NOT " * 400 + "priority:must")["error"]["message"]
    assert "nested too deeply" in ql("(" * 9 + "priority:must" + ")" * 9)["error"]["message"]
    mixed = "(NOT (link.verifies.in:{(" * 3 + "priority:must" + ")})" * 3
    assert ql(mixed)["error"]["message"]
    assert "longer than" in ql("priority:must " * 400)["error"]["message"]
    ql("(" * 8 + "priority:must" + ")" * 8, expect=200)  # at the limit it still works
    ql("NOT " * 4 + "priority:must", expect=200)
    # the same limits in the JSON form (conditions, saved views, boards, bulk edit)
    deep: dict = {"field": "type", "values": ["task"]}
    for _ in range(300):
        deep = {"or": [deep]}
    err = admin.get(f"/projects/{p}/items?cond={urllib.parse.quote(json.dumps([deep]))}", expect=422)
    assert err["error"]["message"]
    admin.post(f"/projects/{p}/query/format", {"conditions": [deep]}, expect=422)
    admin.post(f"/projects/{p}/queries", {"name": "deep", "query": {"conditions": [deep]}}, expect=422)
    very_deep = "[" * 5000 + "]" * 5000  # beyond what the JSON decoder itself reads
    admin.get(f"/projects/{p}/items?cond={urllib.parse.quote(very_deep)}", expect=422)
    deep_json = '[{"or": ' * 60 + json.dumps([deep]) + "}]" * 60  # nested far beyond the limit, but decodable
    admin.get(f"/projects/{p}/items?cond={urllib.parse.quote(deep_json)}", expect=422)
    # also through a report filter
    kpi = {"id": "k", "type": "kpi", "filter": {"ql": "(" * 500 + "priority:must" + ")" * 500}}
    _preview(admin, p, {k: v for k, v in kpi.items() if k not in ("id", "type")}, expect=422)


# --- the project boundary ------------------------------------------------------------------------------------


@pytest.fixture
def two_projects(admin, world, make_user):
    """A second project whose items link to and from PX; one of its test cases is an analysis that exists only there."""
    admin.post("/projects", {"key": "OTH", "name": "Other", "template": "systems_engineering"})
    other_test = new_item(admin, "OTH", "test_case", f"{SECRET} test", fields={"method": "inspection"})["key"]
    other_req = new_item(admin, "OTH", "system_requirement", f"{SECRET} requirement", fields={"priority": "must"})["key"]
    # OTH's test verifies PX's R4 (a link from another project onto an item of PX) ...
    _link(admin, "OTH", "verifies", other_test, f"PX:{world['R4']}")
    # ... and PX's element E3 satisfies OTH's requirement (a link from PX to an item of another project)
    _link(admin, "PX", "satisfies", world["E3"], f"OTH:{other_req}")
    reader, _ = make_user("viewer", "PX", "px_reader")
    return {"test": other_test, "req": other_req, "reader": reader}


def test_a_far_end_in_another_project_never_matches_and_is_not_revealed(admin, world, two_projects):
    w, p = world, world["project"]
    reader = two_projects["reader"]
    for who in (admin, reader):
        # the far end only exists in OTH: R4 and E3 do not match conditions that its far end would satisfy
        assert _ql(who, p, f"{REQ} link.verifies.in:{{field.method:inspection}}") == set()
        assert _ql(who, p, f"{REQ} link.verifies.in:{{title:{SECRET}}}") == set()
        assert _ql(who, p, f"type:system_element link.satisfies.out:{{title:{SECRET}}}") == set()
        assert _ql(who, p, "type:system_element link.satisfies.out:{priority:must}") == keys(w, "E1")
        # the negation is true for them, as for any item without a matching link: nothing tells the two cases apart
        assert w["R4"] in _ql(who, p, f"{REQ} NOT link.verifies.in:{{field.method:inspection}}")
        assert w["E3"] in _ql(who, p, f"type:system_element NOT link.satisfies.out:{{title:{SECRET}}}")
    # the existence check of the existing condition is unchanged (the link is there)
    assert w["R4"] in _ql(admin, p, f"{REQ} link.verifies.in:*")
    # the reverse: PX's tests do not match from OTH
    assert _ql(admin, "OTH", "type:system_requirement link.verifies.in:{field.method:analysis}") == set()


def test_a_report_filter_cannot_reach_another_project(admin, world, two_projects):
    reader = two_projects["reader"]
    kpi = {"id": "k", "type": "kpi", "filter": {"ql": f"title:{SECRET}"}}
    out = reader.post("/projects/PX/reports/preview-widget", kpi)
    assert out["ok"] and out["value"] == 0
    out = reader.post("/projects/PX/reports/preview-widget",
                      {**kpi, "filter": {"ql": f"link.verifies.in:{{title:{SECRET}}}"}})
    assert out["ok"] and out["value"] == 0
    # OTH itself has two such items — the same filter counts them there, for someone who may read OTH
    assert admin.post("/projects/OTH/reports/preview-widget", kpi)["value"] == 2
    # the reader of PX has no access to OTH at all
    reader.post("/projects/OTH/reports/preview-widget", kpi, expect=(403, 404))
    # a sum cannot be steered at OTH's items either
    out = reader.post("/projects/PX/reports/preview-widget",
                      {"id": "s", "type": "kpi", "metric": "sum", "value_field": "estimate", "filter": {"ql": f"title:{SECRET}"}})
    assert out["ok"] and out["value"] == 0 and out["count"] == 0


# --- parse / format and saved views --------------------------------------------------------------------------


@pytest.mark.parametrize("text", [
    "type:system_requirement link.verifies.in:{field.method:analysis}",
    "type:system_requirement NOT link.verifies.in:{field.method:analysis}",
    "type:system_requirement (link.verifies.in:{field.method:analysis} OR priority:could)",
    "type:system_element link.satisfies.out:{link.verifies.in:{field.method:(manual OR analysis)} priority:must}",
    "link.verifies.in:{(field.method:analysis OR state:draft)}",
    'link.verifies.in:{title:"two words" NOT state:draft}',
])
def test_parse_and_format_round_trip(admin, world, text):
    p = world["project"]
    parsed = admin.post(f"/projects/{p}/query/parse", {"text": text})
    # the structured form carries the nested conditions
    assert "match" in json.dumps(parsed["conditions"])
    again = admin.post(f"/projects/{p}/query/format", {"q": parsed["q"], "conditions": parsed["conditions"]})["text"]
    assert admin.post(f"/projects/{p}/query/parse", {"text": again}) == parsed
    # formatting is stable
    assert admin.post(f"/projects/{p}/query/format", {"q": parsed["q"], "conditions": parsed["conditions"]})["text"] == again


def test_a_saved_view_with_a_nested_condition_keeps_it(admin, world):
    w, p = world, world["project"]
    parsed = admin.post(f"/projects/{p}/query/parse",
                        {"text": f"{REQ} NOT link.verifies.in:{{field.method:analysis}}"})
    saved = admin.post(f"/projects/{p}/queries", {"name": "Not analysed", "query": {"conditions": parsed["conditions"]}},
                       expect=201)
    listed = next(x for x in admin.get(f"/projects/{p}/queries") if x["id"] == saved["id"])
    assert listed["query"]["conditions"] == parsed["conditions"]
    assert listed["count"] == len(keys(w, "R3", "R4"))


# --- reports: ql, sum, avg ------------------------------------------------------------------------------------


def _preview(api, p, widget, expect=(200, 201)):
    return api.post(f"/projects/{p}/reports/preview-widget", {"id": "w", "type": "kpi", **widget}, expect=expect)


def test_a_kpi_with_ql_equals_the_item_list_count(admin, world):
    p = world["project"]
    for ql in (f"{REQ} link.verifies.in:{{field.method:analysis}}",
               f"{REQ} NOT link.verifies.in:{{field.method:analysis}}",
               "type:system_element link.satisfies.out:{link.verifies.in:{field.method:analysis}}",
               f"{REQ} (link.verifies.in:{{field.method:manual}} OR priority:should)",
               "state:draft"):
        listed = admin.get(f"/projects/{p}/items?ql={urllib.parse.quote(ql)}&limit=1")["total"]
        out = _preview(admin, p, {"filter": {"ql": ql}})
        assert out["ok"] and out["value"] == listed, ql
    assert _preview(admin, p, {"filter": {"ql": f"{REQ} NOT link.verifies.in:{{field.method:analysis}}"}})["value"] == 2
    # ql combines with the other filter parts (types, states) and with a percent numerator
    out = _preview(admin, p, {"filter": {"ql": "link.verifies.in:{field.method:analysis}", "types": ["system_requirement"]}})
    assert out["value"] == 2
    out = _preview(admin, p, {"metric": "percent", "filter": {"types": ["system_requirement"]},
                              "percent_of": {"ql": "link.verifies.in:*"}})
    assert out["value"] == 75 and out["numerator"] == 3 and out["denominator"] == 4
    # charts and tables take the same filter
    chart = admin.post(f"/projects/{p}/reports/preview-widget",
                       {"id": "c", "type": "chart", "group_by": "type", "filter": {"ql": "link.verifies.in:{field.method:manual}"}})
    assert chart["total"] == 2
    table = admin.post(f"/projects/{p}/reports/preview-widget",
                       {"id": "t", "type": "table", "filter": {"ql": "link.verifies.in:{field.method:manual}"}})
    assert table["total"] == 2 and {r["key"] for r in table["rows"]} == keys(world, "R1", "R3")


def test_sum_and_average_report_the_missing_values(admin, world):
    p = world["project"]
    out = _preview(admin, p, {"metric": "sum", "value_field": "estimate", "filter": {"types": ["system_requirement"]}})
    # R1 3 + R2 2.5 + R3 3 = 8.5; R4 has no estimate: left out, not a zero
    assert out["ok"] and out["value"] == 8.5 and out["counted"] == 3 and out["missing"] == 1 and out["count"] == 4
    out = _preview(admin, p, {"metric": "avg", "value_field": "estimate", "filter": {"types": ["system_requirement"]}})
    assert out["value"] == pytest.approx(8.5 / 3, abs=1e-5) and out["counted"] == 3 and out["missing"] == 1
    # "field.estimate" is accepted as well; with the nested query: R1 and R2
    out = _preview(admin, p, {"metric": "sum", "value_field": "field.estimate",
                              "filter": {"ql": "link.verifies.in:{field.method:analysis}"}})
    assert out["value"] == 5.5 and out["missing"] == 0 and out["counted"] == 2
    # a whole selection without values: the sum is 0, the average is none, everything is missing
    out = _preview(admin, p, {"metric": "sum", "value_field": "estimate", "filter": {"types": ["system_element"]}})
    assert out["value"] == 0 and out["counted"] == 0 and out["missing"] == 3
    out = _preview(admin, p, {"metric": "avg", "value_field": "estimate", "filter": {"types": ["system_element"]}})
    assert out["value"] is None and out["missing"] == 3
    # a target gives the traffic light
    out = _preview(admin, p, {"metric": "sum", "value_field": "estimate", "target": 9,
                              "filter": {"types": ["system_requirement"]}})
    assert out["status"] == "bad"


def test_a_sum_over_the_variant_path_matches_the_database_path(admin, world):
    p = world["project"]
    variant = new_item(admin, p, "variant", "Everything", fields={"selection": ["ANY"]})["key"]
    base = {"metric": "sum", "value_field": "estimate", "filter": {"types": ["system_requirement"]}}
    sql = _preview(admin, p, base)
    py = _preview(admin, p, {**base, "filter": {**base["filter"], "variant": variant}})
    assert (py["value"], py["counted"], py["missing"], py["count"]) == (sql["value"], sql["counted"], sql["missing"],
                                                                         sql["count"])


def test_sum_over_a_non_number_field_is_refused(admin, world, team):
    p = world["project"]
    for field in ("priority", "title", "safe_state", "no_such_field", None):
        widget = {"metric": "sum", **({"value_field": field} if field else {}), "filter": {}}
        _preview(admin, p, widget, expect=422)
    err = _preview(admin, p, {"metric": "avg", "value_field": "priority"}, expect=422)
    assert "priority" in err["error"]["message"] and "number" in err["error"]["message"]
    # also when a report is saved
    widget = {"id": "w", "type": "kpi", "metric": "sum", "value_field": "priority"}
    admin.post(f"/projects/{p}/reports", {"title": "bad", "widgets": [widget]}, expect=422)
    # a valid report round-trips with the new properties
    good = {"id": "w", "type": "kpi", "metric": "sum", "value_field": "estimate",
            "filter": {"ql": f"{REQ} link.verifies.in:*"}}
    report = admin.post(f"/projects/{p}/reports", {"title": "Effort", "widgets": [good]}, expect=201)
    data = admin.get(f"/projects/{p}/reports/{report['id']}/data")["w"]
    assert data["ok"] and data["value"] == 8.5 and data["metric"] == "sum"
    # a query-language filter that does not parse is refused when the report is saved
    broken = {**good, "filter": {"ql": "link.verifies.in:{field.nonexistent_field:1}"}}
    err = admin.post(f"/projects/{p}/reports", {"title": "bad", "widgets": [broken]}, expect=422)
    assert "nonexistent_field" in err["error"]["message"]
    admin.put(f"/projects/{p}/reports/{report['id']}", {"title": "Effort", "widgets": [broken]}, expect=422)
    # the contributor of the team may use it; a viewer may preview but not save
    team["viewer"].post(f"/projects/{p}/reports", {"title": "x", "widgets": [good]}, expect=403)
    assert _preview(team["viewer"], p, {"metric": "sum", "value_field": "estimate"})["ok"]


# --- the demo --------------------------------------------------------------------------------------------------


def test_the_demo_shows_nested_link_queries(db, admin):
    from almlight.seed.demo import seed_demo

    seed_demo(db)
    views = {v["name"]: v for v in admin.get("/projects/DEMO/queries")}
    automated = views["Verified by an automated test"]
    assert automated["count"] == 2  # the range test and the HART test are automated
    listed = admin.get("/projects/DEMO/items?ql=" + urllib.parse.quote(
        "type:system_requirement link.verifies.in:{field.method:automated}"))
    assert listed["total"] == automated["count"]
    assert "match" in json.dumps(automated["query"]["conditions"])
    report = next(r for r in admin.get("/projects/DEMO/reports") if r["title"] == "Effort by test situation")
    data = admin.get(f"/projects/DEMO/reports/{report['id']}/data")
    assert all(d["ok"] for d in data.values()), data
    with_test, without_test = data["e1"], data["e2"]
    assert with_test["metric"] == "sum" and with_test["counted"] <= with_test["count"] == 2
    assert without_test["count"] == admin.get("/projects/DEMO/items?type=system_requirement&limit=1&ql=" + urllib.parse.quote(
        "NOT link.verifies.in:*"))["total"]


# --- limits of what a widget can show or combine ---------------------------------------------------------------


def test_the_far_end_examples_of_the_work_management_chapter_parse_and_run(admin, world):
    """The examples of docs/15 use only the shipped model; this one is nested twice (link inside link)."""
    p = world["project"]
    ql = "type:system_requirement NOT link.derives_from.in:{state:approved link.verifies.in:{state:ready}}"
    assert _ql(admin, p, ql) == keys(world, "R1", "R2", "R3", "R4")  # nothing is derived from any of them yet
    parsed = admin.post(f"/projects/{p}/query/parse", {"text": ql}, expect=200)
    assert parsed


def test_a_sum_too_large_for_a_number_is_none_with_a_note_and_does_not_break_the_report(admin, world):
    p = world["project"]
    for name in ("R1", "R2"):
        admin.patch(f"/projects/{p}/items/{world[name]}", {"fields": {"estimate": 1e308}})
    both = [{"id": "s", "type": "kpi", "title": "Sum", "metric": "sum", "value_field": "estimate",
             "filter": {"ql": "key:" + world["R1"] + " OR key:" + world["R2"]}},
            {"id": "a", "type": "kpi", "title": "Average", "metric": "avg", "value_field": "estimate",
             "filter": {"types": ["system_requirement"]}},
            {"id": "c", "type": "kpi", "title": "Count", "metric": "count", "filter": {}}]
    report = admin.post(f"/projects/{p}/reports", {"title": "Large", "widgets": both}, expect=201)
    data = admin.get(f"/projects/{p}/reports/{report['id']}/data")   # a 500 here was the bug: the whole report failed
    assert data["s"]["ok"] and data["s"]["value"] is None and "too large" in data["s"]["note"]
    assert data["s"]["status"] is None and data["s"]["counted"] == 2
    assert data["a"]["ok"] and data["a"]["value"] is not None and "note" not in data["a"]  # 1e308 + 2.5 + 3 + ... / 3
    assert data["c"]["ok"] and data["c"]["value"] == 10
    # the item-by-item path (a variant filter) gives the same answer
    variant = new_item(admin, p, "variant", "Everything", fields={"selection": ["ANY"]})["key"]
    out = _preview(admin, p, {"metric": "sum", "value_field": "estimate", "target": 5,
                              "filter": {"types": ["system_requirement"], "variant": variant,
                                         "ql": "key:" + world["R1"] + " OR key:" + world["R2"]}})
    assert out["ok"] and out["value"] is None and out["status"] is None and "too large" in out["note"]
    # one such value alone is still a number
    admin.patch(f"/projects/{p}/items/{world['R2']}", {"fields": {"estimate": 1}})
    assert _preview(admin, p, {"metric": "sum", "value_field": "estimate",
                               "filter": {"ql": "key:" + world["R1"]}})["value"] == 1e308


def test_the_helper_that_makes_a_number_of_a_sum_never_raises():
    from decimal import Decimal

    from almlight.modules.reports.service import _plain_number

    assert _plain_number(Decimal("2E+308")) is None and _plain_number(Decimal("NaN")) is None
    assert _plain_number(float("inf")) is None and _plain_number(10**400) is None and _plain_number(None) is None
    assert _plain_number(Decimal("8.5")) == 8.5 and _plain_number(Decimal("3")) == 3 and isinstance(
        _plain_number(Decimal("3")), int)


def test_a_percent_kpi_whose_two_filters_together_break_a_limit_is_refused_when_it_is_saved(admin, world):
    p = world["project"]
    long_one = 'title:"' + "a" * 2500 + '"'                    # ~2,500 characters: passes alone
    deep = "(" * 8 + "priority:must" + ")" * 8              # 8 levels: passes alone (the limit)

    def kpi(a, b):
        return {"id": "k", "type": "kpi", "metric": "percent", "filter": {"ql": a}, "percent_of": {"ql": b}}

    for a, b, fragment in ((long_one, long_one, "longer than 4000"), (deep, "state:draft", "nested too deeply")):
        for alone in (a, b):  # each filter alone is within the limits ...
            assert _preview(admin, p, {"filter": {"ql": alone}})["ok"]
        # ... but the numerator joins them as "(a) (b)", which is one level deeper and as long as both
        err = admin.post(f"/projects/{p}/reports", {"title": "too much", "widgets": [kpi(a, b)]}, expect=422)
        assert fragment in err["error"]["message"], err
        preview = admin.post(f"/projects/{p}/reports/preview-widget", kpi(a, b), expect=422)
        assert fragment in preview["error"]["message"]
    # each part alone is saved, and a combination that fits is saved and evaluates
    ok = admin.post(f"/projects/{p}/reports", {"title": "fits", "widgets": [kpi("state:draft", "priority:must")]},
                    expect=201)
    assert admin.get(f"/projects/{p}/reports/{ok['id']}/data")["k"]["ok"]
    admin.post(f"/projects/{p}/reports", {"title": "alone", "widgets": [
        {"id": "k", "type": "kpi", "filter": {"ql": long_one}}]}, expect=201)


def test_a_report_saved_before_the_check_loses_only_the_widget_whose_filters_cannot_be_combined(admin, world, db):
    from sqlalchemy import update

    from almlight.modules.reports.models import Report

    p = world["project"]
    long_one = 'title:"' + "a" * 2500 + '"'
    good = {"id": "g", "type": "kpi", "metric": "count"}
    report = admin.post(f"/projects/{p}/reports", {"title": "old", "widgets": [good]}, expect=201)
    bad = {"id": "k", "type": "kpi", "metric": "percent", "filter": {"ql": long_one}, "percent_of": {"ql": long_one}}
    db.execute(update(Report).where(Report.id == report["id"]).values(widgets=[{**good, "title": "", "width": 6}, bad]))
    db.commit()
    data = admin.get(f"/projects/{p}/reports/{report['id']}/data")  # was a 500 for the whole report
    assert data["g"]["ok"] and data["k"]["ok"] is False and "cannot be combined" in data["k"]["error"]
