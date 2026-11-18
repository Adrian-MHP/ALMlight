# ADR-0037 Test runs: selection sources, version pinning and run templates as item types

**Context.** Test runs were filled by hand from a 500-item multi-select; results were pinned to the executed test
case version only after the first save; there were no run templates, parameters, metrics or reports. Enterprise test
suites select cases from a specification, from a query or from a baseline of the specification, and execute exactly
what was baselined. Ariadne must do this without a parallel test model ([ADR-0023](0023-backbone-features-on-the-generic-model.md))
and per customer through the information model ([ADR-0004](0004-configurable-metamodel.md)).

**Decision.**

1. **A selection is an action, not a stored mode.** One resolver (`verification/selection.py`) turns a *source* —
   `keys`, a `document` (live, or on a baseline), or a `query` — into test records. A dry run reports the candidates,
   an apply writes the records in one transaction and one audit entry. Provenance (`source`, `source_item_id`,
   `baseline_id`), the `pinned` flag and a `position` (document order) are stored **per record**, so a run may mix
   sources and nothing about the selection is hidden outside the records. This is the only schema change: five
   additive columns on `test_records`; a run stays an item and a record stays a row ([ADR-0023](0023-backbone-features-on-the-generic-model.md)).
2. **Pinning.** A record is pinned when it is selected from a baseline (forced) or when the user asks to freeze
   versions. A pinned record executes, validates step results against, quotes in a defect and exports the pinned
   `ItemVersion`, never the head. An unpinned record follows the head until it carries evidence (a result, saved step results, a
   comment, a duration or a defect) and then keeps that version; it follows again only once all of that is gone. `outdated` is a property of a record with a fixed version only.
3. **Baselines are used as they are** ([ADR-0006](0006-baselines-as-snapshots.md)): a selection on a baseline
   reads the baseline's frozen `item → version` rows and tree order; nothing is copied, nothing changes in `Baseline`.
4. **A run template is an item of its own type** (`semantics.test_run_template_type`), not a flag on the run: it cannot
   leak into run lists, coverage, JUnit or KPIs. A run created from it copies the fields both types share, applies the
   template's rule (`selection_document` + optional `selection_baseline`, or `selection_query`) once and links back
   (`created_from`, `semantics.test_run_template_link`). The feature is off when the model lacks the type or the link.
5. **Run parameters** are a generic field type `keyvalue` (an ordered list of `{key, value}`), bound by
   `semantics.test_run_parameters_field`; per-case parameters are not part of this decision.
6. **Metrics and exports** are computed on request: one summary endpoint, one export model behind the Excel, CSV and
   JSON formats (cells that came from outside are neutralised against formula injection).
7. **Verification status prefers the latest result on the test case's current version**; a later result on an older
   version (a run frozen on a baseline) counts only when no result on the current version exists, and then reads as
   `retest`. `latest_results` is scoped to the project of the runs it reads.

**Consequences.** + Frozen, auditable executions per baseline; selection from documents, queries and the picker share
one resolver and one audit trail. + Templates cannot leak into runs, coverage or KPIs. + Customers tune run kinds,
parameters and template fields in YAML. − Five additive columns on `test_records`. − No automatic re-selection: an
explicit "add missing" is a later step. − Coverage is on current versions; a baseline run does not make a requirement
`passed` today (verification as of a baseline is a later step). − A second structured field type (`keyvalue`) to
maintain in forms, exports and queries. − The version of a record with a result no longer silently moves on
re-execution (saved step results fix it too; only an explicit empty `step_results` clears them); a record that only follows the head is pinned by a later baseline selection; and `PATCH` of a record became partial (an omitted `comment`, `duration_ms` or `defect` is kept).
