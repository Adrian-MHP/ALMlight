# 12 Engineering backbone (0.5)

Version 0.5 closes the gaps between Ariadne and the enterprise ALM/PLM suites in the areas SMEs use daily:
staying informed, finding gaps, executing tests, managing risks, planning releases, managing the bill of materials
and files, and producing documents in the corporate design. Everything is built on the generic item/link/workflow
model (see [ADR-0023](adr/0023-backbone-features-on-the-generic-model.md)), so it stays configurable per customer.

| Area | What users get | Where |
|---|---|---|
| [Notifications](#121-notifications-watching-and-mentions) | Watch items/documents, @mentions, approval and owner notifications, live toasts, e-mail digests | Bell in the header, *Watch* on items and documents, account page |
| [Saved views](#122-saved-views-traceability-gaps-and-export) | Personal and shared filters, traceability-gap filters, export of the current view | *Items* → *Views*, *Export* |
| [Computed fields](#123-computed-fields-and-bounds) | Formulas (e.g. RPN) and classification bands, min/max limits, live preview in forms | Information model |
| [Test execution](#124-step-by-step-test-execution-and-defects) | Test steps, step-wise execution with actual results, defect from a failed step, result history per test case, regression runs built from earlier runs | Test cases (tab *Test history*), test runs → *Test records* |
| [Risk management](#125-risk-management-fmea) | FMEA risks with S/O/D, RPN and level, mitigation links, risk matrix before/after mitigation | *Risks* |
| [Release planning](#126-release-planning) | Releases/milestones with timeline, progress, schedule status, burn-up; planning items; test verification roll-up | *Plans* |
| [Bill of materials](#127-bill-of-materials-effectivity-and-where-used) | Multi-level BOM with quantities, units, find numbers, effectivity, roll-up, Excel/CSV, where-used | *Structure* → *BOM*, item tab *Where used* |
| [File management](#128-file-management-check-out-and-check-in) | Check-out/check-in, file revisions with history, preview, release blocked while checked out | Item tab *Files*, home page |
| [Word templates](#129-word-templates-corporate-design) | Export documents into the customer's own .docx/.dotx template | *Settings* → *Import / Export*, document *Export* |
| [Single sign-on](#1210-single-sign-on) | OpenID Connect (Entra ID, Keycloak, Okta) with PKCE, user provisioning, admin group | Sign-in page; [operations](08-operations.md#single-sign-on-oidc) |
| [Template updates](#1211-template-updates) | New template capabilities taken over into existing projects, additively | *Settings* → *Information model* |
| [Report filters and sums](#1212-report-filters-and-sums) | The query language (with conditions on linked items) as a widget filter; KPI sum and average of a number field, missing values reported | *Reports* → widget editor |
| [Bench capture](#1214-bench-capture-lines-and-photos-in-one-step) | Add a structure line with its quantity in one step, several photos at once, thumbnails and a gallery | BOM view add-line row, *+* in the structure tree, item tab *Files* |

## 12.1 Notifications, watching and mentions

**Who is notified** (the person who made the change never is):

| Kind | Recipients |
|---|---|
| watch | everyone watching the changed item **or a document/structure that contains it** (any depth) |
| owner | the owner of an item that was edited, revised, transitioned, commented, got files, or got a test result |
| approval | members whose role may vote when an approval is requested |
| mention | users named as `@username` in a comment (members of the project or administrators) |

- *Watch* sits in every item and document header; the home page lists what you watch.
- The **bell** shows unread notifications; clicking one opens the item and marks it read; *Mark all read*.
- Mentions and approval requests also pop up as **live toasts** in every open browser of the recipient.
- Typing `@` in a comment suggests users; e-mail-like user names from single sign-on work too.
- **Bulk changes collapse**: one transaction (import, merge, change-order release) that would send a person more than
  five notifications sends one summary ("1500 changes in PERF by admin") instead. Dry runs notify nobody.
- **E-mail digests** when SMTP is configured: one mail per user with the unread notifications, at most every minute;
  users switch them off on their account page.

## 12.2 Saved views, traceability gaps and export

- *Views* on the item list saves the current search, type, states, traceability-gap filter and release filter —
  personal, or shared with the team (contributors and above). The menu shows the current hit count of each view.
  Owners and managers can delete shared views.
- **Traceability-gap filters**: *Not verified by a test*, *Not derived from a parent requirement*, *Not allocated*,
  *Risk without mitigation*, *Not planned in a release* (offered when the model has the link type). The API
  generalises this: `link_type`, `link_dir` (`in`/`out`) and `link_exists` (`true`/`false`).
- *Export* delivers exactly the **current view** (all pages, not only the visible one) as Excel or CSV, in the same
  column format as the import.

## 12.3 Computed fields and bounds

Field definitions in the information model can now be calculated:

```yaml
- {key: severity, label: Severity (S), type: integer, min: 1, max: 10}
- {key: rpn, label: Risk priority number (RPN), type: integer, formula: "severity * occurrence * detection"}
- key: risk_level
  type: enum
  options: [{key: low, label: Low}, {key: medium, label: Medium}, {key: high, label: High}]
  classify: {field: rpn, bands: [[1, low], [80, medium], [200, high]]}
```

- `formula`: arithmetic over other numeric fields (`+ - * / // %`, parentheses, `min`, `max`, `abs`, `round`).
  Formulas are validated when the model is saved (only known fields, no other functions or names).
- `classify`: an enum value from the last band whose threshold is ≤ the value.
- `matrix`: an enum value looked up in a complete table by two other enum fields (a risk value from impact and
  feasibility); an enum option may carry a `value` (a score) that formulas read, so a rating is picked from a drop-down.
  Computed fields chain (formula → classify → matrix → matrix). Reference, rules and the YAML:
  [chapter 7, 7.2.1](07-configuration-guide.md#721-computed-fields-formula-classify-matrix-scored-options). Enum fields
  now sort by the order of their options.
- `min` / `max`: limits for numbers, enforced by the API with a clear message.
- Computed values are recalculated on every save; input for them is ignored. Forms show them read-only and update
  them **while typing**.
- Field type `steps`: an ordered list of `{step, expected}` (used for test steps, up to 300 per item).

## 12.4 Step-by-step test execution and defects

![Step-wise execution of a test case](images/execute.png)

- Test cases have **test steps** (action and expected result), edited in the item form and shown on the overview.
- In a test run (*Test records*), *Execute* opens the steps of the version under test: per step *Pass / Fail /
  Blocked / Skip* and the actual result, plus a comment. The record's result follows the steps: any failed →
  failed, else any blocked → blocked, all passed (or skipped) → passed, otherwise not run.
- **Defect from a failed step**: creates a problem report quoting run, test case version, step, expected and actual
  result, linked to the test case and referenced from the record (one defect per record; the defect opens from the
  record). Requirements verified by the test case show *failed* in their verification status.
- Completed runs are read-only: the drawer explains why and shows the recorded results.

### Selecting test cases, versions and templates

- **Selection** ([ADR-0037](adr/0037-test-run-selection-pinning-and-templates.md)): test cases come into a run by key
  (the project's test cases), from a **specification** (live, in document order with nested sections, optionally
  filtered by the run's variant) or by a **query**. A preview shows what would be added; cases already in the run are
  skipped. Every record remembers where it came from. A fourth source, **earlier runs**, is described under
  [Regression across runs and releases](#regression-across-runs-and-releases).
- **Frozen on a baseline:** choosing a baseline of the specification pins each record to the version the baseline holds.
  Later edits of the live test case do not change the run; the record is marked *outdated* (informational) when the
  head has moved on. Records without a baseline run on the current version until their first result and then keep it.
- **Remove** records that carry no result; results, step results and defects are evidence and are kept.
- **Metrics** (`GET …/summary`): progress, results, pass rate (skipped carries no verdict), defects, outdated records,
  execution time, results per tester, the sources of the selection, and the requirements the run covers — in this run
  and overall now.
- **Templates and parameters:** a *test run template* carries the run's properties, its parameters (`keyvalue`) and a
  selection rule (a specification, optionally a baseline, or a query). *Create from template* copies them, applies the
  rule once and links the run to the template, so the runs of a template form a group.
- **Verification status** counts the latest result **on the test case's current version**; a later result on an older
  version only counts when there is none on the current one, and then reads as *retest*.

### Executing offline

Testers do not always have access to the server. The run's Excel export is a form: the Records sheet has shaded
columns for the result, comment, duration (seconds) and defect, the Steps sheet for the result, actual result and
comment of each step, with list and number validation. The tester fills it in and the file is imported into the **same
run** ([ADR-0040](adr/0040-verification-exchange-formats.md); the endpoint, the compare rules and the error codes are in
[9.16](09-api-and-integrations.md#916-test-runs-selection-pinning-metrics-exports-and-templates)). CSV and JSON exports
work too, a CSV without steps.

- **Matching by test case key.** The key is what the tester sees and what survives sorting, filtering and copying; the
  file carries no hidden record id. A key that is not a record of this run, or a file from another run or project, is
  refused.
- **Preview first.** The import shows per test case what would change (`update`), what is already in the database or
  untouched (`unchanged`), what is in conflict and what is an error. Nothing is written until the import is repeated
  with `dry_run=false`.
- **Stale files are caught.** The export remembers what every input field held when it was exported. If the tester
  changed a field and a colleague entered something else for it online in the meantime, the row is a **conflict**: it
  stays as it is in the run unless the import is asked to overwrite, and the audit entry then keeps the previous
  values. A field the tester did not touch is never written, so an old file with untouched cells cannot undo online
  work. CSV files and hand-made workbooks have no such memory and are compared with the current state only, more
  strictly.
- **Errors block, conflicts do not.** A typo (an unknown result, a negative duration, a defect that is not a problem
  report, a case edited since the export) refuses the whole file, unless the import is told to apply the valid rows;
  nothing is half-applied.
- **Evidence rules stay.** Results are written by the same code as in the UI: frozen runs refuse (also for a preview),
  step results are validated against the executed version, a pinned record stays pinned. A blank cell is no statement
  and never clears a comment, a duration or a defect. The **importing user is the executor** of every record written,
  at the time of the import; the run's state is not changed.

### Exchanging test specifications with steps

Test cases and their steps travel as a table with one row per step (Excel, CSV or JSON `ariadne-test-cases/1`), the form
test-management tools and spreadsheets use. Export a document's test cases, a selection or all of them, edit the steps
and add cases in Excel, and import the file; a preview comes first. Existing cases are updated by key and new ones are
created (below a document or heading if asked), and a deleted step row removes the step. Updates run through the normal
item service: a frozen or change-controlled test case is reported as a row error and is never changed behind the
lifecycle, and the whole file applies or none of it. The generic CSV/Excel item export, which writes the steps of a test
case into one cell as numbered lines, cannot be used for this and ignores that column on import
([9.16](09-api-and-integrations.md#916-test-runs-selection-pinning-metrics-exports-and-templates)).

### Results from CI tools and the run report

Besides JUnit XML, `import-ci` reads TestNG, NUnit, xUnit.net, VSTest TRX, Robot Framework and Cucumber/behave result
files, detects the format from the file and previews on request ([9.3](09-api-and-integrations.md#93-cicd-test-results)).
The test report of a run is also available as **PDF**: header (project, run, build, environment, variant, parameters,
dates, testers), summary, one row per test case, the *findings* (every failed or blocked test with its comment, defect
and the failed steps with expected and actual result; `steps=all` lists all steps, `steps=none` none), the requirement
coverage and a sign-off block with prepared by, reviewed by and date. It is written from the same model as the Excel and
JSON exports and has no charts, templates or signatures.

### Regression across runs and releases

[ADR-0042](adr/0042-regression-across-runs-and-releases.md) adds three things to the selection of ADR-0037 and a fourth to the plan (see [12.6](#126-release-planning)).
They need no new table and no new configuration: they read the test records, the run type, the `planned in` link and
the release type that the model already binds. The *Test history* tab is offered on test cases when the model has a test
run type.

**Result history per test case.** The tab *Test history* on a test case lists every record of that case across all runs
of the project, newest executed first and not-yet-run records last. Each row shows the run (key, title, kind, build,
environment, variant), the release or releases the run is planned into, the result, the version of the case that was
tested and whether the case has changed since (*outdated*), whether the record is pinned and where it came from, the
tester, date, duration, comment and the defect. Result chips filter by result; a release filter, with or without its
sub-releases, keeps only the runs planned into that scope. The chips show the counts of the case in that scope, so
choosing one does not make the others disappear. A line shows when the case last passed and last failed; a blocked
result does not count as *failed* there. Runs are always those of the case's own project. The one thing that can lie in
another project is the release a run is planned into: a reader who cannot read that project sees
`{"project": "PLAT", "redacted": true}` in its place, and the row, the total and the counts are the same for every
reader ([ADR-0041](adr/0041-cross-project-links-are-redacted-for-readers-without-access.md)). Deleted runs are not
listed.

**Selection source `run`.** In *Add test cases* the tab *From earlier runs* builds a regression run from named earlier
runs, or from every run planned into a release (optionally with its sub-releases), filtered by result. The dialog
starts with *failed* and *blocked* ticked, the question a regression run usually asks. Clearing the chips copies every
case of those runs; the dialog says so. The preview is the same dry run as for the other sources and
names, per case, the run and result it was taken from.

- **One result per case.** Each case is judged once, by the same rule as a requirement's verification status
  (ADR-0037): the newest executed record on the case's current version, otherwise the newest executed record (a pass
  on an older version then reads as *retest*, a failure stays *failed*); a case with no executed record in those runs
  is judged by a not-run record. A case that failed in an early run and passed in a later one on the same version is
  therefore not selected for *failed*.
- **At head, unpinned.** The case enters the new run at its **current version** and follows the head until it has a
  result (`pin` freezes the head). The pin and the version of the earlier record are deliberately not inherited: a
  regression run exists to test what the case says now, and a copied pin would test stale content and read as
  *retest*. The record's source is `run` and it points at the run that holds the deciding record.
- **The filter reads the raw verdict.** `results` is matched against the result recorded in the deciding record, while
  the plan roll-up and the verification status report a derived status. A case that passed on an older version and has
  changed since is selected by `results: ["passed"]` and is read by the roll-up as *retest*. That is intended, because
  a regression run exists to re-test exactly those cases, but the two words do not mean the same thing.
- **Skipped counts as not run**, as in every other view: `results: ["not_run"]` also selects a case whose deciding
  result is *skipped*, and `results: ["skipped"]` still selects it by its own name.
- **Limits.** Named runs: at most 50 (422 above). A release: at most 100 runs are read; more is refused with 422
  instead of silently reading part of them. Cases are cut at 5000 candidates, as for a query, and the preview says so
  (`truncated`). The run being filled is refused when named as its own source and left out when it is planned into
  the release it samples from. Runs of other projects are never sources; they hold other projects' cases. Obsolete
  cases are skipped, as for the other sources (`include_obsolete` in the API; the dialog has no checkbox for it on this
  tab).
- **Still a snapshot.** Nothing re-runs the selection when a release gets a new run or a case fails again. There is
  no standing rule, and a run template's selection rule can still only name a specification or a query.

**Adding the same cases to several runs.** In the item list, with test cases ticked (or *select all matching*), the
bulk bar offers *Add to test runs*: the user picks up to 20 runs that can still take cases, previews, and applies. A
problem with the request itself (an unknown run or test case, a bad document or query) refuses the whole call and
writes nothing. A problem with one run is reported for that run and the others are filled: a completed or aborted
run, a run that would exceed 5000 cases or a case added concurrently comes back `refused` with its reason, and each run
is all-or-nothing in its own savepoint. Callers who need all or none run the preview first, which reports every
refusal an apply would meet. Each run that changes writes its usual audit entry; one more entry for the whole action
appears in the project feed.

**Provenance in exports.** A record taken from an earlier run carries `origin: {key, title}` in the records and in the
run summary's selection sources. `document` (the specification) is now only set for the sources `document` and
`baseline`; before, it was the only provenance field. The Excel, CSV and JSON exports and the PDF report gained a
`source_run` value (an appended column in the record table, so readers that address existing columns by position keep
working). The offline import ignores it.

## 12.5 Risk management (FMEA)

![Risk matrix and register](images/risks.png)

- Item type **Risk** (`RSK`) with failure mode, effect, cause, severity, occurrence, detection, the computed **RPN**
  and **risk level**, mitigation text and the ratings after mitigation (residual RPN and level).
- Links: `mitigated by` (requirements, elements, functions, test cases — suspect when they change) and `risk for`
  (functions, elements, interfaces).
- Lifecycle: Open → Mitigated → Accepted (approval by reviewer or manager with e-signature), reopen, obsolete.
- **Risks** page: KPIs (total, high, high without mitigation, high residual, accepted), the **risk matrix**
  severity × occurrence before and after mitigation — cell colours by S×O, the count bubble coloured by the worst
  RPN level in the cell — click a cell to filter the register; the register sorted by RPN with mitigation count.

## 12.6 Release planning

![Release plan with burn-up](images/plans.png)

- Item type **Release** (`REL`) with start, due date and goal; lifecycle Planned → Active → Done / Cancelled.
- Requirements, elements, test cases, test runs, problem reports, change requests and change orders are planned with
  the `planned in` link (also when frozen: planning does not change the item).
- **Plans** page: a timeline with month axis and today line, per release the progress (items in a released/closed
  state), the expected progress by today and a schedule status — *on track*, *at risk* (more than 15 points behind
  the time elapsed), *overdue*, *done*. The detail shows a **burn-up** (done vs. scope per day) and the planned items;
  items are planned from there. The item list filters by release.
- **Verification roll-up** ([ADR-0042](adr/0042-regression-across-runs-and-releases.md)). When the model has a test run type and a `planned in` link that admits runs
  or test cases, the plan detail has a *Verification* card, and so does each child plan in the detail. Without a run
  type there is no card and no `verification` key in the response.
  - *What is counted.* The test cases planned into the plan and its sub-plans, plus every case that has a record in a
    run planned there, once each (deleted cases are left out; obsolete ones are not). The result of a case is taken
    only from the runs planned into that scope, by the rule of ADR-0037: the newest executed record on the current
    version, otherwise the newest executed one (a pass on an older version reads as *retest*). A case that passed in
    some run outside the scope is *not run* for this release; the question is whether it was verified for the release.
  - *Status and vocabulary.* The same words as a requirement's verification status: `failed` (a failed or blocked
    result) over `retest` over `not_run` (no result, or skipped) over `passed`; the plan's `status` is the worst one,
    or `none` when nothing is planned. The detail adds one row per run (results counted per run) and the failing cases
    with the run that decided them, capped at 100 and 50.
  - *What a reader cannot see.* A test case of a project the reader cannot read is counted in the total and as **not
    run**, and in `hidden.cases`; a run of such a project contributes no cases, because they are unknowable, and is
    counted in `hidden.runs`. Neither is named, and `status` is never `passed` while anything is hidden. The card says
    "N test case(s) / M run(s) in projects you cannot read count as not run."
  - *This differs from the progress figure on purpose.* Progress (items in a released or closed state) drops items the
    reader cannot read, because their state is theirs to show. The roll-up counts them as not run, so that nobody who
    cannot see everything is told a release is verified. The total of the roll-up can therefore exceed the number of
    test cases the reader can list in the plan, and two readers can see different totals for the same plan. Details:
    [9.16](09-api-and-integrations.md#916-test-runs-selection-pinning-metrics-exports-and-templates) and
    [9.17](09-api-and-integrations.md#917-cross-project-links-and-access).
  - *Limits.* It is computed on request, on the detail call only; the plan list and the timeline do not carry it. The
    child plans in the detail carry the block without run rows and failing cases, and the screen shows their status
    and the cases passed out of the total.
    Work executed in a run that is not planned into the release does not count for it. A case that passed and was
    edited afterwards reads *retest* for as long as nothing re-tests it, which is the point. There is no "as of a
    baseline" roll-up and no variant filter.
  - *Per-run counts.* In a run row, `failed` includes blocked and `not_run` includes skipped, so that passed, failed
    and not run add up to the total; `executed` there counts every record with a result other than *not run*, skipped
    included, whereas the case counts of the card treat skipped as not run.

## 12.7 Bill of materials, effectivity and where-used

![Multi-level BOM](images/bom.png)

- The structural `contains` link carries **quantity** (≥ 0), **unit**, **find number** and **effectivity**
  (*effective from / until*).
- *Structure* → **BOM**: the multi-level BOM (`.1`, `..2` levels) with find number, revision, state, quantity, unit,
  **rolled-up total quantity** and effectivity; *Effective on* shows the BOM valid on a date; quantities and
  effectivity are edited in place (in parents that are not frozen); export to **Excel/CSV** (with path and totals).
- **Where used** on every element: all paths up to the top-level products and documents, with the quantity per
  parent — also in other projects that reuse the element.
- **Import BOM** (button in the BOM view, contributors): a parts list from a supplier, a CAD / ERP export or an analysis
  of an existing product becomes a multi-level structure below the BOM root in one step. One row per line; the hierarchy comes from a
  `level` column (1 = directly below the root) or a `parent` column; `line.quantity`, `line.unit`,
  `line.find_number`, `line.effective_from` … columns become the attributes of the line and are checked against the
  structural link type. `#name` keys are new items of the file (the same `#name` again = the same part under a second
  parent), an existing key references or updates that item, `PROJ:KEY` places a reference-only line to an item of
  another project you can read. The dialog first shows a preview (created / updated / unchanged, lines, errors with
  their row numbers) and writes nothing; *Apply* is all-or-nothing. The BOM export has the same columns, so it can be
  edited in Excel and imported again (`unchanged` where nothing changed). Details and the API: [9.7](09-api-and-integrations.md#97-exchange-formats).
- **Handover to an ERP.** The released structure of a view goes to an ERP as material, BOM and routing files, and the
  ERP's material numbers come back: [17.7](17-code-and-connectors.md#177-erp-handover) (Connectors → *ERP handover*).
- **Columns from the model and roll-up of numeric fields.** The BOM shows the item fields of `semantics.bom_columns`
  (default `part_number`, `supplier`; the demo and the Systems Engineering template add `mass_g` and `unit_cost`) and
  sums the number / integer fields of `semantics.bom_rollup_fields` over the structure, with a **totals footer**.
  `GET .../items/{key}/bom` returns `columns` (key, label, type, unit hint, whether summed), per line `fields` and
  `rollup` (`own`, `total`, `children_sum`, `delta`, `incomplete`, `hidden_lines` per summed field) and `totals`
  (`value`, `incomplete_lines`, `hidden_lines` per summed field). The rule, per field:
  - a **part** (nothing below it) contributes its own value × the line quantity;
  - an **assembly** (it has lines) is the **sum of its lines**, each × its quantity; its own value, if it has one, is
    the **measured** value, shown next to the sum with the **delta = measured − sum** (what the parts list does not
    account for: cables, adhesive, a missing piece). The measured value never replaces the sum;
  - `total` is per one piece of the line; multiply by the line's `total_quantity` for what it adds to the root;
  - a value that is missing is **incomplete**, never zero: the sum is of the known values, every assembly above is
    flagged and, if nothing below has a value, `total` is empty. An explicit `0` is a value. No delta is made from a
    partial sum;
  - the **effectivity date** filters the lines before anything is summed;
  - a line of a project you cannot read contributes nothing and its value is never read (ADR-0041): it is only
    counted in `hidden_lines`, so the visible total equals the sum of the visible lines and is partial;
  - a part that stands on several lines counts on each line; **units are not converted** (a value is per one of the
    line's unit, the unit of the value itself lives in the field label, e.g. *Mass [g]*).
  The **Excel/CSV export** has the same field columns after the information columns, then, per summed field,
  `rollup.<field>` (the sum per piece), `rollup.<field>.delta` and `rollup.<field>.incomplete`; the Excel file has the
  totals of the structure on a second sheet *Totals*. The field columns are named by field key, so an exported file
  imports again as `unchanged`; the information and `rollup.*` columns are ignored on import. A line of an item the
  exporting person cannot read is written without key, type and title (only the other project in the `project` column);
  the import skips such a line with the warning `hidden_line_skipped` instead of refusing the file. The file name of
  an export carries the parsed *Effective on* date only. In the BOM view an
  assembly with a measured value carries a badge *measured 41.5 (Δ +13.2)*, a flag *incomplete* marks a sum with
  missing values, and the unit choices of a line are the options of the `unit` attribute of its link type in the model.
  Projects that do not bind `bom_rollup_fields` show and export what they always did.
- **Moving an element** to another parent carries its line along: quantity, unit, find number, effectivity and variant
  applicability stay. A move to a link type that does not define those attributes is refused instead of dropping them.

### Structure views, structure compare and derive by reference

One product has several structures over the same items - engineering, manufacturing, service, as analysed or as built
- and each is a structural link type of its own. A model binds them as **views** (`semantics.bom_views`, ADR-0047):
`[{key, label, links: [structural link types]}]`; the first view is the default, a link type belongs to one view, and a
model that declares none has one implicit view (`structure`) over every structural link type, so nothing changes for it.
The Systems Engineering template ships *Engineering* (`contains`) and *Manufacturing* (`assembled_from`, over system
elements and the item type *Manufacturing assembly*, prefix `MA`).

- **Views in the API.** `GET .../items/{key}/bom?view=<key>` (and `bom.csv|xlsx`, whose file name carries the key of a
  view other than the default) follows only the lines of that view: roll-ups, columns and totals are per view, and a
  consumed item shows none of its engineering children in the manufacturing view. `GET .../where-used?view=` and
  `GET .../tree?view=` do the same. An unknown view is a 422 that lists the views. `POST .../items/{key}/move`
  takes an optional `view`: only that view's line moves (with its quantity, unit, find number and effectivity), the
  other views' lines of the item stay; without it the default view moves. `POST .../items` takes `view` with `parent`
  (the line gets that view's link type). The structure import takes `view` as an alternative to `structure_link`: it
  stands for the view's link type when the view has exactly one, a view with several needs `structure_link` among them.
- **Who follows which view** - the decision for every reader of "the structure":
  - *the view the caller names* (default: the default view): BOM, exports, roll-up, `where-used` (without `view`: all
    views), `tree` (without `view`: all views), move, item creation below a parent, structure import, item labels from a
    structure, structure compare, derive;
  - *the default view* (plus structural link types no view claims): the *parent* column of the item list export and
    import, the reuse KPI (reuse is a statement about the design), the default link type of a structure import;
  - *all views*: baselines and baseline compare (scope below a root), document snapshots, ReqIF import / export and
    branching (hierarchy of documents), the guard `contained_items_released` (a release must not be weaker because the
    contained item sits in a manufacturing structure), notifications to the owners of ancestors, impact analysis
    (a change reaches the manufacturing structure), the query condition `contained_in`, variants (feature tree),
    functional views, derivation scopes.
- **Structure compare / accountability check** - *Structure → Compare structures…* or
  `GET /projects/{k}/structure-compare?left=KEY&left_view=…&right=KEY&right_view=…&match=…&exclude=…&effective=…&scope=…`
  (`.csv`, `.xlsx` with the same parameters; formulas are escaped). It compares the **total quantity per matched item**
  (rolled down the structure, multiplied by the line quantities; by default the leaves, `scope=all` adds the assemblies).
  `match` is `identity` (the same item), `field:<key>` (an equal field value, trimmed and case-insensitive, e.g. a part
  number) or `link:<type>` (the right item is linked to the left one by that link type). Each row is
  `matched`, `quantity_differs` (also a different unit), `only_left`, `only_right` or `multiple` (more than one item
  shares the match, or one right item matches several left items: the sums are shown, the decision is the reader's);
  the answer's `summary` counts them plus `hidden` and `excluded`. `exclude` is a query of conditions: the lines it
  selects (consumables) need no counterpart and are dropped on both sides (only items of this project can be selected).
  A line of an item in a project the reader cannot read is **counted as hidden and never matched** - its fields are not
  read, so a part number cannot be probed (`partial: true`). A root of another project is written `PROJ:KEY` and is a
  404 - the same as for a project that does not exist - when the reader cannot read it. A side with more than 20,000
  lines is refused.
- **Derive structure** - *Structure → Derive structure…* (contributors) or
  `POST /projects/{k}/items/{key}/derive-structure {target_view, source_view?, root: {type, title, fields?}, mode, dry_run}`.
  It creates a new root and lines **over the same items** (no item is copied) in the target view's link type. `copy`
  keeps the hierarchy (the lines of every assembly are repeated; lines below an item of another project stay that
  project's own and are counted), `flat` puts every leaf item with the sum of its total quantities directly below the
  root (the usual start of a manufacturing structure; an item used with different units or variant conditions is
  reported as a problem). Line attributes are carried; a target link type that lacks one is a problem, not a silent
  loss. The same rules as for any line apply: the link type must allow the pair, a frozen source needs a link type with
  `editable_on_frozen_source`, an acyclic type must stay acyclic. **`dry_run` is true by default**: it answers with
  counts, the first lines and the problems and writes and audits nothing; an apply with a problem is refused as a whole.
  A derivation creates at most 5,000 lines and writes one audit entry (`structure.derived`) besides the item and link
  entries. Then reorganise: move lines below stations (move per view), change quantities, import a sheet per view.
- **Derive through a link** (`map_through: {link, direction: out|in}`, default `out`). The items of the source structure
  are often not the items the new structure should consist of - serial units that stand for catalogue items, a variant
  that stands for its base item. With `map_through` every source item is **replaced by the one item it is linked to** by
  a non-structural link type of the model (a structural one is a 422). Rules: only a target of this project that the
  reader can read counts; an item without a target is skipped and its children attach to the **nearest mapped
  ancestor** (a level that has no counterpart disappears); lines that end on the same target below the same new parent
  **merge** and their quantities are added (a different unit or applicability is a problem, a missing quantity counts as
  1); an item with **several targets** is a problem - nothing is guessed; a target in another project or one the reader
  cannot read is skipped and only **counted**, never named; a target equal to the target of its mapped parent is skipped
  (a line from an item to itself). The preview adds `mapping` (`mapped`, `unmapped`, `ambiguous`, `redacted`,
  `same_as_parent`, `merged` and the items concerned); an apply with a problem is refused as a whole. It works with
  `copy` and `flat` and within the same caps.
- **Compare through a link**: `match=shared:<link>[:out|in]` pairs two items **when both point to the same target** by
  that non-structural link type; the row is keyed by the target. Several items of one side on the same target give
  `multiple`; an item without a target (or one whose target the reader cannot read) stays a row of its own with a note
  *not mapped by …*, never silently dropped.
- **Navigation.** *Compare structures* appears in the project navigation when the model has a structural link type and
  the structure page is not hidden; a manager can trim it with the `hidden_pages` key `structure-compare`.
- **Numbers that do not fit.** A quantity or roll-up value that overflows (`1e308` added to itself, an integer of
  hundreds of digits) never gives a 500: the sum becomes empty and the roll-up is marked incomplete, a row's total
  quantity is empty, CSV and XLSX leave such a cell empty (never `inf` or `nan`), and a compare or derive that would need
  such a quantity is refused with a 422 naming the item.
- **Not covered**: a bill of process (operations, resources, work instructions) and MES stay out of the master
  (catalogue 13.9); lines are not matched by substitutes or alternates, and quantities in different units are reported,
  not converted.

## 12.8 File management: check-out and check-in

![Files with revisions and a check-out](images/files.png)

Files attached to an item are versioned with the item (content-addressed). For files edited outside the browser —
CAD models, Office documents, reports — Ariadne now works like a PDM vault:

- **Check out** a file (with an optional note): nobody else can replace or remove it until it is checked in or the
  check-out is cancelled (by the holder or a project manager — audited as forced).
- **Check in** uploads the new content as the next **file revision** (1, 2, 3 …) with a comment; it creates a new
  item iteration, marks dependent links suspect, and ends the check-out.
- **Revision history** per file with downloads of every revision; images preview in the browser, PDFs open in a tab
  (other types — including SVG — always download).
- Items with checked-out files **cannot be frozen** (submitted for review, released, or released by a change
  order); frozen items' files cannot be checked out. The home page lists *Checked out by me*.

## 12.9 Word templates (corporate design)

Managers upload Word templates (`.docx` or `.dotx`, up to 10 MB, no macros) per project; *Sample template*
downloads a starting point. When exporting a document to Word, users choose the layout. In a template:

| Placeholder | Filled with |
|---|---|
| `{{title}}` `{{key}}` `{{version}}` `{{state}}` | the document |
| `{{project}}` `{{project_name}}` | the project |
| `{{source}}` `{{variant}}` | live state / baseline / point in time; the variant or *all variants* |
| `{{date}}` `{{author}}` `{{product}}` | export date, exporting user, *Ariadne* |
| `{{toc}}` (alone in a paragraph) | a table of contents |
| `{{content}}` (alone in a paragraph) | the document: introduction and items (without it: appended at the end) |

Placeholders work in body, tables, headers, footers and text boxes, also when Word split them into several runs.
Heading, list and table styles the template lacks are copied in from the standard layout (with list numbering), so a
cover page with a logo is enough to start; templates that define *Heading 1–9*, *List Bullet/Number* and table
styles get their own look. The Word round trip (review copies) works with templates too. PDF export keeps the
standard layout.

## 12.10 Single sign-on

OpenID Connect with the authorization code flow and PKCE; the ID token is verified against the provider's keys.
Users are created on their first sign-in (or only matched, if sign-up is off); members of a configured group become
administrators; project roles remain managed in Ariadne. Local accounts keep working as a fallback. Setup:
[operations](08-operations.md#single-sign-on-oidc).

## 12.11 Template updates

When a newer process template ships new capabilities (0.5: risks, releases, test steps, BOM attributes and the new
link types and workflows), *Settings → Information model* shows the additions and a manager takes them over with one
click. The update is **additive only** — it never changes or removes the project's own types, fields, states or
links, and it is validated against the existing data like any model change.

## 12.12 Report filters and sums

A report widget (KPI, chart, table, trend) selects its items with the filters of the item list — and with its **query
language**: the widget's *Query language* field takes the text of the item list's query text, conditions on linked
items included (`type:system_requirement NOT link.verifies.in:{field.method:analysis}`,
[15.1](15-work-management.md#151-query-builder-and-query-language)). It goes through the same engine and the same
project scope as the item list, so **a KPI equals the item-list count** of the same query, and a filter can never reach
an item of another project. Combined with *types*, *states* and the other filter parts, all of them must match; a
query that does not parse (unknown field or link type, nesting too deep) is refused when the report is saved or
previewed.

KPI widgets have four metrics: `count`, `percent`, and, new, **`sum`** and **`avg`** of a number or integer field
(`value_field`, by its key; a computed number field works too). Only number and integer fields are accepted — an enum,
text or date field is a 422 naming the field. The addition runs in the database (`SUM` / `AVG` over the selected items).
**An item without a value is not a zero**: it is left out of the sum and the average and reported — the widget shows
*"2 of 3 items have a value"* and *"1 items without a value are not included"*; the API returns `count` (selected
items), `counted`, `missing`, the field and its label. A selection with no values has the sum 0 and no average. A
target gives the traffic light as for the other metrics. No currency or unit conversion: the unit lives in the field's
label, and sums run over all items the filter selects, so filter to the types that carry the field.

```json
{"id": "cost", "type": "kpi", "metric": "sum", "value_field": "unit_cost",
 "filter": {"ql": "type:system_element field.level:component"}}
```

The demo's report *Effort by test situation* adds up the estimates of requirements with and without an automated test.

## 12.13 Item labels with QR codes

Physical things in an engineering organisation - samples, prototypes, analysed parts, fixtures, test rigs, spare
parts - carry a printed label. **Print labels** produces a PDF with one label per item: a QR code that opens the item,
the item key, the title (shortened to fit), the type and, if chosen, up to three field values as extra lines.

- **Where.** In the item list (the bulk bar: the selected items, or the whole result after *Select all matching*), in
  the BOM view (the root and every element below it, each part once, even if it is used on several branches) and in
  the item's menu (one label). The dialog asks for the label stock and the extra lines and remembers the stock.
- **API.** `POST /api/v1/projects/{key}/labels.pdf` with exactly one of `keys: [...]`, `query` (a query-language text or
  the item list's filter `{q, conditions, types, ql}`, as in bulk edit) or `bom_root: KEY` (with `view` for a model that
  defines structure views, `semantics.bom_views`; without it the default view), plus `layout` and `fields`.
- **Label stock** (`layout`; label stock varies, so these are the common sizes):

  | `layout` | Stock | Labels |
  |---|---|---|
  | `a4_3x8` (default) | A4 sheet, 3 x 8 labels of 63.5 x 33.9 mm | 24 per sheet |
  | `a4_2x5` | A4 sheet, 2 x 5 labels of 99.1 x 57 mm | 10 per sheet |
  | `roll_62mm` | roll, one label of 62 x 29 mm per page | 1 per page |
  | `25x50` | roll, one label of 50 x 25 mm per page | 1 per page |

  On a sheet the first label is at the top left; print at 100 % (no "fit to page"). A roll layout makes the page the
  label, so a label printer prints one label per page.
- **What the QR code holds.** The item's address `<public URL>/p/<project>/items/<key>` when `ALMLIGHT_PUBLIC_URL`
  is set (docs/08), else the bare key. An element of another project in a structure is written `PROJECT:KEY` when no
  public URL is set, as a link reference is.
- **Extra lines.** `fields` names field keys of the model (at most 3, each once); they are checked against the model.
  A line shows `Label: value` in the user's language and is left out for an item whose type has no such field or
  whose value is empty. Long texts (rich text, steps, diagrams, parameters) and user fields cannot be printed.
- **Rules.** A request is checked as a whole before a page is drawn: an unknown or deleted key refuses it (422, no
  partial sheet), as do more than 1,000 labels (a structure with more elements, a query with more matches), an unknown
  layout or field, and a request with none or more than one of `keys`, `query`, `bom_root`. Repeated keys print once.
  Keys belong to the project in the URL; a non-member gets 404. Lines of a structure that lie in a project the reader
  cannot read are never printed and not counted, as everywhere (docs/04).
- **Cost.** What is typed into a title or a field cannot make a label expensive: the text is cut to what could ever be
  drawn (about four lines) before it is measured, and a word that is longer than a line is broken by bisection, not by
  trying one character after the other. A request of 1,000 labels with titles of 500 characters without a space prints
  in seconds.
- **Who.** Printing only reads, so every member - a viewer too - may print. Nothing is stored; like the other file
  exports it writes no audit entry.
- **Not included.** Printing onto a partly used sheet (a start position), label designs per customer, bar codes other
  than QR, and marking text on the label (a protective marking is printed once the item carries one).

## 12.14 Bench capture: lines and photos in one step

Entering a structure on a tablet at a workbench - for the analysis of an existing product, an inspection, a prototype
build or test evidence - must not take a dialog per line and a click per photo. Three things make it fast.

- **A line with its item.** `POST /api/v1/projects/{key}/items` with `parent` creates the item and its line in the
  structure in one call; `parent_attributes` carries the line's attributes (quantity, unit, find number, effectivity ...)
  and is validated against the attribute definitions of the line's link type. `view` picks the structure view
  (`semantics.bom_views`), `parent_link` names the link type itself (it must be structural, allow the pair and belong to
  the view). An invalid attribute, a link type that does not allow the pair, a frozen parent: **no item is created**
  (the item and the line are one transaction). `parent_attributes` or `parent_link` without a `parent` are refused.
- **Several photos in one step.** `POST .../items/{key}/attachments` takes `files` (also `files[]`), at most 20 - see
  [4.3](04-domain-model.md#43-items-and-versions) for the rules: one iteration, one audit entry naming all files, all
  or nothing. The upload limits are per file `ALMLIGHT_MAX_UPLOAD_MB` and per upload `ALMLIGHT_MAX_BATCH_UPLOAD_MB`.
- **A gallery.** `GET .../attachments/{id}/thumbnail?size=256` returns a small JPEG (cached, no metadata, upright).
  It is served with `Cache-Control: no-store`, so a photo does not stay in the browser after sign-out. At most two
  images are decoded at the same time; a further first request waits a moment and then gets `503` (`Retry-After`) and may ask again. PNG, GIF and WebP above 32 megapixels (JPEG: 64)
  have no thumbnail (`413`). The single-file upload checks a file that says it is an image the same way the batch
  does (see [4.3](04-domain-model.md#43-items-and-versions)).

In the browser:

- **BOM view**, with the contributor role: the add-line row above the table. *Under* (the root or any element of the
  structure that may contain something), *Type* (the types the model lets the parent contain, building blocks first),
  *Title*, *Qty*, *Unit* and *Find no.* (the line's attributes the model defines), and *Photos* (the camera on a
  tablet, the file picker elsewhere). **Enter** in the title, quantity or find number adds the line and puts the cursor
  back in the title; the parent, type and unit stay. *More fields...* opens the full form with the parent and type
  preset. The photos are attached to the new item in one step; if that fails the line stays and a message says so.
- **Structure tree**: a **+** on a node opens the item form with the node as parent (and the active structure view); the
  form shows the line's attributes as soon as a parent and a type are chosen. A frozen element offers **+** only where
  the line is metadata of the view (`editable_on_frozen_source`).
- **Item, tab *Files***: *Attach files* (several at once) and *Take photos* (`accept="image/*" capture="environment"`,
  several at once). More than 20 files are sent in batches of 20 (one iteration per batch). Images show as a grid of
  thumbnails above the file table; a click opens the original in a lightbox with previous / next (arrow keys) and the
  download of the original.

Not included: an offline queue for photos taken without a network (an upload is refused as a whole and has to be
sent again), annotations on photos, thumbnails of PDFs and of other image formats (HEIC), and creating the item and its
photos in one request (the line and the photos are two steps, the first is atomic and the second is too).
