"""The fictional climate controller demo project (``NIM``): it loads next to the generic demo, is idempotent, uses the
function-oriented template, and its data tells the intended story (checked here with the rules the evidence view
applies, worked out by hand for each configuration)."""

from __future__ import annotations

from collections import Counter

import pytest
from sqlalchemy import select

from almlight.modules.items.models import Item
from almlight.modules.links.models import Link
from almlight.modules.projects.models import Project
from almlight.modules.variants import expressions
from almlight.modules.variants import service as variants_svc
from almlight.modules.workflow.models import ApprovalRequest, ApprovalVote, WorkflowEvent

NEW_ITEM_TYPES = ("compliance_requirement", "functional_chain", "compliance_evidence")
NEW_LINK_TYPES = ("delivers", "involves", "demonstrates", "based_on", "offered_on")
USERNAMES = ("ines", "paul", "vera", "theo", "mona")

# status of every compliance requirement per configuration, worked out by hand from the data tables
# (applicable, available, in progress, recheck, missing, physical tests reused, physical tests open)
EXPECTED = {
    "Brightwell Homes (fictional) - EU, Pro without outdoor housing": (8, 8, 0, 0, 0, 14, 0),
    "Cobalt Estates (fictional) - North America, Pro with outdoor housing": (11, 8, 3, 0, 0, 14, 5),
    "Dunmore Retail (fictional) - UK, Pro with outdoor housing and 7-inch display": (11, 7, 1, 0, 3, 12, 7),
    "Elmstead Hotels (fictional) - Japan, Essential pre-certified": (8, 8, 0, 0, 0, 12, 0),
    "Brightwell Homes (fictional) - EU, Comfort": (8, 2, 3, 1, 2, 1, 11),
    # fully evidenced Standard platform (accepted package, applicability STANDARD) and the contrast case: an offer on
    # the new Smart platform without any evidence
    "Fenwick Facilities (fictional) - UK, Standard": (8, 8, 0, 0, 0, 14, 0),
    "Garnet Properties (fictional) - Japan, Smart (offer)": (8, 0, 0, 0, 8, 0, 14),
}
# the shelf: status of every offered cell (function x platform), worked out by hand; Lite has no configuration
EXPECTED_SHELF = {
    "Operate safely and compliantly": {"LITE": "none", "ESSENTIAL": "available", "STANDARD": "available",
                                       "COMFORT": "missing", "SMART": "missing", "PRO": "partial"},
    "Regulate the room temperature": {"LITE": "none", "ESSENTIAL": "available", "STANDARD": "available",
                                      "COMFORT": "missing", "SMART": "missing", "PRO": "available"},
    "Operate outdoors": {"PRO": "missing"},
    "Keep running during a power cut": {"COMFORT": "none", "SMART": "missing", "PRO": "available"},
    "Control the humidity": {"STANDARD": "available", "COMFORT": "missing", "SMART": "missing", "PRO": "available"},
    "Show the status on a display": {"ESSENTIAL": "none", "STANDARD": "available", "COMFORT": "none",
                                     "SMART": "missing", "PRO": "partial"},
    "Install the unit on site": {"LITE": "none", "ESSENTIAL": "available", "STANDARD": "available",
                                "COMFORT": "missing", "SMART": "missing", "PRO": "available"},
    "Report the energy use": {"ESSENTIAL": "available", "STANDARD": "available", "COMFORT": "missing",
                              "SMART": "missing", "PRO": "available"},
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
def nim(db, admin):
    from almlight.seed.climate import seed_climate

    seed_climate(db)
    return db.execute(select(Project).where(Project.key == "NIM")).scalar_one()


def _items(db, project, type_key):
    return list(db.execute(select(Item).where(Item.project_id == project.id, Item.type_key == type_key,
                                              Item.deleted_at.is_(None)).order_by(Item.seq)).scalars())


def _links(db, project, type_key=None):
    query = select(Link).where(Link.project_id == project.id, Link.deleted_at.is_(None))
    if type_key:
        query = query.where(Link.type_key == type_key)
    return list(db.execute(query).scalars())


def test_seed_is_idempotent_and_uses_the_function_oriented_template(db, admin, nim):
    from almlight.seed.climate import seed_climate

    before = (len(_items(db, nim, "compliance_evidence")), len(_links(db, nim)),
              db.execute(select(Item.id).where(Item.project_id == nim.id)).all())
    seed_climate(db)  # a second run is a no-op
    after = (len(_items(db, nim, "compliance_evidence")), len(_links(db, nim)),
             db.execute(select(Item.id).where(Item.project_id == nim.id)).all())
    assert before == after
    assert db.execute(select(Project.key)).scalars().all() == ["NIM"]
    assert nim.template_key == "function_oriented"
    stats = admin.get("/projects/NIM/stats")
    assert 130 <= stats["total_items"] <= 190
    assert admin.get("/admin/audit/verify")["ok"] is True


def test_everything_is_marked_fictional(db, nim):
    assert "fictional" in nim.description.lower() and "invented" in nim.description.lower()
    assert "(fictional demo)" in nim.name
    variants = _items(db, nim, "variant")
    assert len(variants) == 7 and all("(fictional)" in v.title for v in variants)
    for item in _items(db, nim, "stakeholder_requirement"):
        assert "(fictional)" in item.fields["customer"]
    for item in _items(db, nim, "compliance_requirement"):
        assert item.description and ("Simplified paraphrase" in item.description or "invented" in item.description)


def test_baselines_and_reports_carry_the_fiction_mark(db, admin, nim):
    assert all("(fictional)" in b["name"] for b in admin.get("/projects/NIM/baselines"))
    for item in _items(db, nim, "compliance_evidence"):
        assert "fictional" in item.fields["report_number"] and "fictional" in (item.description or "").lower()


def test_the_demo_names_no_real_company_regulation_or_person(db, nim):
    """The data is invented: no regulation number, no real company, no person from any customer."""
    import re

    everything = list(db.execute(select(Item).where(Item.project_id == nim.id)).scalars())
    texts = [t for i in everything for t in (i.title, i.description or "", *map(str, i.fields.values()))]
    forbidden = re.compile(r"\b(EN|IEC|UL|ISO|DIN)[ -]?\d{3,5}\b|\bFCC\b|\bCE mark\b", re.I)
    assert not [t for t in texts if forbidden.search(t)]
    # every customer name carries the mark
    unmarked = re.compile(r"(Brightwell Homes|Cobalt Estates|Dunmore Retail|Elmstead Hotels|Fenwick Facilities|"
                          r"Garnet Properties)(?! \(fictional\))")
    assert not [t for t in texts if unmarked.search(t)]


def test_variants_validate_and_no_applicability_names_an_unknown_feature(db, admin, nim):
    assert variants_svc.unknown_codes(db, nim) == []
    model = admin.get("/projects/NIM/variants/feature-model")
    assert len(model["variants"]) == 7 and all(v["errors"] == [] for v in model["variants"])
    assert model["unknown_codes"] == []
    codes = {f.fields["code"] for f in _items(db, nim, "feature")}
    assert {"LITE", "ESSENTIAL", "STANDARD", "COMFORT", "SMART", "PRO", "OUTDOOR", "DISP_STD", "DISP_XL"} <= codes
    # the constraints of the feature model
    assert {(r["from"], r["to"]) for r in model["requires"]} == {("OUTDOOR", "PRO"), ("DISP_XL", "PRO")}
    # a selection that breaks them is refused
    bad = admin.post("/projects/NIM/variants/validate", {"selection": ["PLATFORM", "ESSENTIAL", "MARKET", "JP",
                                                                      "OPTIONS", "OUTDOOR"]})
    assert any("requires 'PRO'" in e for e in bad["errors"])


def test_the_new_item_and_link_types_are_in_the_data(db, nim):
    counts = Counter(i.type_key for i in db.execute(select(Item).where(Item.project_id == nim.id)).scalars())
    assert all(counts[t] > 0 for t in NEW_ITEM_TYPES)
    assert (counts["compliance_requirement"], counts["functional_chain"], counts["compliance_evidence"]) == (11, 4, 16)
    link_counts = Counter(lk.type_key for lk in _links(db, nim))
    assert all(link_counts[t] > 0 for t in NEW_LINK_TYPES)


def test_every_evidence_item_has_an_applicability_expression(db, nim):
    evidence = _items(db, nim, "compliance_evidence")
    assert len(evidence) == 16
    assert all(e.applicability and e.applicability.strip() for e in evidence)
    # and each one demonstrates something
    demonstrating = {lk.source_id for lk in _links(db, nim, "demonstrates")}
    assert {e.id for e in evidence} == demonstrating


def test_accepted_evidence_is_released_with_a_signed_approval_by_a_second_person(db, nim):
    wf = nim.model.workflow("evidence")
    evidence = _items(db, nim, "compliance_evidence")
    states = Counter(e.state for e in evidence)
    assert states == {"accepted": 11, "in_review": 2, "in_work": 3}
    accepted = [e for e in evidence if e.state == "accepted"]
    assert all(wf.state(e.state).released and wf.state(e.state).frozen for e in accepted)
    for e in accepted:
        event = db.execute(select(WorkflowEvent).where(WorkflowEvent.item_id == e.id,
                                                       WorkflowEvent.to_state == "accepted")).scalar_one()
        assert event.via == "approval" and event.signed and event.approval_request_id
        request = db.get(ApprovalRequest, event.approval_request_id)
        votes = db.execute(select(ApprovalVote).where(ApprovalVote.request_id == request.id)).scalars().all()
        assert request.status == "approved" and request.signature_required and not request.allow_self_approval
        assert len(votes) == 1 and votes[0].signed and votes[0].decision == "approve"
        assert votes[0].user_id != request.requested_by  # four eyes
    # both reviewers take part
    voters = {v.user_id for v in db.execute(select(ApprovalVote)).scalars()}
    assert len(voters) >= 2


def test_exactly_one_link_is_suspect_a_demonstrates_link(db, nim):
    suspects = [lk for lk in _links(db, nim) if lk.suspect]
    assert len(suspects) == 1
    link = suspects[0]
    source, target = db.get(Item, link.source_id), db.get(Item, link.target_id)
    assert link.type_key == "demonstrates"
    assert source.type_key == "compliance_evidence" and source.state == "accepted"
    assert target.type_key == "compliance_requirement" and target.title == "Insulation and creepage distances"
    assert source.title == "Insulation and creepage report - Comfort platform" and source.applicability == "COMFORT"
    assert target.version_no > 1  # refined after the report was accepted


def test_a_change_order_cannot_reach_evidence_risks_or_changes_through_affects(db, admin, nim):
    """Releasing a change order would move every affected item to its released state without its own approval."""
    from conftest import new_item

    request = next(c for c in _items(db, nim, "change_request") if c.title.startswith("Customer asks for a higher"))
    evidence = _items(db, nim, "compliance_evidence")[1]
    risk = _items(db, nim, "risk")[0]
    order = new_item(admin, "NIM", "change_order", "Raise the protection class (fictional)")
    other_request = new_item(admin, "NIM", "change_request", "Second change request (fictional)")
    other_order = new_item(admin, "NIM", "change_order", "Second change order (fictional)")
    for source in (order["key"], request.key):
        for target in (evidence.key, risk.key, other_request["key"], other_order["key"]):
            refused = admin.post("/projects/NIM/links", {"type": "affects", "source": source, "target": target},
                                 expect=(409, 422))
            assert "does not allow" in refused["error"]["message"], (source, target)
    # the model still lets a change order touch the items a change is about
    requirement = next(c for c in _items(db, nim, "system_requirement") if c.state == "approved")
    admin.post("/projects/NIM/links", {"type": "affects", "source": order["key"], "target": requirement.key},
               expect=201)
    # the seed relates the change request to the evidence instead of "affecting" it
    affected = {db.get(Item, lk.target_id).type_key for lk in _links(db, nim, "affects") if lk.source_id == request.id}
    assert affected == {"stakeholder_requirement", "system_requirement", "system_element", "test_case"}
    related = [db.get(Item, lk.target_id) for lk in _links(db, nim, "relates_to") if lk.source_id == request.id]
    assert [r.type_key for r in related] == ["compliance_evidence"]
    allowed = nim.model.link_type("affects").targets
    assert "*" not in allowed and not {"compliance_evidence", "risk", "hazard", "change_request",
                                       "change_order"} & set(allowed)


def test_one_reviewer_cannot_make_an_approved_compliance_requirement_obsolete_alone(db, app, nim):
    from conftest import login

    cert = next(c for c in _items(db, nim, "compliance_requirement") if c.title == "Glow-wire resistance of terminals")
    assert cert.state == "approved"
    vera, theo, paul = (login(app, name, "demo1234") for name in ("vera", "theo", "paul"))
    path = f"/projects/NIM/items/{cert.key}"
    paul.post(f"{path}/transitions/make_obsolete", {"comment": "no longer needed"}, expect=403)  # needs a reviewer
    asked = vera.post(f"{path}/transitions/make_obsolete", {"comment": "compliance basis changed"})
    assert asked["status"] == "approval_requested"  # not done
    assert vera.get(path)["lifecycle"]["state"] == "approved"
    vote = {"decision": "approve", "password": "demo1234"}
    vera.post(f"/projects/NIM/approvals/{asked['request_id']}/vote", vote, expect=403)  # the requester cannot vote
    assert vera.get(path)["lifecycle"]["state"] == "approved"
    wrong = theo.post(f"/projects/NIM/approvals/{asked['request_id']}/vote",
                        {"decision": "approve", "password": "wrong"}, expect=403)  # a signature is needed
    assert wrong["error"]["details"]["signature"] == "invalid"
    done = theo.post(f"/projects/NIM/approvals/{asked['request_id']}/vote", vote)
    assert done["state"] == "obsolete" and vera.get(path)["lifecycle"]["state"] == "obsolete"


def test_the_chains_have_ordered_steps_and_the_shelf_shows_all_offerings(db, nim):
    chains = {c.title: c for c in _items(db, nim, "functional_chain")}
    assert set(chains) == {"Mains-to-logic safety path", "Room temperature control loop",
                           "Outdoor housing: seal, install, re-seal", "Power and building-system data path"}
    involves = _links(db, nim, "involves")
    for chain in chains.values():
        steps = sorted(lk.attributes["step"] for lk in involves if lk.source_id == chain.id)
        assert steps == list(range(1, len(steps) + 1)) and len(steps) >= 4
        assert all(lk.attributes.get("role") for lk in involves if lk.source_id == chain.id)
    assert chains["Outdoor housing: seal, install, re-seal"].applicability == "OUTDOOR"
    offered = _links(db, nim, "offered_on")
    assert {lk.attributes["offering"] for lk in offered} == {"standard", "option", "premium"}
    customer = [f for f in _items(db, nim, "function") if f.fields.get("function_kind") == "customer_function"]
    assert len(customer) == 8
    # empty cells: the outdoor housing is offered on one platform only
    cells = Counter(lk.source_id for lk in offered)
    assert min(cells.values()) == 1 and max(cells.values()) == 6
    delivered = {lk.target_id for lk in _links(db, nim, "delivers")}
    assert delivered <= {f.id for f in customer}


def test_test_runs_carry_the_configuration_and_a_failed_seal_test_has_a_defect(db, nim):
    runs = {r.title: r for r in _items(db, nim, "test_run")}
    assert len(runs) == 6
    variant_keys = {v.key for v in _items(db, nim, "variant")}
    assert all(r.fields["variant"] in variant_keys for r in runs.values())
    assert runs["Qualification campaign Pro platform"].state == "completed"
    assert runs["Outdoor housing campaign - Cobalt Estates (fictional), North America"].state == "in_progress"
    assert runs["Surge simulation - Dunmore Retail (fictional)"].state == "completed"
    assert len(_items(db, nim, "problem_report")) == 1
    simulation = next(t for t in _items(db, nim, "test_case") if t.fields["test_method"] == "simulation")
    assert simulation.fields["physical_tests"] == 0
    assert len(_items(db, nim, "test_case")) == 14


def _statuses(db, project, sel):
    """Status of every applicable compliance requirement of a configuration (the evidence view's rules)."""
    def applies(item):
        return expressions.applies(item.applicability, sel)

    def released(item):
        return project.model.workflow_for(item.type_key).state(item.state).released

    certs = [c for c in _items(db, project, "compliance_requirement") if applies(c)]
    evidence = {e.id: e for e in _items(db, project, "compliance_evidence")}
    demonstrates = _links(db, project, "demonstrates")
    status = {}
    for cert in certs:
        own = [(evidence[lk.source_id], lk) for lk in demonstrates if lk.target_id == cert.id]
        usable = [(e, lk) for e, lk in own if applies(e)]
        done = [(e, lk) for e, lk in usable if released(e)]
        if any(not lk.suspect for _, lk in done):
            status[cert.id] = "available"
        elif done:
            status[cert.id] = "recheck"
        elif usable:
            status[cert.id] = "in_progress"
        else:
            status[cert.id] = "missing"
    return certs, status


def _status_story(db, project, selection):
    """The rules of the evidence view, applied to the data of one configuration."""
    sel = set(selection)
    certs, status = _statuses(db, project, sel)
    reused = opened = 0
    verifies = _links(db, project, "verifies")
    for tc in _items(db, project, "test_case"):
        if not expressions.applies(tc.applicability, sel) or not tc.fields.get("physical_tests"):
            continue
        covered = [status[lk.target_id] for lk in verifies if lk.source_id == tc.id and lk.target_id in status]
        assert covered, f"{tc.title} verifies no applicable compliance requirement"
        if all(s == "available" for s in covered):
            reused += tc.fields["physical_tests"]
        else:
            opened += tc.fields["physical_tests"]
    counts = Counter(status.values())
    return (len(certs), counts["available"], counts["in_progress"], counts["recheck"], counts["missing"], reused,
            opened)


def test_the_data_tells_the_intended_evidence_story(db, nim):
    variants = {v.title: v for v in _items(db, nim, "variant")}
    assert set(variants) == set(EXPECTED)
    for title, expected in EXPECTED.items():
        assert _status_story(db, nim, variants[title].fields["selection"]) == expected, title


def test_the_shelf_cells_follow_the_intended_picture(db, nim):
    """The shelf's rule by hand: per offered cell take the configurations on that platform for which the function
    applies; the function's compliance requirements are those satisfied by it, by functions below it or by
    elements realising any of them."""
    functions = {f.id: f for f in _items(db, nim, "function")}
    features = {f.id: f.fields["code"] for f in _items(db, nim, "feature")}
    children: dict = {}
    for lk in _links(db, nim, "contains"):
        if lk.source_id in functions and lk.target_id in functions:
            children.setdefault(lk.source_id, []).append(lk.target_id)
    realized_by: dict = {}
    for lk in _links(db, nim, "realizes"):
        realized_by.setdefault(lk.target_id, []).append(lk.source_id)
    satisfied: dict = {}
    certs = {c.id for c in _items(db, nim, "compliance_requirement")}
    for lk in _links(db, nim, "satisfies"):
        if lk.target_id in certs:
            satisfied.setdefault(lk.source_id, set()).add(lk.target_id)

    def requirements(fid):
        owners, stack = [], [fid]
        while stack:
            current = stack.pop()
            owners += [current, *realized_by.get(current, [])]
            stack += children.get(current, [])
        return set().union(*(satisfied.get(o, set()) for o in owners))

    configurations = [set(v.fields["selection"]) for v in _items(db, nim, "variant")]
    standing = {tuple(sorted(sel)): _statuses(db, nim, sel)[1] for sel in configurations}
    found: dict = {}
    for lk in _links(db, nim, "offered_on"):
        fn, platform = functions[lk.source_id], features[lk.target_id]
        wanted, evidenced, applying = requirements(fn.id), 0, 0
        for sel in configurations:
            if platform not in sel or not expressions.applies(fn.applicability, sel):
                continue
            applying += 1
            status = standing[tuple(sorted(sel))]
            evidenced += all(status[r] == "available" for r in wanted if r in status)
        cell = "none" if not applying or not wanted else (
            "available" if evidenced == applying else "missing" if not evidenced else "partial")
        found.setdefault(fn.title, {})[platform] = cell
    assert found == EXPECTED_SHELF
    # the picture: the pre-certified platforms evidenced, the new Smart platform not at all, the outdoor housing
    # missing on Pro
    assert {c for cells in found.values() for p, c in cells.items() if p == "SMART"} == {"missing"}
    assert {c for cells in found.values() for p, c in cells.items() if p in ("ESSENTIAL", "STANDARD")} <= {
        "available", "none"}
    assert found["Operate outdoors"]["PRO"] == "missing"
    assert {c for cells in found.values() for c in cells.values()} == {"available", "partial", "missing", "none"}


def test_both_demo_projects_can_run_side_by_side_and_the_generic_one_is_untouched(db, admin):
    from almlight.modules.identity.models import User
    from almlight.modules.projects.models import ProjectMember
    from almlight.seed.climate import seed_climate
    from almlight.seed.demo import seed_demo

    seed_demo(db)
    demo_members = admin.get("/projects/DEMO/members")
    seed_climate(db)
    assert sorted(db.execute(select(Project.key)).scalars().all()) == ["DEMO", "NIM"]
    assert admin.get("/projects/DEMO/stats")["total_items"] > 50
    assert admin.get("/projects/NIM/stats")["total_items"] > 100
    assert admin.get("/projects/DEMO/members") == demo_members  # the generic demo's access is unchanged
    # the generic demo users have no part in the new project
    for name in ("alex", "rita", "max"):
        uid = db.execute(select(User.id).where(User.username == name)).scalar_one()
        member_ids = set(db.execute(select(ProjectMember.user_id).join(Project, Project.id == ProjectMember.project_id)
                                    .where(Project.key == "NIM")).scalars())
        assert uid not in member_ids


def test_the_demo_users_can_sign_in_with_the_demo_password(db, nim, app):
    from conftest import login

    vera = login(app, "vera", "demo1234")
    assert vera.get("/projects/NIM")["key"] == "NIM"


def test_the_project_follows_the_generic_demo_switch_in_the_start_up(monkeypatch):
    """No setting of its own: the project is loaded with the generic demo (``ALMLIGHT_DEMO_DATA``)."""
    from pathlib import Path

    from almlight import main
    from almlight.core.config import Settings

    assert not [f for f in Settings.model_fields if "climate" in f or "nimbus" in f]
    text = Path(main.__file__).read_text(encoding="utf-8")
    assert text.index("if settings.demo_data:") < text.index("seed_climate(db)")


def test_without_demo_sign_in_the_users_cannot_sign_in_and_everyone_gets_the_open_role(db, admin, anon,
                                                                                         settings_env):
    """The two switches of the generic demo apply here too (a server others can reach)."""
    from almlight.seed.climate import seed_climate

    settings_env(ALMLIGHT_DEMO_SIGN_IN="false", ALMLIGHT_DEMO_OPEN_ROLE="viewer")
    seed_climate(db)  # the approvals inside still sign with the (random) passwords
    project = db.execute(select(Project).where(Project.key == "NIM")).scalar_one()
    assert project.open_role == "viewer"
    assert len([e for e in _items(db, project, "compliance_evidence") if e.state == "accepted"]) == 11
    anon.post("/auth/login", {"username": "vera", "password": "demo1234"}, expect=(400, 401, 403))


def test_switching_demo_sign_in_off_replaces_the_known_passwords_once(db, anon, app, settings_env):
    """An installation started once with sign-in on keeps the known password unless a later start closes it; the
    closing happens once, not at every start (no new password, no new audit entries)."""
    from conftest import login

    from almlight.modules.audit.models import AuditEntry
    from almlight.modules.identity.models import User
    from almlight.seed.climate import seed_climate
    from almlight.seed.demo import seed_demo

    names = USERNAMES
    seed_demo(db)  # the generic demo users must stay untouched
    seed_climate(db)  # sign-in on: the known password
    assert all(login(app, name, "demo1234") for name in names)

    def hashes():
        db.expire_all()
        return {n: db.execute(select(User.password_hash).where(User.username == n)).scalar() for n in names}

    def changes():
        return db.execute(select(AuditEntry).where(AuditEntry.action == "user.password_changed")).scalars().all()

    known, before = hashes(), len(changes())
    seed_climate(db)  # another start with sign-in on changes nothing
    assert hashes() == known and len(changes()) == before

    settings_env(ALMLIGHT_DEMO_SIGN_IN="false")
    seed_climate(db)  # the project exists: the early return must not skip the rotation
    first = hashes()
    assert len(changes()) == before + len(names)
    for name in names:
        assert first[name] != known[name]
        anon.post("/auth/login", {"username": name, "password": "demo1234"}, expect=(400, 401, 403))
    seed_climate(db)  # a further start does not rotate again and writes nothing
    assert hashes() == first and len(changes()) == before + len(names)
    # only these five users, not the generic demo users
    settings_env(ALMLIGHT_DEMO_SIGN_IN="true")
    assert login(app, "alex", "demo1234") and login(app, "admin", "admin-test-password")
    # turning sign-in back on does not bring the known password back
    seed_climate(db)
    assert hashes() == first
    anon.post("/auth/login", {"username": "vera", "password": "demo1234"}, expect=(400, 401, 403))


def test_an_existing_account_is_never_adopted_by_the_seed(db, admin, make_user, caplog):
    """On an installation where one of the demo user names belongs to someone else, the project is not loaded: no
    role is granted to that account and no password of it is touched."""
    from almlight.core.security import verify_password
    from almlight.modules.identity.models import User
    from almlight.modules.identity.service import create_user
    from almlight.seed.climate import seed_climate

    create_user(db, None, username="vera", display_name="A real colleague", password="a-private-password-1")
    caplog.set_level("WARNING", logger="almlight.seed")
    seed_climate(db)
    assert db.execute(select(Project).where(Project.key == "NIM")).scalar_one_or_none() is None
    assert "not loaded" in caplog.text and "vera" in caplog.text
    # none of the other demo accounts was created either
    for name in USERNAMES:
        exists = db.execute(select(User.id).where(User.username == name)).scalar()
        assert (exists is not None) == (name == "vera"), name
    vera = db.execute(select(User).where(User.username == "vera")).scalar_one()
    assert verify_password(vera.password_hash, "a-private-password-1")
    assert not verify_password(vera.password_hash, "demo1234")


def test_closing_the_sign_in_leaves_a_real_account_with_a_demo_name_alone(db, settings_env):
    """An account that is not a member of NIM, or whose password is not the known one, is not rotated."""
    from almlight.core.security import verify_password
    from almlight.modules.identity.models import User
    from almlight.modules.identity.service import create_user
    from almlight.seed.climate import seed_climate

    settings_env(ALMLIGHT_DEMO_SIGN_IN="false")
    mine = create_user(db, None, username="theo", display_name="Someone else", password="demo1234")  # not a member
    seed_climate(db)  # skipped (the name is taken); the closing step must not touch that account either
    db.expire_all()
    theo = db.execute(select(User).where(User.username == "theo")).scalar_one()
    assert theo.id == mine.id and verify_password(theo.password_hash, "demo1234")
