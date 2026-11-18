"""Function orientation: functional chains, evidence per configuration and the shelf of function building blocks.

Three read-only views over the generic item/link model (ADR-0036, docs/21-function-orientation.md). They store
nothing: every request loads the project's relevant items and links once and computes in memory. The model is
bound through the ``semantics`` keys (``chain_type``, ``evidence_link``, ``shelf_link`` …); a view whose bindings
are missing from the project's model reports ``{"enabled": false}``.

The shared rule is the *evidence standing* of a compliance requirement for a feature selection:

* evidence is applicable to a selection only when it carries an applicability expression that holds — evidence
  without one, or with one that cannot be read, is never reusable (for requirements, functions and test cases the
  150% default "no expression applies everywhere" stays, and an expression that cannot be read or names a feature
  code that does not exist counts as applying and is flagged, so that nothing drops out of a view silently);
* status, first match wins: ``available`` (an applicable, released piece of evidence whose link is not suspect),
  ``recheck`` (applicable, released, but every such link is suspect), ``in_progress`` (applicable evidence exists,
  none is released), ``missing``.

Every lookup is scoped to the project: only items of the project are loaded, and a link counts only when both of
its ends are such items, so a link into or out of another project never shows.
"""

from __future__ import annotations

import uuid
from collections import Counter, defaultdict, deque
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, load_only

from almlight.core.errors import NotFound
from almlight.core.schemas import UserDirectory
from almlight.modules.items.models import Item
from almlight.modules.links.models import Link
from almlight.modules.projects.metamodel import StateDef
from almlight.modules.projects.models import Project
from almlight.modules.variants import expressions
from almlight.modules.variants import service as variants
from almlight.modules.verification.models import TestRecord
from almlight.modules.verification.service import latest_results, test_case_status

VERIFICATION_ORDER = ("failed", "retest", "not_run", "passed")  # worst first
EVIDENCE_ORDER = ("missing", "recheck", "in_progress", "available")  # worst first
GAP_ORDER = ("function_without_requirement", "function_without_element", "requirement_without_test",
             "test_not_passed", "compliance_without_evidence", "evidence_in_progress", "evidence_recheck",
             "evidence_unscoped", "suspect_link", "step_without_order", "applicability_invalid")
NEAREST = 5
_MISSING: Any = object()


# --- is the view bound in this model? --------------------------------------------------------------------------


def chains_enabled(project: Project) -> bool:
    sem, model = project.model.semantics, project.model
    return bool(sem.chain_type and model.item_type(sem.chain_type) and model.link_type(sem.chain_step_link))


def evidence_enabled(project: Project) -> bool:
    sem, model = project.model.semantics, project.model
    return bool(any(model.item_type(t) for t in sem.evidence_types)
                and any(model.item_type(t) for t in sem.compliance_types) and model.link_type(sem.evidence_link))


def shelf_enabled(project: Project) -> bool:
    return bool(project.model.link_type(project.model.semantics.shelf_link))


# --- small helpers ---------------------------------------------------------------------------------------------


def _pct(part: int, total: int) -> int | None:
    """Percent, rounded half up; ``None`` when there is nothing to measure."""
    return int(100 * part / total + 0.5) if total else None


def _worst(values: Iterable[str], order: tuple[str, ...], default: str) -> str:
    present = set(values)
    return next((s for s in order if s in present), default)


def _natural(item: Item) -> tuple[str, int]:
    """Key order that puts SE-2 before SE-10."""
    return item.key.rsplit("-", 1)[0], item.seq


def _whole(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return None


def _variant_ref(item: Item) -> dict[str, str]:
    return {"key": item.key, "title": item.title}


# --- the project's items and links, loaded once -------------------------------------------------------------------


class Graph:
    """The live items of one project and the links between them, indexed for the views."""

    def __init__(self, db: Session, project: Project) -> None:
        self.db, self.project = db, project
        self.model, self.sem = project.model, project.model.semantics
        self.items: dict[uuid.UUID, Item] = {}
        self.by_type: dict[str, list[Item]] = defaultdict(list)
        self._out: dict[str, dict[uuid.UUID, list[Link]]] = defaultdict(lambda: defaultdict(list))
        self._in: dict[str, dict[uuid.UUID, list[Link]]] = defaultdict(lambda: defaultdict(list))
        self._children: dict[uuid.UUID, list[Link]] = defaultdict(list)
        self._parent: dict[uuid.UUID, Item] = {}
        self._basis_suspect: set[uuid.UUID] = set()
        self._feature_model: variants.FeatureModel | None = None
        self._states: dict[tuple[str, str | None], StateDef | None] = {}
        self._expr: dict[str, Any] = {}
        self._latest: dict[uuid.UUID, TestRecord] | None = None
        self._standing: dict[frozenset[str] | None, Evidence] = {}
        self._type_rank = {t.key: i for i, t in enumerate(self.model.item_types)}
        self._load()
        self.variant_types = variants._types_with_field(project, "selection")
        self.variants = [i for t in self.variant_types for i in self.by_type.get(t, [])]
        self.variants.sort(key=lambda i: i.seq)
        feature_types = variants._types_with_field(project, "code")
        # the codes of the feature model (as ``load_feature_model`` reads them); None = the model has no feature
        # types, so no code can be called unknown
        self.known_codes: set[str] | None = (
            {str(i.fields.get("code") or i.key) for t in feature_types for i in self.by_type.get(t, [])}
            if feature_types else None)
        self._issues: dict[str, tuple[str | None, list[str]]] = {}

    # loading ----------------------------------------------------------------------------------------------------
    def _link_keys(self) -> list[str]:
        s = self.sem
        keys = [s.realizes_link, s.satisfies_link, s.derives_link, s.verifies_link, s.chain_function_link,
                s.chain_step_link, s.evidence_link, s.evidence_basis_link, s.shelf_link]
        return list(dict.fromkeys(k for k in keys if self.model.link_type(k)))

    def _wanted_types(self, link_keys: list[str]) -> set[str] | None:
        """The item types the views can touch; ``None`` = all (a link type that allows any type)."""
        s = self.sem
        keys = {t.key for t in self.model.item_types if t.category in ("requirement", "variability")}
        keys |= set(s.function_types) | set(s.compliance_types) | set(s.evidence_types) | set(s.test_case_types)
        if s.chain_type:
            keys.add(s.chain_type)
        for lk in link_keys:
            lt = self.model.link_type(lk)
            if lt is None:
                continue
            if "*" in lt.sources or "*" in lt.targets:
                return None
            keys |= set(lt.sources) | set(lt.targets)
        return keys

    def _load(self) -> None:
        pid = self.project.id
        link_keys = self._link_keys()
        types = self._wanted_types(link_keys)
        stmt = (select(Item).options(load_only(Item.id, Item.project_id, Item.type_key, Item.key, Item.seq,
                                               Item.title, Item.fields, Item.applicability, Item.state,
                                               Item.version_no))
                .where(Item.project_id == pid, Item.deleted_at.is_(None)).order_by(Item.seq))
        if types is not None:
            stmt = stmt.where(Item.type_key.in_(types))
        for item in self.db.execute(stmt).scalars():
            self.items[item.id] = item
            self.by_type[item.type_key].append(item)
        order = (Link.position.nulls_last(), Link.created_at)
        if link_keys:
            for link in self.db.execute(
                select(Link).where(Link.project_id == pid, Link.deleted_at.is_(None), Link.type_key.in_(link_keys))
                .order_by(*order)
            ).scalars():
                if link.suspect and link.type_key == self.sem.evidence_basis_link and link.source_id in self.items:
                    self._basis_suspect.add(link.source_id)  # also when the basis lies in another project
                if link.source_id in self.items and link.target_id in self.items:
                    self._out[link.type_key][link.source_id].append(link)
                    self._in[link.type_key][link.target_id].append(link)
        structural, functions = self.model.structural_link_types(), set(self.sem.function_types)
        if structural and functions:
            function_ids = select(Item.id).where(Item.project_id == pid, Item.type_key.in_(functions),
                                                 Item.deleted_at.is_(None))
            for link in self.db.execute(
                select(Link).where(Link.project_id == pid, Link.deleted_at.is_(None),
                                   Link.type_key.in_(structural), Link.source_id.in_(function_ids)).order_by(*order)
            ).scalars():
                parent, child = self.items.get(link.source_id), self.items.get(link.target_id)
                if parent and child and parent.type_key in functions and child.type_key in functions:
                    self._children[link.source_id].append(link)
                    self._parent.setdefault(child.id, parent)

    # links ------------------------------------------------------------------------------------------------------
    def outgoing(self, link_type: str, item_id: uuid.UUID) -> list[Link]:
        return self._out[link_type].get(item_id, []) if link_type in self._out else []

    def incoming(self, link_type: str, item_id: uuid.UUID) -> list[Link]:
        return self._in[link_type].get(item_id, []) if link_type in self._in else []

    def child_links(self, function_id: uuid.UUID) -> list[Link]:
        return self._children.get(function_id, [])

    def children(self, function_id: uuid.UUID) -> list[Item]:
        return [self.items[link.target_id] for link in self.child_links(function_id)]

    def descendants(self, function: Item) -> list[Item]:
        """The function and everything below it over the structural links, in tree order."""
        out: list[Item] = []
        seen: set[uuid.UUID] = set()
        stack = [function]
        while stack:
            f = stack.pop()
            if f.id in seen:
                continue
            seen.add(f.id)
            out.append(f)
            stack.extend(reversed(self.children(f.id)))
        return out

    def parent_of(self, function: Item) -> Item | None:
        return self._parent.get(function.id)

    # states and expressions ---------------------------------------------------------------------------------------
    def state(self, item: Item) -> StateDef | None:
        key = (item.type_key, item.state)
        if key not in self._states:
            wf = self.model.workflow_for(item.type_key)
            self._states[key] = wf.state(item.state) if wf else None
        return self._states[key]

    def obsolete(self, item: Item) -> bool:
        s = self.state(item)
        return bool(s and s.category == "obsolete")

    def released(self, item: Item) -> bool:
        s = self.state(item)
        return bool(s and s.released)

    def state_label(self, item: Item) -> str | None:
        s = self.state(item)
        return s.label if s else item.state

    def _parsed(self, expression: str) -> Any:
        """The parsed expression, or ``None`` when it cannot be read (cached)."""
        node = self._expr.get(expression, _MISSING)
        if node is _MISSING:
            try:
                node = expressions.parse(expression)
            except Exception:  # noqa: BLE001 — a broken expression must not break the view
                node = None
            self._expr[expression] = node
        return node

    def issue(self, expression: str | None) -> tuple[str | None, list[str]]:
        """What is wrong with an applicability expression: ``("unreadable", [])`` when it cannot be parsed,
        ``("unknown_code", [codes])`` when it names feature codes that are not in the feature model, otherwise
        ``(None, [])``. A model without feature types has no codes to be unknown."""
        if not expression or not expression.strip():
            return None, []
        if expression not in self._issues:
            node = self._parsed(expression)
            if node is None:
                found: tuple[str | None, list[str]] = ("unreadable", [])
            else:
                unknown = sorted(expressions.identifiers(node) - self.known_codes) if self.known_codes is not None \
                    else []
                found = ("unknown_code", unknown) if unknown else (None, [])
            self._issues[expression] = found
        return self._issues[expression]

    def invalid(self, item: Item) -> bool:
        """The item carries an applicability expression that cannot be read or names an unknown feature code."""
        return self.issue(item.applicability)[0] is not None

    def issue_fields(self, item: Item) -> dict[str, Any]:
        """``applicability_error``, ``applicability_issue`` and ``unknown_codes`` of an item, for the responses."""
        kind, codes = self.issue(item.applicability)
        return {"applicability_error": kind is not None, "applicability_issue": kind, "unknown_codes": list(codes)}

    def holds(self, expression: str | None, selection: set[str] | None) -> bool:
        """The engine rule: no selection or no expression = applicable. An expression that cannot be read, or that
        names a feature code that does not exist, counts as applying — the safe direction for requirements, functions
        and test cases: nothing silently drops out of a view because of a typo. It is flagged
        (``applicability_error``, gap ``applicability_invalid``). Evidence is the exception, see ``evidence_holds``."""
        if selection is None or not expression or not expression.strip():
            return True
        if self.issue(expression)[0] is not None:
            return True
        return expressions.evaluate(self._parsed(expression), selection)

    def evidence_holds(self, item: Item, selection: set[str] | None) -> bool:
        """Evidence is applicable only with a sound scope: a non-empty expression that is readable and names only
        existing feature codes. With a selection it must also hold for it. Without a selection nothing is filtered
        by the expression, but the scope must still be sound — evidence that says nothing about where it is valid
        never counts, for no configuration and not for "any"."""
        expression = item.applicability
        if not expression or not expression.strip() or self.issue(expression)[0] is not None:
            return False
        return selection is None or expressions.evaluate(self._parsed(expression), selection)

    def basis_suspect(self, evidence: Item) -> bool:
        """A link from the evidence to the test case, run or document it rests on is suspect: that basis changed
        after the link was made."""
        return evidence.id in self._basis_suspect

    # configurations ---------------------------------------------------------------------------------------------
    def selection_errors(self, selection: set[str]) -> list[str]:
        """The violations of the feature model in a selection (the messages of the Variants page)."""
        if self._feature_model is None:
            self._feature_model = variants.load_feature_model(self.db, self.project)
        return variants.validate_selection(self._feature_model, selection)

    def variant_ref(self, variant: Item) -> dict[str, Any]:
        return {"key": variant.key, "title": variant.title, "obsolete": self.obsolete(variant)}

    # kinds of items ---------------------------------------------------------------------------------------------
    def type_label(self, item: Item) -> str:
        t = self.model.item_type(item.type_key)
        return t.label if t else item.type_key

    def is_requirement(self, item: Item) -> bool:
        t = self.model.item_type(item.type_key)
        return bool(t and t.category == "requirement")

    def live(self, types: Iterable[str]) -> list[Item]:
        """Items of the given types that are not obsolete, in key order."""
        out = [i for t in dict.fromkeys(types) for i in self.by_type.get(t, []) if not self.obsolete(i)]
        out.sort(key=lambda i: i.seq)
        return out

    def find_variant(self, key: str) -> Item:
        wanted = key.strip().upper()
        for v in self.variants:
            if v.key == wanted:
                return v
        raise NotFound(f"Variant '{key}' not found in project {self.project.key}", {"entity": "variant"})

    def active_variants(self) -> list[Item]:
        return [v for v in self.variants if not self.obsolete(v)]

    # verification ---------------------------------------------------------------------------------------------
    def tests_of(self, target_id: uuid.UUID) -> list[tuple[Item, Link]]:
        """The test cases (not obsolete) that verify an item, with the verifying link."""
        out = []
        for link in self.incoming(self.sem.verifies_link, target_id):
            tc = self.items.get(link.source_id)
            if tc is not None and tc.type_key in self.sem.test_case_types and not self.obsolete(tc):
                out.append((tc, link))
        return out

    def latest(self) -> dict[uuid.UUID, TestRecord]:
        """The latest result of every test case in any run. The run's ``variant`` field is deliberately not used:
        in these views the validity scope is the applicability of the evidence (docs/21 §21.5.5)."""
        if self._latest is None:
            tcs = [i for t in self.sem.test_case_types for i in self.by_type.get(t, [])]
            self._latest = latest_results(self.db, self.project, [i.id for i in tcs], None,
                                          {i.id: i.version_no for i in tcs})
        return self._latest

    def test_status(self, tc: Item, link: Link | None = None) -> str:
        return test_case_status(self.latest().get(tc.id), tc.version_no, bool(link and link.suspect))

    def physical_tests(self, tc: Item) -> int:
        value = _whole(tc.fields.get(self.sem.physical_tests_field))
        return max(0, value) if value is not None else 0

    # evidence ---------------------------------------------------------------------------------------------------
    def evidence(self, selection: set[str] | None) -> Evidence:
        key = None if selection is None else frozenset(selection)
        if key not in self._standing:
            self._standing[key] = Evidence(self, selection)
        return self._standing[key]


# --- the shared rule: evidence standing of a compliance requirement for a selection ---------------------------------


@dataclass
class Ref:
    """One piece of evidence demonstrating a requirement."""

    item: Item
    link: Link
    applicable: bool
    released: bool
    unscoped: bool
    basis_suspect: bool


@dataclass
class Standing:
    requirement: Item
    status: str
    refs: list[Ref]


class Evidence:
    """The standing of every applying compliance requirement for one selection (``None`` = no filtering)."""

    def __init__(self, g: Graph, selection: set[str] | None) -> None:
        self.g, self.selection = g, selection
        self.standing: dict[uuid.UUID, Standing] = {}
        for req in g.live(g.sem.compliance_types):
            if g.holds(req.applicability, selection):
                self.standing[req.id] = self._of(req)
        self._tests: dict[uuid.UUID, tuple[Item, int, str]] | None = None

    def _of(self, req: Item) -> Standing:
        g = self.g
        refs: list[Ref] = []
        for link in g.incoming(g.sem.evidence_link, req.id):
            e = g.items.get(link.source_id)
            if e is None or e.type_key not in g.sem.evidence_types or g.obsolete(e):
                continue
            refs.append(Ref(e, link, g.evidence_holds(e, self.selection), g.released(e),
                            not (e.applicability and e.applicability.strip()), g.basis_suspect(e)))
        refs.sort(key=lambda r: (not r.applicable, r.item.seq))
        applicable = [r for r in refs if r.applicable]
        released = [r for r in applicable if r.released]
        if any(not r.link.suspect and not r.basis_suspect for r in released):
            status = "available"
        elif released:
            status = "recheck"
        elif applicable:
            status = "in_progress"
        else:
            status = "missing"
        return Standing(req, status, refs)

    @property
    def tests(self) -> dict[uuid.UUID, tuple[Item, int, str]]:
        """Test case id -> (test case, physical tests, ``reused`` | ``open``): every test case that verifies an
        applying compliance requirement and applies itself, once. Reused when every applying compliance
        requirement it verifies is available."""
        if self._tests is None:
            g = self.g
            verified: dict[uuid.UUID, tuple[Item, set[uuid.UUID]]] = {}
            for rid in self.standing:
                for tc, _ in g.tests_of(rid):
                    if g.holds(tc.applicability, self.selection):
                        verified.setdefault(tc.id, (tc, set()))[1].add(rid)
            self._tests = {}
            for tid, (tc, rids) in verified.items():
                reused = all(self.standing[r].status == "available" for r in rids)
                self._tests[tid] = (tc, g.physical_tests(tc), "reused" if reused else "open")
        return self._tests

    def summary(self) -> dict[str, Any]:
        counts = Counter(s.status for s in self.standing.values())
        n = len(self.standing)
        return {
            "requirements": n, "available": counts["available"], "recheck": counts["recheck"],
            "in_progress": counts["in_progress"], "missing": counts["missing"],
            "reuse_pct": _pct(counts["available"], n),
            "physical_tests_reused": sum(p for _, p, how in self.tests.values() if how == "reused"),
            "physical_tests_open": sum(p for _, p, how in self.tests.values() if how == "open"),
            "unscoped_evidence": len({r.item.id for s in self.standing.values() for r in s.refs if r.unscoped}),
            "invalid_applicability": sum(1 for s in self.standing.values() if self.g.invalid(s.requirement)),
        }


def _empty_summary() -> dict[str, Any]:
    return {"requirements": 0, "available": 0, "recheck": 0, "in_progress": 0, "missing": 0, "reuse_pct": None,
            "physical_tests_reused": 0, "physical_tests_open": 0, "unscoped_evidence": 0,
            "invalid_applicability": 0}


def _evidence_entry(g: Graph, ref: Ref) -> dict[str, Any]:
    e = ref.item
    return {"key": e.key, "title": e.title, "state": e.state, "state_label": g.state_label(e),
            "released": ref.released, "applicable": ref.applicable, "applicability": e.applicability or None,
            "unscoped": ref.unscoped, "suspect": ref.link.suspect, "basis_suspect": ref.basis_suspect,
            **g.issue_fields(e)}


def _variant_stats(g: Graph, variant: Item) -> dict[str, Any]:
    sel = variants.selection_of(variant)
    s = g.evidence(sel).summary()
    return {"key": variant.key, "title": variant.title, "selection": sorted(sel), "reuse_pct": s["reuse_pct"],
            "requirements": s["requirements"], "missing": s["missing"], "errors": len(g.selection_errors(sel))}


def _nearest(g: Graph, selection: set[str], exclude: uuid.UUID | None) -> list[dict[str, Any]]:
    found = []
    for v in g.active_variants():
        if v.id == exclude:
            continue
        other = variants.selection_of(v)
        union = selection | other
        shared = selection & other
        if shared:
            found.append((len(shared) / len(union), v, shared, other))
    found.sort(key=lambda f: (-f[0], f[1].seq))
    return [{"key": v.key, "title": v.title, "similarity": round(sim, 3), "shared": len(shared),
             "only_selected": sorted(selection - other), "only_variant": sorted(other - selection),
             "reuse_pct": g.evidence(other).summary()["reuse_pct"]}
            for sim, v, shared, other in found[:NEAREST]]


def _requirement_row(g: Graph, ev: Evidence, st: Standing) -> dict[str, Any]:
    req = st.requirement
    tests = []
    for tc, link in sorted(g.tests_of(req.id), key=lambda t: _natural(t[0])):
        counted = ev.tests.get(tc.id)
        tests.append({"key": tc.key, "title": tc.title, "status": g.test_status(tc, link),
                      "physical_tests": g.physical_tests(tc), "counted_as": counted[2] if counted else None,
                      "applicable": g.holds(tc.applicability, ev.selection),
                      "applicability": tc.applicability or None, "suspect": link.suspect,
                      **g.issue_fields(tc)})
    functions = sorted((g.items[link.source_id] for link in g.incoming(g.sem.satisfies_link, req.id)
                        if g.items[link.source_id].type_key in g.sem.function_types), key=lambda i: i.seq)
    return {
        "requirement": {"key": req.key, "title": req.title, "type": req.type_key, "type_label": g.type_label(req),
                        "state": req.state, "state_label": g.state_label(req), "fields": req.fields,
                        "applicability": req.applicability or None, **g.issue_fields(req)},
        "status": st.status,
        "evidence": [_evidence_entry(g, r) for r in st.refs],
        "tests": tests,
        "functions": [_variant_ref(f) for f in functions],
    }


def evidence_view(db: Session, project: Project, *, variant: str | None = None,
                  selection: Iterable[str] | None = None) -> dict[str, Any]:
    """Evidence status per compliance requirement for a stored variant or an ad-hoc selection (a computation).
    Without either, only the variants are returned (``variants``, with their own reuse rate), so that a page can
    offer them; the listing computes the evidence of every variant and is therefore built only for that request."""
    if not evidence_enabled(project):
        return {"enabled": False}
    g = Graph(db, project)
    picked: Item | None = None
    sel: set[str] | None = None
    if variant and variant.strip():
        picked = g.find_variant(variant)
        sel = variants.selection_of(picked)
    elif selection is not None:
        sel = {c.strip() for c in selection if c and c.strip()}
    if sel is None:
        return {"enabled": True, "variant": None, "selection": [], "errors": [], "summary": _empty_summary(),
                "rows": [], "nearest": [], "variants": [_variant_stats(g, v) for v in g.active_variants()]}
    ev = g.evidence(sel)
    errors = g.selection_errors(sel)
    return {
        "enabled": True,
        "variant": g.variant_ref(picked) if picked else None,
        "selection": sorted(sel),
        "errors": errors,
        "summary": ev.summary(),
        "rows": [_requirement_row(g, ev, st) for st in ev.standing.values()],
        "nearest": _nearest(g, sel, picked.id if picked else None),
    }


# --- functional chains --------------------------------------------------------------------------------------------


def _field_choice(g: Graph, item: Item, field_key: str | None) -> tuple[Any, str | None]:
    """The value of an enum field and its label."""
    if not field_key:
        return None, None
    value = item.fields.get(field_key)
    if value in (None, ""):
        return None, None
    t = g.model.item_type(item.type_key)
    f = t.field(field_key) if t else None
    label = next((o.label for o in f.options if o.key == value), None) if f else None
    return value, label or str(value)


def _owner(users: UserDirectory, item: Item, field_key: str | None) -> dict[str, Any] | None:
    value = item.fields.get(field_key) if field_key else None
    try:
        ref = users.ref(value)
    except (ValueError, TypeError):
        return None
    return ref.model_dump(mode="json") if ref else None


def _preload_owners(users: UserDirectory, items: Iterable[Item], field_key: str | None) -> None:
    """One query for all owners instead of one per item."""
    if not field_key:
        return
    ids: set[uuid.UUID | None] = set()
    for item in items:
        try:
            ids.add(uuid.UUID(str(item.fields.get(field_key))))
        except ValueError:
            continue
    users.preload(ids)


class _Assembly:
    """One chain, assembled for a selection (or for none): its functions, steps, requirements, tests and evidence,
    the links between them and the gaps."""

    def __init__(self, g: Graph, chain: Item, selection: set[str] | None) -> None:
        self.g, self.chain, self.sel = g, chain, selection
        self.excluded: set[uuid.UUID] = set()
        self.ev = g.evidence(selection)
        self._functions()
        self._steps()
        self._requirements()
        self._tests()
        self._evidence()
        self.verification: dict[uuid.UUID, str] = {}
        for target in (*self.functions, *(i for i, _ in self.steps), *self.requirements, chain):
            self.verification[target.id] = self._verification_of(target)
        self.edges = self._edges()
        self.gaps = self._gaps()

    def _keep(self, item: Item) -> bool:
        if self.g.holds(item.applicability, self.sel):
            return True
        self.excluded.add(item.id)
        return False

    # assembly ---------------------------------------------------------------------------------------------------
    def _functions(self) -> None:
        g = self.g
        delivered = [g.items[link.target_id] for link in g.outgoing(g.sem.chain_function_link, self.chain.id)]
        self.delivered_ids = {f.id for f in delivered}
        order: list[Item] = []
        seen: set[uuid.UUID] = set()
        for top in delivered:
            for f in g.descendants(top):
                if f.id not in seen:
                    seen.add(f.id)
                    order.append(f)
        self.functions = [f for f in order if self._keep(f)]

    def _steps(self) -> None:
        g = self.g
        rows = [(g.items[link.target_id], link) for link in g.outgoing(g.sem.chain_step_link, self.chain.id)]

        def order(row: tuple[Item, Link]) -> tuple[bool, int, tuple[str, int]]:
            no = self._step_no(row[1])
            return no is None, no or 0, _natural(row[0])

        rows.sort(key=order)
        self.steps = [(i, link) for i, link in rows if self._keep(i)]

    def _step_no(self, link: Link) -> int | None:
        return _whole(link.attributes.get(self.g.sem.chain_step_attribute))

    def _requirements(self) -> None:
        g = self.g
        queue: deque[Item | None] = deque()
        for src in (*self.functions, *(i for i, _ in self.steps)):
            queue.extend(g.items.get(link.target_id) for link in g.outgoing(g.sem.satisfies_link, src.id))
        seen: set[uuid.UUID] = set()
        found: dict[uuid.UUID, Item] = {}
        while queue:
            r = queue.popleft()
            if r is None or r.id in seen or not g.is_requirement(r) or g.obsolete(r):
                continue
            seen.add(r.id)
            if not self._keep(r):  # a requirement that does not apply is left out together with what only it needs
                continue
            found[r.id] = r
            queue.extend(g.items.get(link.target_id) for link in g.outgoing(g.sem.derives_link, r.id))
        self.requirements = sorted(found.values(), key=lambda i: (g._type_rank.get(i.type_key, 0), i.seq))

    def _tests(self) -> None:
        g = self.g
        decided: dict[uuid.UUID, bool] = {}
        self.tests: dict[uuid.UUID, Item] = {}
        for target in (*self.functions, *(i for i, _ in self.steps), *self.requirements, self.chain):
            for tc, _ in g.tests_of(target.id):
                if tc.id not in decided:
                    decided[tc.id] = self._keep(tc)
                    if decided[tc.id]:
                        self.tests[tc.id] = tc
        self.test_list = sorted(self.tests.values(), key=lambda i: i.seq)

    def _evidence(self) -> None:
        g = self.g
        found: dict[uuid.UUID, Item] = {}

        def take(link: Link) -> None:
            e = g.items.get(link.source_id)
            if e is not None and e.type_key in g.sem.evidence_types and not g.obsolete(e):
                found[e.id] = e

        for r in self.requirements:
            for link in g.incoming(g.sem.evidence_link, r.id):
                take(link)
        for tc in self.test_list:
            for link in g.incoming(g.sem.evidence_basis_link, tc.id):
                take(link)
        self.evidence = sorted(found.values(), key=lambda i: i.seq)

    def _verification_of(self, target: Item) -> str:
        g = self.g
        statuses = [g.test_status(tc, link) for tc, link in g.tests_of(target.id) if tc.id in self.tests]
        return _worst(statuses, VERIFICATION_ORDER, "none")

    # links ------------------------------------------------------------------------------------------------------
    def _edges(self) -> list[dict[str, Any]]:
        g, sem = self.g, self.g.sem
        ids = ({self.chain.id} | {i.id for i in self.functions} | {i.id for i, _ in self.steps}
               | {i.id for i in self.requirements} | set(self.tests) | {i.id for i in self.evidence})
        links: dict[uuid.UUID, Link] = {}
        for lt in dict.fromkeys([sem.chain_function_link, sem.chain_step_link, sem.satisfies_link, sem.derives_link,
                                 sem.verifies_link, sem.evidence_link, sem.evidence_basis_link, sem.realizes_link]):
            for src in ids:
                for link in g.outgoing(lt, src):
                    if link.target_id in ids:
                        links[link.id] = link
        function_ids = {f.id for f in self.functions}
        for f in self.functions:
            for link in g.child_links(f.id):
                if link.target_id in function_ids:
                    links[link.id] = link
        out = []
        self._suspect_sources: list[tuple[Item, dict[str, Any]]] = []
        for link in links.values():
            lt = g.model.link_type(link.type_key)
            edge = {"from": g.items[link.source_id].key, "to": g.items[link.target_id].key,
                    "type": link.type_key, "label": lt.label if lt else link.type_key, "suspect": link.suspect}
            out.append(edge)
            if link.suspect:
                self._suspect_sources.append((g.items[link.source_id], edge))
        out.sort(key=lambda e: (e["type"], e["from"], e["to"]))
        return out

    # gaps -------------------------------------------------------------------------------------------------------
    def _gaps(self) -> list[dict[str, Any]]:
        g, sem = self.g, self.g.sem
        gaps: list[dict[str, Any]] = []

        def add(kind: str, item: Item, **extra: Any) -> None:
            gaps.append({"kind": kind, "key": item.key, "title": item.title, "type": item.type_key, **extra})

        req_ids = {r.id for r in self.requirements}
        step_ids = {i.id for i, _ in self.steps}
        for f in self.functions:
            if not any(link.target_id in req_ids for link in g.outgoing(sem.satisfies_link, f.id)):
                add("function_without_requirement", f)
            if f.id not in step_ids and not self._realizers(f):
                add("function_without_element", f)
        for r in self.requirements:
            if not any(tc.id in self.tests for tc, _ in g.tests_of(r.id)):
                add("requirement_without_test", r)
            st = self.ev.standing.get(r.id)
            if st is not None:
                kind = {"missing": "compliance_without_evidence", "in_progress": "evidence_in_progress",
                        "recheck": "evidence_recheck"}.get(st.status)
                if kind:
                    add(kind, r, evidence=[x.item.key for x in st.refs if x.applicable])
        for tc in self.test_list:
            status = g.test_status(tc)
            if status != "passed":
                add("test_not_passed", tc, status=status)
        for e in self.evidence:
            if not (e.applicability and e.applicability.strip()):
                add("evidence_unscoped", e)
        for src, edge in self._suspect_sources:
            add("suspect_link", src, target=edge["to"], link_type=edge["type"], link_label=edge["label"])
        for item, link in self.steps:
            if self._step_no(link) is None:
                add("step_without_order", item)
        everything = [self.chain, *self.functions, *(i for i, _ in self.steps), *self.requirements, *self.test_list,
                      *self.evidence]
        reported: set[uuid.UUID] = set()
        for item in everything:  # kept in the picture, but the page must say that its scope could not be read
            if item.id not in reported and g.invalid(item):
                reported.add(item.id)
                add("applicability_invalid", item, applicability=item.applicability, **g.issue_fields(item))
        rank = {k: i for i, k in enumerate(GAP_ORDER)}
        gaps.sort(key=lambda x: (rank[x["kind"]], x["key"]))
        return gaps

    def _realizers(self, function: Item) -> list[Item]:
        g = self.g
        out = []
        for link in g.incoming(g.sem.realizes_link, function.id):
            el = g.items.get(link.source_id)
            if el is not None and not g.obsolete(el) and g.holds(el.applicability, self.sel):
                out.append(el)
        return out

    # roll-ups ---------------------------------------------------------------------------------------------------
    @property
    def verification_status(self) -> str:
        return _worst((self.verification[r.id] for r in self.requirements), VERIFICATION_ORDER, "none")

    @property
    def evidence_status(self) -> str:
        statuses = [st.status for r in self.requirements if (st := self.ev.standing.get(r.id))]
        return _worst(statuses, EVIDENCE_ORDER, "not_required") if statuses else "not_required"

    def counts(self) -> dict[str, Any]:
        g = self.g
        compliance = [r for r in self.requirements if r.id in self.ev.standing]
        return {
            "functions": len(self.functions), "steps": len(self.steps), "requirements": len(self.requirements),
            "compliance_requirements": len(compliance), "tests": len(self.test_list),
            "tests_passed": sum(1 for t in self.test_list if g.test_status(t) == "passed"),
            "evidence": len(self.evidence),
            "evidence_available": sum(1 for e in self.evidence if self._evidence_status(e) == "available"),
            "gaps": len(self.gaps), "suspect_links": sum(1 for x in self.gaps if x["kind"] == "suspect_link"),
            "verification": self.verification_status, "evidence_status": self.evidence_status,
        }

    def _evidence_status(self, e: Item) -> str:
        g = self.g
        if not g.evidence_holds(e, self.sel):
            return "not_applicable"
        if not g.released(e):
            return "in_progress"
        req_ids = {r.id for r in self.requirements}
        suspect = any(link.suspect for link in g.outgoing(g.sem.evidence_link, e.id) if link.target_id in req_ids)
        return "recheck" if suspect or g.basis_suspect(e) else "available"

    # presentation -----------------------------------------------------------------------------------------------
    def head(self, users: UserDirectory) -> dict[str, Any]:
        g, c = self.g, self.chain
        kind, kind_label = _field_choice(g, c, g.sem.chain_kind_field)
        return {"key": c.key, "title": c.title, "type": c.type_key, "type_label": g.type_label(c),
                "state": c.state, "state_label": g.state_label(c), "kind": kind, "kind_label": kind_label,
                "owner": _owner(users, c, g.sem.chain_owner_field),
                "applicable": g.holds(c.applicability, self.sel), "applicability": c.applicability or None,
                **g.issue_fields(c),
                "functions": [_variant_ref(f) for f in self.functions if f.id in self.delivered_ids]}

    def _node(self, item: Item, status: str | None, **extra: Any) -> dict[str, Any]:
        g = self.g
        return {"key": item.key, "title": item.title, "type": item.type_key, "type_label": g.type_label(item),
                "state": item.state, "state_label": g.state_label(item), "status": status,
                **g.issue_fields(item), **extra}

    def columns(self) -> list[dict[str, Any]]:
        g = self.g
        reqs = []
        for r in self.requirements:
            st = self.ev.standing.get(r.id)
            reqs.append(self._node(r, self.verification[r.id], compliance=st is not None,
                                   evidence_status=st.status if st else None,
                                   tests=sum(1 for tc, _ in g.tests_of(r.id) if tc.id in self.tests)))
        funcs = [self._node(f, self.verification[f.id], delivered=f.id in self.delivered_ids,
                            realized_by=[_variant_ref(e) for e in self._realizers(f)]) for f in self.functions]
        steps = [self._node(i, self.verification[i.id], step=self._step_no(link),
                            role=link.attributes.get("role") or None, attributes=link.attributes)
                 for i, link in self.steps]
        tests = []
        for tc in self.test_list:
            rec = g.latest().get(tc.id)
            tests.append(self._node(tc, g.test_status(tc), physical_tests=g.physical_tests(tc),
                                    result=rec.result if rec else None,
                                    executed_at=rec.executed_at.isoformat() if rec and rec.executed_at else None))
        req_ids = {r.id for r in self.requirements}
        evidence = []
        for e in self.evidence:
            released = g.released(e)
            demonstrates = [link for link in g.outgoing(g.sem.evidence_link, e.id) if link.target_id in req_ids]
            basis = [link for link in g.outgoing(g.sem.evidence_basis_link, e.id) if link.target_id in self.tests]
            evidence.append(self._node(
                e, self._evidence_status(e), released=released, applicable=g.evidence_holds(e, self.sel),
                applicability=e.applicability or None, unscoped=not (e.applicability and e.applicability.strip()),
                suspect=any(link.suspect for link in demonstrates), basis_suspect=g.basis_suspect(e),
                demonstrates=[g.items[link.target_id].key for link in demonstrates],
                based_on=[g.items[link.target_id].key for link in basis]))
        return [{"id": "requirements", "label": "Requirements", "nodes": reqs},
                {"id": "functions", "label": "Functions", "nodes": funcs},
                {"id": "steps", "label": "Steps", "nodes": steps},
                {"id": "tests", "label": "Tests", "nodes": tests},
                {"id": "evidence", "label": "Evidence", "nodes": evidence}]


def _variant_listing(g: Graph) -> list[dict[str, Any]]:
    """The variants for a picker, each with the number of violations of the feature model in its selection."""
    return [{**_variant_ref(v), "errors": len(g.selection_errors(variants.selection_of(v)))}
            for v in g.active_variants()]


def _selection_of_variant(g: Graph, variant: str | None) -> tuple[Item | None, set[str] | None]:
    if variant and variant.strip():
        picked = g.find_variant(variant)
        return picked, variants.selection_of(picked)
    return None, None


def chains_view(db: Session, project: Project, *, variant: str | None = None) -> dict[str, Any]:
    """Every functional chain with a roll-up of its requirements, tests and evidence."""
    if not chains_enabled(project):
        return {"enabled": False}
    g = Graph(db, project)
    picked, sel = _selection_of_variant(g, variant)
    users = UserDirectory(db)
    _preload_owners(users, g.by_type.get(g.sem.chain_type or "", []), g.sem.chain_owner_field)
    rows = []
    for chain in g.by_type.get(g.sem.chain_type or "", []):
        a = _Assembly(g, chain, sel)
        c = a.counts()
        rows.append({**a.head(users), "steps": c["steps"], "requirements": c["requirements"], "tests": c["tests"],
                     "evidence": c["evidence"], "verification": c["verification"],
                     "evidence_status": c["evidence_status"], "gaps": c["gaps"],
                     "suspect_links": c["suspect_links"]})
    return {"enabled": True, "chains": rows, "variant": g.variant_ref(picked) if picked else None,
            "selection": sorted(sel) if sel is not None else None,
            "errors": g.selection_errors(sel) if sel is not None else [],
            "evidence_scope": "any" if sel is None else "configuration",
            "variants": _variant_listing(g)}


def chain_view(db: Session, project: Project, chain_key: str, *, variant: str | None = None) -> dict[str, Any]:
    """One chain, assembled: columns of nodes, the links between them, the gaps and a summary."""
    if not chains_enabled(project):
        return {"enabled": False}
    g = Graph(db, project)
    wanted = chain_key.strip().upper()
    chain = next((c for c in g.by_type.get(g.sem.chain_type or "", []) if c.key == wanted), None)
    if chain is None:
        raise NotFound(f"Functional chain '{chain_key}' not found in project {project.key}", {"entity": "chain"})
    picked, sel = _selection_of_variant(g, variant)
    a = _Assembly(g, chain, sel)
    head = a.head(UserDirectory(db))
    head["fields"] = chain.fields
    return {"enabled": True, "chain": head, "variant": g.variant_ref(picked) if picked else None,
            "selection": sorted(sel) if sel is not None else None,
            "errors": g.selection_errors(sel) if sel is not None else [],
            "evidence_scope": "any" if sel is None else "configuration",
            "variants": _variant_listing(g),
            "columns": a.columns(), "edges": a.edges, "gaps": a.gaps, "summary": a.counts(),
            "excluded": len(a.excluded)}


# --- the shelf ----------------------------------------------------------------------------------------------------


def _feature_order(model: variants.FeatureModel) -> list[variants.Feature]:
    """The features in the order of the feature model: depth first, children as stored."""
    out: list[variants.Feature] = []
    seen: set[str] = set()

    def walk(f: variants.Feature) -> None:
        if f.code in seen:
            return
        seen.add(f.code)
        out.append(f)
        for code in f.children:
            walk(model.features[code])

    for root in model.roots:
        walk(root)
    out.extend(f for f in model.features.values() if f.code not in seen)
    return out


def _function_requirements(g: Graph, function: Item) -> list[Item]:
    """Compliance requirements of a function: satisfied by it, by a function below it, or by an element that
    realises any of them."""
    sem = g.sem
    owners: list[Item] = []
    for f in g.descendants(function):
        owners.append(f)
        owners.extend(el for link in g.incoming(sem.realizes_link, f.id)
                      if (el := g.items.get(link.source_id)) is not None and not g.obsolete(el))
    found: dict[uuid.UUID, Item] = {}
    for owner in owners:
        for link in g.outgoing(sem.satisfies_link, owner.id):
            r = g.items.get(link.target_id)
            if r is not None and r.type_key in sem.compliance_types and not g.obsolete(r):
                found[r.id] = r
    return sorted(found.values(), key=lambda i: i.seq)


def shelf_view(db: Session, project: Project) -> dict[str, Any]:
    """Function building blocks against the features they are offered on, with the evidence readiness per cell."""
    if not shelf_enabled(project):
        return {"enabled": False}
    g = Graph(db, project)
    sem = g.sem
    fm = variants.load_feature_model(db, project)
    g._feature_model = fm  # one load of the feature model for the columns and the validation of the variants
    by_item = {f.item.id: f for f in fm.features.values()}
    offered: dict[uuid.UUID, dict[str, Link]] = {}
    used: set[str] = set()
    for fn in g.live(sem.function_types):
        for link in g.outgoing(sem.shelf_link, fn.id):
            feature = by_item.get(link.target_id)
            if feature is not None:
                offered.setdefault(fn.id, {})[feature.code] = link
                used.add(feature.code)
    columns = [f for f in _feature_order(fm) if f.code in used]
    live_variants = [(v, variants.selection_of(v)) for v in g.active_variants()]
    users = UserDirectory(db)
    _preload_owners(users, g.live(sem.function_types), sem.function_owner_field)
    rows = []
    totals: Counter[str] = Counter()
    for fn in g.live(sem.function_types):
        if fn.id not in offered:
            continue
        reqs = _function_requirements(g, fn)
        cells: dict[str, dict[str, Any]] = {}
        for f in columns:
            link = offered[fn.id].get(f.code)
            cell: dict[str, Any] = {"offered": link is not None,
                                    "offering": link.attributes.get(sem.shelf_offering_attribute) if link else None,
                                    "configurations": 0, "evidenced": 0, "status": "none"}
            if link is not None:
                for _, sel in live_variants:
                    if f.code not in sel or not g.holds(fn.applicability, sel):
                        continue
                    cell["configurations"] += 1
                    standing = g.evidence(sel).standing
                    if all(standing[r.id].status == "available" for r in reqs if r.id in standing):
                        cell["evidenced"] += 1
                if cell["configurations"] and reqs:
                    cell["status"] = ("available" if cell["evidenced"] == cell["configurations"]
                                      else "missing" if cell["evidenced"] == 0 else "partial")
                totals[cell["status"]] += 1
                totals["offered"] += 1
            cells[f.code] = cell
        states = {c["status"] for c in cells.values() if c["offered"] and c["status"] != "none"}
        overall = ("none" if not states else "available" if states == {"available"}
                   else "missing" if states == {"missing"} else "partial")
        kind, kind_label = _field_choice(g, fn, sem.function_kind_field)
        shelf, shelf_label = _field_choice(g, fn, sem.shelf_status_field)
        parent = g.parent_of(fn)
        rows.append({"key": fn.key, "title": fn.title, "kind": kind, "kind_label": kind_label,
                     "shelf_status": shelf, "shelf_status_label": shelf_label,
                     "owner": _owner(users, fn, sem.function_owner_field),
                     "state": fn.state, "state_label": g.state_label(fn),
                     "parent": _variant_ref(parent) if parent else None,
                     "compliance_requirements": len(reqs), "evidence_status": overall, "cells": cells})
    return {
        "enabled": True,
        "columns": [{"code": f.code, "key": f.item.key, "title": f.item.title} for f in columns],
        "functions": rows,
        "summary": {"functions": len(rows), "features": len(columns), "offered": totals["offered"],
                    "available": totals["available"], "partial": totals["partial"], "missing": totals["missing"],
                    "none": totals["none"], "variants": len(live_variants),
                    "invalid_configurations": sum(1 for _, sel in live_variants if g.selection_errors(sel))},
    }
