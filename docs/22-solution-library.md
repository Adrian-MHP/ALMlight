# 22 Solution library: the reusable building blocks for a customer demo

Ariadne is delivered as a tailored solution per customer ([chapter 1](01-product-concept.md)). Most of what a
customer sees in a first demo is not new code but a combination of building blocks that already exist: a process
template, the views the engine offers for it, a demo dataset, and a trimmed menu. This chapter is the catalogue of
those blocks and the playbook for deriving a customer demo from them quickly. It contains no customer, and the
public repository never will — see [22.6](#226-what-flows-back-and-what-never-does).

| Block | Where it lives | Chapter |
|---|---|---|
| Process templates | `backend/almlight/modules/projects/templates/` | [22.1](#221-process-templates), [07](07-configuration-guide.md) |
| Engine views and their `semantics` keys | `modules/*`, `Semantics` in `metamodel.py` | [22.2](#222-the-engine-views-and-their-semantics-keys) |
| Trimming the menu | `hidden_pages` in the template | [22.3](#223-trimming-the-menu-of-a-demo) |
| Demo datasets | `backend/almlight/seed/` | [22.4](#224-demo-datasets) |
| Derivation playbook | a copy of a tagged master | [22.5](#225-playbook-deriving-a-customer-demo-copy) |

## 22.1 Process templates

A process template ([chapter 7](07-configuration-guide.md)) is the information model of a project: item types and
fields, link types, workflows, the `semantics` bindings and the German labels. Eight are shipped: three general ones and
five of the *Safety & Security* category ([22.1.1](#2211-safety--security-category)). They are chosen
when a project is created (*Process template*) and can be taken over into existing projects additively.

| Template (`key`) | Category | Contains | Use it when |
|---|---|---|---|
| `lean_requirements` — Lean Requirements & Test | general | Requirements with levels, test cases, change requests, controlled documents; one release workflow | The customer starts with requirements, documents and traceability and has not modelled architecture. The smallest model that shows live documents, suspect links and coverage. |
| `systems_engineering` — Systems Engineering (generic) | general | Requirement levels stakeholder → system → module, RFLP architecture (functions and elements), verification, risks and hazards (FMEA, HARA), closed-loop change, features and variants (150 % model), plans, maturity with revisions | The customer builds a technical product and wants the whole engineering backbone: traceability from need to test, change control, variants, BOM, risks. The default. |
| `function_oriented` — Function-Oriented Product Line (generic) | general | Everything of the systems-engineering model that a product line needs, plus compliance requirements, compliance evidence, functional chains, a function shelf and configurations; binds the three function-orientation views | The customer sells configurations of a product line into several markets and has to show mandatory evidence (test reports, analyses, similarity statements) for each: building technology, drives, medical devices, machinery, rail components. The question is *which evidence do we already have for this configuration?* |
| `iso26262_functional_safety` — Functional Safety (ISO 26262, with SOTIF) | safety_security | The backbone, item, hazards with computed ASIL, safety goals, four requirement levels, mechanisms, FMEA, validation, SOTIF items | A road-vehicle function needs hazard analysis and traceability from hazard to test |
| `iso21434_cybersecurity` — Cybersecurity (ISO/SAE 21434, TARA) | safety_security | The backbone, assets, damage and threat scenarios, attack paths, risk values and assurance levels from rating tables, goals, claims, requirements, controls, vulnerabilities | A road-vehicle item needs a threat analysis and risk assessment |
| `iec62443_industrial_security` — Industrial Security (IEC 62443) | safety_security | The backbone, system under consideration, zones and conduits with security levels and gaps, cyber risks, countermeasures, system and component security requirements | An industrial automation system is divided into zones and conduits; the customer imports its requirement catalogue |
| `iec61508_functional_safety` — Functional Safety (IEC 61508, generic) | safety_security | The backbone, equipment under control, hazards with a risk graph, safety functions with required and achieved level, safety requirements, subsystems | A generic safety function needs a risk graph and integrity levels |
| `automotive_safety_security` — Automotive Safety & Security (26262 + 21434) | safety_security | The union of the first two safety templates plus three interaction links | One automotive project carries both disciplines and their interactions |

How the third differs from the second: it adds `compliance_requirement`, `compliance_evidence`,
`functional_chain` and the link types `delivers`, `involves`, `demonstrates`, `based_on` and `offered_on`; fields for
the function kind, owner and shelf status and for the physical tests a test case costs; an `evidence` workflow in
which a second person accepts with a signature; `confirm_min_role: reviewer` on the two evidence links; and an
explicit `semantics` block. It leaves out the ASIL fields and the hazard type, which belong to one industry.

### 22.1.1 Safety & Security category

The five templates of the `safety_security` category are grouped under *Safety & Security* in the project picker, with a
fixed note: they structure the work products of the standards and do not make a product compliant. They are **orientation,
not compliance**: no standard text and no requirement catalogue; the ASIL determination rule (and the safe failure
fraction bands) are reproduced as editable data and must be confirmed against the licensed text; all other rating tables are
own examples that the organisation calibrates ([chapter 23](23-safety-security-library.md)). A demo for
this area shows the chain from hazard or threat to test and the heat map of the rating matrices; the calibrated
copy for a customer follows [22.5](#225-playbook-deriving-a-customer-demo-copy) and stays out of this repository.

A customer template is a copy of one of these with its own key, labels, translations and bindings; it belongs in
`backgroundKnowledge/<customer>/` or a private repository ([22.5](#225-playbook-deriving-a-customer-demo-copy)),
never in `templates/` of this repository.

## 22.2 The engine views and their semantics keys

The engine offers views over the item and link model; each is **offered only where the project's model binds it**
(a page without its bindings shows a notice, an API answers `{"enabled": false}`, an assistant tool is not offered).
The bindings are the `semantics` keys of the information model ([07](07-configuration-guide.md#72-reference)). A
tailored template renames its types and points the engine at them; no code changes.

| View (page) | What it needs in the model | Keys (default) | Chapter |
|---|---|---|---|
| Traceability, coverage | A `verifies` and a `satisfies` link | `verifies_link`, `satisfies_link`, `derives_link`, `test_case_types` | [12](12-engineering-backbone.md) |
| Verification, test runs | Test case type and a test run type | `test_case_types`, `test_run_type`, `test_steps_field` | [12](12-engineering-backbone.md) |
| Risks | A risk type and the mitigation link | `risk_type`, `mitigation_link` | [12](12-engineering-backbone.md) |
| Rating matrices | At least one `matrix` field (found in the model, no `semantics` key) | — | [07](07-configuration-guide.md#721-computed-fields-formula-classify-matrix-scored-options), [23](23-safety-security-library.md) |
| Plans, timeline | Release type, planned link; task type for the timeline | `release_type`, `planned_link`, `subplan_link`, `task_type`, `dependency_link` | [15](15-work-management.md) |
| Variants | Features (category `variability`, a `code` field) and variants (a `selection` field) | `requires_link`, `excludes_link` | [04](04-domain-model.md) |
| Change management | Change request, order, affects link | `affects_link`, `implements_link`, `defect_type` | [12](12-engineering-backbone.md) |
| **Evidence reuse** | An evidence type, a compliance type, the evidence link | `evidence_types`, `compliance_types`, `evidence_link`, `evidence_basis_link`, `physical_tests_field` | [21](21-function-orientation.md) |
| **Functional chains** | The chain type and the ordered step link | `chain_type`, `chain_function_link`, `chain_step_link`, `chain_step_attribute`, `chain_kind_field`, `chain_owner_field`, `function_types`, `realizes_link` | [21](21-function-orientation.md) |
| **The shelf** | The shelf link from a function to a feature, with an offering attribute | `shelf_link`, `shelf_offering_attribute`, `function_kind_field`, `function_owner_field`, `shelf_status_field` | [21](21-function-orientation.md) |

Two settings of the model belong to the same family and are worth knowing when a demo is built:
`confirm_min_role` on a link type (who may clear a suspect link — evidence links should ask for a reviewer) and
`hidden_pages` ([22.3](#223-trimming-the-menu-of-a-demo)).

## 22.3 Trimming the menu of a demo

A first demo should show the story, not every page. `hidden_pages` in the template names the project pages that are
left out of the menu and the app launcher, and the buttons that lead to them disappear; their addresses keep working,
so deep links still open them. The dashboard, the items and the settings cannot be hidden. The names are the path segments under `/p/{key}/`
(`activity`, `documents`, `structure`, `architecture`, `traceability`, `code`, `evidence`, `chains`, `shelf`,
`changes`, `verification`, `risks`, `matrices`, `variants`, `baselines`, `connectors`, `plans`, `timeline`, `boards`,
`timesheet`, `reports`).

```yaml
# a demo that is about evidence reuse: no audit page, Git, connectors, Gantt, boards or time recording
hidden_pages: [activity, code, connectors, timeline, boards, timesheet]
```

Hiding is **presentation only**: the API, the data and the permissions are unchanged, so it is no access control, and
a manager brings a page back in *Settings → Information model*. Say so when it is shown to a customer. The shipped
templates hide nothing.

## 22.4 Demo datasets

A demo dataset is a seed module that builds a believable project through the real services (items, links,
workflow transitions with signatures, test runs, baselines), so that every view has something to show and the audit
trail is genuine. Datasets are loaded at start-up when `ALMLIGHT_DEMO_DATA=true`; each is **idempotent** (it does
nothing if its project exists) and honours `ALMLIGHT_DEMO_SIGN_IN` and `ALMLIGHT_DEMO_OPEN_ROLE`
([operations](08-operations.md)). Everything in them is invented and says so.

| Dataset | Project | Template | Story |
|---|---|---|---|
| `seed/demo.py` | `DEMO` — Smart Sensor Platform | `systems_engineering` | A family of pressure transmitters with variants: requirements, architecture, verification, closed-loop change, risks, plans, diagrams, and test runs from a test specification: a baseline of it, a run template with a selection rule, a pinned run in which one test case has changed since (an *outdated* record). Users `alex`, `rita`, `max`. |
| `seed/climate.py` | `NIM` — Nimbus Climate Controller (fictional demo) | `function_oriented` | A configurable climate controller family sold into five markets. See below. Users `ines`, `paul`, `vera`, `theo`, `mona`. |
| `seed/safety.py` | `HLG` — Halcyon Liftgate Module (fictional demo) | `automotive_safety_security` | A powered liftgate with safety and security in one project: hazardous events that cover QM and ASIL B to D (computed), safety goals down to hardware and software requirements, a threat analysis whose five risks cover every risk value, one retained with a claim and one still to be reduced without a goal (the visible gap), an attack path not yet rated, the interaction links between the two disciplines (one may conflict), five documents (two released with two signatures), and one test run in progress. About 78 items and 180 links. Users `greta`, `malik`, `noor`, `emil`. |

The datasets are independent: they use different users, and loading another does not change the first
project or the access of its users.
A dataset never adopts an account it did not create: if one of the demo user names of a dataset already exists on the
installation and the project does not, the project is not loaded and a warning is logged (no role is granted to that
account). With `ALMLIGHT_DEMO_SIGN_IN=false` the known password of the accounts the seed created is replaced once;
a later start changes nothing and writes no further audit entries.

**The NIM dataset in detail.** Six platforms (Lite, Essential, Standard, Comfort, Smart, Pro), five markets, options
(outdoor housing, humidity sensor, battery backup, energy metering, a display in two sizes) and two feature
constraints; seven stored configurations for fictional customers. Eleven compliance requirements, sixteen pieces of
evidence, fourteen test cases and six test runs. Eight function building blocks with sub-functions, four functional
chains with ordered steps, and a shelf of them on the six platforms. The configurations are chosen so that every
state of [chapter 21](21-function-orientation.md) occurs:

| Configuration | What it shows |
|---|---|
| Pro, EU, without outdoor housing | Everything available; all 14 physical tests reused |
| Pro, North America, outdoor housing | The base evidence is reused; three requirements for the outdoor housing are in progress (one report in review, two in work), five physical tests are open; one test run failed and has a defect |
| Pro, UK, outdoor housing and 7-inch display | Evidence that *exists but only for another configuration* (the report for the smaller display), a requirement still in progress, three to be demonstrated anew |
| Essential, Japan; Standard, UK | Pre-certified: a package accepted for the whole platform, all evidence reusable |
| Comfort, EU | Evidence in every state, including one suspect link that sends a requirement to *recheck* |
| Smart, Japan (offer) | No evidence at all: all eight requirements missing, 14 physical tests open |

Of the four chains, the safety, control and power paths are complete or nearly so; the outdoor chain is broken in
several places (two tests have not passed, three requirements have evidence that is not yet accepted, a requirement has
no test). The shelf has all
four cell statuses (available, partial, missing, none) and the three offerings (standard, option, premium); the Lite
platform has no configuration yet, so its cells say *nothing to judge*. The expected numbers are written out and
checked in `backend/tests/test_climate_seed.py` and `e2e/test_functional_ui.py`.

**Rules for a dataset in this repository.** Invent the domain, the companies and the people and mark customers
"(fictional)"; quote no regulation text and name no clause number, part number or report number (the labels of a
template may name the standards it is oriented to; the data does not); build everything through the
services, in an order that respects frozen items (links first, then the lifecycles); give it a test that checks the
numbers by hand-calculation and that a second run changes nothing.

## 22.5 Playbook: deriving a customer demo copy

A customer demo is a **copy of a tagged master**, not a branch with a long life and not a change to the master.

1. **Fork from a tag.** Take the master at a released tag (`git archive`, without history) into a private
   repository. Do not follow the master's head: take the next tag deliberately.
2. **Record the origin in `UPSTREAM.md`.** Source repository, tag and commit, date, how the copy was made, and a
   table of every file that differs from the master (changed, new) with one column that says whether it could flow
   back into the master. Keep it current in the same commit as the change. It is what makes the next take-over
   a file comparison instead of an archaeology.
3. **Start from the closest template.** Copy `function_oriented.yaml` (or `systems_engineering.yaml`) to the
   customer's own key and label. Rename types and labels to the customer's language, add the fields the story needs,
   point `semantics` at the renamed keys, add translations for every label. Keep every key the engine relies on
   (comments in the template say which). Set `hidden_pages` to the pages the story needs.
4. **Write a fictional seed for it.** Start from `seed/climate.py`: same mechanics, the customer's domain made up
   (their *kind* of product, invented names, no real numbers). One story, a handful of configurations, each showing
   one state. Test the numbers by hand.
5. **Keep the code as it is.** If the story needs behaviour the master does not have, first ask whether the model
   can express it ([chapter 7](07-configuration-guide.md)); if not, whether it is useful to every customer. Only then
   is it a feature, and it is built in the master ([22.6](#226-what-flows-back-and-what-never-does)).
6. **Run the gates of the master** in the copy: backend tests, lint, front-end build, browser tests. A demo whose
   tests are red is not shown.
7. **Operate it separately**: its own compose project name, ports and database, so it runs next to the master.

Keep the customer's material out of the public repository: customer analyses, requirements, names, part numbers and
the customer template stay in `backgroundKnowledge/<customer>/` or the private copy.

## 22.6 What flows back, and what never does

| Flows back into the master | Stays in the copy |
|---|---|
| A generic engine capability found while building the demo (a view, a semantics key, a link-type setting) | The customer's template, labels and translations |
| Its tests, German strings, documentation chapter and ADR, written in neutral terms | The fictional seed in the customer's domain |
| A neutral template or dataset that other demos can start from | Compose, port and project-name changes |
| Fixes to the master found on the way | Customer analyses, fit-gap and demo scripts |

How: build the capability so that it binds to the model through `semantics` and does not name a customer's types;
take the files out of the copy using the `UPSTREAM.md` table; rewrite examples, tests and texts against a neutral
template and dataset; run the gates; let the maintainer commit. The capability then reaches the next tag, and the
copy takes it over with the file comparison of step 2. Function orientation ([21](21-function-orientation.md),
[ADR-0036](adr/0036-function-orientation-as-views.md)) is the first example: it was built in a customer demo and
reached the master this way, together with `hidden_pages` and `confirm_min_role`.

A capability that is right for one customer only is not taken into the master: it stays an overlay in the copy, or it
is declined — best practice over wish lists.

## 22.7 What the library does not contain

- Customer templates, customer datasets, customer names or analyses (22.6).
- A second code base per customer: there is one master, and a demo is a copy of a tag of it.
- Access control through `hidden_pages`: it trims the menu, nothing more.
- Dataset generators: the datasets are written by hand so that their numbers can be checked.
