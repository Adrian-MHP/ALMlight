# 13 Feature catalogue — Ariadne compared with an enterprise engineering backbone

This catalogue lists what Ariadne 0.15 delivers, grouped by the capability areas customers know from the enterprise
suites: **Polarion ALM** for requirements, tests, documents and process, and **Teamcenter** for product structure,
change and data management. The reference column describes the capability as users of those suites expect it; it is
an orientation based on publicly documented functionality, not a feature-by-feature statement about a specific
release of those products.

**Legend** ● available · ◐ partly, or by configuration · ○ on the roadmap · — deliberately out of scope

## 13.1 Summary

| Capability area | Reference | Ariadne 0.15 |
|---|---|---|
| Requirements & live documents | Polarion | ● |
| Traceability & impact analysis | Polarion | ● |
| Workflow, review, e-signature, audit | Polarion / Teamcenter | ● |
| Test management | Polarion | ● (run-level parameters; no per-case parameters) |
| Risk management (FMEA, HARA) | Polarion (FMEA/risk templates), medini analyze | ● FMEA, HARA with ISO 26262 ASIL (rule reproduced as data; confirm against the licensed text), safety goals, rating matrices (risk value, assurance level, integrity level), TARA chain ([23](23-safety-security-library.md)) |
| Release planning | Polarion Plans | ● releases, iterations, milestones, capacity, planning board |
| Kanban boards | Polarion boards | ● configurable, drag & drop runs workflow transitions |
| Schedule / timeline | Teamcenter Schedule Manager | ● Gantt, FS/SS/FF/SF dependencies with lag, critical path, baseline comparison, auto-schedule |
| Time recording & resources | Polarion work records, Teamcenter timesheets / resource graph | ● timesheet, spent/remaining, resource load, levelling |
| Queries, bulk edit | Polarion query builder, bulk edit | ● query builder with OR/AND groups, query language, configurable table, bulk edit with preview |
| Change management (closed loop) | Teamcenter / Polarion | ● (change-order effectivity ○) |
| Item/revision model & maturity | Teamcenter | ● |
| Product structure & BOM | Teamcenter | ● engineering and manufacturing structure as views (bill of process —) |
| Variants & configuration | Teamcenter / pure::variants-style | ● |
| Function orientation (evidence reuse, functional chains, shelf) | Teamcenter / PLM add-ons for configured products | ● read-only views, bound through the model ([21](21-function-orientation.md)) |
| Derivation rules (proposals from engineering knowledge in the model) | Knowledgeware, rule-based object creation, derive-from-document | ● preview, apply by a person, provenance, safe re-runs ([24](24-derivation-rules.md)) |
| Reusable solution library for tailored deployments | — | ◐ process templates, demo datasets and a derivation playbook ([22](22-solution-library.md)) |
| Document & file management (vault) | Teamcenter | ● (CAD integrations —, 3D viewer ○) |
| Collaboration & notifications | Polarion / Active Workspace | ● |
| Reporting & dashboards | Polarion LiveReports / Teamcenter reporting | ● |
| Search & saved queries | both | ● query language, saved views with columns |
| Integration & identity | both | ● REST, webhooks, ReqIF, OIDC, Git, Enterprise Architect, medini analyze, SysML v2, MATLAB/Simulink, ERP handover as files (OSLC, Jira ○) |
| Code / version control | Polarion Git integration | ● linked revisions, repository browser, branches per item |
| Localisation | both | ● English and German (interface, model labels, server messages, e-mails, exports) |
| Scale-out & multi-site | Teamcenter | — single site, one app process |

## 13.2 Requirements and live documents

| Capability | Reference expectation | Ariadne | Notes |
|---|---|---|---|
| Documents assembled from individually versioned items | Polarion LiveDoc | ● | Headings, numbering, reorder, inline add/edit, reuse of existing items |
| Rich text: formatting, lists, tables with merged cells, images | LiveDoc editor | ● | One canonical format for editor, Word, PDF, ReqIF, Excel |
| Real-time co-editing with presence | LiveDoc collaboration | ● | Live cursors, block presence, sessions saved as versions with co-authors |
| Configurable item types, fields, link types, workflows | Polarion project templates | ● | YAML process templates, validated against existing data |
| Computed fields | Polarion calculated fields / scripts | ● | Formulas and classification bands, live in forms |
| Word export, PDF export | Polarion export templates | ● | Word in the **customer's corporate template** (placeholders, TOC, styles); PDF in the standard layout |
| Word round trip (review in Word, re-import edits and comments) | Polarion round trip | ● | Edit or comments-only copies, conflict detection |
| ReqIF import/export (OEM/supplier exchange) | Polarion ReqIF | ● | `.reqif`/`.reqifz` with images, mapping wizard, update on re-import |
| Document history, time travel, compare | LiveDoc history/compare | ● | Any change point or baseline; word-level diff; cross-project compare |
| Branch and merge documents | Polarion document branching | ● | Field-level 3-way merge in both directions |
| Threaded comments, resolve, @mentions | LiveDoc comments | ● | Comments in documents and items; mentions notify |
| Recycle bin, collections of document baselines | Polarion collections | ● | |

## 13.3 Traceability and impact

| Capability | Reference expectation | Ariadne | Notes |
|---|---|---|---|
| Typed links with allowed source/target types | both | ● | Cross-project links; the far end is redacted for readers without access to that project ([9.17](09-api-and-integrations.md#917-cross-project-links-and-access)) |
| Suspect links when a linked item changes | Polarion suspect links | ● | Review and confirm |
| Impact analysis | both | ● | Dependents and where-used |
| Traceability matrix and coverage | Polarion | ● | From stakeholder needs to test results |
| Gap queries (unverified, unallocated, unmitigated, unplanned) | Polarion queries | ● | Saved as shared views; export of the current view |

## 13.4 Workflow, review and compliance

| Capability | Reference expectation | Ariadne | Notes |
|---|---|---|---|
| Configurable lifecycles with guards and effects | both | ● | Freeze per state, role per transition |
| Approvals by role, four-eyes principle | Polarion approvals / Teamcenter workflow signoff | ● | N approvers, rejection path, inbox |
| Electronic signatures (password re-entry, meaning) | 21 CFR Part 11 style | ● | |
| Tamper-evident audit trail | both | ● | Hash chain with verification |
| Information classification (marking) | ISO/IEC 27001 Annex A 5.13 labelling, Polarion/Teamcenter document markings | ● | Levels as model data; a project default and an optional item marking; banner and badge in the UI, stamp on every export (header, file name, page header and footer, manifest), giving it out audited as `export.marked`. Labelling only, no access control; see 4.18, 9.18, ADR-0050 |
| Role-based access | both | ● | Viewer, contributor, reviewer, manager, admin; no per-field ACLs (◐) |
| Safety & security templates (ISO 26262 with SOTIF, ISO/SAE 21434, IEC 62443, IEC 61508, combined automotive) | standard-specific solution templates | ● | Five templates in their own picker category, orientation not compliance, no standard text, German labels ([23](23-safety-security-library.md)) |
| Process templates for other standards (ASPICE, IEC 62304) | Polarion solution templates | ◐ | Systems-engineering template; further standard templates are YAML work per customer |

## 13.5 Test management

| Capability | Reference expectation | Ariadne | Notes |
|---|---|---|---|
| Test cases with steps | Polarion test steps | ● | Up to 300 steps, versioned with the case |
| Test runs pinned to versions | Polarion test runs | ● | Re-test detection when a case changes |
| Step-by-step execution with actual results | Polarion execution view | ● | Result derived from the steps |
| Defect from a failed step | Polarion "create defect" | ● | Quotes step, expected, actual; linked and referenced |
| CI results (JUnit) | Polarion importers | ● | Import creates a run; a run can be exported again as JUnit XML (round-trips) |
| Test cases picked from the project or by query | Polarion / TestRail / Xray | ● | Selection by keys or by the item list's query; preview before adding; cases already in the run are skipped |
| Test cases selected from a specification | Polarion "document" mode, Jama test plans | ● | In document order, nested sections included; applies the run's variant |
| Test run frozen on a baseline of the specification | Polarion "revision", Jama baselines | ● | Every record is pinned to the baseline's version; later edits of the live case do not change the run |
| Run properties (kind, build, environment, variant) | Polarion run properties | ● | `run_kind` and `parameters` are template fields (YAML) |
| Test run templates | Polarion run templates, TestRail milestones | ● | A template item with fields and a selection rule; runs link back (`created_from`) |
| Parametrised runs | Polarion test parameters, Xray environments | ◐ | Run-level parameters (`keyvalue`); per-case parameters and a combination matrix are not built |
| Run overview metrics | TestRail run summary, Jama cycle progress | ● | `GET …/summary`: progress, results, pass rate, defects, outdated, time, testers, requirement coverage |
| Run reports | Polarion test run report | ● | Excel, CSV, JSON (formula-injection safe) and a PDF report: header, summary, results, findings with failed steps and defects, requirement coverage, sign-off block; no charts, report templates or e-signatures |
| Offline execution round trip | Polarion Excel round trip, Xray/TestRail-style spreadsheets | ● | The run's Excel export is the form; the filled-in file goes back into the same run by test case key, with a preview. Origin hashes tell a stale file from a tester's change: conflicts with results entered online meanwhile are held back unless overwritten. The importing user is the executor; a blank cell never clears a value; a different tester per row is not supported |
| Test specification exchange with steps | Polarion Excel import/export, TestRail and Xray case import | ● | Excel, CSV and JSON, one row per step; update by key, create below a document, all-or-nothing, frozen or change-controlled cases refused; no rename, move or delete by file, no baseline export |
| Result history per test case | Polarion, TestRail, Xray test result history | ● | Tab *Test history*: every record of the case across the project's runs, newest first, with run, release, result, tested version and *outdated*, tester, duration, comment and defect; filter by result and release (with sub-releases), counts and last passed / last failed. Redacted release far end for readers without access to that project (ADR-0041). No cross-project runs, no variant filter, no export of the history |
| Regression run from earlier results | TestRail, Xray re-test of failed cases | ● | Selection source `run`: failed or blocked (any result filter) cases of named runs or of a release's runs enter a new run at the current version, unpinned, with the run they came from recorded; preview first. A case that failed and then passed in a later run of the scope is not picked for *failed*. A one-off snapshot (see the re-sync row); no "failed at least once" mode |
| Verification roll-up of a release | Polarion Plans, test-run summaries | ● | Plan detail: status, cases passed / failed / retest / not run, runs by kind, per-run results and the failing cases, over the release and its sub-releases. Cases in projects the reader cannot read count as not run, so the status is never *passed* while anything is hidden. Computed on request on the detail only; no as-of-baseline roll-up |
| CI result formats (TestNG, NUnit, xUnit.net, TRX, Robot Framework, Cucumber) | Polarion importers, Xray/TestRail CI integrations | ● | One importer, format detected from the file, preview with `dry_run`; hardened XML/JSON parsing with caps. Result files of single test-management tools, Allure and TAP are not read |
| Polarion "automatic" selection (re-sync) | Polarion | ◐ | Selection is still a snapshot, taken on request. What exists: the same selection can be applied again to add the cases that are missing (cases already in the run are skipped), a run can be filled from earlier runs, or from every run planned into a release, filtered by result (`run` source), and one selection can be added to up to 20 runs in one action. Not built: a standing or auto-sync rule that re-selects when a release or a specification changes, a one-click re-sync from the provenance stored on the records, and a `run` rule on run templates (their rule is still a specification or a query) |

## 13.6 Risk management

| Capability | Reference expectation | Ariadne | Notes |
|---|---|---|---|
| FMEA: severity, occurrence, detection, RPN, level | Polarion FMEA / risk templates | ● | Computed and classified |
| Risk matrix before/after mitigation | risk dashboards | ● | Click-to-filter register |
| Mitigation traceability | both | ● | `mitigated by` → requirements, design, tests (suspect on change) |
| Residual-risk acceptance with e-signature | regulated processes | ● | Approval workflow |
| HARA/ASIL determination tables | ISO 26262 templates, medini analyze | ● | Hazard type with S/E/C, ASIL computed per ISO 26262-3 (rule reproduced as data; confirm against the licensed text); HARA import/export |
| Rating matrices (risk value, assurance level, integrity level) | risk-assessment tools | ● | Computed lookup fields from two ratings, scored options, a heat map page with before/after treatment; the tables of the shipped templates are examples to calibrate ([7.2.1](07-configuration-guide.md#721-computed-fields-formula-classify-matrix-scored-options), [23](23-safety-security-library.md)) |
| TARA chain (assets, damage and threat scenarios, attack paths, risk value, goals, claims, controls) | threat-analysis tools | ● | Item types and links with computed impact, attack potential, feasibility, risk value and assurance level; suspect links guard the copied ratings |

## 13.7 Planning and work management

| Capability | Reference expectation | Ariadne | Notes |
|---|---|---|---|
| Releases, iterations, milestones as a hierarchy | Polarion Plans | ● | Sub-plan scope rolls up into the release |
| Estimates, capacity and load | Polarion Plans | ● | Estimate field on plannable items, capacity per plan |
| Planning board (backlog ↔ plans) | Polarion planning view | ● | Drag & drop, load per column |
| Progress, schedule status, burn-up and burn-down | Polarion Plans | ● | By items or by estimate |
| Configurable Kanban boards | Polarion boards | ● | Columns/swimlanes by status, owner, plan, type or field; WIP limits; drag & drop runs transitions |
| Gantt timeline with tasks, milestones, dependencies | Teamcenter Schedule Manager | ● | Finish-to-start, start-to-start, finish-to-finish, start-to-finish, lag/lead in working days; drag to reschedule |
| Critical path, slack, scheduling conflicts | Teamcenter Schedule Manager | ● | Working-day slack per dependency type against successors and plan deadlines |
| Auto-scheduling | Teamcenter Schedule Manager, MS Project | ● | Resolve conflicts or as soon as possible; preview; per plan |
| Schedule baseline comparison | Teamcenter Schedule Manager | ● | Baselined dates shown under every bar |
| Time recording, weekly timesheet, spent/remaining effort | Polarion work records, Teamcenter timesheets | ● | Records visible to author and managers, totals to all |
| Resource load per person and week, capacity | Teamcenter resource graph | ● | Hours per day per member; overloads with the tasks behind them |
| Resource levelling | Teamcenter, MS Project | ● | Greedy, keeps dependencies, preview; no skills/calendars per person (◐) |
| Verification status of a release | Polarion Plans | ● | The plan detail rolls up the test runs and test cases planned into the release and its sub-plans (see 13.5). Unlike the progress figure it counts what the reader cannot see as *not run* instead of dropping it, so its total can differ from the number of items listed |

## 13.8 Change management

| Capability | Reference expectation | Ariadne | Notes |
|---|---|---|---|
| Problem report → change request (CCB) → change order | Teamcenter change management (CMII) | ● | Affected items with actions |
| Revise only under an open change order | Teamcenter | ● | Change-controlled types |
| Release of affected items with the change order | Teamcenter | ● | Blocked while files of affected items are checked out |
| Effectivity on change orders (date/serial) | Teamcenter | ○ | Date effectivity on BOM lines is available |

## 13.9 Product data: items, revisions, BOM, variants

| Capability | Reference expectation | Ariadne | Notes |
|---|---|---|---|
| Item / revision model (A.1 … B.1), maturity states | Teamcenter | ● | Immutable versions, diff, restore |
| Multi-level engineering BOM: quantity, unit, find number | Teamcenter Structure Manager | ● | Rolled-up totals, in-place editing |
| Date effectivity on BOM lines | Teamcenter | ● | "Effective on" view |
| Where-used (also across projects) | Teamcenter | ● | With quantities per parent |
| BOM export | Teamcenter | ● | Excel/CSV with paths and totals |
| Structure import from a spreadsheet: levels, line quantity / unit / find number | Teamcenter Structure Manager and Active Workspace Excel import, 3DEXPERIENCE structure import | ● | `level` or `parent` column, `line.*` columns validated against the link type, `#local` keys (repeated = one item, two parents), references to existing items and to other projects (`PROJ:KEY`, reference-only, no existence leak); dry run, all-or-nothing, row numbers; the BOM export re-imports unchanged; a moved line keeps its attributes. No import of alternates / substitutes or serial effectivity |
| Mass / cost / power roll-up over the structure, measured-vs-sum on assemblies, BOM columns from the model | Teamcenter mass and property roll-up in Structure Manager, cost roll-up in product cost management; 3DEXPERIENCE weight and balance, EBOM attribute roll-up | ● | `semantics.bom_rollup_fields` (number / integer fields) and `bom_columns`; part = own × quantity, assembly = sum of its lines with its own value shown as measured and the delta; missing values flagged `incomplete`, never zero; effectivity filters; a hidden cross-project line contributes nothing and is only counted; totals footer, Excel/CSV columns and a totals sheet. No unit conversion (the unit lives in the field label), no write-back of the total into a field |
| Printable item labels with a QR code that opens the item (sheets and label rolls, extra field lines, from a selection, a query or a structure) | Label and barcode printing for physical parts in PLM service and manufacturing modules and in laboratory systems | ● | PDF, `POST /projects/{key}/labels.pdf`; QR holds the item address when the public URL is set; see 12.13 |
| Add a structure line with its quantity in one step (add-line row, "+" in the tree), several photos at once with a gallery and thumbnails | Active Workspace "add" with inline BOM-line editing and image views of datasets; 3DEXPERIENCE product-structure editor "insert new" | ● | `parent_attributes` on item creation (item and line atomic); `files` on the attachment upload (one iteration, one audit entry, all or nothing, at most 20); cached metadata-free thumbnails, originals untouched; see 12.14 |
| Variants: feature model, constraints, 150 % → 100 % | Teamcenter variants / product configurator | ● | Applicability on items and links, configurator, variant documents |
| Baselines (latest / released revision rule) | Teamcenter baselines | ● | Project, document or structure scope; compare |
| Substitutes/alternates, serial/lot effectivity | Teamcenter | ○ | |
| Classification library | Teamcenter Classification | ◐ | Item types and fields; no hierarchical class library |
| Several structures over the same items (engineering, manufacturing, service ...) as views; derive a structure by reference (copy / flat), move and import per view | Teamcenter BOM view types and "Generate / create MBOM", 3DEXPERIENCE EBOM → MBOM | ● | `semantics.bom_views`; every view its own structural link type; `?view=` on BOM, exports, where-used, tree, move, creation and import; derive with a dry run by default; see 12.7 and ADR-0047 |
| Structure compare / manufacturing accountability check (EBOM ↔ MBOM): per matched item the total quantity on both sides, match by identity, field value, link or a shared target of a link, consumables excluded by a query | Teamcenter BOM compare and accountability check, 3DEXPERIENCE EBOM ↔ MBOM consistency | ● | `GET /projects/{k}/structure-compare` (+ `.csv` / `.xlsx`; `match=shared:<link>`); matched, quantity differs, only left / right, multiple; hidden cross-project lines counted and never matched |
| Derive a structure through a link: each item replaced by the item it is linked to (a serial unit by its catalogue item), unmapped levels lifted, equal targets merged with summed quantities, ambiguity refused | Teamcenter generate-from-structure with item mapping, 3DEXPERIENCE EBOM → MBOM transfer with a mapping rule | ● | `derive-structure` with `map_through`; preview with `mapping`; targets in other projects counted, never named |
| Manufacturing BOM, bill of process | Teamcenter Manufacturing | ◐ | The manufacturing **structure** is a view with the accountability check (rows above); the bill of process (operations, resources, work instructions) and MES stay out of an engineering backbone for SMEs |

### Function orientation

| Capability | Reference expectation | Ariadne | Notes |
|---|---|---|---|
| Evidence reuse per configuration | Configured-product compliance matrices | ● | Per compliance requirement: available, to be rechecked, in progress, missing; physical tests reused or open; nearest configurations; ad-hoc selection for offers |
| Functional chains | Functional architecture views | ● | Requirements, functions, ordered steps, tests and evidence per chain, with status and gaps; per configuration |
| Shelf of function building blocks | Platform / offer matrices | ● | Function against platform or offer level, how it is offered and how well its evidence is in place |
| Who may confirm evidence links | Role rules per link | ● | `confirm_min_role` per link type |
| Trimmed menu per customer | Role-specific menus | ◐ | `hidden_pages` of the information model; presentation only, not access control |
| Assistant tools for both views | — | ● | `evidence_coverage`, `functional_chain`, offered only where the model binds them |

### Derivation rules

| Capability | Reference expectation | Ariadne | Notes |
|---|---|---|---|
| Proposals from a language model, local first | AI assistants in PLM suites, generative authoring | ◐ | Template block `derivation_model`: the template fixes items and links, the model fills text slots only; strict JSON answer, unusable answers skip their item; same preview, digest and apply as rules; `semantics.local_models_only` forbids cloud models for derivation and the assistant (cloud-proxied Ollama tags are never local; signed answers, a limit on concurrent model runs, no connection held while the model thinks; [24.7](24-derivation-rules.md#247-proposals-from-a-language-model), [19.4](19-ai-assistant.md)) |
| Engineering knowledge as rules in the model | Knowledge templates, rule-based object creation | ● | Template block `derivation_rules`: per component class the functions it realises and the requirements it implies, per requirement kind a test skeleton; validated when the model is saved ([24](24-derivation-rules.md)) |
| Exact proposals over a structure or a query | Derive-from-document, template instantiation | ● | Preview of create / update / reuse / unchanged / conflict / frozen with reasons and links; nothing is written until a person applies; single proposals can be left out |
| Provenance and safe re-runs | — | ● | Rule, sources with versions and confirming person per derived item; a re-run updates what was derived and never what a person changed |

## 13.10 Document and file management

| Capability | Reference expectation | Ariadne | Notes |
|---|---|---|---|
| Files attached to item revisions | Teamcenter datasets | ● | Content-addressed store, versioned with the item |
| Check-out / check-in (exclusive lock) | Teamcenter | ● | Manager can cancel; audited |
| File revisions with history | Teamcenter | ● | Download any revision |
| No release while checked out | Teamcenter | ● | Review, release and change-order release are blocked |
| Preview | Active Workspace | ● | Images and PDF |
| CAD integrations (NX, SolidWorks, Creo) | Teamcenter integrations | — | External references to CAD/PDM objects (◐) |
| 3D visualisation | JT viewer | ○ | |

## 13.11 Collaboration, reporting, search

| Capability | Reference expectation | Ariadne | Notes |
|---|---|---|---|
| Watch / subscriptions | Polarion watches / Teamcenter subscriptions | ● | Watching a document covers its content |
| Notifications (owner, approval, mention), live and by e-mail | both | ● | Bulk changes collapse into one summary; e-mail digests |
| User-built reports and dashboards | Polarion LiveReports | ● | KPI, chart, table, trend, coverage, matrix, maturity widgets; Excel/PDF |
| Engineering KPIs | | ● | Reuse rate, change lead time, re-test effort, variant ratio |
| Full-text search | both | ● | |
| Query builder with field chips (any field, links, dates, users) | Polarion query builder | ● | *is / is not*, Any/None, periods, link gaps |
| Query language (copy, paste, edit) | Polarion Lucene queries | ● | `field:value`, `OR`/`AND` across fields with parentheses, `NOT` on clauses and groups, ranges, relative dates |
| Conditions on the far end of a link (`link.verifies.in:{field.method:analysis}`), nested to depth 2 | Polarion linked-work-item conditions, Teamcenter Active Workspace related-object criteria | ● | Inside `OR` / `AND` / `NOT` (`NOT` includes items without a link); structured form `op: "match"` round-trips through saved views, boards and bulk edit; far ends in the same project only (another project's item never matches and is not revealed); unknown field or link type and depth 3 are refused by name |
| Report widgets filter with the query language; KPI sum / average of a number field | Polarion report widgets over queries, Teamcenter reports with summed attributes | ● | `filter.ql` through the item list's engine and project scope (the KPI equals the list count); `metric: sum \| avg` over number / integer fields only; items without a value are reported as missing, never added as zero |
| Configurable table: columns, sorting, preview | Polarion work item table | ● | Custom-field columns, saved with views |
| Bulk edit with preview | Polarion bulk edit | ● | Fields, owner, status, plan, links, watch, delete |
| Workflow viewer | Polarion workflow viewer | ● | Current state, path taken, possible transitions |
| Scheduled report e-mails | both | ○ | |

## 13.12 Integration, identity, operations

| Capability | Reference expectation | Ariadne | Notes |
|---|---|---|---|
| REST API with OpenAPI, API tokens | both | ● | |
| Webhooks in (GitHub, Azure DevOps) and out (signed) | both | ● | Transactional outbox |
| Git repositories: linked revisions, repository browser | Polarion (SVN/Git) | ● | GitHub, GitLab, Bitbucket, Azure Repos, any Git server; commits by item key or by hand; diffs, files, branches; GitHub pull requests; branch per item |
| Enterprise Architect connector | Polarion connector for EA (partner products) | ● | Import .qea/XMI with mapping and GUID identity, export EA XMI, write-back into .qea |
| medini analyze connector | medini–Polarion integration | ● | HARA and FMEA (Excel/CSV) both ways, safety requirements via ReqIF |
| SysML v2 API connector | Cameo/SysML v2 integrations | ● | Requirements, parts, actions, interfaces with satisfy relations, read page by page; links to existing items instead of duplicating (preview first); tested over HTTP against a stub and a recording of SysON, not against a real Cameo; read-only |
| MATLAB/Simulink connector | Polarion Simulink connector (R26.12: R2026a/R2026b, REST API, version-aware links into branched models, per-project configuration, protected statuses skipped) | ● | Models, System Composer architectures, Stateflow; Requirements Toolbox links; a model line per branch synchronised from Git at a commit, document-branch pairing, protected workflow states, cleanup, element look-up API, "Open in Simulink"; no MATLAB plug-in, no write-back into the model |
| ERP handover connector (files) | Teamcenter Gateway for SAP (material master, BOM, routing), 3DEXPERIENCE ERP integrations | ● | Released part masters, BOM of a chosen structure view and routing as CSV in a zip or an Excel workbook; column presets (generic, SAP-like) with per-column overrides; delta against a baseline; ERP material numbers come back as external references; export and numbers audited; see 17.6 |
| CSV/Excel import/export, project archives | both | ● | Dry run, all-or-nothing |
| Single sign-on | both | ● | OpenID Connect (Entra ID, Keycloak, Okta); LDAP/SAML via an IdP broker (◐) |
| OSLC, Jira connectors | Polarion/Teamcenter connectors | ○ | Roadmap (the connector framework makes them parsers/clients only) |
| Localised UI | both | ● | English and German; model labels translated per customer; further languages by adding dictionaries |
| Deployment | server installation | ● | Two containers, automatic migrations, backup/restore |
| High availability, multi-site replication | Teamcenter | — | Single app process per installation |

## 13.13 Positioning

Ariadne covers the daily engineering-backbone work of an SME — requirements and documents, traceability, tests,
risks, plans, boards, schedules, change, BOM, variants and files — in one data model with one history, one audit trail and one user
interface, delivered in two containers. It deliberately leaves out what only large OEM organisations need
(manufacturing planning, CAD-authoring integrations, multi-site replication). Where the enterprise suites
remain the system of record, Ariadne exchanges data through ReqIF, Word, Excel and the REST API.
