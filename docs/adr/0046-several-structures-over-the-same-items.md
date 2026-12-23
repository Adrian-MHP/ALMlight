# ADR-0046 Several structures over the same items: views, compare and accountability, derive by reference

**Context.** One product has more than one structure over the same items: the engineering structure, the
manufacturing structure, a service structure, "as analysed" and "as built". Until now the BOM walked every structural
link type together (`structural_link_types()`, read in about twenty places), so a second structural link type would
have mixed both structures in one tree, in every roll-up, in every release guard. The catalogue declared the
manufacturing BOM out of scope. Two things were missing that PLM systems have: telling two structures apart and
comparing them (Teamcenter BOM compare and the manufacturing accountability check; 3DEXPERIENCE EBOM ↔ MBOM
consistency), and starting a new structure from an existing one without copying any item.

**Decision.**
- **Views are configuration.** `semantics.bom_views: [{key, label, links}]` binds structure views to structural link
  types (ADR-0004, ADR-0023: no new table, no migration). A link type belongs to at most one view; only structural link
  types are accepted, checked when the model is saved. The first view is the default. A model without `bom_views` has one
  implicit view (`structure`) over every structural link type - the behaviour before this decision, so nothing changes
  for existing projects and templates.
- **Every reader of "the structure" decides, and the decision is written down** (docs/12, "Structure views"): the
  views the caller names (BOM, exports, roll-up, where-used, tree, move, creation, import, labels, compare, derive;
  default = the default view; where-used and tree without `view` = all views), the default view (the parent column of
  the item list, the reuse KPI, the default link type of an import) and all views (baselines, document snapshots,
  ReqIF, branching, the release guard `contained_items_released`, notifications, impact analysis, the `contained_in`
  condition, variants, functional views, derivation scopes). The rule behind it: a *gate* or a *propagation* must not
  become weaker or blinder because an item sits in another structure, so they follow all views; a *table that shows one
  structure* follows one.
- **Move and import per view.** A line moves within its view: the lines of the other views of the same item are not
  touched, and the item may have one parent per view (the "several parents" refusal applies inside a view). The
  structure import takes the view's link type (`view`, or `structure_link` inside it).
- **Compare is a read operation** (`modules/bom/compare.py`): the total quantity per matched item, rolled down the
  structure, with the match rule `identity`, `field:<key>` or `link:<type>`; categories matched / quantity differs / only
  left / only right / multiple; an `exclude` query for lines that need no counterpart. A line of an item the reader
  cannot read is counted as hidden and never matched (ADR-0041): a field match would otherwise be an oracle on the
  other project's part numbers. A root of another project the reader cannot read is "not found", like an unknown
  project. Compare does not write and does not audit.
- **Derive by reference** (`modules/bom/derive.py`): a new root item and new lines over the **same** items in the
  target view's link type; `copy` keeps the hierarchy, `flat` takes every leaf with its total quantity. The lines are
  made by the ordinary link service, so every line rule applies (allowed pair, frozen source, acyclic, attributes);
  the dry run is the default and writes nothing; an apply with a problem writes nothing at all. One audit entry names
  the derivation. Lines owned by an item of another project are not created (a line is owned by its source).
- **The catalogue boundary moves one step.** "Manufacturing BOM, bill of process: —" becomes "◐: the manufacturing
  **structure** as a view with an accountability check". The **bill of process** (operations, work centres, resources,
  work instructions, routing) and MES stay out: they are a different data model (process plans with times and
  resources), not a structure of parts, and the master serves SMEs engineering backbones, not shop-floor execution.
- The shipped Systems Engineering template carries the example: a link type `assembled_from` (same line attributes as
  `contains`, editable on a frozen source, because a manufacturing line is not a design change of the released element),
  an item type *Manufacturing assembly* (`MA`) and the views *Engineering* and *Manufacturing*. The safety and security
  family keeps its single structure.

**Consequences.** + Manufacturing and other structures are modelled in configuration; the compare doubles as the
accountability check, the as-analysed / as-designed comparison of two roots and an A/B comparison. + No migration, no
parallel table. + Existing projects behave exactly as before. − A structural link type that no view claims is outside
every BOM view (it still counts wherever "all views" applies); an operation without a named view works on the default
view and on those unclaimed types. − Quantities are compared as numbers; units are not converted, a different unit is
reported as a difference. − A second structure on released engineering elements means lines owned by released items
(hence `editable_on_frozen_source` on that link type); a model that wants frozen elements frozen leaves the flag off and
`copy` reports the frozen parents as problems. − Compare walks both structures in memory (cap 20,000 lines per side);
a larger structure is refused rather than compared partially.

## Addendum: derive and compare through a link; lifecycle of manufacturing lines; overflow

**Why `assembled_from` is editable on a frozen source.** A line of the manufacturing structure belongs to the
manufacturing item, not to the engineering element it consumes. When the engineering element is released, adding or
changing a manufacturing line is not a design change and must not demand a new engineering version. The link type
therefore carries `editable_on_frozen_source: true`, and **the lifecycle of manufacturing lines is the one of the
manufacturing item that owns them** (the source of the link): the lines of a released manufacturing assembly are frozen
with it. `has_operation` (an operation below a manufacturing item) follows the same rule for the same reason: operations
and their lines follow the lifecycle of the manufacturing item, not of the engineering element they relate to. A model
that wants released engineering elements to stay closed to any further line sets the flag to false on its own link types;
derive then reports the frozen parents as problems instead of writing.

**Derive and compare through a link (generic).** Items of one structure often stand for items of another (a serial unit
for its catalogue item, a variant for its base item) by a non-structural link type of the model. Derive accepts
`map_through: {link, direction}` and replaces each item by the one it is linked to; compare accepts
`match=shared:<link>[:out|in]` and pairs two items that point to the same target. The rules are the ones of the other
match rules and of ADR-0041, and they refuse rather than guess: an item with several targets is a problem; a target in
another project or one the reader cannot read is skipped and counted, never named and never matched; unmapped items
are lifted to the nearest mapped ancestor (derive) or stay rows with a note (compare); equal targets under one parent
merge with summed quantities, and a unit mismatch is a problem. Only a non-structural link type is accepted - a
structural one is already a view. No new table, no migration; the master stays neutral: the link type is whatever the
model defines.

**Numbers that overflow.** A sum that is not finite (`1e308` twice) or an integer too large for a float must not give a
500. The roll-up marks the sum empty and incomplete, a row's total quantity is empty, exports leave the cell empty, and
compare and derive refuse a quantity they cannot add with a 422 that names the item.
