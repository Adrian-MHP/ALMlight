# ADR-0049 ERP handover is a file export with a mapping; the ERP's numbers come back as external references

**Context.** Customers keep their ERP. What the ERP needs from engineering is the released part master, the bill of
materials of the structure it will build (the engineering or the manufacturing view, ADR-0047) and the routing; what
engineering needs back is the ERP's material number. Every ERP and every customer wants a different layout, and
"who owns the number" - the PLM or the ERP - differs between installations. The connector framework (ADR-0032) is
built for tools whose objects are imported; this one is mostly an export.

**Decision.**
1. The handover is **files**, not an interface: `materials`, `bom` and, where the model has operations, `routing` as
   CSV in a zip (or one workbook), with a manifest (counts, delta, columns, a SHA-256 per file). Any ERP's load
   programme reads files; a live interface would be built per ERP.
2. The layout is **data**: a preset (generic, SAP-like) plus per-column overrides, every column naming a source (item
   attribute, item field, line attribute, constant). A mapping is validated before anything is read. A preset is a
   starting layout, never claimed as a certified interface.
3. The **ERP owns the number**. It comes back as an `ExternalRef` (system `erp`, kind `material`) of the item - not as
   a field and not as a new version - so a released item stays released and nothing is revised for a number. The next
   export uses the number as the material key; the Ariadne key stays in every file. A file with one bad row is refused
   as a whole (unknown key and key of another project give one answer).
4. A handover carries **released items only** unless the caller says otherwise, in which case the manifest flags them.
5. **Routing is a semantic binding** (`operation_type`, `operation_link`, four field keys), off where the model does
   not bind it; the shipped Systems Engineering template binds an *Operation* type and a *has operation* link.
6. A **delta** is computed from the baseline's own snapshot (versions and links), not from a log of edits; a baseline of
   a structure holds no operations, so the routing of such a delta is complete.

**Consequences.** + No migration: a handover is a read of the structure plus an audit entry; numbers use the external
reference table that connectors already use. + A new ERP needs a mapping, not code. - A file is not a transaction: the
ERP's acknowledgement is the numbers file the user brings back. - ERP numbers are unique per project in Ariadne, not
across projects. - Alternative and variant BOMs of an ERP, plant data and live interfaces are out of scope.

**Addendum (hardening after review).**
- *Routing follows the manufacturing item's lifecycle.* `has_operation` keeps `editable_on_frozen_source: true`, like
  `assembled_from`: the lines and operations of a manufacturing structure are changed under the manufacturing item's
  own lifecycle, and an engineering release does not freeze them. The change is audited and shows in the ERP delta. A
  model that wants change-order control over its routing sets the flag to false on the link type.
- *The baseline is walked once per item.* A shared subassembly has many paths and a line is unique by its link id, so
  the walk is iterative with a visited set and refuses at the same row cap as the live structure; the output is
  unchanged (apart from a cycle, where the closing line is left out).
- *A number belongs to one item - and the database does not say so.* The numbers import runs under a project advisory
  lock and compares case-insensitively, the export refuses a structure with a shared number, and the audit entry names
  the imported file by its SHA-256. A unique index was not added: it would have to be a
  partial index on one system and kind in a table that all connectors share, and its migration would fail on an
  installation that already holds a duplicate; the lock and the export check were chosen instead.
- *Repeatable bytes.* The workbook gets fixed zip dates and document properties like the zip; only `generated_at`
  differs between two runs.
