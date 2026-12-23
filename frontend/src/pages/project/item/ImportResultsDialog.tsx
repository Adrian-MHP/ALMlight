import { useEffect, useRef, useState } from "react";
import { Alert, Badge, Button, Checkbox, FileInput, Group, Loader, Modal, Stack, Table, Text } from "@mantine/core";
import { notifications } from "@mantine/notifications";
import { IconUpload } from "@tabler/icons-react";
import { useQueryClient } from "@tanstack/react-query";
import { postImportResults } from "@/api/hooks";
import type { GapNote, ImportResultsReport, ImportResultsRow, ImportRowStatus } from "@/api/types";
import { tx } from "@/lib/i18n";
import { useProjectCtx } from "../ProjectLayout";

const STATUSES: ImportRowStatus[] = ["update", "unchanged", "conflict", "error"];
const COLORS: Record<ImportRowStatus, string> = { update: "green", unchanged: "gray", conflict: "orange", error: "red" };

function statusLabel(s: ImportRowStatus): string {
  return s === "update" ? tx("update") : s === "unchanged" ? tx("unchanged") : s === "conflict" ? tx("conflict") : tx("error");
}

function fieldLabel(f: string): string {
  return f === "result" ? tx("Result") : f === "comment" ? tx("Comment") : f === "duration_s" ? tx("Duration (s)")
    : f === "defect" ? tx("Defect") : f === "steps" ? tx("Step results") : f;
}

/** Warnings arrive as machine codes; the texts are translated here. */
export function warningText(code: string, gap?: GapNote): string {
  switch (code) {
    case "rows_after_gap_not_read":
      return tx("The Excel sheet stops after row {row} (a gap of 10 000 empty rows) although it declares {total} rows: the rows after the gap were not read.",
        { row: gap?.after_row ?? "?", total: gap?.sheet_rows ?? "?" });
    case "run_not_verified": return tx("The file carries no run identity (CSV or hand-made workbook), so it could not be checked against this run.");
    case "no_origin": return tx("The file has no export fingerprint: results already in the run are compared with the file directly.");
    case "steps_ignored": return tx("Step rows of test cases without a row in the results were ignored.");
    case "hidden_line_skipped": return tx("Lines of items the exporting person could not read were skipped; the structure below them is not part of the file.");
    case "steps_column_missing": return tx("The file has no step columns: the steps are left untouched.");
    case "result_contradicts_steps": return tx("The result contradicts the step results.");
    default: return code;
  }
}

function show(v: unknown): string {
  return v === null || v === undefined || v === "" ? "–" : String(v);
}

function changeText(field: string, c: { from: unknown; to: unknown; changed?: number }): string {
  if (field === "steps") return tx("{field}: {from} → {to} executed, {changed} changed", { field: fieldLabel(field), from: show(c.from), to: show(c.to), changed: c.changed ?? 0 });
  return tx("{field}: {from} → {to}", { field: fieldLabel(field), from: show(c.from), to: show(c.to) });
}

function RowMessage({ r }: { r: ImportResultsRow }) {
  const lines: string[] = [];
  if (r.status === "error" && r.error) lines.push(r.error);
  if (r.status === "conflict") lines.push(tx("Changed in the meantime: {fields}", { fields: (r.conflicts ?? []).map(fieldLabel).join(", ") }));
  if (r.overwritten) lines.push(tx("Overwrites the result that changed in the meantime"));
  for (const w of r.warnings ?? []) lines.push(warningText(w));
  return <>{lines.map((l, i) => <Text key={i} size="xs" c={r.status === "error" ? "red" : undefined}>{l}</Text>)}</>;
}

/** Imports the filled-in export of a run (Excel, CSV or JSON): the file is previewed with a dry run as soon as it is
 *  chosen, nothing is written before Apply. */
export function ImportResultsDialog({ runKey, opened, onClose }: { runKey: string; opened: boolean; onClose: () => void }) {
  const { key } = useProjectCtx();
  const qc = useQueryClient();
  const [file, setFile] = useState<File | null>(null);
  const [overwrite, setOverwrite] = useState(false);
  const [skipInvalid, setSkipInvalid] = useState(false);
  const [report, setReport] = useState<ImportResultsReport | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<"preview" | "apply" | null>(null);
  const seq = useRef(0);

  // a new preview whenever the file or an option changes; an answer to an older request is dropped
  useEffect(() => {
    if (!opened || !file) return;
    const mine = ++seq.current;
    setBusy("preview");
    setError(null);
    postImportResults(key, runKey, file, { dry_run: true, overwrite, skip_invalid: skipInvalid })
      .then((r) => { if (mine === seq.current) setReport(r); })
      .catch((e: Error) => { if (mine === seq.current) { setReport(null); setError(e.message); } })
      .finally(() => { if (mine === seq.current) setBusy(null); });
  }, [opened, file, overwrite, skipInvalid, key, runKey]);

  useEffect(() => {
    if (!opened) { seq.current++; setFile(null); setReport(null); setError(null); setOverwrite(false); setSkipInvalid(false); setBusy(null); }
  }, [opened]);

  const apply = async () => {
    if (!file) return;
    seq.current++;
    setBusy("apply");
    setError(null);
    try {
      const r = await postImportResults(key, runKey, file, { dry_run: false, overwrite, skip_invalid: skipInvalid });
      if (!r.applied) { setReport(r); setError(tx("Nothing was imported: fix the errors in the file or apply the valid rows only.")); return; }
      notifications.show({ color: "teal", message: tx("Imported {n} result row(s)", { n: r.applied_count ?? 0 }) });
      await qc.invalidateQueries({ queryKey: ["p", key] });
      onClose();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(null);
    }
  };

  const canApply = !!report && !busy && !report.blocked && report.will_apply > 0;
  return (
    <Modal opened={opened} onClose={onClose} size="xl" title={tx("Import results into {run}", { run: runKey })}>
      <Stack gap="sm" data-testid="import-results-dialog">
        <Text size="sm" c="dimmed">
          {tx("Choose the exported file (Excel, CSV or JSON) after filling in the result, comment, duration and defect columns and the step results. Rows are matched by test case key; nothing is written before Apply.")}
        </Text>
        <FileInput label={tx("File")} accept=".xlsx,.xlsm,.csv,.txt,.json" value={file} onChange={setFile} clearable
          leftSection={<IconUpload size={16} />} data-testid="ir-file" />
        {error && <Alert color="red" data-testid="ir-error">{error}</Alert>}
        {busy === "preview" && <Group gap="xs"><Loader size="xs" /><Text size="sm" c="dimmed">{tx("Checking the file…")}</Text></Group>}
        {report && (
          <>
            <Group gap="xs" data-testid="ir-counts">
              {STATUSES.map((s) => (
                <Badge key={s} color={COLORS[s]} variant={(report.counts[s] ?? 0) > 0 ? "filled" : "light"} data-testid={`ir-count-${s}`}>
                  {statusLabel(s)}: {report.counts[s] ?? 0}
                </Badge>
              ))}
            </Group>
            {report.warnings.length > 0 && (
              <Alert color="yellow" py={6} data-testid="ir-warnings">
                {report.warnings.map((w) => <Text key={w} size="xs">{warningText(w, report.rows_after_gap_not_read)}</Text>)}
              </Alert>
            )}
            <Table.ScrollContainer minWidth={640} mah={340}>
              <Table data-testid="ir-table" stickyHeader>
                <Table.Thead><Table.Tr>
                  <Table.Th w={56}>{tx("Row")}</Table.Th><Table.Th w={110}>{tx("Test case")}</Table.Th><Table.Th w={110}>{tx("Status")}</Table.Th>
                  <Table.Th>{tx("Changes")}</Table.Th><Table.Th>{tx("Notes")}</Table.Th>
                </Table.Tr></Table.Thead>
                <Table.Tbody>
                  {report.results.map((r, i) => (
                    <Table.Tr key={`${r.row}-${i}`} data-testid={`ir-row-${r.test_case ?? r.row}`} data-status={r.status}>
                      <Table.Td>{r.row}</Table.Td>
                      <Table.Td><Text size="sm" className="mono">{r.test_case ?? "–"}</Text></Table.Td>
                      <Table.Td><Badge size="sm" variant="light" color={COLORS[r.status]}>{statusLabel(r.status)}</Badge></Table.Td>
                      <Table.Td>{Object.entries(r.changes ?? {}).map(([f, c]) => <Text key={f} size="xs">{changeText(f, c)}</Text>)}</Table.Td>
                      <Table.Td><RowMessage r={r} /></Table.Td>
                    </Table.Tr>
                  ))}
                  {report.results.length === 0 && <Table.Tr><Table.Td colSpan={5}><Text c="dimmed" ta="center" size="sm">{tx("The file contains no rows.")}</Text></Table.Td></Table.Tr>}
                </Table.Tbody>
              </Table>
            </Table.ScrollContainer>
            {report.truncated && <Text size="xs" c="dimmed">{tx("Only the first 1000 rows are listed; the counts above are complete.")}</Text>}
            <Checkbox label={tx("Overwrite results that changed in the meantime")} checked={overwrite} onChange={(e) => setOverwrite(e.currentTarget.checked)} data-testid="ir-overwrite" />
            <Checkbox label={tx("Apply valid rows only")} checked={skipInvalid} onChange={(e) => setSkipInvalid(e.currentTarget.checked)} data-testid="ir-skip-invalid" />
          </>
        )}
        <Group justify="flex-end">
          <Button variant="default" onClick={onClose}>{tx("Cancel")}</Button>
          <Button onClick={apply} disabled={!canApply} loading={busy === "apply"} data-testid="ir-apply">
            {report && report.will_apply > 0 ? tx("Apply ({n})", { n: report.will_apply }) : tx("Apply")}
          </Button>
        </Group>
      </Stack>
    </Modal>
  );
}
