# ADR-0045 Conditions on the far end of a link, and report filters in the query language

**Context.** The query engine (ADR-0026) tested a link only for existence or for named targets. Questions such as
"requirements whose tests failed", "elements realising a function of class X" or "system requirements without an
approved derived requirement that has a ready test" need conditions on the item at the other end of the link. Reports
counted items by a fixed set of filters and could neither use the query language nor add up a number (cost, mass).
Cross-project links exist (ADR-0041): an item may be linked to an item of a project the reader cannot see.

**Decision.**
- A link condition may carry a nested query: `link.<type>.<out|in>:{ … }` in the query language, `{"field":
  "link.<type>.<dir>", "op": "match", "match": [conditions]}` in the structured form (the same nodes, so saved views,
  boards and bulk edit round-trip; `/query/parse` and `/query/format` convert). It is true when a live link of that
  type leads to **one** item that satisfies all nested conditions.
- SQL is a correlated `EXISTS` over the link table and an alias of the item table; the condition builders take the
  item entity from the context (`Context.ent`), so every existing field condition works on the far end unchanged.
  Negation is the plain negation of the `EXISTS`: an item without any such link is included.
- Nesting is limited to **two levels** of link conditions (depth 3 is a 422); the total number of conditions stays
  limited to 40. The parser as a whole is bounded: 4,000 characters, 8 levels of parentheses, `NOT` and braces together,
  8 levels of JSON groups; anything beyond is a 422 (before, deep parentheses ended in a recursion error). Unknown fields and link types are refused wherever they stand, by name.
- The far end must be an **item of the same project, not deleted**. A far end in another project never matches, and
  nothing about it can be inferred: the negation is true for it exactly as for an absent link. Matching on another
  project's data would turn the query into an oracle for items the reader may not see (ADR-0041); applying the
  reader's access to each far end would need a per-row access check inside the query. Existence conditions
  (`link.x.in:*`) keep counting such links, as they always did.
- Report widgets accept the query language in their item filter (`filter.ql`), evaluated through the item list's
  engine and project scope, so a KPI equals the list count. A KPI metric may be `sum` or `avg` of a number or integer
  field (`value_field`; other types are a 422, checked when the report is saved and previewed). Items without a value
  are left out and reported as `missing`; they are never a zero.

**Consequences.** + One engine for the list, saved views, boards, bulk edit, reports and the assistant's search; no new
table, no migration. + Sums of cost or mass follow the filter a user already knows. − A cross-project far end cannot
be queried (a later version could add it with a per-project access check, accepting the cost). − Nesting depth 2
bounds the SQL; deeper questions are answered by a report in two steps or by the BOM / where-used views. − A sum does
not convert units or currencies; the unit lives in the field label. − Braces are now punctuation of the query
language: a free word containing `{` or `}` is quoted.
