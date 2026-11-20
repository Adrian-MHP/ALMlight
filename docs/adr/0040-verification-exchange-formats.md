# ADR-0040 Verification exchange: format adapters around one model, an offline round trip with origin hashes

**Context.** Three things around test runs were missing, and each has a de-facto format that customers bring along.
(1) Testers execute away from the server — in a lab, on a plane, on a machine without access — and test-management
tools commonly answer with an Excel round trip: export the run, fill in the results, import the file again. The hazard
is not the parsing but a *stale* file that overwrites a result somebody entered online in the meantime. (2) Test
specifications are exchanged as spreadsheets with one row per test step, with the case columns on the first row of a
case; the generic item import ([ADR-0004](0004-configurable-metamodel.md) tables, `/import`) is "one row = one item" and
could not even read back its own export of a test case (the steps were flattened into one cell). (3) CI pipelines
produce more than JUnit XML: TestNG, NUnit (two generations), xUnit.net, VSTest TRX, Robot Framework `output.xml` and
Cucumber/behave JSON. Every file here comes from outside, so the readers are an attack surface: entity expansion,
element and zip bombs, spreadsheets that claim a million empty rows, text that a spreadsheet would evaluate as a
formula. The capability cannot be configuration ([ADR-0004](0004-configurable-metamodel.md)): a file layout is code.
Nothing in it is specific to one customer, so it belongs in the master.

**Decision.**

1. **Format adapters around one internal model.** Each CI format has a parser that produces a `ParsedReport` (cases
   with a result, a duration, a message and extra sources of an item key; properties; counts of what the format has
   that is not a test). One importer (`verification/ci_import.py`, the former JUnit import after its parsing step)
   matches, merges by severity, creates and completes the run and writes the audit entry. A new format is a parser,
   not a new importer. `POST /test-runs/import-ci` detects the format from the content (or checks the one named and
   refuses a contradiction); `import-junit` stays as it was, byte for byte, and is the same importer with the JUnit
   parser. `import-ci` defaults to `dry_run=false` because it is the call a pipeline makes with a token and
   `import-junit` already created at once; interactive callers preview with `dry_run=true`, which writes nothing.
2. **The offline round trip goes back into the same run.** `POST /test-runs/{run}/import-results` reads the run's own
   Excel, CSV or JSON export; rows are matched by **test case key**, which the tester sees and which survives sorting,
   copying and CSV (no hidden record id). Results are written through `service.set_result`, the one writer of results,
   so frozen runs, pinned versions, step validation, defect type and audit hold exactly as in the UI. The importing user
   is always the executor and the time is the import time; the file cannot name another tester or an execution time.
3. **Origin hashes and a three-way compare.** The export carries eight hex digits per input field and record (in a
   hidden sheet `_ariadne`, in an `origin` object in JSON). Per field the import compares file, origin and database: a
   field the tester did not touch is ignored, a field the tester changed and nobody else changed is updated, a field
   both changed to different values is a **conflict** and the whole row stays untouched unless `overwrite=true`. CSV and
   hand-made files have no origin and fall back to a two-way compare. A conflict is evidence protection, not an
   error, and never blocks; errors are all-or-nothing (`skip_invalid=true` applies the valid rows). Preview and apply
   run the same planning function, apply under the run's lock. The hashes only decide "conflict or update" and never
   authorise anything: a forged file can do nothing the importing user could not do through `PATCH records/{id}`, which
   is why `overwrite` needs only the contributor role.
4. **Test-case exchange through the generic import seam.** `verification/case_exchange.py` owns the layout (one row per
   step, `key` repeated on every row of a case, step columns only when the model binds a steps field) and turns it
   into *logical rows*, one per case. `io/tabular.py` gets a seam `import_rows` extracted from the existing loop and
   keeps all semantics: update by key through `update_item` (lifecycle, change control, suspect links, versions, audit),
   create through `create_item`, one savepoint, all or nothing. A frozen or change-controlled case is a row error and
   is never bypassed. Types, steps field and custom columns come from the model (`semantics.test_case_types`,
   `test_steps_field`); no parallel table ([ADR-0023](0023-backbone-features-on-the-generic-model.md)). JSON
   (`ariadne-test-cases/1`) differs on purpose: an absent key leaves a field alone and an explicit `null` or
   `"steps": []` clears it. The generic item export keeps a single cell for steps but writes numbered lines; a `steps`
   cell is ignored on import with a warning instead of failing the file.
5. **Hardened parsing, one set of limits.** All XML formats go through one parser (defusedxml, entities and external
   references forbidden) with caps on elements (500 000) and depth (100); JSON refuses `NaN` and `Infinity`, and a CI result file may hold
   at most 1 000 000 objects and arrays; workbooks are checked before openpyxl sees them (parts, uncompressed size, compression
   ratio, `DOCTYPE`), read-only with cached values (formulas are never evaluated), and a sheet counts as finished after
   1000 empty rows. A file is at most 20 MB; per-field limits are refused, never cut. The limits live in one module
   (`verification/limits.py`). Exports escape text that starts with `= + - @`, a tab or a carriage return, and the
   import undoes exactly that, so `export(import(x)) == x`.
6. **The PDF run report** (`GET /test-runs/{run}/export.pdf`) is written from the same export model as Excel and JSON,
   so the formats cannot disagree.
7. **No schema change, no migration.** Everything fits `test_records`, items and the audit trail. The audit trail gets
   one summary entry per import (`testrun.results_imported` with the file's sha256, `testrun.imported` with the format)
   next to the per-record entries of the normal writers; they were kept after measuring (below).

**Alternatives.**

- *A hidden record id as the match key of the offline file* (rejected: it does not survive copying a row, sorting by
  another tool or a CSV round trip, and the tester sees only the key).
- *Last writer wins, or "refuse the whole file if anything changed since the export"* (rejected: the first loses
  results, the second makes every long offline session unimportable; per field and per row is what testers expect).
- *Sheet protection on the export* (rejected: it blocks sorting and filtering, and the import reads only known columns
  anyway).
- *Trusting `executed_by` and `executed_at` columns of the file* (rejected for now: it lets a file attribute evidence to
  somebody else; deferred).
- *A multi-row layout inside the generic importer, or a second importer for test cases* (rejected: the first puts
  test-specific grouping into a generic importer, the second duplicates the item-writing rules; a parser in front of
  the shared seam keeps one item writer).
- *One importer per CI format* (rejected: matching, merging, properties, completion and audit would exist six times).
- *Formats bound to one tool* (Xray, Zephyr or TestRail result files) and *Allure* (a directory of JSON files), *TAP*
  (no stable test identity): not built; they belong to connectors ([ADR-0032](0032-connector-framework.md)) or have a
  JUnit reporter.
- *Reading the generic steps cell back* (rejected: parsing `action → expected` out of free text is guesswork; the
  exchange file carries real steps).

**Consequences.** + A tester can work offline and a stale file cannot silently overwrite online evidence. + Test
specifications round trip with their steps through Excel, CSV and JSON, and the generic export of a project that has
test cases imports again. + Eight CI formats arrive through one importer; the existing JUnit tests are the
contract the cut-over had to meet unchanged. + One set of limits and one hardened reader for everything that comes from outside; the generic item
import benefits from the workbook checks, the encoding fallback (UTF-8, else cp1252) and real file row numbers.
+ No migration. − Origin hashes only help for Excel and JSON exports; a CSV is compared two-way, where an untouched
`not_run` over a result entered online counts as a conflict. − A conflicting row is held back as a whole, not field by
field. − Blank cells never clear anything, so a comment, a duration or a defect cannot be removed by file. − A record's
steps are compared as one field. − Per-record audit entries make a large import slower: measured with the hash chain
verified afterwards, 1000 rows take 0.2–0.3 s to preview and 2.2–3.0 s to apply, the maximum of 5000 rows takes 0.8 s and
10.6 s. − Uploads of these three kinds have a fixed limit of 20 MB and are not rate limited (login is the only
rate-limited endpoint); behind a proxy with a shorter request timeout very large files can still fail there.

**Deferred.**

- Clearing a comment, duration or defect by file (and a "clear" marker in the CSV layout).
- `executed_by` and `executed_at` columns of the file: the importing user is the executor, and a different tester is
  not supported.
- Creating defects during an import, and adding test cases to a run through the results file (`unknown_case`).
- Test-case export as of a baseline, an export entry on the document view, Word or ReqIF test-specification exchange,
  renaming, moving or deleting cases by file, importing step definitions from a run export's Steps sheet.
- More CI formats: Cucumber message NDJSON, JUnit 5 Open Test Reporting, Allure, TAP, Xray/Zephyr/TestRail files;
  hooks (`before`/`after`) as results; TestNG `testng-failed.xml`; data-driven TRX `InnerResults` as separate cases;
  zipped result archives.
- Sheet protection, `.xls` and `.ods`.
- Rate limiting of uploads.
- A public `pdf_fonts()` in the document export (the report borrows two private names), and PDF charts, templates and
  signatures.
