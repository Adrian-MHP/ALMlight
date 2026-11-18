# 21 Function orientation: functional chains, evidence per configuration and the shelf

A manufacturer of a regulated product that sells configurations of a product line into several markets — a maker
of building technology, industrial drives, medical devices, rail components or machinery asks the same — has three
recurring questions that the generic traceability pages answer only in pieces:

1. *Which of the evidence we already have is valid for this new configuration, and what does that save us in
   physical tests?*
2. *Does the function the customer sees reach all the way down to elements, tests and evidence — and where does
   the chain break?*
3. *Which function building blocks do we offer on which platform or offer level, and how ready are they?*

Ariadne answers them with three **read-only views over the item and link model**. They store nothing, add no
table and no migration; they are bound to the project's information model through `semantics` keys, and a project
whose model does not bind a view does not offer it (see [ADR-0036](adr/0036-function-orientation-as-views.md)).

| View | Answers | API |
|---|---|---|
| [Evidence per configuration](#212-evidence-per-configuration) | per compliance requirement: evidence *available*, *to be rechecked*, *in progress* or *missing*; physical tests reused or open; the nearest other configurations | `/functional/evidence` |
| [Functional chains](#213-functional-chains) | per chain: requirements, functions, steps, tests and evidence with status, and the gaps | `/functional/chains` |
| [The shelf](#214-the-shelf) | function building blocks against the features they are offered on, with the evidence readiness per cell | `/functional/shelf` |

## 21.1 What you need in the model

The views read *item types* and *link types* of the project through the `semantics` block of the information model
([07](07-configuration-guide.md#72-reference)). Every key has a default, so a template that uses these names needs
no entry.

| Key | Default | Meaning |
|---|---|---|
| `function_types` | `[function]` | item types that are functions (chain functions, the shelf rows) |
| `realizes_link` | `realizes` | element → function |
| `chain_type` | `functional_chain` | the item type of a functional chain; `null` switches the chains off |
| `chain_function_link` | `delivers` | chain → the function it delivers |
| `chain_step_link` | `involves` | chain → function, element or interface: one step |
| `chain_step_attribute` | `step` | integer attribute of the step link: the position in the chain |
| `chain_kind_field` | `chain_kind` | enum field of the chain type shown as its kind (optional) |
| `chain_owner_field` | `chain_owner` | user field of the chain type shown as its owner (optional) |
| `compliance_types` | `[compliance_requirement]` | requirement types that need evidence |
| `evidence_types` | `[compliance_evidence]` | item types that are evidence |
| `evidence_link` | `demonstrates` | evidence → requirement |
| `evidence_basis_link` | `based_on` | evidence → test case or test run it rests on |
| `shelf_link` | `offered_on` | function → feature |
| `shelf_offering_attribute` | `offering` | attribute of the shelf link: how it is offered (standard, option, premium …) |
| `function_kind_field` | `function_kind` | enum field of the function types shown as the kind (optional) |
| `function_owner_field` | `function_owner` | user field of the function types shown as the owner (optional) |
| `shelf_status_field` | `shelf_status` | enum field of the function types: maturity as a building block (optional) |
| `physical_tests_field` | `physical_tests` | integer field of test cases: physical tests one execution costs |

Existing keys are reused: `satisfies_link`, `derives_link`, `verifies_link`, `test_case_types`.
Features and variants follow the convention of [chapter 7.4](07-configuration-guide.md#74-conventions-the-engine-relies-on)
(category `variability`, a `code` field for features, a `selection` field for variants).

**A view is offered only when its bindings exist in the project's model:**

| View | Needs |
|---|---|
| Chains | the chain item type and the step link |
| Evidence | at least one evidence type, at least one compliance type, and the evidence link |
| Shelf | the shelf link |

Otherwise the endpoint answers `{"enabled": false}` — as the risk and plan views do. A project from the generic
`systems-engineering` template binds none of them and reports all three as disabled.

## 21.2 Evidence per configuration

A **configuration** is a stored variant (a selection of feature codes) or an **ad-hoc selection** typed or sent in
— for example in the offer phase. For it, the view lists every *compliance requirement that applies* and says
whether evidence for it is usable here.

- **Evidence is an item** with an **applicability expression** over feature codes — the same mechanism as for the
  150 % model ([ADR-0008](adr/0008-variants-150-model.md)). The expression is part of the item version and is
  frozen when the evidence is released, so "valid for these configurations" is written, reviewed and approved
  like the evidence itself.
- Per requirement the page shows the status, the evidence with its state and scope, the test cases and the
  functions that satisfy it. Evidence that exists but is **not valid for this configuration** is still listed,
  marked as not applicable with its expression — "it exists, but only for …" is the most useful hint for the
  engineer.
- The header shows how many compliance requirements are available, to be rechecked, in progress or missing, the
  **reuse rate**, and how many **physical tests** can be reused and how many stay open.
- The **nearest configurations** — the other variants most similar to the selection, with their own reuse
  rate — show where the closest existing evidence lives.

## 21.3 Functional chains

A **functional chain** is an item. It *delivers* one or more functions and *involves* ordered steps — functions,
elements and interfaces — through which the function is realised: a load path, an energy or signal flow, an
operation. The view assembles, step by step, the requirements these functions and steps satisfy, the tests that
verify them and the evidence that demonstrates them, with a **status per node** and the **gaps**.

- The **list** shows every chain with a roll-up: counts, the worst verification status, the worst evidence status,
  the number of gaps and of suspect links.
- The **chain page** shows five columns — requirements, functions, steps, tests, evidence — and the links between
  the nodes, so that it can be drawn.
- With a configuration chosen, what does not apply is left out and counted; evidence stays visible, marked as
  not applicable.

A chain is **never a `contains` parent**: it must not appear in the bill of materials, where-used or the reuse
rate. It only *refers* to functions, elements and interfaces.

## 21.4 The shelf

The **shelf** is a matrix of *function building blocks* against the *features* (platforms, offer levels,
options) they are offered on. A cell shows how the function is offered (`standard`, `option`, `premium` — the
value of the link attribute) and how ready its evidence is across the stored configurations that contain the
feature: *available*, *partial*, *missing*, or *none* (no configuration to judge, or nothing that needs evidence).
An empty cell means *not offered*.

## 21.5 The rules

These rules are the specification. They are implemented in `backend/almlight/modules/functional/service.py`
and pinned by `backend/tests/test_functional.py`.

### 21.5.1 Applicability, and why evidence is different

For a selection *S* (a set of feature codes) an item's applicability expression is evaluated as everywhere in the
engine: **no expression applies to every selection.** Without any selection — a chain view called without a
variant — nothing is filtered by an expression and every requirement, function, step and test case counts as
applicable; **evidence is the exception** (below).

**An expression with a defect** must not make anything drop out of a view silently. There are two kinds, told apart
by `applicability_issue`:

| `applicability_issue` | Meaning | How it arises |
|---|---|---|
| `unreadable` | the expression cannot be parsed | the API refuses one, but a direct change, an import or a later change of the grammar can leave one behind |
| `unknown_code` | it names feature codes that are not in the project's feature model (`unknown_codes` lists them, sorted) | the realistic case: `OUTDOR` for `OUTDOOR` is syntactically fine and is stored, but it can never hold |

Both are treated the same way. For requirements, functions, steps and test cases the item **counts as applying** to
every selection — a compliance requirement with such an expression is counted and needs evidence like any other —
and it is **flagged**: `applicability_error: true`, the count `invalid_applicability` in the evidence summary, the
gap `applicability_invalid` in the chain view. Evidence with such an expression is never applicable (below). A
project whose model has no feature types has no codes that could be unknown: only unreadable expressions are
flagged there. The feature model's codes are those of the items of the feature types, obsolete features included.

**Evidence is the one exception.** For a requirement, a function or a test case, "no expression" is the safe
direction. For evidence it is not: an accepted report without a scope would count as valid for every
configuration. So:

> Evidence *E* is **applicable** only if it has a **non-empty** applicability expression **that is sound** (readable,
> naming only existing feature codes) — and, **with a selection *S*, that expression also holds for *S***.

This holds **also without a selection**: a chain view called without a variant does not filter evidence by an
expression, but evidence without a sound scope still never counts. What the status then means is weaker, and the
responses say so with `evidence_scope`:

| `evidence_scope` | When | What `available` means |
|---|---|---|
| `configuration` | a variant was chosen | accepted evidence exists whose scope holds for that configuration |
| `any` | no variant | accepted evidence exists **for at least one scope** — not that it is valid for a particular configuration |

A page must word the status accordingly when the scope is `any` (and the assistant tool does).

Evidence with a defective expression is likewise never applicable (`applicable: false`,
`applicability_error: true`, and the `applicability_issue`). Evidence without an expression is still returned for its requirement, with
`applicable: false` and `unscoped: true`; it never contributes to *available*, *recheck* or *in progress*, with or
without a selection. The evidence summary counts such evidence as `unscoped_evidence` so that the page can warn, and
the chain view reports the gap `evidence_unscoped`. The view reports; it never changes the evidence.

Link applicability (an expression on a `demonstrates` link) is not evaluated: the scope of evidence is the
expression on the evidence item.

### 21.5.2 The evidence status of a compliance requirement

- A **compliance requirement** *R* is an item whose type is in `compliance_types`, not deleted and not in an
  obsolete state. It **applies** when its own applicability holds for *S*.
- **Evidence** is an item whose type is in `evidence_types`, not deleted and not obsolete, with an
  `evidence_link` to *R*. It is **released** when its state has `released: true`.
- The status of *R*, the first match wins:

| Status | When |
|---|---|
| `available` | some applicable evidence is released, its link to *R* is not suspect and the links to its basis are not suspect |
| `recheck` | some applicable evidence is released, but every such one has a suspect link to *R* (the requirement changed after the evidence was linked) or a suspect link to its basis (the test case, run or document it rests on changed after the link was made) |
| `in_progress` | applicable evidence exists, but none is released |
| `missing` | otherwise — including evidence that exists only for other configurations, or without a scope |

Evidence that demonstrates *R* but is not applicable is returned with `applicable: false`, its `applicability`
and the `unscoped` flag. An evidence entry carries `suspect` (the link to *R*) and `basis_suspect` (a link of the
`evidence_basis_link` type from the evidence is suspect, also when the basis lies in another project).

A suspect link is cleared by *confirming* it; the role needed is the `confirm_min_role` of the link type
([07](07-configuration-guide.md#72-reference)). Because confirming an evidence link turns *recheck* back into
*available*, the evidence link types should ask for a reviewer; the `function_oriented` template does so for
`demonstrates` and `based_on`. The views do not enforce it — the links service does, on every path (confirming, and also changing or removing a suspect link). The **reuse rate** is `available / requirements`, rounded half up, `null` when no
compliance requirement applies.

### 21.5.3 Physical tests

A test case *T* (type in `test_case_types`, not obsolete) that verifies at least one **applying** compliance
requirement and whose own applicability holds for *S* counts **once**, with the integer in
`physical_tests_field` (missing = 0):

- as **reused** when *every* applying compliance requirement it verifies is `available`,
- otherwise as **open**.

A test case that verifies two requirements is never counted twice. A test case that applies to *S* but verifies
no compliance requirement is not counted; a test case that does not apply to *S* is listed in the requirement's
rows with `counted_as: null`. A test case whose expression is defective (unreadable or naming an unknown code) counts as applying (reused or open
by the normal rule) and is flagged `applicability_error`.

### 21.5.4 The nearest configurations

For every other variant (not obsolete) the **Jaccard similarity** of the two selections, `|A ∩ B| / |A ∪ B|`, is
computed; variants with nothing in common are not near. The five most similar are returned, ties in the order of
creation, each with its own reuse rate and the feature codes that differ. For an ad-hoc selection every stored
variant is compared, identical ones included.

### 21.5.5 Test status in these views — a decision and its limit

The status of a test case here is its **latest result in any test run**, with the usual rules: no result is
`not_run`, a failed or blocked result is `failed`, a result recorded for an older version of the test case or on a
suspect `verifies` link is `retest`, a pass is `passed`. A requirement's verification status is the worst of its
(applicable) test cases: `failed` > `retest` > `not_run` > `passed`, `none` without tests.

The test run's `variant` field is **deliberately not used** here. The master's Verification and Traceability
pages are variant-aware: a campaign recorded for configuration A never counts for configuration B. In these
views the validity scope is carried by the **evidence's applicability**, not by the run — a variant-aware test
status would show "not run" next to "evidence available" for a configuration that is covered by a similarity
statement, and raise false `test_not_passed` gaps. The limit: if a test only passed on a sample of another
configuration, these views do not know; the evidence that rests on it has to say so in its scope. The master's
pages keep their variant-aware behaviour unchanged.

### 21.5.6 How a chain is assembled

With a selection, items whose applicability does not hold are **left out** and counted (`excluded`); an item that
is reached only through a left-out requirement is left out with it. An item whose expression is defective (unreadable, or naming a feature code that does not exist) is
**not** left out: it stays visible, flagged, with the gap `applicability_invalid`. Obsolete requirements, test cases
and evidence are not part of the picture.

| Column | Contents |
|---|---|
| **functions** | the targets of `chain_function_link`, plus their descendants over the structural link types, restricted to `function_types`, in tree order |
| **steps** | the targets of `chain_step_link`, ordered by the integer in `chain_step_attribute` (missing last, then by key), each with its link attributes (`step`, `role`); a step may be an element, an interface or a function |
| **requirements** | every requirement-category item that a function or a step satisfies, plus everything those derive from (`derives_link`, transitively upwards); `compliance: true` for `compliance_types` |
| **tests** | test cases that verify any of those requirements, functions, steps or the chain itself |
| **evidence** | evidence that demonstrates any of those requirements, or is based on (`evidence_basis_link`) any of those tests |

**Node status.** Requirements, functions and steps: the verification status. Compliance requirements also carry
`evidence_status` (`available`, `recheck`, `in_progress`, `missing`). Tests: their latest result's status.
Evidence: `not_applicable` (does not apply, or no scope), `in_progress` (applicable, not released), `recheck`
(applicable, released, a `demonstrates` link into the chain or a link to its basis is suspect), `available`. Without a
variant (`evidence_scope: any`) `available` means "accepted, scoped evidence exists for at least one scope".

**Roll-up.** `verification` is the worst status among the chain's requirements that have tests, `none` when none
has. `evidence_status` is the worst among its compliance requirements — `missing` > `recheck` > `in_progress` >
`available` — and `not_required` when it has none.

A node of the evidence column also carries `released`, `applicable`, `applicability`, `unscoped`, `suspect` (a
`demonstrates` link into the chain), `basis_suspect`, `demonstrates` and `based_on` (item keys).

**Edges** are the real links between the returned nodes (and from the chain itself), only of the link types used
in the assembly: `chain_function_link`, `chain_step_link`, `satisfies_link`, `derives_link`, `verifies_link`,
`evidence_link`, `evidence_basis_link`, `realizes_link` and the structural links between functions.

### 21.5.7 Gaps

Gaps are **codes**, not sentences; the page translates them.

| Code | Reported for | When |
|---|---|---|
| `function_without_requirement` | a function | it satisfies no requirement of the chain |
| `function_without_element` | a function | no element realises it (`realizes_link`) and it is not a step |
| `requirement_without_test` | a requirement | no test case verifies it |
| `test_not_passed` | a test case | its status is not `passed` |
| `compliance_without_evidence` | a compliance requirement | its evidence status is `missing` |
| `evidence_in_progress` | a compliance requirement | its evidence status is `in_progress` |
| `evidence_recheck` | a compliance requirement | its evidence status is `recheck` |
| `evidence_unscoped` | a piece of evidence | it has no applicability expression |
| `suspect_link` | the source of a link | a link between the returned nodes, or from the chain, is suspect |
| `step_without_order` | a step | its link has no integer in `chain_step_attribute` |
| `applicability_invalid` | any node of the chain (requirement, function, step, test, evidence) or the chain itself | its applicability expression is defective: it cannot be read, or names a feature code that is not in the feature model; the gap carries the `applicability` text, the `applicability_issue` (`unreadable` or `unknown_code`) and the `unknown_codes` |

`requirement_without_test` is reported for every requirement of the chain, also for high-level ones that are
verified through the requirements derived from them: filter by type on the page if that is not wanted.

### 21.5.8 The shelf

- **Columns** are the features that are the target of at least one shelf link from a function, in the order of
  the feature model (depth first, children as stored).
- **Rows** are the functions (not obsolete) with at least one such link: the building blocks on the shelf.
- A **cell** has `offered` (a shelf link exists), `offering` (the link attribute), `configurations`, `evidenced`
  and `status`. For an offered cell, `configurations` is the number of (not obsolete) variants whose selection
  contains the column's feature code and for which the function's own applicability holds; `evidenced` is the
  number of them in which **every applying** compliance requirement of the function is `available` (a
  configuration in which none of its requirements applies is evidenced vacuously). `status` is `available` (all),
  `partial`, `missing` (none), or `none` (no configuration, or the function has no compliance requirement).
- The **compliance requirements of a function** are those satisfied by the function itself, by its descendant
  functions, or by an element that realises any of them.
- The row's `evidence_status` is the roll-up of its offered cells; `shelf_status` is the manually maintained
  maturity field and is shown beside it, so that a contradiction is visible.

## 21.6 The API

All endpoints are under `/api/v1/projects/{project_key}/functional`, tagged `functional`, and readable by every
project member (a viewer included); a non-member gets the same refusal as on any project endpoint. They write
nothing, also the `POST`. Interactive documentation: `/api/v1/docs`.

| Endpoint | Purpose |
|---|---|
| `GET /evidence?variant=` | evidence per compliance requirement for a stored variant; without `variant` only the list of variants (for a picker) |
| `POST /evidence` `{"selection": ["PRO", "OUTDOOR"]}` | the same for an ad-hoc selection (at most 500 codes of 100 characters) |
| `GET /chains?variant=` | every chain with a roll-up |
| `GET /chains/{chain_key}?variant=` | one chain, assembled |
| `GET /shelf` | the matrix |

An unknown variant key, a variant of another project, a chain key that does not exist in the project and an item
that is not a chain answer `404`; `error.details.entity` says which it was (`variant` or `chain`), so that a page can
say "configuration not found" rather than "chain not found". A selection that violates the feature model is **not** an error: the messages of
the feature-model check come back in `errors` and the view is computed all the same.

**Evidence response** — `enabled`; `variant` (`{key, title}` or `null`); `selection` (sorted codes); `errors`;
`summary` (`requirements`, `available`, `recheck`, `in_progress`, `missing`, `reuse_pct`, `physical_tests_reused`,
`physical_tests_open`, `unscoped_evidence`, `invalid_applicability` — the number of counted compliance requirements
whose expression is defective); `rows`; `nearest`; `variants` (`key`, `title`, `selection`,
`reuse_pct`, `requirements`, `missing`, `errors` — the number of violations of the feature model in the
selection; **only in the response without `variant` or selection** — the listing computes the evidence of every
variant, so a request for one configuration does not build it again; a page asks for it once, for the picker).
`variant` is `{key, title, obsolete}`: an obsolete variant can still be
asked for, and says so; it is not offered in the `variants` lists. A row has `requirement` (`key`,
`title`, `type`, `type_label`, `state`, `state_label`, `fields`, `applicability`, `applicability_error`, `applicability_issue`, `unknown_codes`), `status`,
`evidence` (`key`, `title`, `state`, `state_label`, `released`, `applicable`, `applicability`, `unscoped`, `suspect`,
`basis_suspect`, `applicability_error`, `applicability_issue`, `unknown_codes`), `tests` (`key`, `title`, `status`, `physical_tests`,
`counted_as`, `applicable`, `applicability`, `suspect`, `applicability_error`, `applicability_issue`,
`unknown_codes`) and `functions` (`key`,
`title`: the functions that satisfy the requirement directly). `nearest` has `key`, `title`, `similarity` (0–1),
`shared` (the number of shared codes), `only_selected`, `only_variant`, `reuse_pct`.

**Chain list response** — `enabled`, `variant` (`{key, title, obsolete}`), `selection`, `errors` (the violations of
the feature model in the chosen variant's selection, as the Variants page words them; `[]` without a variant),
`evidence_scope` (`any` | `configuration`, see 21.5.1), `variants` (`key`, `title`, `errors` — the number of violations
per variant), `chains`: `key`, `title`,
`type`, `type_label`, `state`, `state_label`, `kind`, `kind_label`, `owner` (`id`, `username`, `display_name`),
`applicable`, `applicability`, `applicability_error`, `applicability_issue`, `unknown_codes`, `functions` (the
delivered ones), and the counts `steps`, `requirements`, `tests`,
`evidence`, `gaps`, `suspect_links`, with `verification` and `evidence_status`.

**Chain response** — `enabled`, `chain` (the list entry plus `fields`), `variant`, `selection`, `errors`,
`evidence_scope`, `variants` (as in the list),
`columns` (`id` = `requirements` | `functions` | `steps` | `tests` | `evidence`, `label`, `nodes` with `key`,
`title`, `type`, `type_label`, `state`, `state_label`, `status`, `applicability_error`, `applicability_issue`, `unknown_codes` and the extras of the
column), `edges` (`from`,
`to` as item keys, `type`, `label`, `suspect`), `gaps` (`kind`, `key`, `title`, `type`, and for a suspect link
`target`, `link_type`, `link_label`, for a defective expression `applicability`, `applicability_error`,
`applicability_issue`, `unknown_codes`), `summary` and `excluded`.

**Shelf response** — `enabled`, `columns` (`code`, `key`, `title`), `functions` (`key`, `title`, `kind`,
`kind_label`, `shelf_status`, `shelf_status_label`, `owner`, `state`, `state_label`, `parent`,
`compliance_requirements`, `evidence_status`, `cells` keyed by feature code) and `summary` (the counts of functions,
features, offered cells and their statuses, `variants`, and `invalid_configurations` — how many of the counted variants
violate the feature model).

A configuration that violates the feature model is **computed all the same**, everywhere; `errors` is how the
views tell the reader. The evidence view has returned `errors` from the start; the chain views and the variant lists
do so as well, and the shelf counts the violating variants.

## 21.7 Scope, limits and what the views do not decide

- **Everything is scoped to the project.** Only items of the project are loaded, and a link counts only when both
  of its ends are such items: a link from or to another project — a cross-project `verifies` or `demonstrates`,
  say — never contributes a node, a status or a count. (The master's Verification page reads the test cases of
  every project that link to a requirement; these views do not.)
- **No solving of feature models.** A selection is checked against the feature model as given
  ([ADR-0008](adr/0008-variants-150-model.md)); the views do not compute valid configurations or derive shelf
  classifications.
- **Evidence validity is exactly the applicability expression someone wrote and approved.** The views do not
  judge whether an expression is *right*; an unscoped report or one with a defective scope (unreadable, or naming a feature code that does not exist) is
  never reused, and a requirement with a defective scope does not drop out of the evidence view but is counted and
  flagged. An expression that is sound but *wrong* — it names an existing code, just not the one that was meant —
  cannot be detected.
- **The views report; they never decide that an analysis may replace a test.** Whether a similarity statement or
  a simulation is accepted as a means of compliance is the certifying body's and the responsible engineer's decision,
  recorded as an approved piece of evidence. Ariadne shows what that record says.
- A test result for a configuration other than the one asked for still counts (21.5.5).
- The shelf shows the stored configurations only; a function that is not offered anywhere is not on it. Not
  offering a function is the absence of a link and is not checked against the feature model's constraints.
- The views compute on request from the current state of the model. A baseline is not a view of the past: for an
  audit trail use baselines and the item history.

## 21.8 Pages

The three views have a page each, in the project navigation under **Function orientation**. An entry (and the launcher
tile) appears **only where the project's model binds that view**; a project of the generic templates has no such group.
Reached by its address, a page for a view whose bindings are missing shows a short notice instead of data. A
configuration in the address (`?variant=`) that does not exist — it was deleted, or mistyped — is reported as such
("Configuration … not found") with a way back, not as a missing chain and not as a blank page.
Everything on them is a read of the API of [21.6](#216-the-api); nothing can be changed there.

### 21.8.1 Evidence reuse

`/p/{project}/evidence` — *for this configuration: which evidence do we have, what is in work, what must be
demonstrated anew, and what does that mean in physical tests?*

- **Choose the configuration** at the top: a **stored** configuration, or a **free selection** of features
  from the feature model (the offer phase — nothing is stored; the result is computed from the stored evidence). A
  stored configuration can be taken over as the start of a free selection. A selection that breaks the feature
  model shows the model's messages in a red box, and the result below is computed all the same. Before a
  configuration is chosen the page lists every stored one with its reuse rate; a configuration that violates the
  feature model is marked *invalid* in that list and in the picker. A configuration that has become obsolete can
  still be asked for (by its key); the page then says that it is obsolete, and it is no longer offered in the lists.
- **The tiles** are the summary: requirements that apply, *in place*, *in work*, *recheck*, *missing* (to be
  demonstrated anew), the reuse rate, and the physical tests reused and still open. A tile with a status or a test
  figure filters the table; the same tile, or "show all", clears the filter. An empty configuration (no requirement
  applies) shows a dash instead of a rate.
- **One row per requirement** with its regulation fields, a status mark (the left edge of the row has the same
  colour), the evidence, the tests and the functions that satisfy it. Evidence that **applies** carries its scope;
  evidence that **exists but does not apply** is dimmed with a dashed edge and says *exists, but only for
  `PRO and OUTDOOR and EU`* — the hint that tells the engineer what to extend or repeat. Evidence **without a scope**
  is marked *no scope*: it is listed, never counted, and the page warns above the tiles. Where a requirement is in
  place, the evidence of other configurations is folded into one line (one click, or the switch above the table,
  shows it). A test shows its result, its physical tests, and whether it is counted as **reused** or **open**; a
  test that does not apply says so. A suspect link, a **changed basis** (*basis changed*: the test case or run the
  evidence rests on changed after the link was made — the requirement is then *recheck*) and a defective
  applicability expression carry their own marks.
- **Nearest configurations** (right) answers *which existing configuration do I start from?*: the stored
  configurations most similar to this one, with the similarity, their own reuse rate and the features that differ
  (`+X` only in this selection, `−Y` only in the other one). *Show this configuration* opens it here, *start a
  selection from it* copies its features into a free selection.

### 21.8.2 Functional chains

`/p/{project}/chains` and `/p/{project}/chains/{chain}` — *along this chain, is every step specified, realised,
tested and evidenced, and where are the gaps?*

- **The list** has a card per chain: kind and owner, the functions it delivers, the numbers of steps, requirements,
  tests and evidence, the two roll-up statuses (verification and evidence), the gaps and the suspect links. The
  edge of the card is red when the chain has gaps. A configuration filter recomputes the list for one
  configuration; a chain that does not apply to it is dimmed.
- **The chain page** has the totals and the **gaps panel** on top: every gap code is written out as a sentence
  ("Test TC-9 has not passed: failed.") with the item and a *show in chain* button. Below, the five columns —
  requirements, functions, steps (in order, with the step number and role), tests and evidence — each node a small
  card with key (a link to the item), title, type, state and status; a red figure on a card is the number of gaps
  at that node. The **links between the nodes** are drawn as lines, coloured by link type (legend above); a suspect
  link is dashed and orange. All links are drawn faintly; **click a node** (or hover over it) to trace it: its
  related nodes stay, the others fade, and its own lines are drawn in full. The switch above the columns hides the
  faint lines altogether.
- **Choose a configuration** on the chain page to see it for that configuration: items that do not apply are left
  out (and counted), evidence that does not apply stays, marked *not applicable* with its expression, and the
  roll-up and the gaps follow. A chain that does not apply to the configuration says so. A configuration that
  violates the feature model lists the violations above the chain (the view is computed all the same); an obsolete
  one is called obsolete; both are marked in the picker and on the list page too.
- **What "evidence exists" means** depends on the response's `evidence_scope` ([21.5.1](#2151-applicability-and-why-evidence-is-different)).
  **Without a configuration** (`any`) the status *available* only says that accepted evidence with a scope exists
  for at least one configuration — not that it is valid for a particular one. The pages word it so: the badge reads
  *evidence exists – for at least one configuration* (the shorter *evidence exists* on a node), the tile is labelled
  *evidence for at least one configuration*, the tooltips and the gap sentences speak of evidence that exists, and a
  one-line hint under the title says that choosing a configuration shows whether the evidence is valid for it.
  **With a configuration** (`configuration`) the wording is *in place* / *missing* as on the evidence page and the
  hint is gone.

### 21.8.3 The shelf

`/p/{project}/shelf` — *which function building blocks do we offer on which platform, and where is the evidence
already in place?* A matrix: a row per function building block (title, kind, owner, the **maintained** shelf status,
and the **computed** evidence status of the row), a column per feature.

- A **cell** shows how the function is offered there — a badge with the value of the shelf link (standard, option,
  premium …); an **empty hatched cell** means not offered — and below it a mark, a colour and a figure for the
  evidence: *evidenced*, *partly evidenced*, *not evidenced*, or *nothing to judge*. The figure `2/3` reads: in 2 of
  the 3 stored configurations that contain the feature, all evidence for the function is in place.
- The **legend** at the top explains both encodings and counts the cells per status; clicking a status in it
  highlights those cells and fades the others.
- A line above the matrix warns when stored configurations violate the feature model (`invalid_configurations`); they
  are counted in the cells all the same.
- The maintained shelf status sits next to the computed one on purpose, so that a contradiction — a function marked
  pre-certified by hand whose evidence is only partly in place — is visible to the platform lead.

### 21.8.4 Defective applicability expressions on the pages

An item whose applicability expression cannot be read, or names a feature code that does not exist, is marked with
the reason (*expression unreadable* / *unknown feature code*, with the codes) wherever it appears: on the
requirement row, on its evidence and tests, on a chain node and on a chain. The evidence page warns above the tiles
with the number of affected compliance requirements; in a chain the gap `applicability_invalid` is written out with
the expression and what the view did about it — a requirement, function, step or test counts as applying, evidence
is never applicable ([21.5.1](#2151-applicability-and-why-evidence-is-different)).

### 21.8.5 What the pages leave to the reader

The pages state what the engine computed and never more: *in place* means evidence that is accepted and valid for the
configuration chosen — never because a similar configuration has it; a similarity statement that is meant to replace
a test has to exist as an approved piece of evidence ([21.7](#217-scope-limits-and-what-the-views-do-not-decide)).
The API requests of the pages encode the keys they put into a path or a query (a chain key from the address cannot
change the path of a request).

## 21.9 Try it

The process template `function_oriented` binds all three views and carries the fields and link types they read
([chapter 22](22-solution-library.md#222-the-engine-views-and-their-semantics-keys)). With `ALMLIGHT_DEMO_DATA=true` the
fictional project **NIM** (a configurable climate controller family) is loaded next to the generic demo project; its
configurations show every state this chapter describes: complete and broken chains, evidence that can be reused,
evidence that exists only for another configuration, a requirement without any evidence, a suspect link, and a shelf
of eight function building blocks on six platforms.
