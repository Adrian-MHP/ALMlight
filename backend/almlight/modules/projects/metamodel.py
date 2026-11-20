"""Configurable information model ("process template").

A template defines the item types (with their fields), link types and lifecycle workflows
of a project. Customer tailoring happens here — in data, not in code. Templates are YAML
files shipped in ``templates/`` and copied into each project as JSON, so a project keeps
working even when the shipped template evolves.
"""

from __future__ import annotations

import ast
import re
from functools import cached_property
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

Role = Literal["viewer", "contributor", "reviewer", "manager"]
ROLE_RANK: dict[str, int] = {"viewer": 0, "contributor": 1, "reviewer": 2, "manager": 3}

FieldType = Literal[
    "string", "text", "integer", "number", "boolean", "date", "enum", "multienum", "tags", "user", "url", "steps",
    "diagram", "keyvalue",
]
ItemCategory = Literal["requirement", "architecture", "verification", "change", "document", "variability", "risk",
                       "planning", "other"]
FORMULA_FUNCTIONS = {"min": min, "max": max, "abs": abs, "round": round}
StateCategory = Literal["draft", "review", "released", "obsolete", "open", "in_progress", "closed"]

KEY_RE = r"^[a-z][a-z0-9_]{0,48}$"
TEMPLATES_DIR = Path(__file__).parent / "templates"

# Project pages a template may leave out of the navigation, named by their path segment under /p/{key}/. The
# dashboard, the items (every item page lives under them) and the settings (where the model is changed back) are
# always offered. Hiding a page is presentation only: its API, its data and its permissions stay as they are.
HIDEABLE_PAGES = frozenset({
    "activity", "documents", "structure", "architecture", "traceability", "code", "evidence", "chains", "shelf",
    "changes", "verification", "risks", "variants", "baselines", "connectors", "plans", "timeline", "boards",
    "timesheet", "reports", "matrices",
})

# Rating matrices (computed enum fields): bounded so one save stays cheap.
MAX_MATRIX_OPTIONS = 20
MAX_MATRIX_CELLS = 400
TemplateCategory = Literal["general", "safety_security"]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class EnumOption(_Strict):
    key: str
    label: str
    color: str | None = None
    # the score of this option; a formula that reads the enum field computes with it (see docs/07 7.2.1)
    value: float | None = Field(default=None, allow_inf_nan=False)


def formula_names(expr: str) -> set[str]:
    """Validate a computed-field formula (arithmetic over other fields) and return the field keys it reads."""
    try:
        tree = ast.parse(expr, mode="eval")
    except SyntaxError as exc:
        raise ValueError(f"invalid formula '{expr}': {exc.msg}") from None
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            if not isinstance(node.func, ast.Name) or node.func.id not in FORMULA_FUNCTIONS or node.keywords:
                raise ValueError(f"formula '{expr}': only {sorted(FORMULA_FUNCTIONS)} may be called")
        elif isinstance(node, ast.Name):
            if node.id not in FORMULA_FUNCTIONS:
                names.add(node.id)
        elif not isinstance(node, (ast.Expression, ast.BinOp, ast.UnaryOp, ast.Constant, ast.Add, ast.Sub, ast.Mult,
                                   ast.Div, ast.FloorDiv, ast.Mod, ast.USub, ast.UAdd, ast.Load)):
            raise ValueError(f"formula '{expr}': {type(node).__name__} is not allowed")
        if isinstance(node, ast.Constant) and not isinstance(node.value, (int, float)):
            raise ValueError(f"formula '{expr}': only numbers are allowed")
    return names


def eval_formula(expr: str, values: dict[str, Any]) -> float | None:
    """Evaluate a validated formula; ``None`` if an input is missing or not a number."""
    def ev(node: ast.AST) -> float:
        if isinstance(node, ast.Expression):
            return ev(node.body)
        if isinstance(node, ast.Constant):
            return node.value
        if isinstance(node, ast.Name):
            v = values.get(node.id)
            if isinstance(v, bool) or not isinstance(v, (int, float)):
                raise LookupError(node.id)
            return v
        if isinstance(node, ast.UnaryOp):
            v = ev(node.operand)
            return -v if isinstance(node.op, ast.USub) else v
        if isinstance(node, ast.BinOp):
            a, b = ev(node.left), ev(node.right)
            ops = {ast.Add: lambda: a + b, ast.Sub: lambda: a - b, ast.Mult: lambda: a * b,
                   ast.Div: lambda: a / b, ast.FloorDiv: lambda: a // b, ast.Mod: lambda: a % b}
            return ops[type(node.op)]()
        if isinstance(node, ast.Call):
            return FORMULA_FUNCTIONS[node.func.id](*[ev(x) for x in node.args])  # type: ignore[union-attr]
        raise ValueError("unsupported")

    try:
        return ev(ast.parse(expr, mode="eval"))
    except (LookupError, ZeroDivisionError, TypeError, ValueError):
        return None


class ClassifyDef(_Strict):
    """Derive an enum value from a number: the last band whose threshold is <= the value."""

    field: str
    bands: list[tuple[float, str]]


class MatrixDef(_Strict):
    """Derive an enum value from two enum fields of the same type: ``table[row option][column option]``."""

    rows: str
    cols: str
    table: dict[str, dict[str, str]]
    # heat map only: the matrix field of the same type that shows the state after treatment
    after: str | None = None


class FieldDef(_Strict):
    key: str = Field(pattern=KEY_RE)
    label: str
    type: FieldType = "string"
    required: bool = False
    options: list[EnumOption] = Field(default_factory=list)
    default: Any = None
    pattern: str | None = None
    help: str | None = None
    min: float | None = None
    max: float | None = None
    formula: str | None = Field(default=None, description="Computed: arithmetic over other fields")
    classify: ClassifyDef | None = Field(default=None, description="Computed: enum value from a number's bands")
    matrix: MatrixDef | None = Field(default=None, description="Computed: enum value from two enum fields (a table)")

    @property
    def computed(self) -> bool:
        return bool(self.formula or self.classify or self.matrix)

    @field_validator("options", mode="before")
    @classmethod
    def _shorthand_options(cls, v: Any) -> Any:
        # Allow `options: [must, should]` as shorthand for key == label.
        if isinstance(v, list):
            return [{"key": o, "label": o.replace("_", " ").capitalize()} if isinstance(o, str) else o for o in v]
        return v

    @model_validator(mode="after")
    def _check(self) -> FieldDef:
        if self.matrix and (self.formula or self.classify):
            raise ValueError(f"field '{self.key}': a matrix cannot be combined with a formula or a classification")
        if self.type in ("enum", "multienum") and not self.options:
            raise ValueError(f"field '{self.key}' of type {self.type} needs options")
        if self.pattern:
            re.compile(self.pattern)
        if self.formula:
            if self.type not in ("integer", "number"):
                raise ValueError(f"computed field '{self.key}' must be of type integer or number")
            formula_names(self.formula)
        if self.classify:
            if self.type != "enum":
                raise ValueError(f"classified field '{self.key}' must be an enum")
            unknown = {v for _, v in self.classify.bands} - self.option_keys()
            if unknown:
                raise ValueError(f"field '{self.key}': classify bands use unknown options {sorted(unknown)}")
        if self.matrix:
            self._check_matrix(self.matrix)
        return self

    def _check_matrix(self, m: MatrixDef) -> None:
        if self.type != "enum":
            raise ValueError(f"matrix field '{self.key}' must be an enum")
        if m.rows == m.cols:
            raise ValueError(f"matrix field '{self.key}': rows and cols must be two different fields")
        if not m.table or any(not cells for cells in m.table.values()):
            raise ValueError(f"matrix field '{self.key}': the table is empty")
        cells = sum(len(c) for c in m.table.values())
        if cells > MAX_MATRIX_CELLS:
            raise ValueError(f"matrix field '{self.key}': the table has {cells} cells (at most {MAX_MATRIX_CELLS})")
        unknown = sorted({v for c in m.table.values() for v in c.values()} - self.option_keys())
        if unknown:
            raise ValueError(f"matrix field '{self.key}': the table uses results that are not options of the field: "
                             f"{unknown}")

    def option_keys(self) -> set[str]:
        return {o.key for o in self.options}


class StateDef(_Strict):
    key: str = Field(pattern=KEY_RE)
    label: str
    category: StateCategory = "draft"
    initial: bool = False
    frozen: bool = False
    released: bool = False
    implementation_open: bool = False
    color: str | None = None


class ApprovalDef(_Strict):
    roles: list[Role] = Field(default_factory=lambda: ["reviewer"])
    count: int = Field(default=1, ge=1, le=10)
    signature: bool = False
    allow_self_approval: bool = False
    reject_to: str | None = None


class TransitionDef(_Strict):
    key: str = Field(pattern=KEY_RE)
    label: str
    from_: list[str] = Field(alias="from")
    to: str
    min_role: Role = "contributor"
    approval: ApprovalDef | None = None
    signature: bool = False
    comment_required: bool = False
    guards: list[str] = Field(default_factory=list)
    effects: list[str] = Field(default_factory=list)


KNOWN_GUARDS = {"contained_items_released", "has_affected_items", "affected_items_revised", "all_records_executed"}
KNOWN_EFFECTS = {"release_affected_items"}


class WorkflowDef(_Strict):
    key: str = Field(pattern=KEY_RE)
    label: str
    states: list[StateDef]
    transitions: list[TransitionDef] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check(self) -> WorkflowDef:
        keys = [s.key for s in self.states]
        if len(keys) != len(set(keys)):
            raise ValueError(f"workflow '{self.key}' has duplicate states")
        if sum(1 for s in self.states if s.initial) != 1:
            raise ValueError(f"workflow '{self.key}' needs exactly one initial state")
        tkeys = [t.key for t in self.transitions]
        if len(tkeys) != len(set(tkeys)):
            raise ValueError(f"workflow '{self.key}' has duplicate transitions")
        for t in self.transitions:
            for s in [*t.from_, t.to] + ([t.approval.reject_to] if t.approval and t.approval.reject_to else []):
                if s not in keys:
                    raise ValueError(f"workflow '{self.key}': transition '{t.key}' references unknown state '{s}'")
            unknown = (set(t.guards) - KNOWN_GUARDS) | (set(t.effects) - KNOWN_EFFECTS)
            if unknown:
                raise ValueError(f"workflow '{self.key}': transition '{t.key}' uses unknown guards/effects {unknown}")
        return self

    def state(self, key: str | None) -> StateDef | None:
        return next((s for s in self.states if s.key == key), None)

    @property
    def initial_state(self) -> StateDef:
        return next(s for s in self.states if s.initial)

    @property
    def released_state(self) -> StateDef | None:
        return next((s for s in self.states if s.released), None)

    def transition(self, key: str) -> TransitionDef | None:
        return next((t for t in self.transitions if t.key == key), None)


class ItemTypeDef(_Strict):
    key: str = Field(pattern=KEY_RE)
    label: str
    prefix: str = Field(pattern=r"^[A-Z][A-Z0-9]{0,7}$")
    category: ItemCategory = "other"
    description: str | None = None
    icon: str | None = None
    color: str | None = None
    workflow: str | None = None
    change_controlled: bool = False
    document: bool = False
    fields: list[FieldDef] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check(self) -> ItemTypeDef:
        keys = [f.key for f in self.fields]
        if len(keys) != len(set(keys)):
            raise ValueError(f"item type '{self.key}' has duplicate fields")
        for f in self.fields:
            if f.formula:
                refs = formula_names(f.formula)
            elif f.classify:
                refs = {f.classify.field}
            else:
                refs = {f.matrix.rows, f.matrix.cols} if f.matrix else set()
            missing = refs - set(keys)
            if missing:
                raise ValueError(f"item type '{self.key}': field '{f.key}' refers to unknown fields {sorted(missing)}")
        for f in self.fields:
            if f.formula:
                self._check_scored(f)
            if f.matrix:
                self._check_matrix_axes(f, f.matrix)
        return self

    def _check_scored(self, f: FieldDef) -> None:
        """A formula may read an enum field only when every option carries a score."""
        for name in sorted(formula_names(f.formula or "")):
            src = self.field(name)
            if src is not None and src.type == "enum":
                unscored = [o.key for o in src.options if o.value is None]
                if unscored:
                    raise ValueError(f"item type '{self.key}': formula of '{f.key}' reads the enum '{name}', but "
                                     f"these options have no score (value): {unscored}")

    def _check_matrix_axes(self, f: FieldDef, m: MatrixDef) -> None:
        where = f"item type '{self.key}': matrix field '{f.key}'"
        order = [x.key for x in self.fields]
        axes: dict[str, FieldDef] = {}
        for role, ref in (("rows", m.rows), ("cols", m.cols)):
            axis = self.field(ref)
            if axis is None:
                continue  # reported as unknown field above
            if axis.key == f.key:
                raise ValueError(f"{where}: {role} cannot be the field itself")
            if axis.type != "enum":
                raise ValueError(f"{where}: {role} '{ref}' must be an enum field (turn a number into an enum with "
                                 f"classify first)")
            if len(axis.options) > MAX_MATRIX_OPTIONS:
                raise ValueError(f"{where}: {role} '{ref}' has {len(axis.options)} options "
                                 f"(at most {MAX_MATRIX_OPTIONS})")
            if axis.computed and order.index(axis.key) > order.index(f.key):
                raise ValueError(f"{where}: {role} '{ref}' is computed and must be defined before the matrix field "
                                 "(computed fields are evaluated in definition order)")
            axes[role] = axis
        if len(axes) == 2:
            missing = [(r.key, c.key) for r in axes["rows"].options for c in axes["cols"].options
                       if c.key not in m.table.get(r.key, {})]
            bad_rows = sorted(set(m.table) - axes["rows"].option_keys())
            bad_cols = sorted({c for cells in m.table.values() for c in cells} - axes["cols"].option_keys())
            if bad_rows:
                raise ValueError(f"{where}: the table has rows that are not options of '{m.rows}': {bad_rows}")
            if bad_cols:
                raise ValueError(f"{where}: the table has columns that are not options of '{m.cols}': {bad_cols}")
            if missing:
                shown = ", ".join(f"{r} / {c}" for r, c in missing[:5])
                more = f" and {len(missing) - 5} more" if len(missing) > 5 else ""
                raise ValueError(f"{where}: the table is incomplete, missing cells: {shown}{more}")
        if m.after is not None:
            other = self.field(m.after)
            if other is None or other.key == f.key or other.matrix is None:
                raise ValueError(f"{where}: after '{m.after}' must be another matrix field of the same item type")

    def field(self, key: str) -> FieldDef | None:
        return next((f for f in self.fields if f.key == key), None)


class LinkTypeDef(_Strict):
    key: str = Field(pattern=KEY_RE)
    label: str
    reverse_label: str
    description: str | None = None
    sources: list[str] = Field(default_factory=lambda: ["*"])
    targets: list[str] = Field(default_factory=lambda: ["*"])
    structural: bool = False
    acyclic: bool = False
    suspect_on_target_change: bool = False
    editable_on_frozen_source: bool = False
    # the lowest role that may confirm a suspect link of this type (clear the flag after reviewing the changed
    # target); links that carry weight in an approval, such as evidence, ask for more than the default
    confirm_min_role: Role = "contributor"
    attributes: list[FieldDef] = Field(default_factory=list)

    @field_validator("confirm_min_role")
    @classmethod
    def _confirm_needs_a_writer(cls, role: Role) -> Role:
        if role == "viewer":
            raise ValueError("confirm_min_role: confirming a link is a change and needs at least the 'contributor' "
                             "role (use contributor, reviewer or manager)")
        return role

    def allows(self, source_type: str, target_type: str) -> bool:
        return ("*" in self.sources or source_type in self.sources) and (
            "*" in self.targets or target_type in self.targets
        )


class Semantics(_Strict):
    """Binds engine features (change control, verification, variants, maturity) to configured keys.

    Defaults follow the shipped templates; a tailored template can rename its types and links and
    point the engine at them here.
    """

    affects_link: str = "affects"
    implements_link: str = "implements"
    verifies_link: str = "verifies"
    satisfies_link: str = "satisfies"
    derives_link: str = "derives_from"
    requires_link: str = "requires"
    excludes_link: str = "excludes"
    heading_type: str | None = "heading"
    test_case_types: list[str] = Field(default_factory=lambda: ["test_case"])
    test_run_type: str | None = "test_run"
    # Test run templates and run-level parameters (docs/07): a template is an item of its own type, a run created from
    # it is linked back (run -> template). Without the type and the link in the model, templates are off.
    test_run_template_type: str | None = "test_run_template"
    test_run_template_link: str = "created_from"
    test_run_parameters_field: str = "parameters"   # keyvalue field of the run type
    stakeholder_types: list[str] = Field(default_factory=lambda: ["stakeholder_requirement"])
    element_types: list[str] = Field(default_factory=lambda: ["system_element"])
    test_steps_field: str = "test_steps"
    defect_type: str | None = "problem_report"
    risk_type: str | None = "risk"
    mitigation_link: str = "mitigated_by"
    release_type: str | None = "release"
    planned_link: str = "planned_in"
    subplan_link: str = "part_of"          # iteration/milestone -> release
    dependency_link: str = "depends_on"    # timeline dependencies (successor -> predecessor)
    dependency_type_attribute: str = "dependency_type"  # fs | ss | ff | sf (default fs)
    dependency_lag_attribute: str = "lag"  # working days, negative = lead
    task_type: str | None = "task"         # scheduled work packages (timeline)
    estimate_field: str = "estimate"       # effort of planned items
    capacity_field: str = "capacity"       # effort available in a plan
    # Function orientation (functional chains, evidence per configuration, the shelf of function building blocks).
    # A view is offered only when its bindings exist in the model; see docs/21-function-orientation.md.
    function_types: list[str] = Field(default_factory=lambda: ["function"])
    realizes_link: str = "realizes"                    # element -> function
    chain_type: str | None = "functional_chain"
    chain_function_link: str = "delivers"              # chain -> function
    chain_step_link: str = "involves"                  # chain -> function / element / interface
    chain_step_attribute: str = "step"                 # integer link attribute: position in the chain
    chain_kind_field: str | None = "chain_kind"        # enum field of the chain type, shown as its kind
    chain_owner_field: str | None = "chain_owner"      # user field of the chain type, shown as its owner
    compliance_types: list[str] = Field(default_factory=lambda: ["compliance_requirement"])
    evidence_types: list[str] = Field(default_factory=lambda: ["compliance_evidence"])
    evidence_link: str = "demonstrates"                # evidence -> requirement
    evidence_basis_link: str = "based_on"              # evidence -> test case / test run
    shelf_link: str = "offered_on"                     # function -> feature
    shelf_offering_attribute: str = "offering"         # link attribute: how the function is offered
    function_kind_field: str | None = "function_kind"  # enum field of the function types, shown as the kind
    function_owner_field: str | None = "function_owner"  # user field of the function types
    shelf_status_field: str | None = "shelf_status"    # enum field of the function types: maturity on the shelf
    physical_tests_field: str = "physical_tests"       # integer field of test cases: physical tests per execution


class ProjectTemplate(_Strict):
    key: str = Field(pattern=KEY_RE)
    label: str
    description: str | None = None
    version: int = 1
    revision_scheme: Literal["letters", "numbers"] = "letters"
    item_types: list[ItemTypeDef]
    link_types: list[LinkTypeDef] = Field(default_factory=list)
    workflows: list[WorkflowDef] = Field(default_factory=list)
    semantics: Semantics = Field(default_factory=Semantics)
    # label translations per language, English label -> translated label (e.g. {"de": {"Draft": "Entwurf"}})
    translations: dict[str, dict[str, str]] = Field(default_factory=dict)
    # project pages left out of the navigation (HIDEABLE_PAGES); empty = every page is offered
    hidden_pages: list[str] = Field(default_factory=list)
    # how the template is grouped in the project picker, and which standards it is oriented to (free labels)
    category: TemplateCategory = "general"
    standards: list[str] = Field(default_factory=list)

    @field_validator("standards")
    @classmethod
    def _check_standards(cls, labels: list[str]) -> list[str]:
        if len(labels) > 8 or any(not 0 < len(x) <= 60 for x in labels):
            raise ValueError("standards: at most 8 labels of 1 to 60 characters")
        return labels

    @field_validator("hidden_pages")
    @classmethod
    def _check_hidden_pages(cls, pages: list[str]) -> list[str]:
        for p in pages:
            if p not in HIDEABLE_PAGES:
                raise ValueError(f"hidden_pages: '{p}' is not a page that can be hidden "
                                 "(dashboard, items and settings are always offered)")
        if len(pages) != len(set(pages)):
            raise ValueError("hidden_pages: a page is named twice")
        return pages

    @model_validator(mode="after")
    def _check(self) -> ProjectTemplate:
        type_keys = [t.key for t in self.item_types]
        if len(type_keys) != len(set(type_keys)):
            raise ValueError("duplicate item type keys")
        prefixes = [t.prefix for t in self.item_types]
        if len(prefixes) != len(set(prefixes)):
            raise ValueError("duplicate item type prefixes")
        link_keys = [lt.key for lt in self.link_types]
        if len(link_keys) != len(set(link_keys)):
            raise ValueError("duplicate link type keys")
        wf_keys = {w.key for w in self.workflows}
        if len(wf_keys) != len(self.workflows):
            raise ValueError("duplicate workflow keys")
        for t in self.item_types:
            if t.workflow and t.workflow not in wf_keys:
                raise ValueError(f"item type '{t.key}' references unknown workflow '{t.workflow}'")
        tk = set(type_keys)
        for lt in self.link_types:
            for ref in [*lt.sources, *lt.targets]:
                if ref != "*" and ref not in tk:
                    raise ValueError(f"link type '{lt.key}' references unknown item type '{ref}'")
        for loc, labels in self.translations.items():
            if not re.fullmatch(r"[a-z]{2}", loc):
                raise ValueError(f"translations: '{loc}' is not a two-letter language code such as 'de'")
            if len(labels) > 5000 or any(len(k) > 500 or len(v) > 500 for k, v in labels.items()):
                raise ValueError(f"translations '{loc}': at most 5000 labels of up to 500 characters")
        return self

    # --- lookups -----------------------------------------------------------------
    @cached_property
    def _types(self) -> dict[str, ItemTypeDef]:
        return {t.key: t for t in self.item_types}

    @cached_property
    def _links(self) -> dict[str, LinkTypeDef]:
        return {lt.key: lt for lt in self.link_types}

    @cached_property
    def _workflows(self) -> dict[str, WorkflowDef]:
        return {w.key: w for w in self.workflows}

    def item_type(self, key: str) -> ItemTypeDef | None:
        return self._types.get(key)

    def link_type(self, key: str) -> LinkTypeDef | None:
        return self._links.get(key)

    def workflow(self, key: str | None) -> WorkflowDef | None:
        return self._workflows.get(key) if key else None

    def workflow_for(self, type_key: str) -> WorkflowDef | None:
        t = self.item_type(type_key)
        return self.workflow(t.workflow) if t else None

    def structural_link_types(self) -> list[str]:
        return [lt.key for lt in self.link_types if lt.structural]


def load_template_file(path: Path) -> ProjectTemplate:
    with path.open(encoding="utf-8") as fh:
        return ProjectTemplate.model_validate(yaml.safe_load(fh))


def available_templates() -> dict[str, ProjectTemplate]:
    return {t.key: t for t in (load_template_file(p) for p in sorted(TEMPLATES_DIR.glob("*.yaml")))}


def parse_config(data: dict[str, Any]) -> ProjectTemplate:
    return ProjectTemplate.model_validate(data)


def dump_config(template: ProjectTemplate) -> dict[str, Any]:
    return template.model_dump(mode="json", by_alias=True)
