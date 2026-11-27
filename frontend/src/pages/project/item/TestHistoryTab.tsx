import { useState } from "react";
import { Badge, Card, Checkbox, Group, Pagination, Select, Stack, Table, Text, Tooltip, UnstyledButton } from "@mantine/core";
import { IconPin } from "@tabler/icons-react";
import { Link } from "react-router-dom";
import { useItems, useTestHistory } from "@/api/hooks";
import type { ItemDetail, PlannedRef, RunResult, TestHistoryRow } from "@/api/types";
import { RUN_RESULTS } from "@/api/types";
import { ItemLink, RedactedItem } from "@/components/badges";
import { RESULT_COLORS, RESULT_LABELS } from "@/components/RunParts";
import { fmtDateTime } from "@/lib/format";
import { tx } from "@/lib/i18n";
import { useProjectCtx } from "../ProjectLayout";

const PAGE = 25;

/** Every recorded result of a test case across the test runs of the project, newest first: the regression question
 *  "when did this last pass, when did it fail, in which build and for which release". */
export function TestHistoryTab({ item }: { item: ItemDetail }) {
  const { key, model } = useProjectCtx();
  const [results, setResults] = useState<RunResult[]>([]);
  const [release, setRelease] = useState<string | null>(null);
  const [subreleases, setSubreleases] = useState(true);
  const [page, setPage] = useState(1);
  const releases = useItems(key, { type: model.releaseType ? [model.releaseType.key] : [], limit: 200 }, !!model.releaseType).data?.items ?? [];
  const { data, isError } = useTestHistory(key, item.key, { result: results, release, subreleases, limit: PAGE, offset: (page - 1) * PAGE });
  if (isError) return <Text c="red">{tx("The history could not be loaded.")}</Text>;
  if (!data) return null;
  const s = data.summary;
  const toggle = (r: RunResult) => { setResults(results.includes(r) ? results.filter((x) => x !== r) : [...results, r]); setPage(1); };
  return (
    <Stack gap="sm" data-testid="test-history">
      <Group justify="space-between" align="flex-end" wrap="wrap">
        <Group gap="xs" data-testid="history-summary">
          <Text size="sm" fw={600} data-testid="history-records">{tx("{n} record(s)", { n: s.records })}</Text>
          {RUN_RESULTS.filter((r) => s[r] > 0 || results.includes(r)).map((r) => (
            <UnstyledButton key={r} onClick={() => toggle(r)} data-testid={`history-chip-${r}`} aria-pressed={results.includes(r)}>
              <Badge color={RESULT_COLORS[r]} variant={results.includes(r) ? "filled" : "light"} style={{ cursor: "pointer" }}>{RESULT_LABELS[r]}: {s[r]}</Badge>
            </UnstyledButton>
          ))}
        </Group>
        {model.releaseType && (
          <Group gap="sm" align="flex-end">
            <Select size="xs" w={260} clearable searchable placeholder={tx("All releases")} aria-label={tx("Release")} value={release}
              onChange={(v) => { setRelease(v); setPage(1); }} data-testid="history-release"
              data={releases.map((r) => ({ value: r.key, label: `${r.key} — ${r.title}` }))} />
            {release && <Checkbox size="xs" mb={6} label={tx("Include sub-releases")} checked={subreleases}
              onChange={(e) => { setSubreleases(e.currentTarget.checked); setPage(1); }} data-testid="history-subreleases" />}
          </Group>
        )}
      </Group>
      <Text size="xs" c="dimmed" data-testid="history-last">
        {tx("Last passed: {at}", { at: s.last_passed_at ? fmtDateTime(s.last_passed_at) : "–" })}
        {" · "}
        {tx("Last failed: {at}", { at: s.last_failed_at ? fmtDateTime(s.last_failed_at) : "–" })}
      </Text>
      <Card withBorder padding={0}>
        <Table.ScrollContainer minWidth={900}>
          <Table data-testid="history-table" verticalSpacing={6}>
            <Table.Thead>
              <Table.Tr>
                <Table.Th>{tx("Run")}</Table.Th><Table.Th>{tx("Release")}</Table.Th><Table.Th>{tx("Result")}</Table.Th>
                <Table.Th>{tx("Tested version")}</Table.Th><Table.Th>{tx("Tester")}</Table.Th><Table.Th>{tx("Executed")}</Table.Th><Table.Th>{tx("Defect")}</Table.Th>
              </Table.Tr>
            </Table.Thead>
            <Table.Tbody>
              {data.items.map((row) => <HistoryRow key={row.record_id} row={row} current={item.version} />)}
              {data.items.length === 0 && (
                <Table.Tr><Table.Td colSpan={7}><Text c="dimmed" ta="center" py="md" data-testid="history-empty">
                  {s.records === 0 ? tx("This test case has not been recorded in any test run yet.") : tx("No record matches the filter.")}
                </Text></Table.Td></Table.Tr>
              )}
            </Table.Tbody>
          </Table>
        </Table.ScrollContainer>
      </Card>
      {data.total > PAGE && <Pagination size="sm" total={Math.ceil(data.total / PAGE)} value={page} onChange={setPage} />}
    </Stack>
  );
}

function PlannedIn({ refs }: { refs: PlannedRef[] }) {
  if (!refs.length) return <Text size="xs" c="dimmed">–</Text>;
  return (
    <Stack gap={2}>
      {refs.map((r, i) => r.redacted ? <RedactedItem key={`redacted-${i}`} project={r.project} /> : (
        <Group key={`${r.project ?? ""}:${r.key}`} gap={6} wrap="nowrap" data-testid={`history-release-${r.key}`}>
          <ItemLink item={{ key: r.key, project_key: r.project }} />
          <Text size="xs" c="dimmed" lineClamp={1}>{r.title}</Text>
        </Group>
      ))}
    </Stack>
  );
}

function HistoryRow({ row, current }: { row: TestHistoryRow; current: string }) {
  const { key } = useProjectCtx();
  const run = row.run;
  const detail = [run.build && `${tx("Build")}: ${run.build}`, run.environment && `${tx("Environment")}: ${run.environment}`,
    run.variant && `${tx("Variant")}: ${run.variant}`].filter(Boolean).join(" · ");
  return (
    <Table.Tr data-testid={`history-row-${run.key}`}>
      <Table.Td>
        <Group gap={6} wrap="nowrap">
          <ItemLink item={{ key: run.key }} />
          {run.run_kind && <Badge size="xs" variant="light" color="indigo" style={{ textTransform: "none" }}>{run.run_kind}</Badge>}
        </Group>
        <Text size="xs" lineClamp={1}>{run.title}</Text>
        {detail && <Text size="xs" c="dimmed">{detail}</Text>}
      </Table.Td>
      <Table.Td><PlannedIn refs={row.planned_in} /></Table.Td>
      <Table.Td>
        <Tooltip label={row.comment ?? ""} disabled={!row.comment} multiline maw={320}>
          <Badge color={RESULT_COLORS[row.result]} variant="light" data-testid={`history-result-${run.key}`}>{RESULT_LABELS[row.result]}</Badge>
        </Tooltip>
      </Table.Td>
      <Table.Td>
        <Group gap={4} wrap="nowrap">
          <Text size="xs" className="mono">{tx("rev {tested_version}", { tested_version: row.tested_version_label ?? row.tested_version_no })}</Text>
          {row.pinned && <IconPin size={13} color="var(--mantine-color-violet-6)" />}
          {row.outdated && (
            <Tooltip label={tx("Test case is now {current_version}", { current_version: current })}>
              <Badge size="xs" color="orange" data-testid={`history-outdated-${run.key}`}>{tx("outdated")}</Badge>
            </Tooltip>
          )}
        </Group>
      </Table.Td>
      <Table.Td><Text size="xs">{row.executed_by?.display_name ?? "–"}</Text></Table.Td>
      <Table.Td><Text size="xs">{row.executed_at ? fmtDateTime(row.executed_at) : "–"}</Text></Table.Td>
      <Table.Td>
        {row.defect
          ? <Badge size="xs" color="red" variant="outline" component={Link} to={`/p/${key}/items/${row.defect.key}`} className="clickable" data-testid={`history-defect-${run.key}`}>{row.defect.key}</Badge>
          : <Text size="xs" c="dimmed">–</Text>}
      </Table.Td>
    </Table.Tr>
  );
}
