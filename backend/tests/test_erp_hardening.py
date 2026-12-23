"""ERP handover under load and under races: the baseline structure is walked once per item (not once per path), a
structure that is too large is refused, a material number belongs to one item - whatever its case and whatever two
simultaneous imports do - the numbers file is identified in the audit trail, and the workbook is repeatable."""

from __future__ import annotations

import io
import json
import threading
import time
import types
import uuid
import zipfile
from datetime import datetime

import pytest
from sqlalchemy import select

from almlight.core.errors import ValidationFailed
from almlight.modules.audit.models import AuditEntry
from almlight.modules.baselines.models import Baseline, BaselineLink
from almlight.modules.connectors import erp
from almlight.modules.integrations.models import ExternalRef
from almlight.modules.items.models import Item
from almlight.modules.projects.models import Project
from tests.test_erp_handover import export, line, machine, part, refs, table, unzip, upload

# --- the baseline walk -------------------------------------------------------------------------------------------


def lattice(c, project, diamonds):
    """root - (a1, b1) - j1 - (a2, b2) - j2 ... : 2 ** diamonds paths, 3 * diamonds + 1 items, 4 * diamonds links."""
    top = part(c, project, "Top", level="product")
    tip = top
    for n in range(diamonds):
        a, b, j = (part(c, project, f"{name}{n}") for name in ("Left ", "Right ", "Join "))
        for child in (a, b):
            line(c, project, tip, child, 1)
            line(c, project, child, j, 1)
        tip = j
    return top


def baseline_of_all(team, project, name="All"):
    return team["reviewer"].post(f"/projects/{project}/baselines", {"name": name, "revision_rule": "latest"})


def loaded(db, project, root_key, baseline_id):
    db.rollback()
    proj = db.execute(select(Project).where(Project.key == project)).scalar_one()
    root = db.execute(select(Item).where(Item.project_id == proj.id, Item.key == root_key)).scalar_one()
    return proj, root, db.get(Baseline, uuid.UUID(baseline_id)), proj.model.bom_view(None)


def old_walk(db, baseline, root, effective=None):
    """The recursive walk as it was (one visit per path): the reference for what the iterative walk must give."""
    from almlight.modules.baselines import service as baselines

    keys = {it.id: it.key for _, _, it in baselines.baseline_entries(db, baseline)}
    links = db.execute(select(BaselineLink).where(BaselineLink.baseline_id == baseline.id)).scalars().all()
    children: dict = {}
    for bl in links:
        if bl.type_key == "contains" and bl.target_id in keys:
            children.setdefault(bl.source_id, []).append(bl)
    big = float("inf")
    for group in children.values():
        group.sort(key=lambda b: (b.position if b.position is not None else big, keys[b.target_id]))
    parts = {keys[root.id]: None}
    by_parent: dict = {}
    seen: set = set()

    def walk(source, trail):
        for bl in children.get(source, []):
            if bl.target_id in trail:
                continue
            parts.setdefault(keys[bl.target_id], None)
            if bl.link_id not in seen:
                seen.add(bl.link_id)
                by_parent.setdefault(keys[source], []).append(str(bl.link_id))
            walk(bl.target_id, trail | {bl.target_id})

    walk(root.id, frozenset({root.id}))
    return list(parts), [lid for ids in by_parent.values() for lid in ids]


def test_the_walk_gives_exactly_what_the_walk_per_path_gave(team, project, db):
    c = team["contributor"]
    top = lattice(c, project, 4)    # 16 paths
    bl = baseline_of_all(team, project)
    proj, root, baseline, view = loaded(db, project, top, bl["id"])
    snap = erp.baseline_snapshot(db, proj, baseline, root, view, None)
    parts_ref, lines_ref = old_walk(db, baseline, root)
    assert list(snap.parts) == parts_ref and [ln.link_id for ln in snap.lines] == lines_ref
    assert len(snap.parts) == 13 and len(snap.lines) == 16


def test_a_lattice_of_shared_subassemblies_is_walked_in_no_time(team, project, db):
    c = team["contributor"]
    top = lattice(c, project, 26)   # 2 ** 26 = 67 million paths, 79 items
    bl = baseline_of_all(team, project)
    proj, root, baseline, view = loaded(db, project, top, bl["id"])
    started = time.monotonic()
    snap = erp.baseline_snapshot(db, proj, baseline, root, view, None)
    assert time.monotonic() - started < 5
    assert len(snap.parts) == 79 and len(snap.lines) == 104
    assert len({ln.link_id for ln in snap.lines}) == 104     # every line once


def test_a_baseline_structure_over_the_cap_is_refused(team, project, db, monkeypatch):
    c = team["contributor"]
    top = lattice(c, project, 5)    # 20 lines
    bl = baseline_of_all(team, project)
    proj, root, baseline, view = loaded(db, project, top, bl["id"])
    monkeypatch.setattr(erp, "MAX_ROWS", 21)
    assert len(erp.baseline_snapshot(db, proj, baseline, root, view, None).lines) == 20
    monkeypatch.setattr(erp, "MAX_ROWS", 20)
    with pytest.raises(ValidationFailed) as err:
        erp.baseline_snapshot(db, proj, baseline, root, view, None)
    assert err.value.status_code == 422 and err.value.details["reason"] == "structure_too_large"


def test_a_delta_against_a_baseline_over_the_cap_answers_422_not_500(team, project, monkeypatch):
    c = team["contributor"]
    top = lattice(c, project, 3)
    bl = baseline_of_all(team, project)
    monkeypatch.setattr(erp, "MAX_ROWS", 5)
    res = export(c, project, top, since_baseline=bl["id"], expect=422)
    assert res["error"]["details"]["reason"] == "structure_too_large"


def fake_baseline(monkeypatch, count, edges):
    """A baseline of ``count`` items N-0 ... and the given (source, target) links, without a database."""
    ids = [uuid.uuid4() for _ in range(count)]
    parts = {i: erp.Part(id=i, key=f"N-{n}", project="P", type="system_element", type_label="E", title="t",
                         revision="A", version="A.1", version_id=None, state="", state_key=None, released=False,
                         fields={}) for n, i in enumerate(ids)}
    entries = [(types.SimpleNamespace(state=None), None, types.SimpleNamespace(id=i)) for i in ids]
    link_rows = [types.SimpleNamespace(type_key="contains", source_id=ids[s], target_id=ids[t], link_id=uuid.uuid4(),
                                       position=None, attributes={"quantity": 1}) for s, t in edges]

    class FakeDB:
        def execute(self, _stmt):
            return types.SimpleNamespace(scalars=lambda: types.SimpleNamespace(all=lambda: link_rows))

    monkeypatch.setattr(erp.baselines, "baseline_entries", lambda db, baseline: entries)
    monkeypatch.setattr(erp, "_part_from_version", lambda project, it, v, state: parts[it.id])
    project = types.SimpleNamespace(model=types.SimpleNamespace(
        semantics=types.SimpleNamespace(operation_link=None, operation_type=None)))
    view = types.SimpleNamespace(links=["contains"])
    baseline = types.SimpleNamespace(id=uuid.uuid4(), name="fake", scope_root_id=None)
    root = types.SimpleNamespace(id=ids[0], key="N-0")
    return erp.baseline_snapshot(FakeDB(), project, baseline, root, view, None)


def test_a_very_deep_baseline_chain_is_not_a_500(monkeypatch):
    """Far deeper than the interpreter's recursion limit: the walk keeps its own stack."""
    depth = 6000
    snap = fake_baseline(monkeypatch, depth + 1, [(n, n + 1) for n in range(depth)])
    assert len(snap.lines) == depth and len(snap.parts) == depth + 1
    assert snap.lines[-1].component == f"N-{depth}"


def test_a_cycle_in_the_baseline_structure_is_walked_once_and_the_closing_line_is_left_out(monkeypatch):
    snap = fake_baseline(monkeypatch, 3, [(0, 1), (1, 2), (2, 0), (2, 1)])
    assert [(ln.parent, ln.component) for ln in snap.lines] == [("N-0", "N-1"), ("N-1", "N-2")]


def test_a_shared_item_below_two_parents_is_one_part_and_a_line_per_link(monkeypatch):
    snap = fake_baseline(monkeypatch, 4, [(0, 1), (0, 2), (1, 3), (2, 3)])
    assert list(snap.parts) == ["N-0", "N-1", "N-3", "N-2"]
    assert [(ln.parent, ln.component) for ln in snap.lines] == [("N-0", "N-1"), ("N-0", "N-2"), ("N-1", "N-3"),
                                                                ("N-2", "N-3")]


# --- numbers: one item each, whatever the case ---------------------------------------------------------------------


def test_numbers_are_compared_without_regard_to_case(team, project, db):
    c = team["contributor"]
    w = machine(team, project)
    twice = upload(c, project, f"key,erp_number\n{w['r']},ab-1\n{w['a']},AB-1\n", dry_run=False, expect=422)
    assert twice["error"]["details"]["rows"][0]["problem"] == "duplicate_number"
    assert refs(db) == []
    upload(c, project, f"key,erp_number\n{w['r']},ab-1\n", dry_run=False)
    taken = upload(c, project, f"key,erp_number\n{w['a']},AB-1\n", dry_run=False, expect=422)
    assert taken["error"]["details"]["rows"][0]["problem"] == "number_taken" and w["r"] in str(taken)
    assert refs(db) == [("erp", "material", "ab-1")]
    same = upload(c, project, f"key,erp_number\n{w['r']},ab-1\n", dry_run=False)   # the item's own number: unchanged
    assert same["summary"]["unchanged"] == 1


@pytest.mark.parametrize("first, second", [("5000", "5000"), ("ab-1", "AB-1")])
def test_an_export_refuses_two_items_with_the_same_number(team, project, db, first, second):
    c = team["contributor"]
    w = machine(team, project)
    db.rollback()
    items = {i.key: i for i in db.execute(select(Item).where(Item.key.in_([w["w"], w["s"]]))).scalars()}
    for key, number in ((w["w"], first), (w["s"], second)):    # as two simultaneous imports could have left it
        db.add(ExternalRef(project_id=items[key].project_id, item_id=items[key].id, system="erp", kind="material",
                           external_id=number))
    db.commit()
    res = export(c, project, w["r"], expect=422)
    details = res["error"]["details"]
    assert details["reason"] == "duplicate_erp_numbers"
    assert sorted(w[k] for k in ("w", "s")) == sorted(details["blocked_by"][0].split(": ")[1].split(", "))
    assert "belong to more than one item" in res["error"]["message"]
    export(c, project, w["h"])    # a structure that does not contain the two is not affected


def test_an_export_of_distinct_numbers_is_not_refused(team, project):
    c = team["contributor"]
    w = machine(team, project)
    upload(c, project, f"key,erp_number\n{w['w']},100\n{w['s']},101\n{w['t']},102\n", dry_run=False)
    files = unzip(export(c, project, w["r"]))
    assert {m["Material"] for m in table(files["materials.csv"])} >= {"100", "101", "102"}


def test_two_simultaneous_imports_of_one_number_give_it_to_one_item(team, project, db):
    c = team["contributor"]
    w = machine(team, project)
    results: list[int] = []
    gate = threading.Barrier(2)

    def run(key):
        gate.wait()
        body = f"key,erp_number\n{key},7777\n".encode()
        res = c.c.post(f"/api/v1/projects/{project}/connectors/erp/numbers", data={"dry_run": "false"},
                       files={"file": ("n.csv", body, "text/csv")})
        results.append(res.status_code)

    threads = [threading.Thread(target=run, args=(k,)) for k in (w["r"], w["a"])]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(results) == [200, 422]
    assert refs(db) == [("erp", "material", "7777")]


def test_only_an_applying_import_takes_the_project_lock(team, project, monkeypatch):
    c = team["contributor"]
    w = machine(team, project)
    taken = []
    real = erp.lock_numbers
    monkeypatch.setattr(erp, "lock_numbers", lambda db, p: (taken.append(p.key), real(db, p))[1])
    upload(c, project, f"key,erp_number\n{w['r']},1\n")                       # a dry run changes nothing
    assert taken == []
    upload(c, project, f"key,erp_number\n{w['r']},1\n", dry_run=False)
    assert taken == [project]


def test_the_audit_entry_names_the_numbers_file_by_its_hash(team, project, db):
    import hashlib

    c = team["contributor"]
    w = machine(team, project)
    body = f"key,erp_number\n{w['r']},4711\n{w['w']},4712\n"
    upload(c, project, body, dry_run=False)
    db.rollback()
    entry = db.execute(select(AuditEntry).where(AuditEntry.action == "connector.erp_numbers")).scalar_one()
    assert entry.details["file_sha256"] == hashlib.sha256(body.encode()).hexdigest()
    assert entry.details["assigned"] == 2


def test_a_reader_cannot_import_numbers(team, project):
    w = machine(team, project)
    res = team["viewer"].post(f"/projects/{project}/connectors/erp/numbers", data={"dry_run": "false"},
                              files={"file": ("n.csv", f"key,erp_number\n{w['r']},1\n".encode(), "text/csv")},
                              expect=403)
    assert res["error"]["code"] == "forbidden"


# --- repeatable bytes ----------------------------------------------------------------------------------------------


def test_the_same_handover_gives_the_same_bytes_in_a_zip_and_in_a_workbook(team, project, monkeypatch):
    c = team["contributor"]
    w = machine(team, project)

    class Frozen(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 1, 2, 3, 4, 5, tzinfo=tz)

    monkeypatch.setattr(erp, "datetime", Frozen)
    for fmt in ("zip", "xlsx"):
        first = export(c, project, w["r"], format=fmt).content
        time.sleep(2.1)                    # the zip entries and the workbook were stamped with the time of saving
        second = export(c, project, w["r"], format=fmt).content
        assert first == second, fmt
    names = zipfile.ZipFile(io.BytesIO(second)).infolist()
    assert {i.date_time for i in names} == {(1980, 1, 1, 0, 0, 0)} and len(names) > 3
    from openpyxl import load_workbook

    wb = load_workbook(io.BytesIO(second))
    assert wb.properties.created == wb.properties.modified == datetime(2026, 1, 2, 3, 4, 5)
    manifest = json.loads(unzip(export(c, project, w["r"]))["manifest.json"])
    assert manifest["generated_at"].startswith("2026-01-02T03:04:05")
