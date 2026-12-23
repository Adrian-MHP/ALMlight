# ADR-0043 Connectors recognise items that exist already, and read paged servers page by page

**Context.** The connector framework ([ADR-0032](0032-connector-framework.md)) identifies an imported object by the id
its source gave it, stored as an external reference. That keeps a re-import from duplicating — but an object that is
new to the pipeline always became a new item, so a requirement the project already had (typically from an earlier ReqIF
import, [ADR-0012](0012-integration-strategy.md)) was duplicated by the SysML v2 import. Separately, the SysML v2
connector read the elements of a commit with one request; the Systems Modeling API pages its collections, so a server
that pages would have delivered the first page only, silently, and a faulty or hostile server could have held a worker
and its memory for as long as it liked. Recording a real SysON server showed that source ids are weaker than assumed: in
its example model two different requirements carry the short name `1`, because a short name is unique only inside its
namespace.

**Decision.**

1. **Recognising is a separate, previewed, conservative step in the pipeline.** Before an object without a stored source
   id is created, `pipeline.find_matches` looks for an item with the same human id (`ExtObject.match_id`, for SysML the
   short name). It writes nothing; the match is linked inside the import, so the preview — the real import inside a
   savepoint — lists every match and a dry run leaves nothing behind.
2. **Never a guess.** A match needs exactly one item of the type the object is mapped to (items of other types that
   carry the same id are reported but do not compete), not linked to another element of the source, reached by one id
   only, and the id must belong to one element of the source. Otherwise the object is
   created as before and the preview says why there was no match. The mapping stays the customer's configuration: a
   different type mapping changes what fits.
3. **An id alone does not link: the text must agree.** The item's text must equal the object's (whitespace and markup
   ignored); an object without a text cannot be confirmed. If it differs, the object becomes a new item and the preview
   warns — a duplicate that a person can merge, instead of an invisible wrong merge. `{"differing": true}` links anyway,
   and every such match is marked in the preview.
4. **Where an item shows its id** is a choice: the model's own ID field and the ReqIF identifier are on by default; the
   ReqIF ID attribute (kept as the reference's title, which falls back to a long name) and the item key are opt-in, since
   they can coincide with a customer's numbering by accident. `mapping.match` selects the places or switches matching off.
5. **Linking does not change the item.** With no common ancestor there is no telling which text is right; the item keeps
   its text, and from the link on the ordinary hash and version rules apply (update when only the source changed,
   conflict when both did).
6. **Paging follows the specification and distrusts the server.** Collections are requested with `page[size]` and read
   through `Link: rel="next"`; the next address must have the origin of the configured server (the token goes with
   every request; an address that cannot be parsed counts as foreign), and the read fails on an address asked twice, a
   page without a new record, or more than 5,000 pages. The read of one server has a budget over all its pages — 256 MB
   after decompression, 500,000 records, 30 minutes, checked while the body arrives — so neither a huge answer, a
   compressed one nor a trickle can hold a worker. A model is cached only when complete.
7. **The cache belongs to one Ariadne project and one token.** Its key includes both, so a project that configures the
   same server, model and commit does not read what another project fetched with other access.
8. **A stored token belongs to its server.** Changing a connector's address without entering a token drops the stored
   one, instead of sending it to the new address. Setting, clearing and dropping a token is recorded in the audit trail
   (`token_changed`, `token_cleared`, `token_dropped_on_move`; never the token).
9. **An import applies exactly what its preview showed.** The wizard disables *Import* as soon as the mapping, the
   matching setting or *read again* differs from the preview on screen, until the preview is run again. Without this a
   changed matching option could be applied unseen — the one control that can cause a merge nobody previewed.
10. **The address of an element is refreshed on every import.** It is not part of the change hash (a changed link
   template is no change in the model), so items that are otherwise unchanged still get the new address on the next
   import — without a new version, and a preview does not write it.

**Consequences.** + A requirement exists once, whether it came from ReqIF or from the model. + The behaviour in doubtful
cases is visible and costs a duplicate, not a wrong merge. − Because the text must agree, an item whose text was edited
since the ReqIF import, or an element without text (most requirements of the recorded model have none), is not linked
by default and produces a second item until someone chooses *also link when the text is not the same*. − Matching works
one way (SysML → items that exist); a ReqIF import after a SysML import does not look for SysML items, and the ReqIF ID
attribute is matched only through the reference's title until the ReqIF import stores it as data. − Paging as specified
has been tested against a stub, not against a server that pages; the SysON that was recorded ignores `page[size]`.

Known and accepted for now, not changed by this decision:

- **Blind SSRF.** A manager chooses the host the server calls, and any http(s) address is allowed, because servers inside
  the customer's network are the use case (`host.docker.internal`, an internal name). The error text distinguishes
  "not reachable", a status and "not JSON", so a manager can probe which internal addresses answer. Accepted: the setting
  needs the manager role, the answer is never shown beyond that error text, and a block list would also block the intended
  use. The same holds for the Git host and webhook targets. To be revisited with an allow-list for managed hosting.
- **`refresh: true` is not rate-limited.** A contributor can make every import re-read the whole model, within the budget
  above (one read at a time per request, bounded in size and time). Accepted: imports need the contributor role and are
  audited; a per-project limit belongs with the general rate limiting.
- **`external_id` is cut at 255 characters.** Element ids of SysML servers are UUIDs, ReqIF identifiers are short; a source
  with longer ids would make two ids that share their first 255 characters one identity. Accepted: no known source does;
  a longer column needs a migration and is better done when one appears.
