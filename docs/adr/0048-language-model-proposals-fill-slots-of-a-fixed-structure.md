# ADR-0048 Language-model proposals fill the text slots of a structure the template fixes

**Context.** Derivation rules ([ADR-0045](0045-derivation-rules-as-template-data.md)) cover what a team has written
down. For everything else a language model could propose texts — a function, a requirement — from what an item already
says. The assistant ([ADR-0034](0034-ai-assistant-tools-and-confirmation.md)) already has the principle that a
model proposes and a person confirms, and a choice of Azure or local models. Two risks decide the design: a model
that is free to propose *anything* (types, links, fields) makes the result unpredictable and the template's model
meaningless; and item texts are data that may contain instructions meant for the model. Some projects, in addition,
must not send their data to a cloud model at all.

**Decision.**

1. **The template defines the structure, the model fills text slots.** A top-level optional block `derivation_model`
   uses the entry syntax of a rule's `propose`; an item entry names with `from_model` the values the model writes
   (`title`, `description`, or a text, string or enum field), everything else is constant or a placeholder of the source,
   links are fixed. The block is checked when the model is saved like a rule (types, fields, links, placeholder
   whitelist, constants, `when`, slot fields), a new or changed block must fit, an unchanged block that stops fitting
   stays and is not run, template updates offer it additively. No block = off.
2. **One plan engine.** The block becomes one synthetic rule (`_model`) for the plan engine of ADR-0045, with the
   placeholder `{slot.<entry>.<slot>}` filled from the validated answer. Proposals therefore carry `source: "model"` and
   `model`, are previewed, confirmed by digest and applied by the same code as rules, with the same re-run semantics
   (conflict, frozen, ambiguous), the same provenance record (`ExternalRef` `derive`, with the model) and the audit entry
   `derivation.applied` naming the model. No migration, no parallel table.
3. **The model gets data, not authority.** Per source item one question: its key, type, title and the fields the template
   lists, as a fenced data block that the prompt declares not to be instructions and that a value cannot close; no other
   item, no other project, **no tools**. The answer is one strict JSON object that may only contain what the template
   declares; extra keys, wrong types, markup, over-long text, a missing slot make that source item *skipped with a
   reason* and apply nothing for it. A model cannot add a type, field or link.
4. **The apply does not ask again.** The preview returns the answers; the apply sends them back, re-validates them as
   strictly as a reply and is bound by the digests of ADR-0045, so what is written is what the person saw. Items the
   model already derived for are not asked again. At most 50 sources and 300 s per run.
5. **A preview transmits data.** Previewing a model run sends the listed texts to the chosen model; for a cloud model
   that is data leaving the installation. This is stated in the dialog and the documentation, and the model's kind
   (local or not) is shown before asking.
6. **Local models only is a project policy.** `semantics.local_models_only` (default false) makes the project refuse
   cloud models in derivation runs *and* in the assistant: not offered, not accepted (422), not substituted when a local
   server is down. The check lives in one place (`assistant/policy.py`); the provider code (`assistant/llm.py`) only gains
   a `json_object` request option.

**Consequences.**

- The knowledge stays the template's; the model contributes wording a person can accept, edit or leave out. A small
  local model's wrong conclusions ([docs/19](../19-ai-assistant.md) §19.4) cost a rejected proposal, not a wrong
  structure.
- Prompt injection through item texts can at worst produce a wrong text slot that is validated, shown and confirmed;
  it cannot reach other items, tools or the structure.
- A re-run of a model is not reproducible; the "already derived are not asked again" rule keeps re-runs stable at the
  price of not refreshing wording by itself.
- Streaming per item is not offered; the dialog says that a local model can take a minute.

## Addendum: hardening after the security review

A review of the first version found the following; what changed and why.

- **"Local" is a property of the tag and of the server, not of "Ollama".** Ollama can list tags it proxies to a cloud
  service (`…-cloud`, `…:cloud`, or a listing with `remote_host` / `remote_model`), and its URL may point outside the
  installation's trust boundary. A tag now counts as local only without a cloud suffix and without a remote host or
  model, and only while `ALMLIGHT_OLLAMA_LOCAL` (default `true`, today's behaviour) says the server is inside the
  boundary. The note reads "runs on the configured model server". The check also runs where it was missing: a new
  conversation without a usable model, and the confirmation of proposals, which now refuses *before* it applies
  anything and never falls back to the installation's default (possibly a cloud) model.
- **A model call does not hold a connection or a worker for free.** The derivation preview builds its questions from the
  items, commits the audit entry, asks, and only then uses the database again (an item that changed meanwhile gets no
  answer). The assistant commits what it has done before each model round. A process-wide limit
  (`ALMLIGHT_MODEL_CALLS_MAX`, default 3; `ALMLIGHT_MODEL_CALLS_PER_USER`, default 1) answers 429 instead of queueing;
  the count lives in the process, which is consistent with exactly one replica. Each call waits for the shorter of the
  call timeout and what is left of the 300 s run budget, so the budget is no longer exceeded by one call.
  *Consequence for the assistant:* a question stays in the conversation when the model then fails, and confirmed
  changes stay applied (before, the whole request rolled back).
- **The apply trusts only answers this server produced.** Decision 4 let the client send the answers back; a client
  could therefore write text that was then recorded as "suggested by the language model". Each answer now carries the
  item version and an HMAC with the server secret over project, model, item key, version and the answer; an apply
  without a valid signature is a 422, with a stale version a 409. The digests of ADR-0045 stay as the second check.
- **The question is audited** (`derivation.model_asked`), in a transaction of its own, before the model is asked.
- **Smaller closures:** fence markers are removed until none is left (a removal could join two halves into a new
  marker); a `match` on a slot the model fills is refused when the block is saved (the model would pick an existing
  item); a `context` field must be text-like; an update of an existing derived item passes the version the plan saw, so
  a person's edit made at the same moment wins and the run reports a conflict.

### Second review

- **The signature key is derived, and the signature covers the block.** The MAC key is an HMAC of the server secret
  with a fixed label, not the secret that signs sessions; the signed text includes a digest of the template's
  `derivation_model` block, so answers previewed before a manager edited the block no longer apply (422). A signature
  that is not 64 lower-case hex characters is refused as forged *before* it is compared (a non-ASCII text made the
  comparison raise, a 500).
- **A listing that cannot be trusted fails closed.** A tag the installation names but the server does not list is not
  local (an alias of a cloud tag cannot be told by its name); a failed listing is retried after 5 s instead of 30 s.
- **The audit says what was sent.** `assistant.asked` carries the model and the local flag; `assistant.data_sent` is
  written before each round that carries tool answers (model, local flag, tools, bounded list of item keys).
- **One confirmation wins.** `_begin_confirm` takes the conversation's row lock and re-reads the waiting proposals, so
  two confirmations cannot both apply them even when the per-person limit is switched off.
- **Image decoders are restricted** to the four accepted formats wherever uploaded bytes are opened (validation and
  the rich-text export), so a file of another format is not handed to Pillow's other readers.
