import { useMemo, useState } from "react";
import {
  Alert, Autocomplete, Badge, Button, Card, Checkbox, FileInput, Group, Modal, Select, SegmentedControl, Stack, Table, Tabs,
  Text, TextInput, Title,
} from "@mantine/core";
import { notifications } from "@mantine/notifications";
import { IconDownload, IconPlus, IconTableExport, IconUpload } from "@tabler/icons-react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api, ApiError, postForFile } from "@/api/client";
import { pk } from "@/api/hooks";
import { ItemPicker } from "@/components/ItemPicker";
import { tx } from "@/lib/i18n";
import { useProjectCtx } from "./ProjectLayout";

type FileName = "materials" | "bom" | "routing";
const FILES: FileName[] = ["materials", "bom", "routing"];
interface PresetColumn { id: string; target: string; source: string; available: boolean }
interface Options {
  views: { key: string; label: string }[]; view: string; routing: boolean; preset_note: string;
  presets: Record<string, Record<FileName, PresetColumn[]>>;
  sources: Record<FileName, string[]>;
  baselines: { id: string; name: string; scope: boolean }[];
}
interface Override { target?: string; source?: string; omit?: boolean }
interface Added { id: string; target: string; source: string }
interface Preview {
  counts: { materials: number; bom_lines: number; routing_operations: number };
  delta: Record<string, { added: number; changed: number; removed: number } | null> | null;
  routing: string; warnings: string[]; unreleased: { key: string; state: string; type: string }[];
  omitted_columns: { file: string; column: string; reason: string }[];
  files: Record<string, { rows: number; header: string[]; sample: string[][] }>;
}
interface NumbersResult {
  dry_run: boolean; applied: boolean; summary: { rows: number; assigned: number; unchanged: number };
  rows: { row: number; key: string; title: string; erp_number: string; action: string }[];
}

const fileLabel = (f: FileName) => (f === "materials" ? tx("Materials") : f === "bom" ? tx("Bill of materials") : tx("Routing"));

/** The card on the Connectors page: hand released parts, BOM and routing to an ERP as files, and take its material numbers back. */
export function ErpHandover() {
  const { can } = useProjectCtx();
  const [open, setOpen] = useState<"export" | "numbers" | null>(null);
  return (
    <Card withBorder padding="md" data-testid="tool-erp">
      <Group gap="sm" mb="xs" wrap="nowrap">
        <IconTableExport size={22} />
        <div style={{ minWidth: 0 }}>
          <Title order={5}>{tx("ERP handover")}</Title>
          <Text size="xs" c="dimmed">{tx("any ERP (files)")}</Text>
        </div>
        <Group gap={4} ml="auto">{[".csv", ".xlsx", ".zip"].map((f) => <Badge key={f} size="xs" variant="outline" style={{ textTransform: "none" }}>{f}</Badge>)}</Group>
      </Group>
      <Text size="sm" c="dimmed" mb="sm">{tx("Released part masters, the bill of materials (engineering or manufacturing view) and the routing as files with a column mapping; the ERP's material numbers come back and are used in the next handover.")}</Text>
      <Group gap="xs">
        <Button size="xs" leftSection={<IconDownload size={14} />} onClick={() => setOpen("export")} data-testid="erp-open">{tx("Prepare handover…")}</Button>
        {can("contributor") && <Button size="xs" variant="default" leftSection={<IconUpload size={14} />} onClick={() => setOpen("numbers")} data-testid="erp-numbers-open">{tx("Take ERP numbers back…")}</Button>}
      </Group>
      {open === "export" && <ExportModal onClose={() => setOpen(null)} />}
      {open === "numbers" && <NumbersModal onClose={() => setOpen(null)} />}
    </Card>
  );
}

function ExportModal({ onClose }: { onClose: () => void }) {
  const { key } = useProjectCtx();
  const [root, setRoot] = useState<string | null>(null);
  const [view, setView] = useState<string | null>(null);
  const [preset, setPreset] = useState<string>("generic");
  const [decimal, setDecimal] = useState<string>("point");
  const [format, setFormat] = useState<string>("zip");
  const [onlyReleased, setOnlyReleased] = useState(true);
  const [baseline, setBaseline] = useState<string | null>(null);
  const [effective, setEffective] = useState("");
  const [overrides, setOverrides] = useState<Record<string, Override>>({});     // "<file>/<column id>"
  const [added, setAdded] = useState<Record<FileName, Added[]>>({ materials: [], bom: [], routing: [] });
  const [preview, setPreview] = useState<Preview | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const [busy, setBusy] = useState<"preview" | "download" | null>(null);
  const options = useQuery<Options>({ queryKey: pk(key, "erp-options", view ?? ""), queryFn: () => api.get(`/projects/${key}/connectors/erp/options${view ? `?view=${view}` : ""}`) }).data;
  const columns = options?.presets[preset];

  const mapping = useMemo(() => {
    const out: Record<string, unknown[]> = {};
    for (const f of FILES) {
      const list: unknown[] = [];
      for (const c of columns?.[f] ?? []) {
        const o = overrides[`${f}/${c.id}`];
        if (!o) continue;
        const entry: Record<string, unknown> = { id: c.id };
        if (o.omit) entry.omit = true;
        if (o.target !== undefined && o.target !== c.target) entry.target = o.target;
        if (o.source !== undefined && o.source !== c.source) entry.source = o.source;
        if (Object.keys(entry).length > 1) list.push(entry);
      }
      for (const a of added[f]) if (a.id && a.target && a.source) list.push({ id: a.id, target: a.target, source: a.source });
      if (list.length) out[f] = list;
    }
    return out;
  }, [overrides, added, columns]);

  const body = () => ({
    root, view: view ?? options?.view, preset, mapping, only_released: onlyReleased, since_baseline: baseline || null,
    format, decimal, effective: effective || null,
  });
  async function run(kind: "preview" | "download") {
    setBusy(kind);
    setError(null);
    try {
      if (kind === "preview") {
        setPreview(await api.post<Preview>(`/projects/${key}/connectors/erp/preview`, body()));
      } else {
        // the name comes from the answer: a marked handover is prefixed with its level
        const { blob, name } = await postForFile(`/projects/${key}/connectors/erp/export`, body(),
          `${key}-${root}-erp.${format === "xlsx" ? "xlsx" : "zip"}`);
        const url = URL.createObjectURL(blob);
        const a = document.createElement("a");
        a.href = url;
        a.download = name;
        a.click();
        URL.revokeObjectURL(url);
        notifications.show({ color: "teal", message: tx("The handover files were created") });
      }
    } catch (e) {
      if (e instanceof ApiError) setError(e);
      else notifications.show({ color: "red", message: String(e) });
      if (kind === "preview") setPreview(null);
    } finally {
      setBusy(null);
    }
  }
  const changed = () => { setPreview(null); setError(null); };
  const setOverride = (f: FileName, id: string, patch: Override) => { setOverrides({ ...overrides, [`${f}/${id}`]: { ...overrides[`${f}/${id}`], ...patch } }); changed(); };
  const setAddedRow = (f: FileName, i: number, patch: Partial<Added>) => { setAdded({ ...added, [f]: added[f].map((a, n) => (n === i ? { ...a, ...patch } : a)) }); changed(); };

  return (
    <Modal opened onClose={onClose} title={tx("ERP handover")} size="xl">
      <Stack data-testid="erp-modal">
        <Group align="flex-end" grow>
          <ItemPicker label={tx("Structure root")} value={root} onChange={(v) => { setRoot(v); changed(); }} testId="erp-root" required />
          <Select label={tx("Structure view")} data={(options?.views ?? []).map((v) => ({ value: v.key, label: v.label }))}
            value={view ?? options?.view ?? null} onChange={(v) => { setView(v); changed(); }} allowDeselect={false} data-testid="erp-view" />
        </Group>
        <Group align="flex-end" grow>
          <Select label={tx("Column layout")} data={[{ value: "generic", label: tx("Generic (Ariadne names)") }, { value: "sap_like", label: tx("SAP-like headings") }]}
            value={preset} onChange={(v) => { setPreset(v ?? "generic"); changed(); }} allowDeselect={false} data-testid="erp-preset" />
          <Select label={tx("File format")} data={[{ value: "zip", label: tx("CSV files in a zip") }, { value: "xlsx", label: tx("One Excel workbook") }]}
            value={format} onChange={(v) => { setFormat(v ?? "zip"); changed(); }} allowDeselect={false} data-testid="erp-format" />
          <div>
            <Text size="sm" fw={500} mb={4}>{tx("Decimal separator")}</Text>
            <SegmentedControl fullWidth data={[{ value: "point", label: tx("Point (3.5)") }, { value: "comma", label: tx("Comma (3,5)") }]}
              value={decimal} onChange={(v) => { setDecimal(v); changed(); }} data-testid="erp-decimal" />
          </div>
        </Group>
        <Text size="xs" c="dimmed">{options?.preset_note}</Text>
        <Group align="flex-end" grow>
          <Select label={tx("Only changes since baseline")} data={(options?.baselines ?? []).map((b) => ({ value: b.id, label: b.name }))} value={baseline}
            onChange={(v) => { setBaseline(v); changed(); }} clearable placeholder={tx("Everything")} data-testid="erp-baseline" />
          <TextInput label={tx("Effective on")} type="date" value={effective} onChange={(e) => { setEffective(e.currentTarget.value); changed(); }} />
          <Checkbox label={tx("Only released items")} checked={onlyReleased} onChange={(e) => { setOnlyReleased(e.currentTarget.checked); changed(); }} mb={6} data-testid="erp-released" />
        </Group>
        <Tabs defaultValue="materials" keepMounted={false}>
          <Tabs.List>{FILES.filter((f) => f !== "routing" || options?.routing).map((f) => <Tabs.Tab key={f} value={f}>{fileLabel(f)}</Tabs.Tab>)}</Tabs.List>
          {FILES.map((f) => (
            <Tabs.Panel key={f} value={f} pt="xs">
              <Table verticalSpacing={2} data-testid={`erp-columns-${f}`}>
                <Table.Thead><Table.Tr><Table.Th w={60}>{tx("Use")}</Table.Th><Table.Th>{tx("Column in the file")}</Table.Th><Table.Th>{tx("Source")}</Table.Th></Table.Tr></Table.Thead>
                <Table.Tbody>
                  {(columns?.[f] ?? []).map((c) => {
                    const o = overrides[`${f}/${c.id}`] ?? {};
                    return (
                      <Table.Tr key={c.id} style={{ opacity: !c.available ? 0.5 : undefined }}>
                        <Table.Td><Checkbox checked={!o.omit} onChange={(e) => setOverride(f, c.id, { omit: !e.currentTarget.checked })} aria-label={c.id} /></Table.Td>
                        <Table.Td><TextInput size="xs" value={o.target ?? c.target} onChange={(e) => setOverride(f, c.id, { target: e.currentTarget.value })} /></Table.Td>
                        <Table.Td>
                          <Autocomplete size="xs" data={options?.sources[f] ?? []} value={o.source ?? c.source} onChange={(v) => setOverride(f, c.id, { source: v })} comboboxProps={{ withinPortal: true }} />
                          {!c.available && <Text size="xs" c="dimmed">{tx("left out: the model has no such field")}</Text>}
                        </Table.Td>
                      </Table.Tr>
                    );
                  })}
                  {added[f].map((a, i) => (
                    <Table.Tr key={`new-${i}`}>
                      <Table.Td><Text size="xs" c="dimmed">{tx("new")}</Text></Table.Td>
                      <Table.Td><Group gap={4} wrap="nowrap">
                        <TextInput size="xs" w={110} placeholder={tx("id")} value={a.id} onChange={(e) => setAddedRow(f, i, { id: e.currentTarget.value.toLowerCase() })} />
                        <TextInput size="xs" placeholder={tx("Column in the file")} value={a.target} onChange={(e) => setAddedRow(f, i, { target: e.currentTarget.value })} />
                      </Group></Table.Td>
                      <Table.Td><Autocomplete size="xs" placeholder="field.part_number / const:1000" data={options?.sources[f] ?? []} value={a.source} onChange={(v) => setAddedRow(f, i, { source: v })} /></Table.Td>
                    </Table.Tr>
                  ))}
                </Table.Tbody>
              </Table>
              <Button size="compact-xs" variant="subtle" leftSection={<IconPlus size={12} />} onClick={() => { setAdded({ ...added, [f]: [...added[f], { id: "", target: "", source: "" }] }); changed(); }}>{tx("Add a column")}</Button>
            </Tabs.Panel>
          ))}
        </Tabs>
        {error && (
          <Alert color="red" title={error.message} data-testid="erp-error">
            {((error.details.blocked_by as string[] | undefined) ?? []).slice(0, 12).map((b, i) => <Text key={i} size="xs">{b}</Text>)}
          </Alert>
        )}
        {preview && <PreviewBox preview={preview} />}
        <Group justify="flex-end">
          <Button variant="default" onClick={onClose}>{tx("Close")}</Button>
          <Button variant="default" onClick={() => run("preview")} disabled={!root} loading={busy === "preview"} data-testid="erp-preview">{tx("Preview")}</Button>
          <Button leftSection={<IconDownload size={14} />} onClick={() => run("download")} disabled={!root} loading={busy === "download"} data-testid="erp-download">{tx("Download")}</Button>
        </Group>
      </Stack>
    </Modal>
  );
}

function PreviewBox({ preview }: { preview: Preview }) {
  const delta = preview.delta;
  return (
    <Alert color={preview.unreleased.length ? "yellow" : "blue"} data-testid="erp-preview-box">
      <Text size="sm" fw={600} data-testid="erp-counts">
        {tx("{m} materials, {b} BOM lines, {o} operations", { m: preview.counts.materials, b: preview.counts.bom_lines, o: preview.counts.routing_operations })}
      </Text>
      {delta && (
        <Text size="xs">
          {tx("Since the baseline")}: {(["materials", "lines", "operations"] as const).map((k) => {
            const d = delta[k];
            return d ? tx("{what}: {a} added, {c} changed, {r} removed", { what: k === "materials" ? tx("Materials") : k === "lines" ? tx("BOM lines") : tx("Routing"), a: d.added, c: d.changed, r: d.removed }) : null;
          }).filter(Boolean).join(" · ")}
        </Text>
      )}
      <Text size="xs">{tx("Routing")}: {preview.routing}</Text>
      {preview.unreleased.length > 0 && <Text size="xs" c="orange" data-testid="erp-unreleased">{tx("Not released (flagged in the manifest):")} {preview.unreleased.map((u) => `${u.key} (${u.state})`).join(", ")}</Text>}
      {preview.omitted_columns.length > 0 && <Text size="xs" c="dimmed">{tx("Columns left out:")} {preview.omitted_columns.map((o) => `${o.column} (${o.reason})`).join("; ")}</Text>}
      {preview.warnings.map((w, i) => <Text key={i} size="xs" c="orange">{w}</Text>)}
      {Object.entries(preview.files).map(([name, f]) => (
        <div key={name} style={{ marginTop: 6 }}>
          <Text size="xs" fw={600}>{name} — {tx("{n} rows", { n: f.rows })}</Text>
          <Table.ScrollContainer minWidth={500}>
            <Table verticalSpacing={0} fz="xs">
              <Table.Thead><Table.Tr>{f.header.map((h) => <Table.Th key={h}>{h}</Table.Th>)}</Table.Tr></Table.Thead>
              <Table.Tbody>{f.sample.map((r, i) => <Table.Tr key={i}>{r.map((c, j) => <Table.Td key={j}>{c}</Table.Td>)}</Table.Tr>)}</Table.Tbody>
            </Table>
          </Table.ScrollContainer>
        </div>
      ))}
    </Alert>
  );
}

function NumbersModal({ onClose }: { onClose: () => void }) {
  const { key } = useProjectCtx();
  const qc = useQueryClient();
  const [file, setFile] = useState<File | null>(null);
  const [result, setResult] = useState<NumbersResult | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const [busy, setBusy] = useState<"preview" | "apply" | null>(null);
  async function run(dryRun: boolean) {
    setBusy(dryRun ? "preview" : "apply");
    setError(null);
    try {
      const form = new FormData();
      form.append("file", file!);
      form.append("dry_run", dryRun ? "true" : "false");
      const r = await api.upload<NumbersResult>(`/projects/${key}/connectors/erp/numbers`, form);
      setResult(r);
      if (!dryRun) {
        notifications.show({ color: "teal", message: tx("{n} ERP numbers assigned", { n: r.summary.assigned }) });
        qc.invalidateQueries({ queryKey: pk(key) });
        onClose();
      }
    } catch (e) {
      setResult(null);
      if (e instanceof ApiError) setError(e);
      else notifications.show({ color: "red", message: String(e) });
    } finally {
      setBusy(null);
    }
  }
  return (
    <Modal opened onClose={onClose} title={tx("ERP material numbers")} size="lg">
      <Stack data-testid="erp-numbers-modal">
        <Text size="sm" c="dimmed">{tx("A CSV or Excel file with the columns key (the Ariadne key) and erp_number. The numbers are stored on the items as external references; released items are not changed. One wrong row refuses the whole file.")}</Text>
        <FileInput label={tx("File")} placeholder=".csv, .xlsx" accept=".csv,.txt,.xlsx" value={file} clearable
          onChange={(f) => { setFile(f); setResult(null); setError(null); }} data-testid="erp-numbers-file" />
        {error && (
          <Alert color="red" title={error.message} data-testid="erp-numbers-error">
            {((error.details.blocked_by as string[] | undefined) ?? []).slice(0, 15).map((b, i) => <Text key={i} size="xs">{b}</Text>)}
          </Alert>
        )}
        {result && (
          <Alert color="blue" data-testid="erp-numbers-preview">
            <Text size="sm" fw={600}>{tx("Preview: {assigned} to assign, {unchanged} unchanged", result.summary)}</Text>
            <Table verticalSpacing={0} fz="xs" mt={4}>
              <Table.Tbody>
                {result.rows.slice(0, 15).map((r) => (
                  <Table.Tr key={r.row}><Table.Td>{r.key}</Table.Td><Table.Td>{r.title}</Table.Td><Table.Td className="mono">{r.erp_number}</Table.Td><Table.Td>{r.action === "assign" ? tx("assign") : tx("unchanged")}</Table.Td></Table.Tr>
                ))}
              </Table.Tbody>
            </Table>
          </Alert>
        )}
        <Group justify="flex-end">
          <Button variant="default" onClick={onClose}>{tx("Cancel")}</Button>
          <Button variant="default" onClick={() => run(true)} disabled={!file} loading={busy === "preview"} data-testid="erp-numbers-preview-run">{tx("Preview")}</Button>
          <Button onClick={() => run(false)} disabled={!file || !result || result.summary.assigned === 0} loading={busy === "apply"} data-testid="erp-numbers-apply">{tx("Assign numbers")}</Button>
        </Group>
      </Stack>
    </Modal>
  );
}
