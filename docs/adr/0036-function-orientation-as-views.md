# ADR-0036 Functional chains, evidence per configuration and the shelf are views bound by semantics

**Context.** A manufacturer of a regulated product with many configurations sold into several markets has to
answer three questions the generic pages answer only in pieces: which existing evidence is valid for a new
configuration (and what that saves in physical tests), where a function that the customer sees breaks on its way
down to elements, tests and evidence, and which function building blocks are offered on which platform and how ready
they are. The data to answer them is already in Ariadne: functions, elements, interfaces, requirements, tests,
evidence as items; `satisfies`, `realizes`, `verifies`, `demonstrates` as typed links; features, variants and
applicability expressions ([ADR-0008](0008-variants-150-model.md)). What is missing is the aggregation, not the data.

**Decision.** The three answers are **read-only views over the item and link model**
([ADR-0023](0023-backbone-features-on-the-generic-model.md)), in one module `modules/functional/`: no table, no
migration, no stored result. They are bound to the project's model through **`semantics` keys** (`chain_type`,
`chain_step_link`, `compliance_types`, `evidence_types`, `evidence_link`, `shelf_link`, `physical_tests_field` …),
never through a customer's type names; a view is offered only when its bindings exist in the model
(`{"enabled": false}` otherwise), so the generic template reports all three as disabled.

- **A chain is an item** with typed links to the functions it delivers and the ordered steps it involves
  (an attribute of the link holds the position). It is never a structural parent, so it cannot distort the bill of
  materials, where-used or the reuse rate. The view assembles requirements, functions, steps, tests and evidence
  from the existing links and reports gaps as codes.
- **Evidence validity reuses the applicability mechanism.** There is no second scoping concept: the scope of a
  piece of evidence is the applicability expression on the evidence item, which is part of the item version, frozen
  on release and approved with the evidence. The one deviation from the engine default is deliberate: *evidence
  without an expression is never applicable for a configuration*, because "no expression applies everywhere" is
  the safe default for requirements and unsafe for a report. Such evidence is listed, flagged `unscoped`, and
  counted so that a page can warn. The opposite safety rule holds for everything else: an applicability
  expression that cannot be read, or that names a feature code missing from the feature model (`OUTDOR` for `OUTDOOR`),
  counts as *applying* (a requirement with a typo is still counted and needs evidence) and is flagged, so nothing
  drops out of a view silently; for evidence it stays not applicable.
  The rule holds without a chosen configuration too: evidence without a sound scope never counts, and the
  status there means only "accepted, scoped evidence exists for at least one scope" — the responses say so with
  `evidence_scope` (`any` | `configuration`) and a page must word the status accordingly.
- **Who may clear `recheck` is a setting of the link type.** A requirement goes to *recheck* when the link from its
  evidence turns suspect, and only *confirming* the link turns it back; if any contributor could do that, the status
  would not mean what it says. The link type therefore has an optional `confirm_min_role` (default `contributor`,
  so no model changes), enforced in the links service for every path; the evidence links of the
  `function_oriented` template ask for a reviewer. Evidence that rests on a test case, run or document whose link is suspect is
  rechecked in the same way (`basis_suspect`).
- **One shared rule** gives a compliance requirement its status for a selection (`available`, `recheck`,
  `in_progress`, `missing`) from the released state of the evidence and the suspect marking of its link; the
  chains and the shelf use the same rule, so the three views cannot disagree.
- **Test status ignores the run's `variant` field** in these views. The scope is the evidence's applicability; a
  variant-aware test status would show "not run" next to "evidence available" for a configuration that is covered
  by a similarity statement. The master's Verification and Traceability pages keep their variant-aware behaviour.
- **The views report, they never decide.** They do not solve feature models, derive configurations, or judge
  whether an analysis may replace a test; that stays with the approved evidence record.
- **A configuration that violates the feature model is computed all the same**, as the configurator does, but
  every response that takes a variant returns the violations (`errors`), the variant lists carry their number, the
  shelf counts the violating variants, and an obsolete variant says so.
- **Everything is scoped to the project**: only the project's items are loaded, and a link counts only when both
  ends are such items. Items are loaded once per request and computed in memory (small models).

**Alternatives considered.**
*Hard-wire one customer's types* (an industry-specific module): fast, but right for one customer only, and the master
would have to carry it or the copy would diverge. *A second scoping concept for evidence* (a validity table or a
field of its own): duplicates the applicability expressions that already scope every other item, would need its
own editor, review and freezing, and could disagree with the 150 % model. *Store results* (a coverage table
refreshed on change): a parallel table for something that is derived, with a freshness problem the suspect marking
already solves. *Extend the existing matrix widget for the shelf* (cell value from a link attribute, row column from
a computed status): the better route for the master — it benefits every matrix — but it changes inherited pages and
their tests; the shelf is therefore a dedicated read-only view here, and the extension of the matrix is the
recommended follow-up. *Make the chain a `contains` structure*: it would put the chain into the bill of materials
and the reuse rate. *Variant-aware test status* (reuse `verification_status` with the variant): see above — it
contradicts the evidence's scope.

**Consequences.** + No schema change; evidence, chains and the shelf inherit versions, workflow, approval,
baselines, audit and permissions of items. + Any customer with variants and mandatory evidence can bind the
views by naming its types in `semantics`. + A suspect link surfaces as `recheck` and as a gap without a second
mechanism. − The aggregations are computed on request from the whole project's relevant items; measured sizes are
small, but a very large project may need caching. − The status of evidence is only as good as its applicability
expression: an expression that is too wide makes evidence look reusable, and the views cannot tell. The setting `confirm_min_role` is a small, default-neutral addition to the information model of every project. − Test results
recorded for another configuration still count (see above). − Five optional keys name fields for display
(`chain_kind_field`, `chain_owner_field`, `function_kind_field`, `function_owner_field`, `shelf_status_field`); a
model without them simply shows no kind, owner or maturity.
