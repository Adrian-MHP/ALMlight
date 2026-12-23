// Types mirroring the REST API (see /api/v1/docs).

export type Role = "viewer" | "contributor" | "reviewer" | "manager";

export interface UserRef {
  id: string;
  username: string;
  display_name: string;
}

export interface Me {
  id: string;
  username: string;
  display_name: string;
  email: string | null;
  is_admin: boolean;
  projects: Record<string, Role>;
  locale?: "en" | "de" | null;
}

export interface Page<T> {
  items: T[];
  total: number;
  limit: number;
  offset: number;
}

export interface Project {
  id: string;
  key: string;
  name: string;
  description: string | null;
  template_key: string;
  config_version: number;
  open_role: string | null;
  role: Role | null;
  created_at: string;
  /** The project's default information classification (a key of `markings`); null = unmarked. A label, no access control. */
  marking?: string | null;
  /** The model's marking levels, lowest first. */
  markings?: MarkingLevel[];
  /** The item field that carries an item's own marking. */
  marking_field?: string | null;
}

/** One level of information classification; `color` is a Mantine colour name, `text` the longer line for banners and headers. */
export interface MarkingLevel { key: string; label: string; color: string; text?: string | null }

export interface TemplateInfo {
  key: string;
  label: string;
  description: string | null;
  item_types: string[];
  /** How the template is grouped in the picker; "general" when the server does not say. */
  category?: "general" | "safety_security";
  /** The standards the template is oriented to (free labels). */
  standards?: string[];
}

// --- information model ---------------------------------------------------------------------

export type FieldType =
  | "string" | "text" | "integer" | "number" | "boolean" | "date" | "enum" | "multienum" | "tags" | "user" | "url"
  | "steps" | "diagram" | "keyvalue";

/** One pair of a `keyvalue` field (e.g. a test run parameter OS = Linux). */
export interface KeyValue { key: string; value: string }

export interface EnumOption {
  key: string;
  label: string;
  color?: string | null;
  /** The score of the option; a formula that reads the enum field computes with it. */
  value?: number | null;
}

/** A computed enum: the result is `table[row option][column option]` of two enum fields of the same type. */
export interface MatrixDef {
  rows: string;
  cols: string;
  table: Record<string, Record<string, string>>;
  after?: string | null;
}

export interface FieldDef {
  key: string;
  label: string;
  type: FieldType;
  required: boolean;
  options: EnumOption[];
  default: unknown;
  pattern?: string | null;
  help?: string | null;
  min?: number | null;
  max?: number | null;
  formula?: string | null;
  classify?: { field: string; bands: [number, string][] } | null;
  matrix?: MatrixDef | null;
}

export interface TestStep { step: string; expected: string }

export interface StateDef {
  key: string;
  label: string;
  category: string;
  initial: boolean;
  frozen: boolean;
  released: boolean;
  implementation_open: boolean;
  color?: string | null;
}

export interface ApprovalDef {
  roles: Role[];
  count: number;
  signature: boolean;
  allow_self_approval: boolean;
  reject_to?: string | null;
}

export interface TransitionDef {
  key: string;
  label: string;
  from: string[];
  to: string;
  min_role: Role;
  approval?: ApprovalDef | null;
  signature: boolean;
  comment_required: boolean;
  guards: string[];
  effects: string[];
}

export interface WorkflowDef {
  key: string;
  label: string;
  states: StateDef[];
  transitions: TransitionDef[];
}

export type ItemCategory = "requirement" | "architecture" | "verification" | "change" | "document" | "variability" | "risk"
  | "planning" | "other";

export interface ItemTypeDef {
  key: string;
  label: string;
  prefix: string;
  category: ItemCategory;
  description?: string | null;
  icon?: string | null;
  color?: string | null;
  workflow?: string | null;
  change_controlled: boolean;
  document: boolean;
  fields: FieldDef[];
}

export interface LinkTypeDef {
  key: string;
  label: string;
  reverse_label: string;
  description?: string | null;
  sources: string[];
  targets: string[];
  structural: boolean;
  acyclic: boolean;
  suspect_on_target_change: boolean;
  editable_on_frozen_source: boolean;
  /** Lowest project role that may confirm a suspect link of this type (default contributor). */
  confirm_min_role?: Role;
  attributes: FieldDef[];
}

export interface Semantics {
  /** The choice field of the item types whose options are marking levels (docs/04). */
  marking_field?: string | null;
  /** A project that sets this uses local language models only (assistant and derivation proposals). */
  local_models_only?: boolean;
  affects_link: string;
  implements_link: string;
  verifies_link: string;
  satisfies_link: string;
  derives_link: string;
  requires_link: string;
  excludes_link: string;
  heading_type: string | null;
  test_case_types: string[];
  test_run_type: string | null;
  stakeholder_types: string[];
  element_types: string[];
  test_steps_field: string;
  defect_type: string | null;
  risk_type: string | null;
  mitigation_link: string;
  release_type: string | null;
  planned_link: string;
  subplan_link?: string;
  dependency_link?: string;
  task_type?: string | null;
  estimate_field?: string;
  capacity_field?: string;
  shelf_link?: string;
  shelf_offering_attribute?: string;
  chain_type?: string | null;
  chain_step_link?: string;
  evidence_types?: string[];
  compliance_types?: string[];
  evidence_link?: string;
  /** Item type of run templates; null or an unknown type switches templates off. */
  test_run_template_type?: string | null;
  test_run_template_link?: string;
  test_run_parameters_field?: string;
  /** Item fields shown as columns of the BOM, and the numeric ones summed over the structure. */
  bom_columns?: string[];
  bom_rollup_fields?: string[];
  /** Several structures over the same items (engineering, manufacturing ...); absent = one implicit view. */
  bom_views?: BomViewDef[];
}

/** A structure view: the structural link types its lines are made of. The first view is the default. */
export interface BomViewDef { key: string; label: string; links: string[] }

export interface ProjectConfig {
  key: string;
  label: string;
  description?: string | null;
  version: number;
  revision_scheme: "letters" | "numbers";
  item_types: ItemTypeDef[];
  link_types: LinkTypeDef[];
  workflows: WorkflowDef[];
  semantics: Semantics;
  translations?: Record<string, Record<string, string>>;
  /** Project pages left out of the navigation, by path segment (the API stays complete). */
  hidden_pages?: string[];
  /** Derivation rules of the model (docs/24); the Derive dialog is offered only when there are any. */
  derivation_rules?: { key: string; label: string; description?: string | null }[];
  derivation_model?: { label: string; description?: string | null } | null;
  /** Levels of information classification in ascending order; absent or empty = the model has none. */
  markings?: MarkingLevel[];
}

// --- items --------------------------------------------------------------------------------

export interface Lifecycle {
  state: string | null;
  label: string | null;
  category: string | null;
  color: string | null;
  frozen: boolean;
  released: boolean;
}

export interface Item {
  id: string;
  key: string;
  project_key: string;
  type_key: string;
  title: string;
  lifecycle: Lifecycle;
  revision: string;
  iteration: number;
  version: string;
  version_no: number;
  fields: Record<string, unknown>;
  applicability: string | null;
  owner: UserRef | null;
  updated_at: string;
  created_at?: string | null;
  author?: UserRef | null;
}

export interface Attachment {
  id: string;
  filename: string;
  content_type: string;
  size: number;
  sha256: string;
  uploaded_by?: string | null;
  uploaded_at?: string | null;
  revision: number;
  comment?: string | null;
  checked_out_by?: UserRef | null;
  checked_out_at?: string | null;
  checkout_note?: string | null;
}

export interface FileRevision extends Omit<Attachment, "uploaded_by"> {
  uploaded_by: UserRef | null;
  version_no: number;
  item_version: string;
}

export interface MyCheckout {
  project: string; item_key: string; item_title: string; attachment_id: string; filename: string;
  revision: number; note: string | null; checked_out_at: string;
}

export interface ItemDetail extends Item {
  description: string;
  content_hash: string;
  attachments: Attachment[];
  released_version: string | null;
  created_by: UserRef | null;
  created_at: string;
  updated_by: UserRef | null;
  change_order: string | null;
}

export interface Version {
  version_no: number;
  version: string;
  revision: string;
  iteration: number;
  kind: string;
  title: string;
  description: string;
  fields: Record<string, unknown>;
  applicability: string | null;
  attachments: Attachment[];
  state: string | null;
  change_note: string | null;
  change_order: string | null;
  created_by: UserRef | null;
  created_at: string;
  released: boolean;
}

export interface Change {
  field: string;
  old: unknown;
  new: unknown;
  diff?: string[];
  html_diff?: string;
}

export interface HistoryEntry {
  id: number;
  redacted?: boolean;
  ts: string;
  actor: string | null;
  action: string;
  summary: string;
  details: Record<string, unknown>;
}

/** The other end of a cross-project link in a project the signed-in user cannot read: only the project is named. */
export interface RedactedRef { project: string; redacted: true }
export const isRedacted = (x: unknown): x is RedactedRef => typeof x === "object" && x !== null && (x as RedactedRef).redacted === true;

export interface LinkView {
  id: string;
  type: string;
  label: string;
  direction: "outgoing" | "incoming";
  position: number | null;
  attributes: Record<string, unknown>;
  applicability: string | null;
  suspect: boolean;
  suspect_reason: string | null;
  other: Item | RedactedRef;
}

export interface TransitionOption {
  key: string;
  label: string;
  to: string;
  to_label: string;
  min_role: Role;
  allowed: boolean;
  blocked_by: string[];
  comment_required: boolean;
  signature: boolean;
  approval: ApprovalDef | null;
  pending_request_id: string | null;
}

export interface ApprovalRequest {
  id: string;
  project_key: string;
  item_key: string;
  item_title: string;
  item_type: string;
  transition: string;
  label: string;
  from_state: string;
  to_state: string;
  version_no: number;
  status: "pending" | "approved" | "rejected" | "cancelled";
  required: number;
  roles: Role[];
  signature_required: boolean;
  comment: string | null;
  requested_by: UserRef | null;
  created_at: string;
  resolved_at: string | null;
  votes: { user: UserRef | null; decision: string; comment: string | null; signed: boolean; meaning: string; at: string }[];
  can_vote: boolean;
  cannot_vote_reason: string | null;
}

export interface Comment {
  id: string;
  author: UserRef | null;
  body: string;
  created_at: string;
}

export interface ExternalRef {
  id: string;
  system: string;
  kind: string;
  external_id: string;
  url: string | null;
  title: string | null;
  status: string | null;
  data: Record<string, unknown>;
  updated_at: string;
}

export interface TreeNode extends Item {
  description?: string;
  link?: { id: string; type: string; position: number | null; attributes: Record<string, unknown>; applicability: string | null; suspect: boolean };
  children: TreeNode[];
  redacted?: boolean; // a node of a project the user cannot read: only `project` (and `link`) is set
  project?: string;
}

export interface ImpactResult {
  root: string;
  count: number;
  by_type: Record<string, number>;
  redacted?: number;
  impacted: { item: Item | RedactedRef; depth: number; via: string; via_item: string | null; relation: "depends" | "where_used" }[];
}

export interface SuspectLink {
  link_id: string;
  type: string;
  source: string;
  source_title: string;
  target: string | RedactedRef;
  target_title: string | null;
  reason: string | null;
  since: string | null;
}

export interface Baseline {
  id: string;
  name: string;
  description: string | null;
  scope: string | null;
  revision_rule: "latest" | "released";
  item_count: number;
  link_count: number;
  created_by: UserRef | null;
  created_at: string;
}

export interface BaselineDetail extends Baseline {
  items: { id: string; key: string; type_key: string; title: string; version: string; version_no: number; state: string | null; current_version: string; deleted: boolean }[];
}

export interface BaselineCompare {
  from: { id: string; name: string };
  to: { id: string | null; name: string };
  items: {
    added: { key: string; type_key: string; title: string; version: string }[];
    removed: { key: string; type_key: string; title: string; version: string }[];
    changed: { key: string; type_key: string; title: string; from_version: string; to_version: string; changes: Change[] }[];
    unchanged: number;
  };
  links: { added: { type: string; source: string | RedactedRef; target: string | RedactedRef }[]; removed: { type: string; source: string | RedactedRef; target: string | RedactedRef }[] };
}

export interface CoverageRow {
  id: string;
  key: string;
  title: string;
  state: string | null;
  state_label: string | null;
  version: string;
  refined_by: number;
  satisfied_by: number;
  verified_by: number;
  suspect_links: number;
  verification: VerificationStatus;
}

export type VerificationStatus = "passed" | "failed" | "retest" | "not_run" | "none";

export interface Coverage {
  type: string;
  total: number;
  allocated_pct: number;
  refined_pct: number;
  verified_pct: number;
  with_tests_pct: number;
  rows: CoverageRow[];
}

export interface MaturityRow {
  id: string;
  key: string;
  title: string;
  level: string | null;
  state: string | null;
  version: string;
  requirements: number;
  specified: "done" | "partial" | "none";
  realised: "done" | "partial" | "none";
  verified: "done" | "partial" | "none";
  validated: "done" | "partial" | "none";
}

export interface VerificationInfo {
  status: VerificationStatus;
  tests: ({ key: string; title: string; status: VerificationStatus; suspect: boolean; result: string | null; executed_at: string | null; tested_version: string | null; redacted?: undefined }
    | { redacted: true; project: string; status: VerificationStatus; suspect: boolean })[];
}

export type RunResult = "not_run" | "passed" | "failed" | "blocked" | "skipped";
export const RUN_RESULTS: RunResult[] = ["passed", "failed", "blocked", "skipped", "not_run"];

export interface TestRecord {
  id: string;
  test_case: string;
  title: string;
  result: RunResult;
  comment: string | null;
  tested_version: string;
  tested_version_no: number;
  current_version: string;
  outdated: boolean;
  duration_ms: number | null;
  executed_by: UserRef | null;
  executed_at: string | null;
  steps: TestStep[];
  step_results: { result: string; actual: string; comment: string }[];
  defect: string | null;
  // test run overhaul (ADR-0037): all optional so that an older server still works
  tested_version_label?: string;
  current_version_no?: number;
  pinned?: boolean;
  follows_current?: boolean;
  source?: RecordSource;
  baseline?: { id: string; name: string } | null;
  /** The specification of a `document` or `baseline` record; a `run` record has `origin` instead. */
  document?: { key: string; title: string } | null;
  /** The earlier run a `run` record was copied from. */
  origin?: { key: string; title: string } | null;
  deleted?: boolean;
  position?: number | null;
  type?: string;
  test_level?: string | null;
}

export type RecordSource = "manual" | "query" | "document" | "baseline" | "import" | "run";

export type CandidateStatus = "new" | "already_in_run" | "version_conflict" | "pinned_existing" | "obsolete_skipped" | "unreleased_skipped" | "deleted_skipped" | "not_a_test_case";

export interface SelectionCandidate {
  key: string;
  title: string;
  type: string;
  state: string | null;
  version: string;
  version_no: number;
  current_version: string;
  current_version_no?: number;
  record_version_no?: number | null;
  position: number | null;
  status: CandidateStatus;
  /** Source `run`: which result of which earlier run put the case here. */
  origin?: { run: string; result: RunResult; version_no: number; executed_at: string | null };
}

/** The `run` selection source: the cases of earlier runs (or of a release's runs) filtered by their result. */
export interface RunSource {
  runs?: string[];
  release?: string;
  subreleases?: boolean;
  /** Empty means no filter; the dialog defaults to failed + blocked. */
  results: RunResult[];
}

export interface SelectionBody {
  source: "keys" | "document" | "query" | "run";
  keys?: string[];
  run?: RunSource;
  document?: string;
  baseline?: string | null;
  query?: { q?: string; ql?: string; cond?: QNode[]; state?: string[]; type?: string[] };
  variant?: string | null;
  apply_variant?: boolean;
  include_obsolete?: boolean;
  only_released?: boolean;
  pin?: boolean;
  include?: string[];
}

export interface SelectionResult {
  dry_run: boolean;
  source: string;
  document: { key: string; title: string } | null;
  baseline: { id: string; name: string; created_at: string; revision_rule: string } | null;
  counts: Partial<Record<CandidateStatus, number>>;
  record_source?: string | null;
  from_runs?: { key: string; title: string }[];
  release?: { key: string; title: string } | null;
  results?: RunResult[];
  subreleases?: boolean;
  pinned?: boolean;
  added: number;
  truncated: boolean;
  candidates: SelectionCandidate[];
}

export interface BaselineChoice extends Baseline {
  scope_is_document?: boolean;
}

export interface RunListRow {
  key: string;
  title: string;
  state: string | null;
  state_label?: string | null;
  run_kind?: string | null;
  build?: string | null;
  environment?: string | null;
  variant?: string | null;
  template?: { key: string; title?: string } | string | null;
  total: number;
  executed: number;
  passed: number;
  failed: number;
  blocked: number;
  skipped: number;
  pct: number;
  updated_at: string;
}

export interface RunSummary {
  run: {
    key: string; title: string; state: string | null; frozen: boolean; run_kind?: string | null; build?: string | null;
    environment?: string | null; variant?: string | null; parameters?: KeyValue[];
    template?: { key: string; title?: string } | null; planned_in?: string[]; owner?: UserRef | null;
  };
  progress: { total: number; executed: number; pct: number };
  results: Partial<Record<RunResult, number>>;
  pass_rate_pct: number | null;
  passed_of_total_pct: number;
  defects: { count: number; open_count: number; items: { key: string; title: string; state?: string | null; state_label?: string | null; open: boolean; records?: string[] }[] };
  outdated: number;
  outdated_pinned: number;
  deleted_cases: number;
  pinned: number;
  time: { total_ms: number; avg_ms: number | null; unknown: number; started_at: string | null; finished_at: string | null; wall_ms: number | null };
  testers: { user?: UserRef | null; executed_by?: UserRef | null; display_name?: string; executed: number; passed: number; failed: number; blocked: number; skipped: number; duration_ms: number }[];
  sources: { source: string; document?: { key: string; title: string } | null; origin?: { key: string; title: string } | null; baseline?: { id: string; name: string; created_at?: string } | null; count: number; pinned: boolean }[];
  coverage: {
    targets: number;
    run_status: { passed: number; failed: number; not_run: number };
    overall: { passed: number; retest: number; failed: number; not_run: number };
    cases_without_verifies: number;
    rows: { key: string; title: string; run_status: string; overall: string; cases: string[] }[];
  };
  generated_at: string;
}

export interface RunRef { key: string; title: string; state: string | null; state_label: string | null }

/** A release a run is planned into: same project, another readable project, or a marker for one the reader cannot read. */
export type PlannedRef = (RunRef & { project?: string; redacted?: undefined }) | { project: string; redacted: true };

export interface TestHistoryRow {
  record_id: string;
  run: RunRef & { run_kind: string | null; build: string | null; environment: string | null; variant: string | null };
  planned_in: PlannedRef[];
  result: RunResult;
  tested_version_no: number;
  tested_version_label: string | null;
  current_version_no: number;
  outdated: boolean;
  pinned: boolean;
  source: RecordSource;
  executed_by: { id: string; username: string; display_name: string } | null;
  executed_at: string | null;
  duration_ms: number | null;
  comment: string | null;
  defect: RunRef | null;
}

export interface TestHistory {
  test_case: { key: string; title: string; version: string | null; version_no: number };
  total: number; limit: number; offset: number;
  summary: { records: number; passed: number; failed: number; blocked: number; skipped: number; not_run: number;
    last_passed_at: string | null; last_failed_at: string | null };
  items: TestHistoryRow[];
}

export interface AssignRunRow {
  key: string; title: string; state: string | null; state_label: string | null;
  status: "added" | "nothing_to_add" | "refused"; added: number;
  counts: SelectionResult["counts"] | null;
  error: { code: string; message: string } | null;
}

export interface AssignResult {
  dry_run: boolean; source: string; ok: boolean;
  summary: { runs: number; changed: number; nothing_to_add: number; refused: number; added: number };
  runs: AssignRunRow[];
}

export interface RunPage { items: RunListRow[]; total: number; limit: number; offset: number }

export interface RemoveRecordsResult {
  removed: number;
  refused: { id: string; reason: string }[];
}

export interface FromTemplateResult {
  run: { key: string; title?: string; state?: string | null } | string;
  started?: boolean;
  added?: number;
  counts?: SelectionResult["counts"];
  candidates?: SelectionCandidate[];
}

export interface FeatureNode {
  code: string;
  key: string;
  title: string;
  kind: "mandatory" | "optional";
  group: "none" | "alternative" | "or";
  obsolete: boolean;
  children: FeatureNode[];
}

export interface FeatureModel {
  roots: FeatureNode[];
  requires: { from: string; to: string }[];
  excludes: { from: string; to: string }[];
  variants: { key: string; title: string; selection: string[]; state: string | null; errors: string[] }[];
  unknown_codes: { key: string; missing: string[] }[];
}

export interface Resolved {
  selection: string[];
  errors: string[];
  counts: Record<string, { included: number; excluded: number }>;
  included: Item[];
  excluded: Item[];
  invalid: string[];
  excluded_link_ids: string[];
  variant?: { key: string; title: string };
}

export interface Stats {
  items_by_type: Record<string, Record<string, number>>;
  suspect_links: number;
  pending_approvals: number;
  open_changes: number;
  total_items: number;
}

export interface AuditEntry {
  id: number;
  redacted?: boolean;
  ts: string;
  actor: string | null;
  action: string;
  entity_type: string | null;
  entity_id: string | null;
  summary: string;
  details: Record<string, unknown>;
  hash: string | null;
}

export interface Member {
  user_id: string;
  username: string;
  display_name: string;
  role: Role;
  active: boolean;
  hours_per_day: number;
}

export interface AdminUser {
  id: string;
  username: string;
  display_name: string;
  email: string | null;
  is_admin: boolean;
  is_active: boolean;
  created_at: string;
  last_login_at: string | null;
}

export interface ApiToken {
  id: string;
  name: string;
  prefix: string;
  created_at: string;
  last_used_at: string | null;
  expires_at: string | null;
  revoked_at: string | null;
  token?: string;
}

export interface Integrations {
  inbound: { system: string; enabled: boolean; endpoint: string }[];
  webhooks: { id: string; url: string; events: string[]; active: boolean }[];
  events: string[];
}

export interface ImportResult {
  dry_run: boolean;
  applied: boolean;
  rows: number;
  summary: Record<string, number>;
  /** Structure lines the file places (a file with a level column or line.* columns); 0 for a plain item table. */
  lines?: number;
  results: { row: number; action: string; key?: string; error?: string }[];
  warnings?: string[];
  rows_after_gap_not_read?: GapNote;
}

/** Detail of the warning `rows_after_gap_not_read`: an Excel import stopped after a gap of empty rows. */
export interface GapNote { after_row: number; sheet_rows: number; sheet?: string }

// --- verification exchange (offline results, CI formats, test-case exchange) -------------------------------------------

export type ImportRowStatus = "update" | "unchanged" | "conflict" | "error";

export interface ImportResultsRow {
  row: number;
  test_case: string | null;
  status: ImportRowStatus;
  code?: string;
  error?: string;
  overwritten?: boolean;
  warnings?: string[];
  conflicts?: string[];
  changes?: Record<string, { from: unknown; to: unknown; changed?: number }>;
}

export interface ImportResultsReport {
  dry_run: boolean;
  applied: boolean;
  format: string;
  run: string;
  run_verified: boolean;
  origin_checked: boolean;
  rows: number;
  counts: Partial<Record<ImportRowStatus, number>>;
  will_apply: number;
  blocked: boolean;
  warnings: string[];
  truncated: boolean;
  results: ImportResultsRow[];
  rows_after_gap_not_read?: GapNote;
  applied_count?: number;
}

export interface CiImportReport {
  dry_run: boolean;
  format: string;
  run: string | null;
  state: string | null;
  cases: number;
  matched: number;
  unmatched: string[];
  unmatched_total?: number;
  ambiguous?: string[];
  summary: Record<string, number>;
  ignored?: Record<string, number>;
  preview: { name: string; test_case: string | null; result: string }[] | null;
}

export interface CaseImportReport {
  dry_run: boolean;
  applied: boolean;
  format: string;
  rows: number;
  cases: number;
  step_rows: number;
  summary: Record<string, number>;
  warnings?: string[];
  rows_after_gap_not_read?: GapNote;
  results: { row: number; action: "created" | "updated" | "unchanged" | "error"; key?: string; code?: string; error?: string;
    steps?: { from: number; to: number } }[];
}

export interface BranchInfo {
  id: string;
  name: string;
  description: string | null;
  source_root: string | null;
  branch_root: string | null;
  created_at: string;
  last_merged_at: string | null;
}

export interface MergeChange {
  field: string;
  base: unknown;
  source: unknown;
  branch: unknown;
  kind: "source" | "branch" | "same" | "conflict";
}

export interface MergePreview {
  branch: BranchInfo;
  pairs: {
    source: string;
    branch: string;
    type_key: string;
    title: string;
    source_version: string;
    branch_version: string;
    status: "conflict" | "both_changed" | "branch_changed" | "source_changed" | "deleted_in_branch" | "deleted_in_source" | "unchanged";
    changes: MergeChange[];
  }[];
  added_in_branch: { branch: string; type_key: string; title: string; parent_in_source: string | null }[];
}

// --- reports -----------------------------------------------------------------------------------

export type WidgetType =
  | "kpi" | "chart" | "table" | "trend" | "coverage" | "matrix" | "markdown"
  | "reuse" | "change_lead_time" | "retest_effort" | "variant_ratio" | "maturity";

export interface ReportItemFilter {
  types?: string[];
  states?: string[];
  q?: string | null;
  /** query language of the item list, e.g. `type:part NOT link.verifies.in:{field.method:analysis}` */
  ql?: string | null;
  fields?: Record<string, string>;
  owner?: string | null;
  suspect?: boolean | null;
  variant?: string | null;
}

export interface ReportWidget {
  id: string;
  type: WidgetType;
  title?: string;
  width?: number;
  filter?: ReportItemFilter;
  metric?: "count" | "percent" | "sum" | "avg";
  /** number or integer field summed or averaged by the sum and avg metrics */
  value_field?: string | null;
  percent_of?: ReportItemFilter | null;
  target?: number | null;
  group_by?: string;
  stack_by?: string | null;
  chart?: "bar" | "horizontal" | "donut" | "pie";
  columns?: string[];
  limit?: number;
  sort?: string;
  interval?: "week" | "month";
  periods?: number;
  series?: ("created" | "released" | "changed")[];
  cumulative?: boolean;
  coverage_type?: string | null;
  rows?: string | null;
  cols?: string | null;
  text?: string;
  change_types?: string[];
  variant?: string | null;
}

export interface ReportSummary {
  id: string;
  title: string;
  description: string | null;
  visibility: "project" | "private";
  template: string | null;
  owner: UserRef | null;
  mine: boolean;
  created_at: string;
  updated_at: string;
  widget_count: number;
}

export interface Report extends ReportSummary {
  widgets: ReportWidget[];
}

export interface ReportTemplate {
  key: string;
  title: string;
  description: string;
  widgets: number;
}

// eslint-disable-next-line @typescript-eslint/no-explicit-any
export type WidgetData = { ok: boolean; error?: string } & Record<string, any>;

export interface ReqifImportResult {
  dry_run: boolean;
  applied: boolean;
  title: string | null;
  analysis: {
    types: { name: string; count: number; suggested: string | null; mapped: string | null;
      attributes: { title: string[]; description: string[]; id: string[]; fields: Record<string, string>; unmapped: string[] } }[];
    relations: { name: string; count: number; suggested: string | null; mapped: string | null }[];
    specifications: { name: string; top_level: number }[];
    objects: number;
  };
  summary: Record<string, number>;
  warnings: string[];
  errors: string[];
}

// --- live documents: snapshots, history, compare, round trip, collections ------------------------

export interface DocNode {
  item_id: string;
  key: string;
  type_key: string;
  type_label: string;
  title: string;
  display_title: string;
  number: string | null;
  description: string;
  raw_description: string;
  content_hash: string;
  fields: { label: string; value: string }[];
  fields_raw: Record<string, unknown>;
  applicability: string | null;
  state: string | null;
  state_key: string | null;
  state_color: string | null;
  state_category: string | null;
  frozen: boolean;
  released: boolean;
  version: string;
  version_no: number;
  is_heading: boolean;
  link_id: string | null;
  position: number | null;
  comment_count: number;
  reused_in: number;
  suspect_links: number;
  links: { label: string; key: string; title: string }[];
  children: DocNode[];
}

export interface DocSnapshot {
  project_key: string;
  mode: "live" | "at" | "baseline";
  source: string;
  at: string | null;
  baseline: { id: string; name: string; created_at: string } | null;
  variant: { key: string; title: string; selection: string[] } | null;
  generated_at: string;
  root: DocNode;
}

export interface DocHistory {
  document: string;
  created_at: string;
  entries: { id: number; ts: string; actor: string; action: string; summary: string; items: string[] }[];
  baselines: { id: string; name: string; created_at: string; revision_rule: string; scope_is_document: boolean }[];
}

export interface DocStateRef {
  project?: string | null;
  document: string;
  at?: string | null;
  baseline?: string | null;
  variant?: string | null;
}

export interface CompareNode {
  item_id: string;
  key: string;
  type_key: string;
  type_label: string;
  title: string;
  display_title: string;
  number: string | null;
  description: string;
  state: string | null;
  version: string;
  applicability: string | null;
  is_heading: boolean;
  fields: { label: string; value: string }[];
}

export interface CompareResult {
  left: { project: string; document: string; title: string; source: string; mode: string; version: string };
  right: { project: string; document: string; title: string; source: string; mode: string; version: string };
  summary: Record<"added" | "removed" | "changed" | "moved" | "unchanged", number>;
  rows: {
    status: "added" | "removed" | "changed" | "moved" | "unchanged";
    left: CompareNode | null;
    right: CompareNode | null;
    moved: boolean;
    changes: { field: string; old: unknown; new: unknown; diff?: { op: "equal" | "insert" | "delete"; text: string }[]; html_diff?: string }[];
  }[];
}

export interface WordImportResult {
  dry_run: boolean;
  applied: boolean;
  summary: Record<string, number>;
  items: { key?: string; title?: string; status: string; base_version?: string; current_version?: string; new_version?: string;
    conflicts?: string[]; error?: string; changes?: { field: string; old: string; new: string }[] }[];
  comments: { item: string; author: string; text: string; reply: boolean }[];
}

export interface CommentThread {
  id: string;
  item_key: string | null;
  author: UserRef | null;
  external_author: string | null;
  source: string;
  body: string;
  created_at: string;
  resolved: boolean;
  resolved_at: string | null;
  resolved_by: UserRef | null;
  document_key: string | null;
  replies: CommentThread[];
}

export interface DocCollection {
  id: string;
  name: string;
  description: string | null;
  status: "open" | "closed";
  created_at: string;
  created_by: UserRef | null;
  closed_at: string | null;
  closed_by: UserRef | null;
  entries: { id: string; document: string; title: string; baseline_id: string; baseline: string; baseline_created_at: string }[];
}

export interface RecycledItem {
  key: string;
  type_key: string;
  title: string;
  version: string;
  deleted_at: string;
  deleted_by: string | null;
}

// --- engineering backbone ---------------------------------------------------------------------------------

export interface AppNotification {
  id: string; kind: "watch" | "owner" | "approval" | "mention" | "digest"; title: string; body: string | null;
  item_key: string | null; project: string | null; actor: string | null; created_at: string; read: boolean;
}
export interface NotificationList { unread: number; items: AppNotification[]; email: boolean; email_notifications: boolean }

export interface SavedQuery {
  id: string; name: string; shared: boolean; owner: UserRef | null; updated_at: string; count: number | null; can_edit: boolean;
  query: Record<string, unknown>;
}

export interface RiskRow {
  key: string; title: string; state: string | null; state_label: string | null; state_category: string | null;
  state_color: string | null; severity: number | null; occurrence: number | null; detection: number | null;
  rpn: number | null; level: string | null; severity_after: number | null; occurrence_after: number | null;
  detection_after: number | null; rpn_after: number | null; residual_level: string | null; failure_mode: string | null;
  mitigations: number;
}
export interface RiskOverview {
  enabled: boolean; type?: string; type_label?: string; scale?: number; matrix?: number[][]; residual_matrix?: number[][];
  risks?: RiskRow[];
  summary?: { total: number; high: number; medium: number; low: number; unrated: number; high_unmitigated: number;
    residual_high: number; accepted: number };
}

/** Rating matrices (heat maps of the model's matrix fields). */
export interface MatrixOption { key: string; label: string; color?: string | null }
export interface MatrixAxis { field: string; label: string; options: MatrixOption[] }
export interface MatrixHead {
  type: string; type_label: string; field: string; label: string; rows: MatrixAxis; cols: MatrixAxis; results: MatrixOption[];
  table: Record<string, Record<string, string>>; after: string | null;
}
export interface MatrixSummary extends MatrixHead { rated: number; unrated: number }
export interface MatrixOverview { enabled: boolean; matrices: MatrixSummary[] }
export interface MatrixDetail extends MatrixHead {
  cells: Record<string, Record<string, { count: number; keys: string[] }>>;
  rated: number; unrated: number; stale: number; include_obsolete: boolean;
}

export interface BomRow {
  level: number; path: string; key: string; project: string; type: string; type_label: string; title: string;
  revision: string; version: string; state: string | null; state_category: string | null; quantity: number | null;
  unit: string | null; find_number: string | null; effective_from: string | null; effective_to: string | null;
  total_quantity: number; link_id: string; part_number: string | null; supplier: string | null; has_children: boolean;
  link_type?: string; // the structural link type of the line: its `unit` attribute defines the units the line may have
  fields?: Record<string, unknown>; // the values of the model's BOM columns
  rollup?: Record<string, BomRollup>; // per summed field
  redacted?: boolean; // an item of a project the user cannot read: only level, project and the link's quantities are set
}
/** A column of the BOM table: an item field the model shows (`semantics.bom_columns`), `rollup` when it is summed. */
export interface BomColumn { key: string; label: string; type: string; unit: string | null; rollup: boolean }
/** Per piece of the line: `own` (the item's value, the measured one on an assembly), `total` (own on a part, the sum of
 *  the parts on an assembly), `delta` = own - sum; `incomplete` when something below has no value. */
export interface BomRollup { own: number | null; total: number | null; children_sum: number | null; delta: number | null; incomplete: boolean; hidden_lines: number }
export interface BomTotal { value: number | null; incomplete_lines: number; hidden_lines: number }
export interface Bom { root: { key: string; title: string; version: string }; view?: string; views?: BomViewDef[]; effective: string | null; rows: BomRow[];
  columns?: BomColumn[]; totals?: Record<string, BomTotal>;
  leaf_totals: { key: string; total_quantity: number }[] }
/** Structure compare / accountability check (docs/12): per matched item the total quantity on each side. */
export type CompareCategory = "only_left" | "only_right" | "quantity_differs" | "multiple" | "matched";
export interface CompareEntry { key: string; project: string; title: string; type: string; quantity: number; unit: string | null; lines: number }
export interface CompareRow {
  category: CompareCategory; match: string; left: CompareEntry[]; right: CompareEntry[];
  left_quantity: number | null; right_quantity: number | null; difference: number | null; unit_differs: boolean; note: string | null;
}
export interface CompareSide { key: string; title: string; project: string; view: string; view_label: string; items: number; hidden: number }
export interface StructureCompare {
  left: CompareSide; right: CompareSide; match: string; scope: string; effective: string | null; partial: boolean;
  summary: Record<CompareCategory | "hidden" | "excluded", number>; rows: CompareRow[];
}
/** The answer of "derive structure": a preview (`dry_run`) or the created structure. */
export interface DeriveStructureResult {
  dry_run: boolean; source: string; source_view: string; target_view: string; mode: "copy" | "flat";
  root: { type: string; title: string; key: string | null };
  counts: { lines: number; items: number; existing: number; hidden: number; foreign: number };
  problems: string[]; problem_count: number;
  /** With `map_through`: what the mapping did (an item whose only target lies in another project is only counted). */
  mapping?: { link: string; direction: "out" | "in"; mapped: number; unmapped: number; ambiguous: number; redacted: number;
    same_as_parent: number; merged: number; unmapped_items: string[];
    ambiguous_items: { item: string; targets: string[]; outside: number }[]; merged_into: { target: string; sources: string[] }[] };
  preview: { parent: string | null; key: string; title: string; quantity: number | null; unit: string | null; link_type: string | null }[];
}
export interface WhereUsed { item: string; used_in: number; direct_parents: string[];
  paths: { key: string; title: string; project: string; version: string; quantity: number | null; find_number: string | null }[][] }

export interface PlanSummary {
  key: string; title: string; kind: "release" | "iteration" | "milestone"; state: string | null; state_label: string | null;
  state_color: string | null; start_date: string | null; due_date: string | null; goal: string | null; total: number;
  done: number; progress: number; expected: number | null; status: "on_track" | "at_risk" | "overdue" | "done";
  by_category: Record<string, number>; estimate: number; estimate_done: number; capacity: number | null;
  load: number | null; parent: string | null; children: string[];
}
export interface PlanItem {
  key: string; title: string; type_key: string; type_label: string; state: string | null; state_category: string | null;
  state_color: string | null; version: string; owner: UserRef | null; done: boolean; estimate: number | null; plan: string;
}
export interface PlanVerification {
  status: VerificationStatus;
  cases: { total: number; passed: number; failed: number; retest: number; not_run: number; executed: number; pct_passed: number };
  runs: { total: number; by_kind: Record<string, number> };
  hidden: { cases: number; runs: number };
  /** Detail only (at most 100). */
  run_rows?: { key: string; title: string; run_kind: string | null; state: string | null; state_label: string | null; total: number;
    executed: number; passed: number; failed: number; not_run: number; project?: string }[];
  /** Detail only (at most 50). */
  failing?: { key: string; title: string; result: string; run: string; executed_at: string | null; project?: string }[];
  failing_total?: number;
}
export interface PlanDetail extends PlanSummary {
  /** Absent when the information model has no test run type. */
  verification?: PlanVerification;
  items: PlanItem[];
  child_plans: (PlanSummary & { verification?: PlanVerification })[];
  burnup: { date: string; done: number; scope: number; remaining: number; done_estimate: number; scope_estimate: number;
    remaining_estimate: number; future: boolean }[];
}
export interface Plans {
  enabled: boolean; type?: string; type_label?: string; releases: PlanSummary[]; plannable_types?: string[];
  estimate_field?: string; hierarchy?: boolean;
}

export interface Condition {
  field: string; op: "in" | "contains" | "between" | "exists" | "is" | "match"; values: unknown[]; not?: boolean;
  /** op "match" on a link field: conditions the far end of the link has to satisfy (all of them) */
  match?: QNode[];
}
/** Conditions combined with OR or AND (exactly one of the two keys), optionally negated. */
export interface CondGroup { or?: QNode[]; and?: QNode[]; not?: boolean }
export type QNode = Condition | CondGroup;
export interface QueryState { q: string; conditions: QNode[] }

export interface BulkResult {
  dry_run: boolean; action: string; total: number; summary: Record<string, number>;
  results: { key: string; title: string; status: "ok" | "unchanged" | "skipped"; message: string | null }[];
}

export interface BoardConfig {
  types: string[]; q?: string | null; conditions: QNode[]; columns_by: string; swimlanes_by: string | null;
  hidden_columns: string[]; column_order: string[]; wip: Record<string, number>; card_fields: string[];
}
export interface Board { id: string; name: string; shared: boolean; config: BoardConfig; owner: UserRef | null; updated_at: string; can_edit: boolean }

export interface TimelineRow {
  key: string; title: string; type_key: string; kind: "release" | "iteration" | "milestone" | "task";
  start_date: string | null; due_date: string | null; progress: number; state: string | null; state_label: string | null;
  state_category: string | null; color: string | null; frozen: boolean; owner: UserRef | null; parent: string | null;
  depends_on: string[]; dependencies: TimelineDep[]; slack?: number; critical: boolean; estimate: number | null;
  baseline: { start_date: string | null; due_date: string | null } | null;
}
export type DepType = "fs" | "ss" | "ff" | "sf";
export interface TimelineDep { key: string; type: DepType; lag: number; link_id: string }
export interface ScheduleConflict { item: string; depends_on: string; type: DepType; lag?: number; message: string }
export interface Timeline {
  enabled: boolean; rows: TimelineRow[]; conflicts: ScheduleConflict[]; today: string;
  range: [string | null, string | null]; task_type: string | null; release_type: string; dependency_link: string | null;
  dependency_types: boolean; dependency_type_attribute: string; dependency_lag_attribute: string;
}
export interface ScheduleMove {
  key: string; title: string; status: "ok" | "skipped"; message: string | null; shift: number;
  start_date: [string | null, string | null]; due_date: [string, string];
}
export interface ScheduleResult {
  dry_run: boolean; mode: string; moves: ScheduleMove[]; summary: Record<string, number>; remaining_conflicts: ScheduleConflict[];
}

export interface TemplateUpdates {
  template: string; available: boolean; template_version?: number; count: number;
  item_types: { key: string; label: string; prefix: string }[];
  fields: { type: string; key: string; label: string; field_type: string }[];
  link_types: { key: string; label: string }[];
  link_attributes: { link: string; key: string; label: string }[];
  link_endpoints: { link: string; sources: string[]; targets: string[] }[];
  workflows: { key: string; label: string }[];
  translations: { locale: string; count: number }[];
  derivation_rules?: { key: string; label: string }[];
  derivation_model?: { label: string }[];
  markings?: { count: number }[];
  skipped: string[];
}

export interface DocTemplateInfo {
  id: string; name: string; filename: string; size: number; placeholders: string[]; unknown: string[];
  has_content: boolean; has_toc: boolean; created_by: UserRef | null; created_at: string;
}

export interface Effort { estimate: number | null; spent: number; remaining: number | null; done: boolean; over: boolean }
export interface WorkRecord { id: string; user: UserRef | null; day: string; hours: number; comment: string | null; created_at: string; can_edit: boolean }
export interface ItemWork extends Effort {
  records: WorkRecord[]; mine: number; can_record: boolean; all_visible: boolean; by_user?: { user: UserRef | null; hours: number }[];
}
export interface TimesheetRow extends Effort { key: string; title: string; type_key: string; state_label: string; hours: Record<string, number>; total: number }
export interface Timesheet {
  week: string; days: string[]; today: string; user: UserRef; editable: boolean; rows: TimesheetRow[];
  totals: Record<string, number>; total: number; hours_per_day: number; capacity: number;
}
export interface ResourceCell {
  week: string; planned: number; capacity: number; load: number | null; actual: number; items: { key: string; title: string; hours: number }[];
}
export interface Resources {
  start: string; weeks: string[]; today: string;
  people: { user: UserRef; hours_per_day: number; member: boolean; weeks: ResourceCell[]; overloaded: number }[];
  unassigned: { week: string; planned: number; items: { key: string; title: string; hours: number }[] }[];
}
export interface LevelResult extends ScheduleResult {
  remaining_overloads: { user: UserRef | null; week: string; planned: number; capacity: number }[];
}

// --- Git (Code page, linked revisions) ---
export interface RepoRef { name: string; kind: "branch" | "tag"; sha: string; date: string | null }
export interface Repo {
  id: string; name: string; url: string; provider: "github" | "gitlab" | "bitbucket" | "azure" | "git"; web_url: string | null;
  default_branch: string | null; enabled: boolean; has_token: boolean; auth_user: string | null; commit_count: number;
  branch_count: number; tag_count: number; last_sync_at: string | null; last_error: string | null; can_push: boolean;
  pull_requests?: { checked?: number; linked?: number; error?: string } | null; refs?: RepoRef[];
}
export interface CommitItemRef { link_id: string; key: string; title: string; source: "message" | "manual" }
export interface Commit {
  repository: { id: string; name: string; provider: string }; sha: string; short: string; title: string; message: string;
  author: string; author_email: string; authored_at: string; committed_at: string; parents: string[]; additions: number;
  deletions: number; file_count: number; url: string | null; items?: CommitItemRef[];
}
export interface CommitFile { path: string; old_path: string; status: string; binary: boolean; patch: string; additions: number; deletions: number }
export interface CommitDetail extends Commit { files: CommitFile[]; truncated: boolean; branches: string[] }
export interface TreeEntry { name: string; path: string; kind: "dir" | "file" | "submodule"; size: number | null }
export interface TreeView { ref: string; sha: string; path: string; entries: TreeEntry[]; commit: Commit | null; url: string | null }
export interface FileView {
  ref: string; sha: string; path: string; size: number; binary: boolean; too_big: boolean; text: string | null; language: string;
  history: Commit[]; url: string | null;
}
export interface BranchInfo extends RepoRef { default: boolean; items: { key: string; title: string }[]; head: Commit | null; url: string | null }
export interface ItemRevisions {
  revisions: (Commit & { link_id: string; source: "message" | "manual" })[];
  branches: { repository: { id: string; name: string }; name: string; sha: string; date: string | null; url: string | null }[];
  pull_requests: { id: string; external_id: string; title: string | null; status: string | null; url: string | null; system: string; data: Record<string, unknown> }[];
  repositories: { id: string; name: string; provider: string; can_push: boolean; default_branch: string | null }[];
  branch_name: string;
}

// --- architecture diagrams ---
export interface DiagramNode {
  id: string; x: number; y: number; w: number; h: number;
  kind?: "item" | "note"; text?: string;
  item?: string; title?: string; type?: string; type_label?: string; category?: string;
  state?: string | null; state_category?: string | null; version?: string; missing?: boolean;
}
export interface DiagramEdge {
  id: string; from: string; to: string; link: string | null;
  type: string | null; label: string | null; suspect: boolean;
}
export interface Diagram {
  key: string; title: string; version: string; version_no: number; viewpoint: string; frozen: boolean;
  nodes: DiagramNode[]; edges: DiagramEdge[];
  stale: { missing_items: string[]; removed_links: string[] };
}
export interface DiagramSummary extends Item { viewpoint: string; nodes: number; edges: number }
export interface DiagramPalette {
  viewpoint: string;
  suggested_types: { key: string; label: string; category: string }[];
  suggested_links: { key: string; label: string; sources: string[]; targets: string[] }[];
  all_types: { key: string; label: string; category: string }[];
}
export interface DiagramRelated { key: string; title: string; type_label: string; via: string }

// --- AI assistant ---
export interface AssistantThreadRef { id: string; title: string; updated_at: string; pending: number; model: string | null }
export interface AssistantModel { id: string; label: string; provider: "azure" | "ollama"; local: boolean; note: string | null }
export interface AssistantInfo {
  enabled: boolean; model: string | null; can_change: boolean; models: AssistantModel[]; local_only?: boolean;
  tools: { name: string; writes: boolean }[]; threads: AssistantThreadRef[];
}
export interface AssistantMessage {
  id: string; role: "user" | "assistant" | "tool"; content: string;
  meta: Record<string, unknown>; created_at: string;
}
export interface AssistantProposal {
  summary: string | null; name: string; arguments: Record<string, unknown>;
  preview: Record<string, unknown> | null; error: string | null;
}
export interface AssistantThread {
  id: string; title: string; model: string | null; model_label: string | null;
  messages: AssistantMessage[]; pending: AssistantProposal[];
}

// --- connectors ---
export interface ConnectorInfo { key: string; name: string; vendor: string; kind: "file" | "server"; directions: string[]; formats: string[]; description: string; page?: string }
export interface ConnectorResult {
  dry_run: boolean; applied: boolean; system: string; source: string;
  analysis: {
    types: { kind: string; count: number; suggested: string | null; mapped: string | null; sample: string; attributes: Record<string, string | null> }[];
    relations: { kind: string; count: number; suggested: string | null; mapped: string | null }[];
    objects: number; packages: { id: string; name: string; path: string }[];
  };
  summary: {
    created: number; updated: number; unchanged: number; conflicts: number; frozen: number; skipped: number; links: number;
    matched: number;                                                // linked to items the project had already (ADR-0043)
    protected?: number; removed?: number; links_removed?: number;   // Simulink: protected states, left the model, links dropped
  };
  /** Items the project has already, recognised by the id of the source element: linked instead of created again. */
  matches: ConnectorMatch[];
  warnings: string[]; errors: string[];
  // Simulink: the model line and the commit it was read at, link targets nothing here knows
  line?: { id: string; name: string; path: string }; branch?: string; commit?: string | null; release?: string | null;
  unresolved?: string[]; cleanup?: boolean;
}
export interface ConnectorMatch { element: string; name: string; id: string | null; item: string; title: string; by: string; differs: boolean }
export interface SysmlSettings {
  configured: boolean; base_url?: string; project_id?: string | null; project_name?: string | null; has_token?: boolean;
  link_template?: string | null; default_link?: string;
}
/** A model file on a branch of a connected repository, synchronised into surrogate items (docs/17). */
export interface SimulinkLine {
  id: string; name: string; repository_id: string; repository: string | null; path: string; branch: string | null;
  document_branch_id: string | null; document_branch: string | null;
  last?: { commit: string; branch: string; release: string | null; at: string; by: string; created: number; updated: number;
    unchanged: number; removed: number; links: number };
}
export interface SimulinkSettings {
  configured: boolean; lines: SimulinkLine[]; scope: "structure" | "linked" | "all"; protected_states: string[]; cleanup: boolean;
  mapping: { types: Record<string, string>; relations: Record<string, string> };
  suggestion: { types: Record<string, string | null>; relations: Record<string, string | null> };
  kinds: string[]; link_kinds: string[]; states: { key: string; label: string }[]; releases: string[]; scopes: string[];
}

// --- function orientation: evidence per configuration, functional chains, the shelf (docs/21) ---
export type EvidenceStatus = "available" | "recheck" | "in_progress" | "missing";
/** Added by the engine when an applicability expression cannot be used: it counts as not applicable. */
export interface ApplicabilityFlag { applicability_error?: boolean; applicability_issue?: "unreadable" | "unknown_code"; unknown_codes?: string[] }
export type ShelfStatus = "available" | "partial" | "missing" | "none";
export interface KeyTitle { key: string; title: string }
/** The configuration a view was computed for; an obsolete one can still be asked for and says so. */
export interface VariantRef extends KeyTitle { obsolete?: boolean }
/** A configuration in a picker, with the number of violations of the feature model in its selection. */
export interface PickerVariant extends KeyTitle { errors?: number }
/** `configuration`: a configuration was chosen. `any`: none — "available" then only means accepted, scoped evidence exists for at least one scope. */
export type EvidenceScope = "any" | "configuration";
export interface EvidenceEntry extends ApplicabilityFlag {
  key: string; title: string; state: string | null; state_label: string | null; released: boolean;
  applicable: boolean; applicability: string | null; unscoped: boolean; suspect: boolean;
  /** the test case, run or document the evidence rests on changed after the link was made */
  basis_suspect?: boolean;
}
export interface EvidenceTest extends ApplicabilityFlag {
  key: string; title: string; status: VerificationStatus; physical_tests: number; counted_as: "reused" | "open" | null;
  applicable: boolean; applicability: string | null; suspect: boolean;
}
export interface EvidenceRow {
  requirement: ApplicabilityFlag & {
    key: string; title: string; type: string; type_label: string; state: string | null; state_label: string | null;
    fields: Record<string, unknown>;
  };
  status: EvidenceStatus;
  evidence: EvidenceEntry[];
  tests: EvidenceTest[];
  functions: KeyTitle[];
}
export interface EvidenceSummary {
  requirements: number; available: number; recheck: number; in_progress: number; missing: number;
  reuse_pct: number | null; physical_tests_reused: number; physical_tests_open: number; unscoped_evidence: number;
  invalid_applicability?: number;
}
export interface NearestConfiguration {
  key: string; title: string; similarity: number; shared: number; only_selected: string[]; only_variant: string[];
  reuse_pct: number | null;
}
export interface ConfigurationStat {
  key: string; title: string; selection: string[]; reuse_pct: number | null; requirements: number; missing: number;
  errors?: number;
}
export interface EvidenceView {
  enabled: boolean;
  variant?: VariantRef | null;
  selection?: string[];
  errors?: string[];
  summary?: EvidenceSummary;
  rows?: EvidenceRow[];
  nearest?: NearestConfiguration[];
  variants?: ConfigurationStat[];
}

export interface ChainSummary extends ApplicabilityFlag {
  key: string; title: string; type: string; type_label: string; state: string | null; state_label: string | null;
  kind: string | null; kind_label: string | null; owner: UserRef | null; applicable: boolean; applicability: string | null;
  functions: KeyTitle[];
  steps: number; requirements: number; tests: number; evidence: number; gaps: number; suspect_links: number;
  verification: VerificationStatus; evidence_status: EvidenceStatus | "not_required";
}
export interface ChainList {
  enabled: boolean; chains?: ChainSummary[]; variant?: VariantRef | null; selection?: string[] | null; variants?: PickerVariant[];
  errors?: string[]; evidence_scope?: EvidenceScope;
}
export type ChainColumnId = "requirements" | "functions" | "steps" | "tests" | "evidence";
export interface ChainNode extends ApplicabilityFlag {
  key: string; title: string; type: string; type_label: string; state: string | null; state_label: string | null;
  status: string | null;
  // requirements
  compliance?: boolean; evidence_status?: EvidenceStatus | null; tests?: number;
  // functions
  delivered?: boolean; realized_by?: KeyTitle[];
  // steps
  step?: number | null; role?: string | null; attributes?: Record<string, unknown>;
  // tests
  physical_tests?: number; result?: string | null; executed_at?: string | null;
  // evidence
  released?: boolean; applicable?: boolean; applicability?: string | null; unscoped?: boolean; suspect?: boolean;
  demonstrates?: string[]; based_on?: string[]; basis_suspect?: boolean;
}
export interface ChainColumn { id: ChainColumnId; label: string; nodes: ChainNode[] }
export interface ChainEdge { from: string; to: string; type: string; label: string; suspect: boolean }
export interface ChainGap {
  kind: string; key: string; title: string; type: string;
  status?: string; evidence?: string[]; target?: string; link_type?: string; link_label?: string;
  applicability?: string; applicability_issue?: "unreadable" | "unknown_code"; unknown_codes?: string[];
}
export interface ChainDetail {
  enabled: boolean;
  chain?: ChainSummary & { fields: Record<string, unknown> };
  variant?: VariantRef | null; selection?: string[] | null; variants?: PickerVariant[];
  errors?: string[]; evidence_scope?: EvidenceScope;
  columns?: ChainColumn[]; edges?: ChainEdge[]; gaps?: ChainGap[];
  summary?: {
    functions: number; steps: number; requirements: number; compliance_requirements: number; tests: number;
    tests_passed: number; evidence: number; evidence_available: number; gaps: number; suspect_links: number;
    verification: VerificationStatus; evidence_status: EvidenceStatus | "not_required";
  };
  excluded?: number;
}

export interface ShelfCell { offered: boolean; offering: string | null; configurations: number; evidenced: number; status: ShelfStatus }
export interface ShelfFunction {
  key: string; title: string; kind: string | null; kind_label: string | null; shelf_status: string | null;
  shelf_status_label: string | null; owner: UserRef | null; state: string | null; state_label: string | null;
  parent: KeyTitle | null; compliance_requirements: number; evidence_status: ShelfStatus;
  cells: Record<string, ShelfCell>;
}
export interface Shelf {
  enabled: boolean;
  columns?: { code: string; key: string; title: string }[];
  functions?: ShelfFunction[];
  summary?: { functions: number; features: number; offered: number; available: number; partial: number; missing: number; none: number; variants: number;
    invalid_configurations?: number };
}

// --- derivation rules (docs/24) -------------------------------------------------------------------------------------

export interface DerivationRuleInfo {
  key: string; label: string; description: string | null; scope_types: string[]; when: string | null;
  proposes: { id: string; type: string; title: string }[]; links: { type: string; from: string; to: string }[];
  state: "valid" | "invalid"; problems: string[];
}
export type DeriveAction = "create" | "update" | "unchanged" | "reuse" | "conflict" | "frozen" | "ambiguous" | "skipped";
export interface DeriveEnd { key: string | null; title: string; proposal: string | null }
export interface DeriveLink { type: string; type_label: string; from: DeriveEnd; to: DeriveEnd; action: "create" | "exists" | "skipped"; reason: string | null }
export interface DeriveProposal {
  id: string; rule: string; rule_label: string; entry: string; source: "rule" | "model"; model: string | null;
  action: DeriveAction; excluded: boolean; type: string; type_label: string; title: string; description: string | null;
  identity: string | null; fields: Record<string, unknown>; key: string | null; reason: string | null; digest: string;
  sources: { key: string; title: string; version: string }[]; links: DeriveLink[];
}
export interface DeriveResult {
  dry_run: boolean; applied: boolean;
  summary: Record<DeriveAction | "rules" | "sources" | "proposals" | "excluded" | "links_create" | "links_exists" | "links_skipped", number>;
  proposals: DeriveProposal[]; warnings: string[]; errors: string[];
  done?: { created: number; updated: number; links: number };
  model_run?: { id: string; label: string; local: boolean; only_unmatched: boolean; asked: number; answers: Record<string, unknown> };
}
export interface DerivationModelInfo {
  label: string; description: string | null; scope_types: string[]; when: string | null;
  proposes: { id: string; type: string; slots: string[] }[]; state: "valid" | "invalid"; problems: string[];
  local_only: boolean; models: AssistantModel[];
}
export type DeriveScope = { root: string } | { keys: string[] } | { query: { q?: string; conditions?: QNode[]; types?: string[] } };
