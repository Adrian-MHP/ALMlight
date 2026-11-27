# ADR-0041 Cross-project links are redacted for readers without access, and a change order stays inside its project

**Context.** A link may lead to an item of another project (`target: "PLAT:SE-4"`, [ADR-0005](0005-typed-links-suspect.md));
creating it needs the viewer role there. Until 0.12.0 nothing asked who was *reading* the link: the link list, the
verification and coverage status, impact analysis, suspects, the structure tree, the BOM, plans, the history and audit
views, document and item exports, ReqIF, the medini export, guard messages, the live channel, notifications and the
assistant all returned key, title, state, fields or results of the other end to anybody who could read the home
project, although that person may have no access to the other one. Roll-ups leaked too: a requirement was reported
verified on a test result the reader could not see. Separately, a change order released or obsoleted the items it
affects using *its own* project's workflow, also for an item of another project in which the person who closed the order
holds no role.

The options for the first problem were to refuse a link into a project the *reader* may not see (it would make the
link's visibility depend on who looks and break counts and coverage), to hide the link altogether (suspect and coverage
numbers would silently change per reader), or to keep the link and hide only what is at its far end.

**Decision.**

1. **The link stays, its far end is redacted.** A reader who cannot read the other project (same rules as
   `get_project`: member, administrator, or a project open to every signed-in user) gets `{"project": KEY, "redacted":
   true}` where the item would be, in every structured answer. Link type, direction, suspect flag and the counts stay
   honest. Where a flat list of keys has no room for a marker (CSV and Excel link columns, ReqIF, document link lines)
   the link is left out. Roll-ups never read what is hidden: a hidden test case counts as *not run*, a hidden planned
   item is not progress, a hidden contained item blocks a guard without its state being named. Texts about it say "an
   item in project X" in one wording, with a German translation.
2. **One rule, implemented once.** `projects/access.py` offers `readable_project_ids`, `may_read`, `readable_pairs`
   (many people, one query) and `redacted_label`. The set is computed once per session and user and is dropped whenever
   a membership, a project or a user is flushed and on rollback, so a change in the same transaction is seen at once. A
   disabled or missing user reads nothing (fail closed). Every service function that returns the far end of a link takes
   the reader as a required keyword argument `viewer`; the internal `SYSTEM_READER` is used only for computations nobody
   is shown (auto-close guards, the keys of a test-run selection). A test fails if one of these signatures regains a
   default.
3. **Export and import stay a round trip.** A readable cross-project target is written `PROJ:KEY`; the generic and the
   test-case import resolve it by the rule of `POST /links` (a project the importer cannot read is "not found", a bare
   key never means another project's item). The medini HARA and FMEA export writes the marker `PROJ:(hidden)` for a
   hidden goal or action, which the import skips and reports, so editing and re-importing leaves hidden goals and their
   links as they are. The marker search is linear.
4. **A change order never moves another project's items.** `release_affected_items` releases or obsoletes only items of
   the order's own project. An affected item of another project is not transitioned, not checked by the guards and not a
   blocker; the transition response lists it (`left_to_their_projects`, "Release it in its own project") and the audit
   records `item.release_left`. Its states, roles and approvals are that project's.
5. **Verification reads a test case's results from its own project.** A cross-project test case counts with the results
   of its own project's runs; the variant of the home project is not applied there, because variant keys are per project.

**Consequences.** + A person sees exactly what their own access allows, in the UI, the API, exports, notifications and
through the assistant; the rule is testable in one place. + A change order cannot be used to change states in a project
its closer has no role in. − A reader of the home project can still tell that a link exists, into which project, and
that it counts; the existence of the link is the price for honest counts. − Impact analysis still walks through a hidden
item, so an item of the reader's own project that is reachable only through it appears. − Webhook payloads of a
project's integrations keep the keys of both link ends: they go to endpoints a project manager configured, not to a
reader of the API. − A cross-project item that must be released with a change order needs a release in its own project.
