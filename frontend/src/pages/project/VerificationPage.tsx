import { useState } from "react";
import { useDebouncedValue } from "@mantine/hooks";
import { Alert, Badge, Button, Card, FileInput, Group, Menu, Select, SimpleGrid, Stack, Table, Tabs, Text, TextInput } from "@mantine/core";
import { IconChevronDown, IconPlus, IconUpload } from "@tabler/icons-react";
import { useNavigate } from "react-router-dom";
import { api } from "@/api/client";
import { useFeatureModel, useMaturity, useProjectMutation, useTestRuns } from "@/api/hooks";
import { ItemLink, MaturityDot, StateKeyBadge } from "@/components/badges";
import { PageHeader } from "@/components/PageHeader";
import { RunExportMenu, RunProgressBar } from "@/components/RunParts";
import { fmtRelative } from "@/lib/format";
import { ItemFormModal } from "./ItemFormModal";
import { useProjectCtx } from "./ProjectLayout";
import { CreateRunFromTemplate, TemplatesTab, useTemplatesEnabled } from "./RunTemplates";
import { tx } from "@/lib/i18n";

export function VerificationPage() {
  const { model } = useProjectCtx();
  const runType = model.config.semantics.test_run_type;
  const templates = useTemplatesEnabled();
  return (
    <>
      <PageHeader title={tx("Verification")} subtitle={tx("Test runs, CI results and the maturity of every system element")} />
      <Tabs defaultValue="runs">
        <Tabs.List mb="md">
          <Tabs.Tab value="runs" data-testid="tab-runs">{tx("Test runs")}</Tabs.Tab>
          {templates.type && <Tabs.Tab value="templates" data-testid="tab-templates">{tx("Templates")}</Tabs.Tab>}
          <Tabs.Tab value="maturity" data-testid="tab-maturity">{tx("Maturity")}</Tabs.Tab>
          <Tabs.Tab value="ci">{tx("CI import")}</Tabs.Tab>
        </Tabs.List>
        <Tabs.Panel value="runs">{runType && model.type(runType) ? <Runs runType={runType} /> : <Text c="dimmed">{tx("No test run type configured.")}</Text>}</Tabs.Panel>
        {templates.type && <Tabs.Panel value="templates"><TemplatesTab templateType={templates.type} /></Tabs.Panel>}
        <Tabs.Panel value="maturity"><Maturity /></Tabs.Panel>
        <Tabs.Panel value="ci"><CiImport /></Tabs.Panel>
      </Tabs>
    </>
  );
}

function Runs({ runType }: { runType: string }) {
  const { key, can, model } = useProjectCtx();
  const [state, setState] = useState<string | null>(null);
  const [variant, setVariant] = useState("");
  const [search, setSearch] = useState("");
  const [dSearch] = useDebouncedValue(search, 300);
  const [dVariant] = useDebouncedValue(variant, 300);
  const { data: runs = [] } = useTestRuns(key, { state: state ?? undefined, variant: dVariant || undefined, q: dSearch || undefined });
  const kindOptions = model.type(runType)?.fields.find((f) => f.key === "run_kind")?.options ?? [];
  const [creating, setCreating] = useState(false);
  const [fromTemplate, setFromTemplate] = useState(false);
  const templates = useTemplatesEnabled();
  const states = model.workflow(runType)?.states ?? [];
  return (
    <>
      <Group mb="md" align="flex-end" justify="space-between">
        <Group align="flex-end" gap="xs">
          <TextInput placeholder={tx("Search key, title, text…")} value={search} onChange={(e) => setSearch(e.currentTarget.value)} data-testid="runs-search" w={220} />
          <Select placeholder={tx("any state")} clearable value={state} onChange={setState} data-testid="runs-state" w={160}
            data={states.map((s) => ({ value: s.key, label: s.label }))} />
          <TextInput placeholder={tx("Variant key")} value={variant} onChange={(e) => setVariant(e.currentTarget.value.toUpperCase())} w={120} />
        </Group>
        {can("contributor") && (templates.enabled ? (
          <Menu position="bottom-end">
            <Menu.Target><Button leftSection={<IconPlus size={16} />} rightSection={<IconChevronDown size={14} />} data-testid="new-run">{tx("New test run")}</Button></Menu.Target>
            <Menu.Dropdown>
              <Menu.Item onClick={() => setCreating(true)} data-testid="new-run-empty">{tx("Empty run")}</Menu.Item>
              <Menu.Item onClick={() => setFromTemplate(true)} data-testid="new-run-template">{tx("From template…")}</Menu.Item>
            </Menu.Dropdown>
          </Menu>
        ) : <Button leftSection={<IconPlus size={16} />} onClick={() => setCreating(true)} data-testid="new-run">{tx("New test run")}</Button>)}
      </Group>
      <Card withBorder padding={0}>
        <Table.ScrollContainer minWidth={900}>
          <Table data-testid="runs-table">
            <Table.Thead><Table.Tr><Table.Th>{tx("Run")}</Table.Th><Table.Th>{tx("State")}</Table.Th><Table.Th>{tx("Run kind")}</Table.Th><Table.Th>{tx("Template")}</Table.Th>
              <Table.Th>{tx("Build")}</Table.Th><Table.Th>{tx("Variant")}</Table.Th><Table.Th w={210}>{tx("Progress")}</Table.Th><Table.Th ta="right">{tx("Pass rate")}</Table.Th>
              <Table.Th>{tx("Updated")}</Table.Th><Table.Th /></Table.Tr></Table.Thead>
            <Table.Tbody>
              {runs.map((r) => {
                const verdicts = r.passed + r.failed + r.blocked;
                const tpl = typeof r.template === "string" ? r.template : r.template?.key;
                return (
                  <Table.Tr key={r.key} data-testid={`run-row-${r.key}`}>
                    <Table.Td><ItemLink item={r} withTitle /></Table.Td>
                    <Table.Td><StateKeyBadge typeKey={runType} state={r.state} /></Table.Td>
                    <Table.Td><Text size="sm">{r.run_kind ? <Badge size="xs" variant="light" color="indigo">{kindOptions.find((o) => o.key === r.run_kind)?.label ?? r.run_kind}</Badge> : "–"}</Text></Table.Td>
                    <Table.Td>{tpl ? <ItemLink item={{ key: tpl }} /> : <Text size="sm">–</Text>}</Table.Td>
                    <Table.Td><Text size="sm">{r.build ?? "–"}</Text></Table.Td>
                    <Table.Td><Text size="sm">{r.variant ?? "–"}</Text></Table.Td>
                    <Table.Td data-testid={`run-progress-${r.key}`}>
                      <Group gap="xs" wrap="nowrap">
                        <div style={{ flex: 1 }}><RunProgressBar total={r.total} passed={r.passed} failed={r.failed} blocked={r.blocked} skipped={r.skipped} size="sm" /></div>
                        <Text size="xs" style={{ whiteSpace: "nowrap" }}>{r.executed}/{r.total}</Text>
                      </Group>
                    </Table.Td>
                    <Table.Td ta="right"><Text size="sm">{verdicts ? `${Math.round((100 * r.passed) / verdicts)} %` : "–"}</Text></Table.Td>
                    <Table.Td><Text size="xs" c="dimmed">{fmtRelative(r.updated_at)}</Text></Table.Td>
                    <Table.Td ta="right"><RunExportMenu projectKey={key} runKey={r.key} compact /></Table.Td>
                  </Table.Tr>
                );
              })}
              {runs.length === 0 && <Table.Tr><Table.Td colSpan={10}><Text c="dimmed" ta="center" py="md">{tx("No runs yet.")}</Text></Table.Td></Table.Tr>}
            </Table.Tbody>
          </Table>
        </Table.ScrollContainer>
      </Card>
      <ItemFormModal opened={creating} onClose={() => setCreating(false)} defaultType={runType} types={[runType]} />
      <CreateRunFromTemplate opened={fromTemplate} onClose={() => setFromTemplate(false)} />
    </>
  );
}

function Maturity() {
  const { key } = useProjectCtx();
  const [variant, setVariant] = useState<string | null>(null);
  const variants = useFeatureModel(key).data?.variants ?? [];
  const rows = useMaturity(key, variant).data ?? [];
  const count = (k: "specified" | "realised" | "verified" | "validated") => rows.filter((r) => r[k] === "done").length;
  return (
    <>
      <Group mb="md" align="flex-end">
        <Select label={tx("Verification results for variant")} placeholder={tx("any variant")} clearable value={variant} onChange={setVariant}
          data={variants.map((v) => ({ value: v.key, label: `${v.key} — ${v.title}` }))} />
        <Text size="xs" c="dimmed" maw={520}>
          {tx("Specified: allocated requirements are released · Realised: element released · Verified: all allocated requirements passed verification on current versions · Validated: the stakeholder needs behind them passed validation.")}
        </Text>
      </Group>
      <SimpleGrid cols={{ base: 2, md: 4 }} mb="md">
        {(["specified", "realised", "verified", "validated"] as const).map((k) => (
          <Card withBorder key={k} padding="sm"><Text size="xs" c="dimmed" tt="uppercase">{k}</Text><Text fw={700} size="lg">{count(k)} / {rows.length}</Text></Card>
        ))}
      </SimpleGrid>
      <Card withBorder padding={0}>
        <Table data-testid="maturity-table">
          <Table.Thead><Table.Tr><Table.Th>{tx("Element")}</Table.Th><Table.Th>{tx("Level")}</Table.Th><Table.Th>{tx("State")}</Table.Th><Table.Th ta="center">{tx("Reqs")}</Table.Th>
            <Table.Th ta="center">{tx("Specified")}</Table.Th><Table.Th ta="center">{tx("Realised")}</Table.Th><Table.Th ta="center">{tx("Verified")}</Table.Th><Table.Th ta="center">{tx("Validated")}</Table.Th></Table.Tr></Table.Thead>
          <Table.Tbody>
            {rows.map((r) => (
              <Table.Tr key={r.id}>
                <Table.Td><ItemLink item={r} withTitle /></Table.Td>
                <Table.Td><Badge size="xs" variant="outline" color="gray">{r.level ?? "–"}</Badge></Table.Td>
                <Table.Td><Text size="sm">{r.state}</Text></Table.Td>
                <Table.Td ta="center">{r.requirements}</Table.Td>
                <Table.Td ta="center"><MaturityDot value={r.specified} label={tx("Specified")} /></Table.Td>
                <Table.Td ta="center"><MaturityDot value={r.realised} label={tx("Realised")} /></Table.Td>
                <Table.Td ta="center"><MaturityDot value={r.verified} label={tx("Verified")} /></Table.Td>
                <Table.Td ta="center"><MaturityDot value={r.validated} label={tx("Validated")} /></Table.Td>
              </Table.Tr>
            ))}
          </Table.Tbody>
        </Table>
      </Card>
    </>
  );
}

function CiImport() {
  const { key, can } = useProjectCtx();
  const navigate = useNavigate();
  const [file, setFile] = useState<File | null>(null);
  const [build, setBuild] = useState("");
  const [environment, setEnvironment] = useState("");
  const [variant, setVariant] = useState("");
  const [result, setResult] = useState<{ run: string; matched: number; unmatched: string[]; unmatched_total?: number; ambiguous?: string[]; summary: Record<string, number> } | null>(null);
  const upload = useProjectMutation(key, () => {
    const form = new FormData();
    form.append("file", file!);
    if (build) form.append("build", build);
    if (environment) form.append("environment", environment);
    if (variant) form.append("variant", variant);
    return api.upload<{ run: string; matched: number; unmatched: string[]; unmatched_total?: number; ambiguous?: string[]; summary: Record<string, number> }>(`/projects/${key}/test-runs/import-junit`, form);
  }, { success: (r) => tx("Created {run}", { run: r.run }), onSuccess: (r) => setResult(r) });
  if (!can("contributor")) return <Text c="dimmed">{tx("Contributors can import CI results.")}</Text>;
  return (
    <Card withBorder maw={720}>
      <Stack>
        <Text size="sm">
          {tx("Upload a JUnit XML report (the de-facto format of pytest, JUnit, CTest, GoogleTest, …). Results are matched to test cases by their")} <b>{tx("Automation ID")}</b> (<code>classname.name</code> {tx("or")} <code>name</code>{tx(") or by an item key in the test name, e.g.")} <code>test_TC-12_range</code>{tx(". CI pipelines can call the same endpoint with an API token.")}
        </Text>
        <FileInput label={tx("JUnit XML")} accept=".xml" value={file} onChange={setFile} leftSection={<IconUpload size={16} />} />
        <Group grow>
          <TextInput label={tx("Build / sample")} value={build} onChange={(e) => setBuild(e.currentTarget.value)} />
          <TextInput label={tx("Environment")} value={environment} onChange={(e) => setEnvironment(e.currentTarget.value)} placeholder="CI" description={tx("Empty: taken from the file")} />
          <TextInput label={tx("Variant key")} value={variant} onChange={(e) => setVariant(e.currentTarget.value)} placeholder={tx("VAR-1")} />
        </Group>
        <Group><Button onClick={() => upload.mutate(undefined)} disabled={!file} loading={upload.isPending}>{tx("Import")}</Button></Group>
        {result && (
          <Alert color={result.summary.failed || result.summary.blocked ? "orange" : "green"} title={tx("Test run {run}: {matched} result(s) imported", { run: result.run, matched: result.matched })}>
            <Group gap={6} mb={4}>{Object.entries(result.summary).map(([k, v]) => <Badge key={k}>{k}: {v}</Badge>)}</Group>
            {result.unmatched.length > 0 && <Text size="xs">{tx("Unmatched tests: {unmatched}{v}", { unmatched: result.unmatched.slice(0, 10).join(", "), v: (result.unmatched_total ?? result.unmatched.length) > 10 ? " …" : "" })}</Text>}
            {!!result.ambiguous?.length && <Text size="xs">{tx("Ambiguous automation IDs (used by several test cases, not matched): {ids}", { ids: result.ambiguous.slice(0, 10).join(", ") })}</Text>}
            <Button size="xs" variant="light" mt="xs" onClick={() => navigate(`/p/${key}/items/${result.run}?tab=records`)}>{tx("Open run")}</Button>
          </Alert>
        )}
      </Stack>
    </Card>
  );
}
