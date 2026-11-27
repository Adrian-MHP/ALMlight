import { DonutChart } from "@mantine/charts";
import { Alert, Badge, Button, Card, Group, SimpleGrid, Stack, Table, Text, Tooltip } from "@mantine/core";
import { IconInfoCircle, IconLock, IconPin } from "@tabler/icons-react";
import { Link, useSearchParams } from "react-router-dom";
import { useRunSummary } from "@/api/hooks";
import type { ItemDetail, KeyValue, RunResult, RunSummary, VerificationStatus } from "@/api/types";
import { asPairs } from "@/components/FieldsForm";
import { ItemLink, VerificationBadge } from "@/components/badges";
import { RESULT_LABELS, RunExportMenu, RunProgressBar, fmtDuration } from "@/components/RunParts";
import { fmtDateTime, fmtKeyValue } from "@/lib/format";
import { tx } from "@/lib/i18n";
import { useProjectCtx } from "../ProjectLayout";

const DONUT_COLORS: Record<RunResult, string> = { passed: "green.6", failed: "red.6", blocked: "orange.6", skipped: "gray.6", not_run: "gray.3" };

function Tile({ label, value, sub, testId, color }: { label: string; value: React.ReactNode; sub?: React.ReactNode; testId: string; color?: string }) {
  return (
    <Card withBorder padding="sm" data-testid={testId}>
      <Text size="xs" c="dimmed" tt="uppercase">{label}</Text>
      <Text fw={700} size="lg" c={color}>{value}</Text>
      {sub && <Text size="xs" c="dimmed">{sub}</Text>}
    </Card>
  );
}

const testerName = (t: RunSummary["testers"][number]) => t.user?.display_name ?? t.executed_by?.display_name ?? t.display_name ?? "–";

/** The metrics block on top of a test run: progress, result distribution, defects, time, testers and requirements covered. */
export function RunOverview({ item }: { item: ItemDetail }) {
  const { key, model, can } = useProjectCtx();
  const [params, setParams] = useSearchParams();
  const { data: s, isLoading, isError } = useRunSummary(key, item.key);
  const sem = model.config.semantics;
  const fields = item.fields;
  const kindDef = model.type(item.type_key)?.fields.find((f) => f.key === "run_kind");
  const kind = kindDef?.options.find((o) => o.key === fields.run_kind)?.label ?? (fields.run_kind as string | undefined);
  const parameters: KeyValue[] = asPairs(fields[sem.test_run_parameters_field ?? "parameters"]);
  const goRecords = () => { const p = new URLSearchParams(params); p.set("tab", "records"); setParams(p, { replace: true }); };
  if (isLoading) return null;
  if (isError || !s) return null;
  const total = s.progress.total;
  const donut = (Object.keys(DONUT_COLORS) as RunResult[]).map((r) => ({ name: RESULT_LABELS[r], value: s.results[r] ?? 0, color: DONUT_COLORS[r] }));
  const attention = (s.results.failed ?? 0) + (s.results.blocked ?? 0);
  return (
    <Stack gap="md" mb="md" data-testid="run-overview">
      <Group gap="xs" justify="space-between" align="flex-start">
        <Group gap="xs">
          {kind && <Badge variant="light" color="indigo" data-testid="run-kind">{kind}</Badge>}
          {item.fields.build ? <Badge variant="outline" color="gray" style={{ textTransform: "none" }}>{tx("Build")}: {String(item.fields.build)}</Badge> : null}
          {item.fields.environment ? <Badge variant="outline" color="gray" style={{ textTransform: "none" }}>{tx("Environment")}: {String(item.fields.environment)}</Badge> : null}
          {item.fields.variant ? <Badge variant="outline" color="gray" style={{ textTransform: "none" }}>{tx("Variant")}: {String(item.fields.variant)}</Badge> : null}
          {s.run.template && <Badge variant="light" color="grape" component={Link} to={`/p/${key}/items/${s.run.template.key}`} className="clickable"
            style={{ textTransform: "none" }} data-testid="run-template">{tx("Template")}: {s.run.template.key}</Badge>}
          {parameters.length > 0 && (
            <Group gap={4} data-testid="run-parameters">
              <Text size="xs" c="dimmed">{tx("Parameters")}:</Text>
              {parameters.map((p) => <Badge key={p.key} variant="outline" color="gray" style={{ textTransform: "none" }}>{fmtKeyValue(p)}</Badge>)}
            </Group>
          )}
        </Group>
        <RunExportMenu projectKey={key} runKey={item.key} />
      </Group>
      {s.sources.length > 0 && (
        <Group gap="xs" data-testid="run-sources">
          <Text size="xs" c="dimmed">{tx("Sources")}:</Text>
          {s.sources.map((src, i) => (
            <Badge key={i} variant="light" color={src.pinned ? "violet" : "gray"} leftSection={src.pinned ? <IconPin size={10} /> : undefined} style={{ textTransform: "none" }}>
              {src.origin ? tx("From run {key}", { key: src.origin.key }) : src.document ? src.document.key : sourceLabel(src.source)}
              {src.baseline ? ` @ ${src.baseline.name}` : ""} ({src.count})
            </Badge>
          ))}
        </Group>
      )}
      {item.lifecycle.frozen && <Alert color="gray" icon={<IconLock size={16} />} py={6} data-testid="run-frozen-banner">{tx("The run is {v} — its results are locked.", { v: (item.lifecycle.label ?? "frozen").toLowerCase() })}</Alert>}
      {s.outdated_pinned > 0 && <Alert color="violet" icon={<IconInfoCircle size={16} />} py={6} data-testid="run-pinned-banner">{tx("{n} record(s) execute older versions on purpose — pinned by baseline", { n: s.outdated_pinned })}</Alert>}
      {s.deleted_cases > 0 && <Alert color="orange" icon={<IconInfoCircle size={16} />} py={6}>{tx("{n} test case(s) of this run have been deleted since.", { n: s.deleted_cases })}</Alert>}
      {total === 0 ? (
        <Card withBorder data-testid="run-empty">
          <Group justify="space-between">
            <Text c="dimmed">{tx("No test cases in this run.")}</Text>
            {can("contributor") && !item.lifecycle.frozen && <Button size="xs" onClick={goRecords} data-testid="run-add-cases">{tx("Add test cases")}</Button>}
          </Group>
        </Card>
      ) : (
        <>
          <SimpleGrid cols={{ base: 1, md: 2 }}>
            <Card withBorder data-testid="run-progress">
              <Text size="xs" c="dimmed" tt="uppercase" mb={6}>{tx("Progress")}</Text>
              <Group justify="space-between" mb={6}>
                <Text fw={700} size="lg" data-testid="run-progress-text">{s.progress.executed}/{total}</Text>
                <Text fw={700} size="lg">{s.progress.pct} %</Text>
              </Group>
              <RunProgressBar total={total} passed={s.results.passed ?? 0} failed={s.results.failed ?? 0} blocked={s.results.blocked ?? 0} skipped={s.results.skipped ?? 0} size="xl" />
            </Card>
            <Card withBorder data-testid="run-results-chart">
              <Text size="xs" c="dimmed" tt="uppercase" mb={6}>{tx("Results")}</Text>
              <Group align="center" wrap="nowrap" gap="lg">
                <DonutChart data={donut} thickness={22} size={130} withTooltip />
                <Stack gap={4}>
                  {(Object.keys(DONUT_COLORS) as RunResult[]).map((r) => (
                    <Group key={r} gap={6} wrap="nowrap" data-testid={`run-count-${r}`}>
                      <span style={{ width: 10, height: 10, borderRadius: 2, background: `var(--mantine-color-${DONUT_COLORS[r].replace(".", "-")})` }} />
                      <Text size="sm">{RESULT_LABELS[r]}</Text>
                      <Text size="sm" c="dimmed">{s.results[r] ?? 0}</Text>
                    </Group>
                  ))}
                </Stack>
              </Group>
            </Card>
          </SimpleGrid>
          <SimpleGrid cols={{ base: 2, sm: 4, lg: 6 }}>
            <Tile testId="run-pass-rate" label={tx("Pass rate")} value={s.pass_rate_pct === null ? "–" : `${s.pass_rate_pct} %`}
              sub={tx("{n} % of all records passed", { n: s.passed_of_total_pct })} />
            <Tile testId="run-attention" label={tx("Needs attention")} value={attention} color={attention ? "red" : undefined}
              sub={tx("{failed} failed, {blocked} blocked", { failed: s.results.failed ?? 0, blocked: s.results.blocked ?? 0 })} />
            <Tile testId="run-defects" label={tx("Defects")} value={s.defects.count} sub={tx("{n} open", { n: s.defects.open_count })} />
            <Tile testId="run-outdated" label={tx("Outdated")} value={s.outdated}
              sub={s.outdated_pinned ? tx("{n} pinned", { n: s.outdated_pinned }) : undefined} color={s.outdated > s.outdated_pinned ? "orange" : undefined} />
            <Tile testId="run-time" label={tx("Execution time")} value={fmtDuration(s.time.total_ms)}
              sub={[s.time.avg_ms ? tx("avg. {t}", { t: fmtDuration(s.time.avg_ms) }) : null,
                s.time.unknown ? tx("{n} without duration", { n: s.time.unknown }) : null].filter(Boolean).join(" · ") || undefined} />
            <Tile testId="run-dates" label={tx("Started")} value={<Text size="sm" fw={600}>{fmtDateTime(s.time.started_at)}</Text>}
              sub={s.time.finished_at ? `${tx("Finished")}: ${fmtDateTime(s.time.finished_at)}` : undefined} />
          </SimpleGrid>
          <SimpleGrid cols={{ base: 1, lg: 3 }}>
            <Card withBorder padding={0} data-testid="run-testers">
              <Text size="xs" c="dimmed" tt="uppercase" p="sm" pb={4}>{tx("Per tester")}</Text>
              <Table fz="xs" verticalSpacing={4}>
                <Table.Thead><Table.Tr><Table.Th>{tx("Tester")}</Table.Th><Table.Th ta="right">{tx("Executed")}</Table.Th><Table.Th ta="right">{tx("Passed")}</Table.Th><Table.Th ta="right">{tx("Failed")}</Table.Th><Table.Th ta="right">{tx("Time")}</Table.Th></Table.Tr></Table.Thead>
                <Table.Tbody>
                  {s.testers.map((t, i) => (
                    <Table.Tr key={i}><Table.Td>{testerName(t)}</Table.Td><Table.Td ta="right">{t.executed}</Table.Td><Table.Td ta="right">{t.passed}</Table.Td><Table.Td ta="right">{t.failed}</Table.Td><Table.Td ta="right">{fmtDuration(t.duration_ms)}</Table.Td></Table.Tr>
                  ))}
                  {s.testers.length === 0 && <Table.Tr><Table.Td colSpan={5}><Text size="xs" c="dimmed" ta="center">{tx("Nothing executed yet.")}</Text></Table.Td></Table.Tr>}
                </Table.Tbody>
              </Table>
            </Card>
            <Card withBorder padding={0} data-testid="run-defect-list">
              <Text size="xs" c="dimmed" tt="uppercase" p="sm" pb={4}>{tx("Defects")}</Text>
              <Table fz="xs" verticalSpacing={4}>
                <Table.Tbody>
                  {s.defects.items.map((d) => (
                    <Table.Tr key={d.key}>
                      <Table.Td><ItemLink item={d} withTitle /></Table.Td>
                      <Table.Td ta="right"><Badge size="xs" variant="light" color={d.open ? "red" : "gray"}>{d.state_label ?? d.state ?? (d.open ? tx("open") : tx("closed"))}</Badge></Table.Td>
                    </Table.Tr>
                  ))}
                  {s.defects.items.length === 0 && <Table.Tr><Table.Td><Text size="xs" c="dimmed" ta="center">{tx("No defects raised.")}</Text></Table.Td></Table.Tr>}
                </Table.Tbody>
              </Table>
            </Card>
            <Card withBorder padding={0} data-testid="run-requirements">
              <Group justify="space-between" p="sm" pb={4}>
                <Text size="xs" c="dimmed" tt="uppercase">{tx("Requirements covered")}</Text>
                <Text size="xs" c="dimmed">{s.coverage.targets}</Text>
              </Group>
              <Table fz="xs" verticalSpacing={4}>
                <Table.Thead><Table.Tr><Table.Th>{tx("Requirement")}</Table.Th><Table.Th>{tx("In this run")}</Table.Th><Table.Th>{tx("Overall now")}</Table.Th></Table.Tr></Table.Thead>
                <Table.Tbody>
                  {s.coverage.rows.map((r) => (
                    <Table.Tr key={r.key}>
                      <Table.Td><Tooltip label={r.cases.join(", ")}><span><ItemLink item={r} withTitle /></span></Tooltip></Table.Td>
                      <Table.Td><VerificationBadge status={r.run_status as VerificationStatus} /></Table.Td>
                      <Table.Td><VerificationBadge status={r.overall as VerificationStatus} /></Table.Td>
                    </Table.Tr>
                  ))}
                  {s.coverage.rows.length === 0 && <Table.Tr><Table.Td colSpan={3}><Text size="xs" c="dimmed" ta="center">{tx("The test cases of this run verify no requirement.")}</Text></Table.Td></Table.Tr>}
                </Table.Tbody>
              </Table>
            </Card>
          </SimpleGrid>
        </>
      )}
    </Stack>
  );
}

function sourceLabel(source: string): string {
  switch (source) {
    case "import": return tx("CI import");
    case "query": return tx("By query");
    case "document": return tx("From specification");
    case "baseline": return tx("Baseline");
    case "run": return tx("From earlier runs");
    default: return tx("Picked by hand");
  }
}
