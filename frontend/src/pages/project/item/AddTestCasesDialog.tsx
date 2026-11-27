import { useEffect, useMemo, useState } from "react";
import {
  Alert, Badge, Button, Card, Checkbox, Group, Modal, MultiSelect, Pagination, SegmentedControl, Select, Stack, Table, Tabs, Text, Textarea, Tooltip, UnstyledButton,
} from "@mantine/core";
import { IconInfoCircle, IconPin } from "@tabler/icons-react";
import { useMutation } from "@tanstack/react-query";
import { notifications } from "@mantine/notifications";
import { api, ApiError } from "@/api/client";
import { useBaselinesContaining, useDirectory, useItems, useProjectMutation, useTestRuns } from "@/api/hooks";
import type { CandidateStatus, ItemDetail, QueryState, RunResult, SelectionBody, SelectionCandidate, SelectionResult, TestRecord } from "@/api/types";
import { RUN_RESULTS } from "@/api/types";
import { ItemLink } from "@/components/badges";
import { ItemPicker } from "@/components/ItemPicker";
import { QueryBar } from "@/components/QueryBar";
import { RESULT_COLORS, RESULT_LABELS } from "@/components/RunParts";
import { fmtDate } from "@/lib/format";
import { tx } from "@/lib/i18n";
import { queryFields } from "@/lib/queryFields";
import { useProjectCtx } from "../ProjectLayout";

const PAGE = 50;

const STATUS: Record<CandidateStatus, { label: string; color: string }> = {
  new: { label: tx("new"), color: "green" },
  already_in_run: { label: tx("already in run"), color: "gray" },
  version_conflict: { label: tx("version conflict"), color: "orange" },
  pinned_existing: { label: tx("will be pinned to the baseline"), color: "violet" },
  obsolete_skipped: { label: tx("obsolete — skipped"), color: "gray" },
  unreleased_skipped: { label: tx("unreleased — skipped"), color: "gray" },
  deleted_skipped: { label: tx("deleted — skipped"), color: "red" },
  not_a_test_case: { label: tx("not a test case"), color: "gray" },
};

type Tab = "project" | "spec" | "query" | "runs";
/** The regression case: what failed or was blocked in earlier runs is tested again. */
const DEFAULT_RESULTS: RunResult[] = ["failed", "blocked"];

/** Candidates the apply acts on: new records, and records that only follow the head and are pinned now. */
const ADDABLE: CandidateStatus[] = ["new", "pinned_existing"];
const RULES: Record<string, string> = { latest: tx("latest revisions"), released: tx("released revisions only") };

/** Adds test cases to a run from the project's test cases, from a specification (live or on a baseline), by a query or
 *  from the results of earlier runs (regression): every source is previewed with a dry run first, nothing is written before the user confirms. */
export function AddTestCasesDialog({ run, records, opened, onClose }: { run: ItemDetail; records: TestRecord[]; opened: boolean; onClose: () => void }) {
  const { key, model } = useProjectCtx();
  const sem = model.config.semantics;
  const users = useDirectory().data ?? [];
  const [tab, setTab] = useState<Tab>("project");
  const [pin, setPin] = useState(false);
  const [preview, setPreview] = useState<SelectionResult | null>(null);
  const [ticked, setTicked] = useState<Set<string>>(new Set());

  // project test cases
  const [query, setQuery] = useState<QueryState>({ q: "", conditions: [] });
  const [page, setPage] = useState(1);
  const [checked, setChecked] = useState<Set<string>>(new Set());
  const [allMatching, setAllMatching] = useState(false);
  // specification
  const [doc, setDoc] = useState<string | null>(null);
  const [mode, setMode] = useState<"live" | "baseline">("live");
  const [baseline, setBaseline] = useState<string | null>(null);
  const [applyVariant, setApplyVariant] = useState(true);
  const [includeObsolete, setIncludeObsolete] = useState(false);
  // query text
  const [ql, setQl] = useState("");
  // earlier runs
  const [runMode, setRunMode] = useState<"runs" | "release">("runs");
  const [fromRuns, setFromRuns] = useState<string[]>([]);
  const [fromRelease, setFromRelease] = useState<string | null>(null);
  const [subreleases, setSubreleases] = useState(true);
  const [runResults, setRunResults] = useState<RunResult[]>(DEFAULT_RESULTS);

  const inRun = useMemo(() => new Set(records.map((r) => r.test_case)), [records]);
  const releases = useItems(key, { type: model.releaseType ? [model.releaseType.key] : [], limit: 200 }, opened && !!model.releaseType).data?.items ?? [];
  const fields = useMemo(() => queryFields(model, { users, types: sem.test_case_types,
    releases: releases.map((r) => ({ value: r.key, label: `${r.key} — ${r.title}` })) }), [model, users, releases, sem.test_case_types]);
  const { data: list, isFetching } = useItems(key, { q: query.q || undefined, conditions: query.conditions, type: sem.test_case_types, sort: "key",
    limit: PAGE, offset: (page - 1) * PAGE }, opened && tab === "project");
  const earlierRuns = useTestRuns(key, { limit: 200 }, opened && tab === "runs").data ?? [];
  const baselines = useBaselinesContaining(key, mode === "baseline" ? doc : null).data ?? [];

  // structural roots a run can be selected from: documents and headings
  const roots = useMemo(() => {
    const structural = new Set(model.config.link_types.filter((lt) => lt.structural).flatMap((lt) => lt.sources));
    const docs = model.config.item_types.filter((t) => structural.has(t.key) && (t.document || t.key === sem.heading_type)).map((t) => t.key);
    return docs.length ? docs : [...structural];
  }, [model, sem.heading_type]);

  useEffect(() => { setPreview(null); setTicked(new Set()); }, [tab, doc, mode, baseline, applyVariant, includeObsolete, ql, pin, checked, allMatching, query,
    runMode, fromRuns, fromRelease, subreleases, runResults]);
  useEffect(() => { setBaseline(null); }, [doc, mode]);
  useEffect(() => { if (opened) { setPreview(null); setChecked(new Set()); setAllMatching(false); setRunResults(DEFAULT_RESULTS); } }, [opened]);

  const frozenByBaseline = tab === "spec" && mode === "baseline";
  const body = (): SelectionBody | null => {
    const base = { pin: pin || frozenByBaseline };
    if (tab === "project") {
      if (allMatching) return { source: "query", query: { q: query.q || undefined, cond: query.conditions, type: sem.test_case_types }, ...base };
      return checked.size ? { source: "keys", keys: [...checked], ...base } : null;
    }
    if (tab === "spec") {
      if (!doc || (mode === "baseline" && !baseline)) return null;
      return { source: "document", document: doc, baseline: mode === "baseline" ? baseline : null, apply_variant: applyVariant, include_obsolete: includeObsolete, ...base };
    }
    if (tab === "runs") {
      if (runMode === "runs" ? !fromRuns.length : !fromRelease) return null;
      return { source: "run", run: runMode === "runs" ? { runs: fromRuns, results: runResults } : { release: fromRelease!, subreleases, results: runResults }, ...base };
    }
    return ql.trim() ? { source: "query", query: { ql: ql.trim(), type: sem.test_case_types }, ...base } : null;
  };
  const request = body();
  // a dry run writes nothing, so it does not refresh the project's queries
  const dry = useMutation<SelectionResult, ApiError, SelectionBody>({
    mutationFn: (b) => api.post<SelectionResult>(`/projects/${key}/test-runs/${run.key}/selection?dry_run=true`, b),
    onSuccess: (r) => { setPreview(r); setTicked(new Set(r.candidates.filter((c) => ADDABLE.includes(c.status)).map((c) => c.key))); },
    onError: (err) => notifications.show({ color: "red", title: tx("Action failed"), message: err.full }),
  });
  const apply = useProjectMutation(key, (b: SelectionBody) => api.post<SelectionResult>(`/projects/${key}/test-runs/${run.key}/selection?dry_run=false`, b), {
    success: (r) => {
      const skipped = Object.entries(r.counts ?? {}).filter(([k, n]) => !ADDABLE.includes(k as CandidateStatus) && n).map(([k, n]) => `${n} ${STATUS[k as CandidateStatus]?.label ?? k}`);
      const pinned = r.counts?.pinned_existing ?? 0;
      return tx("Added {n} test case(s)", { n: r.added }) + (pinned ? ` · ${tx("{n} existing record(s) pinned", { n: pinned })}` : "")
        + (skipped.length ? ` (${skipped.join(", ")})` : "");
    },
    onSuccess: () => onClose(),
  });

  const fromRun = preview?.source === "run";
  const addable = preview?.candidates.filter((c) => ADDABLE.includes(c.status)) ?? [];
  const toAdd = addable.filter((c) => ticked.has(c.key)).length;
  const pageKeys = (list?.items ?? []).filter((i) => !inRun.has(i.key)).map((i) => i.key);
  const allOnPage = pageKeys.length > 0 && pageKeys.every((k) => checked.has(k));
  const toggleChecked = (k: string) => { const s = new Set(checked); if (s.has(k)) s.delete(k); else s.add(k); setChecked(s); setAllMatching(false); };
  const toggleTicked = (k: string) => { const s = new Set(ticked); if (s.has(k)) s.delete(k); else s.add(k); setTicked(s); };
  const selectedCount = allMatching ? list?.total ?? 0 : checked.size;
  const send = () => request && apply.mutate({ ...request, include: [...ticked] });

  return (
    <Modal opened={opened} onClose={onClose} size="xl" title={tx("Add test cases")}>
      <Stack gap="sm" data-testid="add-cases-dialog">
        <Tabs value={tab} onChange={(v) => v && setTab(v as Tab)} keepMounted={false}>
          <Tabs.List mb="sm">
            <Tabs.Tab value="project" data-testid="add-tab-project">{tx("Project test cases")}</Tabs.Tab>
            <Tabs.Tab value="spec" data-testid="add-tab-spec">{tx("From specification")}</Tabs.Tab>
            <Tabs.Tab value="query" data-testid="add-tab-query">{tx("By query")}</Tabs.Tab>
            <Tabs.Tab value="runs" data-testid="add-tab-runs">{tx("From earlier runs")}</Tabs.Tab>
          </Tabs.List>

          <Tabs.Panel value="project">
            <Stack gap="xs">
              <QueryBar projectKey={key} value={query} onChange={(v) => { setQuery(v); setPage(1); setChecked(new Set()); setAllMatching(false); }} fields={fields} />
              <Card withBorder padding={0}>
                <Table.ScrollContainer minWidth={560} mah={300}>
                  <Table stickyHeader verticalSpacing={4} data-testid="pick-table" style={{ opacity: isFetching ? 0.7 : 1 }}>
                    <Table.Thead>
                      <Table.Tr>
                        <Table.Th w={34}><Checkbox size="xs" aria-label={tx("Select page")} checked={allOnPage} disabled={!pageKeys.length}
                          indeterminate={!allOnPage && pageKeys.some((k) => checked.has(k))} data-testid="pick-select-page"
                          onChange={() => { setAllMatching(false); setChecked(allOnPage ? new Set() : new Set(pageKeys)); }} /></Table.Th>
                        <Table.Th w={100}>{tx("Key")}</Table.Th><Table.Th>{tx("Title")}</Table.Th><Table.Th w={110}>{tx("Status")}</Table.Th><Table.Th w={90}>{tx("Version")}</Table.Th>
                      </Table.Tr>
                    </Table.Thead>
                    <Table.Tbody>
                      {list?.items.map((i) => {
                        const present = inRun.has(i.key);
                        return (
                          <Table.Tr key={i.id} c={present ? "dimmed" : undefined} data-testid={`pick-row-${i.key}`}>
                            <Table.Td><Checkbox size="xs" aria-label={tx("Select {key}", { key: i.key })} disabled={present} checked={!present && (allMatching || checked.has(i.key))}
                              onChange={() => toggleChecked(i.key)} data-testid={`pick-select-${i.key}`} /></Table.Td>
                            <Table.Td><ItemLink item={i} /></Table.Td>
                            <Table.Td><Text size="sm" lineClamp={1}>{i.title}</Text></Table.Td>
                            <Table.Td>{present ? <Badge size="xs" color="gray" data-testid={`pick-inrun-${i.key}`}>{tx("in run")}</Badge> : <Text size="xs">{i.lifecycle.label}</Text>}</Table.Td>
                            <Table.Td><Text size="xs" className="mono">{i.version}</Text></Table.Td>
                          </Table.Tr>
                        );
                      })}
                      {list && list.items.length === 0 && <Table.Tr><Table.Td colSpan={5}><Text c="dimmed" ta="center" py="sm">{tx("No items match.")}</Text></Table.Td></Table.Tr>}
                    </Table.Tbody>
                  </Table>
                </Table.ScrollContainer>
              </Card>
              <Group justify="space-between">
                <Group gap="xs">
                  <Text size="sm" data-testid="pick-count">{tx("{n} selected", { n: selectedCount })}</Text>
                  {allOnPage && !allMatching && (list?.total ?? 0) > PAGE && (
                    <Button size="compact-xs" variant="subtle" onClick={() => setAllMatching(true)} data-testid="pick-select-all">{tx("Select all {n} results", { n: list?.total })}</Button>
                  )}
                </Group>
                {list && list.total > PAGE && <Pagination size="sm" total={Math.ceil(list.total / PAGE)} value={page} onChange={setPage} />}
              </Group>
            </Stack>
          </Tabs.Panel>

          <Tabs.Panel value="spec">
            <Stack gap="xs">
              <ItemPicker label={tx("Specification")} types={roots} value={doc} onChange={setDoc} testId="spec-picker" placeholder={tx("Search by key or title…")}
                description={tx("A document or section whose test cases are selected, in document order")} />
              <SegmentedControl value={mode} onChange={(v) => setMode(v as "live" | "baseline")} data-testid="spec-mode"
                data={[{ value: "live", label: tx("Live document") }, { value: "baseline", label: tx("Baseline") }]} />
              {mode === "baseline" && (
                <Select label={tx("Baseline")} placeholder={baselines.length || !doc ? tx("Choose a baseline") : tx("No baseline contains this specification")}
                  disabled={!doc} value={baseline} onChange={setBaseline} data-testid="spec-baseline"
                  data={baselines.map((b) => ({ value: b.id, label: `${b.name} — ${fmtDate(b.created_at)} · ${tx("{n} items", { n: b.item_count })} · ${RULES[b.revision_rule] ?? b.revision_rule}` }))}
                  description={tx("The run executes exactly the versions of this baseline; later changes do not affect it.")} />
              )}
              <Group gap="lg">
                <Checkbox size="xs" label={tx("Apply the variant of the run")} checked={applyVariant} onChange={(e) => setApplyVariant(e.currentTarget.checked)} />
                <Checkbox size="xs" label={tx("Include obsolete test cases")} checked={includeObsolete} onChange={(e) => setIncludeObsolete(e.currentTarget.checked)} />
              </Group>
            </Stack>
          </Tabs.Panel>

          <Tabs.Panel value="query">
            <Textarea label={tx("Query")} autosize minRows={2} value={ql} onChange={(e) => setQl(e.currentTarget.value)} data-testid="add-ql"
              placeholder="state:ready test_level:system" description={tx("Query language, as in the item list; only test cases are selected")} />
          </Tabs.Panel>

          <Tabs.Panel value="runs">
            <Stack gap="xs">
              <SegmentedControl value={runMode} onChange={(v) => setRunMode(v as "runs" | "release")} data-testid="runs-mode"
                data={[{ value: "runs", label: tx("Chosen runs") }, { value: "release", label: tx("Runs of a release") }]} />
              {runMode === "runs" ? (
                <MultiSelect label={tx("Earlier runs")} placeholder={fromRuns.length ? undefined : tx("Choose runs")} searchable clearable maxValues={50}
                  value={fromRuns} onChange={setFromRuns} data-testid="runs-select" nothingFoundMessage={tx("No matching items")}
                  data={earlierRuns.filter((r) => r.key !== run.key).map((r) => ({ value: r.key, label: `${r.key} — ${r.title}` }))}
                  description={tx("The test cases of these runs are selected, filtered by their result in the run")} />
              ) : (
                <>
                  <Select label={tx("Release")} placeholder={tx("Choose a release")} searchable clearable value={fromRelease} onChange={setFromRelease} data-testid="runs-release"
                    data={releases.map((r) => ({ value: r.key, label: `${r.key} — ${r.title}` }))}
                    description={tx("The runs planned into this release are used")} />
                  <Checkbox size="xs" label={tx("Include sub-releases")} checked={subreleases} onChange={(e) => setSubreleases(e.currentTarget.checked)} data-testid="runs-subreleases" />
                </>
              )}
              <div>
                <Text size="sm" fw={500} mb={4}>{tx("Take over cases with the result")}</Text>
                <Group gap="xs" data-testid="runs-results">
                  {RUN_RESULTS.map((r) => (
                    <UnstyledButton key={r} data-testid={`runs-result-${r}`} aria-pressed={runResults.includes(r)}
                      onClick={() => setRunResults(runResults.includes(r) ? runResults.filter((x) => x !== r) : [...runResults, r])}>
                      <Badge color={RESULT_COLORS[r]} variant={runResults.includes(r) ? "filled" : "light"} style={{ cursor: "pointer" }}>{RESULT_LABELS[r]}</Badge>
                    </UnstyledButton>
                  ))}
                </Group>
                {runResults.length === 0 && <Text size="xs" c="orange" mt={4} data-testid="runs-no-filter">{tx("No result chosen: every test case of these runs is taken over.")}</Text>}
              </div>
            </Stack>
          </Tabs.Panel>
        </Tabs>

        <Checkbox size="xs" checked={pin || frozenByBaseline} disabled={frozenByBaseline} onChange={(e) => setPin(e.currentTarget.checked)} data-testid="add-pin"
          label={<Group gap={4}><IconPin size={12} />{tx("Freeze versions")}</Group>}
          description={frozenByBaseline ? tx("A baseline always freezes the versions.") : tx("The run executes the versions as they are now, even if the test cases change later.")} />

        {preview && (
          <Card withBorder padding={0} data-testid="preview-table">
            <Group justify="space-between" p="xs" pb={4}>
              <Group gap={6}>
                <Text size="sm" fw={600}>{tx("Preview")}</Text>
                {preview.document && <Badge variant="light" style={{ textTransform: "none" }}>{preview.document.key}</Badge>}
                {preview.baseline && <Badge variant="light" color="violet" leftSection={<IconPin size={10} />} style={{ textTransform: "none" }}>{preview.baseline.name}</Badge>}
                {preview.release && <Badge variant="light" color="indigo" style={{ textTransform: "none" }}>{preview.release.key}</Badge>}
                {(preview.from_runs ?? []).map((r) => <Badge key={r.key} variant="light" color="gray" style={{ textTransform: "none" }} data-testid={`preview-from-${r.key}`}>{r.key}</Badge>)}
              </Group>
              <Group gap={6}>
                {(Object.entries(preview.counts ?? {}) as [CandidateStatus, number][]).filter(([, n]) => n > 0).map(([k, n]) => (
                  <Badge key={k} size="sm" variant="light" color={STATUS[k]?.color ?? "gray"} data-testid={`preview-count-${k}`}>{n} {STATUS[k]?.label ?? k}</Badge>
                ))}
              </Group>
            </Group>
            {preview.truncated && <Alert color="orange" py={4} icon={<IconInfoCircle size={14} />}>{tx("The result was cut off; refine the selection.")}</Alert>}
            <Table.ScrollContainer minWidth={560} mah={260}>
              <Table stickyHeader verticalSpacing={4}>
                <Table.Thead><Table.Tr><Table.Th w={34} /><Table.Th w={40}>#</Table.Th><Table.Th w={100}>{tx("Test case")}</Table.Th><Table.Th>{tx("Title")}</Table.Th><Table.Th w={150}>{tx("Status")}</Table.Th><Table.Th w={150}>{tx("Version")}</Table.Th>{fromRun && <Table.Th w={150}>{tx("Taken from")}</Table.Th>}</Table.Tr></Table.Thead>
                <Table.Tbody>
                  {preview.candidates.map((c, i) => <PreviewRow key={c.key} c={c} n={i + 1} showOrigin={fromRun} ticked={ticked.has(c.key)} onToggle={() => toggleTicked(c.key)} />)}
                  {preview.candidates.length === 0 && <Table.Tr><Table.Td colSpan={fromRun ? 7 : 6}><Text c="dimmed" ta="center" py="sm">{tx("No test cases found.")}</Text></Table.Td></Table.Tr>}
                </Table.Tbody>
              </Table>
            </Table.ScrollContainer>
          </Card>
        )}

        <Group justify="flex-end">
          <Button variant="default" onClick={onClose}>{tx("Cancel")}</Button>
          <Button variant="light" disabled={!request} loading={dry.isPending} onClick={() => request && dry.mutate(request)} data-testid="add-preview">{tx("Preview")}</Button>
          <Button disabled={!preview || toAdd === 0} loading={apply.isPending} onClick={send} data-testid="add-apply">{tx("Add {n} test cases", { n: toAdd })}</Button>
        </Group>
      </Stack>
    </Modal>
  );
}

function PreviewRow({ c, n, ticked, onToggle, showOrigin }: { c: SelectionCandidate; n: number; ticked: boolean; onToggle: () => void; showOrigin: boolean }) {
  const st = STATUS[c.status] ?? { label: c.status, color: "gray" };
  const addable = ADDABLE.includes(c.status);
  const newer = c.current_version && c.current_version !== c.version;
  return (
    <Table.Tr c={addable ? undefined : "dimmed"} data-testid={`preview-row-${c.key}`}>
      <Table.Td><Checkbox size="xs" disabled={!addable} checked={addable && ticked} onChange={onToggle} aria-label={tx("Select {key}", { key: c.key })} data-testid={`preview-select-${c.key}`} /></Table.Td>
      <Table.Td><Text size="xs" c="dimmed">{n}</Text></Table.Td>
      <Table.Td><ItemLink item={{ key: c.key }} /></Table.Td>
      <Table.Td><Text size="sm" lineClamp={1}>{c.title}</Text></Table.Td>
      <Table.Td><Badge size="xs" variant="light" color={st.color}>{st.label}</Badge></Table.Td>
      <Table.Td>
        <Group gap={4} wrap="nowrap">
          <Text size="xs" className="mono" data-testid={`preview-version-${c.key}`}>{c.version}</Text>
          {newer && <Tooltip label={tx("Test case is now {v} — this record executes {w}", { v: c.current_version, w: c.version })}><Badge size="xs" color="orange">{tx("now {v}", { v: c.current_version })}</Badge></Tooltip>}
        </Group>
      </Table.Td>
      {showOrigin && (
        <Table.Td>
          {c.origin && (
            <Group gap={4} wrap="nowrap" data-testid={`preview-origin-${c.key}`}>
              <Text size="xs" className="item-key">{c.origin.run}</Text>
              <Badge size="xs" variant="light" color={RESULT_COLORS[c.origin.result]}>{RESULT_LABELS[c.origin.result]}</Badge>
            </Group>
          )}
        </Table.Td>
      )}
    </Table.Tr>
  );
}
