import { useEffect, useMemo, useState } from "react";
import { Alert, Badge, Button, Card, FileInput, Group, Select, SimpleGrid, Stack, Table, Text, TextInput, Title } from "@mantine/core";
import { IconDownload, IconUpload } from "@tabler/icons-react";
import { useQueryClient } from "@tanstack/react-query";
import { notifications } from "@mantine/notifications";
import { qs } from "@/api/client";
import { postCaseImport } from "@/api/hooks";
import type { CaseImportReport } from "@/api/types";
import { downloadFile } from "@/components/RunParts";
import { tx } from "@/lib/i18n";
import { warningText } from "./item/ImportResultsDialog";
import { useProjectCtx } from "./ProjectLayout";

const ACTION_COLORS: Record<string, string> = { created: "green", updated: "blue", unchanged: "gray", error: "red" };

function actionLabel(a: string): string {
  return a === "created" ? tx("created") : a === "updated" ? tx("updated") : a === "unchanged" ? tx("unchanged") : tx("error");
}

function summaryLabel(k: string): string {
  return k === "created" ? tx("created") : k === "updated" ? tx("updated") : k === "unchanged" ? tx("unchanged") : k === "error" ? tx("error") : k === "links" ? tx("links") : k;
}

/** Test cases with their steps as one file (one row per step): export, edit offline, import with a dry run first. */
export function CaseExchange() {
  const { key, model, can } = useProjectCtx();
  const qc = useQueryClient();
  const caseTypes = model.config.semantics.test_case_types;
  const states = useMemo(() => {
    const seen = new Map<string, string>();
    for (const t of caseTypes) for (const s of model.workflow(t)?.states ?? []) if (!seen.has(s.key)) seen.set(s.key, s.label);
    return [...seen].map(([value, label]) => ({ value, label }));
  }, [model, caseTypes]);

  // export
  const [docKey, setDocKey] = useState("");
  const [state, setState] = useState<string | null>(null);
  const [q, setQ] = useState("");
  const [busy, setBusy] = useState(false);
  const exportQs = qs({ document: docKey.trim() || undefined, state: state ? [state] : undefined, q: q.trim() || undefined });
  const get = async (ext: "xlsx" | "csv" | "json") => {
    setBusy(true);
    try { await downloadFile(`/projects/${key}/test-cases/export.${ext}${exportQs}`, `${key}-test-cases.${ext}`); } finally { setBusy(false); }
  };

  // import
  const [file, setFile] = useState<File | null>(null);
  const [defaultType, setDefaultType] = useState<string | null>(caseTypes.length === 1 ? caseTypes[0] : null);
  const [parent, setParent] = useState("");
  const [report, setReport] = useState<CaseImportReport | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [running, setRunning] = useState<"dry" | "apply" | null>(null);
  useEffect(() => { setReport(null); setError(null); }, [file, defaultType, parent]);
  const run = async (dry: boolean) => {
    if (!file) return;
    setRunning(dry ? "dry" : "apply");
    setError(null);
    try {
      const r = await postCaseImport(key, file, { dry_run: dry, default_type: defaultType, default_parent: parent.trim() || null });
      setReport(r);
      if (r.applied) {
        notifications.show({ color: "teal", message: tx("Test cases imported: {created} created, {updated} updated", { created: r.summary.created ?? 0, updated: r.summary.updated ?? 0 }) });
        await qc.invalidateQueries({ queryKey: ["p", key] });
      }
    } catch (e) {
      setReport(null);
      setError((e as Error).message);
    } finally {
      setRunning(null);
    }
  };

  if (!caseTypes.length) return <Text c="dimmed">{tx("No test case type configured.")}</Text>;
  const errors = report?.summary.error ?? 0;
  return (
    <SimpleGrid cols={{ base: 1, lg: 2 }} data-testid="case-exchange">
      <Card withBorder>
        <Title order={5} mb="xs">{tx("Export test cases")}</Title>
        <Text size="xs" c="dimmed" mb="sm">
          {tx("One row per step; the key is repeated on every row of a test case. Edit steps and text in Excel, then import the file here. Without a filter all test cases are exported.")}
        </Text>
        <Stack>
          <TextInput label={tx("Document or section key")} placeholder="SPEC-1" value={docKey} onChange={(e) => setDocKey(e.currentTarget.value)}
            description={tx("Optional: only the test cases below it, in document order")} data-testid="cx-document" />
          <Group grow align="flex-start">
            <Select label={tx("Status")} placeholder={tx("any state")} clearable data={states} value={state} onChange={setState} data-testid="cx-state" />
            <TextInput label={tx("Search text")} value={q} onChange={(e) => setQ(e.currentTarget.value)} data-testid="cx-query" />
          </Group>
          <Group>
            <Button variant="default" leftSection={<IconDownload size={14} />} loading={busy} onClick={() => get("xlsx")} data-testid="cx-export-xlsx">{tx("Excel")}</Button>
            <Button variant="default" leftSection={<IconDownload size={14} />} loading={busy} onClick={() => get("csv")} data-testid="cx-export-csv">{tx("CSV")}</Button>
            <Button variant="default" leftSection={<IconDownload size={14} />} loading={busy} onClick={() => get("json")} data-testid="cx-export-json">{tx("JSON")}</Button>
          </Group>
        </Stack>
      </Card>
      {can("contributor") && (
        <Card withBorder>
          <Title order={5} mb="xs">{tx("Import test cases")}</Title>
          <Text size="xs" c="dimmed" mb="sm">
            {tx("Rows with the key of an existing test case update it, including its steps; rows without a key create a test case. Frozen test cases are refused. Always run a dry run first: the import is all-or-nothing.")}
          </Text>
          <Stack>
            <FileInput label={tx("File")} accept=".xlsx,.csv,.json" value={file} onChange={setFile} leftSection={<IconUpload size={16} />} data-testid="cx-file" />
            <Group grow align="flex-start">
              <Select label={tx("Default type (rows without a type column)")} clearable={caseTypes.length > 1} data={model.typeOptions((t) => caseTypes.includes(t.key))}
                value={defaultType} onChange={setDefaultType} data-testid="cx-type" />
              <TextInput label={tx("Place new cases below")} placeholder="SPEC-1" value={parent} onChange={(e) => setParent(e.currentTarget.value)}
                description={tx("Optional: key of a document or section")} data-testid="cx-parent" />
            </Group>
            <Group>
              <Button variant="light" disabled={!file || running === "apply"} loading={running === "dry"} onClick={() => run(true)} data-testid="cx-dry">{tx("Dry run")}</Button>
              <Button disabled={!file || !report || !report.dry_run || errors > 0 || running === "dry"} loading={running === "apply"} onClick={() => run(false)} data-testid="cx-apply">{tx("Apply import")}</Button>
            </Group>
            {error && <Alert color="red" data-testid="cx-error">{error}</Alert>}
            {report && (
              <Alert color={errors ? "red" : report.applied ? "green" : "blue"} title={report.applied ? tx("Applied") : report.dry_run ? tx("Dry run") : tx("Not applied")} data-testid="cx-result">
                <Stack gap={6}>
                  <Group gap={6} data-testid="cx-summary">
                    {Object.entries(report.summary).map(([k, v]) => <Badge key={k} size="sm" data-testid={`cx-count-${k}`}>{summaryLabel(k)}: {v}</Badge>)}
                  </Group>
                  {(report.warnings ?? []).map((w) => <Text key={w} size="xs">{warningText(w, report.rows_after_gap_not_read)}</Text>)}
                  <Table.ScrollContainer minWidth={420} mah={320}>
                    <Table stickyHeader data-testid="cx-table">
                      <Table.Thead><Table.Tr><Table.Th w={56}>{tx("Row")}</Table.Th><Table.Th w={100}>{tx("Action")}</Table.Th><Table.Th>{tx("Key")}</Table.Th>
                        <Table.Th>{tx("Steps")}</Table.Th><Table.Th>{tx("Error")}</Table.Th></Table.Tr></Table.Thead>
                      <Table.Tbody>
                        {report.results.map((r, i) => (
                          <Table.Tr key={`${r.row}-${i}`} data-testid={`cx-row-${r.key ?? r.row}`} data-action={r.action}>
                            <Table.Td>{r.row}</Table.Td>
                            <Table.Td><Badge size="sm" variant="light" color={ACTION_COLORS[r.action]}>{actionLabel(r.action)}</Badge></Table.Td>
                            <Table.Td><Text size="sm" className="mono">{r.key ?? "–"}</Text></Table.Td>
                            <Table.Td>{r.steps ? <Text size="xs">{tx("{from} → {to}", { from: r.steps.from, to: r.steps.to })}</Text> : null}</Table.Td>
                            <Table.Td>{r.error && <Text size="xs" c="red">{r.error}</Text>}</Table.Td>
                          </Table.Tr>
                        ))}
                      </Table.Tbody>
                    </Table>
                  </Table.ScrollContainer>
                </Stack>
              </Alert>
            )}
          </Stack>
        </Card>
      )}
    </SimpleGrid>
  );
}
