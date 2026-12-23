# 24 Derivation rules: proposals from the model's own knowledge

Engineering teams know things that never reach the data: an electronics board realises the function "process
electrical signals" and typically implies a requirement on its temperature range; a requirement that is verified by
test needs a test case with at least two steps; a mechanical housing is there to protect what is inside. This
knowledge is usually applied by hand — once per product, differently every time — or it is lost when a product is
analysed backwards (an analysis of an existing product, a parts list from a supplier, a CAD or ERP export, a legacy product without a specification).

**Derivation rules** store that knowledge as **data in the process template**. The engine evaluates the rules over a
product structure or over the result of a query, and **shows exact proposals**: which items and links it would create,
which it would update, which it would leave alone and why. A person applies the ones they agree with. Every derived
item records which rule, which source items (with their versions) and who confirmed it, and a re-run updates what was
derived but never what a person has changed since. Nothing is written without a person's decision
([ADR-0044](adr/0044-derivation-rules-as-template-data.md); the same proposal/confirm principle as the assistant,
[19.2](19-ai-assistant.md)).

| | |
|---|---|
| Where the knowledge lives | the template block `derivation_rules` (top level, next to `item_types`) |
| Who writes rules | whoever tailors the model (managers, [chapter 7](07-configuration-guide.md)); a new or changed rule that does not fit the model is refused when the model is saved |
| Who runs them | contributors and above (a preview needs the same role as an apply) |
| Where in the UI | **Derive…** on the Structure page (for the chosen root) and in the bulk bar of the item list (for the selected items or the whole query) |
| API | `GET /projects/{key}/derivation/rules`, `POST /projects/{key}/derivation/run` |
| Proposals from a language model | the template block `derivation_model`: the template fixes the items and links, a model only writes text slots ([24.7](#247-proposals-from-a-language-model)) |

## 24.1 Writing a rule

```yaml
derivation_rules:
  - key: mechanical_component              # [a-z][a-z0-9_]*, unique in the model
    label: Mechanical component → protection function and an environmental requirement
    scope_types: [system_element]          # the item types the rule is evaluated for (empty = any type)
    when: "field.discipline:mechanical field.level:component"   # the query language of the item list
    propose:
      - {id: fn, type: function, identity: "fn:protect_parts", title: "Protect the enclosed parts",
         match: {field: title}}
      - {link: realizes, from: source, to: fn}
      - {id: req, type: element_requirement, identity: "req:environment:{key}",
         title: "{title} ({field.part_number}) shall withstand the specified environmental conditions",
         fields: {discipline: mechanical, priority: should, verification_method: test}}
      - {link: satisfies, from: source, to: req}
```

For every item of the scope that has one of the `scope_types` and satisfies `when`, the rule is evaluated; that item is
the rule's **source** (`source` in a link). `propose` is a list of two kinds of entries:

| Entry | Keys | Meaning |
|---|---|---|
| **item** | `id` (local name, `[a-z][a-z0-9_]*`, not `source`), `type`, `identity`, `title`, optional `description`, `fields`, `match` | an item to create or keep up to date |
| **link** | `link` (link type), `from`, `to` (`source` or the `id` of an item entry), optional `attributes` | a link between two of them; the link type decides what is allowed |

- **`identity`** says *which* derived item this is. `"req:environment:{key}"` yields one requirement per source;
  `"fn:protect_parts"` has no placeholder, so all sources **share one function** — the rule does not create it four
  times. The identity is stored with the item and is what a re-run recognises it by; renaming an identity makes a
  new item.
- **`fields`** may contain constants and text with placeholders. Computed fields, user fields and diagrams cannot be
  set by a rule. A test skeleton is a `steps` field whose step texts may use placeholders.
- **`match: {field: title}`** reuses an item that **already exists** in the project — created by a person —
  whose `title` (or another field, e.g. a function code, where the model has one) has the value this proposal renders, instead of creating a duplicate. The field must be
  set in `fields` of the same entry. See 24.3.
- **`when`** is the query language of the query bar ([ADR-0026](adr/0026-structured-queries-and-query-language.md)):
  `field.discipline:hardware`, `type:…`, `state:…`, `link.verifies.in:*`, `NOT`, `OR` in parentheses. It is evaluated
  in the database, restricted to the scope. Free text is not a condition and is refused.

### Placeholders

Text values (identity, title, description, string fields, steps, link attributes) may contain exactly these:

| Placeholder | Value |
|---|---|
| `{key}` | the key of the source item |
| `{title}` | the title of the source item |
| `{field.<key>}` | the value of a field of the source; an enum gives its label, a list its labels joined with a comma, a boolean `yes`/`no` |

`{{` and `}}` write a literal brace. Anything else in braces is refused when the model is saved. A placeholder whose
value the source does not have (the field is empty) **skips that proposal with a reason** — "No value for
`{field.part_number}` on SE-7" — instead of rendering a title with a hole in it; links to a skipped proposal are skipped
with it.

### What is checked when the model is saved

Loading a shipped template, and a manager's `PUT /projects/{key}/config` that **adds or changes** a rule, refuse a
rule that does not fit the model. Every message names the rule's key:

- an unknown item type (in `scope_types` or `type`), field or link type;
- a link the link type does not allow between the two item types (`link type 'verifies' does not allow
  system_element -> function`);
- a placeholder outside the whitelist, a placeholder that names a field no scope type has, a lone brace;
- a `when` that does not parse or contains free text;
- duplicate rule keys, duplicate entry ids or identities, a link end that names nothing, a `match` field that is not
  set in `fields`;
- a constant value that its field would refuse (an option that does not exist, a number below the minimum);
- more than **50 rules**, or more than 20 entries in one rule.

**A rule that stops fitting.** A rule that was already in the model and is **unchanged** is not checked again when the
model is saved, and a template-update takeover never fails because of a rule. If the model loses a field, type or
link such a rule names (an older project, a customer edit), the rule **stays**, is listed by
`GET …/derivation/rules` with `state: "invalid"` and its reasons, and is **not run**: a run that names it is refused
(422), a run over all rules skips it with a warning. Editing the rule makes it subject to the check again.

## 24.2 Running rules

**Scope** — what the rules are evaluated for. Exactly one of:

| Scope | Meaning |
|---|---|
| `{"root": "SE-1"}` | the item and **everything below it along the structural link types** (the product structure) |
| `{"keys": ["REQ-3", "REQ-4"]}` | these items |
| `{"query": "type:system_requirement state:draft"}` | the items that match a query-language text; an object `{q, conditions, ql, types}` (the selection of the item list) also works; **an unknown key in it is refused (422)**, not ignored |

Any scope can add `"through": "<link type>"`: from every scope item the run steps to the items it links to (`"type:in"`
follows the links backwards), and the rules are evaluated for **those**. This is how a rule runs on the *part
masters* behind the elements of a structure: `{"root": "SE-1", "through": "realizes"}` (the functions behind the elements).

A root or key that is not in the project is "not found" (404), also when it exists in another project. The scope is
limited to **5,000 items** (checked as soon as the structure is read, also after `through`); a run is refused (422) when
it would produce more than **2,000 item proposals** or **5,000 links**, or evaluate more than **20,000 entries**
(sources x entries of the rules) — narrow the scope or choose fewer rules.

```
POST /api/v1/projects/{key}/derivation/run
{"scope": {"root": "SE-1"}, "rules": ["mechanical_component"], "dry_run": true, "exclude": []}

POST /api/v1/projects/{key}/derivation/run          (apply)
{"scope": {"root": "SE-1"}, "rules": ["mechanical_component"], "dry_run": false, "exclude": [],
 "confirm": {"4f1c…": "9b2e…", "…": "…"}}
```

`rules` defaults to all rules. With `dry_run: true` (the default) **nothing is written, audited or notified**; with
`dry_run: false` the same evaluation is applied (see 24.4). The answer:

```json
{"dry_run": true, "applied": false,
 "summary": {"rules": 1, "sources": 4, "proposals": 5, "create": 5, "update": 0, "unchanged": 0, "reuse": 0,
             "conflict": 0, "frozen": 0, "ambiguous": 0, "skipped": 0, "excluded": 0,
             "links_create": 8, "links_exists": 0, "links_skipped": 0},
 "proposals": [{"id": "4f1c…", "digest": "9b2e…", "rule": "mechanical_component", "source": "rule", "model": null,
                "action": "create", "type": "function", "title": "Protect the enclosed parts",
                "fields": {}, "key": null, "reason": null,
                "sources": [{"key": "SE-3", "title": "…", "version": "A.1"}],
                "links": [{"type": "realizes", "from": {"key": "SE-3"}, "to": {"proposal": "4f1c…"},
                           "action": "create", "reason": null}]}],
 "warnings": [], "errors": []}
```

`source: "rule"` and `model: null` mark where a proposal comes from; a later extension that proposes from a language
model feeds the same shape and the same apply path.

`GET /projects/{key}/derivation/rules` lists the rules with their validation state (`valid` unless the model was changed
behind a rule's back) and is readable by every project member.

**An apply is bound to the preview.** The preview gives every proposal a `digest` (rule, rendered values, the sources
with their versions, the item it would change, its links). An apply must send `confirm`: the ids and digests of the
proposals the person looked at (the dialog sends all of them and `exclude` for the unticked ones). The server builds the
plan again and, if any proposal that would **write** something (create, update, a new link, a new source on a record) is
not in `confirm` or has another digest — a component that appeared under the root, a changed part number, a rule edited
under the same key — answers **409** "the preview is out of date" with the ids, and **writes nothing**. The dialog then
shows a fresh preview. An apply without `confirm` is refused (422). Nobody is recorded as having confirmed what they
never saw.

## 24.3 What happens to a proposal: create, update, reuse, unchanged, conflict, frozen

For every proposed item the engine looks for the **derived item of the same rule and identity** (its record, 24.4) and,
if there is none and the entry has a `match`, for an existing item with the same field value:

| Action | When | What a run does |
|---|---|---|
| `create` | no such derived item, no match | creates the item and its record |
| `update` | the derived item exists, the **rendered proposal changed** (a source field changed), and **nobody edited the derived item since it was derived** | new version of the item, with a change note naming the rule |
| `unchanged` | the rendered proposal is the same as at the last derivation | nothing (not even an audit entry) |
| `conflict` | the proposal changed, but the derived item was **edited by a person** since | **reported, never overwritten** |
| `frozen` | the proposal changed, but the derived item is frozen or released | reported; revise it to take the change over |
| `reuse` | no derived item, exactly one existing item matches | the existing item is **linked as it is**; it is not changed |
| `ambiguous` | two or more existing items match, or another proposal of the same run has the same match value | **reported, nothing guessed**, nothing created, links skipped |
| `skipped` | a placeholder has no value; a value does not fit its field; the derived item was deleted by a person; the type changed | reported with the reason |

"Edited by a person since" is decided by the item's version: the record keeps the version number the item had when it
was derived, and any other version means someone changed it. A derived item that a person **deleted** is not created
again.

**Links** are proposed with their items. A link that exists is not created again; a link whose source is frozen (and
whose link type does not allow changes on a frozen source) is skipped with the reason; a link with an end that is
excluded, skipped, or ambiguous is skipped.

**Several sources, one item.** When four components render the same identity, the result is one proposal with four
sources and four links. If the sources would render it *differently*, the first rendering is used and a warning says
so.

## 24.4 Applying, provenance and audit

`dry_run: false` applies the same evaluation. It runs in one step: if any item cannot be written, nothing is
(`applied: false`, `errors` say why). Items are written through the **normal item and link services**, so everything
that applies to a hand edit applies here: item versions of kind `derive` with a change note
(`Derived by rule 'mechanical_component' (…) from SE-3, SE-4`), suspect links on changed targets, the workflow's frozen
rules, notifications, and one audit entry **`derivation.applied`** (rules, counts, created and updated keys, scope,
actor). A run that changes nothing leaves no audit entry (a record that gained a source counts as a change and is
audited). Two applies in one project run one after the other. Everything a link needs (allowed ends, frozen source,
existing link, attribute values) is checked while planning, so an apply of thousands of writes uses one savepoint, not
one per link (measured: 1,001 items and 2,000 links in 4.6 s).

**Excluding proposals.** Every proposal has a stable id (derived from rule, entry and identity — the same in the preview
and in the apply, and between previews). `exclude: ["<id>", …]` leaves those proposals out; a **link with an excluded
end is skipped** with them. The dialog sends the ids of the unticked rows.

**Provenance** is an `external_refs` record of system `derive` per derived item (no new table, no migration):

| Key of `data` | Content |
|---|---|
| `rule`, `rule_label`, `entry`, `identity` | which rule and which entry, and the identity |
| `sources` | the source items with their key and version at derivation time |
| `hash` | SHA-256 of the rendered proposal (type, title, description, fields); equal hash = unchanged |
| `version`, `version_label` | the item's version right after the derivation |
| `confirmed_by`, `confirmed_at` | who applied it, and when |
| `source`, `model` | `rule` / `null` |

The record is shown on the item's **Development** tab ("Derived by a rule"). It cannot be removed through the
references list (409), because a re-run would no longer know the item.

## 24.5 Limits and what is left out

- Rules **do not chain** inside one run: a requirement derived now is not a source for a test-case rule until the next
  run (it is below no structure root, so run the test-skeleton rule on a query).
- Derived items are created **without a parent** (no document, no section). Place them afterwards, or select them with
  a query.
- Existing projects keep their model. The template-update list ("take over the additions") **offers the shipped rules
  the project does not have** (by key), validated against the model the takeover leads to: a rule that does not fit
  (for example because a type it needs cannot be added) is skipped with the reason. A rule the project already has is
  **never replaced**, also when the template's version differs — it may be tailored; the list says it is kept.
- The engine proposes; it never decides. There is no automatic run, no schedule and no trigger on a change.
- Rule quality is a curation task: the value of the feature is the library of rules a team builds up, per product
  family and discipline.

## 24.6 The shipped example rules

`systems_engineering` carries three small, generic rules (functions are matched by their title; a model with a
function code field would match on that):

| Rule | For | Proposes |
|---|---|---|
| `electronics_module` | system elements, discipline hardware, level module | the shared function *Process electrical signals* (reusing a function with that title), a requirement on the temperature range per module, `realizes` and `satisfies` links |
| `mechanical_component` | system elements, discipline mechanical, level component | the shared function *Protect the enclosed parts*, a requirement on the environmental conditions per component, links |
| `requirement_test` | requirements whose verification method is test | a test case skeleton with two steps per requirement, `verifies` link; run it from the item list on a selection |

**Try it:** in the demo project open *Structure*, choose the product and press **Derive…** — the electronics board
gets its requirement, the two modules without a part number are listed as skipped with the reason, and the mechanical
parts share one function.

## 24.7 Proposals from a language model

Rules are the knowledge a team has written down. For the items **no rule covers**, a language model can propose the
text — but it never decides the structure. The template block `derivation_model` fixes **which items and links** are
proposed for a source item, exactly in the syntax of a rule's `propose`; the model only fills the **text slots** the
block names with `from_model`. No block = the feature is off.

```yaml
derivation_model:
  label: Suggest a function and a requirement from an element's description
  scope_types: [system_element]            # the items it may be asked about
  when: "field.discipline:software"        # optional, the query language of the item list
  context: [level, discipline, description]  # the fields of the item the model may read (besides key, type, title)
  instructions: "Write short, neutral engineering statements."   # a domain hint of the template author
  propose:
    - {id: fn, type: function, identity: "model:fn:{key}", from_model: [title, description]}
    - {link: realizes, from: source, to: fn}
    - {id: req, type: element_requirement, identity: "model:req:{key}", from_model: [title, rationale],
       fields: {priority: should}}                     # constants and placeholders as in a rule
    - {link: satisfies, from: source, to: req}
```

A slot is `title`, `description` or the key of a **text, string or enum field**; a slot is not also a constant. The
`identity` may use the placeholders of a rule (`{key}`, `{title}`, `{field.<key>}`) but never a value the model wrote, so
a re-run recognises the item. Like a rule, the block is checked when the model is saved (types, fields, links, the
whitelist of placeholders, constants, `when`, the slot fields, `context`), the message names `derivation_model`, and a
block that was already in the model and stops fitting stays, is listed as `invalid` and is not run. The template
update offers the shipped block to a project that has none and never replaces a project's own.

**What the model is sent.** For each source item exactly one question, with the item's **key, type, title and the
fields listed in `context`** (and its description, if `description` is listed), as a fenced data block. The prompt says
the block is data and not an instruction; a value cannot close the fence. **No other item, no link, no other project,
no tools.** The model must answer with one JSON object of the shape `{"items": {"<entry>": {"<slot>": "<text>"} | null}}`
(`null` = nothing to propose for that entry); where the surface supports it the request asks for JSON mode.

**What is accepted.** The answer is checked strictly: valid JSON (one code fence around it is tolerated, prose is not),
only the key `items`, only the entries and slots the template declares, every declared slot present, every value a
string without control characters or **markup** (HTML tags, comments), a title of one line of at most 200 characters,
text of at most 2,000, an enum slot naming an option. **Anything else makes that source item skipped with the reason**
("The model's answer was not usable: …") — nothing of it is applied, and the other items are not held back. What
passes becomes proposals with `source: "model"` and `model: "<name>"`, shown by the same preview with a "suggested by
<model>" badge, confirmed by the same digests and applied by the same path as rules. A model cannot add a type, a field
or a link the template did not declare.

```
POST /api/v1/projects/{key}/derivation/run
{"scope": {"root": "SE-1"}, "source": "model", "dry_run": true,
 "model": {"id": "ollama:qwen3:8b", "only_unmatched": true}}
```

- `model.id` defaults to the first model the project may use; `only_unmatched` (default true) asks only about items
  **no rule covers**, and items for which the model already derived proposals are **not asked again**, so a re-run
  does not produce new wording.
- The preview answers with `model_run: {id, label, local, answers, asked}`. **An apply sends `model.answers` back** (and
  `confirm` as for rules): the model is not asked again, the answers are checked again as strictly as a reply, and the
  digests bind what is written to what the person saw. **Every answer of the preview is signed**: it carries the
  `version` of the source item it was written for and a `mac` (64 lower-case hex characters: HMAC-SHA256 with a key
  derived from the server's secret under a fixed label — not the session key — over project, model id, a digest of
  the template's `derivation_model` block, item key, version and the answer). An answer without a valid signature —
  or one previewed before a manager edited the block — — text a client wrote, changed,
  or taken from another item or model — is refused with **422** and nothing is written, so what the apply records as
  "suggested by the language model" is what the model said. An answer for an item that changed since the preview is a
  **409** ("preview again"). Send the answers back exactly as the preview returned them.
- **A preview that asks the model is audited** (`derivation.model_asked`: who, which model, whether it is local, the
  item keys), in a transaction of its own that is committed *before* the model is asked, so the record stands when the
  model fails. It is the one entry a dry run leaves.
- **The preview itself transmits** the key, type, title and listed fields of the scope's items **to the chosen model**.
  With a cloud model that is data leaving the installation (see [19.3](19-ai-assistant.md)); a dry run writes nothing
  here, but it is not free of consequences. The dialog says which kind of model it is about to ask.
- Limits: at most **50 source items** per run (422 above — narrow the scope), a total time of **300 s** (the items not
  reached are reported as "not asked"), and each question waits for the shorter of the installation's model timeout
  and what is left of the run, so a run never lasts longer than its budget. A model that cannot be reached stops the
  run with its message. With a local model this can take a minute; the dialog says so.
- **No connection is held while the model thinks.** The questions are built from the items first, the audit entry is
  committed, and the database is not used again until the answers are in; an item that changed meanwhile gets no
  answer ("Changed while the model was being asked — preview again").
- **At most a few model runs at once.** The process runs `ALMLIGHT_MODEL_CALLS_MAX` (default 3) model runs at the same
  time and one per person (`ALMLIGHT_MODEL_CALLS_PER_USER`); a preview that would ask the model beyond that is
  answered **429** with `Retry-After`, and asks nothing. The limit is shared with the assistant
  ([19.6](19-ai-assistant.md)). Rule runs and applies never ask a model and are not limited.
- A re-run never overwrites a person's edit made at the same moment: the update passes the version the plan saw, and a
  newer one is a conflict that is reported in `errors` and rolls the whole apply back.
- Audit and provenance: the version note names the model; the record (`ExternalRef` `derive`) holds `source: "model"`
  and the model; the `derivation.applied` entry names the model and counts what was written.

**Local models only.** A project whose model sets `semantics.local_models_only: true` uses **local models only**, for
derivation proposals and for the assistant chat ([19.4](19-ai-assistant.md)): a cloud model is neither offered nor
accepted (422 with a clear message, in German too), and a model that is not reachable is not replaced by a cloud one.
"Local" is not "listed by Ollama": a tag proxied to a cloud service (`…-cloud`, `…:cloud`, or listed with a remote
host or model) is never local, and with `ALMLIGHT_OLLAMA_LOCAL=false` (the server is outside your trust boundary) no
Ollama model is. A tag the installation names in `ALMLIGHT_OLLAMA_MODELS` that the server does not list (because
`/api/tags` fails or answers an error, or the server does not have it) **fails closed**: it is still offered, but not
local, so a local-only project simply has no model until the server answers (a failed listing is asked again after 5 s,
a good one is kept 30 s). Default: off.

**What a template may bind.** A block is refused when an entry with a `match` on a field the model fills (the model would
choose which existing item is reused), or a `context` field that is not text (user, steps, key/value or diagram — a
structure or an id is not sent to the model). A fence marker inside an item's text is removed until none is left, so
removing one cannot join the halves of another.

Model quality is a curation matter: a small local model draws wrong conclusions ([19.4](19-ai-assistant.md)). The
proposals are text for a person to read and correct; the structure around them is the template's.

## 24.8 Tests

`backend/tests/test_derivation.py` pins the rules of this chapter (the example rule creates one function for four
components and four requirements with the right links; a re-run is all unchanged; a changed source field updates; a
person-edited item is a conflict; a frozen one is reported; a missing placeholder value skips with a reason; an
ambiguous match is reported; excluded proposals and their links are not applied; a viewer gets 403; a root of another
project is 404; too many proposals are refused; a dry run writes, audits and notifies nothing; invalid rules are
refused on save with the rule key), `backend/tests/test_derivation_model.py` the language-model side (valid and unusable
answers, what the model is sent, local-only, the block in the model) and `e2e/test_derivation.py` runs the dialog in the
browser, rules and language model (with the stub of `e2e/llm_stub.py`).
