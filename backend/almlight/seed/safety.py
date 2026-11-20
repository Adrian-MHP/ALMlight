"""Demo dataset for the ``automotive_safety_security`` template: a fictional tailgate module (project ``HLG``).

Loaded on startup when ``ALMLIGHT_DEMO_DATA=true``, next to the generic ``DEMO`` and the climate ``NIM`` projects (it
touches neither and shares no user with them). Idempotent: does nothing if the project exists.
``ALMLIGHT_DEMO_SIGN_IN`` and ``ALMLIGHT_DEMO_OPEN_ROLE`` apply as they do for the other demo projects.

Everything here is invented and says so. Item texts quote no standard and name no clause number; the vehicle, the
supplier and the vulnerability identifier are made up. The records tell one story: a powered liftgate whose hazard
analysis yields four integrity levels, a safety concept down to hardware and software requirements, and a threat
analysis in which five risks cover every risk value; one risk is retained with a claim, one is still to be reduced and
has no goal yet (the visible gap), and one attack path is not rated yet. Safety and security meet in the interaction
links: a damage scenario that causes a hazardous event, a threat that could violate a safety goal, security
requirements that support a safety requirement and one that may conflict with it.

The data tables come first, the mechanics (``_Builder``) below. The order of the build steps matters: links belong to
their source item and a frozen source cannot get new links, so every link is created before the lifecycles run; the
items are created under their document while it is still in work; a document is released last, with two signatures,
and only when everything it contains is released. The cs_risk and cybersecurity-goal ratings are not derived from the
linked items, so the impact level, the attack feasibility and the vector are set explicitly (copies, as the template
says); every other rating (ASIL, impact level of a damage scenario, attack potential and feasibility of an attack path,
risk value, assurance level, vulnerability severity) is computed by the engine and is never sent.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from almlight.core.config import get_settings
from almlight.modules.baselines import service as baselines
from almlight.modules.identity.models import User
from almlight.modules.items import service as items
from almlight.modules.items.models import Item
from almlight.modules.links import service as links
from almlight.modules.projects.models import Project
from almlight.modules.verification import service as verification
from almlight.modules.workflow import engine
from almlight.seed._common import close_demo_sign_in, load_project, log_loaded

HLG_KEY = "HLG"
TEMPLATE_KEY = "automotive_safety_security"

PROJECT_NAME = "Halcyon Liftgate Module (fictional demo)"
DESCRIPTION = (
    "Fictional demo data for the automotive safety and security template: every record of this project is invented. "
    "The vehicle, the supplier and the vulnerability identifier are made up; no standard text is quoted and no clause "
    "is named. The ratings are examples per an invented risk policy, not a statement of compliance. The story: a "
    "powered liftgate with a hazard analysis, a safety concept, a threat analysis and the links where the two "
    "disciplines meet."
)

# --- people (fictional) -------------------------------------------------------------------------------------

USERS = (  # username, display name, role
    ("greta", "Greta - Safety manager (demo)", "manager"),
    ("malik", "Malik - Security manager (demo)", "manager"),
    ("noor", "Noor - Reviewer (demo)", "reviewer"),
    ("emil", "Emil - Engineer (demo)", "contributor"),
)

# --- data tables --------------------------------------------------------------------------------------------
# Every row: ref, title, description, fields, final state. The author is named per table in the build steps.

SPECS = (  # ref, title, doc_kind, final state
    ("spec.item", "Item definition - liftgate module", "item_definition", "released"),
    ("spec.hara", "Hazard analysis and risk assessment report", "hara_report", "released"),
    ("spec.tara", "Threat analysis and risk assessment report", "tara_report", "in_work"),
    ("spec.safety", "Safety case - liftgate module", "safety_case", "in_work"),
    ("spec.cs", "Cybersecurity case - liftgate module", "cybersecurity_case", "in_work"),
)

ITEM = ("itm", "Powered liftgate module", "The module that opens and closes the rear liftgate on command, by key or "
        "hands-free, with pinch protection.",
        {"item_scope": "Control unit, spindle drive, latch and the radio key interface of the liftgate.",
         "operating_modes": "Parked, driving, service.", "development_kind": "modification", "cs_relevant": True,
         "assumptions": "The vehicle network is trusted behind the gateway.",
         "known_limitations": "Manual emergency release is out of scope of this module."})

FUNCTIONS = (  # ref, title, description
    ("fn.move", "Open and close the liftgate", "Drive the liftgate between its end positions and hold it."),
    ("fn.obstacle", "Detect an obstacle while closing", "Stop and reverse the closing movement at an obstacle."),
    ("fn.access", "Authorise opening by key or hands-free", "Accept an opening command only from an authorised key."),
)
ELEMENTS = (  # ref, title, level, discipline, reuse
    ("se.ctrl", "Liftgate control unit", "system", "hardware", "modified"),
    ("se.drive", "Spindle drive module", "module", "mechatronic", "reused"),
    ("se.sw", "Liftgate control software", "module", "software", "modified"),
)
REALIZES = (("se.ctrl", "fn.move"), ("se.ctrl", "fn.access"), ("se.drive", "fn.move"), ("se.sw", "fn.obstacle"))

HAZARDS = (
    # ref, title, malfunction, situation, event, S, E, C, rationale, final state; the ASIL is computed
    ("haz.1", "Unintended opening at speed", "Latch released without a command", "Driving on a motorway",
     "The liftgate swings open at speed; luggage is ejected and following traffic is endangered.", 3, 3, 3,
     "Severe injury of others is possible; the situation is common; the driver can hardly react.", "approved"),
    ("haz.2", "Closing on a person's hand or head", "Closing force is not limited", "Loading the car, a child nearby",
     "The closing liftgate traps a hand or a head.", 2, 4, 2,
     "Injury is serious but rarely life-threatening; loading is frequent; the person can often withdraw.", "approved"),
    ("haz.3", "Open liftgate sinks slowly", "Holding force too low", "Standing, owner under the open liftgate",
     "The open liftgate sinks onto a person who stands under it.", 3, 2, 1,
     "Severe harm is possible; the situation is occasional; the person can step aside in time.", "approved"),
    ("haz.4", "Closing does not stop at a person", "Obstacle detection fails while closing",
     "Automatic closing with a person in the opening", "The liftgate keeps closing against a person in the path.",
     3, 4, 3, "Severe harm is possible; the situation is frequent; the person can hardly avoid it.", "approved"),
    ("haz.5", "Opening movement overshoots", "Position control overshoots the end stop",
     "Opening in a narrow garage", "The liftgate strikes the garage ceiling and a bystander is hit by parts.", 1, 4, 3,
     "Light injury only; the situation is frequent; the bystander cannot react.", "approved"),
    ("haz.6", "Rattling noise during travel", "Latch not fully seated", "Driving on a rough road",
     "A rattling noise annoys the occupants; nobody is harmed.", 0, 4, 3,
     "No injury is possible.", "approved"),
)
HAZARD_RISK_FOR = (("haz.1", "fn.move"), ("haz.2", "fn.obstacle"), ("haz.3", "fn.move"), ("haz.4", "fn.obstacle"),
                   ("haz.5", "fn.move"), ("haz.6", "fn.move"))

GOALS = (  # ref, title, text, asil, safe state, ftti, validation criteria, final state, mitigates
    ("sg.1", "Prevent unintended opening while driving", "The liftgate stays locked while the vehicle is moving.",
     "c", "Liftgate locked", "200 ms", "No opening in the driving test drive.", "approved", ("haz.1",)),
    ("sg.2", "Prevent closing force that harms a person", "A person in the closing path is not trapped.",
     "d", "Drive stopped and reversed", "50 ms", "Pinch force stays below the agreed limit.", "approved",
     ("haz.2", "haz.4")),
    ("sg.3", "Limit the opening movement", "The opening movement stops at the end stop without overshoot.",
     "b", "Drive stopped", "100 ms", "No contact with the test ceiling.", "approved", ("haz.5",)),
)

SAFETY_REQS = (
    # ref, type, title, text, fields, derives from, final state
    ("fsr.1", "functional_safety_requirement", "Keep the latch closed above walking speed",
     "The latch holds the liftgate closed whenever the vehicle speed is above the walking threshold.",
     {"asil": "c", "safe_state": "Liftgate locked", "ftti": "200 ms", "verification_method": "test"}, ("sg.1",),
     "approved"),
    ("fsr.2", "functional_safety_requirement", "Detect an obstacle in the closing path",
     "An obstacle in the closing path is detected and the drive is stopped within the reaction time.",
     {"asil": "d", "safe_state": "Drive stopped", "ftti": "50 ms", "verification_method": "test"}, ("sg.2",),
     "approved"),
    ("fsr.3", "functional_safety_requirement", "Reverse the drive after an obstacle",
     "After an obstacle is detected the drive reverses by a defined distance.",
     {"asil": "d", "safe_state": "Drive reversed", "ftti": "50 ms", "verification_method": "test"}, ("sg.2",),
     "approved"),
    ("fsr.4", "functional_safety_requirement", "Limit the opening speed",
     "The opening speed is limited near the end stop.",
     {"asil": "b", "safe_state": "Drive stopped", "ftti": "100 ms", "verification_method": "analysis"}, ("sg.3",),
     "approved"),
    ("tsr.1", "technical_safety_requirement", "Evaluate the motor current every five milliseconds",
     "The control unit evaluates the motor current every 5 ms and flags a load step as an obstacle.",
     {"asil": "d", "fault_reaction": "Stop the drive and reverse.", "diagnostic_coverage_target": "high",
      "verification_method": "test"}, ("fsr.2",), "approved"),
    ("tsr.2", "technical_safety_requirement", "Command the latch closed on a valid speed signal",
     "The control unit commands the latch closed above the speed threshold; an invalid speed signal counts as moving.",
     {"asil": "c", "fault_reaction": "Keep the latch closed.", "diagnostic_coverage_target": "medium",
      "verification_method": "test"}, ("fsr.1",), "approved"),
    ("tsr.3", "technical_safety_requirement", "Monitor the position sensor plausibility",
     "The position sensor values are compared; the drive is stopped on a mismatch.",
     {"asil": "d", "fault_reaction": "Stop the drive.", "diagnostic_coverage_target": "high",
      "verification_method": "test"}, ("fsr.3", "fsr.4"), "approved"),
    ("hwsr.1", "hardware_safety_requirement", "Redundant current measurement path",
     "The current is measured on two independent paths.",
     {"asil": "d", "spfm_target": 99, "lfm_target": 90, "pmhf_target": 1e-8, "verification_method": "analysis"},
     ("tsr.1",), "approved"),
    ("hwsr.2", "hardware_safety_requirement", "Independent latch driver cut-off",
     "A second switch removes the latch driver supply on a fault.",
     {"asil": "c", "spfm_target": 97, "lfm_target": 80, "verification_method": "analysis"}, ("tsr.2",), "approved"),
    ("swsr.1", "software_safety_requirement", "Obstacle detection in the protected partition",
     "The obstacle detection runs in a partition protected from interference by other software.",
     {"asil": "d", "freedom_from_interference": True, "verification_method": "review"}, ("tsr.1",), "approved"),
    ("swsr.2", "software_safety_requirement", "Plausibility check of the speed signal",
     "The software checks the speed signal for range and rate of change.",
     {"asil": "c", "freedom_from_interference": False, "verification_method": "test"}, ("tsr.2",), "in_review"),
)
MECHANISM = ("sm.1", "Current sense plausibility monitor", "Compares both current paths and stops the drive on a "
             "difference.", {"mechanism_kind": "detection", "diagnostic_coverage": "high", "reaction_time_ms": 20,
                              "fault_reaction": "Stop the drive.", "asil": "d"})
VALIDATION = ("sval.1", "Pinch protection validated on the vehicle", "Validation of the pinch protection goal on a "
              "test vehicle.", {"validation_kind": "system_test", "result": "partly",
                                "acceptance_criteria": "Pinch force below the agreed limit at all test points."})
SOTIF = (
    ("trc.1", "triggering_condition", "Wheeled object under the bumper",
     "A wheeled object moves under the rear bumper and looks like a foot gesture to the kick sensor.",
     {"condition_kind": "environment"}),
    ("fin.1", "functional_insufficiency", "Kick sensor misclassifies a wheeled object",
     "The kick sensor cannot tell a wheeled object from a foot gesture.",
     {"insufficiency_kind": "perception", "known": True}),
)

ASSETS = (  # ref, title, kind, properties, exposure, safety relevant, final state
    ("ast.cmd", "Remote opening command channel", "interface", ["authenticity", "integrity"], "adjacent", True,
     "released"),
    ("ast.sw", "Liftgate control software image", "software", ["integrity", "authenticity"], "local", True,
     "released"),
    ("ast.key", "Digital key credentials", "credential_key", ["confidentiality", "authenticity"], "adjacent", False,
     "released"),
    ("ast.diag", "Diagnostic interface", "interface", ["confidentiality", "authorization"], "physical", False,
     "in_work"),
)
DAMAGES = (  # ref, title, text, ratings (safety, financial, operational, privacy), asset
    ("dmg.1", "Liftgate moves without the owner's intent", "The liftgate opens or closes on a forged command.",
     {"impact_safety": "severe", "impact_financial": "moderate"}, "ast.cmd"),
    ("dmg.2", "Pinch protection disabled by manipulated software",
     "Manipulated software switches the obstacle detection off.",
     {"impact_safety": "severe", "impact_operational": "major"}, "ast.sw"),
    ("dmg.3", "Content stolen through an unauthorised opening",
     "The car is opened and its content is stolen.",
     {"impact_financial": "major", "impact_privacy": "moderate"}, "ast.key"),
    ("dmg.4", "Owner data read from the diagnostic interface", "Stored owner data is read out in a workshop.",
     {"impact_privacy": "moderate"}, "ast.diag"),
)
THREATS = (  # ref, title, text, stride, property, regulation group, asset, damages, final state
    ("thr.1", "Spoofed open command by a relay attack", "An attacker relays the key signal and opens the liftgate.",
     "spoofing", "authenticity", "external_connectivity", "ast.cmd", ("dmg.1", "dmg.3"), "approved"),
    ("thr.2", "Tampered software image through the update process",
     "A manipulated image is installed in a workshop update.",
     "tampering", "integrity", "update_process", "ast.sw", ("dmg.2",), "approved"),
    ("thr.3", "Replay of a captured command", "A recorded opening command is sent again.",
     "spoofing", "authenticity", "communication_channels", "ast.cmd", ("dmg.3",), "approved"),
    ("thr.4", "Read-out of owner data through the diagnostic port",
     "An unauthorised workshop tool reads stored data.",
     "information_disclosure", "confidentiality", "data_and_code", "ast.diag", ("dmg.4",), "approved"),
    ("thr.5", "Extraction of key material from the controller", "The controller is opened and its key storage read.",
     "information_disclosure", "confidentiality", "hardening_gaps", "ast.key", ("dmg.3",), "in_review"),
)
ATTACKS = (  # ref, title, text, five factors, vector, threat, final state
    ("atk.1", "Relay the key signal between key and vehicle", "Two radio devices extend the range of the key.",
     {"elapsed_time": "t2", "expertise": "layman", "knowledge": "public", "window": "unlimited",
      "equipment": "standard"}, "adjacent", "thr.1", "approved"),
    ("atk.2", "Install a manipulated image with a workshop tool", "The image is modified and installed.",
     {"elapsed_time": "t2", "expertise": "proficient", "knowledge": "restricted", "window": "easy",
      "equipment": "specialized"}, "local", "thr.2", "approved"),
    ("atk.3", "Record and replay an opening command", "A command is recorded near the car and replayed.",
     {"elapsed_time": "t5", "expertise": "expert", "knowledge": "confidential", "window": "easy",
      "equipment": "specialized"}, "adjacent", "thr.3", "approved"),
    ("atk.4", "Connect a tool to the diagnostic port", "A tool is connected and reads stored data; not rated yet.",
     {"elapsed_time": "t2", "expertise": "proficient", "knowledge": "restricted", "window": "easy"},
     "physical", "thr.4", "draft"),
    ("atk.5", "Open the controller and read the key storage", "The controller is opened and read with lab equipment.",
     {"elapsed_time": "t5", "expertise": "multiple_experts", "knowledge": "strictly_confidential",
      "window": "difficult", "equipment": "specialized"}, "physical", "thr.5", "in_review"),
)
CS_RISKS = (
    # ref, title, approach, impact copy, feasibility copy, residual feasibility, treatment, rationale, threat, damage,
    # attack path, final state. The risk values are computed from the table; see test_safety_seed.
    ("crk.1", "Risk of a spoofed open command", "attack_potential", "severe", "high", "medium", "reduce",
     "Authenticate every command with a challenge and response.", "thr.1", "dmg.1", "atk.1", "mitigated"),
    ("crk.2", "Risk of a tampered software image", "attack_potential", "severe", "medium", "low", "reduce",
     "Verify the signature of every image before it is installed.", "thr.2", "dmg.2", "atk.2", "mitigated"),
    ("crk.3", "Risk of a replayed command", "attack_potential", "major", "low", "low", "retain",
     "The remaining risk is accepted: a rolling counter makes a replay unlikely and the damage stays bounded.",
     "thr.3", "dmg.3", "atk.3", "accepted"),
    ("crk.4", "Risk of an owner data read-out", "attack_vector", "moderate", "high", None, "reduce",
     "To be reduced; the feasibility is taken from the attack vector until the path is rated. No goal yet.",
     "thr.4", "dmg.4", "atk.4", "open"),
    ("crk.5", "Risk of a key extraction from the controller", "attack_potential", "major", "very_low", "very_low",
     "avoid", "A protected key store in the design removes the benefit of the extraction.", "thr.5", "dmg.3", "atk.5",
     "mitigated"),
)
CS_GOALS = (  # ref, title, text, impact copy, vector copy, addresses, final state
    ("csg.1", "Only authorised keys open the liftgate", "A command is accepted only from an authorised key.",
     "severe", "adjacent", "crk.1", "approved"),
    ("csg.2", "Only authentic software runs on the controller", "Only a signed image is installed and started.",
     "severe", "local", "crk.2", "in_review"),
)
CLAIM = ("csc.1", "Replay risk retained after the rolling counter", "The risk of a replay is retained because a "
         "counter value is never accepted twice.", {"claim_kind": "retain", "monitoring_needed": True,
                                                    "rationale": "A replay needs the counter window to be open."},
         "crk.3", "approved")
# the level copied onto a requirement is the one of the goal it derives from (looked up in the template's table, so a
# recalibrated table needs no change here); the claim has no level of its own: its requirement takes the level of the
# risk it retains (impact "major", vector "adjacent")
CLAIM_RATING = ("major", "adjacent")
CS_REQS = (  # ref, title, text, kind, derives from, final state
    ("csr.1", "Challenge and response for every command", "Every opening command carries a response to a fresh "
     "challenge.", "prevent", "csg.1", "approved"),
    ("csr.2", "Lock out after repeated failed attempts", "Repeated failed attempts raise an event and lock the "
     "channel for a time.", "detect", "csg.1", "approved"),
    ("csr.3", "Verify the image signature before start", "The signature of the software image is verified before "
     "every start.", "prevent", "csg.2", "in_review"),
    ("csr.4", "Reject a repeated counter value", "A command with a counter value that was used is rejected.",
     "prevent", "csc.1", "approved"),
)
CONTROLS = (  # ref, title, kind, status, satisfies, addresses, final state
    ("ctl.1", "Challenge-response module in the key transceiver", "technical", "implemented", ("csr.1", "csr.2"),
     "crk.1", "released"),
    ("ctl.2", "Signed update check in the boot loader", "technical", "planned", ("csr.3",), "crk.2", "frozen"),
    ("ctl.3", "Rolling counter window", "technical", "implemented", ("csr.4",), "crk.3", "in_work"),
)
VULNERABILITY = ("vul.1", "Outdated crypto library with a known flaw", "A library used by the key transceiver has a "
                 "weakness in its random number generator.",
                 {"cve_id": "CVE-2099-00001", "weakness_id": "CWE-338", "cvss_base": 7.5, "triage": "exploitable",
                  "vuln_treatment": "fix", "source": "Software bill of materials review (fictional)"})
SBOM = ("sbom.1", "Crypto library (fictional)", {"version": "2.4.1", "supplier": "Example Supplier (fictional)",
                                                 "license": "Example licence",
                                                 "purl": "pkg:generic/example-crypto@2.4.1"})

TESTS = (
    # ref, title, fields, verifies
    ("tc.1", "Obstacle detection stops the drive in time", {"safety_level": "technical", "test_level": "system"},
     ("tsr.1", "fsr.2")),
    ("tc.2", "Latch stays closed above walking speed", {"safety_level": "functional", "test_level": "system"},
     ("fsr.1", "tsr.2")),
    ("tc.3", "Pinch protection on the vehicle", {"safety_level": "validation", "test_level": "validation"},
     ("fsr.3", "tsr.3")),
    ("tc.4", "Fuzzing of the key transceiver interface", {"test_kind": "fuzzing", "test_level": "integration"},
     ("csr.1",)),
    ("tc.5", "Penetration test of the update path", {"test_kind": "penetration", "test_level": "system"},
     ("csr.3", "csg.2")),
    ("tc.6", "Replay attempt on the command channel", {"test_kind": "penetration", "test_level": "system"},
     ("csr.4", "csr.2")),
)
RUN = ("Verification run - release candidate 1", "Test bench (demo)", "Sample RC1 (fictional)",
       (("tc.1", "passed", 12), ("tc.2", "passed", 8), ("tc.3", "failed", 25), ("tc.4", "passed", 90),
        ("tc.5", "not_run", 0), ("tc.6", "not_run", 0)))

# the interaction links: (source, target, attributes)
SAFETY_IMPACT = (("dmg.1", "haz.1"), ("dmg.2", "haz.4"), ("dmg.2", "haz.2"))
COULD_VIOLATE = (("thr.1", "sg.1"), ("thr.2", "sg.2"), ("thr.3", "sg.1"))
INTERACTIONS = (
    ("csr.1", "fsr.1", {"interaction": "supports", "resolution": "A forged command cannot release the latch."}),
    ("csg.1", "sg.1", {"interaction": "supports"}),
    ("csr.3", "fsr.2", {"interaction": "may_conflict",
                        "resolution": "The signature check delays the start; the obstacle detection must be "
                                      "ready first. Decision pending: verify once at install and cache the result."}),
    ("csg.2", "sg.2", {"interaction": "needs_review"}),
    ("csr.4", "tsr.2", {"interaction": "supports"}),
)

# --- helpers ------------------------------------------------------------------------------------------------

# the real transitions towards a state, per workflow (approvals are voted by other people with a signature)
_REVIEWED = {"in_review": ("submit",), "approved": ("submit", "approve")}
_MATURITY = {"frozen": ("freeze",), "released": ("freeze", "release")}
PATHS = {
    "requirement": _REVIEWED, "analysis": _REVIEWED, "element": _MATURITY, "assessed_document": _MATURITY,
    "risk": {"mitigated": ("mitigate",), "accepted": ("accept",)},
    "test_case": {"ready": ("mark_ready",)},
}


class _Builder:
    def __init__(self, db: Session, project: Project, users: dict[str, User], password: str) -> None:
        self.db, self.project, self.u, self.password = db, project, users, password
        self.ref: dict[str, Item] = {}  # short id -> item
        self.final: dict[str, tuple[str, str]] = {}  # short id -> (final state, author)

    # --- primitives ---------------------------------------------------------------------------------------------
    def new(self, type_key: str, title: str, *, by: str, ref: str, state: str | None = None,
            parent: str | None = None, **kw: Any) -> Item:
        item = items.create_item(self.db, self.project, self.u[by], type_key=type_key, title=title,
                                 parent=self.ref[parent] if parent else None, **kw)
        self.ref[ref] = item
        if state:
            self.final[ref] = (state, by)
        return item

    def link(self, type_key: str, source: str, target: str, *, by: str, **kw: Any) -> None:
        links.create_link(self.db, self.project, self.u[by], type_key=type_key, source=self.ref[source],
                          target=self.ref[target], **kw)

    def advance(self, item: Item, state: str, by: str, approvers: tuple[str, ...] | None = None) -> None:
        """Run the real transitions towards ``state``; approvals are voted by other people with the password."""
        approvers = approvers or (("noor",) if by != "noor" else ("greta",))
        workflow = self.project.model.workflow_for(item.type_key)
        for key in PATHS.get(workflow.key, {}).get(state, ()) if workflow else ():
            result = engine.execute_transition(self.db, self.project, self.u[by], item, key)
            if result["status"] == "approval_requested":
                request = engine.pending_request(self.db, item)
                for voter in approvers:
                    outcome = engine.vote(self.db, self.project, self.u[voter], request, decision="approve",
                                          password=self.password)
                    if outcome["status"] != "pending":
                        break
        if workflow and item.state != state:
            raise RuntimeError(f"{item.key} is in {item.state}, not in {state}")

    # --- build steps (the order matters, see the module docstring) -------------------------------------------------
    def documents(self) -> None:
        for ref, title, kind, state in SPECS:
            self.new("specification", title, by="emil", ref=ref, fields={"doc_kind": kind})
            self.final[ref] = (state, "emil")

    def architecture(self) -> None:
        ref, title, text, fields = ITEM
        self.new("item", title, by="greta", ref=ref, parent="spec.item", description=text, fields=fields,
                 state="released")
        for fref, ftitle, ftext in FUNCTIONS:
            self.new("function", ftitle, by="greta", ref=fref, parent="spec.item", description=ftext,
                     state="released")
        for eref, etitle, level, discipline, reuse in ELEMENTS:
            self.new("system_element", etitle, by="emil", ref=eref, parent="spec.item",
                     fields={"level": level, "discipline": discipline, "reuse_strategy": reuse,
                             "perspective": "logical" if discipline == "software" else "physical",
                             "safety_related": True}, state="released")

    def hazard_analysis(self) -> None:
        for ref, title, mal, situation, event, s, e, c, why, state in HAZARDS:
            self.new("hazard", title, by="greta", ref=ref, parent="spec.hara", state=state,
                     fields={"malfunction": mal, "operational_situation": situation, "hazardous_event": event,
                             "s": s, "e": e, "c": c, "s_rationale": why})
        for ref, title, text, asil, safe, ftti, criteria, state, _ in GOALS:
            self.new("safety_goal", title, by="greta", ref=ref, parent="spec.hara", description=text, state=state,
                     fields={"asil": asil, "safe_state": safe, "ftti": ftti, "validation_criteria": criteria})

    def safety_concept(self) -> None:
        for ref, type_key, title, text, fields, _, state in SAFETY_REQS:
            self.new(type_key, title, by="emil", ref=ref, parent="spec.safety", description=text, fields=fields,
                     state=state)
        ref, title, text, fields = MECHANISM
        self.new("safety_mechanism", title, by="emil", ref=ref, parent="spec.safety", description=text, fields=fields,
                 state="approved")
        ref, title, text, fields = VALIDATION
        self.new("safety_validation", title, by="greta", ref=ref, parent="spec.safety", description=text,
                 fields=fields, state="in_review")
        for ref, type_key, title, text, fields in SOTIF:
            self.new(type_key, title, by="greta", ref=ref, parent="spec.safety", description=text, fields=fields,
                     state="draft" if type_key == "triggering_condition" else "in_review")

    def threat_analysis(self) -> None:
        for ref, title, kind, props, exposure, safety, state in ASSETS:
            self.new("asset", title, by="malik", ref=ref, parent="spec.tara", state=state,
                     fields={"asset_kind": kind, "cs_properties": props, "exposure": exposure,
                             "safety_relevant": safety})
        for ref, title, text, ratings, _ in DAMAGES:
            self.new("damage_scenario", title, by="malik", ref=ref, parent="spec.tara", description=text,
                     fields=dict(ratings), state="approved")
        for ref, title, text, stride, prop, group, _, _, state in THREATS:
            self.new("threat_scenario", title, by="malik", ref=ref, parent="spec.tara", description=text, state=state,
                     fields={"stride": stride, "violated_property": prop, "unece_category": group})
        for ref, title, text, factors, vector, _, state in ATTACKS:
            self.new("attack_path", title, by="malik", ref=ref, parent="spec.tara", description=text, state=state,
                     fields={**factors, "attack_vector": vector})
        for ref, title, approach, impact, feasibility, residual, treatment, why, *_rest, state in CS_RISKS:
            fields = {"rating_approach": approach, "impact_level": impact, "attack_feasibility": feasibility,
                      "treatment": treatment, "treatment_rationale": why}
            if residual:
                fields["residual_feasibility"] = residual
            self.new("cs_risk", title, by="malik", ref=ref, parent="spec.tara", fields=fields, state=state)

    def cybersecurity_concept(self) -> None:
        for ref, title, text, impact, vector, _, state in CS_GOALS:
            self.new("cybersecurity_goal", title, by="malik", ref=ref, parent="spec.cs", description=text,
                     fields={"goal_text": text, "impact_level": impact, "attack_vector": vector}, state=state)
        ref, title, text, fields, _, state = CLAIM
        self.new("cybersecurity_claim", title, by="malik", ref=ref, parent="spec.cs", description=text, fields=fields,
                 state=state)
        table = self.project.model.item_type("cybersecurity_goal").field("cal").matrix.table
        ratings = {g[0]: (g[3], g[4]) for g in CS_GOALS} | {CLAIM[0]: CLAIM_RATING}
        for ref, title, text, kind, derives, state in CS_REQS:
            impact, vector = ratings[derives]
            self.new("cybersecurity_requirement", title, by="emil", ref=ref, parent="spec.cs", description=text,
                     fields={"cal": table[impact][vector], "requirement_kind": kind,
                             "verification_method": "test"}, state=state)
        for ref, title, kind, status, _, _, state in CONTROLS:
            self.new("cybersecurity_control", title, by="emil", ref=ref, parent="spec.cs",
                     fields={"control_kind": kind, "status": status}, state=state)
        ref, title, text, fields = VULNERABILITY
        self.new("vulnerability", title, by="malik", ref=ref, description=text, fields=fields)
        ref, title, fields = SBOM
        self.new("sbom_component", title, by="malik", ref=ref, fields=fields)

    def tests(self) -> None:
        for ref, title, fields, _ in TESTS:
            self.new("test_case", title, by="emil", ref=ref, fields=dict(fields), state="ready")

    def links(self) -> None:
        """Every link, before any lifecycle runs (a frozen source takes no new link)."""
        for ref in ("ast.cmd", "ast.sw", "ast.key", "ast.diag", "fn.move", "fn.obstacle", "fn.access", "se.ctrl",
                    "se.drive", "se.sw"):
            self.link("belongs_to_item", ref, "itm", by="emil")
        for source, target in REALIZES:
            self.link("realizes", source, target, by="emil")
        for source, target in HAZARD_RISK_FOR:
            self.link("risk_for", source, target, by="greta")
        for ref, *_unused, mitigates in GOALS:
            for hazard in mitigates:
                self.link("mitigated_by", hazard, ref, by="greta")
        self.link("mitigated_by", "haz.4", "sm.1", by="greta")
        for ref, *_unused, derives, _state in SAFETY_REQS:
            for target in derives:
                self.link("derives_from", ref, target, by="emil")
        for source, target in (("se.ctrl", "hwsr.1"), ("se.ctrl", "hwsr.2"), ("se.sw", "swsr.1"), ("se.sw", "swsr.2"),
                               ("se.drive", "tsr.3"), ("sm.1", "tsr.1")):
            self.link("satisfies", source, target, by="emil")
        self.link("validates", "sval.1", "sg.2", by="greta")
        self.link("triggers", "trc.1", "fin.1", by="greta")
        self.link("leads_to_hazard", "fin.1", "haz.1", by="greta")
        for ref, *_unused, asset in DAMAGES:
            self.link("concerns_asset", ref, asset, by="malik")
        for ref, _t, _x, _s, _p, _g, asset, damages, _st in THREATS:
            self.link("threatens", ref, asset, by="malik")
            for damage in damages:
                self.link("leads_to", ref, damage, by="malik")
        for ref, *_unused, threat, _state in ATTACKS:
            self.link("realizes_threat", ref, threat, by="malik")
        for ref, *_unused, threat, damage, path, _state in CS_RISKS:
            self.link("assesses", ref, threat, by="malik")
            self.link("rated_for", ref, damage, by="malik")
            self.link("feasibility_from", ref, path, by="malik")
        for ref, *_unused, addresses, _state in CS_GOALS:
            self.link("addresses", ref, addresses, by="malik")
        self.link("addresses", CLAIM[0], CLAIM[4], by="malik")
        for ref, *_unused, derives, _state in CS_REQS:
            self.link("derives_from", ref, derives, by="emil")
        for ref, _t, _k, _s, satisfies, addresses, _state in CONTROLS:
            for target in satisfies:
                self.link("satisfies", ref, target, by="emil")
            self.link("addresses", ref, addresses, by="emil")
        self.link("affects_component", VULNERABILITY[0], SBOM[0], by="malik")
        self.link("mitigated_by", VULNERABILITY[0], "ctl.1", by="malik")
        for ref, _title, _fields, verifies in TESTS:
            for target in verifies:
                self.link("verifies", ref, target, by="emil")
        for source, target in SAFETY_IMPACT:
            self.link("safety_impact_on", source, target, by="malik")
        for source, target in COULD_VIOLATE:
            self.link("could_violate", source, target, by="malik")
        for source, target, attributes in INTERACTIONS:
            self.link("interacts_with", source, target, by="malik", attributes=attributes)

    def lifecycles(self) -> None:
        """Bring every item to its intended state through the real transitions; the documents come last."""
        for ref, (state, by) in self.final.items():
            if not ref.startswith("spec."):
                self.advance(self.ref[ref], state, "noor" if state == "ready" else by)
        for ref, *_unused, state in SPECS:
            self.advance(self.ref[ref], state, "emil", ("noor", "greta"))

    def run(self) -> None:
        title, environment, sample, cases = RUN
        emil = self.u["emil"]
        run = self.new("test_run", title, by="emil", ref="run.1",
                       fields={"environment": environment, "build": sample, "run_kind": "release"})
        verification.add_test_cases(self.db, self.project, emil, run, [self.ref[t] for t, _, _ in cases])
        engine.execute_transition(self.db, self.project, emil, run, "start")
        outcome = {self.ref[t].id: (result, minutes) for t, result, minutes in cases}
        for record, tc in verification.records_of(self.db, run):
            result, minutes = outcome[tc.id]
            if result == "not_run":
                continue
            note = "The reversal distance is below the agreed value" if result == "failed" else None
            verification.set_result(self.db, self.project, emil, run, record.id, result=result,
                                    duration_ms=minutes * 60_000, comment=note)


def seed_safety(db: Session) -> None:
    settings = get_settings()
    if not settings.demo_sign_in:
        close_demo_sign_in(db, HLG_KEY, [n for n, _, _ in USERS])  # before the early return below
    # the password is also used for the electronic signatures of the approvals below
    loaded = load_project(db, settings, label="Safety demo project", key=HLG_KEY, name=PROJECT_NAME,
                          template_key=TEMPLATE_KEY, description=DESCRIPTION, users=USERS)
    if loaded is None:
        return
    project, users, password = loaded

    b = _Builder(db, project, users, password)
    b.documents()
    b.architecture()
    b.hazard_analysis()
    b.safety_concept()
    b.threat_analysis()
    b.cybersecurity_concept()
    b.tests()
    b.links()
    b.lifecycles()
    b.run()
    baselines.create_baseline(db, project, users["noor"], name="Safety and security state RC1 (fictional)",
                              description="Hazard analysis, safety concept, threat analysis and their links")
    db.commit()
    log_loaded(settings, "Safety demo project", HLG_KEY, [n for n, _, _ in USERS])
