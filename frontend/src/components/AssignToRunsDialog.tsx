import { useEffect, useState } from "react";
import { Alert, Badge, Button, Card, Group, Modal, MultiSelect, Stack, Table, Text } from "@mantine/core";
import { IconInfoCircle } from "@tabler/icons-react";
import { useMutation } from "@tanstack/react-query";
import { notifications } from "@mantine/notifications";
import { api, ApiError } from "@/api/client";
import { useProjectMutation, useTestRuns } from "@/api/hooks";
import type { AssignResult, AssignRunRow, SelectionBody } from "@/api/types";
import type { BulkSelection } from "@/components/BulkEdit";
import { ItemLink } from "@/components/badges";
import { tm, tx } from "@/lib/i18n";
import { useProjectCtx } from "@/pages/project/ProjectLayout";

const MAX_RUNS = 20;
const STATUS: Record<AssignRunRow["status"], { label: string; color: string }> = {
  added: { label: tx("will be added"), color: "green" },
  nothing_to_add: { label: tx("nothing to add"), color: "gray" },
  refused: { label: tx("refused"), color: "red" },
};

/** Adds the selected test cases (chosen by hand or by the current query) to several test runs at once. Every run is
 *  previewed first; a run that cannot take the cases (completed, full, changed meanwhile) is reported and does not stop
 *  the others. */
export function AssignToRunsDialog({ selection, opened, onClose, onDone }: {
  selection: BulkSelection; opened: boolean; onClose: () => void; onDone?: () => void;
}) {
  const { key, model } = useProjectCtx();
  const sem = model.config.semantics;
  const [runs, setRuns] = useState<string[]>([]);
  const [preview, setPreview] = useState<AssignResult | null>(null);
  // only runs that can still take test cases are offered; the preview still guards against a run that closed meanwhile
  const open = (useTestRuns(key, { limit: 200 }, opened).data ?? []).filter((r) => !model.state(sem.test_run_type ?? "", r.state)?.frozen);
  const signature = JSON.stringify([selection.keys, selection.query]);  // the parent builds a new object on every render
  useEffect(() => { setPreview(null); }, [runs, signature]);
  useEffect(() => { if (opened) { setRuns([]); setPreview(null); } }, [opened]);

  const source = (): SelectionBody => selection.keys
    ? { source: "keys", keys: selection.keys }
    : { source: "query", query: { q: selection.query?.q || undefined, cond: selection.query?.conditions, type: selection.types.length ? selection.types : sem.test_case_types } };
  const body = () => ({ runs, selection: source() });
  const dry = useMutation<AssignResult, ApiError, void>({
    mutationFn: () => api.post<AssignResult>(`/projects/${key}/test-runs/assign?dry_run=true`, body()),
    onSuccess: setPreview,
    onError: (err) => notifications.show({ color: "red", title: tx("Action failed"), message: err.full }),
  });
  const apply = useProjectMutation(key, () => api.post<AssignResult>(`/projects/${key}/test-runs/assign?dry_run=false`, body()), {
    success: (r) => tx("Added {n} test case(s) to {runs} run(s)", { n: r.summary.added, runs: r.summary.changed })
      + (r.summary.refused ? ` · ${tx("{n} run(s) refused", { n: r.summary.refused })}` : ""),
    onSuccess: () => { onDone?.(); onClose(); },
  });
  const changes = preview?.summary.changed ?? 0;
  return (
    <Modal opened={opened} onClose={onClose} size="lg" title={tx("Add to test runs — {count} test case(s)", { count: selection.count })}>
      <Stack gap="sm" data-testid="assign-dialog">
        <MultiSelect label={tx("Test runs")} placeholder={runs.length ? undefined : tx("Choose runs")} searchable clearable maxValues={MAX_RUNS}
          value={runs} onChange={setRuns} data-testid="assign-runs" nothingFoundMessage={tx("No open test run found.")}
          data={open.map((r) => ({ value: r.key, label: `${r.key} — ${r.title}` }))}
          description={tx("Open runs only, at most {n}. Test cases that are already in a run are left as they are.", { n: MAX_RUNS })} />
        {preview && (
          <Card withBorder padding={0} data-testid="assign-preview">
            <Group gap={6} p="xs" pb={4}>
              <Text size="sm" fw={600}>{tx("Preview")}</Text>
              <Badge size="sm" variant="light" color="green" data-testid="assign-count-added">{tx("{n} test case(s) to add", { n: preview.summary.added })}</Badge>
              {preview.summary.nothing_to_add > 0 && <Badge size="sm" variant="light" color="gray">{preview.summary.nothing_to_add} {STATUS.nothing_to_add.label}</Badge>}
              {preview.summary.refused > 0 && <Badge size="sm" variant="light" color="red" data-testid="assign-count-refused">{preview.summary.refused} {STATUS.refused.label}</Badge>}
            </Group>
            {preview.summary.refused > 0 && (
              <Alert color="orange" py={4} icon={<IconInfoCircle size={14} />}>{tx("Refused runs are skipped; the other runs are filled.")}</Alert>
            )}
            <Table verticalSpacing={4} fz="sm">
              <Table.Thead><Table.Tr>
                <Table.Th w={90}>{tx("Run")}</Table.Th><Table.Th>{tx("Title")}</Table.Th><Table.Th w={110}>{tx("State")}</Table.Th>
                <Table.Th w={140}>{tx("Status")}</Table.Th><Table.Th w={70} ta="right">{tx("Added")}</Table.Th>
              </Table.Tr></Table.Thead>
              <Table.Tbody>
                {preview.runs.map((r) => (
                  <Table.Tr key={r.key} data-testid={`assign-row-${r.key}`} data-status={r.status}>
                    <Table.Td><ItemLink item={{ key: r.key }} /></Table.Td>
                    <Table.Td>
                      <Text size="sm" lineClamp={1}>{r.title}</Text>
                      {r.error && <Text size="xs" c="red" data-testid={`assign-error-${r.key}`}>{r.error.message}</Text>}
                    </Table.Td>
                    <Table.Td><Text size="xs">{tm(r.state_label) ?? r.state}</Text></Table.Td>
                    <Table.Td><Badge size="xs" variant="light" color={STATUS[r.status].color}>{STATUS[r.status].label}</Badge></Table.Td>
                    <Table.Td ta="right"><Text size="sm">{r.added}</Text></Table.Td>
                  </Table.Tr>
                ))}
              </Table.Tbody>
            </Table>
          </Card>
        )}
        <Group justify="flex-end">
          <Button variant="default" onClick={onClose}>{tx("Cancel")}</Button>
          <Button variant="light" disabled={!runs.length} loading={dry.isPending} onClick={() => dry.mutate()} data-testid="assign-preview-run">{tx("Preview")}</Button>
          <Button disabled={!preview || changes === 0} loading={apply.isPending} onClick={() => apply.mutate()} data-testid="assign-apply">
            {tx("Add to {n} run(s)", { n: changes })}</Button>
        </Group>
      </Stack>
    </Modal>
  );
}
