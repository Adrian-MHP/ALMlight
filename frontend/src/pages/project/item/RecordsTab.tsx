import { useEffect, useMemo, useState } from "react";
import { Alert, Badge, Button, Card, Checkbox, Group, Select, Table, Text, TextInput, Tooltip, UnstyledButton } from "@mantine/core";
import { notifications } from "@mantine/notifications";
import {
  IconBookmark, IconFileText, IconFilter, IconHandClick, IconHistory, IconLock, IconPin, IconPlus, IconTrash, IconUpload,
} from "@tabler/icons-react";
import { Link } from "react-router-dom";
import { api } from "@/api/client";
import { useProjectMutation, useRecords } from "@/api/hooks";
import type { ItemDetail, RemoveRecordsResult, TestRecord } from "@/api/types";
import { ItemLink } from "@/components/badges";
import { RESULT_COLORS, RESULT_LABELS, RunExportMenu } from "@/components/RunParts";
import { fmtDateTime } from "@/lib/format";
import { tx } from "@/lib/i18n";
import { useProjectCtx } from "../ProjectLayout";
import { AddTestCasesDialog } from "./AddTestCasesDialog";
import { ExecuteRecord } from "./ExecuteRecord";
import { ImportResultsDialog } from "./ImportResultsDialog";

const RESULT_ORDER = ["passed", "failed", "blocked", "skipped", "not_run"] as const;

export function RecordsTab({ item }: { item: ItemDetail }) {
  const { key, can } = useProjectCtx();
  const records = useRecords(key, item.key).data ?? [];
  const editable = can("contributor") && !item.lifecycle.frozen;
  const locked = editable ? null : item.lifecycle.frozen
    ? tx("The run is {v} — its results are locked.", { v: (item.lifecycle.label ?? "frozen").toLowerCase() })
    : tx("Recording results needs the contributor role in this project.");
  const [adding, setAdding] = useState(false);
  const [importing, setImporting] = useState(false);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [filter, setFilter] = useState<string | null>(null);
  const [search, setSearch] = useState("");
  const remove = useProjectMutation(key, (ids: string[]) => api.post<RemoveRecordsResult>(`/projects/${key}/test-runs/${item.key}/records/remove`, { record_ids: ids }), {
    success: (r) => tx("Removed {n} test case(s)", { n: r.removed }),
    onSuccess: (r) => {
      setSelected(new Set());
      const kept = r.refused?.filter((x) => x.reason === "has_result").length ?? 0;
      const gone = (r.refused?.length ?? 0) - kept;
      if (kept) notifications.show({ color: "orange", message: tx("{n} record(s) could not be removed: results are kept as evidence", { n: kept }) });
      if (gone) notifications.show({ color: "orange", message: tx("{n} record(s) were not found (already removed?)", { n: gone }) });
    },
  });
  const counts = records.reduce<Record<string, number>>((acc, r) => ({ ...acc, [r.result]: (acc[r.result] ?? 0) + 1 }), {});
  const shown = useMemo(() => {
    const q = search.trim().toLowerCase();
    return records.filter((r) => (!filter || r.result === filter) && (!q || r.test_case.toLowerCase().includes(q) || r.title.toLowerCase().includes(q)));
  }, [records, filter, search]);
  const selectedShown = shown.filter((r) => selected.has(r.id));  // only what is visible is acted on
  const allShown = shown.length > 0 && selectedShown.length === shown.length;
  const changeFilter = (f: string | null) => { setFilter(f); setSelected(new Set()); };
  const changeSearch = (v: string) => { setSearch(v); setSelected(new Set()); };
  const toggle = (id: string) => { const s = new Set(selected); if (s.has(id)) s.delete(id); else s.add(id); setSelected(s); };
  return (
    <>
      {locked && item.lifecycle.frozen && (
        <Alert color="gray" icon={<IconLock size={16} />} py={6} mb="sm" data-testid="records-locked">
          {locked} {tx("Test cases cannot be added or removed.")}
        </Alert>
      )}
      <Group mb="md" gap="xs" justify="space-between">
        <Group gap="xs">
          {editable && <Button size="xs" leftSection={<IconPlus size={14} />} onClick={() => setAdding(true)} data-testid="add-cases">{tx("Add test cases")}</Button>}
          {editable && (
            <Button size="xs" variant="light" color="red" leftSection={<IconTrash size={14} />} disabled={!selectedShown.length} loading={remove.isPending}
              onClick={() => remove.mutate(selectedShown.map((r) => r.id))} data-testid="remove-selected">{tx("Remove selected")}</Button>
          )}
          {editable && <Button size="xs" variant="default" leftSection={<IconUpload size={14} />} onClick={() => setImporting(true)} data-testid="import-results">{tx("Import results")}</Button>}
          <TextInput size="xs" placeholder={tx("Search key, title, text…")} value={search} onChange={(e) => changeSearch(e.currentTarget.value)} data-testid="records-search" w={200} />
        </Group>
        <Group gap="xs">
          {RESULT_ORDER.filter((r) => counts[r]).map((r) => (
            <UnstyledButton key={r} onClick={() => changeFilter(filter === r ? null : r)} data-testid={`filter-${r}`} aria-pressed={filter === r}>
              <Badge color={RESULT_COLORS[r]} variant={filter === r ? "filled" : "light"} style={{ cursor: "pointer" }}>{RESULT_LABELS[r]}: {counts[r]}</Badge>
            </UnstyledButton>
          ))}
          <RunExportMenu projectKey={key} runKey={item.key} />
        </Group>
      </Group>
      <Card withBorder padding={0}>
        <Table.ScrollContainer minWidth={900}>
          <Table data-testid="records-table">
            <Table.Thead>
              <Table.Tr>
                <Table.Th w={34}>{editable && <Checkbox size="xs" aria-label={tx("Select all")} checked={allShown} indeterminate={!allShown && selectedShown.length > 0}
                  onChange={() => setSelected(allShown ? new Set() : new Set(shown.map((r) => r.id)))} data-testid="records-select-all" />}</Table.Th>
                <Table.Th>{tx("Test case")}</Table.Th><Table.Th w={60}>{tx("Source")}</Table.Th><Table.Th>{tx("Result")}</Table.Th><Table.Th>{tx("Comment")}</Table.Th>
                <Table.Th>{tx("Tested version")}</Table.Th><Table.Th>{tx("Executed")}</Table.Th><Table.Th />
              </Table.Tr>
            </Table.Thead>
            <Table.Tbody>
              {shown.map((r) => <RecordRow key={r.id} rec={r} runKey={item.key} editable={editable} locked={locked}
                checked={selected.has(r.id)} onCheck={() => toggle(r.id)} />)}
              {records.length === 0 && <Table.Tr><Table.Td colSpan={8}><Text c="dimmed" ta="center" py="md">{tx("No test cases in this run.")}</Text></Table.Td></Table.Tr>}
            </Table.Tbody>
          </Table>
        </Table.ScrollContainer>
      </Card>
      {editable && <AddTestCasesDialog run={item} records={records} opened={adding} onClose={() => setAdding(false)} />}
      {editable && <ImportResultsDialog runKey={item.key} opened={importing} onClose={() => setImporting(false)} />}
    </>
  );
}

function SourceIcon({ rec }: { rec: TestRecord }) {
  const source = rec.source ?? "manual";
  const Icon = source === "baseline" ? IconBookmark : source === "document" ? IconFileText : source === "query" ? IconFilter : source === "import" ? IconUpload : source === "run" ? IconHistory : IconHandClick;
  const label = source === "baseline" ? tx("From baseline {name}", { name: rec.baseline?.name ?? "" })
    : source === "document" ? tx("From specification {key}", { key: rec.document?.key ?? "" })
    : source === "run" ? tx("From run {key}", { key: rec.origin?.key ?? "" })
    : source === "query" ? tx("By query") : source === "import" ? tx("CI import") : tx("Picked by hand");
  const detail = source === "baseline" && rec.document ? `${label} (${rec.document.key})` : label;
  return <Tooltip label={detail}><span data-testid={`source-${rec.test_case}`} data-source={source} style={{ display: "inline-flex" }}><Icon size={16} /></span></Tooltip>;
}

function RecordRow({ rec, runKey, editable, locked, checked, onCheck }: {
  rec: TestRecord; runKey: string; editable: boolean; locked: string | null; checked: boolean; onCheck: () => void;
}) {
  const { key } = useProjectCtx();
  const [comment, setComment] = useState(rec.comment ?? "");
  useEffect(() => { setComment(rec.comment ?? ""); }, [rec.comment]);  // the drawer or another session may have saved it
  // only what was edited is sent: a comment alone must not touch the result, the executor or the time
  const save = useProjectMutation(key, (patch: { result?: string; comment?: string | null }) =>
    api.patch(`/projects/${key}/test-runs/${runKey}/records/${rec.id}`, patch));
  const [executing, setExecuting] = useState(false);
  const failedSteps = rec.step_results.filter((s) => s.result === "failed").length;
  const version = rec.tested_version_label ?? rec.tested_version;
  return (
    <Table.Tr data-testid={`record-${rec.test_case}`}>
      <Table.Td>{editable && <Checkbox size="xs" aria-label={tx("Select {key}", { key: rec.test_case })} checked={checked} onChange={onCheck} data-testid={`record-select-${rec.test_case}`} />}</Table.Td>
      <Table.Td>
        <Group gap={6} wrap="nowrap" style={rec.deleted ? { textDecoration: "line-through" } : undefined}>
          <ItemLink item={{ key: rec.test_case, title: rec.title }} withTitle />
          {rec.deleted && <Badge size="xs" color="red" variant="light" style={{ textDecoration: "none" }}>{tx("deleted")}</Badge>}
        </Group>
      </Table.Td>
      <Table.Td><SourceIcon rec={rec} /></Table.Td>
      <Table.Td w={150}>
        {editable ? (
          <Select size="xs" value={rec.result} allowDeselect={false} onChange={(v) => v && save.mutate({ result: v })}
            data={["not_run", "passed", "failed", "blocked", "skipped"]} data-testid="record-result" />
        ) : <Badge color={RESULT_COLORS[rec.result]} variant="light">{rec.result}</Badge>}
      </Table.Td>
      <Table.Td>
        {editable ? <TextInput size="xs" value={comment} onChange={(e) => setComment(e.currentTarget.value)}
          onBlur={() => comment !== (rec.comment ?? "") && save.mutate({ comment: comment || null })} /> : <Text size="sm">{rec.comment}</Text>}
      </Table.Td>
      <Table.Td w={170}>
        <Group gap={4} wrap="nowrap">
          <Text size="xs" className="mono" data-testid={`version-${rec.test_case}`}>{tx("rev {tested_version}", { tested_version: version })}</Text>
          {rec.pinned && (
            <Tooltip label={rec.baseline ? tx("Pinned by baseline {name}", { name: rec.baseline.name }) : tx("Frozen version")}>
              <span data-testid={`pinned-${rec.test_case}`} style={{ display: "inline-flex", color: "var(--mantine-color-violet-6)" }}><IconPin size={14} /></span>
            </Tooltip>
          )}
          {rec.outdated && <Tooltip label={tx("Test case is now {current_version}", { current_version: rec.current_version })}><Badge size="xs" color="orange" data-testid={`outdated-${rec.test_case}`}>{tx("outdated")}</Badge></Tooltip>}
        </Group>
      </Table.Td>
      <Table.Td w={160}><Text size="xs">{rec.executed_by?.display_name}<br />{fmtDateTime(rec.executed_at)}</Text></Table.Td>
      <Table.Td w={150}>
        <Button size="compact-xs" variant={rec.steps.length ? "light" : "subtle"} onClick={() => setExecuting(true)}
          data-testid={`execute-${rec.test_case}`}>{editable ? tx("Execute") : tx("Steps")}{rec.steps.length ? ` (${rec.steps.length})` : ""}</Button>
        {failedSteps > 0 && <Badge size="xs" color="red" ml={4}>{tx("{failedSteps} failed", { failedSteps: failedSteps })}</Badge>}
        {rec.defect && <Badge size="xs" color="red" variant="outline" ml={4} component={Link} to={`/p/${key}/items/${rec.defect}`} className="clickable">{rec.defect}</Badge>}
        <ExecuteRecord rec={rec} runKey={runKey} opened={executing} onClose={() => setExecuting(false)} editable={editable} locked={locked} />
      </Table.Td>
    </Table.Tr>
  );
}
