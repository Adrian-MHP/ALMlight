from sqlalchemy import select


def test_demo_seed_is_consistent_and_idempotent(db, admin):
    from almlight.modules.projects.models import Project
    from almlight.seed.demo import seed_demo

    seed_demo(db)
    seed_demo(db)  # second run is a no-op
    assert db.execute(select(Project.key)).scalars().all() == ["DEMO"]
    stats = admin.get("/projects/DEMO/stats")
    assert stats["total_items"] > 50 and stats["open_changes"] == 2  # the open CR + the defect from the failed test
    model = admin.get("/projects/DEMO/variants/feature-model")
    assert all(v["errors"] == [] for v in model["variants"]) and model["unknown_codes"] == []
    cov = admin.get("/projects/DEMO/coverage?type=system_requirement")
    assert cov["total"] == 8 and cov["allocated_pct"] == 88  # the NAMUR requirement is not allocated yet
    assert admin.get("/admin/audit/verify")["ok"] is True
    assert len(admin.get("/projects/DEMO/baselines")) == 5  # concept, document review, collection, schedule, tests
    hart = admin.get("/projects/DEMO/variants/VAR-2/resolve")
    titles = {i["title"] for i in hart["included"]}
    assert "Provide HART communication" in titles and "Provide an IO-Link interface" not in titles


def test_demo_has_architecture_diagrams(db, admin):
    """The demo shows what the feature is for: three views of the same model, with real links drawn."""
    from almlight.seed.demo import seed_demo

    seed_demo(db)
    diagrams = admin.get("/projects/DEMO/diagrams")
    assert [d["title"] for d in diagrams] == ["Pressure transmitter — decomposition",
                                              "Signal chain — internal structure",
                                              "Requirements allocation — measuring chain"]
    decomposition = admin.get(f"/projects/DEMO/diagrams/{diagrams[0]['key']}")
    assert len(decomposition["nodes"]) == 10 and decomposition["viewpoint"] == "decomposition"
    assert {e["type"] for e in decomposition["edges"]} == {"contains"}
    # the layering put the product above its subsystems, and those above their modules
    place = {n["item"]: n["y"] for n in decomposition["nodes"]}
    product = next(n for n in decomposition["nodes"] if n["title"] == "Smart pressure transmitter")
    assert place[product["item"]] < min(y for k, y in place.items() if k != product["item"])

    allocation = admin.get(f"/projects/DEMO/diagrams/{diagrams[2]['key']}")
    # the allocation is drawn, and so is the containment the shown elements happen to have
    assert {"satisfies", "derives_from"} <= {e["type"] for e in allocation["edges"]} <= {"satisfies",
                                                                                          "derives_from", "contains"}
    assert allocation["stale"] == {"missing_items": [], "removed_links": []}
    assert admin.get(f"/projects/DEMO/diagrams/{diagrams[1]['key']}.svg").text.startswith("<svg")


def test_demo_kpis_and_reports(db, admin):
    from almlight.seed.demo import seed_demo

    seed_demo(db)
    reports = admin.get("/projects/DEMO/reports")
    assert {r["title"] for r in reports} == {"Project KPI overview", "Requirements status"}
    kpi = next(r for r in reports if r["title"] == "Project KPI overview")
    data = admin.get(f"/projects/DEMO/reports/{kpi['id']}/data")
    assert all(d["ok"] for d in data.values()), data
    reuse = admin.get("/projects/DEMO/kpis/reuse")
    cell = next(r for r in reuse["rows"] if r["title"] == "Measuring cell")
    assert cell["products"] == 2
    lead = admin.get("/projects/DEMO/kpis/change-lead-time")
    assert lead["types"]["change_order"]["lead_days"]["avg"] == 17.0
    assert lead["end_to_end"]["avg"] == 31.0


def test_demo_backbone_content(db, admin, app):
    from conftest import login

    from almlight.seed.demo import seed_demo

    seed_demo(db)
    risks = admin.get("/projects/DEMO/risks")
    assert risks["summary"]["total"] == 4 and risks["summary"]["high_unmitigated"] == 1
    plans = admin.get("/projects/DEMO/plans")
    assert [r["title"] for r in plans["releases"]][:1] == ["Release 1.0 — pilot customers"]
    product = admin.get("/projects/DEMO/items?q=Smart%20pressure%20transmitter")["items"][0]["key"]
    rows = admin.get(f"/projects/DEMO/items/{product}/bom")["rows"]
    assert {r["title"] for r in rows if r["find_number"] == "50"} == {"Cable gland M16", "Cable gland M20 (EMC)"}
    oring = next(r for r in rows if r["title"] == "O-ring 12x2 FKM")
    assert oring["total_quantity"] == 2
    run = admin.get("/projects/DEMO/items?type=test_run")["items"][0]["key"]
    records = admin.get(f"/projects/DEMO/test-runs/{run}/records")
    temp = next(r for r in records if r["title"] == "Temperature cycle test")
    assert temp["step_results"][2]["result"] == "failed" and temp["defect"]
    housing = admin.get("/projects/DEMO/items?q=Housing&type=system_element")["items"][0]["key"]
    files = {a["filename"]: a for a in admin.get(f"/projects/DEMO/items/{housing}")["attachments"]}
    assert files["housing.step"]["revision"] == 2 and files["housing.step"]["checked_out_by"]["username"] == "alex"
    assert admin.get(f"/projects/DEMO/items/{housing}/attachments/{files['housing-drawing.png']['id']}").content[:4] \
        == b"\x89PNG"
    tl = admin.get("/projects/DEMO/timeline")
    rows = {r["title"]: r for r in tl["rows"]}
    assert rows["Design freeze"]["kind"] == "milestone" and rows["EMC pre-compliance test"]["depends_on"]
    # the slipped qualification: DR2 (finish-to-start) and the report (start-to-start + 3 days) conflict
    assert {c["item"]: c["type"] for c in tl["conflicts"]} == {rows["Design review DR2"]["key"]: "fs",
                                                               rows["Qualification report"]["key"]: "ss"}
    assert rows["Qualification report"]["dependencies"][0]["lag"] == 3
    sched = next(b for b in admin.get("/projects/DEMO/baselines") if b["name"] == "Schedule baseline")
    tlb = {r["title"]: r for r in admin.get(f"/projects/DEMO/timeline?baseline={sched['id']}")["rows"]}
    assert tlb["Temperature qualification"]["baseline"]["due_date"] != tlb["Temperature qualification"]["due_date"]
    top = next(r for r in admin.get("/projects/DEMO/plans")["releases"] if r["title"].startswith("Release 1.0"))
    assert len(top["children"]) == 4 and top["capacity"] == 50 and top["estimate"] > 0
    boards = admin.get("/projects/DEMO/boards")
    assert {b["name"] for b in boards} == {"Requirements by status", "Sprint board"}
    assert all({"conditions", "hidden_columns", "column_order", "wip"} <= set(b["config"]) for b in boards)
    rita = login(app, "rita", "demo1234")
    notes = rita.get("/notifications")["items"]
    assert any(n["kind"] == "mention" for n in notes)
    mention = next(n for n in notes if n["kind"] == "mention")
    assert mention["item_key"].startswith("SYS-")  # the commented requirement, not the document
    assert rita.get("/projects/DEMO/queries")[0]["name"] == "Unverified system requirements"


def test_demo_shows_test_runs_from_a_specification_with_a_pinned_outdated_record(db, admin):
    """The test-run features are visible out of the box: a test specification, its baseline, a run template with a
    selection rule, and a run created from the baseline (pinned) in which one test case has changed since."""
    from almlight.seed.demo import seed_demo

    seed_demo(db)
    spec = next(i for i in admin.get("/projects/DEMO/items?type=specification")["items"]
                if i["title"].startswith("Test Specification"))
    assert admin.get(f"/projects/DEMO/items/{spec['key']}")["fields"]["doc_kind"] == "test_specification"
    contained = [lk["other"]["key"] for lk in admin.get(f"/projects/DEMO/items/{spec['key']}/links")
                 if lk["type"] == "contains"]
    assert len(contained) == 5 and all(k.startswith("TC-") for k in contained)  # existing demo test cases
    baseline = next(b for b in admin.get("/projects/DEMO/baselines") if b["name"] == "Test specification v1")
    template = admin.get("/projects/DEMO/items?type=test_run_template")["items"]
    assert [t["title"] for t in template] == ["Regression run — transmitter test specification"]
    assert admin.get(f"/projects/DEMO/items/{template[0]['key']}")["fields"]["selection_document"] == spec["key"]
    preview = admin.post(f"/projects/DEMO/test-run-templates/{template[0]['key']}/preview", {})
    assert preview["source"] == "document" and len(preview["candidates"]) == 5  # the rule selects the five cases
    runs = sorted(admin.get("/projects/DEMO/items?type=test_run")["items"], key=lambda r: r["key"])
    assert [r["title"] for r in runs] == ["Lab verification run 1", "Regression run 1 (pinned to test specification v1)"]
    records = admin.get(f"/projects/DEMO/test-runs/{runs[1]['key']}/records")
    assert len(records) == 5 and all(r["pinned"] and r["baseline"]["id"] == baseline["id"] for r in records)
    assert [r["test_case"] for r in records if r["outdated"]] == ["TC-4"]  # revised after the baseline
    assert sorted(r["result"] for r in records) == ["not_run", "not_run", "not_run", "passed", "passed"]
