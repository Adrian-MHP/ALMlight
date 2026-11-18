import { useEffect, useState } from "react";
import { Alert, Badge, Button, Drawer, Group, SegmentedControl, Stack, Table, Text, Textarea, TextInput } from "@mantine/core";
import { IconBug, IconCheck, IconInfoCircle, IconLock, IconPin } from "@tabler/icons-react";
import { Link } from "react-router-dom";
import { api } from "@/api/client";
import { useProjectMutation } from "@/api/hooks";
import type { TestRecord } from "@/api/types";
import { useProjectCtx } from "../ProjectLayout";
import { tx } from "@/lib/i18n";

const RESULTS = [
  { value: "passed", label: tx("Pass") }, { value: "failed", label: tx("Fail") }, { value: "blocked", label: tx("Blocked") },
  { value: "skipped", label: tx("Skip") }, { value: "not_run", label: "–" },
];
const COLORS: Record<string, string> = { passed: "green", failed: "red", blocked: "orange", skipped: "gray", not_run: "gray" };

/** Step-by-step execution of one test case in a run: result and actual outcome per step, defect from a failed step. */
export function ExecuteRecord({ rec, runKey, opened, onClose, editable, locked }: {
  rec: TestRecord; runKey: string; opened: boolean; onClose: () => void; editable: boolean; locked?: string | null;
}) {
  const { key } = useProjectCtx();
  const [steps, setSteps] = useState(rec.step_results.length ? rec.step_results : rec.steps.map(() => ({ result: "not_run", actual: "", comment: "" })));
  const [comment, setComment] = useState(rec.comment ?? "");
  const [touched, setTouched] = useState(false);  // did the user change a step? only then the step results are sent
  useEffect(() => {
    setSteps(rec.step_results.length ? rec.step_results : rec.steps.map(() => ({ result: "not_run", actual: "", comment: "" })));
    setComment(rec.comment ?? "");
    setTouched(false);
  }, [rec]);
  // Without a touched step only the comment is sent, so a result set in the table is never downgraded by opening the drawer;
  // with touched steps the result derived from them applies.
  const store = () => api.patch<TestRecord[]>(`/projects/${key}/test-runs/${runKey}/records/${rec.id}`,
    touched ? { step_results: steps, comment: comment || null } : { comment: comment || null });
  const save = useProjectMutation(key, store, { success: (r) => tx("Saved — {v}", { v: r.find((x) => x.id === rec.id)?.result ?? "" }) });
  // the defect quotes the step's expected and actual outcome, so the entered results are stored first
  const defect = useProjectMutation(key, async (step: number) => {
    await store();
    return api.post<{ defect: string }>(`/projects/${key}/test-runs/${runKey}/records/${rec.id}/defect`, { step });
  }, { success: (r) => tx("Defect {defect} created", { defect: r.defect }) });
  const set = (i: number, patch: Partial<(typeof steps)[number]>) => { setTouched(true); setSteps(steps.map((s, j) => (j === i ? { ...s, ...patch } : s))); };
  return (
    <Drawer opened={opened} onClose={onClose} position="right" size="xl"
      title={<Group gap="xs"><Text fw={600}>{tx("Execute {test_case}", { test_case: rec.test_case })}</Text><Text c="dimmed">{rec.title}</Text></Group>}>
      <Stack data-testid="execute-drawer">
        <Group gap="xs">
          <Badge color={COLORS[rec.result]} variant="light">{tx("Current result: {result}", { result: rec.result })}</Badge>
          {rec.defect && <Badge color="red" variant="outline" component={Link} to={`/p/${key}/items/${rec.defect}`} className="clickable">{tx("Defect {defect}", { defect: rec.defect })}</Badge>}
        </Group>
        <Group gap="xs" data-testid="execute-version">
          <Text size="sm" className="mono">{tx("Version {v}", { v: rec.tested_version_label ?? rec.tested_version })}</Text>
          {rec.pinned && (
            <Badge color="violet" variant="light" leftSection={<IconPin size={11} />} data-testid="execute-pinned">
              {rec.baseline ? tx("Pinned by baseline {name}", { name: rec.baseline.name }) + (rec.document ? ` (${rec.document.key})` : "") : tx("Frozen version")}
            </Badge>
          )}
        </Group>
        {rec.outdated && (
          <Alert color="orange" icon={<IconInfoCircle size={16} />} py={6} data-testid="execute-outdated">
            <Group gap="xs" justify="space-between" wrap="nowrap">
              <Text size="sm">{tx("Test case is now {v} — this record executes {w}", { v: rec.current_version, w: rec.tested_version_label ?? rec.tested_version })}</Text>
              <Group gap="xs" wrap="nowrap">
                <Button size="compact-xs" variant="light" component={Link} to={`/p/${key}/items/${rec.test_case}?version=${rec.tested_version_no}`}>{tx("Show this version")}</Button>
                <Button size="compact-xs" variant="subtle" component={Link} to={`/p/${key}/items/${rec.test_case}?tab=history&from=${rec.tested_version_no}`}>{tx("Compare")}</Button>
              </Group>
            </Group>
          </Alert>
        )}
        {rec.follows_current && !rec.pinned && <Text size="xs" c="dimmed">{tx("Follows the current version until the first result")}</Text>}
        {!editable && locked && <Alert color="gray" icon={<IconLock size={16} />} py={6} data-testid="execute-locked">{locked}</Alert>}
        {!rec.steps.length && <Alert color="yellow">{tx("This test case has no structured steps — set the overall result in the run table.")}</Alert>}
        {rec.steps.length > 0 && (
          <Table.ScrollContainer minWidth={620}>
            <Table withTableBorder verticalSpacing={6}>
              <Table.Thead><Table.Tr><Table.Th w={30}>#</Table.Th><Table.Th>{tx("Action / expected")}</Table.Th><Table.Th w={editable ? 250 : 110}>{tx("Result")}</Table.Th><Table.Th>{tx("Actual")}</Table.Th></Table.Tr></Table.Thead>
              <Table.Tbody>
                {rec.steps.map((st, i) => (
                  <Table.Tr key={i} data-testid={`exec-step-${i + 1}`}>
                    <Table.Td>{i + 1}</Table.Td>
                    <Table.Td>
                      <Text size="sm" style={{ whiteSpace: "pre-wrap" }}>{st.step}</Text>
                      {st.expected && <Text size="xs" c="dimmed" style={{ whiteSpace: "pre-wrap" }}>{tx("Expected: {expected}", { expected: st.expected })}</Text>}
                    </Table.Td>
                    <Table.Td>
                      {editable ? (
                        <SegmentedControl size="xs" fullWidth value={steps[i]?.result ?? "not_run"}
                          onChange={(v) => set(i, { result: v })} data={RESULTS} color={COLORS[steps[i]?.result ?? "not_run"]} />
                      ) : <Badge variant="light" color={COLORS[steps[i]?.result ?? "not_run"]}>{RESULTS.find((r) => r.value === (steps[i]?.result ?? "not_run"))?.label === "–" ? tx("not run") : steps[i]?.result}</Badge>}
                    </Table.Td>
                    <Table.Td>
                      <Group gap={4} wrap="nowrap">
                        {editable ? <TextInput size="xs" style={{ flex: 1 }} value={steps[i]?.actual ?? ""}
                          onChange={(e) => set(i, { actual: e.currentTarget.value })} placeholder={tx("Observed outcome")} />
                          : <Text size="sm" style={{ flex: 1, whiteSpace: "pre-wrap" }} c={steps[i]?.actual ? undefined : "dimmed"}>{steps[i]?.actual || "–"}</Text>}
                        {editable && steps[i]?.result === "failed" && !rec.defect && (
                          <Button size="compact-xs" color="red" variant="light" leftSection={<IconBug size={12} />}
                            loading={defect.isPending} onClick={() => defect.mutate(i + 1)} data-testid={`defect-step-${i + 1}`}>{tx("Defect")}</Button>
                        )}
                      </Group>
                    </Table.Td>
                  </Table.Tr>
                ))}
              </Table.Tbody>
            </Table>
          </Table.ScrollContainer>
        )}
        {editable ? <Textarea label={tx("Comment")} autosize minRows={2} value={comment} onChange={(e) => setComment(e.currentTarget.value)} />
          : comment && <div><Text size="sm" fw={500}>{tx("Comment")}</Text><Text size="sm" style={{ whiteSpace: "pre-wrap" }}>{comment}</Text></div>}
        {editable && (
          <Group justify="flex-end">
            <Text size="xs" c="dimmed">{tx("The overall result follows the steps: any failed → failed, all passed → passed.")}</Text>
            <Button leftSection={<IconCheck size={16} />} onClick={() => save.mutate(undefined)} loading={save.isPending} data-testid="execute-save">{tx("Save results")}</Button>
          </Group>
        )}
      </Stack>
    </Drawer>
  );
}
