import { useState } from "react";
import { Alert, Badge, Button, FileInput, Group, Modal, Select, Stack, Table, Text, TextInput } from "@mantine/core";
import { IconUpload } from "@tabler/icons-react";
import { api } from "@/api/client";
import { useProjectMutation } from "@/api/hooks";
import type { ImportResult } from "@/api/types";
import { tx } from "@/lib/i18n";
import { warningText } from "./item/ImportResultsDialog";
import { useProjectCtx } from "./ProjectLayout";

const ACTION_COLORS: Record<string, string> = { created: "green", updated: "blue", unchanged: "gray", error: "red" };

/** Lines with quantities from a spreadsheet: a parts list (CSV / Excel) becomes a multi-level structure below the
 *  BOM root. Preview first (nothing is written), then Apply: the import is all-or-nothing. */
export function BomImport({ rootKey, opened, onClose, view }: { rootKey: string; opened: boolean; onClose: () => void; view?: string }) {
  const { key, model } = useProjectCtx();
  const [file, setFile] = useState<File | null>(null);
  const [parent, setParent] = useState(rootKey);
  const [link, setLink] = useState<string | null>(null);
  const [preview, setPreview] = useState<ImportResult | null>(null);
  const viewLinks = model.config.semantics.bom_views?.find((v) => v.key === view)?.links;
  const structural = model.config.link_types.filter((l) => l.structural && (!viewLinks || viewLinks.includes(l.key)));
  const run = useProjectMutation(key, (dryRun: boolean) => {
    const form = new FormData();
    form.append("file", file!);
    form.append("dry_run", String(dryRun));
    form.append("parent", parent.trim() || rootKey);
    if (link) form.append("structure_link", link);
    if (view) form.append("view", view);
    return api.upload<ImportResult>(`/projects/${key}/import`, form);
  }, {
    success: (r) => (r.applied ? tx("Structure imported: {n} lines", { n: r.lines ?? 0 }) : r.dry_run ? tx("Preview complete") : tx("Import rejected — fix the errors")),
    onSuccess: (r) => {
      setPreview(r);
      if (r.applied) onClose();
    },
    silentError: true,
  });
  const failed = run.error?.full ?? run.error?.message;
  const reset = () => { setPreview(null); run.reset(); };
  const errors = preview?.results.filter((r) => r.action === "error") ?? [];
  return (
    <Modal opened={opened} onClose={onClose} size="xl" title={tx("Import a structure from CSV / Excel")} data-testid="bom-import">
      <Stack>
        <Text size="xs" c="dimmed">
          {tx("One row per line. Hierarchy: a level column (1 = directly below the parent) or a parent column. Line columns:")} <code>line.quantity, line.unit, line.find_number, line.effective_from, line.effective_to</code>
          {tx(". Keys: #name is a new item of this file (use it again for the same part under another parent), an existing key updates that item, PROJECT:KEY refers to an item of another project. A file exported from the BOM can be imported again.")}
        </Text>
        <FileInput label={tx("File")} accept=".csv,.xlsx" value={file} leftSection={<IconUpload size={16} />}
          onChange={(f) => { setFile(f); reset(); }} data-testid="bom-import-file" />
        <Group grow align="flex-start">
          <TextInput label={tx("Parent (level 1 goes below it)")} value={parent} onChange={(e) => { setParent(e.currentTarget.value); reset(); }}
            data-testid="bom-import-parent" />
          {structural.length > 1 && (
            <Select label={tx("Link type of the lines")} clearable placeholder={tx("Automatic")} value={link} onChange={(v) => { setLink(v); reset(); }}
              data={structural.map((l) => ({ value: l.key, label: l.label }))} data-testid="bom-import-link" />
          )}
        </Group>
        <Group>
          <Button variant="light" disabled={!file} onClick={() => run.mutate(true)} loading={run.isPending && run.variables === true} data-testid="bom-import-preview">{tx("Preview")}</Button>
          <Button disabled={!file || !preview || !preview.dry_run || errors.length > 0} onClick={() => run.mutate(false)}
            loading={run.isPending && run.variables === false} data-testid="bom-import-apply">{tx("Apply")}</Button>
        </Group>
        {failed && <Alert color="red" title={tx("The file cannot be imported")} data-testid="bom-import-error">{failed}</Alert>}
        {preview && (
          <Alert color={errors.length ? "red" : preview.applied ? "green" : "blue"} title={preview.applied ? tx("Applied") : preview.dry_run ? tx("Preview — nothing has been written yet") : tx("Not applied")}
            data-testid="bom-import-result">
            <Group gap={4} mb={4}>
              <Badge size="sm" variant="outline" data-testid="bom-import-lines">{tx("lines: {n}", { n: preview.lines ?? 0 })}</Badge>
              {Object.entries(preview.summary).map(([k, v]) => <Badge key={k} size="sm" color={ACTION_COLORS[k] ?? "gray"} variant="light">{k}: {v}</Badge>)}
            </Group>
            {(preview.warnings ?? []).map((w) => <Text key={w} size="xs">{warningText(w, preview.rows_after_gap_not_read)}</Text>)}
            {errors.slice(0, 20).map((r, i) => <Text key={i} size="xs" c="red" data-testid="bom-import-error-row">{tx("Row {row}: {error}", { row: r.row, error: r.error })}</Text>)}
            {preview.results.length > 0 && (
              <Table.ScrollContainer minWidth={420} mah={280} mt="xs">
                <Table stickyHeader data-testid="bom-import-table">
                  <Table.Thead><Table.Tr><Table.Th>{tx("Row")}</Table.Th><Table.Th>{tx("Action")}</Table.Th><Table.Th>{tx("Key")}</Table.Th></Table.Tr></Table.Thead>
                  <Table.Tbody>
                    {preview.results.slice(0, 200).map((r, i) => (
                      <Table.Tr key={i}>
                        <Table.Td><Text size="xs">{r.row}</Text></Table.Td>
                        <Table.Td><Badge size="xs" variant="light" color={ACTION_COLORS[r.action] ?? "gray"}>{r.action}</Badge></Table.Td>
                        <Table.Td><Text size="xs" className="mono">{r.key ?? ""}</Text></Table.Td>
                      </Table.Tr>
                    ))}
                  </Table.Tbody>
                </Table>
              </Table.ScrollContainer>
            )}
          </Alert>
        )}
      </Stack>
    </Modal>
  );
}
