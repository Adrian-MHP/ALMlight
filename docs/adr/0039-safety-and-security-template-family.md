# ADR-0039 A family of safety and security process templates

**Context.** Customers who build safety-related or security-related products have to show a chain from the hazard or the
threat down to the test, and the standards they work to (ISO 26262 with ISO 21448, ISO/SAE 21434, IEC 62443, IEC 61508) name
the work products of that chain. With the engine of [ADR-0038](0038-rating-matrices-scored-options-and-template-categories.md)
(rating matrices, scored options, the template category) all of this is expressible as configuration
([ADR-0004](0004-configurable-metamodel.md)). The questions are which templates to ship, how to keep them consistent, and
what the public repository may contain and claim.

**Decision.**

- **Five standalone process templates** in `templates/`, category `safety_security`: `iso26262_functional_safety` (with the
  SOTIF item types, which sit inside it because they describe the same item), `iso21434_cybersecurity`,
  `iec62443_industrial_security`, `iec61508_functional_safety` (generic) and `automotive_safety_security`. The last is a
  **mechanical union** of the first two plus three interaction links (`safety_impact_on`, `could_violate`, `interacts_with`):
  one project, one traceability graph, one baseline. It is an addition, not a replacement, so suppliers of one discipline and
  non-automotive customers do not carry types they never use.
- **Standalone files, no `extends`.** Like the three general templates, each file contains the whole model; the backbone block of
  `systems-engineering.yaml` is copied unchanged so documents, verification, change control, planning, imports and the
  architecture editor keep working. Consistency is guarded by tests instead of tooling: a **registry** of item type keys and
  prefixes (the same key has the same prefix in every template), a **backbone parity** test (types, field definitions,
  links and workflows equal to the backbone), and a **combined parity** test (the combined template is a superset of both
  parts). If the family grows beyond about six files, an include mechanism needs its own ADR.
- **Two added workflows**: *analysis* (review, approval with signature, no self-approval) and *assessed document* (two
  approvals with signatures, no self-approval, release only when the contained items are released). Risk acceptance reuses the
  `risk` workflow.
- **No standard text and no requirement catalogue in the public repository.** The ASIL determination rule (and the safe
  failure fraction bands) are reproduced as editable data and must be confirmed against the licensed text; all other rating
  tables are own examples. Help texts paraphrase class meanings in the modeller's own words; the requirement catalogues of
  IEC 62443 are imported by the customer; the architectural-constraint tables of IEC 61508 and the ASIL decomposition check
  are **not** shipped (the latter needs the review of a safety manager). Every rating table, every scored option list and
  every set of bands is flagged as an **example to calibrate**, in a comment, in the field help and (for tables and
  scores) in the template description, with the German translation; the tables that could be mistaken for the standard's
  say "Own example, not the standard's table". A person with the licensed standards reviews the labels and tables before a
  template is used for a customer ([chapter 23](../23-safety-security-library.md)).
- **No compliance or certification claim** anywhere: every template header, the picker note and the documentation say
  *orientation, not compliance*.
- **Ratings across item types are copies guarded by suspect links**, not roll-ups (ADR-0038).
- **Pages**: a template without an FMEA `risk_type` hides the Risks page; the Rating matrices page is offered where the model has a
  matrix field; the variants page is hidden everywhere.
- **Customer calibrations are overlays**, kept in `backgroundKnowledge/<customer>/` or the customer's deployment, never here.

**Alternatives.** *One template with every standard* (rejected: most projects would carry types they never use, and the
picker would say nothing). *A combined template only* (rejected, see above). *A template `extends`/include mechanism* (rejected for
now: a new engine concept for six files; the parity tests are cheaper and explicit). *Shipping the standards' tables and
requirement catalogues* (rejected: licensing, and a calibration the organisation must own anyway). *One template per
vendor tool* (rejected: the model is neutral; the medini analyze connector works with the safety templates through the same
field keys).

**Consequences.** + A customer starts from a model whose chain, workflows and German labels already exist and is tested
with hand-calculated ratings. + The combined template shows the interface between safety and security, which is the
point of the offer. − Duplication across five files, bounded by the registry and the parity tests. − The engine's link rule is
a set of source types and a set of target types, so level discipline (a technical requirement must derive from a functional one)
is a gap query and a review, not a refusal; pair-level link rules would be an engine feature of their own.
− Each calibration is the customer's work; the example values can be mistaken for the standard's, which is why they are marked
in the user interface, not only in the file.
