"""Rating matrices: ``matrix`` computed fields (a 2-D lookup enum x enum -> enum), scored enum options that formulas
read, the template category, the heat-map endpoints and the sort of enum fields by option order."""

from __future__ import annotations

import copy
import itertools

import pytest
from conftest import new_item
from pydantic import ValidationError

from almlight.modules.items.fields import apply_computed
from almlight.modules.projects.metamodel import (
    HIDEABLE_PAGES,
    FieldDef,
    ItemTypeDef,
    ProjectTemplate,
    available_templates,
    dump_config,
)

# --- building blocks ------------------------------------------------------------------------------------------------

IMPACT = ["negligible", "moderate", "major", "severe"]
FEAS = ["very_low", "low", "medium", "high"]
RISK = ["r1", "r2", "r3", "r4", "r5"]
# an EXAMPLE table, not taken from any standard
RISK_TABLE = {
    "negligible": dict(very_low="r1", low="r1", medium="r1", high="r1"),
    "moderate": dict(very_low="r1", low="r2", medium="r2", high="r3"),
    "major": dict(very_low="r1", low="r2", medium="r3", high="r4"),
    "severe": dict(very_low="r1", low="r3", medium="r4", high="r5"),
}
GRADE_TABLE = {"small": dict(a="ok", b="warn"), "medium": dict(a="warn", b="bad"), "large": dict(a="bad", b="bad")}


def opts(*keys: str, scored: bool = False) -> list[dict]:
    return [{"key": k, "label": k.replace("_", " ").capitalize(), **({"value": n} if scored else {})}
            for n, k in enumerate(keys)]


def enum(key: str, *options: str, scored: bool = False, **extra) -> dict:
    return {"key": key, "label": key.replace("_", " ").capitalize(), "type": "enum",
            "options": opts(*options, scored=scored), **extra}


def matrix_field(key: str, results: list[str], rows: str, cols: str, table: dict, **extra) -> dict:
    return enum(key, *results, matrix={"rows": rows, "cols": cols, "table": table, **extra})


def rating_type(*, with_workflow: bool = False) -> dict:
    """A type with a 4x4 table (impact x feasibility -> r1..r5) and a 3x2 table whose results sort differently as
    text than as options (ok < warn < bad)."""
    t: dict = {"key": "rating", "label": "Rating", "prefix": "RAT", "category": "risk", "fields": [
        enum("impact", *IMPACT), enum("feasibility", *FEAS),
        matrix_field("risk_value", RISK, "impact", "feasibility", RISK_TABLE, after="residual_value"),
        enum("residual_feasibility", *FEAS),
        matrix_field("residual_value", RISK, "impact", "residual_feasibility", RISK_TABLE),
        enum("size", "small", "medium", "large"), enum("kind", "a", "b"),
        matrix_field("grade", ["ok", "warn", "bad"], "size", "kind", GRADE_TABLE),
    ]}
    if with_workflow:
        t["workflow"] = "retiring"
    return t


def with_type(admin, project: str, t: dict, workflows: list[dict] | None = None) -> dict:
    cfg = admin.get(f"/projects/{project}/config")["config"]
    cfg["item_types"].append(t)
    cfg["workflows"] += workflows or []
    admin.put(f"/projects/{project}/config", {"config": cfg})
    return cfg


def item_type(*fields: dict) -> dict:
    return {"key": "t", "label": "T", "prefix": "TT", "fields": list(fields)}


def refused(t: dict, text: str) -> None:
    with pytest.raises(ValidationError, match=text):
        ItemTypeDef.model_validate(t)


def matrix_cfg(**over) -> dict:
    return {"rows": "p", "cols": "q", "table": {"a": {"x": "r1", "y": "r2"}, "b": {"x": "r2", "y": "r2"}}, **over}


def basic(**over) -> dict:
    """A valid minimal type: inputs p (a, b), q (x, y) and the matrix field m."""
    return item_type(enum("p", "a", "b"), enum("q", "x", "y"), enum("m", "r1", "r2", matrix=matrix_cfg(**over)))


# --- evaluation -----------------------------------------------------------------------------------------------------


@pytest.fixture
def mx(admin, project):
    with_type(admin, project, rating_type())
    return project


def test_matrix_evaluates_every_cell_on_create_and_update(admin, mx):
    p = f"/projects/{mx}/items"
    for r, c in itertools.product(IMPACT, FEAS):
        it = new_item(admin, mx, "rating", f"{r} {c}", fields={"impact": r, "feasibility": c})
        assert it["fields"]["risk_value"] == RISK_TABLE[r][c], (r, c)
    for r, c in itertools.product(["small", "medium", "large"], ["a", "b"]):
        it = new_item(admin, mx, "rating", f"{r} {c}", fields={"size": r, "kind": c})
        assert it["fields"]["grade"] == GRADE_TABLE[r][c], (r, c)
    # an update recomputes from the stored inputs
    it = new_item(admin, mx, "rating", "moves", fields={"impact": "severe", "feasibility": "high"})
    assert it["fields"]["risk_value"] == "r5"
    moved = admin.patch(f"{p}/{it['key']}", {"fields": {"impact": "negligible"}})
    assert moved["fields"]["risk_value"] == "r1"
    again = admin.patch(f"{p}/{it['key']}", {"fields": {"feasibility": None}})  # an input is emptied -> not rated
    assert "risk_value" not in again["fields"] and again["fields"]["impact"] == "negligible"


def test_matrix_missing_or_unknown_input_gives_no_value_and_no_error(admin, mx):
    only_rows = new_item(admin, mx, "rating", "one input", fields={"impact": "major"})
    assert "risk_value" not in only_rows["fields"]
    nothing = new_item(admin, mx, "rating", "no input")
    assert "risk_value" not in nothing["fields"]
    # an option that no longer exists (the model changed after the item was saved) is not an error either
    t = ItemTypeDef.model_validate(rating_type())
    out = apply_computed(t.fields, {"impact": "gone", "feasibility": "low", "risk_value": "r3"})
    assert "risk_value" not in out and out["impact"] == "gone"
    out = apply_computed(t.fields, {"impact": "major", "feasibility": 3})
    assert "risk_value" not in out


def test_matrix_value_sent_by_a_client_is_overwritten(admin, mx):
    it = new_item(admin, mx, "rating", "hand set", fields={"impact": "severe", "feasibility": "high",
                                                           "risk_value": "r1"})
    assert it["fields"]["risk_value"] == "r5"
    patched = admin.patch(f"/projects/{mx}/items/{it['key']}", {"fields": {"risk_value": "r2", "grade": "ok"}})
    assert patched["fields"]["risk_value"] == "r5" and "grade" not in patched["fields"]
    unrated = new_item(admin, mx, "rating", "no inputs", fields={"risk_value": "r4"})
    assert "risk_value" not in unrated["fields"]  # a hand-set value without inputs is dropped too


def test_matrix_chained_after_formula_and_classify():
    """formula -> classify -> matrix -> matrix: every step is an enum or number field that can be queried."""
    t = ItemTypeDef.model_validate(item_type(
        {"key": "a", "label": "A", "type": "integer"}, {"key": "b", "label": "B", "type": "integer"},
        {"key": "total", "label": "Total", "type": "integer", "formula": "a + b"},
        enum("level", "low", "mid", "high", classify={"field": "total", "bands": [[0, "low"], [4, "mid"], [8, "high"]]}),
        enum("kind", "k1", "k2"),
        matrix_field("m1", ["x1", "x2", "x3"], "level", "kind", {
            "low": dict(k1="x1", k2="x1"), "mid": dict(k1="x1", k2="x2"), "high": dict(k1="x2", k2="x3")}),
        enum("env", "e1", "e2"),
        matrix_field("m2", ["fine", "check"], "m1", "env", {
            "x1": dict(e1="fine", e2="fine"), "x2": dict(e1="fine", e2="check"), "x3": dict(e1="check", e2="check")}),
    ))
    cases = [(1, 1, "k2", "e2", "low", "x1", "fine"), (2, 3, "k2", "e1", "mid", "x2", "fine"),
             (5, 4, "k2", "e2", "high", "x3", "check"), (5, 4, "k1", "e1", "high", "x2", "fine")]
    for a, b, k, e, level, m1, m2 in cases:
        out = apply_computed(t.fields, {"a": a, "b": b, "kind": k, "env": e})
        assert (out["total"], out["level"], out["m1"], out["m2"]) == (a + b, level, m1, m2)
    out = apply_computed(t.fields, {"a": 1, "kind": "k1", "env": "e1"})  # a missing number degrades the whole chain
    assert not {"total", "level", "m1", "m2"} & set(out)


def test_scored_enum_options_feed_a_formula():
    factors = ["elapsed", "expertise", "knowledge", "window", "equipment"]
    t = ItemTypeDef.model_validate(item_type(
        *[enum(f, "none", "low", "mid", "high", scored=True) for f in factors],
        {"key": "potential", "label": "Potential", "type": "integer", "formula": " + ".join(factors)},
        *[enum(f"imp_{n}", "n", "m", "s", scored=True) for n in "abcd"],
        {"key": "impact", "label": "Impact", "type": "integer", "formula": "max(imp_a, imp_b, imp_c, imp_d)"},
        enum("potential_band", "high", "medium", "low", classify={"field": "potential",
                                                                  "bands": [[0, "high"], [3, "medium"], [9, "low"]]}),
    ))
    vals = {"elapsed": "high", "expertise": "mid", "knowledge": "low", "window": "none", "equipment": "mid"}
    out = apply_computed(t.fields, vals)
    assert out["potential"] == 3 + 2 + 1 + 0 + 2 and out["potential_band"] == "medium"
    # one factor missing -> not rated, no wrong number
    partial = {k: v for k, v in vals.items() if k != "window"}
    out = apply_computed(t.fields, partial)
    assert "potential" not in out and "potential_band" not in out
    # the maximum over four categories, and a stored option that was removed reads as missing
    out = apply_computed(t.fields, {"imp_a": "n", "imp_b": "s", "imp_c": "m", "imp_d": "n"})
    assert out["impact"] == 2
    out = apply_computed(t.fields, {"imp_a": "n", "imp_b": "gone", "imp_c": "m", "imp_d": "n"})
    assert "impact" not in out
    assert apply_computed(t.fields, {"imp_a": "n", "imp_b": "n", "imp_c": "n", "imp_d": "n"})["impact"] == 0


def test_scored_view_is_a_view_only_the_stored_value_stays_the_option_key():
    t = ItemTypeDef.model_validate(item_type(
        enum("s", "lo", "hi", scored=True), {"key": "twice", "label": "Twice", "type": "integer", "formula": "s * 2"}))
    out = apply_computed(t.fields, {"s": "hi"})
    assert out == {"s": "hi", "twice": 2}


def test_scored_enum_through_the_api(admin, project):
    t = item_type(*[enum(f, "low", "high", scored=True) for f in ("a", "b")],
                  {"key": "sum", "label": "Sum", "type": "integer", "formula": "a + b"})
    t.update(key="scored", prefix="SCO")
    with_type(admin, project, t)
    it = new_item(admin, project, "scored", "two", fields={"a": "high", "b": "high"})
    assert it["fields"]["sum"] == 2
    half = new_item(admin, project, "scored", "one", fields={"a": "high"})
    assert "sum" not in half["fields"]


# --- validation (each rule has a negative test) ---------------------------------------------------------------------


def test_a_valid_matrix_type_is_accepted():
    ItemTypeDef.model_validate(basic())
    ItemTypeDef.model_validate(rating_type())


def test_reject_incomplete_table_and_name_the_cells():
    table = {"a": {"x": "r1"}, "b": {"x": "r2", "y": "r2"}}
    refused(basic(table=table), r"incomplete.*a / y")
    refused(basic(table={"a": {"x": "r1", "y": "r1"}}), r"incomplete.*b / x, b / y")  # a whole row is missing
    with pytest.raises(ValidationError, match="empty"):
        ItemTypeDef.model_validate(basic(table={"a": {"x": "r1"}, "b": {}}))
    with pytest.raises(ValidationError, match="empty"):
        ItemTypeDef.model_validate(basic(table={}))
    ok = ItemTypeDef.model_validate(basic())
    assert ok.field("m").matrix.table["a"]["y"] == "r2"


def test_incomplete_table_names_at_most_five_cells():
    keys = [f"a{n}" for n in range(8)]
    table = {k: {"x": "r1"} for k in keys}  # column y is missing in every row: 8 cells
    t = item_type(enum("p", *keys), enum("q", "x", "y"),
                  enum("m", "r1", matrix={"rows": "p", "cols": "q", "table": table}))
    with pytest.raises(ValidationError, match=r"and \d+ more"):
        ItemTypeDef.model_validate(t)


def test_reject_unknown_row_and_column_keys():
    refused(basic(table={"a": {"x": "r1", "y": "r1"}, "b": {"x": "r1", "y": "r1"}, "zz": {"x": "r1", "y": "r1"}}),
            r"rows that are not options of 'p': \['zz'\]")
    refused(basic(table={"a": {"x": "r1", "y": "r1", "w": "r1"}, "b": {"x": "r1", "y": "r1"}}),
            r"columns that are not options of 'q': \['w'\]")


def test_reject_result_that_is_not_an_option():
    refused(basic(table={"a": {"x": "r1", "y": "r9"}, "b": {"x": "r1", "y": "r1"}}),
            r"results that are not options of the field: \['r9'\]")


def test_reject_axis_missing_not_enum_or_the_field_itself():
    refused(basic(rows="nope"), r"unknown fields \['nope'\]")
    refused(basic(cols="nope"), r"unknown fields \['nope'\]")
    num = item_type({"key": "p", "label": "P", "type": "integer"}, enum("q", "x", "y"),
                    enum("m", "r1", "r2", matrix=matrix_cfg()))
    refused(num, r"rows 'p' must be an enum field")
    multi = item_type(enum("q", "x", "y"), {**enum("p", "a", "b"), "type": "multienum"},
                      enum("m", "r1", "r2", matrix=matrix_cfg()))
    refused(multi, r"rows 'p' must be an enum field")
    text = item_type(enum("p", "a", "b"), {"key": "q", "label": "Q", "type": "string"},
                     enum("m", "r1", "r2", matrix=matrix_cfg()))
    refused(text, r"cols 'q' must be an enum field")
    refused(item_type(enum("p", "a", "b"), enum("q", "x", "y"),
                      enum("m", "r1", "r2", matrix=matrix_cfg(rows="m", cols="q"))), r"rows cannot be the field itself")
    with pytest.raises(ValidationError, match="two different fields"):
        ItemTypeDef.model_validate(item_type(enum("p", "a", "b"), enum("m", "r1", matrix={
            "rows": "p", "cols": "p", "table": {"a": {"a": "r1", "b": "r1"}, "b": {"a": "r1", "b": "r1"}}})))


def test_reject_matrix_on_a_non_enum_and_together_with_classify_or_formula():
    base = {"key": "m", "label": "M", "matrix": matrix_cfg()}
    for bad in ({"type": "integer"}, {"type": "string"}, {"type": "multienum", "options": opts("r1", "r2")}):
        with pytest.raises(ValidationError, match="must be an enum"):
            FieldDef.model_validate({**base, **bad})
    both = {**base, "type": "enum", "options": opts("r1", "r2")}
    with pytest.raises(ValidationError, match="cannot be combined"):
        FieldDef.model_validate({**both, "classify": {"field": "p", "bands": [[0, "r1"]]}})
    with pytest.raises(ValidationError, match="cannot be combined"):
        FieldDef.model_validate({**both, "formula": "1 + 1"})


def test_reject_an_axis_defined_later_and_a_cycle():
    # a computed axis (here itself a matrix) must be defined before the field that reads it
    inner = matrix_field("inner", ["r1", "r2"], "p", "q", matrix_cfg()["table"])
    outer = matrix_field("outer", ["r1", "r2"], "inner", "q", matrix_cfg()["table"])
    ok = item_type(enum("p", "a", "b"), enum("q", "x", "y"), inner, enum("inner_x", "x", "y"), outer)
    refused({**ok, "fields": [ok["fields"][0], ok["fields"][1], outer, inner]}, r"must be defined before")
    # A reads B, B reads A: impossible by the order rule
    a = matrix_field("ma", ["r1", "r2"], "p", "mb", {"a": dict(r1="r1", r2="r1"), "b": dict(r1="r1", r2="r1")})
    b = matrix_field("mb", ["r1", "r2"], "p", "ma", {"a": dict(r1="r1", r2="r1"), "b": dict(r1="r1", r2="r1")})
    refused(item_type(enum("p", "a", "b"), a, b), r"must be defined before")
    # an input enum may sit anywhere
    ItemTypeDef.model_validate(item_type(matrix_field("m", ["r1", "r2"], "p", "q", matrix_cfg()["table"]),
                                         enum("p", "a", "b"), enum("q", "x", "y")))


def test_reject_after_that_is_unknown_not_a_matrix_other_type_or_itself():
    refused(basic(after="nope"), r"after 'nope' must be another matrix field")
    refused(basic(after="p"), r"after 'p' must be another matrix field")
    refused(basic(after="m"), r"after 'm' must be another matrix field")
    # a field of another item type is not reachable: it is unknown in this one
    refused(basic(after="residual_value"), r"after 'residual_value' must be another matrix field")
    ok = item_type(enum("p", "a", "b"), enum("q", "x", "y"),
                   enum("m", "r1", "r2", matrix=matrix_cfg(after="m2")), enum("m2", "r1", "r2", matrix=matrix_cfg()))
    ItemTypeDef.model_validate(ok)


def test_reject_more_than_20_options_per_axis_and_more_than_400_cells():
    keys = [f"a{n}" for n in range(21)]
    t = item_type(enum("p", *keys), enum("q", "x", "y"), enum("m", "r1", matrix={
        "rows": "p", "cols": "q", "table": {k: {"x": "r1", "y": "r1"} for k in keys}}))
    refused(t, r"has 21 options \(at most 20\)")
    twenty = [f"a{n}" for n in range(20)]
    ItemTypeDef.model_validate(item_type(enum("p", *twenty), enum("q", "x", "y"), enum("m", "r1", matrix={
        "rows": "p", "cols": "q", "table": {k: {"x": "r1", "y": "r1"} for k in twenty}})))
    cols = [f"c{n}" for n in range(21)]
    with pytest.raises(ValidationError, match=r"441 cells \(at most 400\)"):
        FieldDef.model_validate(enum("m", "r1", matrix={"rows": "p", "cols": "q",
                                                         "table": {k: {c: "r1" for c in cols} for k in keys}}))


def test_reject_a_formula_that_reads_an_enum_without_scores():
    refused(item_type(enum("p", "a", "b"), {"key": "n", "label": "N", "type": "integer", "formula": "p + 1"}),
            r"these options have no score \(value\): \['a', 'b'\]")
    half = enum("p", "a", "b")
    half["options"][0]["value"] = 1
    refused(item_type(half, {"key": "n", "label": "N", "type": "integer", "formula": "p + 1"}),
            r"no score \(value\): \['b'\]")
    ItemTypeDef.model_validate(item_type(enum("p", "a", "b", scored=True),
                                         {"key": "n", "label": "N", "type": "integer", "formula": "p + 1"}))


def test_old_configurations_validate_unchanged_and_new_keys_default():
    for t in available_templates().values():
        if t.category != "general":
            continue  # the safety and security templates use matrices and scored options on purpose
        for it in t.item_types:
            for f in it.fields:
                assert f.matrix is None and all(o.value is None for o in f.options)
    cfg = dump_config(available_templates()["systems_engineering"])
    cfg.pop("category", None)
    cfg.pop("standards", None)  # a stored configuration of an earlier version lacks both keys
    parsed = ProjectTemplate.model_validate(cfg)
    assert parsed.category == "general" and parsed.standards == []


def test_matrices_is_a_hideable_page():
    assert "matrices" in HIDEABLE_PAGES


# --- project configuration endpoint, template updates ---------------------------------------------------------------


def test_put_config_accepts_a_valid_matrix_and_refuses_invalid_ones(admin, project):
    cfg = admin.get(f"/projects/{project}/config")["config"]
    cfg["item_types"].append(rating_type())
    saved = admin.put(f"/projects/{project}/config", {"config": cfg})
    again = next(t for t in saved["config"]["item_types"] if t["key"] == "rating")
    assert next(f for f in again["fields"] if f["key"] == "risk_value")["matrix"]["table"]["severe"]["high"] == "r5"
    version = admin.get(f"/projects/{project}/config")["version"]
    # a missing cell
    broken = copy.deepcopy(saved["config"])
    rt = next(t for t in broken["item_types"] if t["key"] == "rating")
    next(f for f in rt["fields"] if f["key"] == "risk_value")["matrix"]["table"]["severe"].pop("high")
    res = admin.put(f"/projects/{project}/config", {"config": broken}, expect=422)
    assert res["error"]["message"] == "Invalid configuration"
    assert "severe / high" in str(res["error"]["details"])
    # removing an option that a table uses is refused and the table is named
    broken = copy.deepcopy(saved["config"])
    rt = next(t for t in broken["item_types"] if t["key"] == "rating")
    imp = next(f for f in rt["fields"] if f["key"] == "impact")
    imp["options"] = [o for o in imp["options"] if o["key"] != "major"]
    res = admin.put(f"/projects/{project}/config", {"config": broken}, expect=422)
    assert "risk_value" in str(res["error"]["details"]) and "major" in str(res["error"]["details"])
    assert admin.get(f"/projects/{project}/config")["version"] == version  # nothing was stored


def test_template_update_adds_a_matrix_field(admin, project, monkeypatch):
    from almlight.modules.projects import service

    # the project has the inputs only; the shipped template (here: a stand-in) also has the matrix field
    full = rating_type()
    lean = copy.deepcopy(full)
    lean["fields"] = [f for f in lean["fields"] if f["key"] in ("impact", "feasibility")]
    with_type(admin, project, lean)
    shipped = dump_config(available_templates()["systems_engineering"])
    shipped["item_types"].append(full)
    monkeypatch.setattr(service, "available_templates",
                        lambda: {"systems_engineering": ProjectTemplate.model_validate(shipped)})
    diff = admin.get(f"/projects/{project}/template-updates")
    assert {(f["type"], f["key"]) for f in diff["fields"]} >= {("rating", "risk_value"), ("rating", "grade")}
    admin.post(f"/projects/{project}/template-updates")
    cfg = admin.get(f"/projects/{project}/config")["config"]
    rt = next(t for t in cfg["item_types"] if t["key"] == "rating")
    assert next(f for f in rt["fields"] if f["key"] == "risk_value")["matrix"]["rows"] == "impact"
    it = new_item(admin, project, "rating", "after the update", fields={"impact": "major", "feasibility": "medium"})
    assert it["fields"]["risk_value"] == "r3"


# --- sort ----------------------------------------------------------------------------------------------------------


def test_sort_enum_fields_by_option_order_nulls_last(admin, mx):
    made = {}
    for size, kind in [("large", "a"), ("small", "a"), ("medium", "a"), (None, None), ("small", "b")]:
        f = {k: v for k, v in (("size", size), ("kind", kind)) if v}
        made[new_item(admin, mx, "rating", f"{size} {kind}", fields=f)["key"]] = (size, kind)
    q = f"/projects/{mx}/items?type=rating&sort="
    asc = [made[i["key"]] for i in admin.get(q + "field.grade")["items"]]
    # grade: ok < warn < bad (the key text would sort bad < ok < warn); the item without inputs is last
    assert asc == [("small", "a"), ("medium", "a"), ("small", "b"), ("large", "a"), (None, None)]  # ties: creation order
    desc = [made[i["key"]] for i in admin.get(q + "-field.grade")["items"]]
    assert desc[0] == ("large", "a") and desc[1:3] == [("medium", "a"), ("small", "b")] and desc[-1] == (None, None)
    # an input enum sorts by option order too (small < medium < large; the key text would give large < medium < small)
    assert [made[i["key"]][0] for i in admin.get(q + "field.size")["items"]] == \
        ["small", "small", "medium", "large", None]


# --- ratings endpoints ---------------------------------------------------------------------------------------------

RETIRING = {"key": "retiring", "label": "Retiring", "states": [
    {"key": "draft", "label": "Draft", "category": "draft", "initial": True},
    {"key": "retired", "label": "Retired", "category": "obsolete", "frozen": True}],
    "transitions": [{"key": "retire", "label": "Retire", "from": ["draft"], "to": "retired"}]}


def test_ratings_api_counts_per_cell(admin, project):
    with_type(admin, project, rating_type(with_workflow=True), [RETIRING])
    a = new_item(admin, project, "rating", "one", fields={"impact": "severe", "feasibility": "high"})
    new_item(admin, project, "rating", "two", fields={"impact": "severe", "feasibility": "high"})
    new_item(admin, project, "rating", "three", fields={"impact": "major", "feasibility": "low"})
    new_item(admin, project, "rating", "unrated", fields={"impact": "major"})
    listing = admin.get(f"/projects/{project}/matrices")
    assert listing["enabled"] is True
    heads = {(m["type"], m["field"]): m for m in listing["matrices"]}
    assert set(heads) == {("rating", "risk_value"), ("rating", "residual_value"), ("rating", "grade")}
    head = heads[("rating", "risk_value")]
    assert head["after"] == "residual_value" and head["rows"]["field"] == "impact" and head["cols"]["field"] == "feasibility"
    assert [o["key"] for o in head["rows"]["options"]] == IMPACT and [o["key"] for o in head["results"]] == RISK
    assert head["table"]["severe"]["high"] == "r5" and head["rated"] == 3 and head["unrated"] == 1
    d = admin.get(f"/projects/{project}/matrices/rating/risk_value")
    assert d["cells"]["severe"]["high"]["count"] == 2 and a["key"] in d["cells"]["severe"]["high"]["keys"]
    assert d["cells"]["major"]["low"] == {"count": 1, "keys": [d["cells"]["major"]["low"]["keys"][0]]}
    assert "negligible" not in d["cells"] and d["unrated"] == 1 and d["stale"] == 0
    # the residual matrix reads its own input and shows no item (no residual feasibility entered)
    r = admin.get(f"/projects/{project}/matrices/rating/residual_value")
    assert r["cells"] == {} and r["unrated"] == 4


def test_ratings_cell_keys_are_capped(admin, project):
    with_type(admin, project, rating_type())
    for n in range(27):
        new_item(admin, project, "rating", f"n{n}", fields={"impact": "major", "feasibility": "low"})
    cell = admin.get(f"/projects/{project}/matrices/rating/risk_value")["cells"]["major"]["low"]
    assert cell["count"] == 27 and len(cell["keys"]) == 25


def test_ratings_scoped_to_the_project(admin, make_user, project):
    with_type(admin, project, rating_type())
    new_item(admin, project, "rating", "mine", fields={"impact": "severe", "feasibility": "high"})
    admin.post("/projects", {"key": "OT", "name": "Other", "template": "systems_engineering"})
    with_type(admin, "OT", rating_type())
    for n in range(3):
        new_item(admin, "OT", "rating", f"theirs{n}", fields={"impact": "severe", "feasibility": "high"})
    mine = admin.get(f"/projects/{project}/matrices/rating/risk_value")
    assert mine["cells"]["severe"]["high"]["count"] == 1
    assert all(k.startswith("RAT-") for k in mine["cells"]["severe"]["high"]["keys"])
    theirs = admin.get("/projects/OT/matrices/rating/risk_value")
    assert theirs["cells"]["severe"]["high"]["count"] == 3
    # a member of the other project only: the first project is not even visible
    outsider, user = make_user("viewer", "OT")
    outsider.get(f"/projects/{project}/matrices", expect=404)
    outsider.get(f"/projects/{project}/matrices/rating/risk_value", expect=404)
    assert outsider.get("/projects/OT/matrices/rating/risk_value")["cells"]["severe"]["high"]["count"] == 3
    # a viewer of the first project may read; a user without any membership may not
    viewer, _ = make_user("viewer", project)
    assert viewer.get(f"/projects/{project}/matrices/rating/risk_value")["rated"] == 1
    nobody, _ = make_user()
    nobody.get(f"/projects/{project}/matrices", expect=404)
    nobody.get("/projects/OT/matrices/rating/risk_value", expect=404)


def test_ratings_unknown_type_field_or_a_field_without_matrix_is_404(admin, mx):
    p = f"/projects/{mx}/matrices"
    admin.get(f"{p}/nope/risk_value", expect=404)
    admin.get(f"{p}/rating/nope", expect=404)
    admin.get(f"{p}/rating/impact", expect=404)  # an enum, but not a matrix
    admin.get(f"{p}/system_requirement/priority", expect=404)
    res = admin.get(f"{p}/rating/nope", expect=404)
    assert "rating.nope" in res["error"]["message"]
    admin.get("/projects/NOPE/matrices", expect=404)


def test_ratings_disabled_without_a_matrix_field(admin, project):
    assert admin.get(f"/projects/{project}/matrices") == {"enabled": False, "matrices": []}


def test_ratings_excludes_obsolete_items_unless_asked(admin, project):
    with_type(admin, project, rating_type(with_workflow=True), [RETIRING])
    keep = new_item(admin, project, "rating", "keep", fields={"impact": "major", "feasibility": "low"})
    gone = new_item(admin, project, "rating", "gone", fields={"impact": "major", "feasibility": "low"})
    admin.post(f"/projects/{project}/items/{gone['key']}/transitions/retire", {})
    base = f"/projects/{project}/matrices/rating/risk_value"
    d = admin.get(base)
    assert d["cells"]["major"]["low"] == {"count": 1, "keys": [keep["key"]]} and d["include_obsolete"] is False
    d = admin.get(base + "?include_obsolete=true")
    assert d["cells"]["major"]["low"]["count"] == 2 and d["include_obsolete"] is True


def test_ratings_reports_stale_results_after_a_model_change(admin, project):
    cfg = with_type(admin, project, rating_type())
    new_item(admin, project, "rating", "old", fields={"impact": "major", "feasibility": "low"})
    base = f"/projects/{project}/matrices/rating/risk_value"
    assert admin.get(base)["stale"] == 0
    cfg = admin.get(f"/projects/{project}/config")["config"]
    rt = next(t for t in cfg["item_types"] if t["key"] == "rating")
    next(f for f in rt["fields"] if f["key"] == "risk_value")["matrix"]["table"]["major"]["low"] = "r4"
    admin.put(f"/projects/{project}/config", {"config": cfg})
    d = admin.get(base)
    assert d["stale"] == 1 and d["cells"]["major"]["low"]["count"] == 1  # the stored value is r2, the table says r4
    # the item recomputes on its next save
    key = d["cells"]["major"]["low"]["keys"][0]
    saved = admin.patch(f"/projects/{project}/items/{key}", {"fields": {"impact": "major", "feasibility": "low"}})
    assert saved["fields"]["risk_value"] == "r4" and admin.get(base)["stale"] == 0


def test_ratings_labels_follow_the_model_translations_and_language(admin, project):
    t = rating_type()
    cfg = admin.get(f"/projects/{project}/config")["config"]
    cfg["item_types"].append(t)
    cfg["translations"] = {"de": {"Rating": "Bewertung", "Severe": "Gravierend"}}
    admin.put(f"/projects/{project}/config", {"config": cfg})
    de = admin.get(f"/projects/{project}/matrices/rating/risk_value", headers={"Accept-Language": "de"})
    assert de["type_label"] == "Bewertung" and de["rows"]["options"][3]["label"] == "Gravierend"
    en = admin.get(f"/projects/{project}/matrices/rating/risk_value")
    assert en["type_label"] == "Rating" and en["rows"]["options"][3]["label"] == "Severe"
    res = admin.get(f"/projects/{project}/matrices/rating/nope", expect=404, headers={"Accept-Language": "de"})
    assert res["error"]["message"] == "Bewertungsmatrix „rating.nope“ nicht gefunden"


# --- template category ----------------------------------------------------------------------------------------------


def test_category_defaults_to_general_and_unknown_or_too_many_standards_are_refused():
    shipped = {k: t.category for k, t in available_templates().items()}
    for key in ("systems_engineering", "lean_requirements", "function_oriented"):
        assert shipped[key] == "general"
    base = dump_config(available_templates()["lean_requirements"])
    for bad in ({"category": "industry"}, {"category": ""}, {"standards": [f"S{n}" for n in range(9)]},
                {"standards": ["x" * 61]}, {"standards": [""]}):
        with pytest.raises(ValidationError):
            ProjectTemplate.model_validate({**base, **bad})
    ok = ProjectTemplate.model_validate({**base, "category": "safety_security", "standards": ["ISO 26262"]})
    assert ok.category == "safety_security" and ok.standards == ["ISO 26262"]


def test_templates_api_is_localised_and_ordered_by_category(admin, monkeypatch):
    from almlight.modules.projects import router

    base = dump_config(available_templates()["lean_requirements"])
    safe = ProjectTemplate.model_validate({
        **base, "key": "aaa_safety", "label": "Safety template", "description": "Works with standards.",
        "category": "safety_security", "standards": ["ISO 26262"],
        "translations": {"de": {"Safety template": "Sicherheitsvorlage", "Works with standards.": "Arbeitet mit Normen.",
                                "Requirement": "Anforderung"}}})
    shipped = {**available_templates(), "aaa_safety": safe}
    monkeypatch.setattr(router, "available_templates", lambda: shipped)
    en = admin.get("/templates")
    cats = [t["category"] for t in en]
    assert {t["key"] for t in en} == set(shipped)
    assert cats == sorted(cats, key=lambda c: c != "general")  # general first, then by label within a group
    for group in ("general", "safety_security"):
        labels = [t["label"].lower() for t in en if t["category"] == group]
        assert labels == sorted(labels)
    row = next(t for t in en if t["key"] == "aaa_safety")
    assert row["label"] == "Safety template" and row["category"] == "safety_security"
    assert row["standards"] == ["ISO 26262"] and "item_types" in row
    assert {t["category"] for t in en if t["key"] in ("lean_requirements", "systems_engineering",
                                                     "function_oriented")} == {"general"}
    de = admin.get("/templates", headers={"Accept-Language": "de-DE,de;q=0.9"})
    row = next(t for t in de if t["key"] == "aaa_safety")
    assert row["label"] == "Sicherheitsvorlage" and row["description"] == "Arbeitet mit Normen."
    assert "Anforderung" in row["item_types"] or "Requirement" in row["item_types"]
    other = next(t for t in de if t["key"] == "lean_requirements")
    assert other["label"] == "Lean Requirements & Test"  # no translation: English as the fallback
    assert admin.get("/templates", headers={"Accept-Language": "fr"})[0]["category"] == "general"


def test_templates_api_needs_a_signed_in_user(anon):
    anon.get("/templates", expect=401)


# --- the medini connector prefers a safety goal type ----------------------------------------------------------------


def test_medini_suggestion_prefers_a_safety_goal_type_when_the_model_has_one(admin, project, db):
    from sqlalchemy import select

    from almlight.modules.connectors import medini
    from almlight.modules.projects.models import Project

    def suggested() -> dict[str, str]:
        db.expire_all()
        proj = db.execute(select(Project).where(Project.key == project)).scalar_one()
        return medini.suggestion(proj, None).types  # type: ignore[arg-type]

    assert suggested()["Safety goal"] == "system_requirement"  # unchanged without the type
    with_type(admin, project, {"key": "safety_goal", "label": "Safety goal", "prefix": "SG", "category": "requirement"})
    assert suggested()["Safety goal"] == "safety_goal"
    assert suggested()["Failure mode"] == "risk"
