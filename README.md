# Ariadne

**The engineering thread for small and medium-sized engineering companies — a configurable ALM/PLM backbone for
requirements, architecture, verification, documents, variants and change.**

Ariadne connects requirements, architecture, verification, documents, variants and changes in one versioned,
traceable and auditable system. It adopts the proven concepts of enterprise suites (live documents, suspect links,
revisions and maturity states, closed-loop change management, baselines, feature-based variants) and delivers
them in two containers, without enterprise licence and operating costs. *(Repository and technical code name:
ALMlight.)*

![Workspace home](docs/images/home.png)

![Two engineers editing the same requirement live](docs/images/coediting.png)

![Live document](docs/images/document.png)

![Compare a baseline with the live document](docs/images/compare.png)

![Query builder, bulk edit and preview pane](docs/images/query.png)

![Kanban board: drag a card to run the workflow transition](docs/images/board.png)

![Timeline with critical path, conflict and schedule baseline](docs/images/timeline.png)

![Risk matrix and FMEA register](docs/images/risks.png)

![Multi-level bill of materials with effectivity](docs/images/bom.png)

![Planning board: backlog and iterations with capacity](docs/images/planning.png)

![Resource load per person and week, with levelling](docs/images/resources.png)

![German user interface](docs/images/german.png)

![Code: a commit linked to its requirement, with the diff](docs/images/code.png)

![Enterprise Architect import: mapping wizard with preview](docs/images/connectors.png)

## Highlights

- **Live co-editing**: several people edit the same text at the same time with live cursors and names; presence
  shows who is in a document and who edits which block; pages refresh themselves when others save. Sessions are
  saved as ordinary versions with co-authors (explicitly, when the last editor leaves, or after idle time).
- **Rich text**: formatting, headings, lists, quotes, code, links, tables (merge/split cells), images by upload, paste
  or drag & drop, and `#` item references — identical in the editor, Word, PDF, ReqIF (`.reqifz`) and Excel.
- **Configurable information model**: item types, fields (also computed: formulas and classification bands), link
  types and workflows are defined in process templates (YAML), so each customer gets their own model without code
  changes; new template capabilities are taken over into existing projects additively.
- **Full history**: immutable versions (`A.1, A.2 … B.1`), diff and restore. Released revisions are frozen and
  changed through *Revise*.
- **Traceability**: typed links with rules, suspect links when a linked item changes, impact analysis, a trace
  matrix and coverage from stakeholder needs to test results. Links may lead into other projects; whoever cannot
  read the other project sees that a link exists, never what is at its end.
- **Function orientation**: for a configurable product line with mandatory evidence — which evidence is already
  valid for a new configuration and what that saves in physical tests, along each functional chain where it breaks,
  and a shelf of function building blocks against platforms and offer levels. Read-only views over the item and
  link model, bound through the information model, so a project offers them only where its model asks for them
  ([guide](docs/21-function-orientation.md), [solution library](docs/22-solution-library.md)).
- **Architecture diagrams**: views of the project's own model — put elements, functions and interfaces on a
  canvas, draw relationships that *are* real links (with the model's rules), arrange them in layers, and export
  the picture as SVG. An element lives in the model and may appear on many diagrams; taking it off one changes
  nothing. Diagrams are items, so they have versions, approvals and baselines
  ([guide](docs/20-architecture-diagrams.md)).
- **Derivation rules**: engineering knowledge written down in the model — which functions a class of component
  realises, which requirements follow, which test skeleton a requirement kind needs — becomes exact proposals over a
  structure or a query. Nothing is written until a person has seen the preview and applies it; every derived item
  keeps its rule, sources and confirming person, and a re-run never overwrites what a person changed. A language
  model may fill the text slots of a structure the template fixes, locally only where a project demands it
  ([guide](docs/24-derivation-rules.md), [ADR-0045](docs/adr/0045-derivation-rules-as-template-data.md),
  [ADR-0048](docs/adr/0048-language-model-proposals-fill-slots-of-a-fixed-structure.md)).
- **Live documents**: specifications assembled from individually versioned items, with a release guard.
- **Workflows and approvals**: configurable lifecycles, approvals by role with the four-eyes rule and electronic
  signatures, and an approval inbox.
- **Change management**: problem report → change request (CCB) → change order. Change-controlled revisions, and
  releasing the change order releases its affected items.
- **Baselines**: of a whole project or one document or structure, using latest or released revisions, with compare.
- **Branching & merging**: branch a document for a variant or release and merge it back with a field-level 3-way
  merge in either direction.
- **Live documents with time travel**: open any document exactly as it was at any change point or baseline, open any
  item version, and compare revisions, baselines, branches or other documents side by side with word-level
  differences. Also: Word round trip (reviewers edit and comment in Word, changes and comments come back), threaded
  comments, variant-specific views, automatic numbering, reuse, recycle bin and release collections.
- **Variants**: feature model with constraints, product variants, and applicability expressions on items and links,
  plus a configurator.
- **Verification**: test cases with steps, step-by-step execution with actual results, defects from failed steps,
  test runs pinned to versions, JUnit XML import from CI and export of a run (the file imports again unchanged), CI
  results also from TestNG, NUnit, xUnit.net, TRX, Robot Framework and Cucumber, offline execution through an Excel
  round trip into the same run (stale files cannot overwrite online results), test cases with steps as Excel/CSV/JSON,
  a PDF test report, re-test detection, and maturity per system element (specified / realised / verified / validated).
- **Regression across runs and releases**: build a run from what failed (or was blocked) in earlier runs or in
  everything planned into a release, put the same test cases into several runs in one action, read the whole result
  history of a test case, and see on a release whether the tests planned into it pass. Counted by the one rule behind
  a requirement's verification status; whatever the reader may not see counts as not run
  ([ADR-0042](docs/adr/0042-regression-across-runs-and-releases.md), [guide](docs/12-engineering-backbone.md)).
- **Safety & security templates**: five process templates oriented to ISO 26262 (with SOTIF), ISO/SAE 21434 (TARA with
  assurance levels and vulnerability management), IEC 62443 and IEC 61508, plus a combined automotive one — chains
  from hazard or threat to goal, requirement, control and evidence, gap queries, and **rating matrices** (a risk value
  or integrity level looked up from two ratings, shown as a heat map before and after treatment). The tables are
  examples to calibrate and no standard text is reproduced; this is orientation, not compliance
  ([guide](docs/23-safety-security-library.md)).
- **Risk management (FMEA)**: severity, occurrence, detection, computed RPN and risk level, risk matrix before and
  after mitigation, mitigation traceability and residual-risk acceptance with e-signature.
- **Queries like Polarion**: query builder with chips for any field, link, date, user or plan (*is / is not*,
  Any/None, periods), OR/AND groups across fields with NOT, a query language to copy, paste and edit, configurable
  columns incl. custom fields, sorting, a preview pane, and saved views with their columns. A condition may look at
  the far end of a link (requirements verified by an analysis, not by a test), and report widgets filter with the
  same language and sum or average a number field
  ([ADR-0046](docs/adr/0046-conditions-on-the-far-end-of-a-link.md)).
- **Bulk edit**: select rows or the whole result and edit fields or owner, change the status, plan, link, watch or
  delete — with a per-item preview of what will change and what is skipped and why.
- **Kanban boards**: any items, columns and swimlanes by status, owner, plan, type or field, WIP limits; dragging a
  card runs the real workflow transition (with comment or e-signature when required).
- **Plans**: releases with iterations and milestones, estimates against capacity, burn-up and burn-down, and a
  planning board to drag work from the backlog into iterations.
- **Timeline (Gantt)**: tasks, milestones and plans with finish-to-start, start-to-start, finish-to-finish and
  start-to-finish dependencies with lag, critical path, scheduling conflicts and schedule-baseline comparison; drag
  bars to reschedule, or auto-schedule along the dependencies with a preview.
- **Time and resources**: record hours on items, a weekly timesheet with spent and remaining effort, resource load
  per person and week against capacity, and resource levelling with a preview.
- **Code (Git) like Polarion**: connect GitHub, GitLab, Bitbucket, Azure Repos or any Git server; commits that
  mention an item key become linked revisions of the item (or are linked by hand); a repository browser with
  commits, diffs, files and branches; GitHub pull requests; a branch per item in one click.
- **Connectors**: Enterprise Architect (import `.qea`/XMI with mapping and GUID identity, export EA XMI, write back
  into the `.qea`), medini analyze (HARA with ISO 26262 ASIL and FMEA both ways, safety requirements via ReqIF) and
  SysML v2 servers (SysON, Cameo), and MATLAB/Simulink R2026a/R2026b (models, System Composer architectures and
  Stateflow synchronised per branch from Git at a commit, with the Requirements Toolbox links, protected workflow
  states and a REST API) — every import previewed, repeatable, conflicts reported instead of overwritten; a
  SysML import links to a requirement the project already has instead of duplicating it, and reads paged servers
  within a size and time budget.
  A file-based **ERP handover** gives released part masters, the bill of materials and routings to the ERP in the
  layout it expects, and takes the ERP's material numbers back as external references
  ([guide](docs/17-code-and-connectors.md#177-erp-handover),
  [ADR-0049](docs/adr/0049-erp-handover-as-files-with-numbers-as-external-references.md)).
- **AI assistant**: a chat inside the project that answers from its data — which requirements have no test case,
  what a change would affect, a summary of the open change requests — and *proposes* changes (new items, edits,
  links, comments) that you apply or discard after seeing the exact preview. It reads with your permissions, and
  what it applies becomes a normal, versioned, audited change. Pick the model per conversation: Azure OpenAI, or a
  local one (Ollama) so that nothing leaves the machine; a project can forbid cloud models altogether
  ([guide](docs/19-ai-assistant.md)).
- **English and German**: the whole interface, the labels of the information model (translated per customer),
  server messages, notifications, e-mail digests and document exports follow the user's language.
- **Workflow viewer**: every item shows its state diagram with the path taken and the transitions possible now.
- **Bill of materials**: multi-level BOM with quantities, units, find numbers, date effectivity, rolled-up totals,
  Excel/CSV export and where-used across projects. A structure comes in from a spreadsheet with its levels and line
  attributes (preview first, all or nothing), or line by line next to the photos taken at the bench. Mass, cost or
  any number field rolls up over the structure with gaps flagged, never counted as zero. **Several structures over
  the same items** (engineering, manufacturing, service) are views of one model; one is derived from another by
  reference, and a compare shows per item where they differ
  ([guide](docs/12-engineering-backbone.md#127-bill-of-materials-effectivity-and-where-used),
  [ADR-0047](docs/adr/0047-several-structures-over-the-same-items.md)).
- **Labels and bench capture**: print item labels with a QR code that opens the item, from a selection, a query or a
  structure; capture a line and several photos in one step, with a gallery and thumbnails
  ([guide](docs/12-engineering-backbone.md#1213-item-labels-with-qr-codes)).
- **Information classification**: a project default and an optional marking per item; the highest one is shown in a
  banner and stamped on every export, and giving out a marked export is audited. It is labelling, not access
  control ([ADR-0050](docs/adr/0050-marking-is-labelling-not-access-control.md)).
- **File management**: check-out/check-in with file revisions, revision history and preview; items with
  checked-out files cannot be released.
- **Notifications**: watch items and documents, @mentions, owner and approval notifications, live toasts and e-mail
  digests; bulk changes collapse into one summary.
- **Saved views**: personal and shared filters, traceability-gap filters (unverified, unallocated, unmitigated,
  unplanned) and export of exactly the current view.
- **Reports & KPIs**: end users build their own reports from KPI, chart, table, trend, coverage, matrix and
  maturity widgets, plus engineering KPIs: reuse rate per module, change lead time, re-test effort per variant and
  module variants vs. offered variants. Reports export to Excel and print to PDF; KPIs are also available as JSON.
- **Documents out & in**: Word and PDF export of documents, either live or exactly as frozen in a baseline, Word
  also in the customer's own corporate template. ReqIF import with a mapping wizard; re-importing an updated file
  updates the existing items instead of duplicating them.
- **Integration**: REST API (OpenAPI), API tokens, GitHub and Azure DevOps webhooks, signed outbound webhooks,
  CSV/Excel import/export, ReqIF export/import, and full project archives.
- **Compliance & identity**: hash-chained audit trail with verification, role-based access, single sign-on via
  OpenID Connect (Microsoft Entra ID, Keycloak), and secure defaults.

## Quick start

Requirements: Docker with Compose.

```bash
cp .env.example .env            # set POSTGRES_PASSWORD, ALMLIGHT_ADMIN_PASSWORD; ALMLIGHT_DEMO_DATA=true for the demo
docker compose up -d --build
```

Open <http://localhost:48080>. Sign in as `admin` with the password from `.env`; if it was left empty, the
generated password is in `docker compose logs app`. With demo data enabled, the users `alex` (contributor),
`rita` (reviewer) and `max` (manager) share the password `demo1234` and work in the project **DEMO**, a generic
smart-sensor product platform. Two fictional demo projects come with it: **NIM** (Nimbus Climate Controller, users
`ines`, `paul`, `vera`, `theo`, `mona`) shows function orientation ([guide](docs/21-function-orientation.md)), and
**HLG** (Halcyon Liftgate Module, users `greta` safety manager, `malik` security manager, `noor` reviewer, `emil`
engineer) shows the combined automotive safety and security template with a HARA, a TARA, the rating-matrix heat map
and a deliberately open gap ([guide](docs/23-safety-security-library.md)). The demo users sign in with `demo1234`
only while `ALMLIGHT_DEMO_SIGN_IN` is on; switched off, the known password is replaced at the next start.

API documentation: <http://localhost:48080/api/v1/docs>

## Deployment architecture

Ariadne ships as **one image**: the Dockerfile builds the React bundle with Node and copies it into the Python
image, so a single container serves the REST API, the OpenAPI documentation, the WebSocket endpoints and the
single-page frontend. It runs as a non-root user (uid 10001) and listens on port 8000. Only two things live
outside it: **PostgreSQL** and a **directory for attachments**. Everything below follows from that.

### On your own infrastructure

`docker compose up -d` starts the app container plus PostgreSQL 16 and keeps `/data` in a named volume. For
production put a reverse proxy with TLS in front (Traefik, nginx, Caddy, IIS/ARR); it has to forward the WebSocket
upgrade and the original host — see [operations](docs/08-operations.md) §8.8.

### On Azure (Container Apps)

The managed alternative, used for the first shared installation. Step-by-step commands:
[Azure Container Apps](docs/18-azure-container-apps.md).

```
                         Entra ID (OpenID Connect, assignment required)
                              ▲ code flow with PKCE, ID token via JWKS
                              │
Browser ──https (443)──▶ Container Apps ingress ──http (8000)──▶ ariadne container  ◀── image: Container Registry
  REST · WebSockets        TLS terminated here,                  1 replica (min=max=1)        (built from this repo)
                           X-Forwarded-* added                   0.5 vCPU / 1 GiB
                                                                     │        │
                                        SQLAlchemy (psycopg 3)       │        │  SMB mount
                                        sslmode=require              ▼        ▼
                                              ┌──────────────────────────┐  ┌──────────────────────┐
                                              │ PostgreSQL Flexible      │  │ Azure Files share    │
                                              │ Server (B1ms, "almlight")│  │ mounted /data/files  │
                                              └──────────────────────────┘  └──────────────────────┘
                 outbound: Git over HTTPS · GitHub API · SysML v2 server · SMTP · signed webhooks
                 logs: Log Analytics workspace of the Container Apps environment
```

**Resources and why each one is there**

| Resource | SKU in the first installation | Role |
|---|---|---|
| Container Apps environment + app | Consumption, 0.5 vCPU / 1 GiB, 1 replica | Runs the image, terminates TLS, gives the `https://<app>.<env>.<region>.azurecontainerapps.io` name |
| PostgreSQL Flexible Server | Burstable B1ms, 32 GB | All data: items, versions, links, audit trail, commit index, co-editing drafts |
| Storage account + file share | Standard_LRS, 20 GB | Attachments and file revisions, mounted at `/data/files` |
| Container Registry | Basic | The image; `az acr build` builds it in Azure from the public repository (no local Docker, no ARM/x86 problem) |
| Entra ID app registration | — | Single sign-on; *Assignment required* decides who may sign in |
| Log Analytics workspace | created with the environment | Container logs (`az containerapp logs show`) |

**The request path.** The ingress terminates TLS with its own certificate and forwards to port 8000. Uvicorn runs
with `--proxy-headers`, so the application reads scheme and host from `X-Forwarded-*`: session cookies are marked
`Secure` (`ALMLIGHT_COOKIE_SECURE=true`), the single-sign-on redirect uses `ALMLIGHT_PUBLIC_URL`, and the
Content-Security-Policy names the public host for the two WebSocket endpoints (`/api/v1/live` for change events and
presence, `/api/v1/collab/items/{id}` for co-editing). Container Apps passes WebSockets through; the browser pings
every 25 s to keep idle connections open. Cross-site WebSocket connections are refused by comparing the `Origin`
header with the forwarded host.

**Why exactly one replica.** Live co-editing rooms, presence and the two background workers (outbound webhooks and
e-mail digests, Git fetch every `ALMLIGHT_GIT_SYNC_MINUTES`) all run inside the application process. A second
replica would hold a second set of editing rooms, and scaling to zero would stop the workers. The app is
otherwise stateless — sessions are signed JWTs in a cookie, not a server-side store, so a restart does not sign
anyone out as long as `ALMLIGHT_SECRET_KEY` stays the same.

**What lives where**

| Place | Content | After a restart |
|---|---|---|
| PostgreSQL | Items, versions, links, baselines, audit trail, indexed commits, unsaved co-editing drafts | Kept; `alembic upgrade head` runs at every start, and interrupted editing sessions are saved as versions |
| `/data/files` (Azure Files) | Attachments and file revisions, content-addressed as `files/ab/cd/<sha256>` | Kept — this is the one directory that must be mounted |
| `/data/vcs` | Bare Git mirrors of connected repositories | Fetched again (the commit index in the database stays) |
| `/data/repos-local` | The demo firmware repository | Written again at start with identical commit hashes |
| `/data/connector-cache`, `/data/tmp` | SysML model cache (1 h), uploaded EA models while parsing | Rebuilt on demand |
| `/data/secret_key` | Generated session key when `ALMLIGHT_SECRET_KEY` is unset | **Set the variable instead** — the key also encrypts stored Git and SysML tokens |
| Process memory | Editing rooms, presence, failed-sign-in counters | Lost by design |

**Identity and secrets.** Colleagues sign in with their company account through Entra ID (OIDC code flow with
PKCE, ID token verified against the issuer's JWKS); local accounts keep working, with sign-in attempts limited per
user name and client address. The database URL, session key, administrator password and the OIDC client secret are
Container Apps secrets referenced as `secretref:`; nothing sensitive is in the image or this repository. Tokens for
Git and SysML servers are entered in the application and stored encrypted with the session key.

**Limits to plan around.** The ingress ends a request after about four minutes, so very large imports can fail
there; attachments sit on an SMB share, not on Blob storage; the database firewall starts open to Azure services
and should be narrowed before sensitive project data arrives; and electronic signatures still need a local account
(they verify the user's own password). Rough cost of the setup above: 35–50 € per month — check the Azure price
calculator.

## Documentation

| | |
|---|---|
| [Product concept](docs/01-product-concept.md) | Vision, delivery model, users, capability map |
| [Research & best practices](docs/02-research-best-practices.md) | How leading suites and standards solve it; where SE is heading |
| [Reference input analysis](docs/03-reference-input-analysis.md) | Generic conclusions from the first customer workshop |
| [Domain model](docs/04-domain-model.md) | Items, versions, links, lifecycle, change, baselines, variants, verification |
| [Architecture](docs/05-architecture.md) | Building blocks, runtime, security, quality |
| [MVP scope & roadmap](docs/06-mvp-scope-roadmap.md) | What is built, what is prepared, what comes next |
| [Configuration guide](docs/07-configuration-guide.md) | Tailoring process templates per customer |
| [Operations](docs/08-operations.md) | Install, configure, back up, upgrade, develop |
| [API & integrations](docs/09-api-and-integrations.md) | REST API, CI, GitHub, Azure DevOps, webhooks, formats |
| [Live documents](docs/10-live-documents.md) | Feature parity with enterprise live documents, time travel |
| [Rich text & co-editing](docs/11-rich-text-and-co-editing.md) | Editor, images, live sessions, saving, formats, operation |
| [Engineering backbone](docs/12-engineering-backbone.md) | Notifications, views, computed fields, tests, risks, plans, BOM, files, Word templates, SSO |
| [Work management](docs/15-work-management.md) | Query builder and language, bulk edit, boards, plans, timeline, workflow viewer |
| [Feature catalogue](docs/13-feature-catalogue.md) | Ariadne compared with Polarion/Teamcenter capability areas |
| [Beta test report](docs/14-beta-test-report.md) | Method, findings and fixes, permission matrix, load test |
| [Languages](docs/16-languages.md) | German and English interface, translated models, server texts |
| [Code and connectors](docs/17-code-and-connectors.md) | Git repositories, linked revisions, Enterprise Architect, medini analyze, SysML v2, MATLAB/Simulink |
| [Azure Container Apps](docs/18-azure-container-apps.md) | Running Ariadne in an Azure resource group with company sign-in |
| [AI assistant](docs/19-ai-assistant.md) | What the assistant can do, how changes are confirmed, permissions, configuration |
| [Architecture diagrams](docs/20-architecture-diagrams.md) | Modelling in Ariadne compared with EA, Cameo and ArchiMate; diagrams as views over the model |
| [Function orientation](docs/21-function-orientation.md) | Evidence reuse per configuration, functional chains and the shelf of function building blocks |
| [Solution library](docs/22-solution-library.md) | The reusable building blocks for a customer demo: templates, views, demo datasets, the derivation playbook |
| [Safety & security library](docs/23-safety-security-library.md) | Five process templates oriented to ISO 26262, ISO/SAE 21434, IEC 62443 and IEC 61508: chains, rating tables to calibrate, gap queries, limits |
| [Derivation rules](docs/24-derivation-rules.md) | Engineering knowledge as rules in the model: exact proposals over a structure or a query, applied by a person, with provenance |
| [Architecture decisions](docs/adr/README.md) | ADR-0001 … ADR-0050 |

## Technology

Python 3.12 · FastAPI · SQLAlchemy 2 · Alembic · PostgreSQL 16 · pycrdt (Yjs) · React 19 · TypeScript · Mantine ·
TipTap · Yjs · TanStack Query · Vite · Docker. All dependencies are permissively licensed.

```
backend/   API, domain modules, migrations, tests (pytest against PostgreSQL)
frontend/  single-page application
e2e/       browser tests (Playwright)
docs/      concept, architecture, guides, ADRs
```

## Tests

```bash
docker compose -f compose.test.yaml run --rm backend-tests                      # 1708 API/unit tests
docker compose -f compose.test.yaml up -d --build app && \
docker compose -f compose.test.yaml run --rm e2e                                 # 180 browser E2E tests
docker compose -f compose.test.yaml down
```

## Status

Version 0.15.0: **structures, derivation and labelling** — a product structure comes in from a spreadsheet with its
levels and line attributes (quantity, unit, find number; preview first, all or nothing, the BOM export reads back
unchanged), is added to line by line with the quantity in the same step and several photos at once with a gallery,
and rolls mass, cost or any number field up the assemblies, with missing values flagged and never counted as zero;
**several structures over the same items** (engineering, manufacturing, service) are views of one model, one is
derived from another by reference or through a link, and a compare lists per item where two of them differ
([guide](docs/12-engineering-backbone.md#127-bill-of-materials-effectivity-and-where-used),
[ADR-0047](docs/adr/0047-several-structures-over-the-same-items.md)). **Derivation rules** turn engineering knowledge
written in the process template into exact proposals over a structure or a query — applied only by a person, with
provenance and safe re-runs — and a language model may fill the text slots of a structure the template fixes, local
models only where a project demands it, with limits on concurrent model runs
([guide](docs/24-derivation-rules.md), [ADR-0045](docs/adr/0045-derivation-rules-as-template-data.md),
[ADR-0048](docs/adr/0048-language-model-proposals-fill-slots-of-a-fixed-structure.md)). Queries can test the far end
of a link, and report widgets filter with the query language and sum a number field
([ADR-0046](docs/adr/0046-conditions-on-the-far-end-of-a-link.md)). Item **labels with a QR code** print from a
selection, a query or a structure ([guide](docs/12-engineering-backbone.md#1213-item-labels-with-qr-codes)); an
**ERP handover** exports released part masters, the BOM and routings as files and takes the ERP's numbers back as
external references ([guide](docs/17-code-and-connectors.md#177-erp-handover),
[ADR-0049](docs/adr/0049-erp-handover-as-files-with-numbers-as-external-references.md)); and an **information
classification** (marking) is shown as a banner and stamped on every export, which is audited when given out — a label,
not access control ([ADR-0050](docs/adr/0050-marking-is-labelling-not-access-control.md)). Uploads, stored-file hashes,
image decoding, archive import, the ERP baseline walk and language-model calls were hardened along the way (a batch limit,
a cap on concurrent image decoding, checked file hashes, a concurrency limit per person, local-only checks per model). New
settings: `ALMLIGHT_OLLAMA_LOCAL`, `ALMLIGHT_MODEL_CALLS_MAX` / `_PER_USER` and `ALMLIGHT_MAX_BATCH_UPLOAD_MB`
([operations](docs/08-operations.md)); `compose.yaml` and `.env.example` now also pass `ALMLIGHT_MAX_IMAGE_MB`,
`ALMLIGHT_SESSION_HOURS`, `ALMLIGHT_OIDC_SCOPES` and `ALMLIGHT_OIDC_USERNAME_CLAIM`. One database migration
(`f8a9b0c1d2e3`): a single nullable column `projects.marking` with no backfill, so existing projects stay unmarked and
nothing changes for them until a manager sets a level; it downgrades cleanly. Version 0.14.0: **a MATLAB/Simulink connector** with the scope of Polarion's (R26.12) — models saved by MATLAB R2026a
or R2026b, System Composer architectures, Stateflow charts and test harnesses become surrogate items, linked to the
requirements they implement or verify through the Requirements Toolbox link sets. A manager configures *model lines*
(a `.slx` file on a branch of a connected repository), the scope, the mapping and the **protected workflow states**
per project; a sync reads the line at the commit its branch points to, so every surrogate version names path, branch
and commit, its link opens the model at the commit it last changed in, and each branch keeps surrogates and links of
its own (optionally paired with a document branch). Links removed in Simulink are removed here, links made in Ariadne
stay; elements that left the model are marked, or deleted with the cleanup option. A REST API serves CI jobs and MATLAB
scripts (sync, element look-up), and the item shows MATLAB's own *Open in Simulink* link. No MATLAB on the server, no
plug-in in MATLAB ([guide](docs/17-code-and-connectors.md#175-matlabsimulink),
[ADR-0044](docs/adr/0044-simulink-connector-model-lines-and-version-aware-surrogates.md), samples in
`samples/simulink/`). No database migration. Also in 0.14.0: **the SysML v2 connector recognises what the project already has and reads paged servers safely** — an
import links an element to an existing requirement (found by its requirement id in the ID field or the ReqIF
identifier) instead of creating a second item, but only when the match is unambiguous, the item has the mapped type
and **its text agrees** with the element's; otherwise the preview warns and the element becomes a new item, and an
opt-in lets items with a different text be linked as well. Every match is listed in the preview before anything is
written. Collections are read page by page as the Systems Modeling API specifies, the next-page address must stay on
the configured server, and one read has a budget (256 MB, 500,000 records, 30 minutes); the model cache is kept per
Ariadne project and token, and the element link of the Development tab can be set. **Security fix:** a stored bearer
token was reused after a manager changed the server address, which let the token be sent to a server of the manager's
choice; it is now dropped when the address changes, and setting, clearing and dropping a token is audited. Also fixed:
in an information model without a document type the assistant's `documents` tool, the collection picker and the
compare dialog offered every item as a document. The connector is tested over HTTP against a stub that serves a
recording of SysON, not against a real Cameo
([guide](docs/17-code-and-connectors.md#174-sysml-v2-api), [ADR-0043](docs/adr/0043-connectors-recognise-existing-items-and-read-paged-servers.md));
no database migration. Version 0.13.1: **reports compute in the database** — KPI, chart and table widgets count, group, sort and cut with
SQL instead of loading every matching item with its rich text. Measured on a project of 15,559 imported test reports:
a report of 17 widgets went from 31 s to 0.6 s, and six reports opened at once take 0.9 s with the app at 183 MB,
where before two at once exhausted its memory and restarted it. Variant-filtered
widgets keep the item-by-item path and give the same numbers; stacked segments follow the enum option order.
Horizontal report charts size their label axis to the labels (long ones cut with "…", whole in the tooltip), and
chart and table values that are model labels show in the user's language. Coverage, verification status and the CI
import's test case index read test cases without their rich text (one coverage of some 5,000 requirements verified by 12,000
imported reports would have moved 8.6 GB), and a traceability matrix is cut at 300 rows and 150 columns with a notice
instead of rendering millions of cells. No database migration. Version 0.13.0: **regression testing across runs and releases** — a test run is built from the outcome of earlier
runs (named, or every run planned into a release and its sub-releases, filtered by result such as failed or blocked; the
cases enter at the current version), the same test cases are added to up to 20 runs in one action with a per-run report,
a test case has a **test history** tab with every result across runs and releases, and a release shows a **verification
roll-up** on its detail page (cases passed / failed / retest / not run, runs by kind, the failing cases). Cases and runs
of projects you cannot read count as not run and are never named; the test export has a `source_run` column
([guide](docs/12-engineering-backbone.md), [ADR-0042](docs/adr/0042-regression-across-runs-and-releases.md)); no
database migration. Version 0.12.1: fixes on top of 0.12.0 — the **far end of a link into a project you cannot read is
redacted** everywhere it could surface (links, verification and coverage, impact, suspects, tree, BOM, plans, history,
exports, ReqIF, live events, notifications, the assistant; [guide](docs/09-api-and-integrations.md#917-cross-project-links-and-access),
[ADR-0041](docs/adr/0041-cross-project-links-are-redacted-for-readers-without-access.md)); a **change order no longer
releases or obsoletes items of another project** (they are listed to be released in their own project); the new-item
form shows the model's default values at once, so computed ratings are visible while typing. Version 0.12.0:
**verification exchange** — a run is executed offline through its Excel export and the filled-in file
goes back into the same run, with a preview and conflicts reported where a colleague entered a result online meanwhile;
test cases travel with their steps as Excel, CSV or JSON; CI results are read from TestNG, NUnit, xUnit.net, VSTest
TRX, Robot Framework, Cucumber and behave besides JUnit; a run has a PDF report
([guide](docs/09-api-and-integrations.md), [ADR-0040](docs/adr/0040-verification-exchange-formats.md)); **safety and
security templates** — five process templates oriented to ISO 26262 (with SOTIF), ISO/SAE 21434, IEC 62443 and
IEC 61508 and a combined automotive one, built on **rating matrices** (computed lookup fields over two ratings, scored
options, a heat-map page) and a fictional demo project
([guide](docs/23-safety-security-library.md), [ADR-0038](docs/adr/0038-rating-matrices-scored-options-and-template-categories.md),
[ADR-0039](docs/adr/0039-safety-and-security-template-family.md)); and **hardening** — BOM, report and medini exports are
formula-safe like the others, Excel and XML/JSON input is guarded against crafted files, request bodies are capped
(`413`), yes/no form flags are strict; on top of 0.11.0 (**test runs reworked** — test cases are added from the run
itself (project picker, a test specification, or a baseline of it with the versions frozen), runs carry kind and
parameters, are created from run templates, show their metrics on the overview and export to Excel, CSV, JSON and
JUnit XML ([ADR-0037](docs/adr/0037-test-run-selection-pinning-and-templates.md)); and **function orientation** —
functional chains, evidence reuse per configuration and the shelf of function building blocks, with a neutral process
template and a fictional demo project, collected in a [solution library](docs/22-solution-library.md) for customer
demos ([guide](docs/21-function-orientation.md))), 0.10.2 (**test runs as JUnit XML**, a run downloads and imports again with the same results), 0.10 (**architecture diagrams** — views of the project's own model, where a drawn relationship is a
real link ([guide](docs/20-architecture-diagrams.md)); the demo project carries three of them), 0.9 (an **AI assistant** that answers from the
project's data and proposes changes you confirm, [guide](docs/19-ai-assistant.md)) and 0.8 (sign-in protection, projects open to every signed-in user,
revisions picked from the repository, running on Azure Container Apps — [guide](docs/18-azure-container-apps.md)):
Git interface (linked revisions, repository browser) and connectors to Enterprise Architect, medini
analyze and SysML v2 servers ([guide](docs/17-code-and-connectors.md), sample files in `samples/`) — on top of 0.7
(boolean queries, dependency types and auto-scheduling, time recording, resources and levelling, German user
interface), 0.6 (query builder and
query language, bulk edit, Kanban boards, plans with capacity, Gantt timeline with critical path, workflow viewer),
0.5 (tests, risks, BOM, files, notifications, Word templates, SSO)
and 0.4 (rich text, real-time co-editing, live documents with time travel, branches, reports, Word/ReqIF round trips).
How it compares with Polarion and Teamcenter: [feature catalogue](docs/13-feature-catalogue.md). Next increments:
[roadmap](docs/06-mvp-scope-roadmap.md).
