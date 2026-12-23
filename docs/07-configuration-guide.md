# 7 Configuration guide: tailoring Ariadne per customer

A customer's information model is a **process template** — a YAML file in
`backend/almlight/modules/projects/templates/`. New projects copy it; existing projects can change their copy via
*Settings → Information model → Edit as JSON* (managers) or `PUT /api/v1/projects/{key}/config`.

## 7.1 Workflow for a customer engagement

1. Start from `systems-engineering.yaml` (full model) or `lean-requirements.yaml` (requirements & tests only).
2. Copy it to `templates/<customer>.yaml`, give it a new `key` and `label`. Keep customer templates in a private
   repository or deployment overlay — not in this public repository.
3. Rename labels to the customer's language (keys stay technical, labels are what users see).
4. Remove types the customer does not need, add fields they track, adjust workflows and approval rules.
5. If you rename engine-relevant keys (e.g. `verifies`), point `semantics` at the new keys.
6. Validate: the server refuses invalid templates at start-up/project creation (`pytest tests/test_units.py`
   validates the shipped ones).

## 7.2 Reference

```yaml
key: acme_se                 # [a-z][a-z0-9_]*
label: ACME Systems Engineering
revision_scheme: letters     # letters (A, B, …) | numbers (1, 2, …)
category: general            # how the project picker groups the template: general | safety_security (default general)
standards: []                # labels of the standards the template is oriented to, shown in the picker (at most 8, 60 characters)

item_types:
  - key: system_requirement
    label: System Requirement  # English label; other languages in `translations` (or write labels in one language)
    prefix: SYS                # key prefix: SYS-1, SYS-2 …  (unique, uppercase)
    category: requirement      # requirement | architecture | verification | change | document | variability | other
    workflow: requirement      # optional; no workflow = no lifecycle
    change_controlled: true    # revisions only under an open change order
    document: false            # true = can act as a live document (specification)
    fields:
      - {key: priority, label: Priority, type: enum, options: [must, should, could], default: should}
      - {key: asil, label: ASIL, type: enum, options: [QM, A, B, C, D]}
      - {key: rationale, label: Rationale, type: text}
      - {key: drawing_no, label: Drawing no., type: string, pattern: "^D-[0-9]{6}$"}
      - {key: weight_g, label: Weight [g], type: number, min: 0, max: 50000}     # bounds checked by the API
      - {key: effort_total, label: Effort, type: number, formula: "effort_design + effort_test"}  # computed
      - key: criticality                                                       # computed enum from bands
        label: Criticality
        type: enum
        options: [{key: low, label: Low}, {key: high, label: High}]
        classify: {field: effort_total, bands: [[0, low], [40, high]]}
      # types: string, text, integer, number, boolean, date, enum, multienum, tags, user, url, steps, keyvalue
      # computed: formula (number), classify (enum from a number's bands) and matrix (enum from two enums), see 7.2.1
      # steps = ordered list of {step, expected} (test steps); formula: + - * / // % ( ), min, max, abs, round
      # keyvalue = ordered list of {key, value} (e.g. run parameters OS = Linux): at most 50 pairs, keys start with a
      #   letter (letters, digits, _ . -, 64 characters), unique per field; values are text of at most 200 characters
      #   without control characters or ';'. Input may also be {"OS": "Linux"} or the text "OS=Linux; Rig=B" (what the
      #   Excel / CSV export writes). Not usable in queries; shown as key=value in tables and documents.

link_types:
  - key: verifies
    label: verifies
    reverse_label: verified by
    sources: [test_case]
    targets: [system_requirement]   # "*" = any type
    suspect_on_target_change: true  # changes of the target flag the link
    confirm_min_role: contributor   # lowest role that may confirm a suspect link (contributor, reviewer or manager; default contributor)
    structural: false               # true = ordered hierarchy (documents, structures, feature tree)
    acyclic: false
    editable_on_frozen_source: false
    attributes:
      - {key: quantity, label: Quantity, type: integer}

workflows:
  - key: requirement
    label: Requirement lifecycle
    states:
      - {key: draft, label: Draft, category: draft, initial: true}
      - {key: in_review, label: In Review, category: review, frozen: true}
      - {key: approved, label: Approved, category: released, frozen: true, released: true}
    transitions:
      - {key: submit, label: Submit for review, from: [draft], to: in_review}
      - key: approve
        label: Approve
        from: [in_review]
        to: approved
        min_role: contributor          # who may trigger
        comment_required: false
        signature: false               # direct e-signature by the actor
        approval:                      # or: an approval by others
          roles: [reviewer]
          count: 2
          signature: true
          allow_self_approval: false   # four-eyes principle
          reject_to: draft
        guards: []                     # see 7.3
        effects: []                    # see 7.3

semantics:                             # only needed when keys differ from the defaults
  affects_link: affects
  verifies_link: verifies
  satisfies_link: satisfies
  derives_link: derives_from
  requires_link: requires
  excludes_link: excludes
  test_case_types: [test_case]
  test_run_type: test_run
  test_run_template_type: test_run_template  # item type of run templates; null / unknown = templates off
  test_run_template_link: created_from       # link run -> template; both must exist in the model for templates
  test_run_parameters_field: parameters      # keyvalue field of the run type (and of the template)
  stakeholder_types: [stakeholder_requirement]
  element_types: [system_element]
  test_steps_field: test_steps         # steps field of test cases (step-wise execution)
  defect_type: problem_report          # created by "Defect" in a test execution
  risk_type: risk                      # Risks page (fields severity, occurrence, detection, rpn, risk_level, …_after)
  mitigation_link: mitigated_by        # risk -> requirement/element/test
  release_type: release                # Plans page (fields start_date, due_date, goal)
  planned_link: planned_in             # item -> release (set editable_on_frozen_source: true)
  subplan_link: part_of                # iteration / milestone -> release (plan hierarchy)
  dependency_link: depends_on          # schedule dependency successor -> predecessor (timeline)
  dependency_type_attribute: dependency_type  # link attribute: fs | ss | ff | sf (default fs)
  dependency_lag_attribute: lag        # link attribute: lag in working days (negative = lead)
  task_type: task                      # scheduled work packages (fields start_date, due_date, progress)
  estimate_field: estimate             # effort of planned items (load, burn-down by estimate; hours on tasks)
  capacity_field: capacity             # effort available in a plan
  # function orientation (chapter 21): functional chains, evidence per configuration, the shelf
  function_types: [function]           # item types that are functions
  realizes_link: realizes              # element -> function
  chain_type: functional_chain         # item type of a functional chain (null = no chains)
  chain_function_link: delivers        # chain -> the function it delivers
  chain_step_link: involves            # chain -> function / element / interface, one step each
  chain_step_attribute: step           # integer link attribute: position in the chain
  chain_kind_field: chain_kind         # optional display fields: enum "kind" and user "owner" of a chain
  chain_owner_field: chain_owner
  compliance_types: [compliance_requirement]  # requirement types that need evidence
  evidence_types: [compliance_evidence]          # item types that are evidence
  evidence_link: demonstrates          # evidence -> requirement
  evidence_basis_link: based_on        # evidence -> test case / test run
  shelf_link: offered_on               # function -> feature (the shelf matrix)
  shelf_offering_attribute: offering   # link attribute: standard, option, premium …
  function_kind_field: function_kind   # optional display fields of the function types
  function_owner_field: function_owner
  shelf_status_field: shelf_status
  physical_tests_field: physical_tests # integer field of test cases: physical tests one execution costs
  bom_columns: [part_number, supplier] # item fields shown as columns of the BOM and its export (default = these two)
  bom_rollup_fields: []                # number / integer fields summed over the structure (default: none), see 12.7
  local_models_only: false             # true: only local language models, for the assistant and for derivation proposals (19.4, 24.7)
  bom_views: []                        # [{key, label, links: [structural link types]}]: several structures over the same
                                       # items, e.g. engineering and manufacturing (default: none = one implicit view)
  operation_type: null                 # item type of a routing operation (with operation_link; default: none = no routing file)
  operation_link: null                 # link type assembly -> operation (not structural); see 17.7
  operation_sequence_field: sequence   # fields of the operation type the routing file reads (17.7)
  operation_work_center_field: work_center
  operation_setup_time_field: setup_time
  operation_run_time_field: run_time

translations:                          # labels in other languages (English label -> translation), see 16-languages
  de:
    "System Requirement": "Systemanforderung"
    "Submit for review": "Zur Prüfung einreichen"

hidden_pages: [timesheet, boards]      # project pages left out of the menu (default: none), see below

markings:                              # information classification levels, lowest first (default: none), see below
  - {key: public,                label: Public,                color: green}
  - {key: internal,              label: Internal,              color: blue}
  - {key: confidential,          label: Confidential,          color: orange}
  - {key: strictly_confidential, label: Strictly confidential, color: red, text: "Strictly confidential - do not pass on"}
```

**Markings.** `markings` names the classification levels of the customer's scheme, lowest first. A level has a `key`
(letters, digits, underscore; unique), a `label` (translatable like any label), a `color` from the fixed palette
(`gray`, `green`, `blue`, `cyan`, `yellow`, `orange`, `red`, `grape`) and an optional `text` that replaces the label in
page headers, footers and banners. At most 10 levels. The model alone does nothing: a manager sets the project's
default marking in *Settings → Information model* (4.18), and an item type can carry its own marking when
`semantics.marking_field` names an **enum** field whose option keys are all level keys:

```yaml
semantics:
  marking_field: marking               # enum field of the item types; each option key must be a level key
```

An unknown level, a `marking_field` that is not an enum field of an item type, or an option that is not a level is
refused when the model is saved. The marking is **labelling, not access control** ([ADR-0050](adr/0050-marking-is-labelling-not-access-control.md)).
The shipped *Systems Engineering* template carries the four levels above (with German labels) and binds nothing: no
default and no `marking_field`, so nothing is stamped until a manager sets a marking. The other shipped templates do
not carry the block; a project adds it in *Settings → Information model* or through a template of its own.

`hidden_pages` keeps a project's menu to what its process needs. It names pages by their path segment under
`/p/{key}/`: `activity`, `documents`, `structure`, `architecture`, `traceability`, `code`, `evidence`, `chains`,
`shelf`, `changes`, `verification`, `risks`, `matrices`, `variants`, `baselines`, `connectors`, `plans`, `timeline`,
`boards`, `timesheet`, `reports`, `structure-compare`. The dashboard, the items (every item page lives under them) and the settings (where the key is
changed back) cannot be hidden; an unknown or repeated name is refused. A hidden page leaves the side menu and the app
launcher, and the buttons that lead to it from the dashboard, Plans and Settings disappear. Its **address keeps
working**, so a deep link — from a dashboard figure, a document view, a code reference or a search hit — still opens
it. Hiding is presentation only: the routes, the API, the data and the permissions stay as they are, so it is no
access control. The shipped
templates hide nothing; a customer demo uses it to show only the pages its story needs
([chapter 22](22-solution-library.md#223-trimming-the-menu-of-a-demo)).

Engine features appear only when their bindings exist in the model: without a `risk` type there is no Risks page,
without `release` and `planned_in` no Plans page, without `task`/`depends_on` the timeline shows plans only; without
the dependency attributes every dependency is finish-to-start without lag. Resource load and levelling read the task
estimate as hours; the capacity per person is the member's *hours per day* (Settings → Members). The
release field `kind` (`release`, `iteration`, `milestone`) controls how a plan is shown. BOM columns come from the attributes `quantity`, `unit`,
`find_number`, `effective_from` and `effective_to` of the structural link. The function-orientation
views follow the same rule: the evidence view needs an evidence type, a compliance type and the evidence link, the
chain view the chain type and the step link, the shelf the shelf link; a project whose model binds none of them
reports `{"enabled": false}` for all three (see [chapter 21](21-function-orientation.md)). Evidence without an
applicability expression (or with one that cannot be read or names an unknown feature code) is never reusable for a
configuration, whatever the 150 % default for other items.

The shipped template (version 5) also contains the ISO 26262 **hazard** type: integer fields `s` (0–3), `e` (0–4)
and `c` (0–3), `asil_score` with the formula `min(s, 1) * min(e, 1) * min(c, 1) * (s + e + c)` and `asil` classified
from it (`[[0, qm], [7, a], [8, b], [9, c], [10, d]]` — the ISO 26262-3 table expressed as bands), plus `asil`,
`safe_state` and `ftti` on system and subsystem requirements. The medini analyze connector and ReqIF imports fill them.

A suspect link is cleared by *confirming* it after the changed target has been reviewed. `confirm_min_role` sets,
per link type, the lowest project role that may do so (`contributor`, `reviewer` or `manager` — a `viewer` cannot
change anything and is refused with a validation error). The server enforces it on every path: confirming, but also
changing or removing a link that is suspect, because deleting it and creating it again would otherwise clear the flag
without the role. The confirm action is offered in the user interface only to a user whose role meets it. Links that carry weight
in an approval should ask for more than the default: in the `function_oriented` template the evidence links
`demonstrates` and `based_on` need a `reviewer`, because confirming one turns an evidence status from *to be rechecked* back into
*available* ([chapter 21](21-function-orientation.md)).

State categories: `draft`, `review`, `released`, `obsolete`, `open`, `in_progress`, `closed`. Flags:
`frozen` locks content and owned links; `released` marks the released version and enables *Revise*;
`implementation_open` (change orders) allows revising affected items under it.

**Template category.** `category` (`general`, the default, or `safety_security`) and `standards` only affect the
project picker: `GET /api/v1/templates` returns the templates in the user's language (the template's own
`translations`), general ones first, and the picker groups them under *General* and *Safety & Security*. A project keeps
working without either key (stored models lack them). The category is a label for choosing a template; it does not
switch anything on in the engine. A template of the *Safety & Security* category carries a fixed note in the picker: it
structures the work products of the standards and does not make a product compliant.

### 7.2.1 Computed fields: formula, classify, matrix, scored options

A computed field is calculated by the server on every save, in the order the fields are defined; input for it is
ignored, forms show it read-only and update it while typing. An existing item is not recalculated when the model
changes; it is refreshed when it is saved the next time (the rating matrices page counts such items as *stale*).

| Kind | Result | Reads | Use for |
|---|---|---|---|
| `formula` | number | numbers, and enum fields whose options carry a score | sums, products, `max` of several ratings |
| `classify` | enum | one number | bands (a score into a level) |
| `matrix` | enum | two enum fields | a rating from a table (impact x feasibility -> risk value) |

**Scored options.** An enum option may carry `value`. A formula that reads the enum field computes with the option's
score, so a form offers a drop-down instead of a raw integer. A formula may read an enum only when **every** option
has a score (the model is refused otherwise and names the options without one). The stored value stays the option key;
a missing input, or an option that no longer exists, leaves the formula empty, so a missing factor shows "not rated"
instead of a wrong number.

**Matrix.** A matrix field is an enum whose value is looked up in a table by two other enum fields of the same item
type:

```yaml
- key: impact_level                   # a number made an enum first: chain instead of putting bands in the matrix
  label: Impact level
  type: enum
  options: [{key: negligible, label: Negligible}, {key: moderate, label: Moderate},
            {key: major, label: Major}, {key: severe, label: Severe}]
  classify: {field: impact_overall, bands: [[0, negligible], [1, moderate], [2, major], [3, severe]]}
- key: risk_value
  label: Risk value
  type: enum
  options:                            # results in ascending severity; the colours drive the heat map
    - {key: r1, label: "1", color: gray}
    - {key: r2, label: "2", color: green}
    - {key: r3, label: "3", color: yellow}
    - {key: r4, label: "4", color: orange}
    - {key: r5, label: "5", color: red}
  matrix:
    rows: impact_level                # an enum field of the same type (computed ones must be defined EARLIER)
    cols: attack_feasibility
    after: residual_risk_value        # optional: the matrix field that shows the state after treatment (heat map)
    table: &risk_table                # EXAMPLE per the organisation's risk policy; YAML anchors give reuse
      negligible: {very_low: r1, low: r1, medium: r1, high: r1}
      moderate:   {very_low: r1, low: r2, medium: r2, high: r3}
      major:      {very_low: r1, low: r2, medium: r3, high: r4}
      severe:     {very_low: r1, low: r3, medium: r4, high: r5}
```

Rules, each refused with a message that names the field and the cells when the model is saved
(`PUT /projects/{k}/config`, template updates and project creation use the same check):

- `matrix` only on an `enum` field, never together with `formula` or `classify`; `rows` and `cols` are two different
  enum fields of the same type, not the field itself, and not a number, text or multi-select.
- The table is **complete**: every row option x column option has a result, no unknown row or column keys, every result
  is an option of the field. A "not applicable" cell is an explicit result option, never a hole. Removing an option a
  table uses is refused.
- Order: a computed axis (a classify field, or another matrix) must be defined before the matrix field. This also rules
  out cycles. Input enums may be anywhere. The output of one matrix can be an axis of the next (chaining gives an N-
  dimensional lookup, every intermediate rating stays a visible, queryable field).
- At most 20 options per axis and 400 table cells.
- Evaluation: no value for a missing input or an option that no longer exists (no error, the item is "not rated").
  Filtering works on the stored option (`field.risk_value:r4`); sorting an enum field uses the **order of its
  options**, so declare options in ascending severity.

The calibration values of the shipped templates are examples per an organisation's policy; the organisation replaces
them with its own. Settings → Information model shows each table as a read-only grid (*Rating tables*); the
**Rating matrices** page (`/p/{key}/matrices`) shows, per matrix field, how many items sit in each cell, before and
after treatment when `after` is set. The page appears when the model has at least one matrix field and can be hidden
like the others (`hidden_pages: [matrices]`). Decision record: [ADR-0038](adr/0038-rating-matrices-scored-options-and-template-categories.md).

## 7.3 Guards and effects

| Guard | Blocks until |
|---|---|
| `contained_items_released` | all items below this item (structural links) are released or obsolete |
| `has_affected_items` | at least one `affects` link exists |
| `affected_items_revised` | every affected item with action `revise` has a revision under this change order; `add` items are new |
| `all_records_executed` | the test run has records and none is `not_run` |

| Effect | Does |
|---|---|
| `release_affected_items` | moves affected items **of the change order's own project** to their released state (action revise/add) or obsolete state (action obsolete). An affected item of another project (a cross-project `affects` link) is never moved: its states, roles and approvals are that project's, and the order may have read access only. It stays untouched, does not block the order (guards skip it), and is listed in the transition response (`left_to_their_projects`: item, project, "Release it in its own project") and in the audit trail (`item.release_left`); release it in its own project |

## 7.4 Conventions the engine relies on

- Features: item types in category `variability` with a `code` field; variants: same category with a `selection`
  (tags) field; feature tree via a structural link type.
- Structure views use the structural link type(s) and the `level` field of element types (product root = `level: product`).
- BOM columns and roll-up: `bom_columns` lists item fields (by key) the BOM table and its export show; `bom_rollup_fields`
  lists `integer` / `number` fields that are summed over the structure (mass, cost, power ...). Both are checked when the
  model is saved: a key that no item type defines is refused, so is a summed field that is not a number in some item
  type (a text or an enum cannot be summed), a field that cannot sit in a table cell (`steps`, `diagram`, `keyvalue`)
  and a column key that is a column of the BOM file itself (`level`, `key`, `type`, `title`, `state` ...). The
  default columns `[part_number, supplier]` are kept even in a model that has no such field (the BOM leaves them
  out). A summed field is always a column. A unit is not a setting: write it in the label (`Mass [g]`); the BOM shows
  what is in square or round brackets at the end of the label as the unit of the column and never converts. The rule
  of the sum is in [12.7](12-engineering-backbone.md#127-bill-of-materials-effectivity-and-where-used).
- Structure views: `bom_views: [{key, label, links: [...]}]` names the structures of the product, each made of its own
  structural link type(s) (e.g. `contains` for engineering, `assembled_from` for manufacturing). Checked when the model
  is saved: at most 8 views, unique keys, only existing **structural** link types, a link type in one view only, at
  least one link type per view. The first view is the default. Absent = one implicit view over every structural link
  type - nothing changes. A link type for a second structure normally has the same line attributes as the first
  (`quantity`, `unit`, `find_number`, effectivity) and, when its lines may sit on released elements,
  `editable_on_frozen_source: true`. What each part of the engine does with the views: [12.7](12-engineering-backbone.md#structure-views-structure-compare-and-derive-by-reference).
- Test runs may have a `variant` field (variant key) for variant-specific verification status.

## 7.4a Derivation rules: engineering knowledge as data

The template block `derivation_rules` holds rules such as "a mechanical component realises a protection function and
implies an environmental requirement". They are evaluated over a structure or a query, shown as exact proposals and
applied by a person; a rule that does not fit the model is refused when the model is saved. Syntax, placeholders,
re-run semantics and limits are in [chapter 24](24-derivation-rules.md).

## 7.5 Changing the model of a live project

The server checks compatibility before accepting a new configuration:

- item types, link types and states that are in use cannot be removed;
- prefixes of item types in use cannot change;
- new fields, types, states, transitions and link types can be added at any time;
- removed fields disappear from the UI; old values remain in the version history.
- a marking level that is in use (the project's default marking, a value of the `marking_field` on an item or in an
  older version) cannot be removed; the levels' order can be extended but a used level keeps its key.

Each accepted change increments the project's configuration version and is audited.

**Template updates.** When the shipped template gains new item types, fields, link types, link attributes or
workflows (and marking levels), *Settings → Information model* lists them for existing projects; a manager takes them over in one step.
Only additions are applied — the project's own changes are never overwritten — and the result passes the same
compatibility check as any model change (API: `GET`/`POST /projects/{k}/template-updates`).
