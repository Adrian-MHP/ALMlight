"""Function orientation: evidence status per configuration, functional chains and the shelf of function building
blocks. Everything runs against projects made from the ``function_oriented`` template through the API; each test
builds the few items it needs. The views are bound through ``semantics``, so a project from the generic
``systems_engineering`` template reports all three as disabled."""

from types import SimpleNamespace

import pytest
from conftest import approve, new_item
from sqlalchemy import select, update

from almlight.modules.items.models import Item
from almlight.modules.projects.metamodel import Semantics
from almlight.modules.projects.models import Project


class Product:
    """Builds the items a test needs in a project made from the function_oriented template."""

    def __init__(self, admin, make_user, key: str = "RS") -> None:
        admin.post("/projects", {"key": key, "name": f"Products {key}", "template": "function_oriented"})
        self.admin, self.key, self.p = admin, key, f"/projects/{key}"
        self.c, self.c_user = make_user("contributor", key, f"con{key.lower()}")
        self.r, _ = make_user("reviewer", key, f"rev{key.lower()}")
        self.v, _ = make_user("viewer", key, f"vie{key.lower()}")

    # building blocks --------------------------------------------------------------------------------------------
    def item(self, type_: str, title: str, **extra) -> str:
        return new_item(self.c, self.key, type_, title, **extra)["key"]

    def link(self, type_: str, source: str, target: str, **attributes) -> None:
        self.c.post(f"{self.p}/links", {"type": type_, "source": source, "target": target,
                                        "attributes": attributes}, expect=201)

    def features(self, *extra: str) -> dict[str, str]:
        """A mandatory root UNIT with the optional features ECO, BOOST, DUCT, PRO (and more), in this order."""
        keys = {"UNIT": self.item("feature", "Product", fields={"code": "UNIT", "feature_kind": "mandatory"})}
        for code in ("ECO", "BOOST", "DUCT", "PRO", *extra):
            keys[code] = self.item("feature", code.title(), fields={"code": code}, parent=keys["UNIT"])
        return keys

    def variant(self, title: str, *codes: str) -> str:
        return self.item("variant", title, fields={"selection": list(codes)})

    def req(self, title: str, applicability: str | None = None) -> str:
        return self.item("compliance_requirement", title, fields={"regulation": "electrical_safety"},
                         applicability=applicability)

    def accept(self, key: str) -> None:
        """The real workflow: submit, then a second person accepts with an e-signature."""
        self.c.post(f"{self.p}/items/{key}/transitions/submit", {})
        approve(key, self.key, self.c, self.r, "accept")

    def evidence(self, title: str, req: str, applicability: str | None = None, accepted: bool = True) -> str:
        ev = self.item("compliance_evidence", title, applicability=applicability)
        self.link("demonstrates", ev, req)
        if accepted:
            self.accept(ev)
        return ev

    def evidence_on(self, title: str, req: str, basis: str, applicability: str | None = None) -> str:
        """Accepted evidence that demonstrates a requirement and rests on a test case."""
        ev = self.item("compliance_evidence", title, applicability=applicability)
        self.link("demonstrates", ev, req)
        self.link("based_on", ev, basis)
        self.accept(ev)
        return ev

    def link_id(self, source: str, type_: str) -> str:
        return next(lk["id"] for lk in self.c.get(f"{self.p}/items/{source}/links")
                    if lk["type"] == type_ and lk["direction"] == "outgoing")

    def test(self, title: str, verifies: tuple[str, ...] | list[str] = (), physical: int | None = None,
             applicability: str | None = None) -> str:
        fields = {} if physical is None else {"physical_tests": physical}
        tc = self.item("test_case", title, fields=fields, applicability=applicability)
        for target in verifies:
            self.link("verifies", tc, target)
        return tc

    def run(self, tc: str, result: str = "passed", **fields) -> None:
        run = self.item("test_run", f"Run of {tc}", fields=fields)
        rec = self.c.post(f"{self.p}/test-runs/{run}/records", {"test_cases": [tc]})[0]
        self.c.patch(f"{self.p}/test-runs/{run}/records/{rec['id']}", {"result": result})

    # views ------------------------------------------------------------------------------------------------------
    def evidence_of(self, variant: str | None = None):
        return self.c.get(f"{self.p}/functional/evidence", params={"variant": variant} if variant else None)

    def evidence_for(self, *codes: str):
        return self.c.post(f"{self.p}/functional/evidence", {"selection": list(codes)})

    def chains(self, variant: str | None = None):
        return self.c.get(f"{self.p}/functional/chains", params={"variant": variant} if variant else None)

    def chain(self, key: str, variant: str | None = None, **kw):
        return self.c.get(f"{self.p}/functional/chains/{key}", params={"variant": variant} if variant else None,
                          **kw)


@pytest.fixture
def product(admin, make_user) -> Product:
    return Product(admin, make_user)


def rows_by_key(view: dict) -> dict:
    return {r["requirement"]["key"]: r for r in view["rows"]}


def force_state(db, project_key: str, key: str, state: str) -> None:
    """Put an item into a state without walking the workflow (only for states that are hard to reach)."""
    pid = db.execute(select(Project.id).where(Project.key == project_key)).scalar_one()
    db.execute(update(Item).where(Item.project_id == pid, Item.key == key).values(state=state))
    db.commit()


def break_expression(db, project_key: str, *keys: str, expression: str = "ECO and (") -> None:
    """Store an applicability expression that cannot be read. The API refuses one, but a direct change, an import or
    a later change of the grammar can leave one behind; the views must cope with it."""
    pid = db.execute(select(Project.id).where(Project.key == project_key)).scalar_one()
    db.execute(update(Item).where(Item.project_id == pid, Item.key.in_(keys)).values(applicability=expression))
    db.commit()


# --- evidence status of a compliance requirement for a selection -------------------------------------------------


def test_status_available_in_progress_missing_for_a_stored_variant(product):
    s = product
    s.features()
    surge, head, flame, housing = (s.req("Surge immunity"), s.req("Display emissions"), s.req("Fire behaviour"),
                                  s.req("Seal retention", applicability="DUCT"))
    ev_surge = s.evidence("Report surge", surge, applicability="ECO or BOOST")
    ev_head = s.evidence("Display emissions draft", head, applicability="ECO", accepted=False)
    ev_flame = s.evidence("Plus fire report", flame, applicability="BOOST")
    s.evidence("Housing report", housing, applicability="DUCT")
    eco = s.variant("Eco", "UNIT", "ECO")

    out = s.evidence_of(eco)
    assert out["enabled"] is True and out["variant"] == {"key": eco, "title": "Eco", "obsolete": False}
    assert out["selection"] == ["ECO", "UNIT"] and out["errors"] == []
    rows = rows_by_key(out)
    assert list(rows) == [surge, head, flame]  # the housing requirement does not apply to this configuration
    assert [rows[k]["status"] for k in (surge, head, flame)] == ["available", "in_progress", "missing"]
    assert rows[surge]["evidence"][0]["key"] == ev_surge and rows[surge]["evidence"][0]["released"] is True
    assert (rows[head]["evidence"][0]["key"], rows[head]["evidence"][0]["released"],
            rows[head]["evidence"][0]["applicable"]) == (ev_head, False, True)
    # missing, but the evidence that exists for another configuration is the explanation of the gap
    gap = rows[flame]["evidence"]
    assert [(e["key"], e["applicable"], e["applicability"], e["released"]) for e in gap] == \
        [(ev_flame, False, "BOOST", True)]
    req = rows[surge]["requirement"]
    assert req["type"] == "compliance_requirement" and req["type_label"] == "Compliance Requirement"
    assert req["state"] == "draft" and req["fields"]["regulation"] == "electrical_safety"
    assert out["summary"]["physical_tests_reused"] == 0 and out["summary"]["physical_tests_open"] == 0
    assert (out["summary"]["requirements"], out["summary"]["available"], out["summary"]["in_progress"],
            out["summary"]["missing"], out["summary"]["recheck"], out["summary"]["reuse_pct"]) == (3, 1, 1, 1, 0, 33)
    assert "variants" not in out  # the listing is its own request: a computation per variant is not repeated here
    listed = next(v for v in s.evidence_of()["variants"] if v["key"] == eco)
    assert (listed["requirements"], listed["missing"], listed["reuse_pct"], listed["selection"]) == \
        (3, 1, 33, ["ECO", "UNIT"])

    plus = s.variant("Plus", "UNIT", "BOOST", "DUCT")
    out = s.evidence_of(plus)
    rows = rows_by_key(out)
    assert list(rows) == [surge, head, flame, housing]  # now the housing requirement applies
    assert [rows[k]["status"] for k in (surge, head, flame, housing)] == ["available", "missing", "available",
                                                                         "available"]
    assert out["summary"]["reuse_pct"] == 75 and out["summary"]["missing"] == 1


def test_the_listing_of_variants_is_built_only_for_the_request_without_a_variant(product, monkeypatch):
    """The listing computes the evidence of every variant: a request for one variant or one selection must not."""
    from almlight.modules.functional import service as functional_svc

    s = product
    s.features()
    s.req("Surge immunity")
    eco = s.variant("Eco", "UNIT", "ECO")
    s.variant("Boost", "UNIT", "BOOST")
    calls: list[str] = []
    real = functional_svc._variant_stats
    monkeypatch.setattr(functional_svc, "_variant_stats", lambda g, v: calls.append(v.key) or real(g, v))
    assert "variants" not in s.evidence_of(eco) and "variants" not in s.evidence_for("UNIT", "ECO")
    assert calls == []  # neither request built the listing
    assert len(s.evidence_of()["variants"]) == 2 and len(calls) == 2


def test_without_a_variant_only_the_variants_are_offered(product):
    s = product
    s.features()
    s.req("Surge immunity")
    eco = s.variant("Eco", "UNIT", "ECO")
    out = s.evidence_of()
    assert out["enabled"] is True and out["variant"] is None and out["rows"] == [] and out["nearest"] == []
    assert out["summary"]["requirements"] == 0 and out["summary"]["reuse_pct"] is None
    assert [v["key"] for v in out["variants"]] == [eco] and out["variants"][0]["requirements"] == 1


def test_requirement_changed_after_the_evidence_needs_a_recheck(product):
    s = product
    s.features()
    surge = s.req("Surge immunity")
    ev = s.evidence("Report surge", surge, applicability="ECO")
    assert rows_by_key(s.evidence_for("UNIT", "ECO"))[surge]["status"] == "available"

    s.c.patch(f"{s.p}/items/{surge}", {"title": "Surge immunity, revised"})  # the demonstrates link goes suspect
    out = s.evidence_for("UNIT", "ECO")
    row = rows_by_key(out)[surge]
    assert row["status"] == "recheck" and row["evidence"][0]["suspect"] is True
    assert out["summary"]["recheck"] == 1 and out["summary"]["available"] == 0 and out["summary"]["reuse_pct"] == 0

    # a second, current piece of evidence makes the requirement available again; the old one stays suspect
    ev2 = s.evidence("Report surge, revised", surge, applicability="ECO")
    row = rows_by_key(s.evidence_for("UNIT", "ECO"))[surge]
    assert row["status"] == "available"
    assert {e["key"]: e["suspect"] for e in row["evidence"]} == {ev: True, ev2: False}


def test_evidence_without_an_expression_is_never_reusable(product):
    s = product
    s.features()
    surge, head, third = s.req("Surge immunity"), s.req("Display emissions"), s.req("Fire behaviour")
    unscoped = s.evidence("Accepted, scope not stated", surge)  # accepted, but no applicability expression
    s.evidence("Scoped", head, applicability="ECO")
    s.evidence("Draft, scope not stated", third, accepted=False)

    out = s.evidence_for("UNIT", "ECO")
    rows = rows_by_key(out)
    assert rows[surge]["status"] == "missing"  # released, but it does not say for which configuration
    entry = rows[surge]["evidence"][0]
    assert (entry["key"], entry["released"], entry["applicable"], entry["unscoped"], entry["applicability"]) == \
        (unscoped, True, False, True, None)
    assert rows[third]["status"] == "missing"  # not even "in progress"
    assert rows[head]["status"] == "available"
    assert out["summary"]["unscoped_evidence"] == 2 and out["summary"]["available"] == 1
    assert out["summary"]["missing"] == 2

    # next to scoped evidence it still does not count, and it is still reported
    s.evidence("Scoped as well", surge, applicability="ECO")
    out = s.evidence_for("UNIT", "ECO")
    assert rows_by_key(out)[surge]["status"] == "available" and out["summary"]["unscoped_evidence"] == 2


def test_obsolete_evidence_and_obsolete_requirements_do_not_count(product, db):
    s = product
    s.features()
    surge, old = s.req("Surge immunity"), s.req("Withdrawn requirement")
    ev = s.evidence("Report", surge, applicability="ECO")
    s.evidence("Report of the withdrawn requirement", old, applicability="ECO")
    force_state(db, s.key, old, "obsolete")
    out = s.evidence_for("UNIT", "ECO")
    assert list(rows_by_key(out)) == [surge] and out["summary"]["requirements"] == 1
    force_state(db, s.key, ev, "superseded")  # a superseded report is not evidence any more
    row = rows_by_key(s.evidence_for("UNIT", "ECO"))[surge]
    assert row["status"] == "missing" and row["evidence"] == []


def test_adhoc_selection_equals_the_same_selection_stored_as_a_variant(product):
    s = product
    s.features()
    surge, head = s.req("Surge immunity"), s.req("Display emissions", applicability="DUCT")
    s.evidence("Report", surge, applicability="ECO")
    s.test("Lab test", verifies=[surge], physical=2)
    var = s.variant("Eco with housing", "UNIT", "ECO", "DUCT")
    stored, adhoc = s.evidence_of(var), s.evidence_for("DUCT", "ECO", "UNIT")  # order and duplicates do not matter
    assert adhoc["variant"] is None and stored["variant"]["key"] == var
    for field in ("selection", "errors", "summary", "rows"):
        assert adhoc[field] == stored[field]
    assert head in rows_by_key(adhoc)
    assert adhoc["summary"]["physical_tests_reused"] == 2
    # a computation: nothing was written
    assert s.c.get(f"{s.p}/items?q=Lab")["total"] == 1


def test_an_invalid_selection_returns_the_errors_and_still_computes(product):
    s = product
    s.features()
    surge = s.req("Surge immunity")
    s.evidence("Report", surge, applicability="ECO")
    out = s.evidence_for("ECO", "NOPE")  # no UNIT: parent and mandatory feature missing; NOPE is unknown
    text = " ".join(out["errors"])
    assert "Unknown feature 'NOPE'" in text and "needs its parent feature 'UNIT'" in text
    assert "Mandatory feature 'UNIT'" in text
    assert rows_by_key(out)[surge]["status"] == "available"  # computed all the same


def test_a_requirement_with_an_unreadable_expression_is_counted_and_flagged(product, db):
    s = product
    s.features()
    fine, broken = s.req("Surge immunity"), s.req("Seal retention")
    s.evidence("Report", fine, applicability="ECO")
    break_expression(db, s.key, broken)
    eco = s.variant("Eco", "UNIT", "ECO")
    plus = s.variant("Plus", "UNIT", "BOOST")
    for out in (s.evidence_of(eco), s.evidence_for("UNIT", "ECO"), s.evidence_of(plus), s.evidence_for()):
        rows = rows_by_key(out)
        assert list(rows) == [fine, broken]  # it applies to every selection, whatever the expression meant
        assert rows[broken]["requirement"]["applicability_error"] is True
        assert rows[broken]["requirement"]["applicability"] == "ECO and ("
        assert (rows[broken]["requirement"]["applicability_issue"], rows[broken]["requirement"]["unknown_codes"]) == \
            ("unreadable", [])
        assert rows[fine]["requirement"]["applicability_error"] is False
        assert (rows[fine]["requirement"]["applicability_issue"], rows[fine]["requirement"]["unknown_codes"]) == \
            (None, [])
        assert rows[broken]["status"] == "missing"  # it needs evidence like any other requirement
        assert out["summary"]["requirements"] == 2 and out["summary"]["invalid_applicability"] == 1
    assert rows_by_key(s.evidence_of(eco))[fine]["status"] == "available"
    assert s.evidence_of(eco)["summary"]["reuse_pct"] == 50  # not 100: the requirement did not drop out
    assert s.evidence_of()["summary"]["invalid_applicability"] == 0 and [
        v["requirements"] for v in s.evidence_of()["variants"]] == [2, 2]


def test_evidence_with_an_unreadable_expression_does_not_make_a_requirement_available(product, db):
    s = product
    s.features()
    req = s.req("Surge immunity")
    ev = s.evidence("Report, scope garbled", req, applicability="ECO")
    break_expression(db, s.key, ev)
    out = s.evidence_for("UNIT", "ECO")
    row = rows_by_key(out)[req]
    assert row["status"] == "missing"
    entry = row["evidence"][0]
    assert (entry["key"], entry["released"], entry["applicable"], entry["applicability_error"], entry["unscoped"]) == \
        (ev, True, False, True, False)
    assert out["summary"]["available"] == 0 and out["summary"]["reuse_pct"] == 0
    assert out["summary"]["invalid_applicability"] == 0  # the requirement itself is fine


def test_a_test_case_with_an_unreadable_expression_counts_as_applying(product, db):
    s = product
    s.features()
    a, c = s.req("Surge immunity"), s.req("Display emissions")
    s.evidence("Report A", a, applicability="ECO")  # c has no evidence
    reused = s.test("Lab A", verifies=[a], physical=2)
    open_ = s.test("Lab C", verifies=[c], physical=5)
    break_expression(db, s.key, reused, open_)
    out = s.evidence_for("UNIT", "BOOST")  # a is not evidenced for this selection either: both are open
    assert out["summary"]["physical_tests_open"] == 7 and out["summary"]["physical_tests_reused"] == 0
    out = s.evidence_for("UNIT", "ECO")  # the normal rule: reused when every requirement it verifies is available
    assert out["summary"]["physical_tests_reused"] == 2 and out["summary"]["physical_tests_open"] == 5
    tests = {t["key"]: t for r in rows_by_key(out).values() for t in r["tests"]}
    assert (tests[reused]["counted_as"], tests[reused]["applicable"], tests[reused]["applicability_error"]) == \
        ("reused", True, True)
    assert tests[open_]["counted_as"] == "open"


def test_a_requirement_naming_an_unknown_feature_code_is_counted_and_flagged(product):
    s = product
    s.features()  # UNIT, ECO, BOOST, DUCT, PRO
    fine = s.req("Surge immunity")
    typo = s.req("Seal retention", applicability="DUKT")  # DUCT misspelt: stored, but it can never hold
    mixed = s.req("Housing seal", applicability="ECO and (DUKT or NOPE)")
    s.evidence("Report", fine, applicability="ECO")
    eco = s.variant("Eco", "UNIT", "ECO")
    plus = s.variant("Plus", "UNIT", "BOOST")
    for out in (s.evidence_of(eco), s.evidence_for("UNIT", "ECO"), s.evidence_of(plus), s.evidence_for()):
        rows = rows_by_key(out)
        assert list(rows) == [fine, typo, mixed]  # both apply to every selection: the typo does not hide them
        assert [rows[k]["status"] for k in (typo, mixed)] == ["missing", "missing"]
        t = rows[typo]["requirement"]
        assert (t["applicability_error"], t["applicability_issue"], t["unknown_codes"], t["applicability"]) == \
            (True, "unknown_code", ["DUKT"], "DUKT")
        assert rows[mixed]["requirement"]["unknown_codes"] == ["DUKT", "NOPE"]
        assert rows[fine]["requirement"]["applicability_issue"] is None
        assert rows[fine]["requirement"]["unknown_codes"] == []
        assert rows[fine]["requirement"]["applicability_error"] is False
        assert out["summary"]["requirements"] == 3 and out["summary"]["invalid_applicability"] == 2
    assert s.evidence_of(eco)["summary"]["reuse_pct"] == 33  # the typo did not raise the share
    assert s.evidence_of()["summary"]["invalid_applicability"] == 0


def test_evidence_naming_an_unknown_feature_code_does_not_make_a_requirement_available(product):
    s = product
    s.features()
    req = s.req("Surge immunity")
    ev = s.evidence("Report, scope misspelt", req, applicability="EC0 or BOOST")  # a zero for the O: EC0 is no feature
    out = s.evidence_for("UNIT", "BOOST")  # BOOST holds, but the expression as a whole cannot be trusted
    row = rows_by_key(out)[req]
    assert row["status"] == "missing"
    entry = row["evidence"][0]
    assert (entry["key"], entry["released"], entry["applicable"], entry["unscoped"]) == (ev, True, False, False)
    assert (entry["applicability_error"], entry["applicability_issue"], entry["unknown_codes"]) == \
        (True, "unknown_code", ["EC0"])
    assert out["summary"]["available"] == 0 and out["summary"]["invalid_applicability"] == 0
    # evidence with a correctly written scope counts; the misspelt one stays listed, not applicable
    good = s.evidence("Report, scope corrected", req, applicability="ECO or BOOST")
    row = rows_by_key(s.evidence_for("UNIT", "BOOST"))[req]
    assert row["status"] == "available"
    assert [e["key"] for e in row["evidence"] if e["applicable"]] == [good]


def test_a_test_case_naming_an_unknown_feature_code_counts_as_applying(product):
    s = product
    s.features()
    a = s.req("Surge immunity")
    s.evidence("Report A", a, applicability="ECO")
    tc = s.test("Lab A", verifies=[a], physical=4, applicability="DUKT")
    out = s.evidence_for("UNIT", "ECO")
    assert out["summary"]["physical_tests_reused"] == 4 and out["summary"]["physical_tests_open"] == 0
    test = rows_by_key(out)[a]["tests"][0]
    assert (test["key"], test["counted_as"], test["applicable"], test["applicability_issue"],
            test["unknown_codes"]) == (tc, "reused", True, "unknown_code", ["DUKT"])
    assert s.evidence_for("UNIT", "BOOST")["summary"]["physical_tests_open"] == 4  # applies there too: open


def test_nothing_is_unknown_in_a_model_without_feature_types(product, admin):
    s = product
    cfg = admin.get(f"{s.p}/config")["config"]
    feature = next(t for t in cfg["item_types"] if t["key"] == "feature")
    feature["fields"] = [f for f in feature["fields"] if f["key"] != "code"]  # no feature model any more
    admin.put(f"{s.p}/config", {"config": cfg})
    req = s.req("Seal retention", applicability="DUKT")
    out = s.evidence_for("ECO")
    assert out["rows"] == [] and out["summary"]["invalid_applicability"] == 0  # evaluated as written: false for ECO
    row = rows_by_key(s.evidence_for("DUKT"))[req]
    assert row["requirement"]["applicability_error"] is False and row["requirement"]["unknown_codes"] == []
    assert row["requirement"]["applicability_issue"] is None


def test_a_viewer_can_ask_for_an_ad_hoc_selection(product):
    s = product
    s.features()
    s.req("Surge immunity")
    out = s.v.post(f"{s.p}/functional/evidence", {"selection": ["UNIT"]})
    assert out["enabled"] is True and out["summary"]["requirements"] == 1


def test_test_status_ignores_the_variant_field_of_the_run(product):
    s = product
    s.features()
    surge = s.req("Surge immunity")
    tc = s.test("Lab test", verifies=[surge], physical=2)
    s.evidence("Report", surge, applicability="ECO")
    eco = s.variant("Eco", "UNIT", "ECO")
    s.run(tc, "passed", variant="VAR-99")  # the campaign was recorded for another configuration
    row = rows_by_key(s.evidence_of(eco))[surge]
    assert [t["status"] for t in row["tests"]] == ["passed"]
    # the master's Verification page is variant-aware and says "not run" for this configuration (unchanged)
    assert s.c.get(f"{s.p}/items/{surge}/verification", params={"variant": eco})["status"] == "not_run"


# --- physical tests ------------------------------------------------------------------------------------------------


def test_physical_tests_are_reused_or_open_and_counted_once(product):
    s = product
    s.features()
    a, b, c = s.req("Surge immunity"), s.req("Radiated emissions"), s.req("Display emissions")
    other = s.item("system_requirement", "A requirement that needs no evidence")
    s.evidence("Report A", a, applicability="ECO")
    s.evidence("Report B", b, applicability="ECO")  # c has no evidence: missing
    t1 = s.test("Lab A", verifies=[a], physical=2)  # reused
    t2 = s.test("Lab A and B", verifies=[a, b], physical=3)  # reused, counted once although it verifies two
    t3 = s.test("Lab B and C", verifies=[b, c], physical=4)  # one of its requirements is missing: open
    t4 = s.test("Lab C", verifies=[c], physical=7)  # open
    t5 = s.test("Inspection A", verifies=[a])  # no number: counts as zero
    t6 = s.test("Plus-only lab test", verifies=[a], physical=100, applicability="BOOST")  # not for this configuration
    s.test("Lab of the plain requirement", verifies=[other], physical=50)  # verifies no compliance requirement
    out = s.evidence_for("UNIT", "ECO")
    assert out["summary"]["physical_tests_reused"] == 5 and out["summary"]["physical_tests_open"] == 11
    rows = rows_by_key(out)
    counted = {t["key"]: t["counted_as"] for r in rows.values() for t in r["tests"]}
    assert counted == {t1: "reused", t2: "reused", t3: "open", t4: "open", t5: "reused", t6: None}
    assert [t["key"] for t in rows[b]["tests"]] == [t2, t3] and rows[b]["tests"][1]["physical_tests"] == 4
    six = next(t for t in rows[a]["tests"] if t["key"] == t6)
    assert six["applicable"] is False and six["applicability"] == "BOOST" and six["physical_tests"] == 100
    # for the plus configuration the picture changes: that lab applies, the others do not
    plus = s.evidence_for("UNIT", "BOOST")
    assert plus["summary"]["physical_tests_reused"] == 0 and plus["summary"]["physical_tests_open"] == 100 + 2 + 3 + 4 + 7


# --- nearest configurations --------------------------------------------------------------------------------------


def test_nearest_configurations_by_similarity(product):
    s = product
    s.features("LUX")
    surge = s.req("Surge immunity")
    s.evidence("Report", surge, applicability="ECO")
    base = s.variant("Base", "UNIT", "ECO", "DUCT", "PRO")
    same = s.variant("Same as base", "UNIT", "ECO", "DUCT", "PRO")
    c_ = s.variant("C", "UNIT", "ECO", "DUCT")
    s.variant("D", "UNIT", "BOOST")
    s.variant("E", "LUX")  # nothing in common: not near
    f_ = s.variant("F", "UNIT", "ECO", "DUCT", "PRO", "BOOST")
    g_ = s.variant("G", "UNIT", "ECO")
    h_ = s.variant("H", "UNIT", "ECO", "PRO")
    s.variant("I", "UNIT", "DUCT", "BOOST", "LUX")
    s.variant("J", "UNIT")
    out = s.evidence_of(base)
    near = out["nearest"]
    assert [n["key"] for n in near] == [same, f_, c_, h_, g_]  # at most five; ties in the order of creation
    assert [n["similarity"] for n in near] == [1.0, 0.8, 0.75, 0.75, 0.5]
    assert [n["shared"] for n in near] == [4, 4, 3, 3, 2]
    assert near[1]["only_variant"] == ["BOOST"] and near[1]["only_selected"] == []
    assert all(n["reuse_pct"] == 100 for n in near) and base not in {n["key"] for n in near}
    # an ad-hoc selection is compared with every stored variant, including the identical ones
    adhoc = s.evidence_for("UNIT", "ECO", "DUCT", "PRO")["nearest"]
    assert [n["key"] for n in adhoc][:2] == [base, same] and len(adhoc) == 5
    d = next(v for v in s.evidence_of()["variants"] if v["key"] != base and v["selection"] == ["BOOST", "UNIT"])
    assert d["reuse_pct"] == 0  # the evidence is for ECO only


# --- the chain world ---------------------------------------------------------------------------------------------


def chain_world(s: Product) -> SimpleNamespace:
    """One functional chain with every kind of gap: see the comments for what is missing where."""
    w = SimpleNamespace()
    s.features()
    w.fn1 = s.item("function", "Provide comfort", fields={"function_kind": "customer_function"})
    w.fn2 = s.item("function", "Close the housing", parent=w.fn1)
    w.fn3 = s.item("function", "Lock the housing", parent=w.fn1, applicability="BOOST")
    w.se1 = s.item("system_element", "Housing panel")
    w.se2 = s.item("system_element", "Latch")
    w.if1 = s.item("interface", "Housing-frame interface")
    s.link("realizes", w.se1, w.fn2)  # fn1 has no element and is no step; fn3 neither
    w.chain = s.item("functional_chain", "Outdoor housing chain",
                     fields={"chain_kind": "operation", "chain_owner": s.c_user["id"]})
    s.link("delivers", w.chain, w.fn1)
    s.link("involves", w.chain, w.se2)  # a step without an order, created first
    s.link("involves", w.chain, w.se1, step=2, role="transmits")
    s.link("involves", w.chain, w.if1, step=1, role="introduces the signal")
    w.ar = s.item("stakeholder_requirement", "Users need comfort")  # no test
    w.sys = s.item("system_requirement", "The housing closes with one hand")
    s.link("derives_from", w.sys, w.ar)  # the stakeholder requirement is only reached by derivation
    s.link("satisfies", w.fn1, w.sys)
    w.cert1 = s.req("Seal retention under load")
    s.link("satisfies", w.se1, w.cert1)  # satisfied by a step
    w.cert2 = s.req("Fire behaviour of the housing panel")  # no test
    s.link("satisfies", w.fn2, w.cert2)
    w.cert3 = s.req("Plus-edition retention", applicability="BOOST")  # no test
    s.link("satisfies", w.fn2, w.cert3)
    w.tc1 = s.test("Housing closing test", verifies=[w.sys])
    s.run(w.tc1, "passed")
    w.tc2 = s.test("Retention test", verifies=[w.cert1], physical=3)
    s.run(w.tc2, "failed")
    w.ev1 = s.evidence("Retention report, draft", w.cert1, applicability="ECO or BOOST", accepted=False)
    w.ev4 = s.evidence("Plus retention report", w.cert1, applicability="BOOST")  # not for ECO
    w.ev3 = s.evidence("Fire behaviour memo, scope not stated", w.cert2)  # accepted, no expression
    w.ev2 = s.evidence("Plus retention", w.cert3, applicability="BOOST")
    s.c.patch(f"{s.p}/items/{w.cert3}", {"title": "Plus-edition retention, revised"})  # its links go suspect
    w.eco = s.variant("Eco", "UNIT", "ECO")
    w.plus = s.variant("Plus", "UNIT", "BOOST")
    return w


def nodes(view: dict, column: str) -> list[dict]:
    return next(c for c in view["columns"] if c["id"] == column)["nodes"]


def gap_keys(view: dict, kind: str) -> list[str]:
    return [g["key"] for g in view["gaps"] if g["kind"] == kind]


def test_chain_is_assembled_from_its_links(product, admin):
    s = product
    w = chain_world(s)
    view = s.chain(w.chain)
    assert view["enabled"] is True and view["variant"] is None and view["excluded"] == 0
    assert [c["id"] for c in view["columns"]] == ["requirements", "functions", "steps", "tests", "evidence"]
    head = view["chain"]
    assert (head["key"], head["kind"], head["kind_label"], head["owner"]["username"], head["applicable"]) == \
        (w.chain, "operation", "Operation", "conrs", True)
    assert [f["key"] for f in head["functions"]] == [w.fn1]  # what the chain delivers
    # functions: the delivered one and its descendants over the structural link, in tree order
    assert [n["key"] for n in nodes(view, "functions")] == [w.fn1, w.fn2, w.fn3]
    assert [n["delivered"] for n in nodes(view, "functions")] == [True, False, False]
    fn2 = nodes(view, "functions")[1]
    assert fn2["realized_by"] == [{"key": w.se1, "title": "Housing panel"}]
    # steps in the order of the attribute, a missing one last
    steps = nodes(view, "steps")
    assert [n["key"] for n in steps] == [w.if1, w.se1, w.se2]
    assert [n["step"] for n in steps] == [1, 2, None] and steps[0]["role"] == "introduces the signal"
    assert steps[0]["type"] == "interface" and steps[1]["attributes"] == {"step": 2, "role": "transmits"}
    # requirements: satisfied by functions or steps, plus what they derive from
    reqs = {n["key"]: n for n in nodes(view, "requirements")}
    assert set(reqs) == {w.ar, w.sys, w.cert1, w.cert2, w.cert3}
    assert [reqs[k]["compliance"] for k in (w.ar, w.sys, w.cert1)] == [False, False, True]
    assert reqs[w.sys]["status"] == "passed" and reqs[w.cert1]["status"] == "failed"
    assert reqs[w.ar]["status"] == "none" and reqs[w.ar]["evidence_status"] is None
    # tests and evidence
    assert {n["key"]: n["status"] for n in nodes(view, "tests")} == {w.tc1: "passed", w.tc2: "failed"}
    assert nodes(view, "tests")[1]["physical_tests"] == 3 and nodes(view, "tests")[1]["result"] == "failed"
    ev = {n["key"]: n for n in nodes(view, "evidence")}
    assert set(ev) == {w.ev1, w.ev2, w.ev3, w.ev4}
    assert (ev[w.ev1]["status"], ev[w.ev2]["status"], ev[w.ev3]["status"], ev[w.ev4]["status"]) == \
        ("in_progress", "recheck", "not_applicable", "available")  # ev3 has no scope: it never counts
    assert ev[w.ev2]["demonstrates"] == [w.cert3] and ev[w.ev3]["unscoped"] is True
    # the real links between the returned nodes
    edge = {(e["type"], e["from"], e["to"]): e for e in view["edges"]}
    assert ("delivers", w.chain, w.fn1) in edge and ("derives_from", w.sys, w.ar) in edge
    assert ("involves", w.chain, w.se1) in edge and ("satisfies", w.se1, w.cert1) in edge
    assert ("verifies", w.tc2, w.cert1) in edge and ("demonstrates", w.ev2, w.cert3) in edge
    assert ("realizes", w.se1, w.fn2) in edge and ("contains", w.fn1, w.fn2) in edge
    assert edge[("demonstrates", w.ev2, w.cert3)]["suspect"] is True and edge[("derives_from", w.sys, w.ar)]["label"]
    # roll-up
    summary = view["summary"]
    assert summary["verification"] == "failed" and summary["evidence_status"] == "missing"  # cert2: only ev3, unscoped
    assert view["evidence_scope"] == "any" and view["errors"] == []
    assert (summary["functions"], summary["steps"], summary["requirements"], summary["tests"],
            summary["evidence"], summary["compliance_requirements"]) == (3, 3, 5, 2, 4, 3)
    # what the master's verification status says about the requirements, the view says too
    for r in nodes(view, "requirements"):
        assert r["status"] == s.c.get(f"{s.p}/items/{r['key']}/verification")["status"]


def test_every_gap_code_appears(product):
    s = product
    w = chain_world(s)
    free = s.chain(w.chain)  # no configuration: nothing filtered, all evidence counts
    assert gap_keys(free, "function_without_requirement") == [w.fn3]
    assert gap_keys(free, "function_without_element") == [w.fn1, w.fn3]  # fn2 has an element
    assert sorted(gap_keys(free, "requirement_without_test")) == sorted([w.ar, w.cert2, w.cert3])
    assert gap_keys(free, "test_not_passed") == [w.tc2]
    assert gap_keys(free, "evidence_recheck") == [w.cert3]
    assert gap_keys(free, "evidence_unscoped") == [w.ev3]
    assert gap_keys(free, "step_without_order") == [w.se2]
    suspect = [g for g in free["gaps"] if g["kind"] == "suspect_link"]
    ev2 = next(g for g in suspect if g["key"] == w.ev2)
    assert ev2["target"] == w.cert3 and ev2["link_type"] == "demonstrates" and ev2["link_label"]
    assert free["summary"]["suspect_links"] == len(suspect) >= 2  # the allocation of cert3 went suspect as well
    # the unscoped memo does not count without a configuration either: cert2 has no usable evidence
    assert gap_keys(free, "compliance_without_evidence") == [w.cert2] and gap_keys(free, "evidence_in_progress") == []
    eco = s.chain(w.chain, w.eco)
    assert gap_keys(eco, "compliance_without_evidence") == [w.cert2]  # the unscoped memo does not count here
    assert gap_keys(eco, "evidence_in_progress") == [w.cert1]
    assert gap_keys(eco, "evidence_unscoped") == [w.ev3]
    seen = {g["kind"] for v in (free, eco) for g in v["gaps"]}
    assert seen == {"function_without_requirement", "function_without_element", "requirement_without_test",
                    "test_not_passed", "compliance_without_evidence", "evidence_in_progress", "evidence_recheck",
                    "evidence_unscoped", "suspect_link", "step_without_order"}
    assert all({"kind", "key", "title"} <= set(g) for g in free["gaps"])


def test_chain_for_a_variant_leaves_out_what_does_not_apply(product):
    s = product
    w = chain_world(s)
    view = s.chain(w.chain, w.eco)
    assert view["variant"] == {"key": w.eco, "title": "Eco", "obsolete": False} and view["selection"] == ["ECO", "UNIT"]
    assert [n["key"] for n in nodes(view, "functions")] == [w.fn1, w.fn2]  # fn3 is for plus only
    assert w.cert3 not in {n["key"] for n in nodes(view, "requirements")}
    assert view["excluded"] == 2
    ev = {n["key"]: n for n in nodes(view, "evidence")}
    assert w.ev2 not in ev  # it demonstrates only the left-out requirement
    assert (ev[w.ev4]["applicable"], ev[w.ev4]["status"], ev[w.ev4]["applicability"]) == \
        (False, "not_applicable", "BOOST")
    assert (ev[w.ev1]["applicable"], ev[w.ev1]["status"]) == (True, "in_progress")
    assert (ev[w.ev3]["applicable"], ev[w.ev3]["status"], ev[w.ev3]["unscoped"]) == (False, "not_applicable", True)
    reqs = {n["key"]: n for n in nodes(view, "requirements")}
    assert reqs[w.cert1]["evidence_status"] == "in_progress" and reqs[w.cert2]["evidence_status"] == "missing"
    assert view["summary"]["evidence_status"] == "missing"
    plus = s.chain(w.chain, w.plus)
    assert [n["key"] for n in nodes(plus, "functions")] == [w.fn1, w.fn2, w.fn3] and plus["excluded"] == 0
    assert {n["key"]: n["evidence_status"] for n in nodes(plus, "requirements") if n["compliance"]} == \
        {w.cert1: "available", w.cert2: "missing", w.cert3: "recheck"}


def test_chain_whose_own_applicability_does_not_hold_is_still_returned(product):
    s = product
    w = chain_world(s)
    other = s.item("functional_chain", "Plus-only chain", applicability="BOOST")
    s.link("delivers", other, w.fn1)
    s.link("involves", other, w.se1, step=1)
    view = s.chain(other, w.eco)
    assert view["chain"]["applicable"] is False and view["chain"]["applicability"] == "BOOST"
    assert [n["key"] for n in nodes(view, "steps")] == [w.se1]
    listing = {c["key"]: c for c in s.chains(w.eco)["chains"]}
    assert listing[other]["applicable"] is False and listing[w.chain]["applicable"] is True


def test_chain_nodes_with_unreadable_expressions_stay_visible_with_a_gap(product, db):
    s = product
    s.features()
    fn = s.item("function", "Provide comfort")
    se = s.item("system_element", "Housing panel")
    chain = s.item("functional_chain", "Outdoor housing chain")
    s.link("delivers", chain, fn)
    s.link("involves", chain, se, step=1)
    cert1, cert2 = s.req("Seal retention"), s.req("Fire behaviour")
    s.link("satisfies", se, cert1)
    s.link("satisfies", fn, cert2)
    tc = s.test("Retention test", verifies=[cert1])
    s.evidence("Retention report", cert1, applicability="ECO")
    garbled = s.evidence("Fire behaviour report, scope garbled", cert2, applicability="ECO")
    eco = s.variant("Eco", "UNIT", "ECO")
    broken = [fn, se, cert1, tc, garbled]
    break_expression(db, s.key, *broken)

    view = s.chain(chain, eco)
    assert view["excluded"] == 0  # nothing is dropped because of an expression that cannot be read
    assert [n["key"] for n in nodes(view, "functions")] == [fn] and [n["key"] for n in nodes(view, "steps")] == [se]
    assert sorted(gap_keys(view, "applicability_invalid")) == sorted(broken)
    invalid = next(g for g in view["gaps"] if g["kind"] == "applicability_invalid" and g["key"] == cert1)
    assert invalid["applicability"] == "ECO and (" and invalid["type"] == "compliance_requirement"
    every = [n for c in view["columns"] for n in c["nodes"]]
    assert {n["key"] for n in every if n["applicability_error"]} == set(broken)
    assert all(n["applicability_error"] is False for n in every if n["key"] not in broken)
    reqs = {n["key"]: n for n in nodes(view, "requirements")}
    assert reqs[cert1]["compliance"] is True and reqs[cert1]["evidence_status"] == "available"  # counted, and scoped
    assert reqs[cert2]["evidence_status"] == "missing"  # its only evidence has a scope that cannot be read
    ev = {n["key"]: n for n in nodes(view, "evidence")}
    assert (ev[garbled]["applicable"], ev[garbled]["status"]) == (False, "not_applicable")
    assert [n["key"] for n in nodes(view, "tests")] == [tc]
    assert view["chain"]["applicability_error"] is False
    # without a configuration all evidence counts, and the gap is reported all the same
    free = s.chain(chain)
    assert sorted(gap_keys(free, "applicability_invalid")) == sorted(broken)
    assert {n["key"]: n["evidence_status"] for n in nodes(free, "requirements")}[cert2] == "missing"  # unsound scope
    # the gap tells the two kinds apart
    kinds = [(g["applicability_issue"], g["unknown_codes"]) for g in view["gaps"]
             if g["kind"] == "applicability_invalid"]
    assert kinds == [("unreadable", [])] * len(broken)
    assert all(n["applicability_issue"] == "unreadable" and n["unknown_codes"] == []
               for n in every if n["applicability_error"])
    # the chain itself may carry the unreadable expression: still returned, flagged, and reported
    break_expression(db, s.key, chain)
    own = s.chain(chain, eco)
    assert own["chain"]["applicability_error"] is True and chain in gap_keys(own, "applicability_invalid")
    assert next(c for c in s.chains(eco)["chains"] if c["key"] == chain)["applicability_error"] is True


def test_chain_nodes_naming_an_unknown_feature_code_stay_visible_with_a_gap(product):
    s = product
    s.features()
    fn = s.item("function", "Provide comfort", applicability="DUKT")
    se = s.item("system_element", "Housing panel", applicability="ECO and NOPE")
    chain = s.item("functional_chain", "Outdoor housing chain")
    s.link("delivers", chain, fn)
    s.link("involves", chain, se, step=1)
    cert = s.req("Seal retention", applicability="DUKT")
    s.link("satisfies", se, cert)
    ev = s.evidence("Retention report", cert, applicability="DUKT")
    tc = s.test("Retention test", verifies=[cert], applicability="NOPE")
    eco = s.variant("Eco", "UNIT", "ECO")
    view = s.chain(chain, eco)
    assert view["excluded"] == 0  # a code that does not exist hides nothing
    assert [n["key"] for n in nodes(view, "functions")] == [fn] and [n["key"] for n in nodes(view, "steps")] == [se]
    gaps = {g["key"]: g for g in view["gaps"] if g["kind"] == "applicability_invalid"}
    assert set(gaps) == {fn, se, cert, ev, tc}
    assert (gaps[fn]["applicability_issue"], gaps[fn]["unknown_codes"], gaps[fn]["applicability"]) == \
        ("unknown_code", ["DUKT"], "DUKT")
    assert gaps[se]["unknown_codes"] == ["NOPE"] and gaps[tc]["unknown_codes"] == ["NOPE"]
    every = {n["key"]: n for c in view["columns"] for n in c["nodes"]}
    assert all(n["applicability_error"] and n["applicability_issue"] == "unknown_code" for n in every.values())
    reqs = {n["key"]: n for n in nodes(view, "requirements")}
    assert reqs[cert]["evidence_status"] == "missing"  # the only evidence names an unknown code
    assert every[ev]["status"] == "not_applicable" and every[ev]["unknown_codes"] == ["DUKT"]
    free = s.chain(chain)
    assert set(gap_keys(free, "applicability_invalid")) == {fn, se, cert, ev, tc}
    assert {n["key"]: n["evidence_status"] for n in nodes(free, "requirements")}[cert] == "missing"  # unsound scope


def test_chain_list_rolls_the_chains_up(product):
    s = product
    w = chain_world(s)
    quiet = s.item("functional_chain", "Empty chain")
    out = s.chains()
    assert out["enabled"] is True and out["variant"] is None
    rows = {c["key"]: c for c in out["chains"]}
    row = rows[w.chain]
    assert (row["title"], row["state"], row["state_label"], row["kind"], row["owner"]["username"]) == \
        ("Outdoor housing chain", "in_work", "In Work", "operation", "conrs")
    assert [f["key"] for f in row["functions"]] == [w.fn1]
    assert (row["steps"], row["requirements"], row["tests"], row["evidence"]) == (3, 5, 2, 4)
    assert (row["verification"], row["evidence_status"], row["applicable"]) == ("failed", "missing", True)
    assert row["gaps"] >= 8 and row["suspect_links"] >= 2
    assert (rows[quiet]["verification"], rows[quiet]["evidence_status"], rows[quiet]["gaps"]) == \
        ("none", "not_required", 0)
    eco = {c["key"]: c for c in s.chains(w.eco)["chains"]}
    assert eco[w.chain]["evidence_status"] == "missing" and eco[w.chain]["requirements"] == 4
    assert out["variants"] == [{"key": w.eco, "title": "Eco", "errors": 0},
                               {"key": w.plus, "title": "Plus", "errors": 0}]
    assert out["evidence_scope"] == "any" and s.chains(w.eco)["evidence_scope"] == "configuration"


def test_tests_of_functions_and_of_the_chain_and_evidence_based_on_a_test_belong_to_the_chain(product):
    s = product
    s.features()
    fn = s.item("function", "Regulate")
    chain = s.item("functional_chain", "Regulate chain")
    s.link("delivers", chain, fn)
    on_function = s.test("Regulate cycles", verifies=[fn])
    on_chain = s.test("Regulate end to end", verifies=[chain])
    s.run(on_function, "passed")
    report = s.item("compliance_evidence", "Cycle report", applicability="ECO")  # rests on a test, demonstrates nothing
    s.link("based_on", report, on_function)
    view = s.chain(chain)
    assert [n["key"] for n in nodes(view, "tests")] == [on_function, on_chain]
    assert {n["key"]: n["status"] for n in nodes(view, "tests")} == {on_function: "passed", on_chain: "not_run"}
    assert nodes(view, "functions")[0]["status"] == "passed"  # the function's own verification
    ev = nodes(view, "evidence")[0]
    assert (ev["key"], ev["based_on"], ev["demonstrates"], ev["status"]) == (report, [on_function], [], "in_progress")
    edges = {(e["type"], e["from"], e["to"]) for e in view["edges"]}
    assert ("based_on", report, on_function) in edges and ("verifies", on_chain, chain) in edges
    assert gap_keys(view, "test_not_passed") == [on_chain]


def test_verification_roll_up_orders_the_statuses(product):
    s = product
    s.features()
    fn = s.item("function", "Regulate")
    chain = s.item("functional_chain", "Regulate chain")
    s.link("delivers", chain, fn)
    assert s.chain(chain)["summary"]["verification"] == "none"
    req = s.item("system_requirement", "Regulates smoothly")
    s.link("satisfies", fn, req)
    tc = s.test("Regulate cycles", verifies=[req])
    assert s.chain(chain)["summary"]["verification"] == "not_run"  # exists, never executed
    s.run(tc, "passed")
    assert s.chain(chain)["summary"]["verification"] == "passed"
    s.c.patch(f"{s.p}/items/{req}", {"title": "Regulates smoothly and quietly"})  # the verifies link goes suspect
    assert s.chain(chain)["summary"]["verification"] == "retest"
    s.run(tc, "failed")
    assert s.chain(chain)["summary"]["verification"] == "failed"


# --- the shelf --------------------------------------------------------------------------------------------------


def test_shelf_cells_report_offering_and_evidence_readiness(product):
    s = product
    feats = s.features("LUX")
    regulate = s.item("function", "Regulate", fields={"function_kind": "customer_function", "shelf_status": "verified",
                                                  "function_owner": s.c_user["id"]})
    comfort = s.item("function", "Provide comfort")
    housing = s.item("function", "Outdoor housing", parent=comfort)  # below the building block: counts for it
    lux = s.item("function", "Mood lighting")
    dimmer = s.item("function", "Dimmer")  # offered, but no compliance requirement at all
    s.item("function", "Internal helper")  # offered nowhere: not on the shelf
    s.link("offered_on", regulate, feats["BOOST"], offering="option")  # linked first: the order is the feature model's
    s.link("offered_on", regulate, feats["ECO"], offering="standard")
    s.link("offered_on", comfort, feats["BOOST"], offering="premium")
    s.link("offered_on", lux, feats["LUX"], offering="standard")  # nobody configures LUX
    s.link("offered_on", dimmer, feats["ECO"], offering="standard")
    el = s.item("system_element", "Regulate mechanism")
    s.link("realizes", el, regulate)  # the requirement is satisfied by an element that realises the function
    req_a = s.req("Regulate strength")
    s.link("satisfies", el, req_a)
    s.evidence("Regulate report", req_a, applicability="ECO or (BOOST and DUCT)")
    req_b = s.req("Outdoor seal retention")
    s.link("satisfies", housing, req_b)  # satisfied by a function below the building block; no evidence
    s.variant("Eco", "UNIT", "ECO")
    s.variant("Plus with outdoor housing", "UNIT", "BOOST", "DUCT")
    s.variant("Plus", "UNIT", "BOOST")

    out = s.c.get(f"{s.p}/functional/shelf")
    assert out["enabled"] is True
    assert [(c["code"], c["key"]) for c in out["columns"]] == [("ECO", feats["ECO"]), ("BOOST", feats["BOOST"]),
                                                              ("LUX", feats["LUX"])]
    rows = {f["key"]: f for f in out["functions"]}
    assert set(rows) == {regulate, comfort, lux, dimmer}
    r = rows[regulate]
    assert (r["kind"], r["kind_label"], r["shelf_status"], r["shelf_status_label"], r["state"]) == \
        ("customer_function", "Customer function", "verified", "Verified", "in_work")
    assert r["owner"]["username"] == "conrs" and r["parent"] is None and r["compliance_requirements"] == 1
    eco, plus, lx = r["cells"]["ECO"], r["cells"]["BOOST"], r["cells"]["LUX"]
    assert (eco["offered"], eco["offering"], eco["configurations"], eco["evidenced"], eco["status"]) == \
        (True, "standard", 1, 1, "available")
    assert (plus["offering"], plus["configurations"], plus["evidenced"], plus["status"]) == ("option", 2, 1, "partial")
    assert lx == {"offered": False, "offering": None, "configurations": 0, "evidenced": 0, "status": "none"}
    p = rows[comfort]
    assert p["cells"]["BOOST"]["offering"] == "premium" and p["cells"]["BOOST"]["status"] == "missing"
    assert p["cells"]["BOOST"]["configurations"] == 2 and p["cells"]["BOOST"]["evidenced"] == 0
    assert p["cells"]["ECO"]["offered"] is False and p["evidence_status"] == "missing"
    assert rows[lux]["cells"]["LUX"]["status"] == "none" and rows[lux]["cells"]["LUX"]["configurations"] == 0
    assert rows[dimmer]["cells"]["ECO"]["status"] == "none" and rows[dimmer]["compliance_requirements"] == 0
    assert rows[dimmer]["cells"]["ECO"]["configurations"] == 1
    assert r["evidence_status"] == "partial" and rows[lux]["evidence_status"] == "none"
    assert out["summary"] == {"functions": 4, "features": 3, "offered": 5, "available": 1, "partial": 1,
                              "missing": 1, "none": 2, "variants": 3, "invalid_configurations": 0}


def test_shelf_ignores_a_function_whose_applicability_excludes_the_configuration(product):
    s = product
    feats = s.features()
    plus_only = s.item("function", "Plus booster", applicability="BOOST")
    s.link("offered_on", plus_only, feats["ECO"], offering="option")
    s.variant("Eco", "UNIT", "ECO")
    cell = s.c.get(f"{s.p}/functional/shelf")["functions"][0]["cells"]["ECO"]
    assert cell["configurations"] == 0 and cell["status"] == "none"  # the function does not exist in that variant


# --- refusals, scoping and the bindings ----------------------------------------------------------------------------


def test_unknown_variants_and_chains_are_refused(product, admin, make_user):
    s = product
    w = chain_world(s)  # this project has the variants VAR-1, VAR-2 and the chain FC-1
    other = Product(admin, make_user, key="RT")
    other_variants = [other.variant(f"Other customer {i}", "UNIT") for i in range(3)]  # VAR-1 .. VAR-3
    other_chains = [other.item("functional_chain", f"Other chain {i}") for i in range(2)]  # FC-1, FC-2
    s.c.get(f"{s.p}/functional/evidence", params={"variant": "VAR-99"}, expect=404)
    s.c.get(f"{s.p}/functional/chains", params={"variant": "VAR-99"}, expect=404)
    s.c.get(f"{s.p}/functional/chains/{w.chain}", params={"variant": "VAR-99"}, expect=404)
    # the error says what was not found, so that a page can say "configuration not found", not "chain not found"
    for path in ("evidence", "chains", f"chains/{w.chain}"):
        refused = s.c.get(f"{s.p}/functional/{path}", params={"variant": "VAR-99"}, expect=404)
        assert refused["error"]["details"] == {"entity": "variant"}, path
    assert s.c.get(f"{s.p}/functional/chains/FC-99", expect=404)["error"]["details"] == {"entity": "chain"}
    assert s.c.get(f"{s.p}/functional/chains/FC-99", params={"variant": w.eco}, expect=404)["error"][
        "details"] == {"entity": "chain"}
    # a variant and a chain that exist only in the other project are not found here
    assert other_variants[2] not in (w.eco, w.plus) and other_chains[1] != w.chain
    s.c.get(f"{s.p}/functional/evidence", params={"variant": other_variants[2]}, expect=404)
    s.c.get(f"{s.p}/functional/chains", params={"variant": other_variants[2]}, expect=404)
    s.c.get(f"{s.p}/functional/chains/{other_chains[1]}", expect=404)
    s.c.get(f"{s.p}/functional/chains/FC-99", expect=404)
    # an item that is not a chain, and a variant key that names an item that is not a variant
    s.c.get(f"{s.p}/functional/chains/{w.cert1}", expect=404)
    s.c.get(f"{s.p}/functional/chains/{w.fn1}", expect=404)
    s.c.get(f"{s.p}/functional/evidence", params={"variant": w.cert1}, expect=404)
    de = {"Accept-Language": "de"}  # the refusals are translated like every server message
    assert s.c.get(f"{s.p}/functional/evidence", params={"variant": "VAR-99"}, headers=de, expect=404)["error"][
        "message"] == f"Variante „VAR-99“ im Projekt {s.key} nicht gefunden"
    assert s.c.get(f"{s.p}/functional/chains/FC-99", headers=de, expect=404)["error"]["message"] == \
        f"Wirkkette „FC-99“ im Projekt {s.key} nicht gefunden"
    # the same views work for the project that owns the chain
    assert other.c.get(f"{other.p}/functional/chains/{other_chains[1]}")["chain"]["title"] == "Other chain 1"
    assert other.c.get(f"{other.p}/functional/evidence", params={"variant": other_variants[2]})["enabled"] is True


def test_non_members_are_refused_like_on_other_project_endpoints(product, make_user, anon):
    s = product
    s.features()
    outsider, _ = make_user()
    for url in ("/functional/evidence", "/functional/chains", "/functional/chains/FC-1", "/functional/shelf"):
        reference = outsider.c.get(f"/api/v1{s.p}/items").status_code
        assert reference == 404  # the project is not revealed
        assert outsider.c.get(f"/api/v1{s.p}{url}").status_code == reference
        assert anon.c.get(f"/api/v1{s.p}{url}").status_code == 401
    assert outsider.c.post(f"/api/v1{s.p}/functional/evidence", json={"selection": []}).status_code == 404
    assert anon.c.post(f"/api/v1{s.p}/functional/evidence", json={"selection": []}).status_code == 401
    # every member may read, a viewer included
    for url in ("/functional/evidence", "/functional/chains", "/functional/shelf"):
        assert s.v.get(f"{s.p}{url}")["enabled"] is True


def test_selection_input_is_bounded(product):
    s = product
    s.c.post(f"{s.p}/functional/evidence", {"selection": ["A" * 101]}, expect=422)
    s.c.post(f"{s.p}/functional/evidence", {"selection": ["A"] * 501}, expect=422)
    s.c.post(f"{s.p}/functional/evidence", {"selection": "ECO"}, expect=422)


def test_generic_project_reports_all_three_views_as_disabled(project, admin):
    p = f"/projects/{project}"
    off = {"enabled": False}
    assert admin.get(f"{p}/functional/evidence") == off
    assert admin.get(f"{p}/functional/evidence", params={"variant": "VAR-1"}) == off
    assert admin.post(f"{p}/functional/evidence", {"selection": ["ECO"]}) == off
    assert admin.get(f"{p}/functional/chains") == off
    assert admin.get(f"{p}/functional/chains/SYS-1") == off
    assert admin.get(f"{p}/functional/shelf") == off


def test_views_follow_the_bindings_in_the_model(product, admin):
    s = product
    w = chain_world(s)
    assert all(s.c.get(f"{s.p}/functional/{v}")["enabled"] for v in ("evidence", "chains", "shelf"))
    cfg = admin.get(f"{s.p}/config")["config"]
    cfg["semantics"].update({"chain_type": None, "evidence_link": "no_such_link", "shelf_link": "no_such_link"})
    admin.put(f"{s.p}/config", {"config": cfg})
    assert admin.get(f"{s.p}/functional/chains") == {"enabled": False}
    assert admin.get(f"{s.p}/functional/chains/{w.chain}") == {"enabled": False}
    assert admin.get(f"{s.p}/functional/evidence") == {"enabled": False}
    assert admin.get(f"{s.p}/functional/shelf") == {"enabled": False}
    cfg["semantics"].update({"chain_type": "functional_chain", "evidence_link": "demonstrates"})
    cfg["semantics"]["evidence_types"] = ["no_such_type"]  # no evidence type in the model
    admin.put(f"{s.p}/config", {"config": cfg})
    assert admin.get(f"{s.p}/functional/evidence") == {"enabled": False}
    assert admin.get(f"{s.p}/functional/chains")["enabled"] is True


def test_semantics_defaults_are_the_contract_with_the_template():
    sem = Semantics()
    assert (sem.function_types, sem.realizes_link, sem.chain_type, sem.chain_function_link, sem.chain_step_link,
            sem.chain_step_attribute) == (["function"], "realizes", "functional_chain", "delivers", "involves", "step")
    assert (sem.compliance_types, sem.evidence_types, sem.evidence_link, sem.evidence_basis_link, sem.shelf_link,
            sem.shelf_offering_attribute, sem.physical_tests_field) == \
        (["compliance_requirement"], ["compliance_evidence"], "demonstrates", "based_on", "offered_on",
         "offering", "physical_tests")
    assert (sem.chain_kind_field, sem.chain_owner_field, sem.function_kind_field, sem.function_owner_field,
            sem.shelf_status_field) == ("chain_kind", "chain_owner", "function_kind", "function_owner",
                                        "shelf_status")
    assert Semantics(chain_type=None).chain_type is None  # a model may switch the chains off


def test_the_template_binds_the_three_views_explicitly():
    """The function-oriented template names its own types in ``semantics`` instead of relying on the defaults."""
    from almlight.modules.projects.metamodel import available_templates

    model = available_templates()["function_oriented"]
    sem = model.semantics
    assert sem.compliance_types == ["compliance_requirement"] and sem.evidence_types == ["compliance_evidence"]
    assert (sem.chain_type, sem.chain_step_link, sem.evidence_link, sem.shelf_link) == \
        ("functional_chain", "involves", "demonstrates", "offered_on")
    for key in sem.compliance_types + sem.evidence_types + sem.function_types + [sem.chain_type]:
        assert model.item_type(key) is not None, key
    for key in (sem.realizes_link, sem.chain_function_link, sem.chain_step_link, sem.evidence_link,
                sem.evidence_basis_link, sem.shelf_link):
        assert model.link_type(key) is not None, key


def test_items_of_another_project_never_appear(product, admin, make_user):
    s = product
    w = chain_world(s)
    other = Product(admin, make_user, key="RT")
    other.features()
    # a requirement of this project that the other project verifies (failed), demonstrates (accepted, scoped to the
    # selection) and allocates to one of its functions -- all by links across the project boundary
    mine = s.req("Own requirement with a foreign test and report")
    s.evidence("Own report", mine, applicability="ECO", accepted=False)
    foreign_test = other.test("OTHER PROJECT lab test", physical=50)
    foreign_ev = other.item("compliance_evidence", "OTHER PROJECT report", applicability="ECO")
    foreign_fn = other.item("function", "OTHER PROJECT function")
    foreign_el = other.item("system_element", "OTHER PROJECT element")
    foreign_feature = other.item("feature", "OTHER PROJECT feature", fields={"code": "OTHERF"})
    for type_, src in (("verifies", foreign_test), ("demonstrates", foreign_ev), ("satisfies", foreign_fn)):
        admin.post(f"{other.p}/links", {"type": type_, "source": src, "target": f"{s.key}:{mine}"}, expect=201)
    other.accept(foreign_ev)
    other.run(foreign_test, "failed")
    # a chain of this project that involves and delivers things of the other project, and a function of this
    # project that is offered on a feature of the other project's feature model
    admin.post(f"{s.p}/links", {"type": "involves", "source": w.chain, "target": f"{other.key}:{foreign_el}",
                                "attributes": {"step": 9}}, expect=201)
    admin.post(f"{s.p}/links", {"type": "delivers", "source": w.chain, "target": f"{other.key}:{foreign_fn}"},
               expect=201)
    admin.post(f"{s.p}/links", {"type": "offered_on", "source": w.fn1, "target": f"{other.key}:{foreign_feature}",
                                "attributes": {"offering": "standard"}}, expect=201)
    s.link("satisfies", w.fn1, mine)  # make the requirement part of the chain

    view = s.evidence_for("UNIT", "ECO")
    row = rows_by_key(view)[mine]
    assert row["status"] == "in_progress"  # the foreign accepted report does not make it available
    assert [e["title"] for e in row["evidence"]] == ["Own report"] and row["tests"] == []
    assert row["functions"] == [{"key": w.fn1, "title": "Provide comfort"}]  # the own function, not the foreign one
    # only the own test case (3 physical tests) is counted; the foreign one (50) is not
    assert view["summary"]["physical_tests_open"] == 3 and view["summary"]["physical_tests_reused"] == 0
    assert "OTHER PROJECT" not in str(view)
    chain = s.chain(w.chain)
    assert "OTHER PROJECT" not in str(chain) and "OTHER PROJECT" not in str(s.chains())
    reqs = {n["key"]: n for n in nodes(chain, "requirements")}
    assert reqs[mine]["status"] == "none" and reqs[mine]["evidence_status"] == "in_progress"
    assert [n["key"] for n in nodes(chain, "steps")] == [w.if1, w.se1, w.se2]
    assert [n["key"] for n in nodes(chain, "functions")] == [w.fn1, w.fn2, w.fn3]
    assert len(nodes(chain, "tests")) == 2
    assert [f["key"] for f in s.chains()["chains"][0]["functions"]] == [w.fn1]
    shelf = s.c.get(f"{s.p}/functional/shelf")
    assert shelf["columns"] == [] and shelf["functions"] == [] and "OTHER PROJECT" not in str(shelf)


# --- no configuration chosen: evidence still needs a sound scope -------------------------------------------------


def test_without_a_configuration_evidence_without_a_sound_scope_does_not_count(product):
    s = product
    s.features()
    fn = s.item("function", "Protect user")
    req = s.req("Surge immunity")
    s.link("satisfies", fn, req)
    chain = s.item("functional_chain", "Load path")
    s.link("delivers", chain, fn)
    unscoped = s.evidence("Accepted, scope not stated", req)
    typo = s.evidence("Accepted, scope misspelt", req, applicability="DUKT")
    eco = s.variant("Eco", "UNIT", "ECO")

    def status(view):
        node = next(n for c in view["columns"] for n in c["nodes"] if n["key"] == req)
        return node["evidence_status"], {n["key"]: (n["status"], n["applicable"]) for c in view["columns"]
                                         if c["id"] == "evidence" for n in c["nodes"]}

    listing = s.chains()
    assert listing["evidence_scope"] == "any" and listing["chains"][0]["evidence_status"] == "missing"
    free = s.chain(chain)
    assert free["evidence_scope"] == "any"
    assert status(free) == ("missing", {unscoped: ("not_applicable", False), typo: ("not_applicable", False)})
    assert gap_keys(free, "compliance_without_evidence") == [req]  # and the gaps agree with the status
    assert gap_keys(free, "evidence_unscoped") == [unscoped]
    assert free["summary"]["evidence_status"] == "missing" and free["summary"]["evidence_available"] == 0
    # accepted evidence with a sound scope makes the status "available" -- for at least one scope
    scoped = s.evidence("Accepted for the economy configuration", req, applicability="ECO")
    free = s.chain(chain)
    assert status(free)[0] == "available" and status(free)[1][scoped] == ("available", True)
    assert s.chains()["chains"][0]["evidence_status"] == "available"
    # with a configuration the scope has to hold as well
    assert s.chain(chain, eco)["evidence_scope"] == "configuration" and status(s.chain(chain, eco))[0] == "available"
    plus = s.variant("Plus", "UNIT", "BOOST")
    assert status(s.chain(chain, plus))[0] == "missing" and s.chains(plus)["evidence_scope"] == "configuration"


# --- who may confirm a suspect link ------------------------------------------------------------------------------


def test_a_contributor_cannot_confirm_a_suspect_evidence_link(product):
    s = product
    s.features()
    req = s.req("Surge immunity")
    ev = s.evidence("Report", req, applicability="ECO")
    plain = s.item("system_requirement", "A plain requirement")
    tc = s.test("Plain test", verifies=[plain])
    s.c.patch(f"{s.p}/items/{req}", {"title": "Surge immunity, revised"})  # the evidence link goes suspect
    s.c.patch(f"{s.p}/items/{plain}", {"title": "A plain requirement, revised"})  # and so does the verifies link
    assert rows_by_key(s.evidence_for("UNIT", "ECO"))[req]["status"] == "recheck"
    lid = s.link_id(ev, "demonstrates")
    refusal = s.c.post(f"{s.p}/links/{lid}/confirm", {}, expect=403)  # a contributor is not enough for evidence
    assert "'reviewer'" in refusal["error"]["message"] and refusal["error"]["details"]["needs"] == "reviewer"
    assert rows_by_key(s.evidence_for("UNIT", "ECO"))[req]["status"] == "recheck"  # nothing changed
    de = s.c.post(f"{s.p}/links/{lid}/confirm", {}, headers={"Accept-Language": "de"}, expect=403)
    assert de["error"]["message"] == f"Das Bestätigen einer Verknüpfung „demonstrates“ erfordert die Rolle " \
        f"„reviewer“ im Projekt {s.key}"
    s.v.post(f"{s.p}/links/{lid}/confirm", {}, expect=403)  # a viewer neither
    s.r.post(f"{s.p}/links/{lid}/confirm", {"comment": "report still valid for the revised text"})
    assert rows_by_key(s.evidence_for("UNIT", "ECO"))[req]["status"] == "available"
    # a link type without the key behaves as before: the contributor confirms
    s.c.post(f"{s.p}/links/{s.link_id(tc, 'verifies')}/confirm", {})
    assert [lk["suspect"] for lk in s.c.get(f"{s.p}/items/{tc}/links") if lk["type"] == "verifies"] == [False]


def test_the_confirming_role_is_a_setting_of_every_link_type(project, team, admin):
    c, r = team["contributor"], team["reviewer"]
    p = f"/projects/{project}"
    req = new_item(c, project, "system_requirement", "Measure 0-10 bar")["key"]
    tc = new_item(c, project, "test_case", "Range test")["key"]
    c.post(f"{p}/links", {"type": "verifies", "source": tc, "target": req}, expect=201)
    cfg = admin.get(f"{p}/config")["config"]
    assert next(lt for lt in cfg["link_types"] if lt["key"] == "verifies")["confirm_min_role"] == "contributor"
    next(lt for lt in cfg["link_types"] if lt["key"] == "verifies")["confirm_min_role"] = "manager"
    admin.put(f"{p}/config", {"config": cfg})
    c.patch(f"{p}/items/{req}", {"title": "Measure 0-16 bar"})
    lid = c.get(f"{p}/items/{tc}/links")[0]["id"]
    c.post(f"{p}/links/{lid}/confirm", {}, expect=403)
    r.post(f"{p}/links/{lid}/confirm", {}, expect=403)  # a reviewer is below a manager
    assert c.get(f"{p}/items/{tc}/links")[0]["suspect"] is True
    team["manager"].post(f"{p}/links/{lid}/confirm", {})
    assert c.get(f"{p}/items/{tc}/links")[0]["suspect"] is False
    cfg["link_types"][[lt["key"] for lt in cfg["link_types"]].index("verifies")]["confirm_min_role"] = "superuser"
    admin.put(f"{p}/config", {"config": cfg}, expect=422)  # only the project roles are valid


def test_the_evidence_links_of_the_template_ask_for_a_reviewer():
    from almlight.modules.projects.metamodel import available_templates

    model = available_templates()["function_oriented"]
    assert model.link_type("demonstrates").confirm_min_role == "reviewer"
    assert model.link_type("based_on").confirm_min_role == "reviewer"
    assert model.link_type("verifies").confirm_min_role == "contributor"  # unchanged
    assert available_templates()["systems_engineering"].link_type("verifies").confirm_min_role == "contributor"


def _set_confirm_role(admin, s, link_type: str, role: str, expect: int | tuple[int, ...] = 200):
    cfg = admin.get(f"{s.p}/config")["config"]
    next(lt for lt in cfg["link_types"] if lt["key"] == link_type)["confirm_min_role"] = role
    return admin.put(f"{s.p}/config", {"config": cfg}, expect=expect)


def test_a_contributor_cannot_clear_a_suspect_link_by_deleting_or_changing_it(product, admin):
    """Deleting the link and creating it again would clear the flag without the role confirming needs."""
    s = product
    s.features()
    req = s.item("system_requirement", "A plain requirement")
    tc = s.test("Plain test", verifies=[req])
    _set_confirm_role(admin, s, "verifies", "reviewer")
    s.c.patch(f"{s.p}/items/{req}", {"title": "A plain requirement, revised"})  # the verifies link goes suspect
    lid = s.link_id(tc, "verifies")
    assert s.c.get(f"{s.p}/items/{tc}/links")[0]["suspect"] is True
    refusal = s.c.delete(f"{s.p}/links/{lid}", expect=403)
    assert refusal["error"]["details"] == {"link_type": "verifies", "needs": "reviewer"}
    s.c.patch(f"{s.p}/links/{lid}", {"position": 5.0}, expect=403)
    s.c.post(f"{s.p}/links/{lid}/confirm", {}, expect=403)
    after = s.c.get(f"{s.p}/items/{tc}/links")  # nothing changed: one link, still suspect, same id
    assert [(lk["id"], lk["suspect"]) for lk in after] == [(lid, True)]
    # a reviewer may remove it, and a link that is not suspect is no business of the rule
    s.r.delete(f"{s.p}/links/{lid}")
    s.link("verifies", tc, req)
    s.c.delete(f"{s.p}/links/{s.link_id(tc, 'verifies')}")
    assert s.c.get(f"{s.p}/items/{tc}/links") == []


def test_a_viewer_cannot_be_named_as_the_role_that_confirms(product, admin):
    s = product
    resp = _set_confirm_role(admin, s, "verifies", "viewer", expect=422)
    errors = resp["error"]["details"]["errors"]
    assert any("confirm_min_role" in str(e["loc"]) or "confirm_min_role" in e["msg"] for e in errors), errors
    assert any("contributor" in e["msg"] for e in errors)
    cfg = admin.get(f"{s.p}/config")["config"]
    assert next(lt for lt in cfg["link_types"] if lt["key"] == "verifies")["confirm_min_role"] == "contributor"
    from pydantic import ValidationError

    from almlight.modules.projects.metamodel import LinkTypeDef

    with pytest.raises(ValidationError):
        LinkTypeDef(key="x", label="x", reverse_label="x", confirm_min_role="viewer")
    assert LinkTypeDef(key="x", label="x", reverse_label="x", confirm_min_role="manager").confirm_min_role == "manager"


# --- evidence that rests on a basis that changed --------------------------------------------------------------------


def test_evidence_resting_on_a_changed_basis_needs_a_recheck(product):
    s = product
    s.features()
    req = s.req("Surge immunity")
    tc = s.test("Lab test", verifies=[req], physical=2)
    ev = s.evidence_on("Lab report", req, tc, applicability="ECO")
    entry = rows_by_key(s.evidence_for("UNIT", "ECO"))[req]["evidence"][0]
    assert rows_by_key(s.evidence_for("UNIT", "ECO"))[req]["status"] == "available"
    assert entry["basis_suspect"] is False and entry["suspect"] is False

    s.c.patch(f"{s.p}/items/{tc}", {"title": "Lab test, revised procedure"})  # the basis changed after the report
    out = s.evidence_for("UNIT", "ECO")
    row = rows_by_key(out)[req]
    assert row["status"] == "recheck"  # the demonstrates link is clean, the basis is not
    assert (row["evidence"][0]["basis_suspect"], row["evidence"][0]["suspect"]) == (True, False)
    assert out["summary"]["recheck"] == 1 and out["summary"]["available"] == 0
    assert out["summary"]["physical_tests_open"] == 2  # so the test is not reused either
    # the chain view says the same, with a configuration and without
    fn = s.item("function", "Protect user")
    s.link("satisfies", fn, req)
    chain = s.item("functional_chain", "Load path")
    s.link("delivers", chain, fn)
    for view in (s.chain(chain), s.chain(chain, s.variant("Eco", "UNIT", "ECO"))):
        node = next(n for c in view["columns"] if c["id"] == "evidence" for n in c["nodes"])
        assert (node["key"], node["status"], node["basis_suspect"], node["suspect"]) == (ev, "recheck", True, False)
        assert view["summary"]["evidence_status"] == "recheck" and gap_keys(view, "evidence_recheck") == [req]
        assert any(g["kind"] == "suspect_link" and g["link_type"] == "based_on" for g in view["gaps"])
    # clean evidence next to it covers the requirement
    s.evidence("Second report", req, applicability="ECO")
    assert rows_by_key(s.evidence_for("UNIT", "ECO"))[req]["status"] == "available"
    # a contributor cannot clear the basis; a reviewer can, after looking at it
    based = s.link_id(ev, "based_on")
    s.c.post(f"{s.p}/links/{based}/confirm", {}, expect=403)
    s.r.post(f"{s.p}/links/{based}/confirm", {})
    entry = next(e for e in rows_by_key(s.evidence_for("UNIT", "ECO"))[req]["evidence"] if e["key"] == ev)
    assert entry["basis_suspect"] is False


def test_a_suspect_basis_alone_keeps_the_requirement_at_recheck(product):
    s = product
    s.features()
    req = s.req("Surge immunity")
    tc = s.test("Lab test", verifies=[req])
    s.evidence_on("Lab report", req, tc, applicability="ECO")
    s.c.patch(f"{s.p}/items/{tc}", {"title": "Lab test, revised"})
    assert rows_by_key(s.evidence_for("UNIT", "ECO"))[req]["status"] == "recheck"
    assert rows_by_key(s.evidence_for("UNIT", "ECO"))[req]["evidence"][0]["suspect"] is False  # only the basis


# --- configurations that violate the feature model ---------------------------------------------------------------


def test_invalid_and_obsolete_configurations_are_marked(product, db):
    s = product
    feats = s.features()
    fn = s.item("function", "Regulate")
    s.link("offered_on", fn, feats["ECO"], offering="standard")
    chain = s.item("functional_chain", "Regulate chain")
    s.link("delivers", chain, fn)
    good = s.variant("Valid", "UNIT", "ECO")
    bad = s.variant("Violates the model", "ECO", "NOPE")  # no UNIT: parent and mandatory feature missing; NOPE unknown
    old = s.variant("Withdrawn", "UNIT", "BOOST")
    force_state(db, s.key, old, "obsolete")

    chains = s.chains(bad)
    assert chains["errors"] and any("Unknown feature 'NOPE'" in e for e in chains["errors"])
    assert any("Mandatory feature 'UNIT'" in e for e in chains["errors"])
    assert s.chain(chain, bad)["errors"] == chains["errors"]  # computed all the same, but not without a warning
    assert s.chains(good)["errors"] == [] and s.chains()["errors"] == [] and s.chain(chain)["errors"] == []
    for listing in (s.chains()["variants"], s.chain(chain)["variants"]):
        assert [(v["key"], v["errors"] > 0) for v in listing] == [(good, False), (bad, True)]  # obsolete not offered
    evidence = s.evidence_of()
    assert [(v["key"], v["errors"] > 0) for v in evidence["variants"]] == [(good, False), (bad, True)]
    assert s.evidence_of(bad)["errors"] and s.evidence_of(good)["errors"] == []

    # the shelf counts the configurations it judged that violate the model
    assert s.c.get(f"{s.p}/functional/shelf")["summary"]["invalid_configurations"] == 1

    # an obsolete variant can still be asked for, and says so
    assert s.evidence_of(old)["variant"] == {"key": old, "title": "Withdrawn", "obsolete": True}
    assert s.chains(old)["variant"]["obsolete"] is True and s.chain(chain, old)["variant"]["obsolete"] is True
    assert s.evidence_of(good)["variant"]["obsolete"] is False and s.evidence_for("UNIT")["variant"] is None
