# ADR-0050 Marking is labelling, not access control

**Context.** Information security management (ISO/IEC 27001 Annex A 5.13, TISAX and similar assessments) asks that
information is *labelled* with its classification and that the label travels with the information. Customers want a
project to say "confidential" on every page and on every file that leaves it, and want to know afterwards who handed
out marked content. What they must not be led to believe is that a label protects anything: access in Ariadne is
decided by roles (docs/04 section 4.17), and a label that looked like protection would be worse than none.

**Decision.**
1. **Labelling only.** A marking changes nobody's access. The UI says so wherever the marking is set ("Kennzeichnung,
   keine Zugriffskontrolle"). Access control stays with roles and project membership.
2. **The levels are template data** (`markings: [{key, label, color, text?}]`, lowest first, at most 10, colour from a
   fixed palette), so a customer names its own levels. The shipped Systems Engineering template carries four generic
   ones (public, internal, confidential, strictly confidential) and **binds nothing**: no project default and no item
   field. Nothing is stamped until a manager sets a marking, and an existing project exports exactly as before.
3. **Project default + optional item value.** `projects.marking` (nullable, NULL = unmarked) is the default; an item
   carries its own marking in an ordinary enum field bound by `semantics.marking_field` (no table for it, ADR-0023).
   The **effective marking of a file is the highest of the project default and the markings of the items in it**, in
   the order of the model's levels: computed in SQL over that order (one aggregate per 5000 ids, never a row per
   item). A document snapshot (a baseline, a point in time, a collection) shows older values, but the file is given
   out *now*: it carries the **maximum of the values it shows and the items' current values**, so an item marked up
   since the baseline is never handed out under the old, lower marking.
4. **A level in use cannot leave the model**: the project default, any item's value and any older version's value
   block its removal (409), as an item type in use does.
5. **Every exporter stamps what its format allows, and none writes into data it must read back**: the response header
   `X-Ariadne-Marking` (the level's key) and a file-name prefix for every file; page header and footer and document
   properties in PDF, Word and workbooks; a manifest entry in archives, ERP handovers and JSON; a header comment in
   ReqIF and XMI; a band on labels and diagrams. A CSV carries it in name and header only, never in a row. Attachments
   stay byte-identical evidence: header and audit, no new name.
6. **Giving out marked content is audited**: `export.marked` (actor, export kind, marking, item count) is written when
   a marking applies and never otherwise. Changing the project marking is `project.marking_changed`. A view that is
   shown inline all the time (diagram image, thumbnail) carries the header but writes no entry per request.
7. **A guard test enumerates every route of the application that returns a file** (return type, attachment header or an
   export-like path), requires each to be in an explicit registry, and calls every registered export on a marked
   project to find the header. A new export that nobody registered, or one that forgets the marking, fails the build.
8. **An archive import keeps the project's marking**; a level the model does not know is dropped on import. The
   imported model is validated by the parser of `PUT /config` and stored normalised (defaults filled in), so a file
   whose levels lack a colour cannot break the project list. **Anything that is stored but is no level of the model
   fails closed**: a project default or an item value (any non-empty value that is not a known level, in SQL and in
   Python alike) counts as the model's highest level and is stamped with that level's own label - never with the stored
   text, which could reach a header or a file name. An empty value is no marking.
9. **A file that holds items of several projects is stamped from each project's own model and items, and audited in
   each of them.** A structure can reach into another project (a BOM line, a compare root `PROJ:KEY`, a label, a link
   line in a document), and the file then holds that project's keys, titles and fields. Levels of different models
   cannot be ranked against each other (`internal` of one model may stand above `confidential` of another), so
   nothing is averaged or lowered: the file's stamp **names every marked project with its level** - the header
   `X-Ariadne-Marking: AAA=internal, BBB=strictly_confidential`, the band or page header "BBB: Strictly confidential;
   AAA: Internal" with the project that stands highest in its *own* model first (so a shortened band shows it), the
   colour and the file-name prefix of that project. Only when the exporting project alone is marked is the stamp the
   plain level key, as before. The exporting project always counts with its default. `export.marked` is written in the
   exporting project and in **every other project whose items the file holds**, also when that project is itself
   unmarked, so its managers see that its content left. **Each entry follows ADR-0041**: it records only its own
   project's share (kind, item count, the project's own marking, actor) and its summary is built from those; it names
   no other project, no composite marking, no file name (the prefix carries the level of whichever project stands
   highest) and no exporting project (no `via`). Dropping these fields, rather than keeping a reference to the other
   project that the audit redaction would hide, keeps the entry readable by everyone who reads its project and needs no
   redaction at all. A line or a project the reader cannot read is not in the file and is not counted, nor audited.

**Consequences.** + One nullable column and no table; configuration, not code, names the levels. + The audit trail
answers "who exported what, marked how". + A forgotten exporter is a failing test, not a leak found later. - A label
is not protection: a member who may export can still export a "strictly confidential" project, the file is stamped and the export is
audited. - An export of a filtered list is marked by the items it holds; a report or a medini sheet, which aggregate or
join, by the project's highest marking. - The effective marking of exports that do not name their items (reports) can be
higher than strictly needed: safe, and visible. - Every export of a file with content of several projects writes one entry per contributing project: accepted,
because only a reader of that project can export it and the entries are small. - A composite stamp is longer than a plain level; it is the price of not
pretending that two models' levels are comparable. - Taking the project lock (`FOR NO KEY UPDATE`, the row is reloaded under it, so a change that waited decides on what the
first one committed) in the two
manager actions that change the model or the marking makes them run one after the other; an item edit does not take
it, so a value written in the same instant a level is removed can still slip through (the next export of such an item
stamps it as the highest level, by 8).
- (Limits by design.) **A customer's own Word template that leaves out `{{marking}}`** keeps only the document property
  *category*: the layout is the customer's, and the server does not rewrite it. The header, the file-name prefix and the
  audit entry are there regardless. **Webhooks, e-mails, model (assistant) calls and JSON responses carry no marking**:
  they are not files handed out, they are the API's own traffic to people and systems that hold a role in the project;
  a marking labels what leaves as a document. A system that must label those has the `marking` field of
  `GET /projects/{k}` and the items' marking field to do it itself.
