"""Verification: test runs and records, CI result import, verification status, coverage and maturity.

Verification status of a requirement or element (from its incoming ``verifies`` links):
  * ``passed``  — every verifying test case passed in its latest execution, on its current version,
                  and no verifies-link is suspect
  * ``retest``  — results exist but are outdated (test case changed, or the verified item changed)
  * ``failed``  — at least one latest result failed or is blocked
  * ``not_run`` — test cases exist but have never been executed
  * ``none``    — no test case verifies the item
"""

from __future__ import annotations

import re
import uuid
from collections import defaultdict, deque
from datetime import UTC
from typing import Any
from xml.etree import ElementTree as ET

from defusedxml import ElementTree as SafeET
from sqlalchemy import select
from sqlalchemy.orm import Session

from almlight.core.db import utcnow
from almlight.core.errors import Conflict, NotFound, ValidationFailed
from almlight.modules.audit import service as audit
from almlight.modules.identity.models import User
from almlight.modules.items import service as items_svc
from almlight.modules.items.fields import normalize_fields
from almlight.modules.items.lifecycle import ensure_editable, state_def
from almlight.modules.items.models import Item
from almlight.modules.links.models import Link
from almlight.modules.projects.models import Project
from almlight.modules.verification.models import RESULTS, TestRecord
from almlight.modules.workflow.models import WorkflowEvent


def _verification_link_types(project: Project) -> list[str]:
    key = project.model.semantics.verifies_link
    return [key] if project.model.link_type(key) else []


def records_of(db: Session, run: Item) -> list[tuple[TestRecord, Item]]:
    rows = db.execute(
        select(TestRecord, Item).join(Item, Item.id == TestRecord.test_case_id)
        .where(TestRecord.run_id == run.id).order_by(Item.seq)
    ).all()
    return [(r, tc) for r, tc in rows]


def add_test_cases(db: Session, project: Project, actor: User, run: Item, test_cases: list[Item]) -> int:
    ensure_editable(project, run)
    existing = {r.test_case_id for r, _ in records_of(db, run)}
    added = 0
    for tc in test_cases:
        if tc.id in existing:
            continue
        if tc.type_key not in project.model.semantics.test_case_types:
            raise ValidationFailed(f"{tc.key} is not a test case")
        db.add(TestRecord(run_id=run.id, test_case_id=tc.id, test_case_version_no=tc.version_no,
                          test_case_revision=tc.revision, result="not_run"))
        added += 1
    if added:
        audit.record(db, actor=actor, action="testrun.cases_added", entity_type="item", entity_id=run.id,
                     project_id=project.id, summary=f"Added {added} test case(s) to {run.key}",
                     related_ids=[run.id, *[tc.id for tc in test_cases]])
    return added


def steps_of(db: Session, project: Project, record: TestRecord, tc: Item) -> list[dict[str, str]]:
    """Steps of the executed test case version (or of the current version before the first execution)."""
    key = project.model.semantics.test_steps_field
    if record.executed_at is None:
        return list(tc.fields.get(key) or [])
    from almlight.modules.items.models import ItemVersion

    fields = db.execute(select(ItemVersion.fields).where(
        ItemVersion.item_id == tc.id, ItemVersion.version_no == record.test_case_version_no)).scalar()
    return list((fields or {}).get(key) or [])


def derive_result(step_results: list[dict[str, Any]]) -> str:
    results = [s.get("result", "not_run") for s in step_results]
    if any(r == "failed" for r in results):
        return "failed"
    if any(r == "blocked" for r in results):
        return "blocked"
    if results and all(r in ("passed", "skipped") for r in results) and "passed" in results:
        return "passed"
    if results and all(r == "skipped" for r in results):
        return "skipped"
    return "not_run"


def _clean_steps(step_results: list[dict[str, Any]], count: int) -> list[dict[str, Any]]:
    out = []
    for i in range(count):
        s = step_results[i] if i < len(step_results) and isinstance(step_results[i], dict) else {}
        r = s.get("result") or "not_run"
        if r not in RESULTS:
            raise ValidationFailed(f"step {i + 1}: result must be one of {RESULTS}")
        out.append({"result": r, "actual": str(s.get("actual") or "")[:5000],
                    "comment": str(s.get("comment") or "")[:2000]})
    return out


def set_result(
    db: Session, project: Project, actor: User | None, run: Item, record_id: uuid.UUID, *, result: str | None,
    comment: str | None = None, duration_ms: int | None = None, defect: Item | None = None,
    step_results: list[dict[str, Any]] | None = None,
) -> TestRecord:
    ensure_editable(project, run)
    record = db.get(TestRecord, record_id)
    if record is None or record.run_id != run.id:
        raise NotFound("Test record not found")
    tc = db.get(Item, record.test_case_id)
    assert tc is not None
    if step_results is not None:
        current_steps = list(tc.fields.get(project.model.semantics.test_steps_field) or [])
        record.step_results = _clean_steps(step_results, len(current_steps))
        if not result or result == "auto":
            result = derive_result(record.step_results)
    if result not in RESULTS:
        raise ValidationFailed(f"result must be one of {RESULTS}")
    record.result = result
    record.comment = comment
    record.duration_ms = duration_ms
    record.defect_id = defect.id if defect else None
    record.test_case_version_no = tc.version_no
    record.test_case_revision = tc.revision
    record.executed_by = actor.id if actor else None
    record.executed_at = utcnow() if result != "not_run" else None
    audit.record(db, actor=actor, action="testrun.result", entity_type="item", entity_id=run.id,
                 project_id=project.id, summary=f"{run.key}: {tc.key} {tc.version_label} -> {result}",
                 details={"comment": comment, "steps": record.step_results}, related_ids=[run.id, tc.id])
    return record


def raise_defect(db: Session, project: Project, actor: User, run: Item, record_id: uuid.UUID, *,
                 title: str | None = None, description: str | None = None, step: int | None = None) -> Item:
    """Create a problem report for a failed test record and link it (Polarion/Teamcenter "create defect")."""
    record = db.get(TestRecord, record_id)
    if record is None or record.run_id != run.id:
        raise NotFound("Test record not found")
    tc = db.get(Item, record.test_case_id)
    if record.defect_id is not None:
        existing = db.get(Item, record.defect_id)
        if existing is not None and existing.deleted_at is None:
            raise Conflict(f"{tc.key} in {run.key} already has defect {existing.key}", {"defect": existing.key})
    defect_type = project.model.semantics.defect_type
    if not defect_type or project.model.item_type(defect_type) is None:
        raise ValidationFailed("The information model has no defect (problem report) type")
    steps = steps_of(db, project, record, tc)
    lines = [f"Found in test run {run.key} executing {tc.key} {tc.version_label}: {tc.title}."]
    if step is not None and 0 < step <= len(steps):
        st = steps[step - 1]
        actual = ((record.step_results or [{}] * step)[step - 1] or {}).get("actual", "")
        lines += [f"Step {step}: {st.get('step', '')}", f"Expected: {st.get('expected', '')}",
                  f"Actual: {actual or '—'}"]
    if description:
        lines.append(description)
    t = project.model.item_type(defect_type)
    fields = {}
    if t.field("found_in"):
        fields["found_in"] = run.key
    defect = items_svc.create_item(db, project, actor, type_key=defect_type,
                                   title=title or f"{tc.key} failed in {run.key}" + (f" (step {step})" if step else ""),
                                   description="\n\n".join(lines), fields=fields)
    from almlight.modules.links import service as links_svc

    for lt in ("relates_to",):
        if project.model.link_type(lt) and project.model.link_type(lt).allows(defect.type_key, tc.type_key):
            links_svc.create_link(db, project, actor, type_key=lt, source=defect, target=tc)
    record.defect_id = defect.id
    return defect


# --- CI import ------------------------------------------------------------------------------

_KEY_IN_NAME = re.compile(r"(?<![A-Za-z0-9])([A-Z][A-Z0-9]{0,7}-\d+)(?![0-9])")
# When several JUnit cases map to one test case the most severe one wins ("not run" carries no verdict at all);
# for equal results the first one is kept.
_SEVERITY = {"not_run": 0, "passed": 1, "skipped": 2, "blocked": 3, "failed": 4}
_MAX_MESSAGE = 2000  # imported failure / skip messages: protects against huge foreign stack traces
_MAX_DURATION_MS = 2**31 - 1  # test_records.duration_ms is a 32-bit integer
_MAX_PROPERTY = 200  # longer property values are not adopted (never truncated)
_MAX_UNMATCHED = 1000  # entries returned to the caller (the audit entry keeps 200)
_MAX_NAME = 200  # characters of one reported unmatched / ambiguous entry


def _suite_properties(root: Any) -> dict[str, str]:
    """``<property>`` values of ``<testsuites>`` and its first ``<testsuite>`` (the latter wins)."""
    suite = root if root.tag == "testsuite" else root.find("testsuite")
    found: dict[str, str] = {}
    for node in (root, suite):
        if node is None:
            continue
        for prop in node.findall("properties/property"):
            value = (prop.get("value") if prop.get("value") is not None else prop.text) or ""
            if prop.get("name") and value.strip():
                found[prop.get("name")] = value.strip()
    return found


def _is_variant(db: Session, project: Project, key: str) -> bool:
    from almlight.modules.variants.service import _types_with_field  # local: variants is a sibling module

    types = _types_with_field(project, "selection")
    return bool(types) and db.execute(
        select(Item.id).where(Item.project_id == project.id, Item.key == key, Item.type_key.in_(types),
                              Item.deleted_at.is_(None)).limit(1)).first() is not None


def _adopted_properties(db: Session, project: Project, root: Any) -> dict[str, str]:
    """Run fields taken from the file's ``<properties>``, never anything that could fail the import.

    Only fields that the test run type defines and whose value validates are adopted. ``variant`` is adopted only from
    files exported by this application (they carry the ``run`` property) and only if it is the key of a variant of
    this project: a foreign CI file's "variant" is not a variant key and would hide the run from the variant views.
    """
    props = _suite_properties(root)
    run_type = project.model.item_type(project.model.semantics.test_run_type)
    out: dict[str, str] = {}
    for key in ("build", "environment", "variant"):
        if key not in props or run_type is None or run_type.field(key) is None:
            continue
        if len(props[key]) > _MAX_PROPERTY:
            continue
        if key == "variant" and ("run" not in props or not _is_variant(db, project, props[key])):
            continue
        try:
            normalize_fields(db, [run_type.field(key)], {key: props[key]})
        except ValidationFailed:
            continue
        out[key] = props[key]
    return out


class _CaseIndex:
    """How a JUnit ``classname`` / ``name`` pair is resolved to a test case — the one rule shared by import and export.

    Built from the live test cases of the project's test case types. Automation ids are kept as stored (exact tier)
    and without surrounding blanks (stripped tier; every write path strips, only the archive restore can store a padded
    id). An id used twice within a tier is ambiguous and matches nothing. Resolution order: ``classname.name``
    (an ambiguous qualified id never falls back to the bare name), then ``name``, then the first item key found in
    ``name`` or else in ``classname``. Attribute values are compared without surrounding blanks.
    """

    def __init__(self, tcs: list[Item]) -> None:
        self.exact: dict[str, Item] = {}
        self.stripped: dict[str, Item] = {}
        self.dup_exact: set[str] = set()
        self.dup_stripped: set[str] = set()
        for tc in tcs:
            raw = str(tc.fields.get("automation_id") or "")
            auto = raw.strip()
            if not auto:
                continue
            if raw == auto:
                if auto in self.exact:
                    self.dup_exact.add(auto)
                self.exact[auto] = tc
            if auto in self.stripped:
                self.dup_stripped.add(auto)
            self.stripped[auto] = tc
        self.by_key = {tc.key: tc for tc in tcs}

    @classmethod
    def load(cls, db: Session, project: Project) -> _CaseIndex:
        types = project.model.semantics.test_case_types
        tcs = db.execute(select(Item).where(Item.project_id == project.id, Item.type_key.in_(types),
                                            Item.deleted_at.is_(None))).scalars().all()
        return cls(list(tcs))

    def _lookup(self, candidate: str) -> tuple[Item | None, bool]:
        """The test case with this automation id (an exact match beats a stripped one); True if it is ambiguous."""
        for table, dups in ((self.exact, self.dup_exact), (self.stripped, self.dup_stripped)):
            if candidate in dups:
                return None, True
            if candidate in table:
                return table[candidate], False
        return None, False

    def resolve(self, classname: str | None, name: str | None) -> tuple[Item | None, str | None]:
        """``(test case, None)``, or ``(None, ambiguous id)`` / ``(None, None)`` if nothing matches."""
        name, classname = (name or "").strip(), (classname or "").strip()
        qualified = f"{classname}.{name}" if classname else None
        amb_id = None
        tc = None
        if qualified:
            tc, ambiguous_hit = self._lookup(qualified)
            amb_id = qualified if ambiguous_hit else None
        if tc is None and amb_id is None:
            tc, ambiguous_hit = self._lookup(name)
            amb_id = name if ambiguous_hit else None
        if tc is None:
            m = _KEY_IN_NAME.search(name) or _KEY_IN_NAME.search(classname)  # the first key only, never a later one
            tc = self.by_key.get(m.group(1)) if m else None
        return (tc, None) if tc is not None else (None, amb_id)


def import_junit(
    db: Session, project: Project, actor: User | None, xml: bytes, *, title: str | None = None,
    environment: str | None = None, build: str | None = None, variant: str | None = None,
) -> dict[str, Any]:
    """Create a test run from JUnit XML (the de-facto CI result format).

    Test cases are matched by their ``automation_id`` field (``classname.name`` or ``name``, compared without
    surrounding blanks) or by an item key contained in the test name, e.g. ``test_TC-12_pressure_range``.

    Attribute values are compared without surrounding blanks. An automation id used by several test cases is
    ambiguous and ignored for matching: such a result goes to the key in the name, or ends up unmatched (it never
    falls back to a shorter id). A case without ``time`` has an unknown duration (None).

    ``build``, ``environment`` and ``variant`` default to the suite's ``<properties>`` where the run type has the
    field and the value is valid (see :func:`_adopted_properties`); explicit arguments win.
    Result mapping: ``<failure>`` / plain ``<error>`` -> failed, ``<error type="blocked">`` -> blocked,
    ``<skipped type="not_run">`` -> a not-run record (no verdict, like a case that was added but not executed),
    other ``<skipped>`` -> skipped (its message is the comment), otherwise passed. Messages are capped at 2000
    characters. Several cases for one test case: failed > blocked > skipped > passed > not run.
    """
    try:
        root = SafeET.fromstring(xml)
    except Exception as exc:  # noqa: BLE001
        raise ValidationFailed(f"Not a valid JUnit XML file: {exc}") from None
    cases = list(root.iter("testcase"))
    if not cases:
        raise ValidationFailed("The JUnit file contains no <testcase> elements")
    sem = project.model.semantics
    if not sem.test_run_type or project.model.item_type(sem.test_run_type) is None:
        raise ValidationFailed("This project has no test run item type")
    adopted = _adopted_properties(db, project, root)
    environment = environment or adopted.get("environment")
    variant = variant or adopted.get("variant")
    build = build or adopted.get("build")
    index = _CaseIndex.load(db, project)

    run = items_svc.create_item(
        db, project, actor, type_key=sem.test_run_type,
        title=title or f"CI run {build or utcnow().strftime('%Y-%m-%d %H:%M')}",
        fields={k: v for k, v in {"environment": environment, "build": build, "variant": variant}.items() if v},
        change_note="Imported from JUnit XML",
    )
    matched: dict[uuid.UUID, tuple[Item, str, int | None, str | None]] = {}
    unmatched: list[str] = []
    hit_ambiguous: set[str] = set()
    for case in cases:
        name = (case.get("name") or "").strip()
        classname = (case.get("classname") or "").strip()
        qualified = f"{classname}.{name}" if classname else None
        tc, amb_id = index.resolve(classname, name)
        if tc is None:
            if amb_id:  # reported only if the key in the name did not rescue the case
                hit_ambiguous.add(amb_id)
            unmatched.append((qualified or name)[:_MAX_NAME])
            continue
        failure, error, skip = case.find("failure"), case.find("error"), case.find("skipped")
        message: str | None = None
        if failure is not None or error is not None:
            node = failure if failure is not None else error
            result = "blocked" if failure is None and error.get("type") == "blocked" else "failed"
            message = (node.get("message") or (node.text or "")).strip()[:_MAX_MESSAGE] or None
        elif skip is not None:
            result = "not_run" if skip.get("type") == "not_run" else "skipped"
            if result == "skipped":
                message = (skip.get("message") or (skip.text or "")).strip()[:_MAX_MESSAGE] or None
        else:
            result = "passed"
        try:
            duration = None if result == "not_run" else round(float(case.get("time")) * 1000)
        except (ValueError, OverflowError, TypeError):  # TypeError: no time attribute = unknown duration
            duration = None
        if duration is not None and not 0 <= duration <= _MAX_DURATION_MS:
            duration = None
        prev = matched.get(tc.id)
        if prev is None or _SEVERITY[result] > _SEVERITY[prev[1]]:
            matched[tc.id] = (tc, result, duration, message)
    now = utcnow()
    for tc, result, duration, message in matched.values():
        executed = result != "not_run"  # a not-run record is exactly what add_test_cases creates
        db.add(TestRecord(run_id=run.id, test_case_id=tc.id, test_case_version_no=tc.version_no,
                          test_case_revision=tc.revision, result=result, comment=message, duration_ms=duration,
                          executed_by=actor.id if actor and executed else None, executed_at=now if executed else None))
    db.flush()
    if not any(r == "not_run" for _, r, _, _ in matched.values()):
        _auto_close(db, project, actor, run)  # a run with unexecuted records is not finished: leave it as it is
    summary = defaultdict(int)
    for _, result, _, _ in matched.values():
        summary[result] += 1
    audit.record(db, actor=actor, action="testrun.imported", entity_type="item", entity_id=run.id,
                 project_id=project.id, summary=f"Imported {len(matched)} result(s) into {run.key}",
                 details={"summary": dict(summary), "unmatched": unmatched[:200],
                          "unmatched_total": len(unmatched),
                          "ambiguous_automation_ids": sorted(a[:_MAX_NAME] for a in hit_ambiguous)[:200]},
                 related_ids=[run.id])
    return {"run": run, "matched": len(matched), "unmatched": unmatched[:_MAX_UNMATCHED],
            "unmatched_total": len(unmatched), "summary": dict(summary),
            "ambiguous": sorted(a[:_MAX_NAME] for a in hit_ambiguous)[:200]}


_XML_ILLEGAL = re.compile("[^\u0009\u000a\u000d\u0020-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]")


def _xml_text(value: Any) -> str:
    """User text for an XML attribute: characters that are illegal in XML 1.0 (control characters) are dropped."""
    return _XML_ILLEGAL.sub("", str(value))


def _junit_candidates(project: Project, tc: Item) -> list[dict[str, str]]:
    """``classname``/``name`` attributes for a test case, best first; :func:`export_junit` takes the first that
    :class:`_CaseIndex` resolves back to this very test case.

    * ``automation_id`` ``a.b.c`` -> classname ``a.b``, name ``c`` (only where import's strip and join give the id back)
    * any other ``automation_id`` (no dot, a dot at either end, blanks next to the dot) -> name = the id alone
    * the key form: classname = project key, name ``<KEY> <title>`` — import finds the item key in the name
    * the bare key as name, for titles that would confuse the key search
    """
    out: list[dict[str, str]] = []
    auto = str(tc.fields.get("automation_id") or "").strip()
    if auto:
        head, dot, tail = auto.rpartition(".")
        if dot and head and tail and head == head.strip() and tail == tail.strip():
            out.append({"classname": head, "name": tail})
        else:
            out.append({"name": auto})
    out.append({"classname": project.key, "name": f"{tc.key} {tc.title}"})
    out.append({"classname": project.key, "name": tc.key})
    return out


def _junit_names(index: _CaseIndex, project: Project, tc: Item) -> dict[str, str]:
    """The attributes that make :func:`import_junit` file the result on exactly ``tc`` — or, where that is impossible
    (deleted case, a type that is no longer a test case type, a shared id, a title with another key), on no test case at
    all (then a keyless placeholder name, verified against the index). A result is never attributed to a different
    test case."""
    fallback = None
    for cand in _junit_candidates(project, tc):
        attrs = {k: _xml_text(v) for k, v in cand.items()}  # what the importer will actually read
        found, _ = index.resolve(attrs.get("classname"), attrs["name"])
        if found is not None and found.id == tc.id:
            return attrs
        if found is None and fallback is None:
            fallback = attrs
    if fallback:
        return fallback
    # Last resort: a keyless name that is no automation id. No classname (it would be searched for keys as well); every
    # candidate is verified through the index, and the loop ends because each rejected name is a distinct existing id.
    n = 0
    while True:
        attrs = {"name": f"unmatched result {n}"}
        if index.resolve(None, attrs["name"])[0] is None:
            return attrs
        n += 1


def export_junit(db: Session, project: Project, run: Item) -> bytes:
    """Serialise a test run as JUnit XML (UTF-8, with XML declaration) — the counterpart of :func:`import_junit`.

    Result mapping (JUnit has only passed / failed / error / skipped, so ``type`` marks what it cannot express):

    ========== ===================================================================================
    passed     ``<testcase>`` without child
    failed     ``<failure message="<comment>"/>`` (no message when there is no comment)
    skipped    ``<skipped/>`` (``message`` = comment, if any)
    blocked    ``<error type="blocked" message="<comment>"/>`` (no message without comment), counted in ``errors``
    not_run    ``<skipped type="not_run" message="not run"/>`` (also any other result value not listed above)
    ========== ===================================================================================

    :func:`import_junit` reads every one of these back to the same result and comment (comments are capped at 2000
    characters on import, and control characters are dropped on export); foreign tools' plain ``<error>`` is
    ``failed`` and plain ``<skipped>`` is ``skipped``. Not carried: step results, defects, who executed when.
    All user text goes through ElementTree (escaped).
    """
    sem = project.model.semantics
    if run.type_key != sem.test_run_type:
        raise NotFound(f"Item '{run.key}' is not a test run")
    rows = records_of(db, run)
    failures = sum(1 for r, _ in rows if r.result == "failed")
    errors = sum(1 for r, _ in rows if r.result == "blocked")
    skipped = len(rows) - failures - errors - sum(1 for r, _ in rows if r.result == "passed")
    total_ms = sum(r.duration_ms or 0 for r, _ in rows)  # unknown durations count as nothing
    stamps = [r.executed_at for r, _ in rows if r.executed_at]
    started = (min(stamps) if stamps else run.created_at).astimezone(UTC)
    suite_name = _xml_text(f"{run.key} {run.title}")
    counts = {"tests": str(len(rows)), "failures": str(failures), "errors": str(errors), "skipped": str(skipped),
              "time": f"{total_ms / 1000:.3f}"}
    root = ET.Element("testsuites", {"name": suite_name, **counts})
    suite = ET.SubElement(root, "testsuite", {"name": suite_name, **counts,
                                              "timestamp": started.strftime("%Y-%m-%dT%H:%M:%S")})
    props = {"run": run.key, **{k: run.fields.get(k) for k in ("build", "environment", "variant")}}
    holder = ET.SubElement(suite, "properties")
    for name, value in props.items():
        if value:
            ET.SubElement(holder, "property", {"name": name, "value": _xml_text(value)})
    index = _CaseIndex.load(db, project)
    for record, tc in rows:
        attrs = _junit_names(index, project, tc)
        if record.duration_ms is not None:  # unknown stays unknown: no time attribute
            attrs["time"] = f"{record.duration_ms / 1000:.3f}"
        case = ET.SubElement(suite, "testcase", attrs)
        comment = _xml_text(record.comment or "").strip()
        if record.result == "failed":
            ET.SubElement(case, "failure", {"message": comment} if comment else {})
        elif record.result == "skipped":
            ET.SubElement(case, "skipped", {"message": comment} if comment else {})
        elif record.result == "blocked":
            ET.SubElement(case, "error", {"type": "blocked", **({"message": comment} if comment else {})})
        elif record.result != "passed":
            ET.SubElement(case, "skipped", {"type": "not_run", "message": "not run"})
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def _auto_close(db: Session, project: Project, actor: User | None, run: Item) -> None:
    """Walk plain transitions (no approval, signature or comment) to the first closed state, if reachable."""
    wf = project.model.workflow_for(run.type_key)
    if wf is None:
        return
    from almlight.modules.workflow.engine import _guard_failures  # local: avoid import cycle

    goal = {s.key for s in wf.states if s.category == "closed" and s.frozen}
    queue: deque[tuple[str, list]] = deque([(run.state, [])])
    seen = {run.state}
    path = None
    while queue:
        state, steps = queue.popleft()
        if state in goal and steps:
            path = steps
            break
        for t in wf.transitions:
            if state in t.from_ and t.to not in seen and not (t.approval or t.signature or t.comment_required):
                seen.add(t.to)
                queue.append((t.to, [*steps, t]))
    if not path:
        return
    for t in path:
        if any(_guard_failures(db, project, run, g) for g in t.guards):
            return
        old = run.state
        run.state = t.to
        db.add(WorkflowEvent(item_id=run.id, transition_key=t.key, from_state=old, to_state=t.to, via="transition",
                             actor_id=actor.id if actor else None, comment="Automatic (CI import)",
                             version_no=run.version_no))
        db.flush()


# --- status ---------------------------------------------------------------------------------


def latest_results(db: Session, test_case_ids: list[uuid.UUID], variant: str | None = None
                   ) -> dict[uuid.UUID, TestRecord]:
    if not test_case_ids:
        return {}
    stmt = (
        select(TestRecord, Item)
        .join(Item, Item.id == TestRecord.run_id)
        .where(TestRecord.test_case_id.in_(test_case_ids), TestRecord.result != "not_run",
               Item.deleted_at.is_(None))
        .order_by(TestRecord.executed_at.desc().nulls_last())
    )
    out: dict[uuid.UUID, TestRecord] = {}
    for rec, run in db.execute(stmt).all():
        if variant and run.fields.get("variant") not in (None, "", variant):
            continue
        out.setdefault(rec.test_case_id, rec)
    return out


def verification_status(db: Session, project: Project, targets: list[Item], variant: str | None = None
                        ) -> dict[uuid.UUID, dict[str, Any]]:
    types = _verification_link_types(project)
    status: dict[uuid.UUID, dict[str, Any]] = {t.id: {"status": "none", "tests": []} for t in targets}
    if not targets or not types:
        return status
    rows = db.execute(
        select(Link, Item).join(Item, Item.id == Link.source_id)
        .where(Link.target_id.in_(status.keys()), Link.type_key.in_(types), Link.deleted_at.is_(None),
               Item.deleted_at.is_(None))
    ).all()
    tc_ids = list({tc.id for _, tc in rows})
    latest = latest_results(db, tc_ids, variant)
    for link, tc in rows:
        rec = latest.get(tc.id)
        if rec is None:
            st = "not_run"
        elif rec.result in ("failed", "blocked"):
            st = "failed"
        elif rec.test_case_version_no < tc.version_no or link.suspect:
            st = "retest"
        elif rec.result == "passed":
            st = "passed"
        else:
            st = "not_run"
        status[link.target_id]["tests"].append({
            "key": tc.key, "title": tc.title, "status": st, "suspect": link.suspect,
            "result": rec.result if rec else None,
            "executed_at": rec.executed_at.isoformat() if rec and rec.executed_at else None,
            "tested_version": f"{rec.test_case_revision}" if rec else None,
        })
    order = ["failed", "retest", "not_run", "passed"]
    for entry in status.values():
        tests = entry["tests"]
        if tests:
            entry["status"] = next(s for s in order if any(t["status"] == s for t in tests))
    return status


def coverage(db: Session, project: Project, type_key: str, variant: str | None = None) -> dict[str, Any]:
    """Coverage of one item type: refinement, allocation and verification per item."""
    reqs = db.execute(
        select(Item).where(Item.project_id == project.id, Item.type_key == type_key, Item.deleted_at.is_(None))
        .order_by(Item.seq)
    ).scalars().all()
    ids = [r.id for r in reqs]
    counts: dict[uuid.UUID, dict[str, int]] = {i: defaultdict(int) for i in ids}
    suspects: dict[uuid.UUID, int] = defaultdict(int)
    if ids:
        for link in db.execute(
            select(Link).join(Item, Item.id == Link.source_id)
            .where(Link.target_id.in_(ids), Link.deleted_at.is_(None), Item.deleted_at.is_(None))
        ).scalars():
            counts[link.target_id][link.type_key] += 1
            if link.suspect:
                suspects[link.target_id] += 1
    ver = verification_status(db, project, list(reqs), variant)
    sem = project.model.semantics
    rows = []
    for r in reqs:
        s = state_def(project, r)
        rows.append({
            "id": str(r.id), "key": r.key, "title": r.title, "state": r.state,
            "state_label": s.label if s else None, "version": r.version_label,
            "refined_by": counts[r.id].get(sem.derives_link, 0),
            "satisfied_by": counts[r.id].get(sem.satisfies_link, 0),
            "verified_by": counts[r.id].get(sem.verifies_link, 0),
            "suspect_links": suspects.get(r.id, 0),
            "verification": ver[r.id]["status"],
        })
    total = len(rows) or 1
    return {
        "type": type_key,
        "total": len(rows),
        "allocated_pct": round(100 * sum(1 for r in rows if r["satisfied_by"]) / total),
        "refined_pct": round(100 * sum(1 for r in rows if r["refined_by"]) / total),
        "verified_pct": round(100 * sum(1 for r in rows if r["verification"] == "passed") / total),
        "with_tests_pct": round(100 * sum(1 for r in rows if r["verified_by"]) / total),
        "rows": rows,
    }


def maturity(db: Session, project: Project, element_type: str | None = None,
             variant: str | None = None) -> list[dict[str, Any]]:
    """Maturity per element: specified / realised / verified / validated.

    * specified — requirements are allocated to the element and all of them are released
    * realised  — the element itself is released
    * verified  — every allocated requirement (and the element itself, if tested) passed verification
    * validated — every stakeholder requirement upstream of the allocated requirements passed
    """
    sem = project.model.semantics
    types = [element_type] if element_type else sem.element_types
    elements = db.execute(
        select(Item).where(Item.project_id == project.id, Item.type_key.in_(types), Item.deleted_at.is_(None))
        .order_by(Item.seq)
    ).scalars().all()
    out = []
    for el in elements:
        reqs = db.execute(
            select(Item).join(Link, Link.target_id == Item.id)
            .where(Link.source_id == el.id, Link.type_key == sem.satisfies_link, Link.deleted_at.is_(None),
                   Item.deleted_at.is_(None))
        ).scalars().all()
        released = [r for r in reqs if (s := state_def(project, r)) and s.released]
        specified = "done" if reqs and len(released) == len(reqs) else ("partial" if reqs else "none")
        el_state = state_def(project, el)
        realised = "done" if el_state and el_state.released else (
            "partial" if el_state and el_state.category == "review" else "none")
        ver = verification_status(db, project, [*reqs, el], variant)
        req_status = [ver[r.id]["status"] for r in reqs]
        if ver[el.id]["status"] != "none":
            req_status.append(ver[el.id]["status"])
        verified = ("done" if req_status and all(s == "passed" for s in req_status)
                    else "partial" if any(s == "passed" for s in req_status) else "none")
        upstream = _upstream_stakeholder(db, project, [r.id for r in reqs])
        up_status = verification_status(db, project, upstream, variant)
        vals = [v["status"] for v in up_status.values()]
        validated = ("done" if vals and all(s == "passed" for s in vals)
                     else "partial" if any(s == "passed" for s in vals) else "none")
        out.append({"id": str(el.id), "key": el.key, "title": el.title, "level": el.fields.get("level"),
                    "state": el.state, "version": el.version_label, "requirements": len(reqs),
                    "specified": specified, "realised": realised, "verified": verified, "validated": validated})
    return out


def _upstream_stakeholder(db: Session, project: Project, req_ids: list[uuid.UUID]) -> list[Item]:
    sem = project.model.semantics
    stakeholder_types = [t for t in sem.stakeholder_types if project.model.item_type(t)]
    if not req_ids or not stakeholder_types:
        return []
    seen = set(req_ids)
    frontier = list(req_ids)
    found: dict[uuid.UUID, Item] = {}
    while frontier:
        rows = db.execute(
            select(Item).join(Link, Link.target_id == Item.id)
            .where(Link.source_id.in_(frontier), Link.type_key == sem.derives_link, Link.deleted_at.is_(None),
                   Item.deleted_at.is_(None))
        ).scalars().all()
        frontier = []
        for it in rows:
            if it.id in seen:
                continue
            seen.add(it.id)
            frontier.append(it.id)
            if it.type_key in stakeholder_types:
                found[it.id] = it
    return list(found.values())
