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

Calls that ask a **language model** (`POST /projects/{k}/derivation/run` with `"source": "model"` as a preview,
`POST /projects/{k}/assistant/threads/{id}/messages|stream|confirm|confirm-stream`) are limited to a few at once per
installation and one per person: the next one answers **429** (`too_many_requests`) with a `Retry-After` header and
asks nothing ([8.3](08-operations.md), [24.7](24-derivation-rules.md#247-proposals-from-a-language-model)). The answers
of a derivation preview (`model_run.answers`) carry `version` and `mac`; send them back to the apply unchanged — an
answer without a valid `mac` is a 422, one for an item that changed since is a 409. A preview that asked a model leaves
the audit entry `derivation.model_asked`. A KPI `sum` or `avg` whose result is too large for a number answers `value:
null` with a `note` instead of failing the report.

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

### Other result formats: `import-ci`

`import-junit` reads JUnit XML only and behaves exactly as described above (its 422 answers for an unreadable file or
one without test cases now also carry `error.details.reason`, nothing else changed). `POST /test-runs/import-ci` reads the other formats a pipeline produces.
Every format is parsed into one internal list of cases; matching, the severity merge, the adopted properties, the run
that is created and the audit entry `testrun.imported` (now with the `format`) are the rules above, so a result lands
on the same test case whichever tool wrote it.

```bash
curl -X POST -H "Authorization: Bearer $TOKEN" \
  -F file=@TestResult.xml -F build=$CI_COMMIT_SHA -F environment=CI \
  $ALM/projects/DEMO/test-runs/import-ci
# what would happen, nothing is written
curl -X POST -H "Authorization: Bearer $TOKEN" -F file=@TestResult.xml -F dry_run=true $ALM/projects/DEMO/test-runs/import-ci
```

| `format` | File | Recognised by | One test is | Results |
|---|---|---|---|---|
| `junit` | JUnit XML (also what any tool with a JUnit reporter writes) | root `testsuites` / `testsuite` | `<testcase>` | as in the table above |
| `testng` | `testng-results.xml` | root `testng-results` | `<test-method>` below `<class>`; configuration methods (`is-config="true"`) are not tests and are counted as `setup_teardown` | PASS, FAIL, SKIP; data-provider repeats merge by severity |
| `nunit` | NUnit 3 (`<test-run>`) and 2.6 (`<test-results>`) | root `test-run` / `test-results` | `<test-case>` | 3: Passed, Failed, Skipped, Inconclusive (not run), Warning (passed, the warning is the comment), Failed with label Invalid or Cancelled is *blocked*. 2.6: Success; Failure and Error failed; NotRunnable and Cancelled blocked; Ignored, Skipped and `executed="False"` skipped; Inconclusive not run |
| `xunit` | xUnit.net v2 and v1 | root `assemblies` / `assembly` | `<test>` | Pass, Fail, Skip (the format has no *blocked*) |
| `trx` | VSTest `.trx` (`dotnet test --logger trx`) | root `TestRun` in the VisualStudio/TeamTest namespace | `UnitTestResult` joined to its test definition | Passed (also PassedButRunAborted, Completed); Failed, Error, Timeout failed; Aborted, Disconnected, NotRunnable blocked; NotExecuted skipped; Inconclusive, Pending, InProgress, Warning not run |
| `robot` | Robot Framework `output.xml` | root `robot` | `<test>`; keywords, setup and teardown are ignored | PASS, FAIL, SKIP, NOT RUN |
| `cucumber` | Cucumber JSON | a JSON array of features with `elements` and `uri` | a scenario (outline examples merge by severity); backgrounds are counted as `background` | derived from all steps: any failed or ambiguous step failed; else any undefined or pending step blocked; else all skipped skipped; else passed; no steps not run |
| `behave` | behave `-f json` | features with `elements` and `location` but no `uri` | as Cucumber | as Cucumber; step durations are seconds, not nanoseconds |

The `classname` of a case is the class (TestNG, NUnit, TRX, xUnit.net's `type`), the feature (Cucumber, behave) or the
dotted path of the suites (Robot); the `name` is the method, scenario or test. Matching is the one of the JUnit
import: the Automation ID as `classname.name`, then `name`, then (for NUnit, xUnit.net) the format's longer names such
as the full name with its arguments, but never after an ambiguous id; then an item key in the name, the class name and,
only if that found nothing, in the case's tags or trait values (Robot tags, Cucumber and behave tags written `@TC-12`,
xUnit.net traits, the names of NUnit and TRX tests with parameters). A result string the format does not define is a
*not run*, never a *passed*. `build` and `environment` are adopted from the NUnit 3 `property` elements and from the
Robot suite metadata with those names; the other formats carry no properties. Names that match no test case are
reported, never created.

- **`format`** is `auto` (the default; empty counts as `auto`) or one of the keys above (case-insensitive). The content
  decides, not the file name: XML by its root element, JSON by its shape; UTF-8 and UTF-16 byte-order marks are
  accepted. A named format that the file contradicts is refused (`format_mismatch`), so a mistake in a pipeline
  does not file results under the wrong reader. `nunit` covers both generations; the response says `nunit3` or `nunit2`.
- **`title`, `environment`, `build`, `variant`** as for `import-junit`; the form always wins over the file.
- **`dry_run`** is `false` by default, on purpose: this is the call a pipeline makes with a token, and `import-junit`
  creates at once. `true`, `1`, `yes` or `on` previews; anything else imports. A preview runs the same parsing,
  matching and field validation (an invalid title or field value is a 422 in both modes) and writes nothing: no run,
  no records, no audit entry, no run key consumed. Without `dry_run=true` every call creates a **new** run; a run
  with a not-run record is left in its initial state, as for JUnit.
- The caller needs the contributor role.

```json
{"dry_run": false, "format": "nunit3", "run": "TR-9", "state": "completed", "cases": 214, "matched": 190,
 "unmatched": ["Ns.Other.Test"], "unmatched_total": 24, "ambiguous": [], "summary": {"passed": 180, "failed": 10},
 "ignored": {"setup_teardown": 4}, "preview": null}
```

The keys are always present. `cases` is the number of parsed cases, `matched` the number of distinct test cases that get a
record (after the severity merge), `summary` the records per result (zero values absent), `ignored` what the format
holds that is not a test (`setup_teardown`, `background`; an empty object when nothing was ignored). `unmatched`,
`unmatched_total` and `ambiguous` are as for `import-junit`. In a preview `run` and `state` are `null` and `preview`
lists up to 500 `{name, test_case, result}` entries, one per test case that would get a record, in file order;
`matched` is the complete count. After an import `preview` is `null` and `state` is the run's state after the
automatic close.

**Limits.** A file is at most 20 MB. XML files may hold at most 500 000 elements and nest at most 100 levels deep
(a file of empty elements would otherwise build millions of objects); entity declarations and external references are
refused by the parser. A JSON result file may hold at most 1 000 000 objects and arrays; `NaN`, `Infinity`, huge numbers
and nesting too deep are refused. Messages are cut to 2000 characters, names are cut to 200 only where they are
reported, and control characters (NUL included) are removed from everything taken from the file. All refusals are 422;
`error.details.reason` is the machine-readable cause, `error.message` follows the request language:

| `reason` | When |
|---|---|
| `file_too_large` | more than 20 MB |
| `unknown_format` | `auto` and the file is not recognised, or the `format` value does not exist (`details.supported` lists the formats) |
| `format_mismatch` | the named format disagrees with the file (`details.detected`, `details.requested`) |
| `not_xml`, `not_json` | `auto`, and the bytes start like XML or JSON but cannot be read (entity or DTD tricks, bad JSON) |
| `not_<format>` | the named format cannot read the file: `not_junit`, `not_testng`, `not_nunit`, `not_xunit`, `not_trx`, `not_robot`, `not_cucumber`, `not_behave` |
| `xml_too_complex`, `json_too_complex` | the element, depth or object caps above |
| `no_cases` | a valid file with no test cases |
| none | `validation_failed`: the project has no test run type, or `title`, `environment`, `build` or `variant` is invalid |

Not supported: JUnit with an XML namespace; Cucumber message streams (NDJSON); the `before` and `after` hooks of Cucumber
and behave as results; TestNG `testng-failed.xml`; data-driven TRX `InnerResults` as separate cases (they merge by test
name); JUnit 5 Open Test Reporting, Allure, TAP and the result files of single test-management tools (their tools have a
JUnit reporter or belong to a connector, [17](17-code-and-connectors.md)); zipped result archives; UTF-16 JSON.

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
| CSV / Excel | export (optionally filtered like the item list: `q`, `state`, `link_type`/`link_dir`/`link_exists`, `planned_in`), import (dry run, all-or-nothing, update by key, parent and link columns). Text is formula-safe (a leading `= + - @`, tab or carriage return gets an apostrophe on export, which the import removes again). Test steps are written as numbered lines (`1. action → expected`) and a `steps` column is ignored on import with the warning `steps_ignored`; the real steps round trip is the test-case exchange below. Error rows carry `code` and `key` | `/projects/{k}/export.csv`, `/export.xlsx`, `POST /projects/{k}/import` |
| Item labels | PDF with a QR code, key, title, type and extra fields per item, from keys, a query or a structure (docs/12.13); up to 1,000 labels, an unknown key refuses the whole request, a viewer may print | `POST /projects/{k}/labels.pdf` |
| ReqIF 1.2 | export (project requirements or a specification sub-tree) | `/projects/{k}/reqif`, `/projects/{k}/items/{key}/reqif` |
| Project archive (JSON) | export / import with history, links, baselines | `/projects/{k}/archive`, `POST /projects/import-archive` |
| ReqIF 1.x | import with mapping (dry run by default, `.reqif` / `.reqifz`) | `POST /projects/{k}/import-reqif` |
| Word / PDF | export of a document, live or from a baseline (`?baseline=<id>&fields=&links=`); Word in a customer template (`&template=<id>`) | `/projects/{k}/items/{key}/export.docx`, `/export.pdf` |
| BOM | multi-level bill of materials as CSV/Excel (`?effective=YYYY-MM-DD`), in the layout the structure import reads, plus the model's field columns and roll-up columns (12.7) | `/projects/{k}/items/{key}/bom.csv`, `/bom.xlsx` |
| JUnit XML | import (creates a run), export of a test run | `POST /projects/{k}/test-runs/import-junit`, `GET /projects/{k}/test-runs/{run}/export-junit` |
| CI result formats | import (creates a run; TestNG, NUnit 3 and 2.6, xUnit.net, VSTest TRX, Robot Framework `output.xml`, Cucumber and behave JSON besides JUnit; format detected from the content; `dry_run` previews), see [9.3](#93-cicd-test-results) | `POST /projects/{k}/test-runs/import-ci` |
| Test run results | Excel, CSV, JSON (`ariadne-test-run/1`); the Excel and JSON exports carry origin hashes for the offline round trip | `GET /projects/{k}/test-runs/{run}/export.xlsx\|csv\|json` |
| Offline results import | the filled-in Excel, CSV or JSON export of a run goes back into the same run (dry run by default, conflicts reported, see [9.16](#916-test-runs-selection-pinning-metrics-exports-and-templates)) | `POST /projects/{k}/test-runs/{run}/import-results` |
| Test run report | PDF with header, summary, results, findings, requirement coverage and a sign-off block | `GET /projects/{k}/test-runs/{run}/export.pdf?steps=failed\|all\|none` |
| Test cases with steps | export and import as Excel (sheet `Test cases`), CSV or JSON (`ariadne-test-cases/1`); one row per step; dry run by default, all-or-nothing | `GET /projects/{k}/test-cases/export.xlsx\|csv\|json`, `POST /projects/{k}/test-cases/import` |

### Structure import: a parts list with quantities

`POST /projects/{k}/import` also reads a **structure**: a parts list from a supplier, a CAD or ERP export, or an analysis
of an existing product, as a multi-level structure with quantities in one step. A file is a structure when it has a `level`
column with whole numbers or any `line.<attribute>` column, or when `structure_link` is given. Everything else about
the call is as above: multipart `file`, `dry_run` (default `true`), all-or-nothing, at most 20,000 rows, per-row errors
with the row number. Two more form fields:

| Form field | Meaning |
|---|---|
| `parent` | Key of the item the first level is placed below (the BOM root); the default for a row without a `parent` cell. Required for a `level` file and for a file with `line.*` columns but no `parent` column |
| `structure_link` | The structural link type of the lines; must be structural (else 422). Default: the first structural link type that defines a `quantity` attribute, else the first structural one |

Columns:

- **Hierarchy**: `level` (1 = directly below `parent`; a row at level N is a line of the nearest row above it at
  level N-1; a jump such as 1 → 3 is refused with the row number) **or** `parent` (a key, a `#local` key, or empty =
  the chosen parent), never both (422, `reason: level_and_parent`). A `level` column of words stays the item field of
  that name (the shipped `system_element` has one).
- **Items**: `key`, `type`, `title` and every field column as for any item import.
- **Lines**: `line.<attribute>` is an attribute of the structural link, validated against that link type's
  definitions (`line.quantity` ≥ 0, `line.unit` from its options, `line.find_number`, `line.effective_from`,
  `line.effective_to`, whatever the model defines); `line.applicability` is the variant expression of the line. An
  unknown `line.` column refuses the file (422, `reason: unknown_line_column`); an invalid value refuses its row. A
  decimal comma (`2,5`) is read as a number. An empty cell leaves the attribute as it is.

Keys:

| Key | Meaning |
|---|---|
| `#name` | A new item of this file. It never matches an existing item, even when `name` looks like a real key. The same `#name` again is the same item: one more line below another parent (a different type or title in the repeat is refused) |
| an existing key | That item of the project: referenced, and updated when the row carries other values. Its line is created, or changed when the `line.*` cells differ; the same values leave it `unchanged` |
| `PROJ:KEY` | A reference-only line to an item of another project the importing user can read; its other cells are ignored and nothing is written to it. Nothing can be placed below it. An unknown project, a project the user cannot read and an unknown key give the **same** error (`reference '...' not found`) |

The answer is as for the item import, plus `lines`: the number of lines of the file that could be placed (new, changed
or unchanged). A dry run writes, audits and notifies nothing. A frozen parent, a link type that does not allow the
pair, a cycle (also with a link type that is not marked acyclic) and the same line twice under one parent are row
errors, and then nothing at all is applied.

```bash
curl -X POST -H "Authorization: Bearer $TOKEN" -F file=@parts.xlsx -F parent=SE-1 -F dry_run=true \
  $ALM/projects/DEMO/import
```

The **BOM export** (`bom.csv` / `bom.xlsx`) is written in the same layout, so that it imports again as `unchanged`:
`level, key, type, title, line.find_number, line.quantity, line.unit, line.effective_from, line.effective_to,
line.applicability`, then the information columns `type_label, version, state, total_quantity`, the field columns of
`semantics.bom_columns` (default `part_number, supplier`; named by field key, so they import as values), `project, path`
and, where the model sums fields, `rollup.<field>`, `rollup.<field>.delta`, `rollup.<field>.incomplete` (the
information and `rollup.*` columns are ignored on import). A row with no key, type and title but another project in the
`project` column is a line the exporting reader could not read: it is skipped, with the warning `hidden_line_skipped`. A line of another project is written `PROJ:KEY` and, like a line the
reader cannot see (empty key), has no lines below it in the file. *Changed in 0.15:* `quantity`, `unit`,
`find_number`, `effective_from` and `effective_to` are now `line.quantity` … (and `type` is new next to `type_label`).

## 9.8 Reports and KPIs

Reports are lists of widgets evaluated on the server (`GET /projects/{k}/reports/{id}/data`, Excel:
`/reports/{id}/export.xlsx`). KPI, chart and table widgets are computed with `COUNT` / `GROUP BY` / `ORDER BY … LIMIT`
in the database; only a widget with a variant filter loads the matching items (without their rich text). A widget's
`filter.ql` is the item list's query language (also `link.<type>.in:{ … }`); a KPI with `"metric": "sum" | "avg"` and
`"value_field"` adds up a number field and returns `count`, `counted` and `missing` (0.15; an invalid filter or a
non-number field is a 422 on `POST /reports`, `PUT /reports/{id}` and `POST /reports/preview-widget`). A
traceability matrix (`GET /projects/{k}/trace-matrix?rows=…&cols=…[&link_type=…]`, and the `matrix` widget) holds at
most 300 rows and 150 columns in document order and says when it is cut (`truncated`, `total_rows`, `total_cols`);
`rows_covered_pct` counts every row of the type. Coverage, verification status and the CI import's test case index
read test cases without their rich text (0.13.1). BI tools (Power BI, Excel Power Query, Grafana JSON) can read the engineering KPIs directly:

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

# bench capture: a line with its item, several photos in one iteration, a thumbnail
curl -X POST -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' "$ALM/projects/DEMO/items" \
  -d '{"type": "system_element", "title": "Water pump", "parent": "SE-1", "parent_attributes": {"quantity": 2, "unit": "pcs", "find_number": "10"}}'
curl -X POST -H "Authorization: Bearer $TOKEN" -F files=@front.jpg -F files=@back.jpg "$ALM/projects/DEMO/items/SE-10/attachments"
curl -H "Authorization: Bearer $TOKEN" -o thumb.jpg "$ALM/projects/DEMO/items/SE-10/attachments/<id>/thumbnail?size=256"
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
| Rating matrices | `GET /projects/{k}/matrices` — every `matrix` field of the model (`enabled`, per matrix: type, field, row and column axes with option colours, result options, table, `after`, `rated`, `unrated`); `GET /projects/{k}/matrices/{type}/{field}?include_obsolete=` — the same plus `cells` (`{row: {col: {count, keys}}}`, at most 25 keys per cell), `unrated` and `stale` (items whose stored rating differs from the current table). Read-only, viewer role, counts only the project's own items; an unknown type, field or a field that is no matrix answers 404 |
| Process templates | `GET /templates` — the shipped templates in the user's language (`Accept-Language` or the saved language; the template's own `translations`): `key`, `label`, `description`, `category` (`general`, `safety_security`), `standards`, `item_types`; general templates first, then by label |
| Plans | `GET /projects/{k}/plans`, `GET /projects/{k}/plans/{release}` — progress, status, burn-up, planned items; plan with `POST /links` (`planned_in`) |
| BOM | `GET /projects/{k}/items/{key}/bom?effective=` (with `columns`, per-line `fields` / `rollup` and `totals` where the model binds `bom_rollup_fields`), `/bom.csv`, `/bom.xlsx`, `GET /projects/{k}/items/{key}/where-used`; edit quantities with `PATCH /projects/{k}/links/{id}` (`attributes`); `?view=<key>` on bom, bom exports, where-used and tree picks a structure view (unknown = 422, [12.7](12-engineering-backbone.md#structure-views-structure-compare-and-derive-by-reference)) |
| Structures | `GET /projects/{k}/structure-compare?left=&right=&left_view=&right_view=&match=identity\|field:<key>\|link:<type>\|shared:<link>[:out\|in]&exclude=<query>&effective=&scope=leaves\|all` (+ `.csv`, `.xlsx`): `{summary, rows}`; `POST /projects/{k}/items/{key}/derive-structure {target_view, source_view?, root: {type, title, fields?}, mode: copy\|flat, map_through?: {link, direction: out\|in}, dry_run (default true)}` (`map_through` replaces each item by the one a non-structural link points to; the answer adds `mapping`); `POST …/items/{key}/move` and `POST …/items` take `view`, `POST …/import` takes `view` |
| Files | `POST`/`DELETE …/attachments/{id}/checkout`, `POST …/attachments/{id}/revisions` (multipart `file`, `comment`), `GET …/attachments/{id}/history`, `GET …/attachments/{id}?inline=true` (images, PDF), `GET /checkouts/mine` |
| Bench capture | `POST /projects/{k}/items` with `parent`, `view` or `parent_link` and `parent_attributes` (item and line in one transaction; invalid attributes refuse and create nothing), `POST …/items/{key}/attachments` with `files` (repeatable, also `files[]`, at most 20; one iteration, one audit entry, all or nothing), `GET …/attachments/{id}/thumbnail?size=128\|256\|512&version=` (JPEG, cached, no metadata, `Cache-Control: no-store`; 415 for non-images and SVG, 413 above 64 megapixels for JPEG and 32 for the other formats, 503 with `Retry-After` while two other images are being decoded), see [12.14](12-engineering-backbone.md#1214-bench-capture-lines-and-photos-in-one-step) |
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
| Plans | `GET /projects/{k}/plans` (hierarchy `parent`/`children`, `estimate`, `capacity`, `load`), `GET /projects/{k}/plans/{key}` (`items` with `plan` and `estimate`, `child_plans`, `burnup` with `remaining` and estimate series, and `verification`, see [9.16](#916-test-runs-selection-pinning-metrics-exports-and-templates)) |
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
# ERP handover: what would be handed over (preview), the files, the ERP numbers back (preview, then apply)
curl -X POST -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' "$ALM/projects/DEMO/connectors/erp/preview" \
  -d '{"root": "SE-1", "view": "manufacturing", "preset": "sap_like"}'
curl -X POST -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' "$ALM/projects/DEMO/connectors/erp/export" \
  -d '{"root": "SE-1", "decimal": "comma", "since_baseline": "Handover 1"}' -o handover.zip
curl -X POST -H "Authorization: Bearer $TOKEN" "$ALM/projects/DEMO/connectors/erp/numbers" -F file=@numbers.csv -F dry_run=false
# medini analyze HARA
curl -X POST -H "Authorization: Bearer $TOKEN" "$ALM/projects/DEMO/connectors/medini/import" -F kind=hara -F file=@hara.xlsx -F dry_run=false
# MATLAB/Simulink: sync a model line after a merge (fetch first, apply), then find the item of a block
curl -X POST -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  "$ALM/projects/DEMO/connectors/simulink/lines/$LINE/sync" -d '{"dry_run": false, "fetch": true}'
curl -H "Authorization: Bearer $TOKEN" "$ALM/projects/DEMO/connectors/simulink/elements?sid=cruise_control:7&branch=main"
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
| SysML v2 | `GET`/`PUT /projects/{k}/connectors/sysml/settings` (`base_url`, `project_id`, `token`, `link_template`; manager — returns the server's projects; a stored token is not reused for another `base_url`), `POST …/sysml/import` (`mapping` incl. `match`, `dry_run`, `refresh`; the answer lists `matches`: existing items that would be linked instead of created) |
| MATLAB/Simulink | `GET`/`PUT /projects/{k}/connectors/simulink/settings` (`lines` — `name`, `repository_id`, `path` of the `.slx`, `branch`, `document_branch_id` —, `scope` = `structure`/`linked`/`all`, `protected_states`, `cleanup`, `mapping`; manager), `POST …/simulink/lines/{line}/sync` (`dry_run` default true, `fetch`, `cleanup`, `mapping`; result with `branch`, `commit`, `release`, `unresolved`, summary incl. `protected`, `removed`, `links_removed`), `POST …/simulink/import` (multipart `files`: one `.slx`, optional `.slmx`/`.slreqx`; `dry_run`, `cleanup`, `mapping`), `GET …/simulink/elements?sid=model:SID&branch=` (surrogates per branch) — [17.5](17-code-and-connectors.md#175-matlabsimulink) |
| ERP handover | `GET /projects/{k}/connectors/erp/options` (presets, valid column sources, views, baselines), `POST …/erp/preview` and `POST …/erp/export` (JSON `root`, `view`, `preset` = `generic`/`sap_like`, `mapping` `{materials\|bom\|routing: [{id, target?, source?, omit?}]}`, `only_released` default true, `since_baseline`, `format` = `zip`/`xlsx`, `decimal` = `point`/`comma`, `effective`) → counts and sample rows / the zip or workbook (header `X-Ariadne-Counts`), `POST …/erp/numbers` (multipart `file` with `key`, `erp_number`; `dry_run` default true; contributor) — see [17.6](17-code-and-connectors.md#176-erp-handover) |

All upload imports preview by default when `dry_run` is omitted (since 0.8 also for the CSV, ReqIF and Word
round-trip imports — see the beta report). The exceptions are the two CI result imports, which create a run at once
(`import-junit`, and `import-ci` unless `dry_run=true` is sent, [9.3](#93-cicd-test-results)).

## 9.16 Test runs: selection, pinning, metrics, exports and templates

All paths are under `/api/v1/projects/{k}`; a run, test case, document, baseline or record of another project is
always "not found" (404). Reading needs the viewer role, writing the contributor role; completed and aborted runs
answer 423.

| Method and path | Purpose |
|---|---|
| `GET /test-runs?state=&q=&variant=&template=&limit=&offset=` | Runs with progress: `{items: [{key, title, state, state_label, run_kind, build, environment, variant, template, total, executed, passed, failed, blocked, skipped, pct, updated_at}], total, limit, offset}` |
| `GET /test-runs/{run}/summary` | Progress, results, pass rate, defects, outdated, time, testers, sources and requirement coverage of one run |
| `GET /test-runs/{run}/records` | The records, each with `pinned`, `follows_current`, `outdated`, `tested_version_label`, `source`, `baseline`, `document`, `origin`, `deleted`, `position` |
| `POST /test-runs/{run}/records` | `{test_cases: [keys]}` — unchanged; equals a `keys` selection |
| `POST /test-runs/{run}/selection?dry_run=true` | Preview (default) or, with `dry_run=false`, add test cases from `keys`, a `document` (live or on a `baseline`), a `query` or earlier runs (`run`) |
| `POST /test-runs/assign?dry_run=true` | The same selection into several runs at once: `{runs: [1 … 20 keys], selection}` (contributor); see below |
| `GET /items/{key}/test-history` | Every record of a test case across the runs of the project (viewer); see below |
| `POST /test-runs/{run}/records/remove` | `{record_ids}` → `{removed, refused: [{id, reason}], records}`; records with a result, step results or a defect are refused (`has_result`) |
| `POST /test-runs/from-template` | Create a run from a run template; nothing is created if its rule cannot be applied |
| `POST /test-run-templates/{tpl}/preview` | What the template's rule selects now |
| `GET /test-runs/{run}/export.xlsx` · `.csv` · `.json` | Results as Excel (sheets Summary, Records, Steps, Requirements, Defects; `?steps=false` drops Steps), CSV (the Records sheet, UTF-8 with BOM) or JSON (`"format": "ariadne-test-run/1"`). The workbook is also the form of the offline execution: shaded input columns (Records `result`, `comment`, `duration_s`, `defect`; Steps `result`, `actual`, `comment`), list and number validation, and a hidden last sheet `_ariadne`; the JSON carries `records[].origin` (the hashes of what the record held at export time, not the run it came from) and `records[].source_run` (the key of the run a `run`-source record was taken from; appended after `verifies` in the Records sheet and the CSV) |
| `GET /test-runs/{run}/export.pdf?steps=failed\|all\|none` | The test report as PDF (viewer; `steps` default `failed`; language of the user) |
| `POST /test-runs/{run}/import-results` | The filled-in export goes back into this run (contributor; multipart `file`, `dry_run` default true, `overwrite`, `skip_invalid`) |
| `GET /test-cases/export.xlsx` · `.csv` · `.json` | Test cases with their steps, one row per step (viewer) |
| `POST /test-cases/import` | Create and update test cases with their steps from such a file (contributor; multipart `file`, `dry_run` default true, `default_type`, `default_parent`) |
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

**Selection body** (`extra` fields are refused): `source` (`keys` | `document` | `query` | `run`), `keys`, `document` (key),
`baseline` (id; omitted = the live document), `query` (`{q, ql, cond, state, type}` as the item list), `variant` and
`apply_variant` (default: the run's own variant filters a document by applicability), `include_obsolete`,
`only_released` (live only), `pin` (freeze the current versions of any source), `include` (the ticked subset of a
preview). Candidates carry a `status`: `new`, `already_in_run`, `pinned_existing` (the record only followed the head and
is now pinned to the version of this baseline / pin selection), `version_conflict` (the run has the case on another
fixed version — pinned, or carrying evidence: a result, saved step results, a comment, a duration or a defect; the record is left alone), `obsolete_skipped`,
`unreleased_skipped`, `deleted_skipped`. A candidate of a `run` selection also carries `origin` (`run`, `result`, `version_no`, `executed_at` of the record that decided it). A key may also be an item id; a case named twice is one candidate. A selection from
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

**Exports** neutralise text that a spreadsheet would calculate (a leading `= + - @`, tab or carriage return gets a
leading `'`; text that already starts with apostrophes before such a character gets one more, so that the import can
remove exactly one and give the text back unchanged); the JSON keeps the text unchanged. This holds for the run
exports, the test-case exchange and the generic item export (`export.csv`, `export.xlsx`); the report, BOM and
connector Excel exports do not do it yet (a known follow-up). A run with more than 50 000 step rows is refused with 422
unless exported with `steps=false`.

### Regression across runs and releases

Decision record: [ADR-0042](adr/0042-regression-across-runs-and-releases.md); the behaviour in prose is in [12.4](12-engineering-backbone.md#regression-across-runs-and-releases)
and [12.6](12-engineering-backbone.md#126-release-planning).

**Selection source `run`.** `run` is allowed only with `source: "run"` (any other source with a `run` object is 422).

```bash
# what failed or was blocked in the runs planned into REL-1 and its sub-releases, as a new regression run's content
curl -X POST -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  "$ALM/projects/DEMO/test-runs/TR-9/selection?dry_run=true" \
  -d '{"source": "run", "run": {"release": "REL-1", "subreleases": true, "results": ["failed", "blocked"]}}'
```

| Field of `run` | Meaning |
|---|---|
| `runs` | Keys or ids of earlier runs of this project, at most 50 (422 above). Exactly one of `runs` and `release` |
| `release` | A release (the model's `release_type`) of this project: its runs are every run planned into it (`planned in`) |
| `subreleases` | With `release`: the plans below it too (default `true`) |
| `results` | `passed`, `failed`, `blocked`, `skipped`, `not_run` (anything else is 422). Empty (default) keeps every case |

- Each case is judged once, with the counting rule of ADR-0037: the newest executed record on the case's current
  version, else the newest executed record, else a not-run record. It is kept when that record's **recorded result** is
  in `results`. A case that failed in one run and passed in a later run of the same scope, on the same version, is not selected for `failed`. A pass on an older version reads as `retest` in the status rules; a failure stays `failed` whatever its version.
- `results` filters the recorded result, whereas verification status and the plan roll-up report a derived status. A
  case that passed on an older version and has since changed is selected by `["passed"]` and read as `retest`
  elsewhere. A case whose status is not run, `skipped` included, also answers to `not_run`; `["skipped"]` still matches
  it by its own name.
- Cases enter the run **at their current version and unpinned** (`pin` freezes the head). The version and the pin of the
  earlier record are not inherited. Records get `source: "run"` and `source_item_id` of the run that holds the deciding
  record; `GET …/records` shows it as `origin: {key, title}`, and `document` is `null` for them (it is set only for the
  sources `document` and `baseline`).
- The response names `from_runs`, `release`, `results` and `subreleases`. An unknown run, a run of another project or an
  item that is not a run is 404; a release of another project 404; an item that is not a release 422; naming both `runs`
  and `release`, or neither, 422; the run being filled as its own source 422, and when it is planned into the release it
  samples from it is left out.
- A release with more than 100 runs is refused (422), not read in part. The candidates are cut at 5000, as for a query,
  and `truncated` says so. Obsolete cases are `obsolete_skipped` unless `include_obsolete`.
- `variant`, `apply_variant`, `baseline`, `document`, `keys` and `query` have no effect on this source.
- Run templates cannot carry this source; their rule remains a specification or a query.

**Several runs at once: `POST /test-runs/assign?dry_run=true`.** `dry_run` defaults to `true`. Body:
`{"runs": ["TR-5", "TR-6"], "selection": {…any selection body…}}`; 1 to 20 runs, duplicates counted once. Role:
contributor.

- A problem with the request fails the whole call (404 or 422) and writes nothing: an unknown run, a run of another
  project or a non-run item, an unknown test case, a bad document or query, a misused `run` source.
- A problem with one run is reported for that run: its `status` is `refused` and `error` is `{code, message}`
  (`locked` for a completed or aborted run, `validation_failed` for more than 5000 cases or for itself as source,
  `conflict` for a concurrent add; the message is in the language of the request). Each run is added all-or-nothing in
  its own savepoint, so a refused run leaves no record, audit entry or event, and the others are filled. The call is
  `200` also when every run is refused; `ok` is `false` as soon as one is.
- Runs are processed in ascending id order, so two concurrent calls take their locks in the same order; the report is
  in the order of the request.

```json
{"dry_run": false, "source": "keys", "ok": false,
 "summary": {"runs": 3, "changed": 2, "nothing_to_add": 0, "refused": 1, "added": 11},
 "runs": [{"key": "TR-5", "title": "…", "state": "in_progress", "state_label": "In progress", "status": "added",
           "added": 6, "counts": {"new": 6, "already_in_run": 1, "…": 0}, "error": null},
          {"key": "TR-6", "title": "…", "state": "completed", "state_label": "Completed", "status": "refused",
           "added": 0, "counts": null, "error": {"code": "locked", "message": "…"}}]}
```

`status` is `added`, `nothing_to_add` or `refused`. The candidates per run are not returned (up to 20 runs of 5000
rows): use `POST /test-runs/{run}/selection?dry_run=true` for one run. An apply writes the usual `testrun.cases_added` entry
per changed run and one `testrun.cases_assigned` entry for the project when at least one run changed; a dry run
writes nothing.

**Result history: `GET /items/{key}/test-history`.** Viewer role. The item must be a test case of this project (another
project's item is 404, any other item 422).

| Parameter | Meaning |
|---|---|
| `result` | Repeatable: `passed`, `failed`, `blocked`, `skipped`, `not_run` (anything else 422) |
| `release` | Only records of runs planned into this release of the project (404 / 422 as for the selection) |
| `subreleases` | With `release`: its sub-plans too (default `true`) |
| `limit`, `offset` | `1 … 500` (default 100), `≥ 0` |

The answer is `{test_case: {key, title, version, version_no}, total, limit, offset, summary, items}`. `items` are
newest first (`executed_at` descending, unexecuted records last, then the run's creation); a record in a deleted run is
not listed. Each item has `record_id`, `run` (`key`, `title`, `state`, `state_label`, `run_kind`, `build`,
`environment`, `variant`), `planned_in` (the plans the run is planned into: `{key, title, state, state_label}`, with
`project` for another project's plan), `result`, `tested_version_no`, `tested_version_label`, `current_version_no`,
`outdated`, `pinned`, `source`, `executed_by`, `executed_at`, `duration_ms`, `comment` and `defect`
(`{key, title, state, state_label}` or `null`). `total` follows the `result` filter; `summary` (`records`, one count per
result, `last_passed_at`, `last_failed_at`) follows only `release`, so the counts stay put while a result is chosen.
`last_failed_at` is the newest `failed` record; a blocked one does not count.

**Verification roll-up of a plan: `GET /plans/{release}` → `verification`.** Present on the plan and on every entry of
`child_plans` when the model has the test run type and a `planned in` link that admits runs or test cases; **absent**
otherwise. `GET /plans` and `GET /timeline` never carry it.

```json
"verification": {
  "status": "failed",
  "cases": {"total": 12, "passed": 8, "failed": 2, "retest": 1, "not_run": 1, "executed": 11, "pct_passed": 67},
  "runs": {"total": 4, "by_kind": {"regression": 2, "manual": 2}},
  "hidden": {"cases": 1, "runs": 0},
  "run_rows": [{"key": "TR-9", "title": "…", "run_kind": "regression", "state": "completed", "state_label": "Completed",
                "total": 40, "executed": 40, "passed": 37, "failed": 3, "not_run": 0}],
  "failing": [{"key": "TC-12", "title": "…", "result": "failed", "run": "TR-9", "executed_at": "…"}],
  "failing_total": 3
}
```

- `status` is the worst of the case statuses in the order `failed` > `retest` > `not_run` > `passed`, or `none` when
  nothing is planned and nothing is hidden. `blocked` counts as `failed`, `skipped` as `not_run`. `executed` is `total`
  minus `not_run`; `retest` counts as executed. `runs.by_kind` groups by the run's `run_kind` field (`unspecified` when
  empty).
- The cases are those planned into the plan and its sub-plans, plus those that have a record in a run planned there; a
  case counts once, deleted cases not at all. A case's result comes only from the runs planned into the scope. Work in a
  run that is not planned there, or a pass elsewhere, does not count.
- `run_rows` (at most 100) and `failing` (at most 50, the newest failure first, `failing_total` is the full number) are
  on the detail call only, not on `child_plans`. Rows of another project readable by the caller carry `project`. In a run
  row `failed` includes blocked and `not_run` includes skipped; `executed` counts every record with a result other than
  `not_run`, skipped included.
- **Hidden items count as not run** and are still part of `cases.total`. A test case of a project the caller cannot read
  is counted in `cases.not_run` and in `hidden.cases`; a run of such a project adds no cases and is counted in
  `hidden.runs`; neither is named, and no project key is given. `status` is never `passed` while `hidden.cases +
  hidden.runs` is above zero. The progress figures of the same response (`total`, `done`, `items`) still **drop** items the
  caller cannot read, as in [9.17](#917-cross-project-links-and-access) (ADR-0041): the two figures answer different
  questions, so `verification.cases.total` can exceed the number of test cases in `items`, and two readers can get different totals for
  one plan.

### Offline execution: `import-results`

A tester exports the run (Excel, CSV or JSON), fills in `result` (`passed`, `failed`, `blocked`, `skipped`, `not_run`),
`comment`, `duration_s` and `defect` on the Records sheet and, per step, `result`, `actual` and `comment` on the Steps
sheet, and imports the file into the **same** run. Everything else in the file (title, executed by, verifies, ...) is
informational and ignored; header names are case-insensitive and may come in any order. Rows are matched by **test case
key** (the `test_case` column); no record id is involved, so a file can be sorted, filtered and copied.

| Format | What is read |
|---|---|
| `.xlsx`, `.xlsm` | The sheets `Records` (required), `Steps` and the hidden `_ariadne` (run identity and origin hashes) |
| `.csv`, `.txt` | Delimiter `;`, `,` or tab, found from the header line; UTF-8 (with or without BOM), else Windows-1252 (what German Excel writes); a decimal comma in `duration_s`. A CSV has no steps and no origin |
| `.json` | The run's JSON export (`format`, `project.key` and `run.key` are checked); per record `steps[]` and `origin` |

Form fields: `file`, `dry_run` (default **true**), `overwrite` (default false) and `skip_invalid` (default false).
The extension and the content (`PK` magic, a leading `{`) are checked. The caller needs the contributor role, like
`PATCH records/{id}`, which can overwrite results as well. The request locks the run first: a completed or aborted run
answers 423 (also for a preview), and a result entered between preview and apply is seen as a conflict or an update,
never silently overwritten.

**What changed since the export.** The export records, per record, what each input field held (eight hex digits of a
hash: `origin`). Per field the import compares three values: the file, the origin and the database. A field that is blank,
equals the database or equals the origin (the tester did not touch it) is left alone; a field the tester changed and
nobody changed meanwhile is updated; a field the tester changed and somebody else changed to another value is a
conflict. Files without an origin (CSV, a hand-made workbook) are compared two-way: a file value that differs from a
database value that already holds evidence is a conflict, `not_run` over a result included. The hashes only choose
between "conflict" and "update"; they never authorise anything.

| Row `status` | Meaning | Applied |
|---|---|---|
| `update` | the file changes at least one field, no conflict | yes |
| `unchanged` | every statement is blank, equals the database or equals the origin | - |
| `conflict` | see above; the field names are in `conflicts` | only with `overwrite=true` (then `update` with `overwritten: true`); the whole row is held back, not field by field |
| `error` | cannot be applied, see `code` | never; blocks the import unless `skip_invalid=true` |

A blank cell, an absent key or `null` is **no statement**: a file never clears a comment, a duration or a defect
(`not_run` is a statement and resets a result). If step results change and the result does not, the result is derived
from the steps, as in the UI; a result the tester changed wins even when it contradicts the steps (row warning
`result_contradicts_steps`). A result entered after the export that the file does not touch keeps its value and its
executor when the file changes steps. Steps are compared as one field and their numbers must be 1 to n. The **importing
user is always the executor** and the time is the import time; the file cannot name a tester or a time, and the run's
state is not changed.

```bash
curl -X POST -H "Authorization: Bearer $TOKEN" -F file=@TR-4.xlsx $ALM/projects/DEMO/test-runs/TR-4/import-results            # preview
curl -X POST -H "Authorization: Bearer $TOKEN" -F file=@TR-4.xlsx -F dry_run=false $ALM/projects/DEMO/test-runs/TR-4/import-results
```

```json
{"dry_run": true, "applied": false, "format": "xlsx", "run": "TR-4", "run_verified": true, "origin_checked": true,
 "rows": 120, "counts": {"error": 7, "conflict": 3, "update": 40, "unchanged": 70}, "will_apply": 40, "blocked": true,
 "warnings": [], "truncated": false,
 "results": [
  {"row": 12, "test_case": "TC-77", "status": "error", "code": "unknown_case", "error": "TC-77 is not part of TR-4"},
  {"row": 9, "test_case": "TC-11", "status": "conflict", "overwritten": false, "warnings": [], "conflicts": ["result"],
   "changes": {"result": {"from": "passed", "to": "failed"}}},
  {"row": 7, "test_case": "TC-9", "status": "update", "overwritten": false, "warnings": [],
   "changes": {"result": {"from": "not_run", "to": "failed"}, "comment": {"from": null, "to": "19.2 mA"},
               "duration_s": {"from": null, "to": 2.5}, "steps": {"from": 0, "to": 3, "changed": 3}}}]}
```

`row` is the row in the file (Excel: the sheet row; CSV: the record number with the header as 1; JSON: the 1-based index
in `records`). `results` lists errors, conflicts, updates and unchanged rows, in that order and then by row, at most 1000
(`truncated`); `counts` is complete. `will_apply` counts the rows with status `update`. `changes.steps` gives the number
of steps with a result other than `not_run` before and after, and how many steps differ. `blocked` is true when there are
errors and `skip_invalid` is not set: then nothing is written and `applied` is false even with `dry_run=false`.
Otherwise `dry_run=false` writes everything in one transaction and adds `applied_count` (records written) and `records`
(the refreshed list of the run). Importing the same file again gives only `unchanged` rows.

The top-level `warnings` are codes: `run_not_verified` (the file does not name project and run: CSV, hand-made
workbook; `run_verified` is the fact behind it), `no_origin` (two-way compare; `origin_checked`) and `steps_ignored`
(Steps rows of test cases that have no Records row). A file that names another run or project is refused. Row errors
(`status: "error"`, `code`):

| `code` | Cause |
|---|---|
| `missing_key`, `duplicate_row` | the row has no key; the key occurs twice (every row of it is refused, none "wins") |
| `unknown_case`, `case_deleted` | not a record of this run (another project's key included); the test case was deleted |
| `version_mismatch` | the row proposes a change but its `tested_version` is not the version the record executes now (the case was edited or pinned since the export); export again |
| `invalid_result`, `invalid_step_result`, `invalid_duration` | not one of the five results; not a number of seconds, negative or more than 2^31-1 ms |
| `unknown_defect`, `not_a_defect` | no such item in this project; the item is not the model's defect type |
| `step_count_mismatch` | the steps in the file are not the steps of the executed version (or not numbered 1 to n) |
| `too_long` | comment over 5000 characters, step actual over 5000, step comment over 2000 (refused, not cut) |

Whole-file refusals are 422 with `error.details.reason`: `file_too_large` (over 20 MB), `unreadable_file` (not a valid
zip, JSON or CSV, a zip bomb, a `DOCTYPE` in a workbook part, `NaN` in JSON), `wrong_format` (extension, content, the
JSON `format`, no Records sheet), `run_mismatch` (`details.file` and `details.expected` name project and run of both
sides), `missing_column` (no `test_case`), `no_importable_columns`, `too_many_rows` (over 5000 rows). The audit trail
gets one `testrun.results_imported` entry (importer, file name, SHA-256 of the file, format, counts, the first 200 keys,
the previous values of rows that were overwritten) and, from the normal writer, one `testrun.result` entry per record
written. Nothing is audited when nothing was applied. Measured on a test installation with every row changed and the
audit chain verified afterwards: 1000 rows previewed in 0.2 to 0.3 s and applied in 2.2 to 3.0 s; 5000 rows in 0.8 s and 10.6 s.

### Test cases with steps: `test-cases/export` and `test-cases/import`

The layout has one row per step. Header, in this order: `key`, `type`, `title`, `state`, `version`, `owner`,
`description`, `applicability`, `parent` (the same first nine columns as the generic export), the custom fields of the
model's test case types (model order; steps and diagram fields left out), the outgoing non-structural link types allowed
from a test case type, then `step_no`, `step_action`, `step_expected`. The step columns exist only when the model binds a
steps field to a test case type (`semantics.test_steps_field`); the test case types are `semantics.test_case_types`.
The export repeats `key` on every row of a case and leaves the other case cells empty on follow-on rows, so sorting and
filtering in Excel keep the steps attached; a case without steps is one row with empty step cells. The workbook
(sheet `Test cases`) has a frozen header, the first row of each case in bold and drop-down lists for the type and for
enum fields. Rich text travels as Markdown, as in the generic export.

```csv
key,type,title,state,version,owner,description,applicability,parent,test_level,verifies,step_no,step_action,step_expected
TC-12,test_case,Pressure range,approved,B.2,alex,Checks the range,,SPEC-3,system,SYS-8,1,Apply 0 bar,Reading 0.0 bar
TC-12,,,,,,,,,,,2,Apply 10 bar,Reading 10.0 bar +/- 0.1
```

**Export** (`GET /test-cases/export.xlsx|.csv|.json`, viewer). Without a filter all test cases are exported by key.
Filters: `document` (key of a document or structure root, any depth, in document order), `keys` (repeatable; wins over
`document`), `type`, `state` (both repeatable), `q`, `ql`, `cond` (JSON) and `include_obsolete` (default false); they are the
item list's parameters and narrow `keys` or `document` as well. A key of another project is 404, a key that is no test
case 422. 422 with `details.reason` `too_large` (over 20 000 cases or 50 000 step rows) or `no_test_case_type`. The files
are called `{PROJECT}-test-cases.xlsx|csv|json`. The JSON is
`{"format": "ariadne-test-cases/1", "exported_at", "project", "cases": [{key, type, title, description (Markdown), state,
version, applicability, parent, fields, steps: [{step, expected}], links}]}`.

**Import** (`POST /test-cases/import`, contributor): `file` (`.xlsx`, `.csv`, `.json`; `.xlsm` and `.txt` are read as
Excel and CSV), `dry_run` (default **true**), `default_type` (optional when the model has one test case type) and
`default_parent` (key of a document or heading below which *created* cases go; an unknown key is 404 for the request).
Everything is applied in one transaction or nothing is.

- **Grouping.** A row with a `key` belongs to that key's case, wherever it stands. A row without key but with a `title` is
  a new case. A row with neither belongs to the case above it (the style other tools write); with none above it is
  `orphan_step`. The case columns of all rows of a case are merged (first non-blank value; two different values are
  `inconsistent_case_rows`). Steps are ordered by `step_no` when every step row has one (a duplicate is
  `duplicate_step_no`), else by file order, and stored as 1 to n.
- **Steps.** If the file has step columns, a case with only blank step cells gets *no* steps: deleting the step rows clears
  them, and the preview shows `steps: 3 -> 0`. If it has no step columns (warning `steps_column_missing`) the steps stay as
  they are. At most 300 steps; a step text over 5000 characters is a row error.
- **Rules of the generic import.** An existing key of a test case updates it, a blank or unknown key creates one; `state`,
  `version` and `owner` are read-only; a blank field cell leaves the field untouched, a blank `description` or
  `applicability` clears it (leave the column out to keep it); link cells add missing links and never delete. Updates go
  through the normal item service, so lifecycle, change control, suspect links, versions and audit apply: a frozen or
  change-controlled case is a **row error** (`locked`), never bypassed. Export followed by import gives only `unchanged` rows.
- **JSON differs on purpose.** An absent key leaves the field untouched, an explicit `null` clears it, `"steps": []`
  clears the steps.

```json
{"dry_run": true, "applied": false, "format": "csv", "rows": 41, "cases": 12, "step_rows": 38,
 "summary": {"created": 2, "updated": 6, "unchanged": 4, "error": 0, "links": 2},
 "warnings": ["steps_column_missing"],
 "results": [{"row": 2, "action": "updated", "key": "TC-12", "steps": {"from": 2, "to": 3}},
             {"row": 30, "action": "error", "key": "TC-20", "code": "locked", "error": "...", "details": {"item": "TC-20"}}]}
```

`row` is the first file row of the case; `action` is `created`, `updated`, `unchanged` or `error`; `steps` appears when
the file has step data. `warnings`: `steps_column_missing`, `steps_ignored`. Row `code`s besides `locked`: `orphan_step`,
`inconsistent_case_rows`, `duplicate_step_no`, `invalid_step`, `invalid_case` (a JSON entry that is no object),
`not_a_test_case` (the key belongs to another item type), `validation_failed` (field values, over 300 steps, an unknown
parent or one that cannot contain a test case) and `conflict`. Whole-file 422 `details.reason`: `file_too_large`,
`unreadable_file`, `wrong_format`, `too_many_rows` (over 20 000 cases or 50 000 rows), `missing_column` (neither `key`
nor `title`) and `no_test_case_type`.

### Limits of the exchange

One module holds them: a file of these three kinds (offline results, test cases, CI results) is at most 20 MB (the
generic item import keeps 50 MB, attachments `ALMLIGHT_MAX_UPLOAD_MB`); 5000 rows per results import; 20 000 cases and
50 000 step rows per test-case file; for CI files the caps in [9.3](#93-cicd-test-results). An Excel file is refused
when it has more than 200 parts, unpacks to more than 200 MB or compresses better than 200 to 1; a sheet counts as
finished after 1000 empty rows (a small file can declare a million rows), and workbooks are read as cached values, so a
formula in a cell is never evaluated. Uploads are not rate limited (only the sign-in is).

## 9.17 Cross-project links and access

Decision record: [ADR-0041](adr/0041-cross-project-links-are-redacted-for-readers-without-access.md).

A link may lead into another project (`POST /projects/{k}/links` with `target: "PLAT:SE-4"`, viewer role needed there).
**Whoever reads the link must be able to read the project at its other end**, otherwise that end is *redacted*
([4.4](04-domain-model.md#44-links-and-traceability)): a structured answer carries `{"project": "PLAT", "redacted":
true}` where the item would be; a flat list of keys leaves the link out. Users who can read both projects (member,
system administrator, or the other project is open to every signed-in user, `open_role`) see everything as before.
The check is one per-request set of readable projects (`readable_project_ids`), computed with the rules of
`get_project`; a missing user, a disabled user and a stale cache read nothing: the set is dropped whenever a membership, a project (`open_role`) or a user is flushed, so a change is seen at once, also within the same transaction. Every service function that returns the far end of a link takes the reader as a *required keyword argument* (`viewer=`), a person or the internal `SYSTEM_READER` for work nobody is shown (CI auto-close, the keys of a test-run selection from a document); a caller that forgets it fails with a `TypeError` instead of showing or hiding the wrong thing.

| Endpoint | A far end the reader cannot read |
|---|---|
| `GET /items/{key}/links` | `other` is `{project, redacted}`; direction, type, label and `suspect` stay; an incoming link belongs to the other project, so its `attributes`, `applicability`, `position` are empty, and `suspect_reason` (it names the changed item) is `null` |
| `GET /items/{key}/impact` | the entry is `{"item": {project, redacted}, depth, via, via_item: null}`, counted in `count` and in `redacted`, not in `by_type` |
| `GET /suspects` | `target` is `{project, redacted}`, `target_title` and `reason` are `null` |
| `GET /items/{key}/verification`, `/coverage`, `/maturity`, run summary, run exports, report widgets `coverage` / `maturity` | a verifying test case of that project is `{project, redacted, suspect, status}` (`status` is `not_run`, `retest` for a suspect link — never a result); counts (`verified_by`, `requirements`) include it. A test case you *can* read counts with the results of its own project's runs (the variant of this project is not applied to the runs of another project: variant keys are per project) |
| `GET /items/{key}/tree` | a child of that project is `{project, redacted, children: [], link}` (position, quantity, applicability of the link stay); nothing below it is followed |
| `GET /items/{key}/bom`, `bom.csv`, `bom.xlsx` | the line is `{level, project, redacted, quantity, unit, find_number, total_quantity}` without key, title, state, part data or field values; it is not in `leaf_totals` and contributes nothing to `totals` (only `totals.<field>.hidden_lines` counts it) |
| `POST /connectors/erp/preview`, `/connectors/erp/export` | a structure with a line of another project - one the reader cannot read or one they can - is refused with 422 (`foreign_lines`): a handover has no gap and no key of another project |
| `GET /baselines/{id}/compare` | the end of a changed link is `{project, redacted}` instead of a key |
| `GET /items/{key}/history`, `GET /audit`, `GET /items/{key}/document-history`, assistant tool `history` | an entry that names an item of that project is `{id, ts, action, summary: "Change involving project X, which you cannot read", details: {}, actor: null, entity_type: null, entity_id: null, hash: null, redacted: true, project}` |
| `GET /plans`, `/plans/{release}`, `/timeline` | work of that project planned into a release is not counted or listed in the progress figures; the `parent` plan in that project is `null`. The `verification` block of `/plans/{release}` is the exception: a test case of that project is counted as *not run* and in `hidden.cases`, a run in `hidden.runs`, and neither is named |
| `GET /items/{key}/test-history` | a plan of that project that a run is planned into is `{project, redacted}`; the row, `total` and `summary` are the same for every reader (the runs of a test case are always its own project's) |
| Document view / compare, `export.docx`, `export.pdf`, collections ZIP | the link lines of a node (`label: key title`) leave the link out |
| `export.csv` / `.xlsx`, `test-cases/export.csv` / `.xlsx` / `.json` | the key is left out of the link column; a target you *can* read in another project is written `PROJ:KEY`, and the generic import and the test-case import resolve `PROJ:KEY` by the rule of `POST /links` (a project you cannot read: "not found"; a bare key never means another project's item) |
| `GET /projects/{k}/connectors/medini/hara.xlsx`, `fmea.xlsx` | a goal or action of that project is the marker `PROJ:(hidden)` (goal ID cell / inside the action cell) without key, title, safe state or FTTI. The import skips the marker: no goal is created, no link or text changes, and the result warns "N item(s) marked (hidden) were skipped", so exporting, editing and re-importing leaves the hidden goals and their links as they are |
| `GET /items/{key}/reqif`, `/reqif` | items of that project inside the exported structure are not exported, nor is anything below them (the walk stops at the hidden node, as in `/tree`) |
| Transition guards (`blocked_by`), approval votes | a contained item of that project is named "an item in project X is not released" without state; the reasons are translated. A change order does not move, and its guards do not check, items of another project: the response lists them as `left_to_their_projects` ("Release it in its own project"), the audit as `item.release_left` ([7](07-configuration-guide.md)) |
| Live channel (`change` events), notifications | any audit entry that names an item of another project (a link, a change order, …) reads "A link to another project changed" / "A change involving another project" and carries no id of the other end; a notification does the same for a person who cannot read that project, and is not sent at all to a person who cannot read the entry's own project (an owner of an item that a change order of another project touched). Both texts have a German translation |
| Assistant tools (`get_item`, `impact`, `coverage`, `bom`, `plans`, `documents`, `history`) | run with the role of the person: the same redaction, the far end named "an item in project X" (one wording everywhere; a BOM line keeps `project` and `redacted`) |

Unaffected because they read the project's own items only: the functional views (chains, evidence, shelf — a link from or
to another project never shows), rating matrices, the trace matrix, report matrices, KPIs (counts), search, diagrams,
variants, the project archive. Webhook payloads of the project's integrations still carry the keys of both link ends;
they go to endpoints a project manager configured, not to a reader of the API.

## 9.18 Information classification (marking) of exports

A project's marking is **labelling, not access control** (4.18, [ADR-0050](adr/0050-marking-is-labelling-not-access-control.md)):
who may call an endpoint is unchanged. `GET /projects/{k}` returns `marking` (the level key or null), `markings` (the
levels with label, colour and text, in ascending order) and `marking_field`.

| Call | Who | Effect |
|---|---|---|
| `PUT /projects/{k}/marking` `{"marking": "confidential"}` or `{"marking": null}` | manager | sets or clears the default marking; an unknown level is 422, a project whose model has no levels is 422; audited as `project.marking_changed` |

**What an export carries.** Every route that returns a file stamps the *effective marking*: the highest of the project
default and the `marking_field` values of the items in the file. Nothing is stamped, and nothing is audited, while no
marking applies.

- Response header `X-Ariadne-Marking: <level key>` (the key, never a translation).
- File name prefix `CONFIDENTIAL_`, `STRICTLY-CONFIDENTIAL_` and so on, so a copy found elsewhere still says what it is;
  a prefixed CSV or workbook imports like any other.
- Text inside the file where the format has a place for it, never in data cells or CSV rows:

| Export | Where the marking stands |
|---|---|
| Document PDF, run report PDF, labels | a coloured band at the top and bottom of every page, label or image |
| Document Word, Word templates | header and footer of the default layout; the placeholder `{{marking}}` in a customer's own layout; document property *category* |
| Excel (items, test runs, test cases, BOM, structure compare, reports, medini sheets, ERP handover) | page header and footer of every sheet and the workbook property *category* |
| CSV | file name and header only |
| JSON (project archive, test run, test cases, ERP `manifest.json`) | a top-level key `marking` |
| ReqIF, EA XMI, JUnit | a comment in the header (XMI, ReqIF), a property of the test suite (JUnit) |
| Collection ZIP | the stamp of every document inside it, and the name of the ZIP |
| Attachment download | the header and the audit only: the original stays byte-identical |
| Repository raw file | the header, the audit and the file name; the content stays as the repository holds it (the project's default marking, a file is no item) |
| Attachment thumbnail, diagram image (SVG) | the header (the SVG also a band); shown inline all the time, so no audit entry per view |

- **Audit**: `export.marked` with the actor, the export kind, the marking, the number of items and whether an item
  raised it above the project's default. Giving out an original attachment is audited the same way; a view shown inline all the time (thumbnail, diagram) is not.
- **Several projects in one file.** A BOM line, a structure-compare root (`PROJ:KEY`), a label or a link line of a
  document can name items of another project the reader may read. That project is stamped from its own model and
  items, and the file's stamp names every marked project: the header becomes
  `X-Ariadne-Marking: AAA=internal, BBB=strictly_confidential` (levels of different models are never ranked against
  each other), the band or page header reads "BBB: Strictly confidential; AAA: Internal" (the project standing highest
  in its own model first), and `export.marked` is written in **each** project the file holds items of. Every such
  entry follows the redaction of other projects (4.17): it records only what its own project contributed - the export
  kind, the project's own item count, its own marking and the actor - and names no other project, no composite marking
  and no file name, so a reader of one project never learns from its trail that another project is in the file or how
  it is marked. The exporting project's entry shows its own share only. Every export of such a file thus writes one
  entry per contributing project (small entries; only a reader of that project can export it). A line the reader cannot
  read is not in the file and marks and audits nothing.
- **Values that are no level** (a stored value the model does not know) count as the model's highest level, in SQL and
  in Python; an empty value is no marking. A document at a baseline or a date carries the higher of the shown values
  and the items' current values.
- **File names.** A name of plain ASCII is sent as `filename="..."`; any other name gets an ASCII fallback plus
  `filename*=UTF-8''...` (RFC 5987). The audit entry is written after the response has been built.
- **Limits.** Reports and medini sheets take the project's highest marking (a medini sheet that names a goal or action
  of another readable project, and a ReqIF export of a structure that reuses elements of another project, also carry
  that project's own marking and write its share into its trail). An archive import checks the new project's key like
  any other (2-16 letters and digits) and validates the model and
  stores it normalised. The guard test (`tests/test_marking_guard.py`, [chapter 5](05-architecture.md)) keeps every
  file-returning route in a registry, and calls the routes that can hold other projects' items with a structure that
  reaches into a second project, so a new export cannot leave without the marking.

