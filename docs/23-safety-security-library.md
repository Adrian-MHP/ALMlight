# 23 Safety & security library: process templates oriented to standards

The *Safety & Security* category of the project picker holds five process templates for the engineering of safety-related
and security-related products. They are **orientation, not compliance**: each one gives a project the item types, fields,
links, workflows and rating tables that the work products of a standard call for, so that the work is traceable from the
hazard or the threat down to the test. They do not make a product compliant with anything. The organisation's process, its
evidence and its independent assessment do that. They ship **no text of any standard** and no requirement catalogue.

| Template (`key`) | Oriented to | Use it when |
|---|---|---|
| [`iso26262_functional_safety`](#232-functional-safety-iso-26262-with-sotif) | ISO 26262, ISO 21448 | A road-vehicle function needs hazard analysis, safety goals and the requirement levels down to hardware and software |
| [`iso21434_cybersecurity`](#233-cybersecurity-isosae-21434-tara) | ISO/SAE 21434 | A road-vehicle item needs a threat analysis and risk assessment, assurance levels and vulnerability handling |
| [`iec62443_industrial_security`](#234-industrial-security-iec-62443) | IEC 62443-3-2, 3-3, 4-2 | An industrial automation and control system is divided into zones and conduits with security levels |
| [`iec61508_functional_safety`](#235-functional-safety-iec-61508-generic) | IEC 61508 | A generic electrical, electronic or programmable safety function needs a risk graph and integrity levels |
| [`automotive_safety_security`](#236-automotive-safety--security-26262--21434) | ISO 26262, ISO 21448, ISO/SAE 21434 | One automotive project carries both disciplines and their interactions |

[ADR-0039](adr/0039-safety-and-security-template-family.md) records the decision; the engine features the templates rely on
(rating matrices, scored options, the category) are in [chapter 7.2.1](07-configuration-guide.md#721-computed-fields-formula-classify-matrix-scored-options)
and [ADR-0038](adr/0038-rating-matrices-scored-options-and-template-categories.md).

## 23.1 What every template has in common

- **The backbone of the systems-engineering template**, unchanged: specifications and headings (live documents), functions,
  system elements, interfaces, architecture diagrams, test cases, test runs and run templates, problem reports, change
  requests and change orders, releases and tasks, with every link and workflow the engine uses for documents, verification,
  change control, planning, imports and the architecture editor. A change to the backbone is a change to all five.
- **Two added workflows.** *Analysis item lifecycle* (draft, in review, approved, obsolete) for hazards, scenarios and
  validation records: approval by a reviewer with a signature, never by the author. *Assessed document (two approvals)* for
  the specification type (plans, concepts, reports, cases): two independent approvals with signatures, no self-approval, and
  release only when everything the document contains is released. Independence beyond the four-eyes rule (for example the
  independence levels of confirmation measures) is **not** modelled.
- **No variants, no function views.** The 150 % variant model and the function-orientation views are not part of these
  templates: the variants page is hidden, and the evidence, chain and shelf views stay off.
- **Ratings that cross item types are copies.** The impact level of a damage scenario, the feasibility of an attack path or the
  required integrity level of a hazard is entered again on the item that uses it, and a **suspect link** to the source item
  marks the copy for review when the source changes (items are immutable versions, [ADR-0003](adr/0003-immutable-item-versions.md)).
  Nothing is rolled up from other items automatically.
- **German labels** for every label, help text, description, option, state, transition and link, in the template's own
  `translations`.
- **Rating tables are examples.** Every rating table and every scored option list says so in its help text and in the
  template description: *example per the organisation's risk policy, calibrate before use*. See [23.7](#237-calibrating-a-table).

### Review before use

The calibration values and many labels are written by the modeller, not copied from a standard. **Before a template is used
for a customer, a person who holds the licensed standards compares the example tables and labels with the standard and the
organisation's method**: the attack-potential factors, their step labels and scores, the impact categories, the feasibility
bands, the assurance-level grid, the risk tables, the risk graph and its labels, the safe failure fraction bands, the
foundational-requirement titles and the analysis stages of IEC 62443, the S, E and C help lines of ISO 26262, and the ASIL
formula and bands. The ASIL formula and bands of the hazard type and the safe failure fraction bands reproduce the standards'
rules as editable data and must be confirmed against the licensed text; the other rating tables are the modeller's own
examples. A template is not released to a customer project before that review is documented.

## 23.2 Functional safety (ISO 26262, with SOTIF)

**Purpose.** Item definition, hazard analysis and risk assessment with a **computed ASIL**, safety goals, the requirement levels
(functional, technical, hardware, software), safety mechanisms, FMEA, safety validation, and the three SOTIF item types.

```mermaid
flowchart LR
  ITM[Item] --- FN[Function / element]
  HAZ[Hazard] -- risk for --> FN
  HAZ -- mitigated by --> SG[Safety goal]
  FSR[Functional safety req.] -- derives from --> SG
  TSR[Technical safety req.] -- derives from --> FSR
  HW[Hardware / software safety req.] -- derives from --> TSR
  SE[Element / mechanism] -- satisfies --> HW
  TC[Test case] -- verifies --> HW
  SV[Safety validation] -- validates --> SG
  TRC[Triggering condition] -- triggers --> FIN[Functional insufficiency] -- leads to hazard --> HAZ
```

**Item types** (prefix): item (ITM), hazard (HAZ), safety goal (SG), functional / technical / hardware / software safety
requirement (FSR, TSR, HWSR, SWSR), safety mechanism (SM), system requirement (SYS), safety validation (SVAL), triggering
condition (TRC), functional insufficiency (FIN), SOTIF scenario (SCN), risk (RSK, FMEA), plus the backbone.

**The ASIL.** The hazard type has the integer classes S (0-3), E (0-4) and C (0-3), a rationale per class, the computed
`asil_score` and the classified `asil`. The formula `min(s,1) * min(e,1) * min(c,1) * (s+e+c)` with the bands 7 / 8 / 9 / 10 is
the established way to express the determination as data; it reproduces the standard's rule, so it **must be confirmed against
the licensed text** ([Review before use](#review-before-use)). The class help texts are short paraphrases; the project defines
its classes in its safety plan. ASIL decomposition is modelled as plain fields (`asil_origin`, `decomposition_partner_asil`,
`independence_argument`) and the link `decomposed_with`; the permitted pairs are **not** checked by the tool.

**Calibration.** The template has no rating table. If the organisation's rule differs, edit the bands of `asil` and the formula
of `asil_score` ([23.7](#237-calibrating-a-table)).

**Gap queries** (item list, query text):

| Question | Query |
|---|---|
| Hazard without a safety goal | `type:hazard NOT link.mitigated_by.out:*` |
| Safety goal without a derived requirement | `type:safety_goal NOT link.derives_from.in:*` |
| Requirement without a test | `type:(functional_safety_requirement OR technical_safety_requirement OR hardware_safety_requirement OR software_safety_requirement) NOT link.verifies.in:*` |
| Goal not validated | `type:safety_goal NOT link.validates.in:*` |
| Decomposed requirement without an argument | `asil_origin:(a OR b OR c OR d) NOT independence_argument:*` |

**Claims and limits.** The template does not check that a requirement derives from the right level (the engine's link rule is a
set of allowed source types and a set of allowed target types, not a pair), does not compute a goal's ASIL from its hazards, and
does not model confirmation measures or the safety case argument. Use the queries above and the review workflow.

**medini analyze.** The hazard type keeps the field keys the HARA import fills (`malfunction`, `operational_situation`,
`hazardous_event`, `s`, `e`, `c`, `external_id`); the safety goal type receives the goals (ASIL, safe state, FTTI) and the import
suggests it automatically; the link `mitigated_by` goes from the hazard to the goal. FMEA worksheets fill the `risk` type.
The ASIL in the file is checked against the computed one and differences are reported.

## 23.3 Cybersecurity (ISO/SAE 21434, TARA)

**Purpose.** The threat analysis and risk assessment as a chain of items: assets, damage scenarios (rated in four impact
categories), threat scenarios, attack paths (rated by attack potential), the risk row with a **risk value** from a table, the
treatment decision, cybersecurity goals with a **cybersecurity assurance level (CAL)**, claims, requirements, controls,
vulnerabilities (with the severity band of a base score) and software components.

```mermaid
flowchart LR
  ITM[Item] --- AST[Asset]
  DMG[Damage scenario] -- concerns asset --> AST
  THR[Threat scenario] -- threatens --> AST
  THR -- leads to --> DMG
  ATK[Attack path] -- realizes threat --> THR
  CRK[Cybersecurity risk] -- assesses --> THR
  CRK -- rated for --> DMG
  CRK -- feasibility from --> ATK
  CSG[Goal] & CSC[Claim] & CTL[Control] -- addresses --> CRK
  CSR[Requirement] -- derives from --> CSG
  CTL -- satisfies --> CSR
  TC[Test case] -- verifies --> CSR
  VUL[Vulnerability] -- affects component --> SBOM[Software component]
```

**Item types.** item (ITM), asset (AST), damage scenario (DMG), threat scenario (THR), attack path (ATK), cybersecurity risk
(CRK), goal (CSG), claim (CSC), requirement (CSR), control (CTL), vulnerability (VUL), software component (SBOM), plus the
backbone. There is no FMEA risk type, so the Risks page is hidden; the risk values are on the **Rating matrices** page.

**The computed chain** (all values are examples):

1. Damage scenario: four impact categories with scored options (negligible 0, moderate 1, major 2, severe 3, default
   negligible) give `impact_overall` (the maximum) and `impact_level` (bands).
2. Attack path: five factors with scored options (elapsed time, expertise, knowledge, window of opportunity, equipment) give
   `attack_potential` (the sum) and `attack_feasibility_ap` (bands: 0-4 high, 5-9 medium, 10-13 low, 14 and more very low).
   A missing factor leaves the potential empty: the path is *not rated*, it is never rated wrongly.
3. Risk row: `impact_level` and `attack_feasibility` are **copied** from the linked damage scenario and attack path (the links
   `rated_for` and `feasibility_from` turn suspect when those change); the matrix gives `risk_value` (1 to 5). The
   residual risk uses the same table with `residual_feasibility`.
4. Goal: `impact_level` and `attack_vector` give the assurance level `cal` from a second table; the requirement copies it.
5. Vulnerability: `cvss_base` gives `cvss_severity` (none, low, medium, high, critical); the CVE and weakness identifiers are
   pattern-checked.

The threat scenario carries `unece_category`, short labels for the threat groups of the vehicle cybersecurity regulation;
**map them to the current regulation text**.

**Calibration.** Replace the scores of the factor options, the feasibility bands, the risk table and the CAL grid
([23.7](#237-calibrating-a-table)). The risk table and the CAL grid are the **Rating tables** of Settings → Information model.

**Gap queries.**

| Question | Query |
|---|---|
| Risk to be reduced that no goal or control addresses | `type:cs_risk treatment:reduce NOT link.addresses.in:*` |
| Risk to be retained or shared without a claim | `type:cs_risk treatment:(retain OR share) NOT link.addresses.in:*` |
| Risk not yet rated | `type:cs_risk NOT risk_value:*` |
| Threat scenario without an attack path | `type:threat_scenario NOT link.realizes_threat.in:*` |
| Goal without a requirement | `type:cybersecurity_goal NOT link.derives_from.in:*` |
| Requirement without a test | `type:cybersecurity_requirement NOT link.verifies.in:*` |
| Open high or critical vulnerability | `type:vulnerability cvss_severity:(high OR critical) triage:(not_assessed OR exploitable OR under_analysis)` |

The queries cannot tell *which* type addresses a risk (a goal, a claim or a control); the rule "reduce needs a goal, retain or
share needs a claim" is a review step, not a guard.

**Claims and limits.** The three approaches for rating feasibility are not all computed: the attack potential is; the vector
and the base score are inputs. Post-development clauses (monitoring, incident response) are covered only by the vulnerability
and component types.

## 23.4 Industrial security (IEC 62443)

**Purpose.** The system under consideration, divided into **zones and conduits**, each with a target security level (SL-T), an
achieved level (SL-A) and, for components, a capability level (SL-C) **per foundational requirement**; cyber risks rated from
a table; countermeasures; and the system-level and component-level security requirements allocated to zones.

```mermaid
flowchart LR
  SUC[System under consideration] --- ZON[Zone] & CND[Conduit]
  AST[Asset] -- in zone --> ZON
  CND -- connects zone --> ZON
  CRR[Cyber risk] -- assesses --> ZON
  CTM[Countermeasure] -- addresses --> CRR
  SSRQ[System security req.] -- allocated to --> ZON
  CSRQ[Component security req.] -- derives from --> SSRQ
  CSRQ -- allocated to --> SE[Component]
  CTM -- satisfies --> CSRQ
  TC[Test case] -- verifies --> SSRQ
```

**Item types.** system under consideration (SUC), zone (ZON), conduit (CND), asset (AST), cyber risk (CRR), system security
requirement (SSRQ), component security requirement (CSRQ), countermeasure (CTM), system requirement (SYS), system element
(component, with the capability levels), plus the backbone.

**Security levels.** Zones and conduits have 14 integer fields `sl_t_fr1..7` and `sl_a_fr1..7` (0-4; the foundational
requirements are named in the labels). `sl_gap` is the largest shortfall (target minus achieved) over the seven; it is
**empty until all fourteen values are given**; `sl_status` classifies it as *target met* or *gap*. The system element carries
`sl_c_fr1..7` and `sl_c_max`.

**The requirement catalogues are imported by the customer.** The template ships **no requirement text**. The customer imports
its licensed catalogue (CSV, Excel or ReqIF, [chapter 17](17-code-and-connectors.md)) into the two requirement types; `sr_id` and
`cr_id` are pattern-checked (`SR 1.1`, `CR 2.12`), `foundational_requirement` and `min_sl` classify. Which requirements apply at
which target level is a rule across items that the tool does not evaluate.

**Calibration.** The cyber-risk table (likelihood times consequence, five by five) is an example; replace it
([23.7](#237-calibrating-a-table)).

**Gap queries.** Zone with a gap: `type:(zone OR conduit) sl_status:gap`; zone without a risk assessment:
`type:zone NOT link.assesses.in:*`; zone without allocated requirements: `type:zone NOT link.allocated_to.in:*`; countermeasure
not implemented: `type:countermeasure status:planned`; risk to be reduced and untreated:
`type:cyber_risk risk_decision:reduce NOT link.addresses.in:*`.

**Claims and limits.** Not modelled: the programme and management requirements of the 62443-2 series, the automatic selection
of requirements by security level, a diagram viewpoint for zones and conduits (the free architecture viewpoint works).

## 23.5 Functional safety (IEC 61508, generic)

**Purpose.** The equipment under control and its control system, hazards classified for a **risk graph** that gives the required
safety integrity level, **safety functions** with the required and the achieved level and the gap between them, safety
requirements, subsystems with their architectural parameters, validation.

```mermaid
flowchart LR
  EUC[Equipment under control] --- HAZ[Hazard]
  SF[Safety function] -- addresses --> HAZ
  SRQ[Safety requirement] -- derives from --> SF
  SE[Subsystem] -- satisfies --> SF
  TC[Test case] -- verifies --> SRQ
  SV[Safety validation] -- validates --> SF
```

**The risk graph** is a chain of three tables: consequence, frequency and avoidance classes give an exposure path, the path
and the consequence give a risk graph node, the node and the demand rate give the **required safety integrity level**
(no safety requirement, no risk reduction needed, SIL 1 to 4, or *not covered by one safety function; extra measures
needed*). The option labels (consequence 1-4, exposure low/high, avoidance possible/hardly possible, demand rate
low/medium/high) are neutral words, not the lettering of the standard. A risk graph has to be calibrated per application:
**all three tables are the modeller's own examples**, marked as such in their help text.

**Gap.** `required_sil` and `achieved_sil` of a safety function carry the scores 0-4, which are **examples** too; `sil_gap` is required minus achieved and
`sil_status` says *required level reached* or *not reached*; both stay empty until the achieved level is entered.

**Subsystems.** The system element carries subsystem type (A or B), systematic capability, hardware fault tolerance, the safe
failure fraction in percent and its band (below 60, 60-90, 90-99, 99 and more), and an `achieved_sil`.
**The architectural constraints are not shipped**: the table that gives the highest level a subsystem may claim from its
fraction and tolerance is the organisation's own, and it checks the subsystem against it.

**Calibration.** Replace the three tables ([23.7](#237-calibrating-a-table)) and, if the organisation's bands differ, the bands of
`sff_band`.

**Gap queries.** Hazard without a safety function: `type:hazard NOT link.addresses.in:*`; function below its level:
`type:safety_function sil_status:not_met`; function not assessed: `type:safety_function NOT achieved_sil:*`; function not
validated: `type:safety_function NOT link.validates.in:*`.

**Claims and limits.** Not modelled: failure-rate calculations, proof-test modelling beyond one field, lifecycle phase gating.

## 23.6 Automotive safety & security (26262 + 21434)

**Purpose.** One project for an item that needs both disciplines: one traceability graph, one baseline, one audit trail, and the
interface between them, which is where the work is hardest: a damage scenario that causes a hazardous event, a threat that
could violate a safety goal, a security requirement that supports or conflicts with a safety requirement.

The template is the **mechanical union** of the two templates above, plus three links:

| Link | From, to | Use |
|---|---|---|
| `safety_impact_on` | damage scenario, hazard | The safety consequence of a security damage; suspect when the hazard changes |
| `could_violate` | threat scenario, safety goal | A threat that could defeat a goal; suspect when the goal changes |
| `interacts_with` | cybersecurity goal / requirement and safety goal / requirement / mechanism, both directions | Attribute *interaction* (supports, may conflict, needs review) and *resolution* |

Both stakeholder types (safety goal and cybersecurity goal) start the trace. The FMEA risk type is kept, so both the Risks page
and the Rating matrices page are offered. Types that both parts have (item, system element, test case, specification) carry the
fields of both. Because the engine's link rule is a set of source types and a set of target types, a union lets a requirement
of one discipline derive from a goal of the other; use `interacts_with` for that relationship and review it.

**Gap queries.** Damage scenario without a safety assessment: `type:damage_scenario NOT link.safety_impact_on.out:*` (when the
asset is safety relevant); conflicts to resolve: `type:(cybersecurity_requirement OR cybersecurity_goal) link.interacts_with.out:*`
and then the *interaction* attribute in the link list; the gap queries of 23.2 and 23.3 apply unchanged.

**Demo project HLG.** With `ALMLIGHT_DEMO_DATA=true` the start-up also loads *Halcyon Liftgate Module (fictional demo)*, a powered
liftgate built from this template ([22.4](22-solution-library.md#224-demo-datasets); users `greta`, `malik`, `noor`, `emil`, password
`demo1234` unless sign-in is switched off). In a customer demo it shows, in this order: six hazardous events whose ASIL the engine
computes from S, E and C (QM, B, C and D occur), the safety goals with safe state and FTTI and the chain down to hardware and software
requirements; the Rating matrices page with five cybersecurity risks spread over the risk values and the *Initial / After treatment*
switch moving them; the gap queries of this chapter finding one risk to be reduced that has no goal yet and one attack path that is
not rated; the interaction links (a damage scenario that causes a hazardous event, a threat that could violate a safety goal, one
security requirement that may conflict with a safety requirement, with its open resolution); and documents that release only with two
signatures and only when everything they contain is released (the item definition and the HARA report are released, the TARA report
is held back by its open items). Everything is invented; the ratings are the examples of this template, not a statement of compliance.

**Keeping it a union.** `tests/test_safety_templates.py` checks that every type, link and field of the two parts is in this
template, with the same prefixes and workflows. Change the parts first, then this file.

## 23.7 Calibrating a table

A rating table is data in the information model. To replace an example:

1. *Settings → Information model → Rating tables* shows each table as a grid; read it with the person who owns the method.
2. *Edit as JSON* (or `PUT /api/v1/projects/{key}/config`). Change the **result** in a cell of `matrix.table`, the **score**
   (`value`) of an option, or the **bands** of a `classify`. Keep the option keys: renaming or removing an option that a table
   uses is refused, and so is a table that is not complete (every row option times every column option has a result).
3. Keep options in **ascending** order (they drive the sort order and the colours of the heat map) and the table non-decreasing
   along both axes unless the method says otherwise; the shipped templates are tested for this.
4. Existing items are **not recalculated** when the model changes; they are refreshed when saved again, and the Rating
   matrices page reports them as *stale*.
5. A new risk policy changes the template, not the engine: keep the customer's calibrated copy in `backgroundKnowledge/<customer>/`
   or the customer's deployment overlay, never in this repository.

Adding a field, an option or a table to a live project is **additive** ([7.5](07-configuration-guide.md#75-changing-the-model-of-a-live-project)); changing a
score or a cell value changes what new saves compute but needs no migration of stored data; renaming or removing a key does.

## 23.8 What the family leaves out

No standard text and no requirement catalogue. The ASIL determination rule (and the safe failure fraction bands) are
reproduced as editable data and must be confirmed against the licensed text; all other rating tables are own examples.
No compliance or certification claim anywhere. No
roll-up of ratings across items (copies and suspect links instead), no visual table editor, no ASIL decomposition check
(the pair table needs the review of a safety manager), no safety-case argument modelling, no confirmation-measure independence,
no FMEDA or failure-rate mathematics, no 62443-2-1 programme requirements, no 21434 post-development clauses beyond
vulnerabilities, no ISO 14971 template (the matrix serves it; a template for it is a customer item).
