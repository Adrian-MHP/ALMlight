# ADR-0042 Regression across runs and releases: result history, a selection from earlier runs, assignment to several runs and a release roll-up

**Context.** A regression test is the question "what failed last time, and does it pass now?" Until 0.12 a test run
could be filled from keys, a specification or a query ([ADR-0037](0037-test-run-selection-pinning-and-templates.md)),
but not from the outcome of earlier runs: whoever wanted to re-test what failed in release 2.0 copied case keys by
hand. A test case showed its result only inside one run, the same cases could be put into one run at a time only, and a
release showed its tasks and requirements as progress but not whether the tests planned into it were passing. The
building blocks were all there — a case may sit in many runs (one record per run and case), releases form a tree
(`part_of`), a run is planned into a release (`planned_in`), and the rule for "the result that counts" is
defined once (ADR-0037 decision 7) — so the gap was in the engine, not in the data model. The feature must also hold to
[ADR-0023](0023-backbone-features-on-the-generic-model.md) (no parallel test model) and to
[ADR-0041](0041-cross-project-links-are-redacted-for-readers-without-access.md) (a reader sees only what their own
access allows), because a release may have runs and test cases of other projects planned into it.

**Decision.**

1. **A fourth selection source, `run`; a selection stays an action.** This extends ADR-0037 decision 1. The source
   names earlier runs of the project (`runs`, at most 50) *or* a release (`release`, with its sub-releases unless
   `subreleases` is false), and a result filter (`results`). `results` is a closed list (`passed`, `failed`,
   `blocked`, `skipped`, `not_run`); an empty list means every case of those runs. The shape is refused before
   anything is read: a `run` object with another source, a `run` source without it, both or neither of `runs` and
   `release`, and a run as its own source. Of a release, the run being filled is left out silently. Runs of another
   project are never sources — they hold other projects' cases — so a key of one is "not found". There is still no
   stored mode: the result is a snapshot of records, exactly like a selection from a query.
2. **No schema change.** `test_records.source` is `String(16)` with a server default; there is no CHECK constraint
   and no PostgreSQL enum on it in any migration, and `SOURCES` is a Python tuple checked in `service.new_record`.
   `"run"` fits, and no Alembic migration is added. The provenance of one record reuses the existing, indexed
   `source_item_id` (a foreign key to `items`, `ON DELETE SET NULL`): for `document` and `baseline` it is the
   specification, for `run` the earlier run that holds the deciding record. To keep a run from being printed as a
   "specification", the record view emits `document` only for the first two and a separate `origin` for the third.
3. **One counting rule, used by every reader.** "The result that counts for a case" is
   `service.pick_latest` (the newest executed record on the case's current version, else the newest executed one)
   followed by `service.test_case_status` (`failed` — which folds in `blocked` — over `retest` over `not_run` — which
   folds in `skipped` — over `passed`). The selection from earlier runs and the release roll-up both call these two
   functions and nothing else; the history lists every record and counts nothing of its own. A first version of the
   selection carried a local ranking of results that ignored the case's version and counted `skipped` as executed; code
   review found it and it was removed. This is recorded as a decision because it is the likeliest thing to break
   again: a second implementation of the rule makes the selection, the roll-up and the requirement's verification
   status disagree about the same case. Any change of the rule belongs to ADR-0037 decision 7 and to those two
   functions only.
4. **Cases enter a regression run at head and unpinned.** A selected case is added at its *current* version with
   `source = "run"`; the earlier record's pin and its tested version are deliberately not inherited, because a
   regression tests what the case says now. `pin` freezes the head, as for every source. A case that is obsolete or
   deleted is skipped as everywhere else, and one already in the run is left alone.
5. **`results` filters the raw recorded verdict; the roll-up reports a derived status.** The case is judged by its
   deciding record (rule 3) and kept when that record's recorded result is in `results`. The one exception is
   `not_run`, which also reaches a case whose deciding result is `skipped`, as in every other view. A case that passed
   on an older version and has changed since is therefore selected by `results: ["passed"]` — its record says
   `passed` — while the roll-up reads the same case as `retest`. The two answer different questions ("what was the
   verdict recorded" and "is the case verified as it stands"); the guide says so, the status vocabulary of the
   roll-up is the one of a requirement's verification status.
6. **Assignment to several runs is a report, not a transaction.** `POST …/test-runs/assign` takes up to 20 runs and
   one selection of any source. The request fails as a whole (404 or 422, nothing written) for what would fail
   identically for every run: an unknown or foreign run, test case, document, query or a misused `run` source. What
   differs per run is its state — completed or aborted (423), full, changed concurrently — and is reported per run as
   `refused` with the error, the other runs are filled. Each run is all-or-nothing in its own savepoint, as in the
   bulk edit; a refused run leaves no record, audit entry or live event. Runs are processed in ascending id order so
   concurrent callers take the row locks in one order. A dry run (the default) writes nothing and reports every
   refusal an apply would meet, which is how a caller gets atomicity; there is no `atomic` flag. The audit has the
   usual `testrun.cases_added` per run and one `testrun.cases_assigned` for the call. The expensive part of the source
   is resolved once per call, not once per run.
7. **A test case's history is a read model over `test_records`.** `GET …/items/{key}/test-history` lists every
   record of the case in the live runs of its own project, newest first, with the run, the release(s) it is planned
   into, the version executed, the tester and the defect; `summary` counts by recorded result and ignores the
   `result` filter and the paging, so the result chips of a screen stay put. A run of another project cannot appear
   (every writer is project-scoped and the query filters again). No table, no stored result.
8. **The release roll-up is computed on request, on the plan detail only.** `GET …/plans/{key}` adds a
   `verification` block over the release and every plan below it; the plan list and the timeline do not, because they
   call `plan_of` once per plan. The universe is the test cases planned into the scope plus the cases that have a
   record in a run planned into it; the result of a case is rule 3 applied *within the runs planned into the scope*,
   so a case that passed in an unplanned run is not verified for the release. The block is absent, not
   `{"enabled": false}`, where the model has no test run type or `planned_in` cannot take a run or a test case. Items
   are classified with the model of their own project (ADR-0041 decision 5). No new `Semantics` field is needed.
9. **Redaction (ADR-0041).** A test case planned into the scope that the reader cannot read counts as *not run* and
   still counts in `cases.total`; a run of a project the reader cannot read contributes no cases (they are
   unknowable); both are only counted, in `hidden.cases` and `hidden.runs`, and the block never names the project.
   `status` is never `passed` while anything is hidden. In the history, the release a run is planned into is the only
   far end that can lie in another project; for a reader without access it is `{"project": KEY, "redacted": true}`,
   while the row, `total` and `summary` stay the same. Both readers take `viewer` as a required keyword argument and
   are in the signature test of ADR-0041 decision 2. The roll-up deliberately differs from the existing *progress*
   figure of a plan, which drops what the reader cannot see: a figure that is never greener than the truth is worth
   more here than one that matches the visible list.
10. **Limits.** At most 100 source runs when the runs come from a release (a release with more is refused), 50 when
    they are named; at most 20 target runs per assignment; at most 5000 test cases in one run (the existing limit,
    now checked per run in an assignment); a history page of at most 500 records (100 by default); the candidates of a
    `run` selection are cut at `MAX_QUERY` (5000) with `truncated` set, as for a query. The roll-up reads two records
    per case at most, as narrow columns, and caps its per-run rows at 100 and the failing list at 50 (with the full
    count). Step results and comments are never loaded.

**Consequences.** + A regression run is built from "what failed in 2.0" in one step, with no new table and no
migration; the earlier run stays the provenance of each record. + One rule for "the result that counts" across the
requirement status, the selection and the roll-up. + A release shows whether the tests planned into it pass, and a
test case shows its whole history. + Several runs are filled in one action without losing the good ones to a closed
one. − The selection is still a snapshot: there is no standing rule, no automatic "add what is missing" and no rule for
the new source on a run template, so the re-selection gap of the feature catalogue is only partly closed. − The
roll-up is opt-in on the plan detail only; the list, the timeline and the dashboards do not show it, and a tree with
very many records pays one read per plan detail. − Its figure is a different question from the plan's progress, and
`cases.total` is **not literally identical for every reader**: a reader who can see a run also sees the cases that
appear only through that run's records, while a reader who cannot sees neither. This is by design and discloses
nothing — a hidden case or run only ever adds to `not_run` and to the `hidden` counters, and never to a result. −
The release scope is the runs *planned into* it, so work executed in an unplanned run does not count for the release:
that is planning discipline, not a bug. − A roll-up of an old release reads `retest` once its cases have changed
(coverage is on current versions, ADR-0037). − Obsolete cases are not excluded from the roll-up, and there is no
verification "as of a baseline". − `results` filters the raw verdict while the roll-up reports a derived status, so
the same case can be selected as `passed` and counted as `retest`. − The test export gained a `source_run` column,
appended at the end rather than beside `specification`, so that readers that address columns by position keep working;
the record view and the run summary gained an `origin` field next to `document`. − Run kind, build, environment and
variant are read by their literal field keys, as in the run metrics; a customer who renames them needs a binding.
