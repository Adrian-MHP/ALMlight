# ADR-0038 Rating matrices, scored options and template categories

**Context.** Risk and safety methods rate by looking a value up in a table: a risk value from impact and
feasibility, a required integrity level from a chain of classes, an assurance level from an impact level and an
attack vector. [ADR-0022](0022-computed-fields-and-template-updates.md) gave the model `formula`
(arithmetic) and `classify` (bands of one number) and named the gap: no lookup of two ratings in a table. Without
it such a rating is typed in by hand and goes stale, or a customer asks for scripting. Two smaller gaps sit next to
it: a rating that is a sum or a maximum of several ratings (an attack potential from five factors, an overall impact
as the maximum of four categories) has to be entered as raw integers although the people thinking in options such as
"up to one week", and the project picker is a flat list, so a family of templates for one area cannot be found.

**Decision.** Three small, data-driven additions to the information model; no schema change and no Alembic
migration (the model is JSON in `projects.config`, every new key has a default, stored models validate unchanged).

- **`matrix` computed field.** A third computed kind, on an `enum` field: `{rows, cols, table, after}`, where `rows`
  and `cols` name two **enum** fields of the same item type and `table[row option][column option]` is an option of the
  field itself. Axes are enum fields only: a number becomes an enum first with the existing `classify` (chaining), so
  there are no bands inside the matrix, every intermediate rating is a visible and queryable field, and a table of
  more dimensions is a chain of two-dimensional ones. The table is a nested object keyed by option keys, never a list
  of lists, because a list silently misaligns when somebody reorders options. Tables are **complete**: every row
  option times every column option has a result, so "not applicable" is an explicit result option; unknown keys are
  refused; at most 20 options per axis and 400 cells. A computed axis must be defined **before** the matrix field
  (evaluation is in definition order), which also rules out cycles. The model is validated when it is saved (project
  configuration, template updates, project creation), with messages that name the field and the missing cells.
  Evaluation sits next to `formula` and `classify` in `apply_computed`: a deterministic lookup, no expression
  evaluation, no value when an input is missing or an option no longer exists, client input ignored, recalculated on
  every save. Existing items are not recalculated when the model changes (as for `formula`/`classify`).
- **Scored enum options.** An enum option may carry `value`. A `formula` that reads such a field computes with the
  option's score; it may do so only when every option has one. The stored value stays the option key; a missing input
  gives an empty result, so a missing factor shows "not rated" instead of a wrong number.
- **Template category.** `ProjectTemplate.category` (`general` by default, `safety_security`) and `standards` (free
  labels, at most 8). `GET /templates` returns the templates in the request's language, general first, and the picker
  groups by category. Adding a category later is one literal and one UI label. The category is a label for choosing a
  template; it switches nothing on in the engine.
- **Rating matrices page.** Every `matrix` field is one heat map, discovered from the model (no `semantics` key, in
  contrast to [ADR-0036](0036-function-orientation-as-views.md)): `GET /projects/{k}/matrices[/{type}/{field}]`
  counts the project's own items per cell from the stored inputs and the table, read-only, no table, no audit entry,
  viewer role. `after` names the matrix field that shows the state after treatment. The page is offered when the
  model has a matrix field and can be hidden (`hidden_pages: [matrices]`). Settings shows the tables read-only.
- **Enum sort.** Enum fields sort by the order of their options (nulls last), not by the key text; classification and
  matrix results are enums, so "low < medium < high" needs it.

**Alternatives.** *A list-of-lists table* (rejected: misaligns on reorder). *Bands inside the matrix* (rejected: two
syntaxes for one thing, hides the intermediate rating, no N-dimensional chain). *Scripting or an expression language
with conditionals* (rejected: the safety argument of ADR-0022, and a table is easier to review than code).
*Roll-ups from other items* (the impact of a damage scenario read from the linked item): items are immutable
versions ([ADR-0003](0003-immutable-item-versions.md)), computing from other items would need a cross-item
mechanism with its own staleness rules; ratings that cross item types are copied as inputs and guarded by suspect
links, a read-only consistency view is the follow-up. *Per-standard hard-wired modules* (rejected: every customer
using a different calibration of the same method would be a code change; the master stays one codebase).

**Consequences.** + One engine feature covers risk matrices, integrity-level tables and security assurance levels;
tables are data, validated, chainable, exportable with the model. + Safety and security templates become
configuration ([ADR-0004](0004-configurable-metamodel.md)). − Copies instead of cross-item reads, kept honest
by suspect links. − No visual table editor (JSON edit and a read-only grid). − A rating is stale until the item is
saved again after a model change; the matrices page reports the count. − Ordering of old `formula`/`classify`
fields is still not checked (existing stored models could be refused); a hardening for later.
