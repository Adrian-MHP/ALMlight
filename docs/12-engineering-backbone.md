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
| [Test execution](#124-step-by-step-test-execution-and-defects) | Test steps, step-wise execution with actual results, defect from a failed step | Test cases, test runs → *Test records* |
| [Risk management](#125-risk-management-fmea) | FMEA risks with S/O/D, RPN and level, mitigation links, risk matrix before/after mitigation | *Risks* |
| [Release planning](#126-release-planning) | Releases/milestones with timeline, progress, schedule status, burn-up; planning items | *Plans* |
| [Bill of materials](#127-bill-of-materials-effectivity-and-where-used) | Multi-level BOM with quantities, units, find numbers, effectivity, roll-up, Excel/CSV, where-used | *Structure* → *BOM*, item tab *Where used* |
| [File management](#128-file-management-check-out-and-check-in) | Check-out/check-in, file revisions with history, preview, release blocked while checked out | Item tab *Files*, home page |
| [Word templates](#129-word-templates-corporate-design) | Export documents into the customer's own .docx/.dotx template | *Settings* → *Import / Export*, document *Export* |
| [Single sign-on](#1210-single-sign-on) | OpenID Connect (Entra ID, Keycloak, Okta) with PKCE, user provisioning, admin group | Sign-in page; [operations](08-operations.md#single-sign-on-oidc) |
| [Template updates](#1211-template-updates) | New template capabilities taken over into existing projects, additively | *Settings* → *Information model* |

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
  skipped. Every record remembers where it came from.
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

## 12.7 Bill of materials, effectivity and where-used

![Multi-level BOM](images/bom.png)

- The structural `contains` link carries **quantity** (≥ 0), **unit**, **find number** and **effectivity**
  (*effective from / until*).
- *Structure* → **BOM**: the multi-level BOM (`.1`, `..2` levels) with find number, revision, state, quantity, unit,
  **rolled-up total quantity** and effectivity; *Effective on* shows the BOM valid on a date; quantities and
  effectivity are edited in place (in parents that are not frozen); export to **Excel/CSV** (with path and totals).
- **Where used** on every element: all paths up to the top-level products and documents, with the quantity per
  parent — also in other projects that reuse the element.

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
