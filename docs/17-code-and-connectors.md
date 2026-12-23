# 17 Code (Git) and connectors to engineering tools (0.8)

Version 0.8 connects Ariadne to the tools around it: Git repositories the way Polarion integrates them (linked
revisions, repository browser), and connectors to **Enterprise Architect**, **medini analyze** and **SysML v2**
servers. Every connector imports with a preview and a mapping onto the project's information model, keeps the
identity of each source element, and can be repeated; the exports go back in the formats the tools read.

| | Where | Direction | Formats |
|---|---|---|---|
| [Git](#171-git-repositories-and-linked-revisions) | Code page, item → Development | read (and create branches) | HTTPS clone URL: GitHub, GitLab, Bitbucket, Azure Repos, any Git server |
| [Enterprise Architect](#172-enterprise-architect) | Connectors | import, export, write-back | `.qea`/`.qeax` (EA 16+), XMI 2.1 |
| [medini analyze](#173-medini-analyze) | Connectors | import, export | HARA and FMEA as `.xlsx`/`.csv`, safety requirements as ReqIF |
| [SysML v2](#174-sysml-v2-api) | Connectors | import | OMG Systems Modeling API (SysON, Cameo, …) |
| [ERP handover](#176-erp-handover) | Connectors | export, numbers back | `.csv` in a zip or one `.xlsx` — any ERP reads files |
| ReqIF | Settings → Import / Export | import, export | `.reqif`, `.reqifz` (DOORS, Polarion, codebeamer, OEM portals) |

## 17.1 Git repositories and linked revisions

**Connect** (managers, Code page → *Connect repository*): the HTTPS clone URL, optionally an access token. Without a
token, public repositories are read; private repositories need a token with read access, creating branches one with
write access. The token is stored encrypted with the installation's secret key and never shown again. Local
repositories on the server can be connected by path below `<data dir>/repos-local` (the demo uses this).

**Sync**: the server keeps a bare, read-only mirror (branches and tags) and fetches it every
`ALMLIGHT_GIT_SYNC_MINUTES` (default 10) or on *Fetch now*; a push webhook (Settings → Integrations → GitHub) makes it
fetch at once. New commits are indexed (author, date, message, files with added/removed lines); a first sync reads at
most the latest 5,000 commits. A repository is fetched by one sync at a time (a second request waits and
indexes only what is still new).

**Linked revisions** (Polarion): a commit whose message mentions an item key — `SYS-12: add range check`,
`Fix drift, closes PR-3` — is linked to that item. The item's *Development* tab lists its linked revisions (commit,
title, repository, author, date, link to the provider), the **branches** whose names contain its key and, for GitHub,
the **pull requests** mentioning it. A commit can also be linked **by picking it**: the *Revision to link* list
searches the repository's indexed commits by message, author or hash (the server searches, the list shows the short
hash, the subject, the author, the age and the items the commit is already linked to); *Branch or tag* narrows it to
one branch or release, so the newest entry is the tagged commit — the way to point a requirement at a concrete
software version. Commits already linked to this item are shown but cannot be picked twice. Manual links can be
removed, links from the message stay. Artefacts of other systems (CAD, PDM, builds, work items) stay in *Other
references* as before. *Create branch* proposes `feature/<KEY>-<title>` and creates it in the remote
repository (needs a write token; otherwise the `git checkout -b …` command is offered to copy).

**Code page** (repository browser):

- *Commits*: search by message, author or hash, filter by branch or tag, the items each commit is linked to.
- *Commit*: message, author, parents, branches containing it, linked items (add or remove links), and the diff of
  every changed file.
- *Files*: the tree at any branch, tag or commit, file view with line numbers, history of the file, download.
- *Branches & tags*: last commit and the items named in the branch.

**Query**: `commits:true` (items with linked commits), `NOT commits:true` (implementation gap), `commit:4a7d9af`
(items linked to a commit); also in the query builder (*Code* group).

Security: only HTTPS (and permitted local paths); no prompts or credential helpers; credentials are passed to Git in
the environment, never on the command line; every Git call has a timeout; the mirror is bare (no hooks, no checkout);
paths and revisions are validated; files are downloaded with a sandboxing Content-Security-Policy.

## 17.2 Enterprise Architect

**Import** (Connectors → Enterprise Architect → *Import model…*): an EA 16+ model file (`.qea`/`.qeax`, read
directly — no EA needed on the server) or an XMI 2.1 export. Read are elements with name, notes (formatting kept),
alias, status, version, author, stereotype and tagged values, the package hierarchy, and connectors. `.eap`/`.eapx`
(Microsoft Access) are not readable on the server — save them as `.qea` in EA or export XMI.

The wizard lists the element types and connector types of the file with counts and proposes the mapping:

| In EA | Default in Ariadne |
|---|---|
| Requirement (any stereotype) | System requirement (stakeholder requirement for «stakeholder…»/«business…») |
| Class «block», Component, Part, Node | System element |
| Activity, Action | Function |
| Interface, Port | Interface |
| Use case | Stakeholder requirement |
| «testCase» | Test case |
| Issue / Change / Feature | Problem report / change request / feature |
| «satisfy», «deriveReqt», «verify» | satisfies, derives from, verifies |
| Realisation | realizes |
| Aggregation / Composition | contains (reversed: the whole contains the part) |
| «trace», «refine», Dependency, Abstraction | relates to |

Tagged values and EA properties map onto fields of the same name (e.g. *Priority* → priority). Optionally, new
requirements go into a document with a heading per EA package. Elements are identified by their **EA GUID**: a
re-import updates the same items (new versions only where the model changed). If an item was changed in Ariadne
*and* in EA since the last import, the model is not applied to it — the preview lists the conflict.

**Export XMI**: requirements, elements, functions, interfaces, tests and their links as XMI 2.1 in EA's structure
(UML part plus the "Enterprise Architect" extension with element types, notes, alias, status, stereotypes, tagged
values *Ariadne key*, state and fields, and connectors with stereotypes). Items imported from EA keep their GUIDs;
new items get a stable GUID derived from the item, so a later import maps them back.

**Write back into .qea**: upload the model, choose the package for new elements (and optionally a query): Ariadne
writes into a copy — elements known by GUID are updated (name, notes, alias = key, version, status), new items become
elements of the matching EA type in that package (with the tagged value *Ariadne key*), links between elements
become connectors. New rows are cloned from existing ones of the model, so all EA columns keep valid values. The
original file is never changed on the server.

## 17.3 medini analyze

**HARA** (Excel/CSV, the layout medini analyze exports; English or German column names, a title row above the
header is fine): each hazardous event becomes a **hazard** item with malfunction, operational situation, hazardous
event and S/E/C. The **ASIL is computed** from S, E and C as in ISO 26262-3 (the table is equivalent to S + E + C:
10 = D, 9 = C, 8 = B, 7 = A, otherwise QM; any class 0 gives QM); an ASIL in the file that differs is reported.
Safety goals become requirements (safety relevant, kind *safety*) with ASIL — the highest of their hazardous events —,
safe state and FTTI, linked to the hazards by *mitigated by*.

**FMEA** (Excel/CSV): function/element, failure mode, effect, cause, severity, occurrence, detection, prevention and
detection controls, recommended actions → **risk** items (RPN and risk level computed); item keys mentioned in the
actions (e.g. `SYS-12`) become *mitigated by* links.

**Export**: *Export HARA* and *Export FMEA* write the tables in the same column layout (with the medini IDs kept), so
they go back into medini analyze; re-importing them changes nothing. **Safety requirements** go both ways as ReqIF
(Settings → Import / Export): attributes *ASIL*, *Safe state* and *FTTI* map onto the fields of the same names.

The template (version 5) adds the hazard type with S/E/C and the computed ASIL, and ASIL, safe state and FTTI on
system and subsystem requirements; existing projects take them over as template updates.

## 17.4 SysML v2 API

**Connect** (managers): the base URL of the SysML v2 server (from the Docker container, a server on the host is
`http://host.docker.internal:8080`), optionally a token; choose the project. **Import** reads the latest commit:
requirement and concern definitions/usages (name, short name/requirement id, text and documentation), parts,
actions, interfaces, ports, use cases and verification cases; relations: *satisfy* (`SatisfyRequirementUsage` —
satisfying feature or owning part → requirement), part decomposition and sub-requirements. Default mapping:
requirements → system requirements, parts → system elements, actions → functions, interfaces/ports → interfaces,
use cases → stakeholder requirements, verification cases → test cases; satisfy → satisfies, part of → contains,
sub-requirement → derives from. Elements are identified by their element id; the fetched model is cached for an hour
(large models take minutes on some servers), *Read again* bypasses the cache. Tested with SysON.

## 17.5 Common rules

- Imports need the contributor role, configuration (repositories, SysML server) the manager role; exports are
  available to every member.
- Every import first runs as a **preview** (the real import inside a transaction that is rolled back), then
  applies; each created or changed item gets a normal version with the change note "<tool> import (<source>)";
  the audit trail records the run.
- Source identities are external references of the items (Development tab), so the item shows where it came from.
- Messages and warnings follow the user's language.
- Sample files: `samples/` in the repository.

## 17.6 ERP handover

Hands **released part masters, a bill of materials and the routing** to an ERP as files with a configurable column
mapping, and takes the **ERP's material numbers** back. It is file based, so any ERP (SAP, Business Central, Odoo, a
home-grown one) can read it - the way Teamcenter Gateway for SAP or the 3DEXPERIENCE ERP integrations hand over a
material master, a BOM and a routing, without a live interface. The code is `modules/connectors/erp.py`; the
endpoints are in [09](09-api-and-integrations.md#915-git-repositories-and-connectors-08).

**What is written** (Connectors → *ERP handover* → *Prepare handover*, or `POST …/connectors/erp/export`):

| File | One row per | Default columns (generic preset) |
|---|---|---|
| `materials.csv` | item of the structure, the root included | Material, Ariadne key, Description, Type, Revision, State, Base unit, Part number, Supplier, Mass [g] |
| `bom.csv` | line, grouped by parent | Parent, Position, Component, Quantity, Unit, Valid from, Valid to, Parent / Component Ariadne key |
| `routing.csv` | operation of an item of the structure | Assembly, Operation number, Operation, Description, Work center, Setup time, Run time, Assembly Ariadne key |
| `manifest.json` | the handover | project, root, view, baseline, counts, delta, columns, warnings, generated at, Ariadne version, SHA-256 per file |

- **The structure** is read like the BOM: `view` names a structure view of the model ([12.7](12-engineering-backbone.md))
  - the engineering and the manufacturing structure give different files for the same product -; `effective` applies
  the effectivity dates of the lines. The levels are resolved: every assembly's lines are written **once** (a
  sub-assembly used in three places is one set of lines, as an ERP BOM is), in the order of the structure; the position
  is the line's find number, else 10, 20, 30 ... in the order of the parent's lines (a position used twice under a
  parent is a warning in the manifest). A part without a unit is in `pcs`; the **base unit** of a material is the unit
  of its first BOM line.
- **Material numbers.** The material is the **ERP number taken back** (below) when the item has one, else the Ariadne
  key, which every file also carries in an *Ariadne key* column. A part with two ERP numbers refuses the export
  (nothing is guessed).
- **Released only** (`only_released`, default on): an item whose state is not a *released* state of its workflow is
  refused with 422, listing the items and their states - the handover never carries work in progress by accident.
  With `only_released: false` the items are exported and listed under `unreleased` in the manifest. A released item
  with a revision in work counts as in work (its state is). A structure that has a line of **another project** is
  refused: a key is only unique within a project.
- **Routing** is generic and optional. The model binds it with `semantics.operation_type` (the item type of an
  operation) and `operation_link` (the link type **assembly → operation**; not structural), and names the fields the
  file reads with `operation_sequence_field`, `operation_work_center_field`, `operation_setup_time_field` and
  `operation_run_time_field` (defaults `sequence`, `work_center`, `setup_time`, `run_time`; a field the type does not
  have leaves the column empty). Any item of the structure may point at operations; they are written in the order of
  the sequence field. Without the binding - or when the structure has no operations - `routing.csv` is omitted and the
  manifest says why. The shipped *Systems Engineering* template binds the type *Operation* and the link *has
  operation* (an operation may be added to a released assembly, like a line of the manufacturing structure).
  This is deliberate: `has_operation` keeps `editable_on_frozen_source: true`, like `assembled_from` - manufacturing
  lines and operations follow the manufacturing item's own lifecycle, and an engineering release does not freeze them.
  A change is still audited and shows in the ERP delta (against a baseline of the whole project, which holds
  operations). A model that wants change-order control over its routing sets the flag to false on the link type.
- **Formats.** `format: zip` (default) writes `materials.csv`, `bom.csv`, `routing.csv` and `manifest.json` as UTF-8
  without a byte order mark; `format: xlsx` one workbook with a sheet per file and a `manifest` sheet (the hash of a sheet
  is the SHA-256 of its CSV rendering). `decimal: point | comma`: with a comma the CSV uses `;` as the delimiter and
  writes `0,5`; in a workbook numbers are numeric cells. Every text cell is formula-safe (`modules/io/xlsx_safe.py`: a
  leading `= + - @` gets an apostrophe), numbers are never escaped. The export is repeatable: the same data and settings
  give the same file bytes, in the zip and in the workbook (the zip entries and the workbook's properties carry fixed
  dates); the only thing that differs between two runs is the manifest's `generated_at` (`manifest.json`, the
  workbook's `manifest` sheet and its document properties).
- **Size.** The structure is read once per item, not once per path: a subassembly used under many parents (a lattice
  of shared parts has exponentially many paths) costs one visit, and a delta against a baseline walks the baseline the
  same way - iteratively, so a very deep structure cannot exhaust the stack. A structure of 20,000 lines or more is
  refused (422), the live one as well as the baseline's.

**Column mapping** is configuration, not code. A **preset** is the starting layout - `generic` (Ariadne names) or
`sap_like` (common material master / BOM / routing headings: Material, Material Type, Material Description, Base Unit
of Measure, Header Material, Item Number, Component, Component Quantity, Item Category `L` ...). *A preset is a starting
layout, not a certified interface of any ERP*: check the headings against your ERP's import and override what differs
(e.g. add `BOM Usage` as a constant). **Overrides** are per file and column id:
`{"bom": [{"id": "quantity", "target": "Qty"}, {"id": "usage", "target": "BOM usage", "source": "const:1"}], "materials":
[{"id": "supplier", "omit": true}]}` - rename a column (`target`), change its `source`, drop it (`omit`), or add a column
(a new id with `target` and `source`). A **source** is `item.<attribute>` (`key`, `material_number`, `erp_number`,
`title`, `type`, `type_label`, `revision`, `version`, `state`, `project`, `base_unit`), `field.<key>` (an item field of
the model), `parent.<attribute>`, `line.<attribute>` (`position`, `quantity`, `unit`, `find_number`, `effective_from`,
`effective_to` and the attributes of the view's link types), `op.<attribute>` (`key`, `title`, `revision`, `state`,
`sequence`, `work_center`, `setup_time`, `run_time`), `opfield.<key>`, `delta.change` or `const:<text>`. The mapping is
validated before anything is read - an unknown source, a source of the wrong file (`line.*` in `materials`), a field no
item type has, a missing or twice used target name: 422 with every problem listed and the valid sources. Preset
columns whose field the model does not have (`mass_g`, `supplier` ...) are left out and listed under `omitted_columns`.
`GET …/connectors/erp/options` lists the presets, sources, views and baselines for the editor.

**Changes since a baseline** (`since_baseline`: a baseline's id or name, of the same structure or of the whole project):
the files then hold only what was **added, changed or removed** since, with a `Change` column (`delta.change`);
`manifest.json` counts them. A line is the same line by its link, else by its parent and component (a quantity change
creates a new link version, and still counts as *changed*); a material is *changed* when its version differs from the
baselined one, *removed* when it is no longer in the structure (a removed row needs no release). The delta is computed from the
baseline's own snapshot (the baselined versions and links), not from a guess. Limits: a baseline of a **structure**
holds no operations (they are not structure), so the routing file of such a delta is complete and the manifest says
`included in full`; take a baseline of the whole project to get a routing delta. A baseline that does not contain the
root, was taken of another structure, is of another project or whose name is ambiguous is refused (422).

**Preview.** `POST …/connectors/erp/preview` takes the same body and answers with the counts, the delta, the items that
are not released, the columns that were left out, the warnings and the first rows of every file as they will be written.
It writes nothing and audits nothing; the Connectors page shows it before *Download*.

**ERP numbers back** (`POST …/connectors/erp/numbers`, contributors): a CSV or Excel file with the columns `key` (the
Ariadne key; also `Ariadne key`) and `erp_number` (also `ERP number`, `ERP material number`) - the ERP team fills the
`materials.csv` it got and returns the pairs. Like every import it is a **dry run unless `dry_run=false`**. The whole file
is checked first and **one bad row refuses all of it** (422, nothing written, every problem listed): a key that is not
an item of this project - an unknown key and a key of another project give the same answer, so nothing leaks -, an
empty or invalid number (1 to 40 letters, digits, `.`, `_`, `-`, `/`, starting with a letter or digit - format number
cells as text in Excel, or leading zeros are lost), a key or a number twice in the file, a number another item of the
project already has, an item that already has a different number (remove the reference on the item first). Applying
stores each number as an external reference of the item (system `erp`, kind `material`; the Development tab shows it)
**without a new item version**, so released items stay released; repeating the same file changes nothing. Numbers are unique per project
**without regard to case** (`ab-1` and `AB-1` are the same number); Ariadne cannot see another project's numbers.
Checking and applying a numbers file run under a project-wide lock, so two files that arrive at the same moment
cannot give one number to two items - the second is refused as "already used". As a second safeguard an
**export refuses** (422, `duplicate_erp_numbers`, the items listed) a structure in which two items share a number,
however they came to. The next export uses the numbers as the material number.

**Permissions and audit.** The export and its preview are open to every member of the project, like the other connector
exports (§17.5) - what leaves is what a member can read, only released items by default, and a line the member cannot read
refuses the export instead of leaving a gap; assigning numbers needs the contributor role; a non-member gets 404.
An export is audited as `connector.exported` (root, view, preset, format, counts, baseline, the hash of every file), an
applied numbers file as `connector.erp_numbers` (with the SHA-256 of the file that was imported, `file_sha256`, next to the
counts and keys); previews, dry runs and refusals audit nothing.

**Not covered.** A live interface (IDoc, OData, BAPI) - the files are what an ERP's load programme reads; the
ERP's own unit codes, material types and plant data (give them with `const:` columns or fields of the model);
alternative BOMs and variant BOMs of an ERP (one view per file); the per-plant routing, work-centre masters and
cost-centre assignment; engineering change numbers towards the ERP; documents (drawings) as attachments; text
of more than 40 characters is not shortened.

Decision record: [ADR-0048](adr/0048-erp-handover-as-files-with-numbers-as-external-references.md).
