# 17 Code (Git) and connectors to engineering tools (0.8)

Version 0.8 connects Ariadne to the tools around it: Git repositories the way Polarion integrates them (linked
revisions, repository browser), and connectors to **Enterprise Architect**, **medini analyze** and **SysML v2**
servers. Every connector imports with a preview and a mapping onto the project's information model, keeps the
identity of each source element, and can be repeated; the exports go back in the formats the tools read.
Version 0.14 adds **MATLAB/Simulink** ([17.5](#175-matlabsimulink)): models synchronised per branch from Git, version-aware.

| | Where | Direction | Formats |
|---|---|---|---|
| [Git](#171-git-repositories-and-linked-revisions) | Code page, item → Development | read (and create branches) | HTTPS clone URL: GitHub, GitLab, Bitbucket, Azure Repos, any Git server |
| [Enterprise Architect](#172-enterprise-architect) | Connectors | import, export, write-back | `.qea`/`.qeax` (EA 16+), XMI 2.1 |
| [medini analyze](#173-medini-analyze) | Connectors | import, export | HARA and FMEA as `.xlsx`/`.csv`, safety requirements as ReqIF |
| [SysML v2](#174-sysml-v2-api) | Connectors | import | OMG Systems Modeling API (SysON, Cameo, …) |
| [MATLAB/Simulink](#175-matlabsimulink) | Connectors, item → Development | import (sync per branch) | `.slx` models and System Composer architectures (R2026a, R2026b), Requirements Toolbox `.slmx`/`.slreqx`, from Git or uploaded |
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
`http://host.docker.internal:8080`; no user name or password in the URL), optionally a bearer token; choose the
project. The token is stored encrypted and is sent only to the address it was entered for: changing the address
needs a new token. *Link to an element* (optional) sets where the Development tab of an imported item points — a
template with `{base}`, `{project}`, `{commit}` and `{element}`, e.g. `{base}/projects/{project}/edit` for SysON; left
empty it is the element's own address in the API (`{base}/api/rest/projects/{project}/commits/{commit}/elements/{element}`),
which every server of the standard has. Changing the template updates the address of items that were imported before at the next import (they stay unchanged otherwise).

**Import** reads the latest commit: requirement and concern definitions/usages (name, short name/requirement id, text
and documentation), parts, actions, interfaces, ports, use cases and verification cases; relations: *satisfy*
(`SatisfyRequirementUsage` — satisfying feature or owning part → requirement), part decomposition and sub-requirements.
Default mapping: requirements → system requirements, parts → system elements, actions → functions,
interfaces/ports → interfaces, use cases → stakeholder requirements, verification cases → test cases; satisfy →
satisfies, part of → contains, sub-requirement → derives from. Elements are identified by their element id; the
fetched model is cached for an hour (large models take minutes on some servers), *Read again* bypasses the cache.

**Paging.** Collections (projects, commits, elements) are asked for with `page[size]` and read page by page as the
Systems Modeling API specifies: the answer names the next page in a `Link` header (`rel="next"`), which is followed
until there is none. A server that ignores `page[size]` and answers everything at once (SysON does) works the same.
The next address must stay on the configured server (it is requested with the token; an address that cannot be read
counts as another server); the read stops with an error when the paging cannot finish (an address asked twice, a next
page without a new record, more than 5,000 pages). **The whole read has a budget**: 256 MB after decompression, 500,000
records and 30 minutes in all, however the server paces its answer, so a faulty or hostile server cannot hold a worker
or its memory. A model is cached only when every page was read, and separately per Ariadne project and token, so what
one project was allowed to read is not handed to another from the cache.

**Items that already exist.** A requirement that is in the project already — typically from an earlier ReqIF import —
is linked to its element instead of being created a second time. The preview lists every such match (the requirement
id, the element, the item, and what it was found by) before anything is written. The rules:

- The source id is the SysML short name (`declaredShortName`, the requirement id). It is looked for in the project's own
  ID field (a field of the requirement type labelled *ID* — the connector fills it too), and in the ReqIF identifier
  that the ReqIF import stored with the item. Two more places are switched on only by choice (*Also by ReqIF ID
  attribute and by item key*): the ReqIF *ID* attribute (kept as the title of the ReqIF reference) and the item key,
  because both can coincide with a customer's own numbering.
- A match must be unambiguous. It is **not** made when the id belongs to two elements of the model (a short name is
  unique only inside its namespace), when it leads to two items, when the item has another type than the element is
  mapped to, when the item is already linked to another element, or when two ids lead to the same item. Each such
  case is a warning in the preview, and the element is imported as before (a new item).
- **An id alone does not link.** The item's text must be the same as the element's (whitespace and markup ignored); an
  element without a text cannot be confirmed either. Otherwise the id is only a warning in the preview ("fits SYS-12,
  but its text is not the same") and the element becomes a new item — a duplicate, which can be merged by a person,
  rather than a silent merge of two different requirements, which cannot be seen afterwards. *Also link when the text is
  not the same as in the model* (`"differing": true`) links them anyway; the preview then marks every such match.
- Linking changes nothing in the item. If its text differs (only possible with that option), the preview says so and the
  item keeps its text. From the link on the usual rules apply: a later change in the model updates the item when nobody
  edited it in the meantime, and is reported as a conflict when somebody did.
- `mapping.match` turns it off (`"off"`) or chooses the places and the option
  (`{"by": ["id_field", "reqif", "reqif_ident", "key"], "differing": true}`).
  Matching goes one way: a ReqIF import after the SysML import does not look for SysML items.

The decisions behind matching, paging and the read budget, and the limits that were accepted for now (a manager can
probe addresses reachable from the server, `refresh` is not rate-limited, source ids are cut at 255 characters), are in
[ADR-0043](adr/0043-connectors-recognise-existing-items-and-read-paged-servers.md).

**Tests.** The connector is tested over real HTTP against a stub server (`e2e/sysml_stub.py`, service `sysml-stub` of
`compose.test.yaml`) that serves a recording of a SysON server (a vehicle project that holds the specification's example model, 7,055 elements; the
358 the connector reads are kept as they were recorded), models made up in the recording's property names, paging, a
bearer check and failures (401, 403, 404, 500, text instead of JSON, a slow or trickling answer, an oversized or compressed one, hostile next-page links). That proves the parser, the
mapping, paging, matching, idempotency and the browser flow against the JSON the stub serves. It does **not** show how
a real Cameo or any other server behaves: its API version, authentication, property names and paging were not tested.
The SysON that was recorded ignores `page[size]`, so the paging of the specification has not been observed on a real
server. Not supported: writing back to the server, authentication other than a bearer token, classic SysML 1.x/XMI,
deletions in the model (an element that disappears is not reported), traces other than satisfy, part decomposition and
sub-requirements (e.g. *verify*, *allocate*), and elements of the model that no kind above covers.

## 17.5 MATLAB/Simulink

The scope of Polarion's Simulink connector (R26.12): models of **MATLAB/Simulink R2026a and R2026b**, a **REST API and
version-aware links into branched models**, **per-project configuration** in which **protected statuses are skipped**.
Ariadne reads the files themselves — no MATLAB on the server, no plug-in in MATLAB. Decision:
[ADR-0044](adr/0044-simulink-connector-model-lines-and-version-aware-surrogates.md).

**What is read.** A `.slx` file is a ZIP package. R2026b writes the block diagram as JSON
(`simulink/blockDiagram.json`), R2026a as XML (`simulink/blockdiagram.xml`); both give the same elements, so saving a
model in the other release is no change. Read are the systems and blocks (with their parameters, without layout such as
position and z-order), the Stateflow charts with their states and transitions (note boxes are left out; the blocks MATLAB
generates inside a chart are no elements), System Composer architectures (components and ports), and test harnesses
kept in their own file. Models of other releases are read with a warning; text models (`.mdl`) and the single-part
Stateflow layout of old releases are not. Links come from the **Requirements Toolbox**: the link set next to the model
(`<model>~mdl.slmx`, links stored in the model are not read) and the requirement sets it links to (`.slreqx`, found next
to the model or anywhere in the commit by file name).

| In Simulink | Default in Ariadne |
|---|---|
| Model, architecture, test harness | System element, level *system* |
| Subsystem, component, model reference (top level / deeper) | System element, level *subsystem* / *module* |
| Chart, Truth Table, MATLAB Function, Requirements Table | System element, level *module* |
| Test Sequence | Test case |
| Block, port, state, transition | System element, level *component* |
| Requirement written in Simulink (`.slreqx`) | System requirement (headings and informational ones are skipped) |
| part of (hierarchy) | contains (the parent contains the element) |
| Implement / Verify | satisfies / verifies |
| Derive, Refine, Relate, Confirm | relates to |

**Scope** (manager): *structure* — the model, subsystems, components, charts and model references, plus every element
that has a requirement link (default); *linked* — the model and the linked elements only; *all* — every block, port,
state and transition. A link names an **Ariadne item** when the requirement's custom ID is the item's key (requirements
taken over from Ariadne's ReqIF export keep it there), when its summary starts with the key, or when the link is a URL
to the item; the key must exist in the project — `CC-002` written in Simulink stays a Simulink requirement. Other
requirements of a linked requirement set become requirements in Ariadne, identified per branch by set and SID. Links to
requirements that are neither are reported, not guessed.

**Model lines** (manager, Connectors → MATLAB/Simulink → *Model lines and settings*): a model line is one model file on
one branch of a repository connected on the Code page — `models/cruise_control.slx` on `main`, the same file on
`release/2.0`. A sync (contributor, *Synchronise…*, dry run first) reads the model, its link set and its requirement sets
**at the commit the branch points to**; *Fetch the repository first* fetches before the preview, the import then applies
the commit the preview showed. Each element becomes a surrogate item; its identity is line + SID
(`cruise_control:7`, inside charts `cruise_control:5:3`), so renaming or moving a block keeps the item.

- **Version-aware.** Every surrogate version carries the change note `Simulink import (<path> @ <branch> <commit>)`.
  Its external reference (item → Development) records the commit it was read at and the commit its content last
  changed in, and its link opens the model file at that commit (on the provider's web page or the Code page) — never at
  a moving branch head. Each branch is a line of its own with its own surrogates and links; a feature branch does not
  touch the surrogates of `main`.
- **Document branches.** A line can be paired with a document branch of Ariadne (Branches): keys in the model then
  resolve to the branch copies of the requirements, so a variant model traces to the variant's requirements.
- **Protected states** (manager): surrogates in one of the chosen workflow states (for example *Frozen* or *Released*)
  are not updated, get no new links and lose none, and are never deleted; the preview counts them as *protected*.
- **Links follow the model.** A link that came from the model and is no longer in it is removed; links made in Ariadne
  stay. Items of elements that left the model are marked *not in the model*; with *cleanup* (per project, or per run)
  they are deleted — except protected, frozen and released ones.
- **Open in Simulink.** The Development tab of a surrogate shows the element, branch, commit and release, and a link with
  MATLAB's own navigation URL (`http://127.0.0.1:31415/matlab/feval/rmiobjnavigate?…`, the embedded web server of a
  MATLAB running on the same computer, as `slreq.getExternalURL` builds it): it opens and highlights the element when the
  model is on the MATLAB path.

**Upload.** Models outside Git are uploaded instead: one `.slx` with its link set and requirement sets; identity is
the model name, so an upload of the next version updates the same items.

**REST API** (for CI jobs and MATLAB scripts alike, with a personal access token):

| Call | Role | What it does |
|---|---|---|
| `GET /projects/{p}/connectors/simulink/settings` | viewer | Lines with their last sync, scope, protected states, cleanup, mapping, the kinds and states to choose from |
| `PUT /projects/{p}/connectors/simulink/settings` | manager | The whole configuration, validated as a whole |
| `POST /projects/{p}/connectors/simulink/lines/{line}/sync` | contributor | `{"dry_run": true, "fetch": false, "cleanup": null, "mapping": {}}` — the result names branch, commit and release |
| `POST /projects/{p}/connectors/simulink/import` | contributor | Multipart `files` (one `.slx`, optional `.slmx`/`.slreqx`), `dry_run`, `cleanup`, `mapping` |
| `GET /projects/{p}/connectors/simulink/elements?sid=cruise_control:7&branch=main` | viewer | The surrogate items of an element per branch: key, state, commit read, commit changed, *Open in Simulink* URL |

A pipeline after a merge into `main`: `POST …/lines/{line}/sync` with `{"dry_run": false, "fetch": true}`. A MATLAB
script that shows the Ariadne item of the selected block: `webread` on `…/elements?sid=` with the model name and
`Simulink.ID.getSID(gcb)`.

Not included: writing links or requirements back into the model (Ariadne requirements reach Simulink through the ReqIF
export, which the Requirements Toolbox imports), Simulink Test result files (`.mldatx` — CI results come through the
JUnit/xUnit import), links stored inside the model file, links from the internals of a Requirements Table, and
copying links made in Ariadne to the surrogates of a new branch line.

## 17.6 Common rules

- Imports need the contributor role, configuration (repositories, SysML server) the manager role; exports are
  available to every member.
- Every import first runs as a **preview** (the real import inside a transaction that is rolled back), then
  applies; each created or changed item gets a normal version with the change note "<tool> import (<source>)";
  the audit trail records the run.
- Source identities are external references of the items (Development tab), so the item shows where it came from.
- Messages and warnings follow the user's language.
- Sample files: `samples/` in the repository.
