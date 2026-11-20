"""The fictional liftgate demo project (``HLG``): it loads next to the other demos, is idempotent, uses the
automotive safety and security template, and its numbers are the ones worked out by hand (ASIL, attack feasibility,
impact level) or read from the template's own rating tables (risk value, assurance level), so a recalibrated example
table does not break the test but a story that no longer covers every risk value does."""

from __future__ import annotations

import re
from collections import Counter

import pytest
from sqlalchemy import select

from almlight.modules.items.models import Item
from almlight.modules.links.models import Link
from almlight.modules.projects.models import Project, ProjectMember
from almlight.modules.workflow.models import ApprovalRequest, ApprovalVote, WorkflowEvent

USERNAMES = ("greta", "malik", "noor", "emil")

# items by type, counted by hand from the data tables
ITEM_COUNTS = {
    "specification": 5, "item": 1, "function": 3, "system_element": 3, "hazard": 6, "safety_goal": 3,
    "functional_safety_requirement": 4, "technical_safety_requirement": 3, "hardware_safety_requirement": 2,
    "software_safety_requirement": 2, "safety_mechanism": 1, "safety_validation": 1, "triggering_condition": 1,
    "functional_insufficiency": 1, "asset": 4, "damage_scenario": 4, "threat_scenario": 5, "attack_path": 5,
    "cs_risk": 5, "cybersecurity_goal": 2, "cybersecurity_claim": 1, "cybersecurity_requirement": 4,
    "cybersecurity_control": 3, "vulnerability": 1, "sbom_component": 1, "test_case": 6, "test_run": 1,
}
# links by type, counted by hand (contains: 7 + 9 + 23 + 15 + 10 items under the five documents)
LINK_COUNTS = {
    "contains": 64, "belongs_to_item": 10, "realizes": 4, "risk_for": 6, "mitigated_by": 6, "derives_from": 16,
    "satisfies": 10, "validates": 1, "triggers": 1, "leads_to_hazard": 1, "concerns_asset": 4, "threatens": 5,
    "leads_to": 6, "realizes_threat": 5, "assesses": 5, "rated_for": 5, "feasibility_from": 5, "addresses": 6,
    "affects_component": 1, "verifies": 11, "safety_impact_on": 3, "could_violate": 3, "interacts_with": 5,
}
# hazardous events: title -> (S, E, C, score, ASIL), worked out by hand: sum of S, E, C, 0 if a class is 0
HAZARDS = {
    "Unintended opening at speed": (3, 3, 3, 9, "c"),
    "Closing on a person's hand or head": (2, 4, 2, 8, "b"),
    "Open liftgate sinks slowly": (3, 2, 1, 6, "qm"),
    "Closing does not stop at a person": (3, 4, 3, 10, "d"),
    "Opening movement overshoots": (1, 4, 3, 8, "b"),
    "Rattling noise during travel": (0, 4, 3, 0, "qm"),
}
# attack paths: title -> (attack potential, feasibility); the factor scores are in the data table
ATTACKS = {
    "Relay the key signal between key and vehicle": (1, "high"),
    "Install a manipulated image with a workshop tool": (5, "medium"),
    "Record and replay an opening command": (10, "low"),
    "Connect a tool to the diagnostic port": (None, None),  # one factor missing: not rated
    "Open the controller and read the key storage": (14, "very_low"),
}
DAMAGES = {"Liftgate moves without the owner's intent": "severe",
           "Pinch protection disabled by manipulated software": "severe",
           "Content stolen through an unauthorised opening": "major",
           "Owner data read from the diagnostic interface": "moderate"}
# the inputs of the five risks (impact level copy, feasibility copy, residual feasibility copy)
RISKS = {
    "Risk of a spoofed open command": ("severe", "high", "medium"),
    "Risk of a tampered software image": ("severe", "medium", "low"),
    "Risk of a replayed command": ("major", "low", "low"),
    "Risk of an owner data read-out": ("moderate", "high", None),
    "Risk of a key extraction from the controller": ("major", "very_low", "very_low"),
}


@pytest.fixture
def settings_env(monkeypatch):
    """Change ALMLIGHT_* variables for one test; the cached settings are rebuilt now and again after the undo."""
    from almlight.core.config import get_settings

    def change(**env):
        for key, value in env.items():
            monkeypatch.setenv(key, value)
        get_settings.cache_clear()

    yield change
    monkeypatch.undo()
    get_settings.cache_clear()


@pytest.fixture
def hlg(db, admin):
    from almlight.seed.safety import seed_safety

    seed_safety(db)
    return db.execute(select(Project).where(Project.key == "HLG")).scalar_one()


def _items(db, project, type_key=None):
    query = select(Item).where(Item.project_id == project.id, Item.deleted_at.is_(None)).order_by(Item.seq)
    if type_key:
        query = query.where(Item.type_key == type_key)
    return list(db.execute(query).scalars())


def _links(db, project, type_key=None):
    query = select(Link).where(Link.project_id == project.id, Link.deleted_at.is_(None))
    if type_key:
        query = query.where(Link.type_key == type_key)
    return list(db.execute(query).scalars())


def _by_title(db, project, type_key):
    return {i.title: i for i in _items(db, project, type_key)}


def _table(project, type_key, field):
    return project.model.item_type(type_key).field(field).matrix.table


def test_seed_is_idempotent_and_uses_the_combined_template(db, admin, hlg):
    from almlight.seed.safety import seed_safety

    def snapshot():
        return (db.execute(select(Item.id, Item.version_no, Item.state).where(Item.project_id == hlg.id)
                           .order_by(Item.id)).all(), sorted(str(lk.id) for lk in _links(db, hlg)),
                db.execute(select(ProjectMember.user_id)).all())

    before = snapshot()
    seed_safety(db)  # a second run is a no-op
    assert snapshot() == before
    assert db.execute(select(Project.key)).scalars().all() == ["HLG"]
    assert hlg.template_key == "automotive_safety_security"
    assert 70 <= admin.get("/projects/HLG/stats")["total_items"] <= 90
    assert admin.get("/admin/audit/verify")["ok"] is True


def test_item_and_link_counts_by_type(db, hlg):
    counts = Counter(i.type_key for i in _items(db, hlg))
    assert dict(counts) == ITEM_COUNTS and sum(counts.values()) == 78
    link_counts = Counter(lk.type_key for lk in _links(db, hlg))
    assert dict(link_counts) == LINK_COUNTS and sum(link_counts.values()) == 183


def test_everything_is_marked_fictional_and_quotes_no_standard(db, hlg):
    assert "fictional" in hlg.description.lower() and "(fictional demo)" in hlg.name
    texts = [t for i in _items(db, hlg) for t in (i.title, i.description or "", *map(str, i.fields.values()))]
    forbidden = re.compile(r"\b(EN|IEC|UL|ISO|DIN|SAE|UNECE)[ -]?/?\d{2,5}\b|\bclause\b|\bsection \d|\bAnnex\b", re.I)
    assert not [t for t in texts if forbidden.search(t)]
    for sbom in _items(db, hlg, "sbom_component"):
        assert "(fictional)" in sbom.fields["supplier"]
    assert _items(db, hlg, "vulnerability")[0].fields["cve_id"] == "CVE-2099-00001"  # not an existing identifier


def test_asil_is_computed_by_the_engine_and_covers_every_level(db, hlg):
    found = {}
    for title, hazard in _by_title(db, hlg, "hazard").items():
        f = hazard.fields
        found[title] = (f["s"], f["e"], f["c"], f["asil_score"], f["asil"])
    assert found == HAZARDS
    assert {v[4] for v in HAZARDS.values()} == {"qm", "b", "c", "d"}  # the hand values cover QM, B, C and D
    goals = {g.title: g.fields["asil"] for g in _items(db, hlg, "safety_goal")}
    assert goals == {"Prevent unintended opening while driving": "c",
                     "Prevent closing force that harms a person": "d", "Limit the opening movement": "b"}
    assert all(g.fields["safe_state"] and g.fields["ftti"] for g in _items(db, hlg, "safety_goal"))


def test_attack_feasibility_damage_impact_and_vulnerability_severity(db, hlg):
    paths = _by_title(db, hlg, "attack_path")
    for title, (potential, feasibility) in ATTACKS.items():
        fields = paths[title].fields
        assert (fields.get("attack_potential"), fields.get("attack_feasibility_ap")) == (potential, feasibility), title
    assert {f for _, f in ATTACKS.values()} == {"high", "medium", "low", None, "very_low"}
    unrated = paths["Connect a tool to the diagnostic port"]
    assert "equipment" not in unrated.fields  # the missing factor is the reason, not an engine failure
    damages = {t: d.fields["impact_level"] for t, d in _by_title(db, hlg, "damage_scenario").items()}
    assert damages == DAMAGES
    vulnerability = _items(db, hlg, "vulnerability")[0]
    assert (vulnerability.fields["cvss_base"], vulnerability.fields["cvss_severity"]) == (7.5, "high")


def test_risk_values_and_assurance_levels_follow_the_templates_tables(db, hlg):
    risk_table = _table(hlg, "cs_risk", "risk_value")
    cal_table = _table(hlg, "cybersecurity_goal", "cal")
    risks = _by_title(db, hlg, "cs_risk")
    assert set(risks) == set(RISKS)
    values = set()
    for title, (impact, feasibility, residual) in RISKS.items():
        fields = risks[title].fields
        assert (fields["impact_level"], fields["attack_feasibility"], fields.get("residual_feasibility")) == (
            impact, feasibility, residual)
        assert fields["risk_value"] == risk_table[impact][feasibility], title
        assert fields.get("residual_risk_value") == (risk_table[impact][residual] if residual else None), title
        values.add(fields["risk_value"])
    assert values == {"r1", "r2", "r3", "r4", "r5"}  # the story: one risk per value
    goals = _by_title(db, hlg, "cybersecurity_goal")
    cals = {}
    for title, goal in goals.items():
        assert goal.fields["cal"] == cal_table[goal.fields["impact_level"]][goal.fields["attack_vector"]]
        cals[title] = goal.fields["cal"]
    assert all(cal not in (None, "none") for cal in cals.values())
    # the requirements carry the level of the goal they derive from
    reqs = {r.title: r for r in _items(db, hlg, "cybersecurity_requirement")}
    assert reqs["Challenge and response for every command"].fields["cal"] == cals[
        "Only authorised keys open the liftgate"]
    assert reqs["Verify the image signature before start"].fields["cal"] == cals[
        "Only authentic software runs on the controller"]
    assert reqs["Reject a repeated counter value"].fields["cal"] == cal_table["major"]["adjacent"]


def test_the_gap_query_finds_the_reduce_risk_without_a_goal_and_the_retained_risk_has_its_claim(db, admin, hlg):
    gap = admin.get("/projects/HLG/items", params={"ql": "type:cs_risk treatment:reduce NOT link.addresses.in:*"})
    assert [i["title"] for i in gap["items"]] == ["Risk of an owner data read-out"]
    treated = admin.get("/projects/HLG/items", params={"ql": "type:cs_risk treatment:reduce link.addresses.in:*"})
    assert {i["title"] for i in treated["items"]} == {"Risk of a spoofed open command",
                                                      "Risk of a tampered software image"}
    open_claims = admin.get("/projects/HLG/items",
                            params={"ql": "type:cs_risk treatment:(retain OR share) NOT link.addresses.in:*"})
    assert open_claims["items"] == []
    retained = _by_title(db, hlg, "cs_risk")["Risk of a replayed command"]
    claim = _items(db, hlg, "cybersecurity_claim")[0]
    assert claim.fields["claim_kind"] == "retain" and retained.fields["treatment"] == "retain"
    assert any(lk.source_id == claim.id and lk.target_id == retained.id for lk in _links(db, hlg, "addresses"))
    # the same query without a goal also finds the hazards without a goal: only the two QM events
    free = admin.get("/projects/HLG/items", params={"ql": "type:hazard NOT link.mitigated_by.out:*"})
    assert {i["title"] for i in free["items"]} == {"Open liftgate sinks slowly", "Rattling noise during travel"}


def test_the_heat_map_and_its_after_switch_differ(db, admin, hlg):
    overview = admin.get("/projects/HLG/matrices")
    fields = {(m["type"], m["field"]): m for m in overview["matrices"]}
    assert overview["enabled"] and ("cs_risk", "risk_value") in fields and ("cybersecurity_goal", "cal") in fields
    before = admin.get("/projects/HLG/matrices/cs_risk/risk_value")
    assert before["after"] == "residual_risk_value"
    after = admin.get("/projects/HLG/matrices/cs_risk/residual_risk_value")
    assert (before["rated"], before["unrated"], before["stale"]) == (5, 0, 0)
    assert (after["rated"], after["unrated"], after["stale"]) == (4, 1, 0)  # the open risk has no residual yet

    def tally(matrix):
        return {(r, c): cell["count"] for r, cols in matrix["cells"].items() for c, cell in cols.items()}

    cells_before, cells_after = tally(before), tally(after)
    assert sum(cells_before.values()) == 5 and sum(cells_after.values()) == 4
    assert cells_before != cells_after  # the treatment moves risks to other cells
    # a click on a cell lists exactly its items (the page filters by these keys)
    for matrix in (before, after):
        for cols in matrix["cells"].values():
            for cell in cols.values():
                assert len(cell["keys"]) == cell["count"]
    # the heat map counts the same risks as the table says
    risk_table = _table(hlg, "cs_risk", "risk_value")
    for impact, feasibility, _ in RISKS.values():
        assert cells_before[(impact, feasibility)] >= 1 and risk_table[impact][feasibility]
    cal = admin.get("/projects/HLG/matrices/cybersecurity_goal/cal")
    assert cal["rated"] == 2 and cal["unrated"] == 0 and cal["stale"] == 0


def test_the_documents_hold_their_items_and_two_signatures_release_them(db, hlg):
    specs = {s.fields["doc_kind"]: s for s in _items(db, hlg, "specification")}
    assert set(specs) == {"item_definition", "hara_report", "tara_report", "safety_case", "cybersecurity_case"}
    contains = _links(db, hlg, "contains")
    members = {kind: [db.get(Item, lk.target_id).type_key for lk in contains if lk.source_id == spec.id]
               for kind, spec in specs.items()}
    assert {k: len(v) for k, v in members.items()} == {"item_definition": 7, "hara_report": 9, "tara_report": 23,
                                                       "safety_case": 15, "cybersecurity_case": 10}
    assert set(members["hara_report"]) == {"hazard", "safety_goal"}
    assert {k: s.state for k, s in specs.items()} == {
        "item_definition": "released", "hara_report": "released", "tara_report": "in_work",
        "safety_case": "in_work", "cybersecurity_case": "in_work"}
    for kind in ("item_definition", "hara_report"):
        event = db.execute(select(WorkflowEvent).where(WorkflowEvent.item_id == specs[kind].id,
                                                       WorkflowEvent.to_state == "released")).scalar_one()
        assert event.via == "approval" and event.signed
        request = db.get(ApprovalRequest, event.approval_request_id)
        votes = db.execute(select(ApprovalVote).where(ApprovalVote.request_id == request.id)).scalars().all()
        assert request.required_count == 2 and request.status == "approved" and not request.allow_self_approval
        assert len(votes) == 2 and len({v.user_id for v in votes}) == 2 and all(v.signed for v in votes)
        assert request.requested_by not in {v.user_id for v in votes}  # four eyes


def test_the_threat_report_cannot_be_released_while_its_items_are_open(db, app, hlg):
    """Negative: the guard of the two-signature release names the items that are not released yet."""
    from conftest import login

    noor = login(app, "noor", "demo1234")
    tara = next(s for s in _items(db, hlg, "specification") if s.fields["doc_kind"] == "tara_report")
    path = f"/projects/HLG/items/{tara.key}/transitions"
    noor.post(f"{path}/freeze", {})
    blocked = noor.post(f"{path}/release", {}, expect=409)
    assert blocked["error"]["details"]["blocked_by"]  # the open risk, the in-review path and others


def test_the_interaction_links_between_safety_and_security(db, hlg):
    by_id = {i.id: i for i in _items(db, hlg)}
    impact = {(by_id[lk.source_id].title, by_id[lk.target_id].title) for lk in _links(db, hlg, "safety_impact_on")}
    assert ("Liftgate moves without the owner's intent", "Unintended opening at speed") in impact
    assert ("Pinch protection disabled by manipulated software", "Closing does not stop at a person") in impact
    assert all(by_id[lk.target_id].type_key == "hazard" for lk in _links(db, hlg, "safety_impact_on"))
    violate = _links(db, hlg, "could_violate")
    assert len(violate) == 3 and all(by_id[lk.target_id].type_key == "safety_goal" for lk in violate)
    interactions = Counter(lk.attributes["interaction"] for lk in _links(db, hlg, "interacts_with"))
    assert interactions == {"supports": 3, "may_conflict": 1, "needs_review": 1}
    conflict = next(lk for lk in _links(db, hlg, "interacts_with") if lk.attributes["interaction"] == "may_conflict")
    assert conflict.attributes["resolution"] and by_id[conflict.source_id].type_key == "cybersecurity_requirement"
    assert not [lk for lk in _links(db, hlg) if lk.suspect]  # a fresh dataset has no suspect link


def test_the_traceability_chain_and_the_states_tell_the_story(db, hlg):
    by_id = {i.id: i for i in _items(db, hlg)}
    derives = {(by_id[lk.source_id].type_key, by_id[lk.target_id].type_key) for lk in _links(db, hlg, "derives_from")}
    assert {("functional_safety_requirement", "safety_goal"), ("technical_safety_requirement",
                                                               "functional_safety_requirement"),
            ("hardware_safety_requirement", "technical_safety_requirement"),
            ("software_safety_requirement", "technical_safety_requirement"),
            ("cybersecurity_requirement", "cybersecurity_goal"),
            ("cybersecurity_requirement", "cybersecurity_claim")} == derives
    states = {t: Counter(i.state for i in _items(db, hlg, t)) for t in ("cs_risk", "attack_path", "test_case")}
    assert states["cs_risk"] == {"mitigated": 3, "accepted": 1, "open": 1}
    assert states["attack_path"] == {"approved": 3, "draft": 1, "in_review": 1}
    assert states["test_case"] == {"ready": 6}
    run = _items(db, hlg, "test_run")[0]
    assert run.state == "in_progress"
    from almlight.modules.verification import service as verification

    assert Counter(r.result for r, _ in verification.records_of(db, run)) == {"passed": 3, "failed": 1, "not_run": 2}
    # the accepted risk was accepted with a signed approval of a second person
    accepted = next(i for i in _items(db, hlg, "cs_risk") if i.state == "accepted")
    event = db.execute(select(WorkflowEvent).where(WorkflowEvent.item_id == accepted.id,
                                                   WorkflowEvent.to_state == "accepted")).scalar_one()
    assert event.via == "approval" and event.signed


def test_four_new_users_with_roles_and_the_demo_password(db, app, hlg):
    from conftest import login

    from almlight.modules.identity.models import User

    members = {u.username: m.role for m, u in db.execute(
        select(ProjectMember, User).join(User, User.id == ProjectMember.user_id)
        .where(ProjectMember.project_id == hlg.id)).all()}
    assert members.pop("admin") == "manager"  # the creator of the project, as in every project
    assert members == {"greta": "manager", "malik": "manager", "noor": "reviewer", "emil": "contributor"}
    assert login(app, "noor", "demo1234").get("/projects/HLG")["key"] == "HLG"


def test_all_three_demo_projects_run_side_by_side_without_sharing_users(db, admin):
    from almlight.modules.identity.models import User
    from almlight.seed.climate import seed_climate
    from almlight.seed.demo import seed_demo
    from almlight.seed.safety import seed_safety

    seed_demo(db)
    seed_climate(db)
    demo_members = admin.get("/projects/DEMO/members")
    nim_members = admin.get("/projects/NIM/members")
    seed_safety(db)
    assert sorted(db.execute(select(Project.key)).scalars().all()) == ["DEMO", "HLG", "NIM"]
    assert admin.get("/projects/DEMO/members") == demo_members and admin.get("/projects/NIM/members") == nim_members
    def members(*where):  # the administrator who created the projects is in all of them: not a demo user
        return set(db.execute(select(ProjectMember.user_id).join(Project, Project.id == ProjectMember.project_id)
                              .join(User, User.id == ProjectMember.user_id)
                              .where(User.username != "admin", *where)).scalars())

    hlg_users, others = members(Project.key == "HLG"), members(Project.key != "HLG")
    assert len(hlg_users) == 4 and not hlg_users & others
    names = set(db.execute(select(User.username)).scalars())
    assert set(USERNAMES) <= names and not {"alex", "rita", "max", "ines", "paul", "vera", "theo", "mona"} & set(
        USERNAMES)


def test_an_existing_account_is_never_adopted_by_the_seed(db, admin, caplog):
    """Negative: when one of the four user names belongs to someone else, nothing is loaded and nothing is touched."""
    from almlight.core.security import verify_password
    from almlight.modules.identity.models import User
    from almlight.modules.identity.service import create_user
    from almlight.seed.safety import seed_safety

    create_user(db, None, username="noor", display_name="A real colleague", password="a-private-password-1")
    caplog.set_level("WARNING", logger="almlight.seed")
    seed_safety(db)
    assert db.execute(select(Project).where(Project.key == "HLG")).scalar_one_or_none() is None
    assert "not loaded" in caplog.text and "noor" in caplog.text
    for name in USERNAMES:
        exists = db.execute(select(User.id).where(User.username == name)).scalar()
        assert (exists is not None) == (name == "noor"), name
    noor = db.execute(select(User).where(User.username == "noor")).scalar_one()
    assert verify_password(noor.password_hash, "a-private-password-1")
    assert not verify_password(noor.password_hash, "demo1234")


def test_without_demo_sign_in_the_users_cannot_sign_in_and_everyone_gets_the_open_role(db, admin, anon, settings_env):
    from almlight.seed.safety import seed_safety

    settings_env(ALMLIGHT_DEMO_SIGN_IN="false", ALMLIGHT_DEMO_OPEN_ROLE="viewer")
    seed_safety(db)  # the approvals inside still sign with the (random) passwords
    project = db.execute(select(Project).where(Project.key == "HLG")).scalar_one()
    assert project.open_role == "viewer"
    assert len([i for i in _items(db, project, "hazard") if i.state == "approved"]) == 6
    anon.post("/auth/login", {"username": "noor", "password": "demo1234"}, expect=(400, 401, 403))


def test_switching_demo_sign_in_off_replaces_the_known_passwords_once(db, anon, app, settings_env):
    from conftest import login

    from almlight.modules.audit.models import AuditEntry
    from almlight.modules.identity.models import User
    from almlight.seed.safety import seed_safety

    seed_safety(db)
    assert all(login(app, name, "demo1234") for name in USERNAMES)

    def hashes():
        db.expire_all()
        return {n: db.execute(select(User.password_hash).where(User.username == n)).scalar() for n in USERNAMES}

    def changes():
        return db.execute(select(AuditEntry).where(AuditEntry.action == "user.password_changed")).scalars().all()

    known, before = hashes(), len(changes())
    seed_safety(db)  # another start with sign-in on changes nothing
    assert hashes() == known and len(changes()) == before
    settings_env(ALMLIGHT_DEMO_SIGN_IN="false")
    seed_safety(db)  # the project exists: the early return must not skip the rotation
    first = hashes()
    assert len(changes()) == before + len(USERNAMES)
    for name in USERNAMES:
        assert first[name] != known[name]
        anon.post("/auth/login", {"username": name, "password": "demo1234"}, expect=(400, 401, 403))
    seed_safety(db)  # a further start rotates nothing again
    assert hashes() == first and len(changes()) == before + len(USERNAMES)


def test_the_project_is_absent_when_demo_data_is_off_and_hooked_next_to_the_climate_demo(app, db):
    """The project follows the generic demo switch: with it off (the test setting) the start-up loads nothing."""
    from pathlib import Path

    from fastapi.testclient import TestClient

    from almlight import main
    from almlight.core.config import Settings

    assert not [f for f in Settings.model_fields if "safety" in f or "halcyon" in f or "hlg" in f]
    text = Path(main.__file__).read_text(encoding="utf-8")
    assert text.index("if settings.demo_data:") < text.index("seed_climate(db)") < text.index("seed_safety(db)")
    with TestClient(app):  # runs the start-up with ALMLIGHT_DEMO_DATA=false
        pass
    assert db.execute(select(Project.id).where(Project.key == "HLG")).scalar() is None
    assert db.execute(select(Project.id)).scalars().all() == []
