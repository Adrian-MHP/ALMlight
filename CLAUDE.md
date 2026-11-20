# Working on Ariadne (repository code name: ALMlight)

A configurable ALM/PLM engineering backbone, delivered by MHP as a **tailored solution per customer**
(`docs/01-product-concept.md`). Read that chapter and `docs/05-architecture.md` before changing anything
structural; `docs/13-feature-catalogue.md` says what already exists.

## This repository is public

- Never commit secrets, tokens, passwords, connection strings or `.env` content.
- Never commit customer material, customer names, people, part numbers or verbatim customer requirements.
  Customer input lives in `backgroundKnowledge/` (gitignored) and stays there; anything derived from it that
  reaches a tracked file is generic and anonymised.
- Customer process templates and deployment artefacts belong in `backgroundKnowledge/<customer>/` or a private
  repository, not in `backend/almlight/modules/projects/templates/`.
- Commits and pushes to this repository are authorised in principle, but only once the test gates are green and
  only from the main session on the user's go — never from inside a subagent or a pipeline step.

## Answer a customer need in this order

1. Already covered by the master → show it.
2. Expressible in a **process template** (item types, fields, link types, workflows, `semantics` bindings,
   translations) → configuration, no code. `docs/07-configuration-guide.md`. **This is the normal path.**
3. A generic engine gap or a missing semantic binding → a feature in the master, built for every customer.
4. The customer's tool landscape → a connector (`docs/17-code-and-connectors.md`).
5. Only sensible for one customer → an overlay outside this repository, or decline it:
   "best practice over wish lists" is a guiding principle, not a slogan.

## Invariants

- Modular monolith, API-first; everything the UI does is a REST endpoint under `/api/v1` (ADR-0001).
- PostgreSQL is the only stateful service (ADR-0002). One container image, SPA served by the API, **Docker-only
  toolchain** (ADR-0009) — no local `python`, `pip`, `node` or `npm`.
- Item versions are immutable; released revisions never change (ADR-0003). Change-controlled items are revised
  only under an open change order (ADR-0007).
- The metamodel is data, not code (ADR-0004). Tests, risks, plans and BOM are views on the generic item/link
  model (ADR-0023) — do not add a parallel table for something that is an item.
- Links are typed and owned by the source; a target change marks them suspect (ADR-0005).
- **Every lookup is scoped to its project.** A query by id without the project filter is a cross-project leak.
- The audit trail is append-only and hash-chained (ADR-0013).
- Exactly one replica: co-editing rooms, presence and the background workers live in the process.
- A schema change needs an Alembic migration that is safe on existing data (`alembic upgrade head` runs at
  every container start).
- English is the source language; every new user-visible string gets its German translation in
  `backend/almlight/locales/de.json` and `frontend/src/locales/de.ts` (`docs/16-languages.md`).

## Commands

```bash
docker compose -f compose.test.yaml run --rm backend-tests                        # API/unit tests (912)
docker compose -f compose.test.yaml run --rm --no-deps backend-tests ruff check .  # lint, line-length 120
docker run --rm -v "$PWD/frontend":/web -w /web node:22-alpine sh -c "npm ci && npm run build"
docker compose -f compose.test.yaml up -d --build app && \
  docker compose -f compose.test.yaml run --rm e2e && \
  docker compose -f compose.test.yaml down                                         # browser E2E (129)
```

Never change application code to make a test pass. Every rule needs a negative test that proves it refuses.

## Conventions

- A feature is finished when it has: tests (incl. negative), the German translations, the updated `docs/`
  chapter, an ADR if something architectural was decided, and the README status if it ships.
- Commit messages: imperative subject with the version in parentheses
  (`Add architecture modelling: diagrams as views over the project's own model (0.10.0)`), prose that explains
  why, grouped bullet sections, a `Tests:` paragraph with real counts, ending with
  `Co-Authored-By: Claude Opus 5 <noreply@anthropic.com>`.
- A release bumps the version in `backend/almlight/__init__.py`, `backend/pyproject.toml` and
  `frontend/package.json`.

## The factory

Agents live in `~/.claude/agents/` (`ariadne-assessor`, `-modeler`, `-feature-dev`, `-connector-dev`,
`-test-engineer`, `-security`, `-integrator`, `-deployer`, `-docs`); pipelines are `/ariadne-customer-fit`,
`/ariadne-feature` and `/ariadne-release`. Boards and customer output go to `backgroundKnowledge/` only.
