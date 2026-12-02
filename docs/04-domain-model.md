# 4 Domain model

## 4.1 Overview

```mermaid
erDiagram
    PROJECT ||--o{ ITEM : contains
    PROJECT ||--|| PROJECT_CONFIG : "information model (template copy)"
    PROJECT ||--o{ MEMBER : "user + role + hours per day"
    ITEM ||--|{ ITEM_VERSION : "immutable versions"
    ITEM ||--o{ LINK : "source of"
    ITEM ||--o{ LINK : "target of"
    ITEM ||--o{ WORKFLOW_EVENT : "state history"
    ITEM ||--o{ APPROVAL_REQUEST : "approvals"
    APPROVAL_REQUEST ||--o{ APPROVAL_VOTE : votes
    ITEM ||--o{ COMMENT : comments
    ITEM ||--o{ EXTERNAL_REF : "digital thread"
    ITEM_VERSION }o--o{ BLOB : "attachments (sha256)"
    PROJECT ||--o{ BASELINE : snapshots
    BASELINE ||--|{ BASELINE_ITEM : "item -> version"
    BASELINE ||--o{ BASELINE_LINK : "link copies"
    ITEM ||--o{ TEST_RECORD : "test run results"
    PROJECT ||--o{ AUDIT_ENTRY : "hash-chained"
    ITEM ||--o{ WORK_RECORD : "hours per user and day"
    PROJECT ||--o{ REPOSITORY : "Git mirror"
    REPOSITORY ||--o{ REPO_COMMIT : "indexed commits"
    REPO_COMMIT ||--o{ COMMIT_LINK : "linked revisions"
    ITEM ||--o{ COMMIT_LINK : "linked revisions"
```

## 4.2 Information model (configuration)

Each project holds a copy of a **process template** (see [configuration guide](07-configuration-guide.md)):

- **Item types** — key, label, key prefix (`SYS` → `SYS-12`), category (requirement, architecture, verification,
  change, document, variability, other), workflow, `change_controlled`, `document`, custom **fields**
  (string, text, integer, number, boolean, date, enum, multienum, tags, user, url; required, default, pattern;
  computed: formula, classify, or a matrix that looks a rating up in a table of two other enum fields, see
  [7.2.1](07-configuration-guide.md#721-computed-fields-formula-classify-matrix-scored-options)).
- **Link types** — label and reverse label, allowed source/target types, `structural` (ordered hierarchy),
  `acyclic`, `suspect_on_target_change`, `editable_on_frozen_source`, link **attributes** (e.g. quantity).
- **Workflows** — states (category, `initial`, `frozen`, `released`, `implementation_open`) and transitions
  (allowed from-states, minimum role, comment required, direct e-signature, approval: roles × count, signature,
  four-eyes, reject target; guards; effects).
- **Semantics** — binds engine features to keys (affects, verifies, satisfies, derives, requires/excludes links;
  test case / test run / stakeholder / element types; plans, tasks, dependency attributes, estimate and capacity).
- **Translations** — labels of the model in other languages (`translations.de`: English label → German label).

## 4.3 Items and versions

An **item** is any engineering object. The `items` row is the current state (denormalised for search);
every content change appends an immutable **item version**.

| Concept | Meaning |
|---|---|
| Key | Human-readable, per project and prefix: `SYS-12`; never reused |
| Revision | Formal generation `A, B, C …` (or `1, 2, 3`); a new revision starts with *Revise* |
| Iteration | Save within a revision: `A.1, A.2 …` |
| Version number | Monotonic per item (1, 2, 3 …) — used for optimistic locking and pinning |
| Head version | Current content |
| Released version | The version that was last released (stays valid while a new revision is in work) |
| Content | Title, rich-text description (canonical HTML, images by reference), custom fields, applicability expression, attachment list |
| Metadata | Owner, created/updated by/at — owner changes do not create versions |

Rules:

- Content can only change in non-frozen states (e.g. Draft / In Work). Frozen states lock the content.
- A released item is never edited: **Revise** creates the next revision in the initial state.
- **Change-controlled** types can only be revised under a change order that is *in work* and lists the item as
  affected. All iterations of that revision are attributed to the change order.
- Restoring an old version creates a new iteration with the old content (history is never rewritten).
- Released items cannot be deleted (make them obsolete); other deletes are soft deletes.

## 4.4 Links and traceability

A **link** is typed and directed. Convention: **the source depends on the target**
(`TC-3 verifies SYS-2`, `SE-5 satisfies MRQ-1`, `SYS-1 derives from STK-1`). A link belongs to its source:
a frozen source cannot gain or lose links (unless the link type allows it).

- **Suspect links**: when the target's content changes, links of types with `suspect_on_target_change` become
  suspect until a user confirms them — the dependent item must be reviewed.
- **Structural links** (`contains`) are ordered (float positions) and build documents, product structures and the
  feature tree. An element may be used in several parents (reuse), even across projects.
- **Impact analysis** follows dependency links backwards (transitively) and adds the *where-used* chain along
  structural links.
- Links can carry attributes (quantity) and an applicability expression (variant-specific structure).

**Links across projects.** A link may lead to an item of another project (`target: "PLAT:SE-4"`); creating it needs at
least the viewer role there. The *other end* is then shown only to people who can read that project, by the same
rules as `get_project` (member, administrator, or a project open to every signed-in user). For everyone else the link
stays — it counts, it can be suspect, it affects coverage — but the far end is returned as
`{"project": "PLAT", "redacted": true}`: no key, title, field, state, result or date. The owner of the link decides
nothing here; the *reader's* access does. Where a flat list of keys has no room for a marker (CSV/Excel link columns,
ReqIF, the link lines of a document export), the link is left out instead. A roll-up never reads what is hidden: a hidden
test case counts as "not run" (so a requirement is never reported verified on evidence the reader cannot see), a hidden
item planned into a release is not part of that release's progress for them. Audit entries that name a hidden item are
shown as "change involving project X", the live channel and notifications drop the far end from their text.
The rule is implemented once (`projects.access.readable_project_ids` / `may_read`) and listed per endpoint in
[9.17](09-api-and-integrations.md#917-cross-project-links-and-access) ([ADR-0041](adr/0041-cross-project-links-are-redacted-for-readers-without-access.md)).

## 4.5 Lifecycle, approvals and signatures

The state of an item is lifecycle metadata, not content: transitions do not create versions but are recorded as
**workflow events** (status accounting) and in the audit trail.

- **Guards** block a transition until a condition holds: `contained_items_released`, `has_affected_items`,
  `affected_items_revised`, `all_records_executed`.
- **Effects** run after a transition: `release_affected_items` (closed-loop change; only the items of the order's own project, see [7](07-configuration-guide.md)).
- **Approvals**: requesting a transition with an approval creates a request pinned to the current version; N users
  with the required role vote; the requester cannot approve (four-eyes) unless configured; a rejection needs a
  comment and can move the item back. Any content or state change invalidates pending approvals.
- **Electronic signature**: password re-entry; the meaning ("Approved: Approve of SYS-4 A.1") is stored with the vote.

## 4.6 Change management (CMII-light)

```
Problem report ──escalates to──▶ Change request ◀──implements── Change order
        │                       │ affects (items)               │ affects (items, action = revise/add/obsolete)
        ▼                       ▼                               ▼
  analysis             impact analysis, CCB approval     revise affected items under the CO
                                                         submit (guard: all revised) → approve → release
                                                         effect: affected items released / obsoleted
```

## 4.7 Baselines

A **baseline** is an immutable snapshot of item versions (and states) plus copies of the links, for the whole project
or a sub-tree (a document or product structure). Revision rules: *latest* (working state) or *released* (latest
released revision; unreleased items left out). Baselines can be compared with each other or with the current state
(added / removed / changed items with field diffs, link changes).

## 4.8 Document branches

A **branch** copies a document's structural sub-tree into new items (outline and outgoing traces included). Each copy
is paired with its source and a **merge base** (a version of either side). The merge preview classifies every field as
changed only in the source, only in the branch, identically on both, or in conflict; merges run in either direction,
write new versions through the normal lifecycle rules and move the merge base forward (see ADR-0011).

## 4.9 Variants (150% model)

- **Features** are items with a unique `code`, a kind (mandatory/optional) and a child group (none / alternative /
  or), arranged in a tree via structural links; cross-tree constraints are `requires` / `excludes` links.
- **Variants** are items whose `selection` lists feature codes; they are validated against the feature model.
- **Applicability**: items and links can carry a boolean expression over feature codes
  (`OUT_HART and (SIL2 or SIL3) and not EX`). Empty = applies to all variants.
- **Resolve**: a selection filters the 150% model to the items and links of one configuration (100%).

## 4.10 Verification and maturity

- Test cases `verify` requirements, elements, functions or interfaces.
- A test run holds **test records**: one result per test case. A record executes one test case version: the **pinned**
  version (selected from a baseline, or frozen on request), else the version of its first result, else — while it has
  no result — the head. Each record keeps its **provenance** (`source`: manual / query / document / baseline / import,
  the specification and the baseline it came from) and its `position` in that specification
  ([ADR-0037](adr/0037-test-run-selection-pinning-and-templates.md)).
- A **test run template** is an item of its own type (`test_run_template`) with the run's properties, run parameters
  (`keyvalue` field) and a selection rule; runs created from it are linked back with `created_from`.
- Verification status of an item: `passed` (all latest results passed on current versions, no suspect link),
  `retest` (results outdated), `failed`, `not_run`, `none`. Variant-specific via the run's variant field.
- **Maturity per element**: specified (allocated requirements released), realised (element released), verified
  (allocated requirements passed), validated (upstream stakeholder needs passed).

## 4.11 Reports

A **report** belongs to a project, is shared or private, and holds an ordered list of widgets (KPI, chart, table,
trend, coverage, matrix, maturity, text, and the KPIs reuse rate, change lead time, re-test effort and module/variant
ratio). Widgets select items with the same filters as the item list (types, states, fields, text, owner, suspect,
variant) and are evaluated on demand (see ADR-0014). KPI, chart and table widgets count, group, sort and cut in the
database (0.13.1): they never load an item's description, so a report over tens of thousands of items with long rich
text stays fast and bounded in memory. A **variant** filter needs each item's applicability expression and therefore
evaluates item by item; it gives the same numbers. Stacked chart segments follow the order of an enum field's
options (else their labels), so a series keeps its colour between evaluations.

## 4.12 Document history, comments and collections

- **Time travel**: a document can be opened as of any instant or baseline; links are versioned (closed and re-created
  on change), so the outline at any time is exact (ADR-0016).
- **Comments** are threads (root + replies) on items, optionally in a document context; threads can be resolved and
  reopened; Word round-trip comments keep the reviewer's name.
- **Collections** bundle document baselines (one per document) for a release; closing freezes them.
- **Recycle bin**: deleted items keep their links (soft delete) and can be restored together with them.

## 4.13 Rich text, images and live editing sessions

- **Rich text** is stored as canonical HTML (one serialiser; equal content, equal bytes). Item references are inline
  `item-ref` spans (`#SYS-12`).
- **Images** (`images`) register content-addressed blobs for a project; texts reference `/api/v1/images/<sha256>`. A
  user may see an image if they are a member of a project that uses it.
- **Live editing session**: per item while people edit it; its unsaved shared state is a **draft** (`collab_drafts`,
  crash safety). Saving produces a normal item version whose change note lists the co-authors.

## 4.14 Audit trail

Every mutation writes an audit entry (actor, action, entity, summary, details, related item ids). Each entry stores
the SHA-256 of its canonical content and the previous entry's hash; `GET /admin/audit/verify` recomputes the chain
and reports the first broken entry.

## 4.15 Time records, capacity and language

- **Work records** (`work_records`): item, user, day, hours, comment. Actuals only (today or earlier, at most 24 h per
  person and day); they do not version the item. Spent = sum of records; remaining = estimate − spent (0 when the
  item is finished). Records are visible to their author and to project managers; totals to every member.
- **Capacity**: `project_members.hours_per_day` (default 8) — used by the resource load and levelling.
- **Language**: `users.locale` (`en`, `de` or empty = browser language) — used for the interface, server messages,
  e-mail digests and exports. Stored texts (audit summaries, notifications) remain English and are translated when
  read.

## 4.16 Repositories, linked revisions and external identities

- **Repositories** (`repositories`): clone URL, provider (github, gitlab, bitbucket, azure, git), web URL, sealed
  token, branches and tags (refs), sync state. The mirror itself is a bare Git repository in `<data dir>/vcs`.
- **Commits** (`repo_commits`): indexed metadata per repository (hash, parents, author, dates, message, changed files
  with line counts). **Linked revisions** (`commit_links`): commit ↔ item, source `message` (key in the commit
  message) or `manual`.
- **External identities**: imported elements of other tools are external references of the item (system `ea`,
  `medini`, `sysml`, kind `element`, the source id, a hash of the imported content and the item version after the
  import) — the basis for updates, conflict detection and round trips.

## 4.17 Access: roles and open projects

Access to a project comes from **membership** with one of the roles viewer < contributor < reviewer < manager
(`project_members`); administrators act as managers everywhere; non-members get "not found". A project can in
addition carry an **open role** (`projects.open_role`: viewer, contributor, reviewer or none): every signed-in user
holds it without being a member, and where both apply the higher role counts. It serves example projects and
company-wide read access; members only is the default. Resource planning and notifications still use explicit
members. The change is a manager action and is recorded in the audit trail.
