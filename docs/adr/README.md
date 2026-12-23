# Architecture decision records

| # | Decision | Status |
|---|---|---|
| [0001](0001-modular-monolith-fastapi.md) | Modular monolith in Python/FastAPI, API-first | accepted |
| [0002](0002-postgresql-only.md) | PostgreSQL as the only stateful service | accepted |
| [0003](0003-immutable-item-versions.md) | Immutable item versions with revision and iteration | accepted |
| [0004](0004-configurable-metamodel.md) | Configurable information model as data (process templates) | accepted |
| [0005](0005-typed-links-suspect.md) | Typed links owned by the source; suspect on target change | accepted |
| [0006](0006-baselines-as-snapshots.md) | Baselines as explicit snapshots with revision rules | accepted |
| [0007](0007-cmii-light-change.md) | CMII-light change management; release via change order | accepted |
| [0008](0008-variants-150-model.md) | Variants: features as items, applicability expressions | accepted |
| [0009](0009-single-image-delivery.md) | One container image, SPA served by the API, Docker-only toolchain | accepted |
| [0010](0010-authentication.md) | Local accounts, cookie sessions, API tokens; OIDC later | accepted (OIDC: 0024) |
| [0011](0011-branching-strategy.md) | Branching: change-scoped revisions plus document branches with 3-way merge | accepted |
| [0012](0012-integration-strategy.md) | Integration via webhooks, external references and an outbox | accepted |
| [0013](0013-hash-chained-audit.md) | Hash-chained, append-only audit trail | accepted |
| [0014](0014-user-defined-reports.md) | User-defined reports as widget lists evaluated on the server | accepted |
| [0015](0015-document-rendering-and-reqif-import.md) | Document rendering (Word/PDF) and ReqIF import identity | accepted |
| [0016](0016-document-time-travel.md) | Exact document time travel through versioned links | accepted |
| [0017](0017-word-round-trip.md) | Word round trip with content controls and 3-way detection | accepted |
| [0018](0018-rich-text-canonical-html.md) | Rich text as canonical HTML with one content model | accepted |
| [0019](0019-live-co-editing.md) | Live co-editing with a server-held Yjs document per item | accepted |
| [0020](0020-product-name-and-design-language.md) | Product name "Ariadne" and an industrial design language | accepted |
| [0021](0021-notifications.md) | Notifications from the audit stream, buffered per transaction | accepted |
| [0022](0022-computed-fields-and-template-updates.md) | Computed fields as validated expressions; additive template updates | accepted |
| [0023](0023-backbone-features-on-the-generic-model.md) | Tests, risks, plans and BOM as views on the generic item/link model | accepted |
| [0024](0024-single-sign-on-oidc.md) | Single sign-on with OpenID Connect | accepted |
| [0025](0025-file-check-out-and-word-templates.md) | File check-out beside the version; Word templates with placeholders | accepted |
| [0026](0026-structured-queries-and-query-language.md) | Structured query conditions with a Polarion-like query language | accepted |
| [0027](0027-bulk-edit-boards-and-timeline-through-services.md) | Bulk edit, boards and the timeline change items only through the normal services | accepted |
| [0028](0028-scheduling-on-a-working-day-calendar.md) | Scheduling on a working-day calendar with typed dependencies, auto-scheduling and levelling | accepted |
| [0029](0029-time-records-outside-item-versions.md) | Time records are separate facts, not item versions, with restricted visibility | accepted |
| [0030](0030-internationalisation-with-english-source-keys.md) | Internationalisation: English source texts as keys, server-side translation of server texts | accepted |
| [0031](0031-git-mirrors-and-linked-revisions.md) | Git: server-side mirrors, an indexed commit history and linked revisions | accepted |
| [0032](0032-connector-framework.md) | Connectors share one neutral model and one import pipeline | accepted |
| [0033](0033-managed-hosting-on-container-apps.md) | Shared installations run as a single managed container, not as a scaled-out service | accepted |
| [0034](0034-ai-assistant-tools-and-confirmation.md) | The AI assistant reads through the normal services and may only propose changes | accepted |
| [0035](0035-diagrams-as-views-over-the-model.md) | Architecture diagrams are views over the project's own model, not a second notation | accepted |
| [0036](0036-function-orientation-as-views.md) | Functional chains, evidence per configuration and the shelf are views bound by semantics | accepted |
| [0037](0037-test-run-selection-pinning-and-templates.md) | Test runs: selection sources, version pinning and run templates as item types | accepted |
| [0038](0038-rating-matrices-scored-options-and-template-categories.md) | Rating matrices as computed lookup fields, scored enum options and template categories | accepted |
| [0039](0039-safety-and-security-template-family.md) | A family of safety and security process templates: standalone files, a union rule, no standard text, examples to calibrate | accepted |
| [0040](0040-verification-exchange-formats.md) | Verification exchange: format adapters around one model, an offline round trip with origin hashes | accepted |
| [0041](0041-cross-project-links-are-redacted-for-readers-without-access.md) | Cross-project links are redacted for readers without access; a change order stays inside its project | accepted |
| [0042](0042-regression-across-runs-and-releases.md) | Regression across runs and releases: a result history, a selection from earlier runs, assignment to several runs and a release roll-up | accepted |
| [0043](0043-connectors-recognise-existing-items-and-read-paged-servers.md) | Connectors recognise items that exist already (previewed, conservative, text must agree) and read paged servers page by page within a budget | accepted |
| [0044](0044-simulink-connector-model-lines-and-version-aware-surrogates.md) | Simulink connector: model lines per branch, version-aware surrogates, keys that must exist, protected states | accepted |
| [0045](0045-derivation-rules-as-template-data.md) | Derivation rules as template data, with an own apply path and `ExternalRef` provenance | accepted |
| [0046](0046-conditions-on-the-far-end-of-a-link.md) | Conditions on the far end of a link (same project, depth 2) and report filters in the query language, with sum / average | accepted |
| [0047](0047-several-structures-over-the-same-items.md) | Several structures over the same items: views, compare and accountability check, derive by reference; the catalogue boundary moves from "—" to "◐" | accepted |
| [0048](0048-language-model-proposals-fill-slots-of-a-fixed-structure.md) | Language-model proposals fill the text slots of a structure the template fixes; local-only projects refuse cloud models | accepted |
| [0049](0049-erp-handover-as-files-with-numbers-as-external-references.md) | ERP handover as files with a column mapping; the ERP's numbers come back as external references without a new item version | accepted |
| [0050](0050-marking-is-labelling-not-access-control.md) | Marking is labelling, not access control: a project default and an optional item marking, the highest one stamped on every export, giving it out audited | accepted |

Format: context → decision → consequences. New decisions get the next number; superseded ones stay with a note.
