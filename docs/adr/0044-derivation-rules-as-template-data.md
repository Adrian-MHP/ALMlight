# ADR-0044 Derivation rules as template data, with an own apply path and `ExternalRef` provenance

**Context.** Teams reuse engineering knowledge — which functions a class of component realises, which requirements it
typically implies, which test skeleton a kind of requirement needs — but apply it by hand, which is slow and
inconsistent, and it matters most where a structure is analysed backwards (an analysis of an existing product, a parts list from a supplier, a legacy product without a
specification). The knowledge is specific to a team and product family; the machinery to apply it is not. The master
already has the building blocks: a configurable model as data ([ADR-0004](0004-configurable-metamodel.md)), a query
language ([ADR-0026](0026-structured-queries-and-query-language.md)), typed links owned by the source
([ADR-0005](0005-typed-links-suspect.md)), immutable versions ([ADR-0003](0003-immutable-item-versions.md)), and the
principle that software proposes and a person confirms ([ADR-0034](0034-ai-assistant-tools-and-confirmation.md)). The
connector import pipeline has a similar "identity, hash, conflict" idea, but it was built for foreign tools, is being
reworked, and its matching rule ("the text must agree") does not fit derived items.

**Decision.**

1. **The rules are data in the process template**, a top-level block `derivation_rules`. The structure (schema,
   duplicate keys, at most 50 rules) is part of the metamodel. A rule that names an unknown type, field or link, a link
   the link type does not allow, a placeholder outside `{key}`, `{title}`, `{field.<key>}` or has a bad `when` is
   refused with the rule's key in the message **when a shipped template is loaded or a manager adds or changes the
   rule**. A rule that was already in a project's model and is unchanged is *not* re-checked on a later save: a model
   may lose a field a rule names (an older project, a customer edit), and changing the model or taking over a
   template's additions must not fail because of that. Such a rule stays, is listed as `invalid` with its reasons and
   is not run (a run that names it is refused; a run over all rules skips it with a warning). There is no code in a rule: a small declarative
   language with a whitelist of placeholders, no expressions, no loops.
2. **Conditions reuse the query language.** `when` is parsed by `items/query.py` and evaluated in SQL restricted to
   the scope, so rule authors learn one syntax and the engine has one place where conditions are understood.
3. **Two steps, one shape.** Planning only reads: it resolves the scope (a root with everything below it along
   structural links, a key list, or a query, optionally stepping through a link type), evaluates the rules and returns
   exact proposals with a deterministic id (rule, entry, identity). Applying runs the *same* plan and writes it. A dry
   run therefore writes, audits and notifies nothing — not even inside a rolled-back savepoint. Proposals carry
   `source: "rule"` and an optional `model`, so a later source of proposals (a language model) feeds the same apply path
   and needs no second pipeline.
4. **An own, small apply path in `modules/derivation/`**, not an extension of the connector pipeline. It writes through
   the normal item and link services (versions of kind `derive` with a change note naming the rule, suspect marking,
   lifecycle and frozen rules, audit, notifications), in one savepoint, under a per-project advisory lock.
5. **Identity and provenance in `external_refs`** with system `derive`: the rule, the identity string, the sources with
   their versions, the hash of the rendered proposal, the version of the derived item at derivation time, who
   confirmed. No new table and no migration. Re-run semantics follow from that record: same hash → `unchanged`; changed
   proposal and the item's version is the recorded one → `update`; another version → `conflict` (never overwritten);
   frozen → reported; deleted by a person → not created again.
6. **Matching an existing item is explicit and never guessed.** An entry's `match: {field}` reuses exactly one existing
   item of the type with the same value (linked, never changed); two matches are `ambiguous` and nothing is written for
   that entry.
7. **Limits are part of the contract**: 50 rules, 20 entries per rule, 5,000 scope items, 2,000 item proposals,
   5,000 links and 20,000 evaluated entries per run (422 above), contributor role for preview and apply.
8. **An apply is bound to the preview.** Each proposal has a digest; the apply request carries the confirmed ids with
   their digests, the server rebuilds the plan, and anything that would write outside the confirmed set (or with another
   digest) is a 409 with nothing written — so `confirmed_by` never names a person for something they did not see.
   Links are validated while planning; the apply needs no savepoint per link.
9. **Template updates offer shipped rules additively**: rules the project lacks (by key), validated against the model
   the takeover leads to; a rule the project has is never replaced.

**Consequences.**

- The knowledge a team builds up lives in the model, is versioned with it and travels with a template; the engine stays
  generic. Rule libraries are curation work, not code.
- Derived items are ordinary items. Nothing about derivation is needed to read, report on or trace them; only the
  Development tab shows the record.
- A person's edit always wins over a re-run, at the price that a conflict needs a person's decision (edit the item,
  or delete it and run again). Detecting an edit by version number treats any edit — also one to a field the rule does
  not manage — as a conflict; this is deliberately conservative.
- Derived items are created without a parent and rules do not chain within one run; both are simplifications that can
  be lifted later without changing the stored shape.
- The record of a derived item cannot be removed through the references API; existing projects do not receive new
  shipped rules through the template-update list yet.
