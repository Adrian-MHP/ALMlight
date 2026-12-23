# SysML v2 fixtures

Served by `e2e/sysml_stub.py` (the `sysml-stub` service of `compose.test.yaml`).

**Recorded, not invented.** `vehicle.*` are responses of a SysON server (v2026.9.0, Eclipse SysON, REST API at
`/api/rest`) for a local project named *Vehicle*. What the elements contain, as far as they could be traced:

- the package `SimpleVehicleModel`: the SysML v2 specification's public example model (the "simple vehicle model" of
  the specification annex), 281 of the named elements;
- the package `VehicleModel`: a smaller vehicle model that was in the project before the specification example was
  added (document `VehicleModel.sysml` in the project's first snapshot), 51 named elements. Its origin is **not
  verified** (probably SysON's own starter content); it contains engineering example text only, nothing that names a
  company or a person;
- a few elements without a qualified name (anonymous satisfy relations, documentation records) that belong to either.

Nine `Documentation` records were cut out after the recording because they belong to the local setup, not to the models: the
doc comments of eight views that the local setup added to the project (a `PoCViews` package) and one German note on a diagram. Nothing else was edited. No customer model is
involved.

| File | What |
|---|---|
| `vehicle.project.json` | `GET /api/rest/projects`, the record of the project *Vehicle* |
| `vehicle.commits.json` | `GET /api/rest/projects/{id}/commits` (SysON has one commit per project, dated 1970) |
| `vehicle.elements.json.gz` | `GET /api/rest/projects/{id}/commits/{commit}/elements`: 7,055 records, of which 358 are kept **verbatim**: those whose `@type` the connector reads (the 15 kinds it keeps, `Documentation`, `SatisfyRequirementUsage`), minus the nine records above; the 6,688 others (memberships, expressions, ...) are left out |

```bash
curl -s http://localhost:8080/api/rest/projects/$ID/commits/$ID/elements > all.json    # minutes on a large model
jq -c '[.[] | select(.["@type"] | IN("RequirementDefinition","RequirementUsage","ConcernDefinition","ConcernUsage",
  "PartDefinition","PartUsage","ActionDefinition","ActionUsage","InterfaceDefinition","InterfaceUsage",
  "PortDefinition","UseCaseDefinition","UseCaseUsage","VerificationCaseDefinition","VerificationCaseUsage",
  "Documentation","SatisfyRequirementUsage"))
  | select(.["@id"] | IN($NINE_CUT_IDS) | not)]' all.json | gzip -9 -n > vehicle.elements.json.gz
```

What the recording showed about SysON (v2026.9.0), and what it did not:

- It **ignores `page[size]`**: a request for 3 elements returned all 739 of a small project in one response, with no
  `Link` header; its own OpenAPI document (`/v3/api-docs`) declares no paging parameter for this endpoint. Paging as the
  specification describes it was therefore *not observed* on a real server; the stub's
  paging (`page[size]`, `page[after]`, `Link: rel="next"`) follows the specification as the authors read it.
- The short names in this model are bare numbers (`1`, `2`, `2_1`), and `1` is used twice (two different requirements,
  each unique only inside its own namespace). A short name is not unique across a model.
- Requirement text sits in `text` for some elements and in an owned `Documentation` record for others.

The projects *Pump station* and *Bulk* are made up by the stub in the property names of the recording: they exist to
give the tests known requirement ids, a second commit, and a model large enough to need several pages.
