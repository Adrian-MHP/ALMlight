// React Query hooks. All project-scoped queries live under ["p", projectKey, ...] so a mutation
// can refresh everything that may have changed with one invalidation.

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { notifications } from "@mantine/notifications";
import { api, ApiError, qs } from "./client";
import type {
  AdminUser, ApiToken, ApprovalRequest, AuditEntry, Baseline, BaselineCompare, BaselineDetail, Comment, Coverage,
  ExternalRef, FeatureModel, HistoryEntry, ImpactResult, Integrations, Item, ItemDetail, LinkView, MaturityRow, Me,
  Member, Page, Project, ProjectConfig, Resolved, Stats, SuspectLink, TemplateInfo, TestRecord, TransitionOption,
  TreeNode, UserRef, VerificationInfo, Version, BranchInfo, MergePreview, Report, ReportSummary, ReportTemplate,
  ReportWidget, WidgetData, DocSnapshot, DocHistory, DocStateRef, CompareResult, CommentThread, DocCollection, RecycledItem,
  NotificationList, SavedQuery, RiskOverview, Bom, WhereUsed, Plans, PlanDetail, TemplateUpdates, FileRevision, MyCheckout, DocTemplateInfo, QNode, Board, ItemWork, Timesheet, Resources, Timeline,
  EvidenceView, ChainList, ChainDetail, Shelf, RunSummary, RunListRow, RunPage, BaselineChoice, TestHistory, RunResult,
  DerivationModelInfo, DerivationRuleInfo,
} from "./types";
import type { Repo } from "./types";
import type { CaseImportReport, CiImportReport, ImportResultsReport } from "./types";
import type { MatrixDetail, MatrixOverview } from "./types";
import { locale, tx } from "@/lib/i18n";

export const pk = (projectKey: string, ...rest: unknown[]) => ["p", projectKey, ...rest];

export function useMe() {
  return useQuery<Me, ApiError>({ queryKey: ["me"], queryFn: () => api.get("/auth/me"), retry: false });
}

export function useProjects() {
  return useQuery<Project[]>({ queryKey: ["projects"], queryFn: () => api.get("/projects") });
}

export function useTemplates() {
  return useQuery<TemplateInfo[]>({ queryKey: ["templates", locale()], queryFn: () => api.get("/templates") });
}

export function useProject(key: string) {
  return useQuery<Project, ApiError>({ queryKey: pk(key, "project"), queryFn: () => api.get(`/projects/${key}`) });
}

export function useConfig(key: string) {
  return useQuery<{ version: number; config: ProjectConfig }>({
    queryKey: pk(key, "config"),
    queryFn: () => api.get(`/projects/${key}/config`),
    staleTime: 60_000,
    enabled: !!key,
  });
}

export function useRepos(key: string) {
  return useQuery<Repo[]>({ queryKey: pk(key, "repos"), queryFn: () => api.get(`/projects/${key}/repositories`) });
}

export function useStats(key: string) {
  return useQuery<Stats>({ queryKey: pk(key, "stats"), queryFn: () => api.get(`/projects/${key}/stats`) });
}

export interface ItemFilter {
  q?: string;
  type?: string[];
  state?: string[];
  suspect?: boolean;
  owner?: string;
  sort?: string;
  limit?: number;
  offset?: number;
  fields?: Record<string, string>;
  link_type?: string;
  link_dir?: "in" | "out";
  link_exists?: boolean;
  planned_in?: string;
  conditions?: QNode[];
}

export function useItems(key: string, f: ItemFilter, enabled = true) {
  const fieldParams = Object.fromEntries(Object.entries(f.fields ?? {}).map(([k, v]) => [`field.${k}`, v]));
  const query = qs({ q: f.q, type: f.type, state: f.state, suspect: f.suspect || undefined, owner: f.owner,
    sort: f.sort, limit: f.limit ?? 50, offset: f.offset ?? 0, ...fieldParams, link_type: f.link_type,
    link_dir: f.link_type ? f.link_dir : undefined, link_exists: f.link_type ? f.link_exists : undefined,
    planned_in: f.planned_in, cond: f.conditions?.length ? JSON.stringify(f.conditions) : undefined });
  return useQuery<Page<Item>>({
    queryKey: pk(key, "items", query),
    queryFn: () => api.get(`/projects/${key}/items${query}`),
    enabled,
    placeholderData: (prev) => prev,
  });
}

export function useItem(key: string, itemKey: string, enabled = true) {
  return useQuery<ItemDetail, ApiError>({
    queryKey: pk(key, "item", itemKey),
    queryFn: () => api.get(`/projects/${key}/items/${itemKey}`),
    enabled,
  });
}

const itemQuery = <T,>(name: string, path: string) =>
  (key: string, itemKey: string, enabled = true) =>
    useQuery<T>({
      queryKey: pk(key, "item", itemKey, name),
      queryFn: () => api.get(`/projects/${key}/items/${itemKey}${path}`),
      enabled,
    });

export const useLinks = itemQuery<LinkView[]>("links", "/links");
export const useTransitions = itemQuery<TransitionOption[]>("transitions", "/transitions");
export const useVersions = itemQuery<Version[]>("versions", "/versions");
export const useHistory = itemQuery<HistoryEntry[]>("history", "/history");
export const useItemApprovals = itemQuery<ApprovalRequest[]>("approvals", "/approvals");
export const useComments = itemQuery<Comment[]>("comments", "/comments");
export const useRefs = itemQuery<ExternalRef[]>("refs", "/external-refs");
export const useImpact = itemQuery<ImpactResult>("impact", "/impact");
export const useVerification = itemQuery<VerificationInfo>("verification", "/verification");

export function useTree(key: string, itemKey: string | null, content = false, view: string | null = null) {
  return useQuery<TreeNode>({
    queryKey: pk(key, "tree", itemKey, content, view),
    queryFn: () => api.get(`/projects/${key}/items/${itemKey}/tree${qs({ content: content || undefined, view })}`),
    enabled: !!itemKey,
  });
}

export function useDiff(key: string, itemKey: string, from: number | null, to: number | null) {
  return useQuery<{ from: string; to: string; changes: import("./types").Change[] }>({
    queryKey: pk(key, "item", itemKey, "diff", from, to),
    queryFn: () => api.get(`/projects/${key}/items/${itemKey}/diff?from=${from}&to=${to}`),
    enabled: from !== null && to !== null,
  });
}

export function useRecords(key: string, runKey: string, enabled = true) {
  return useQuery<TestRecord[]>({
    queryKey: pk(key, "item", runKey, "records"),
    queryFn: () => api.get(`/projects/${key}/test-runs/${runKey}/records`),
    enabled,
  });
}

/** Metrics of one test run (progress, results, defects, time, testers, requirements covered). */
export function useRunSummary(key: string, runKey: string, enabled = true) {
  return useQuery<RunSummary, ApiError>({
    queryKey: pk(key, "item", runKey, "run-summary"),
    queryFn: () => api.get(`/projects/${key}/test-runs/${runKey}/summary`),
    enabled,
  });
}

export interface RunFilter { state?: string; q?: string; variant?: string; template?: string; limit?: number; offset?: number }

const runPageQuery = (key: string, f: RunFilter) => ({
  queryKey: pk(key, "test-runs", f),
  queryFn: async (): Promise<RunPage> => {
    const r = await api.get<RunListRow[] | RunPage>(`/projects/${key}/test-runs${qs({ ...f, limit: f.limit ?? 200 })}`);
    return Array.isArray(r) ? { items: r, total: r.length, limit: f.limit ?? 200, offset: 0 } : r;
  },
  placeholderData: (prev: RunPage | undefined) => prev,
});

/** One page of the runs of a project with their progress and the total (a plain list is accepted as well). */
export function useTestRunPage(key: string, f: RunFilter = {}, enabled = true) {
  return useQuery<RunPage>({ ...runPageQuery(key, f), enabled });
}

/** The runs of a project with their progress. */
export function useTestRuns(key: string, f: RunFilter = {}, enabled = true) {
  return useQuery<RunPage, ApiError, RunListRow[]>({ ...runPageQuery(key, f), enabled, select: (r) => r.items });
}

export interface HistoryFilter { result?: RunResult[]; release?: string | null; subreleases?: boolean; limit?: number; offset?: number }

/** Every result of one test case across the runs of its project, newest first (the result filter acts on `items` and
 *  `total`, the release filter also on the `summary`). */
export function useTestHistory(key: string, itemKey: string, f: HistoryFilter = {}, enabled = true) {
  return useQuery<TestHistory, ApiError>({
    queryKey: pk(key, "item", itemKey, "test-history", f),
    queryFn: () => api.get(`/projects/${key}/items/${itemKey}/test-history${qs({
      result: f.result, release: f.release, subreleases: f.release ? f.subreleases ?? true : undefined, limit: f.limit ?? 50, offset: f.offset ?? 0 })}`),
    placeholderData: (prev) => prev,
    enabled,
  });
}

/** Baselines that contain an item (the specification a run is selected from). */
export function useBaselinesContaining(key: string, itemKey: string | null) {
  return useQuery<BaselineChoice[]>({
    queryKey: pk(key, "baselines", "contains", itemKey),
    queryFn: () => api.get(`/projects/${key}/baselines${qs({ contains: itemKey })}`),
    enabled: !!itemKey,
  });
}

export function useInbox(status = "pending", mine = true) {
  return useQuery<ApprovalRequest[]>({
    queryKey: ["inbox", status, mine],
    queryFn: () => api.get(`/approvals${qs({ status, mine })}`),
    refetchInterval: 60_000,
  });
}

export function useSuspects(key: string) {
  return useQuery<SuspectLink[]>({ queryKey: pk(key, "suspects"), queryFn: () => api.get(`/projects/${key}/suspects`) });
}

export function useCoverage(key: string, type: string | null, variant?: string | null) {
  return useQuery<Coverage>({
    queryKey: pk(key, "coverage", type, variant),
    queryFn: () => api.get(`/projects/${key}/coverage${qs({ type: type ?? "", variant })}`),
    enabled: !!type,
  });
}

export function useMaturity(key: string, variant?: string | null) {
  return useQuery<MaturityRow[]>({
    queryKey: pk(key, "maturity", variant),
    queryFn: () => api.get(`/projects/${key}/maturity${qs({ variant })}`),
  });
}

export function useTraceMatrix(key: string, rows: string | null, cols: string | null) {
  return useQuery<{ rows: { id: string; key: string; title: string }[]; cols: { id: string; key: string; title: string }[];
    cells: { row: string; col: string; type: string; suspect: boolean }[];
    total_rows: number; total_cols: number; truncated: boolean; rows_covered_pct: number }>({
    queryKey: pk(key, "matrix", rows, cols),
    queryFn: () => api.get(`/projects/${key}/trace-matrix${qs({ rows: rows ?? "", cols: cols ?? "" })}`),
    enabled: !!rows && !!cols,
  });
}

export function useBaselines(key: string) {
  return useQuery<Baseline[]>({ queryKey: pk(key, "baselines"), queryFn: () => api.get(`/projects/${key}/baselines`) });
}

export function useBaseline(key: string, id: string | null) {
  return useQuery<BaselineDetail>({
    queryKey: pk(key, "baseline", id),
    queryFn: () => api.get(`/projects/${key}/baselines/${id}`),
    enabled: !!id,
  });
}

export function useBaselineCompare(key: string, a: string | null, b: string | null) {
  return useQuery<BaselineCompare>({
    queryKey: pk(key, "compare", a, b),
    queryFn: () => api.get(`/projects/${key}/baselines/${a}/compare${qs({ to: b ?? undefined })}`),
    enabled: !!a,
  });
}

export function useFeatureModel(key: string) {
  return useQuery<FeatureModel>({
    queryKey: pk(key, "features"),
    queryFn: () => api.get(`/projects/${key}/variants/feature-model`),
  });
}

export function useResolve(key: string, selection: string[] | null) {
  return useQuery<Resolved>({
    queryKey: pk(key, "resolve", selection),
    queryFn: () => api.post(`/projects/${key}/variants/configure`, { selection }),
    enabled: selection !== null,
    placeholderData: (prev) => prev,
  });
}

export function useAudit(key: string, action?: string | null) {
  return useQuery<AuditEntry[]>({
    queryKey: pk(key, "audit", action),
    queryFn: () => api.get(`/projects/${key}/audit${qs({ action, limit: 300 })}`),
  });
}

export function useMembers(key: string) {
  return useQuery<Member[]>({ queryKey: pk(key, "members"), queryFn: () => api.get(`/projects/${key}/members`) });
}

export function useDirectory() {
  return useQuery<UserRef[]>({ queryKey: ["directory"], queryFn: () => api.get("/users/directory"), staleTime: 60_000 });
}

export function useUsers(enabled = true) {
  return useQuery<AdminUser[]>({ queryKey: ["users"], queryFn: () => api.get("/users"), enabled });
}

export function useTokens() {
  return useQuery<ApiToken[]>({ queryKey: ["tokens"], queryFn: () => api.get("/auth/tokens") });
}

export function useIntegrations(key: string, enabled = true) {
  return useQuery<Integrations>({
    queryKey: pk(key, "integrations"),
    queryFn: () => api.get(`/projects/${key}/integrations`),
    enabled,
  });
}

export function useSearch(q: string) {
  return useQuery<Item[]>({ queryKey: ["search", q], queryFn: () => api.get(`/search${qs({ q })}`), enabled: q.length > 1 });
}

/** A mutation that refreshes the project's queries on success and shows errors as notifications. */
export function useProjectMutation<TVars, TResult = unknown>(
  projectKey: string | null,
  fn: (vars: TVars) => Promise<TResult>,
  opts: { success?: string | ((r: TResult) => string); onSuccess?: (r: TResult, v: TVars) => void; silentError?: boolean } = {},
) {
  const qc = useQueryClient();
  return useMutation<TResult, ApiError, TVars>({
    mutationFn: fn,
    onSuccess: (result, vars) => {
      if (projectKey) qc.invalidateQueries({ queryKey: ["p", projectKey] });
      qc.invalidateQueries({ queryKey: ["inbox"] });
      if (opts.success) {
        notifications.show({ color: "teal", message: typeof opts.success === "function" ? opts.success(result) : opts.success });
      }
      opts.onSuccess?.(result, vars);
    },
    onError: (err) => {
      if (!opts.silentError) notifications.show({ color: "red", title: tx("Action failed"), message: err.full ?? err.message });
    },
  });
}

// --- verification exchange: uploads are plain functions, the dialogs decide when a dry run or an apply happens ---------

export function postImportResults(key: string, run: string, file: File, o: { dry_run: boolean; overwrite: boolean; skip_invalid: boolean }) {
  const form = new FormData();
  form.append("file", file);
  form.append("dry_run", String(o.dry_run));
  form.append("overwrite", String(o.overwrite));
  form.append("skip_invalid", String(o.skip_invalid));
  return api.upload<ImportResultsReport>(`/projects/${key}/test-runs/${run}/import-results`, form);
}

export function postCiImport(key: string, file: File, o: { dry_run: boolean; format: string; build?: string; environment?: string; variant?: string }) {
  const form = new FormData();
  form.append("file", file);
  form.append("format", o.format || "auto");
  form.append("dry_run", String(o.dry_run));
  if (o.build) form.append("build", o.build);
  if (o.environment) form.append("environment", o.environment);
  if (o.variant) form.append("variant", o.variant);
  return api.upload<CiImportReport>(`/projects/${key}/test-runs/import-ci`, form);
}

export function postCaseImport(key: string, file: File, o: { dry_run: boolean; default_type?: string | null; default_parent?: string | null }) {
  const form = new FormData();
  form.append("file", file);
  form.append("dry_run", String(o.dry_run));
  if (o.default_type) form.append("default_type", o.default_type);
  if (o.default_parent) form.append("default_parent", o.default_parent);
  return api.upload<CaseImportReport>(`/projects/${key}/test-cases/import`, form);
}

export const useItemBranches = itemQuery<BranchInfo[]>("branches", "/branches");

export function useMergePreview(key: string, branchId: string | null) {
  return useQuery<MergePreview>({
    queryKey: pk(key, "merge-preview", branchId),
    queryFn: () => api.get(`/projects/${key}/branches/${branchId}/preview`),
    enabled: !!branchId,
  });
}

export function useReports(key: string) {
  return useQuery<ReportSummary[]>({ queryKey: pk(key, "reports"), queryFn: () => api.get(`/projects/${key}/reports`) });
}

export function useReportTemplates(key: string) {
  return useQuery<ReportTemplate[]>({ queryKey: pk(key, "report-templates"), queryFn: () => api.get(`/projects/${key}/report-templates`) });
}

export function useReport(key: string, id: string) {
  return useQuery<Report>({ queryKey: pk(key, "report", id), queryFn: () => api.get(`/projects/${key}/reports/${id}`) });
}

export function useReportData(key: string, id: string, enabled = true) {
  return useQuery<Record<string, WidgetData>>({
    queryKey: pk(key, "report", id, "data"),
    queryFn: () => api.get(`/projects/${key}/reports/${id}/data`),
    enabled,
  });
}

/** Live evaluation of a (possibly unsaved) widget definition. */
export function useWidgetPreview(key: string, widget: ReportWidget | null) {
  return useQuery<WidgetData>({
    queryKey: pk(key, "widget-preview", widget),
    queryFn: () => api.post(`/projects/${key}/reports/preview-widget`, widget),
    enabled: !!widget,
    placeholderData: (prev) => prev,
  });
}

export interface DocViewParams { at?: string | null; baseline?: string | null; variant?: string | null; numbering?: boolean }

export function useDocument(key: string, docKey: string, p: DocViewParams) {
  const query = qs({ at: p.at, baseline: p.baseline, variant: p.variant, numbering: p.numbering === false ? "false" : undefined });
  return useQuery<DocSnapshot, ApiError>({
    queryKey: pk(key, "document", docKey, query),
    queryFn: () => api.get(`/projects/${key}/items/${docKey}/document${query}`),
    placeholderData: (prev) => prev,
  });
}

export function useDocumentHistory(key: string, docKey: string, enabled = true) {
  return useQuery<DocHistory>({
    queryKey: pk(key, "document-history", docKey),
    queryFn: () => api.get(`/projects/${key}/items/${docKey}/document-history`),
    enabled,
  });
}

export function useCompare(key: string, left: DocStateRef | null, right: DocStateRef | null, fields?: string[] | null) {
  return useQuery<CompareResult, ApiError>({
    queryKey: pk(key, "compare-docs", left, right, fields),
    queryFn: () => api.post(`/projects/${key}/compare-documents`, { left, right, fields: fields?.length ? fields : null }),
    enabled: !!left && !!right,
  });
}

export function useThreads(key: string, itemKey: string | null, document = false) {
  return useQuery<CommentThread[]>({
    queryKey: pk(key, "threads", itemKey, document),
    queryFn: () => api.get(`/projects/${key}/items/${itemKey}/${document ? "document-comments" : "comments"}`),
    enabled: !!itemKey,
  });
}

export function useCollections(key: string) {
  return useQuery<DocCollection[]>({ queryKey: pk(key, "collections"), queryFn: () => api.get(`/projects/${key}/collections`) });
}

export function useRecycleBin(key: string, enabled = true) {
  return useQuery<RecycledItem[]>({ queryKey: pk(key, "recycle-bin"), queryFn: () => api.get(`/projects/${key}/recycle-bin`), enabled });
}

export function useVersion(key: string, itemKey: string, versionNo: number | null) {
  return useQuery<import("./types").Version>({
    queryKey: pk(key, "item", itemKey, "version", versionNo),
    queryFn: () => api.get(`/projects/${key}/items/${itemKey}/versions/${versionNo}`),
    enabled: versionNo !== null,
  });
}

// --- engineering backbone --------------------------------------------------------------------------------

export function useNotifications(enabled = true) {
  return useQuery<NotificationList>({ queryKey: ["notifications"], queryFn: () => api.get("/notifications?limit=40"),
    enabled, refetchInterval: 120_000 });
}

export function useWatch(key: string, itemKey: string, enabled = true) {
  return useQuery<{ watching: boolean; watchers: number }>({ queryKey: pk(key, "item", itemKey, "watch"),
    queryFn: () => api.get(`/projects/${key}/items/${itemKey}/watch`), enabled: enabled && !!itemKey });
}

export function useSavedQueries(key: string, enabled = true) {
  return useQuery<SavedQuery[]>({ queryKey: pk(key, "queries"), queryFn: () => api.get(`/projects/${key}/queries`), enabled });
}

export function useRisks(key: string) {
  return useQuery<RiskOverview>({ queryKey: pk(key, "risks"), queryFn: () => api.get(`/projects/${key}/risks`) });
}

/** The rating matrices (every matrix field of the information model) with their rated / unrated counts. */
export function useMatrices(key: string, enabled = true) {
  return useQuery<MatrixOverview>({ queryKey: pk(key, "matrices"), enabled, queryFn: () => api.get(`/projects/${key}/matrices`) });
}

/** One rating matrix with the item count per cell. */
export function useMatrix(key: string, type: string | null, field: string | null, includeObsolete = false) {
  return useQuery<MatrixDetail>({
    queryKey: pk(key, "matrices", type, field, includeObsolete), enabled: !!type && !!field,
    queryFn: () => api.get(`/projects/${key}/matrices/${type}/${field}${qs({ include_obsolete: includeObsolete ? "true" : undefined })}`),
  });
}

export function useBom(key: string, rootKey: string | null, effective: string | null, view: string | null = null) {
  return useQuery<Bom>({ queryKey: pk(key, "bom", rootKey, effective, view), enabled: !!rootKey,
    queryFn: () => api.get(`/projects/${key}/items/${rootKey}/bom${qs({ effective, view })}`) });
}

export function useWhereUsed(key: string, itemKey: string, enabled = true) {
  return useQuery<WhereUsed>({ queryKey: pk(key, "item", itemKey, "where-used"), enabled,
    queryFn: () => api.get(`/projects/${key}/items/${itemKey}/where-used`) });
}

export function usePlans(key: string) {
  return useQuery<Plans>({ queryKey: pk(key, "plans"), queryFn: () => api.get(`/projects/${key}/plans`) });
}

export function usePlan(key: string, releaseKey: string | null) {
  return useQuery<PlanDetail>({ queryKey: pk(key, "plans", releaseKey), enabled: !!releaseKey,
    queryFn: () => api.get(`/projects/${key}/plans/${releaseKey}`) });
}

export function useTemplateUpdates(key: string, enabled = true) {
  return useQuery<TemplateUpdates>({ queryKey: pk(key, "template-updates"), enabled,
    queryFn: () => api.get(`/projects/${key}/template-updates`) });
}

export function useOidcConfig() {
  return useQuery<{ enabled: boolean; label: string }>({ queryKey: ["oidc"], queryFn: () => api.get("/auth/oidc/config"),
    staleTime: 300_000, retry: false });
}

export function useFileHistory(key: string, itemKey: string, attachmentId: string | null) {
  return useQuery<FileRevision[]>({
    queryKey: pk(key, "item", itemKey, "file-history", attachmentId),
    queryFn: () => api.get(`/projects/${key}/items/${itemKey}/attachments/${attachmentId}/history`),
    enabled: !!attachmentId,
  });
}

export function useMyCheckouts() {
  return useQuery<MyCheckout[]>({ queryKey: ["checkouts"], queryFn: () => api.get("/checkouts/mine") });
}

export function useDocTemplates(key: string) {
  return useQuery<DocTemplateInfo[]>({ queryKey: pk(key, "doc-templates"), queryFn: () => api.get(`/projects/${key}/doc-templates`) });
}

export function useBoards(key: string) {
  return useQuery<Board[]>({ queryKey: pk(key, "boards"), queryFn: () => api.get(`/projects/${key}/boards`) });
}

export function useItemWork(key: string, itemKey: string) {
  return useQuery<ItemWork>({ queryKey: pk(key, "work", itemKey), queryFn: () => api.get(`/projects/${key}/items/${itemKey}/work`) });
}

export function useTimesheet(key: string, week: string, user: string | null) {
  return useQuery<Timesheet>({ queryKey: pk(key, "timesheet", week, user), queryFn: () => api.get(`/projects/${key}/timesheet${qs({ week, user: user ?? undefined })}`),
    placeholderData: (prev) => prev });
}

export function useResources(key: string, start: string | null, weeks: number) {
  return useQuery<Resources>({ queryKey: pk(key, "resources", start, weeks), queryFn: () => api.get(`/projects/${key}/resources${qs({ start: start ?? undefined, weeks })}`),
    placeholderData: (prev) => prev });
}

export function useTimeline(key: string, baseline: string | null) {
  return useQuery<Timeline>({ queryKey: pk(key, "timeline", baseline), queryFn: () => api.get(`/projects/${key}/timeline${qs({ baseline })}`),
    placeholderData: (prev) => prev });
}

// --- function orientation (docs/21): read-only views, a computation per request -----------------------------------

/** Evidence per compliance requirement for a stored configuration; without one only the list of configurations. */
export function useEvidence(key: string, variant: string | null) {
  return useQuery<EvidenceView>({
    queryKey: pk(key, "evidence", variant),
    queryFn: () => api.get(`/projects/${encodeURIComponent(key)}/functional/evidence${qs({ variant })}`),
    placeholderData: (prev) => prev,
  });
}

/** The same for an ad-hoc selection of feature codes (offer phase): nothing is stored. */
export function useEvidenceSelection(key: string, selection: string[] | null) {
  return useQuery<EvidenceView>({
    queryKey: pk(key, "evidence-selection", selection),
    queryFn: () => api.post(`/projects/${encodeURIComponent(key)}/functional/evidence`, { selection }),
    enabled: selection !== null,
    placeholderData: (prev) => prev,
  });
}

export function useChains(key: string, variant: string | null) {
  return useQuery<ChainList>({
    queryKey: pk(key, "chains", variant),
    queryFn: () => api.get(`/projects/${encodeURIComponent(key)}/functional/chains${qs({ variant })}`),
    placeholderData: (prev) => prev,
  });
}

export function useChain(key: string, chainKey: string, variant: string | null) {
  return useQuery<ChainDetail, ApiError>({
    queryKey: pk(key, "chain", chainKey, variant),
    queryFn: () => api.get(`/projects/${encodeURIComponent(key)}/functional/chains/${encodeURIComponent(chainKey)}${qs({ variant })}`),
    placeholderData: (prev) => prev,
  });
}

export function useShelf(key: string) {
  return useQuery<Shelf>({ queryKey: pk(key, "shelf"), queryFn: () => api.get(`/projects/${encodeURIComponent(key)}/functional/shelf`) });
}

// --- derivation rules ----------------------------------------------------------------------------------------------

export function useDerivationRules(key: string, enabled = true) {
  return useQuery<{ rules: DerivationRuleInfo[]; model: DerivationModelInfo | null; limits: { proposals: number; scope: number; model_sources: number } }>({
    queryKey: pk(key, "derivation-rules"), queryFn: () => api.get(`/projects/${key}/derivation/rules`), enabled,
  });
}
