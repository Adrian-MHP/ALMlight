# 9 API and integrations

Everything the UI does goes through the REST API — interactive documentation at `/api/v1/docs`
(OpenAPI at `/api/v1/openapi.json`).

## 9.1 Authentication

Create a personal access token under *Account → API tokens* and send it as a bearer token. It acts with the
permissions of its owner.

```bash
export ALM=http://localhost:48080/api/v1
export TOKEN=alm_...
curl -H "Authorization: Bearer $TOKEN" $ALM/projects
```

## 9.2 Common calls

```bash
# list / search items (custom fields: field.<key>=<value>)
curl -H "Authorization: Bearer $TOKEN" "$ALM/projects/DEMO/items?type=system_requirement&q=pressure&field.priority=must"

# create an item below a document heading
curl -X POST -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" $ALM/projects/DEMO/items \
  -d '{"type":"system_requirement","title":"Report diagnostics","fields":{"priority":"must"},"parent":"H-1"}'

# edit with optimistic locking (version_no from the last read)
curl -X PATCH ... $ALM/projects/DEMO/items/SYS-8 -d '{"title":"…","expected_version":1}'

# link: test case verifies requirement
curl -X POST ... $ALM/projects/DEMO/links -d '{"type":"verifies","source":"TC-1","target":"SYS-8"}'

# lifecycle
curl ... $ALM/projects/DEMO/items/SYS-8/transitions                    # what is possible now
curl -X POST ... $ALM/projects/DEMO/items/SYS-8/transitions/submit -d '{}'

# impact analysis, coverage, baselines
curl ... $ALM/projects/DEMO/items/STK-1/impact
curl ... "$ALM/projects/DEMO/coverage?type=system_requirement"
curl -X POST ... $ALM/projects/DEMO/baselines -d '{"name":"Design review","revision_rule":"released"}'
```

Errors use one format: `{"error": {"code": "locked", "message": "…", "details": {…}}}` with HTTP 401/403/404/
409 (conflict, blocked transition), 422 (validation) and 423 (frozen by lifecycle).

## 9.3 CI/CD: test results

```bash
curl -X POST -H "Authorization: Bearer $TOKEN" \
  -F file=@build/test-results.xml -F build=$CI_COMMIT_SHA -F environment=CI -F variant=VAR-2 \
  $ALM/projects/DEMO/test-runs/import-junit
```

Results are matched to test cases by the field *Automation ID* (`classname.name` or `name`) or by an item key in the
test name (`test_TC-12_range`). The run is created, filled and completed automatically.

The counterpart exports a test run as JUnit XML (*Verification → Test runs → download icon*); any project member
may read it, like the run's records:

```bash
curl -H "Authorization: Bearer $TOKEN" -o TR-1-junit.xml $ALM/projects/DEMO/test-runs/TR-1/export-junit
```

Test cases with an *Automation ID* are written as `classname` = everything before the last dot and `name` = the rest
(an ID without a dot, with a dot at either end, or with blanks next to the dot becomes `name` alone); test cases
without one as `classname` = project
key and `name` = `<item key> <title>`. The export checks every name against the import's own matching rule: whenever
the Automation ID would not lead back to exactly that test case (another live test case shares it or owns its last
segment, the test case was deleted or is no longer a test case type, …) it uses the key form, and for a deleted
test case that form deliberately matches nothing, so a re-import reports it as unmatched and never files its result on
a different test case. Importing the file again therefore finds every live test case. Blanks
around `classname` and `name` are ignored when matching. An Automation ID that two test cases share is ambiguous: it
matches neither, and a result carrying it is never moved to a test case with a shorter id (`pkg.test_x` does not
fall back to `test_x`); it goes by the item key in the name, otherwise it is reported as `unmatched`. The response
lists the ambiguous ids under `ambiguous` that the uploaded file used and that left a result unmatched. `unmatched` entries are cut at 200 characters
and the list at 1000 entries (`unmatched_total` gives the real number). Results map as follows, and each row comes back as the same result on import:

| Result | JUnit element | Counted in |
|---|---|---|
| passed | plain `<testcase>` | tests |
| failed | `<failure message="comment">` | failures |
| skipped | `<skipped message="comment">` | skipped |
| blocked | `<error type="blocked" message="comment">` | errors |
| not run | `<skipped type="not_run" message="not run"/>` | skipped |

The `message` attribute is omitted when there is no comment. On import a plain `<error>` from another tool is a
failure and a plain `<skipped>` is *skipped*; failure, error and skipped messages become the comment and are capped at
2000 characters (so longer comments are truncated on a round trip, and control characters, which XML cannot carry, are
dropped on export). Only `type="not_run"` yields a record without a verdict (no execution time, user or duration),
which never replaces an earlier result in the verification status; a run that contains such records stays in its
initial state (no automatic workflow step). A test case without a recorded duration is written without `time`, and a
case without `time` is imported with an unknown duration. If several cases map to one test case the most severe result is kept (failed, blocked,
skipped, passed, not run). Step results, defects and the executing user are not part of the file.

The suite carries run key, build, environment and variant as `<properties>`. On import `build` and `environment` are
taken from the `<properties>` of any file, `variant` only from files exported by this application (they carry the
`run` property) and only if it is the key of a variant in this project; a property is used only if the project's test
run type has that field and the value is valid and at most 200 characters, and is otherwise ignored. Form fields always win (the import form in the UI leaves *Environment* empty by default, so a file's value is used
unless one is typed in), and the run key is not adopted. The default title is `CI run <build>`
with the build from the form or the file.

## 9.4 GitHub

*Settings → Integrations → GitHub* (manager): enable → copy endpoint and secret (shown once).
In GitHub: *Repository → Settings → Webhooks → Add webhook*: payload URL = endpoint, content type `application/json`,
secret = shared secret, events: *pushes, pull requests, workflow runs*.

Commits, PRs (title, body, branch) and builds that mention an item key (`SYS-12`) become external references on
that item (idempotent on redelivery).

## 9.5 Azure DevOps

*Settings → Integrations → Azure DevOps*: enable → endpoint + secret. In Azure DevOps:
*Project settings → Service hooks → Web Hooks*: URL = endpoint, basic authentication with any user name and the
shared secret as password (or header `X-ALMlight-Token`). Events: *Code pushed*, *Pull request created/updated*,
*Work item created/updated*. Work items, commits and PRs mentioning item keys are linked.

## 9.6 Outbound webhooks

*Settings → Integrations → Outbound webhooks*: URL + events (`*` or e.g. `item.transitioned`). Each delivery:

```http
POST /your/endpoint
Content-Type: application/json
X-ALMlight-Event: item.transitioned
X-ALMlight-Delivery: 1234
X-ALMlight-Signature: sha256=<HMAC-SHA256(secret, body)>

{"id":1234,"event":"item.transitioned","created_at":"…","data":{"project":"DEMO","item":"SYS-4","from":"in_review","to":"approved"}}
```

Events are written in the same transaction as the change (outbox) and delivered asynchronously with up to three
attempts. Deliveries are logged per webhook.

## 9.7 Exchange formats

| Format | Direction | Endpoint |
|---|---|---|
| CSV / Excel | export (optionally filtered like the item list: `q`, `state`, `link_type`/`link_dir`/`link_exists`, `planned_in`), import (dry run, all-or-nothing, update by key, parent and link columns) | `/projects/{k}/export.csv`, `/export.xlsx`, `POST /projects/{k}/import` |
| ReqIF 1.2 | export (project requirements or a specification sub-tree) | `/projects/{k}/reqif`, `/projects/{k}/items/{key}/reqif` |
| Project archive (JSON) | export / import with history, links, baselines | `/projects/{k}/archive`, `POST /projects/import-archive` |
| ReqIF 1.x | import with mapping (dry run by default, `.reqif` / `.reqifz`) | `POST /projects/{k}/import-reqif` |
| Word / PDF | export of a document, live or from a baseline (`?baseline=<id>&fields=&links=`); Word in a customer template (`&template=<id>`) | `/projects/{k}/items/{key}/export.docx`, `/export.pdf` |
| BOM | multi-level bill of materials as CSV/Excel (`?effective=YYYY-MM-DD`) | `/projects/{k}/items/{key}/bom.csv`, `/bom.xlsx` |
| JUnit XML | import (creates a run), export of a test run | `POST /projects/{k}/test-runs/import-junit`, `GET /projects/{k}/test-runs/{run}/export-junit` |
| Test run results | Excel, CSV, JSON (`ariadne-test-run/1`) | `GET /projects/{k}/test-runs/{run}/export.xlsx\|csv\|json` |

## 9.8 Reports and KPIs

Reports are lists of widgets evaluated on the server (`GET /projects/{k}/reports/{id}/data`, Excel:
`/reports/{id}/export.xlsx`). BI tools (Power BI, Excel Power Query, Grafana JSON) can read the engineering KPIs directly:

```bash
curl -H "Authorization: Bearer $TOKEN" $ALM/projects/DEMO/kpis/reuse            # products per module, reuse rate
curl -H "Authorization: Bearer $TOKEN" $ALM/projects/DEMO/kpis/change-lead-time # lead time per change type, trend
curl -H "Authorization: Bearer $TOKEN" $ALM/projects/DEMO/kpis/retest-effort    # per variant
curl -H "Authorization: Bearer $TOKEN" $ALM/projects/DEMO/kpis/variant-ratio    # modules vs. offered variants
```

ReqIF import with an explicit mapping:

```bash
curl -X POST -H "Authorization: Bearer $TOKEN" -F file=@customer.reqifz -F dry_run=false \
  -F 'mapping={"types":{"Customer Requirement":"stakeholder_requirement"},"relations":{"refines":"relates_to"}}' \
  $ALM/projects/DEMO/import-reqif
```

## 9.9 Live documents

```bash
# a document live, as of a point in time, from a baseline, for a variant
curl ... "$ALM/projects/DEMO/items/SPEC-2/document?at=2026-10-22T12:00:00Z"
curl ... "$ALM/projects/DEMO/items/SPEC-2/document?baseline=<id>&variant=VAR-2"
curl ... $ALM/projects/DEMO/items/SPEC-2/document-history

# compare two states (also another document / project)
curl -X POST ... $ALM/projects/DEMO/compare-documents \
  -d '{"left":{"document":"SPEC-2","baseline":"<id>"},"right":{"document":"SPEC-2"}}'

# Word round trip
curl ... "$ALM/projects/DEMO/items/SPEC-2/export.docx?roundtrip=edit" -o review.docx
curl -X POST ... -F file=@review.docx -F dry_run=false $ALM/projects/DEMO/items/SPEC-2/import-docx

# collections
curl -X POST ... $ALM/projects/DEMO/collections -d '{"name":"Release 2.0"}'
curl -X POST ... $ALM/projects/DEMO/collections/<id>/documents -d '{"document":"SPEC-2"}'   # new baseline
curl -X POST ... $ALM/projects/DEMO/collections/<id>/status -d '{"status":"closed"}'
```

Note: links are versioned — `PATCH /links/{id}` returns the id of the new link version.

## 9.10 Rich text and images

`description` is rich text. Requests may send HTML (it is sanitised and normalised) or Markdown/plain text (it is
converted); responses always return canonical HTML. Pasted `data:` images in HTML are stored automatically.

```bash
# upload an image (contributor) and reference it in a text
curl -F file=@plot.png $ALM/projects/DEMO/images          # -> {"url": "/api/v1/images/<sha256>", ...}
curl -X PATCH ... $ALM/projects/DEMO/items/SYS-7 \
  -d '{"description": "<p>See the plot:</p><img src=\"/api/v1/images/<sha256>\" alt=\"plot\">"}'
curl ... $ALM/images/<sha256>                              # members of a project using the image only
```

Diffs (`GET …/diff`, document compare) include `html_diff` with `<ins>`/`<del>` next to the plain-text diff.
ReqIF exports become `.reqifz` archives when they contain images (`?format=reqif|reqifz|auto`).

## 9.11 Live editing and the live channel

| Endpoint | Purpose |
|---|---|
| `WS /api/v1/collab/items/{item id}?base=<content_hash>` | Yjs co-editing session (standard y-websocket protocol; documents `body` and `title`) |
| `GET /api/v1/projects/{k}/items/{key}/collab` | Session status: participants, unsaved changes |
| `POST /api/v1/projects/{k}/items/{key}/collab/save` | Save the session as a new version now |
| `WS /api/v1/live` | JSON: `subscribe` / `presence` from the client; `change` (audit events after commit), `presence` from the server |

Authentication: the session cookie (browsers) or `?token=<API token>`. Close codes: `4001` the text changed
elsewhere (reload), `4409` the start state is outdated (reload), `4401` not authenticated / cross-site, `4404` not found.
`content_hash` is part of every item and document node response.

## 9.12 Engineering backbone (0.5)

See [12-engineering-backbone](12-engineering-backbone.md) for the behaviour behind these endpoints.

```bash
# traceability gaps: system requirements without a verifying test (also: derives_from/out, satisfies/in, mitigated_by/out, planned_in/out)
curl -H "Authorization: Bearer $TOKEN" "$ALM/projects/DEMO/items?type=system_requirement&link_type=verifies&link_dir=in&link_exists=false"

# step-wise test result and a defect from step 3
curl -X PATCH -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' "$ALM/projects/DEMO/test-runs/TR-2/records/<record id>" \
  -d '{"step_results": [{"result": "passed"}, {"result": "passed", "actual": "0.12 %"}, {"result": "failed", "actual": "0.6 %"}]}'
curl -X POST -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' "$ALM/projects/DEMO/test-runs/TR-2/records/<record id>/defect" -d '{"step": 3}'

# check out a file, check in a new revision, history
curl -X POST -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' "$ALM/projects/DEMO/items/SE-10/attachments/<id>/checkout" -d '{"note": "M20 thread"}'
curl -X POST -H "Authorization: Bearer $TOKEN" -F file=@housing.step -F comment="M20 thread" "$ALM/projects/DEMO/items/SE-10/attachments/<id>/revisions"
curl -H "Authorization: Bearer $TOKEN" "$ALM/projects/DEMO/items/SE-10/attachments/<id>/history"
```

| Area | Endpoints |
|---|---|
| Notifications | `GET /notifications`, `POST /notifications/read` (`{"ids": […]}` or `{"all": true}`), `PUT /notifications/preferences` (`email`) |
| Watching | `GET /subscriptions`; `GET`/`PUT`/`DELETE /projects/{k}/items/{key}/watch` |
| Open project | `PATCH /projects/{k}` with `open_role` (`viewer`, `contributor`, `reviewer` or `null`; manager): every signed-in user holds that role besides membership — the higher of both counts. `GET /projects` and `/auth/me` include such projects |
| Saved views | `GET`/`POST /projects/{k}/queries`, `PUT`/`DELETE /projects/{k}/queries/{id}` (query keys as in the item list; `count` and `can_edit` in the list) |
| Test execution | `PATCH /projects/{k}/test-runs/{run}/records/{id}` (`result` or `step_results`, `comment`, `duration_ms`, `defect`; **partial**: only what is sent changes), `POST …/records/{id}/defect` (`step`, `title`, `description`; one per record) — see [9.16](#916-test-runs-selection-pinning-metrics-exports-and-templates) for selection, summary, exports and templates |
| Function orientation | `GET/POST /projects/{k}/functional/evidence`, `GET …/functional/chains[/{key}]`, `GET …/functional/shelf` — read-only, see [21](21-function-orientation.md#216-the-api) |
| Risks | `GET /projects/{k}/risks` — matrix before/after mitigation, register, summary |
| Plans | `GET /projects/{k}/plans`, `GET /projects/{k}/plans/{release}` — progress, status, burn-up, planned items; plan with `POST /links` (`planned_in`) |
| BOM | `GET /projects/{k}/items/{key}/bom?effective=`, `/bom.csv`, `/bom.xlsx`, `GET /projects/{k}/items/{key}/where-used`; edit quantities with `PATCH /projects/{k}/links/{id}` (`attributes`) |
| Files | `POST`/`DELETE …/attachments/{id}/checkout`, `POST …/attachments/{id}/revisions` (multipart `file`, `comment`), `GET …/attachments/{id}/history`, `GET …/attachments/{id}?inline=true` (images, PDF), `GET /checkouts/mine` |
| Word templates | `GET`/`POST /projects/{k}/doc-templates` (multipart `file`, `name`; manager), `GET …/doc-templates/{id}/download`, `DELETE …/doc-templates/{id}`, `GET …/doc-templates/sample.docx` |
| Template updates | `GET`/`POST /projects/{k}/template-updates` (manager) |
| Single sign-on | `GET /auth/oidc/config`, `GET /auth/oidc/login?next=/`, `GET /auth/oidc/callback` |

## 9.13 Queries, bulk edit, boards, plans and timeline (0.6)

See [15-work-management](15-work-management.md).

```bash
# query language or JSON conditions on the item list (and on export.csv / export.xlsx); sort by custom fields
curl -H "Authorization: Bearer $TOKEN" "$ALM/projects/DEMO/items" -G \
  --data-urlencode 'ql=type:system_requirement (priority:must OR owner:none) NOT link.verifies.in:*' --data-urlencode 'sort=-field.estimate'
curl -H "Authorization: Bearer $TOKEN" "$ALM/projects/DEMO/items" -G \
  --data-urlencode 'cond=[{"field":"type","op":"in","values":["risk"]},{"or":[{"field":"field.rpn","op":"between","values":[100,null]},{"field":"owner","op":"in","values":["none"]}]}]'

# bulk edit: dry run (default) shows per item ok / unchanged / skipped; dry_run=false applies
curl -X POST -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' "$ALM/projects/DEMO/items/bulk" \
  -d '{"query": {"ql": "type:system_requirement state:draft"}, "action": "transition", "transition": "submit", "dry_run": false}'
```

| Area | Endpoints |
|---|---|
| Item queries | `GET /projects/{k}/items?ql=…` or `?cond=<JSON>`; `sort=field.<key>` / `-field.<key>`; `POST /projects/{k}/query/parse` (`{text}` → `{q, conditions}`), `POST /projects/{k}/query/format` |
| Bulk edit | `POST /projects/{k}/items/bulk` — `keys` or `query` (`q`, `types`, `conditions`, `ql`); `action` = `update` (`fields`, `owner_id`+`set_owner`, `applicability`+`set_applicability`), `transition` (`transition`, `comment`, `password`), `plan`/`unplan` (`release`, `from_release`), `link` (`link_type`, `link_dir`, `target`), `watch`, `unwatch`, `delete`; `dry_run` (default `true`); max 1,000 items |
| Boards | `GET`/`POST /projects/{k}/boards`, `GET`/`PUT`/`DELETE /projects/{k}/boards/{id}` — config: `types`, `q`, `conditions`, `columns_by` / `swimlanes_by` (`state`, `owner`, `release`, `type`, `field.<key>`), `hidden_columns`, `column_order`, `wip`, `card_fields` |
| Plans | `GET /projects/{k}/plans` (hierarchy `parent`/`children`, `estimate`, `capacity`, `load`), `GET /projects/{k}/plans/{key}` (`items` with `plan` and `estimate`, `child_plans`, `burnup` with `remaining` and estimate series) |
| Timeline | `GET /projects/{k}/timeline?baseline=<id>` — rows (plans, tasks, milestones) with dates, progress, `parent`, `depends_on`, `dependencies` (`key`, `type` fs/ss/ff/sf, `lag`, `link_id`), `slack` (working days), `critical`, `estimate`, `baseline` dates; `conflicts` (`item`, `depends_on`, `type`, `message`) |
| Auto-schedule | `POST /projects/{k}/timeline/schedule` — `mode` = `push` (resolve conflicts) or `asap`, `plan` (optional), `dry_run` (default `true`) → `moves` (old/new dates, `shift` in working days, `status`), `remaining_conflicts` |
| Dependencies | Links of type `depends_on` (successor → predecessor) with attributes `dependency_type` (`fs`, `ss`, `ff`, `sf`) and `lag` (working days, negative = lead): `POST /projects/{k}/links` with `attributes`, `PATCH /projects/{k}/links/{id}` |

## 9.14 Time recording, resources and language (0.7)

```bash
# record 2.5 hours on a task today, then read the week
curl -X POST -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' "$ALM/projects/DEMO/items/TSK-3/work" \
  -d "{\"day\": \"$(date +%F)\", \"hours\": 2.5, \"comment\": \"Climate chamber set-up\"}"
curl -H "Authorization: Bearer $TOKEN" "$ALM/projects/DEMO/timesheet?week=$(date +%F)"
# resource load for 12 weeks and a levelling preview
curl -H "Authorization: Bearer $TOKEN" "$ALM/projects/DEMO/resources?weeks=12"
curl -X POST -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' "$ALM/projects/DEMO/resources/level" -d '{}'
# answers in German
curl -H "Authorization: Bearer $TOKEN" -H 'Accept-Language: de' "$ALM/projects/DEMO/items?ql=color:red"
```

| Area | Endpoints |
|---|---|
| Work records | `GET /projects/{k}/items/{key}/work` (`estimate`, `spent`, `remaining`, `records` — own records, all for managers — `by_user` for managers), `POST /projects/{k}/items/{key}/work` (`day`, `hours`, `comment`), `PATCH`/`DELETE /projects/{k}/work/{id}` (author or manager) |
| Timesheet | `GET /projects/{k}/timesheet?week=<any day>&user=<username>` (other users: managers), `PUT /projects/{k}/timesheet` (`item`, `day`, `hours`; replaces the user's hours of that item and day, 0 clears) |
| Resources | `GET /projects/{k}/resources?start=<date>&weeks=1..52` — per person and week `planned`, `capacity`, `load`, `actual`, `items`; `unassigned` |
| Levelling | `POST /projects/{k}/resources/level` — `plan` (optional), `dry_run` (default `true`) → `moves`, `remaining_overloads`, `remaining_conflicts` |
| Capacity | `PUT /projects/{k}/members` with `hours_per_day` (0–24); `GET /projects/{k}/members` returns it |
| Language | `PUT /auth/me/locale` (`{"locale": "de"}`, `"en"` or `null`); `GET /auth/me` returns `locale`. Requests without a saved language use `Accept-Language`; messages, activity, notifications, document views and exports follow it |

## 9.15 Git repositories and connectors (0.8)

See [17-code-and-connectors](17-code-and-connectors.md).

```bash
# connect a repository (manager) — indexes it right away; then the linked revisions of an item
curl -X POST -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' "$ALM/projects/DEMO/repositories" \
  -d '{"name": "firmware", "url": "https://github.com/acme/firmware.git", "token": "<read token, optional>"}'
curl -H "Authorization: Bearer $TOKEN" "$ALM/projects/DEMO/items/SYS-1/revisions"
# Enterprise Architect: preview, then import with a mapping; export XMI
curl -X POST -H "Authorization: Bearer $TOKEN" "$ALM/projects/DEMO/connectors/ea/import" -F file=@model.qea
curl -X POST -H "Authorization: Bearer $TOKEN" "$ALM/projects/DEMO/connectors/ea/import" -F file=@model.qea \
  -F dry_run=false -F 'mapping={"types": {"Requirement": "stakeholder_requirement"}, "document": "SPEC-2"}'
curl -H "Authorization: Bearer $TOKEN" "$ALM/projects/DEMO/connectors/ea/export.xmi?ql=type:system_requirement" -o ea.xmi
# medini analyze HARA
curl -X POST -H "Authorization: Bearer $TOKEN" "$ALM/projects/DEMO/connectors/medini/import" -F kind=hara -F file=@hara.xlsx -F dry_run=false
```

| Area | Endpoints |
|---|---|
| Repositories | `GET`/`POST /projects/{k}/repositories` (`name`, `url`, `token`, `auth_user`, `web_url`; manager), `GET`/`PATCH`/`DELETE /projects/{k}/repositories/{id}`, `POST …/{id}/sync` |
| Browsing | `GET …/{id}/commits?q=&ref=&path=&item=&limit=&offset=`, `GET …/{id}/commits/{sha}` (files with diffs, linked items, branches), `GET …/{id}/tree?ref=&path=`, `GET …/{id}/file?ref=&path=`, `GET …/{id}/raw?ref=&path=`, `GET …/{id}/branches`, `POST …/{id}/branches` (`name`, `source`, `item`) |
| Linked revisions | `GET /projects/{k}/items/{key}/revisions` (revisions, branches, pull requests, suggested branch name), `POST …/revisions` (`repository`, `sha`), `DELETE …/revisions/{link_id}` (manual links) |
| Query | `commits:true`, `NOT commits:true`, `commit:<hash prefix>`; JSON `{"field": "commits", "op": "is", "values": [true]}` |
| Catalogue | `GET /connectors` |
| Enterprise Architect | `POST /projects/{k}/connectors/ea/import` (multipart `file`, `dry_run` default true, `mapping` JSON: `types`, `relations` — link key or `key:reverse` —, `document`), `GET …/ea/export.xmi` (item list filter), `POST …/ea/writeback` (`file`, `package` GUID, `ql`) → `.qea`, header `X-Ariadne-Counts` |
| medini analyze | `POST /projects/{k}/connectors/medini/import` (`file`, `kind` = `hara`/`fmea`, `dry_run`, `mapping`), `GET …/medini/hara.xlsx`, `GET …/medini/fmea.xlsx` |
| SysML v2 | `GET`/`PUT /projects/{k}/connectors/sysml/settings` (`base_url`, `project_id`, `token`; manager — returns the server's projects), `POST …/sysml/import` (`mapping`, `dry_run`, `refresh`) |

All upload imports preview by default when `dry_run` is omitted (since 0.8 also for the CSV, ReqIF and Word
round-trip imports — see the beta report).

## 9.16 Test runs: selection, pinning, metrics, exports and templates

All paths are under `/api/v1/projects/{k}`; a run, test case, document, baseline or record of another project is
always "not found" (404). Reading needs the viewer role, writing the contributor role; completed and aborted runs
answer 423.

| Method and path | Purpose |
|---|---|
| `GET /test-runs?state=&q=&variant=&template=&limit=&offset=` | Runs with progress: `{items: [{key, title, state, state_label, run_kind, build, environment, variant, template, total, executed, passed, failed, blocked, skipped, pct, updated_at}], total, limit, offset}` |
| `GET /test-runs/{run}/summary` | Progress, results, pass rate, defects, outdated, time, testers, sources and requirement coverage of one run |
| `GET /test-runs/{run}/records` | The records, each with `pinned`, `follows_current`, `outdated`, `tested_version_label`, `source`, `baseline`, `document`, `deleted`, `position` |
| `POST /test-runs/{run}/records` | `{test_cases: [keys]}` — unchanged; equals a `keys` selection |
| `POST /test-runs/{run}/selection?dry_run=true` | Preview (default) or, with `dry_run=false`, add test cases from `keys`, a `document` (live or on a `baseline`) or a `query` |
| `POST /test-runs/{run}/records/remove` | `{record_ids}` → `{removed, refused: [{id, reason}], records}`; records with a result, step results or a defect are refused (`has_result`) |
| `POST /test-runs/from-template` | Create a run from a run template; nothing is created if its rule cannot be applied |
| `POST /test-run-templates/{tpl}/preview` | What the template's rule selects now |
| `GET /test-runs/{run}/export.xlsx` · `.csv` · `.json` | Results as Excel (sheets Summary, Records, Steps, Requirements, Defects; `?steps=false` drops Steps), CSV (the Records sheet, UTF-8 with BOM) or JSON (`"format": "ariadne-test-run/1"`) |
| `GET /baselines?contains=KEY` | Baselines that hold a version of the item (e.g. a specification); `scope_is_document` marks those taken of that item |
| `GET /items?ql=document:KEY` | Query field `document`: items contained in a document or section at any depth |

```bash
# preview the test cases of a specification on a baseline, then add them (pinned to the baseline's versions)
curl -X POST -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  "$ALM/projects/DEMO/test-runs/TR-3/selection?dry_run=true" \
  -d '{"source": "document", "document": "SPEC-3", "baseline": "<baseline id>"}'
curl -X POST ... "$ALM/projects/DEMO/test-runs/TR-3/selection?dry_run=false" -d '{... same body ...}'

# a run from a template, with a parameter overridden
curl -X POST -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' "$ALM/projects/DEMO/test-runs/from-template" \
  -d '{"template": "TRT-1", "build": "1.5.0", "parameters": [{"key": "OS", "value": "Windows"}], "start": true}'
```

**Selection body** (`extra` fields are refused): `source` (`keys` | `document` | `query`), `keys`, `document` (key),
`baseline` (id; omitted = the live document), `query` (`{q, ql, cond, state, type}` as the item list), `variant` and
`apply_variant` (default: the run's own variant filters a document by applicability), `include_obsolete`,
`only_released` (live only), `pin` (freeze the current versions of any source), `include` (the ticked subset of a
preview). Candidates carry a `status`: `new`, `already_in_run`, `pinned_existing` (the record only followed the head and
is now pinned to the version of this baseline / pin selection), `version_conflict` (the run has the case on another
fixed version — pinned, or carrying evidence: a result, saved step results, a comment, a duration or a defect; the record is left alone), `obsolete_skipped`,
`unreleased_skipped`, `deleted_skipped`. A key may also be an item id; a case named twice is one candidate. A selection from
a baseline pins every record to the version in the baseline; a case deleted since is skipped. At most 5000 test cases
per run.

**Execution.** A pinned record's steps, step-result validation, defect text and exports use the pinned version and
never move. An unpinned record follows the head until it carries evidence (a result, saved step results, a comment, a duration
or a defect), then keeps that version (re-execution does not move it). `PATCH` is partial: `comment`, `duration_ms` and `defect` keep their value
unless sent (`null` clears); a client that relied on omitting them to clear them must send `null`. Limits: `comment` ≤ 5000
characters, `duration_ms` 0 … 2³¹−1, `defect` must be a problem report (the model's `defect_type`). A record with a
result, saved step results, a comment, a duration or a defect cannot be removed. `result: "not_run"` resets the result
but keeps the saved step results (evidence), so the record stays on its version; only an explicit `step_results: []`
clears them (an existing result set without steps is kept), and the audit entry then keeps the previous step results
(count and the first 50). `include` and `keys` accept item ids as well as keys. A template rule that is not a valid
selection, or an unknown `variant` on `from-template`, is a 422 rule error and creates no run. Defects and results can
no longer be added to a completed or aborted run (423). Text with a NUL character is refused anywhere with 422.

**Templates.** `from-template` takes `{template, title, build, environment, variant, planned_date, parameters,
baseline, start}`: fields the template shares with a run are copied, `parameters` are merged by key (the request wins),
`baseline` is an id, `"live"` (ignore the template's baseline) or omitted. A template item that is obsolete answers 423; a
model without the template type or link answers 422.

**Exports** neutralise text that a spreadsheet would calculate (leading `= + - @`, tab or carriage return gets a
leading `'`); the JSON keeps the text unchanged. A run with more than 50 000 step rows is refused with 422 unless
exported with `steps=false`. The older item and report Excel exports do not do this yet (a known
follow-up).
