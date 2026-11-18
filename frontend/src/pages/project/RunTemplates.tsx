import { useEffect, useState } from "react";
import { Alert, Badge, Button, Card, Checkbox, Group, Modal, Select, Stack, Table, Text, TextInput } from "@mantine/core";
import { IconPlayerPlay, IconPlus } from "@tabler/icons-react";
import { useNavigate } from "react-router-dom";
import { useMutation } from "@tanstack/react-query";
import { notifications } from "@mantine/notifications";
import { api, ApiError } from "@/api/client";
import { useBaselinesContaining, useItems, useProjectMutation, useTestRunPage, useTestRuns } from "@/api/hooks";
import type { FromTemplateResult, Item, ItemDetail, KeyValue, RunListRow, SelectionResult } from "@/api/types";
import { KeyValueEditor, asPairs } from "@/components/FieldsForm";
import { ItemLink, StateBadge, StateKeyBadge } from "@/components/badges";
import { RunProgressBar } from "@/components/RunParts";
import { fmtDate, fmtRelative } from "@/lib/format";
import { tx } from "@/lib/i18n";
import { ItemFormModal } from "./ItemFormModal";
import { useProjectCtx } from "./ProjectLayout";

/** Whether the project's model offers run templates: the type and the link both exist. */
export function useTemplatesEnabled(): { type: string | null; enabled: boolean } {
  const { model } = useProjectCtx();
  const sem = model.config.semantics;
  const type = sem.test_run_template_type ?? null;
  const enabled = !!type && !!model.type(type) && !!model.link(sem.test_run_template_link ?? "created_from");
  return { type: enabled ? type : null, enabled };
}

const str = (v: unknown) => (typeof v === "string" && v ? v : null);

/** Short text of what a template selects: a specification (live or frozen on a baseline), a query, or nothing (manual). */
export function ruleSummary(fields: Record<string, unknown>): { kind: "document" | "query" | "manual"; text: string; frozen: boolean } {
  const doc = str(fields.selection_document);
  if (doc) return { kind: "document", text: doc, frozen: !!str(fields.selection_baseline) };
  const q = str(fields.selection_query);
  if (q) return { kind: "query", text: q, frozen: false };
  return { kind: "manual", text: tx("manual"), frozen: false };
}

/** Create a run from a template: the template's properties and rule are applied, the baseline can be overridden. */
export function CreateRunFromTemplate({ opened, onClose, template: fixed }: { opened: boolean; onClose: () => void; template?: string | null }) {
  const { key, model } = useProjectCtx();
  const navigate = useNavigate();
  const { type } = useTemplatesEnabled();
  const sem = model.config.semantics;
  const runDefs = model.type(sem.test_run_type ?? "")?.fields ?? [];
  const has = (k: string) => runDefs.some((f) => f.key === k);
  const paramsKey = sem.test_run_parameters_field ?? "parameters";
  const templates = useItems(key, { type: type ? [type] : [], limit: 200, sort: "key" }, opened && !!type).data?.items ?? [];
  const [tpl, setTpl] = useState<string | null>(fixed ?? null);
  const [title, setTitle] = useState("");
  const [build, setBuild] = useState("");
  const [environment, setEnvironment] = useState("");
  const [variant, setVariant] = useState("");
  const [params, setParams] = useState<KeyValue[]>([]);
  const [baseline, setBaseline] = useState<string>("template");
  const [start, setStart] = useState(false);
  const [session, setSession] = useState(0);  // a fresh form every time the dialog opens
  const chosen: Item | undefined = templates.find((t) => t.key === tpl);
  const doc = str(chosen?.fields.selection_document);
  const baselines = useBaselinesContaining(key, doc).data ?? [];

  useEffect(() => {
    if (!opened) return;
    setTpl(fixed ?? null); setTitle(""); setBuild(""); setEnvironment(""); setVariant(""); setBaseline("template"); setStart(false);
    setParams([]); setSession((n) => n + 1);
  }, [opened, fixed]);
  useEffect(() => { if (opened) { setParams(asPairs(chosen?.fields[paramsKey])); setBaseline("template"); } }, [opened, session, chosen?.key]); // eslint-disable-line react-hooks/exhaustive-deps

  const create = useProjectMutation(key, () => api.post<FromTemplateResult>(`/projects/${key}/test-runs/from-template`, {
    template: tpl, title: title || undefined, build: build || undefined, environment: environment || undefined, variant: variant || undefined,
    parameters: has(paramsKey) && params.length ? params : undefined,
    baseline: baseline === "template" ? undefined : baseline, start,
  }), {
    success: (r) => tx("Created {run}", { run: typeof r.run === "string" ? r.run : r.run.key }),
    onSuccess: (r) => { onClose(); navigate(`/p/${key}/items/${typeof r.run === "string" ? r.run : r.run.key}?tab=records`); },
  });
  return (
    <Modal opened={opened} onClose={onClose} title={tx("Create run from template")} size="lg" data-testid="from-template-dialog">
      <Stack>
        <Select label={tx("Template")} data={templates.map((t) => ({ value: t.key, label: `${t.key} — ${t.title}` }))} value={tpl} onChange={setTpl} searchable
          disabled={!!fixed} data-testid="template-select" required />
        {chosen && <RuleLine fields={chosen.fields} />}
        <TextInput label={tx("Title")} placeholder={tx("Template title and date")} value={title} onChange={(e) => setTitle(e.currentTarget.value)} data-testid="template-run-title" />
        <Group grow>
          {has("build") && <TextInput label={tx("Build / sample")} value={build} onChange={(e) => setBuild(e.currentTarget.value)} data-testid="template-run-build" />}
          {has("environment") && <TextInput label={tx("Environment")} value={environment} onChange={(e) => setEnvironment(e.currentTarget.value)} />}
          {has("variant") && <TextInput label={tx("Variant key")} value={variant} onChange={(e) => setVariant(e.currentTarget.value)} placeholder={tx("VAR-1")} />}
        </Group>
        {has(paramsKey) && <KeyValueEditor key={`${session}-${chosen?.key ?? "none"}`} label={tx("Parameters")} value={asPairs(chosen?.fields[paramsKey])} onChange={setParams} testId="template-run-parameters" />}
        {doc && (
          <Select label={tx("Baseline")} value={baseline} onChange={(v) => setBaseline(v ?? "template")} data-testid="template-baseline"
            description={tx("Freeze the run on a baseline of the specification, or select the live document.")}
            data={[{ value: "template", label: tx("As defined in the template") }, { value: "live", label: tx("Live document (no baseline)") },
              ...baselines.map((b) => ({ value: b.id, label: `${b.name} — ${fmtDate(b.created_at)}` }))]} />
        )}
        <Checkbox label={tx("Start immediately")} checked={start} onChange={(e) => setStart(e.currentTarget.checked)} data-testid="template-start" />
        <Group justify="flex-end">
          <Button variant="default" onClick={onClose}>{tx("Cancel")}</Button>
          <Button leftSection={<IconPlayerPlay size={14} />} disabled={!tpl} loading={create.isPending} onClick={() => create.mutate(undefined)} data-testid="template-create">{tx("Create run")}</Button>
        </Group>
      </Stack>
    </Modal>
  );
}

/** Number of runs made from a template: the total of the server, not the length of a capped list. */
function RunCount({ template }: { template: string }) {
  const { key } = useProjectCtx();
  const { data } = useTestRunPage(key, { template, limit: 1 });
  return <span data-testid={`run-count-${template}`}>{data?.total ?? "–"}</span>;
}

function RuleLine({ fields }: { fields: Record<string, unknown> }) {
  const r = ruleSummary(fields);
  return (
    <Group gap="xs" data-testid="template-rule">
      <Text size="xs" c="dimmed">{tx("Selection rule")}:</Text>
      <Badge variant="light" color={r.kind === "manual" ? "gray" : "indigo"} style={{ textTransform: "none" }}>{r.kind === "query" ? `${tx("Query")}: ${r.text}` : r.text}</Badge>
      {r.frozen && <Badge variant="light" color="violet">{tx("frozen on a baseline")}</Badge>}
    </Group>
  );
}

/** The Templates tab of the verification page. */
export function TemplatesTab({ templateType }: { templateType: string }) {
  const { key, can } = useProjectCtx();
  const { data } = useItems(key, { type: [templateType], limit: 200, sort: "key" });
  const [creating, setCreating] = useState(false);
  const [using, setUsing] = useState<string | null>(null);
  return (
    <>
      {can("contributor") && <Button leftSection={<IconPlus size={16} />} mb="md" onClick={() => setCreating(true)} data-testid="new-template">{tx("New run template")}</Button>}
      <Card withBorder padding={0}>
        <Table data-testid="templates-table">
          <Table.Thead><Table.Tr><Table.Th>{tx("Template")}</Table.Th><Table.Th>{tx("State")}</Table.Th><Table.Th>{tx("Selection rule")}</Table.Th><Table.Th ta="right">{tx("Runs")}</Table.Th><Table.Th /></Table.Tr></Table.Thead>
          <Table.Tbody>
            {data?.items.map((t) => (
              <Table.Tr key={t.id} data-testid={`template-${t.key}`}>
                <Table.Td><ItemLink item={t} withTitle /></Table.Td>
                <Table.Td><StateBadge item={t} /></Table.Td>
                <Table.Td><RuleLine fields={t.fields} /></Table.Td>
                <Table.Td ta="right"><RunCount template={t.key} /></Table.Td>
                <Table.Td ta="right">
                  {can("contributor") && <Button size="compact-xs" variant="light" disabled={t.lifecycle.frozen} onClick={() => setUsing(t.key)} data-testid={`create-run-${t.key}`}>{tx("Create run")}</Button>}
                </Table.Td>
              </Table.Tr>
            ))}
            {data && data.items.length === 0 && <Table.Tr><Table.Td colSpan={5}><Text c="dimmed" ta="center" py="md">{tx("No run templates yet.")}</Text></Table.Td></Table.Tr>}
          </Table.Tbody>
        </Table>
      </Card>
      <ItemFormModal opened={creating} onClose={() => setCreating(false)} defaultType={templateType} types={[templateType]} />
      <CreateRunFromTemplate opened={!!using} onClose={() => setUsing(null)} template={using} />
    </>
  );
}

/** The "Selection rule" tab of a template item: what it selects, a preview, a button to create a run and the runs made from it. */
export function TemplateRuleTab({ item }: { item: ItemDetail }) {
  const { key, can } = useProjectCtx();
  const runs = useTestRuns(key, { template: item.key }).data ?? [];
  const [creating, setCreating] = useState(false);
  const [preview, setPreview] = useState<SelectionResult | null>(null);
  // a preview writes nothing, so it does not refresh the project's queries
  const run = useMutation<SelectionResult, ApiError, void>({
    mutationFn: () => api.post<SelectionResult>(`/projects/${key}/test-run-templates/${item.key}/preview`, {}),
    onSuccess: (r) => setPreview(r),
    onError: (err) => notifications.show({ color: "red", title: tx("Action failed"), message: err.full }),
  });
  return (
    <Stack>
      <Card withBorder>
        <Group justify="space-between">
          <RuleLine fields={item.fields} />
          <Group gap="xs">
            <Button size="xs" variant="light" loading={run.isPending} onClick={() => run.mutate(undefined)} disabled={!can("contributor")} data-testid="template-preview">{tx("Preview")}</Button>
            {can("contributor") && <Button size="xs" leftSection={<IconPlayerPlay size={14} />} disabled={item.lifecycle.frozen} onClick={() => setCreating(true)} data-testid="template-create-run">{tx("Create run")}</Button>}
          </Group>
        </Group>
        {preview && (
          <Table mt="sm" fz="xs" verticalSpacing={4} data-testid="template-preview-table">
            <Table.Tbody>
              {preview.candidates?.map((c) => (
                <Table.Tr key={c.key}><Table.Td><ItemLink item={c} withTitle /></Table.Td><Table.Td><Text size="xs" className="mono">{c.version}</Text></Table.Td></Table.Tr>
              ))}
              {!preview.candidates?.length && <Table.Tr><Table.Td><Text c="dimmed" size="xs">{tx("No test cases found.")}</Text></Table.Td></Table.Tr>}
            </Table.Tbody>
          </Table>
        )}
      </Card>
      <Text size="xs" c="dimmed" tt="uppercase" fw={600}>{tx("Runs created from this template")}</Text>
      <RunsTable runs={runs} />
      <CreateRunFromTemplate opened={creating} onClose={() => setCreating(false)} template={item.key} />
    </Stack>
  );
}

/** Small table of runs with their progress (used on the template page). */
function RunsTable({ runs }: { runs: RunListRow[] }) {
  const { model } = useProjectCtx();
  const runType = model.config.semantics.test_run_type ?? "";
  if (!runs.length) return <Alert color="gray">{tx("No runs yet.")}</Alert>;
  return (
    <Card withBorder padding={0}>
      <Table>
        <Table.Tbody>
          {runs.map((r) => (
            <Table.Tr key={r.key}>
              <Table.Td><ItemLink item={r} withTitle /></Table.Td>
              <Table.Td><StateKeyBadge typeKey={runType} state={r.state} /></Table.Td>
              <Table.Td w={220}><RunProgressBar total={r.total} passed={r.passed} failed={r.failed} blocked={r.blocked} skipped={r.skipped} size="sm" /></Table.Td>
              <Table.Td w={70}><Text size="xs">{r.executed}/{r.total}</Text></Table.Td>
              <Table.Td w={100}><Text size="xs" c="dimmed">{fmtRelative(r.updated_at)}</Text></Table.Td>
            </Table.Tr>
          ))}
        </Table.Tbody>
      </Table>
    </Card>
  );
}
