import { useState } from "react";
import { ActionIcon, Badge, Button, Group, Menu, NumberInput, Popover, Select, Stack, Table, Text, TextInput, Tooltip } from "@mantine/core";
import { IconDownload, IconEdit, IconPrinter, IconUpload } from "@tabler/icons-react";
import { Link } from "react-router-dom";
import { api, downloadUrl, qs } from "@/api/client";
import { useBom, useProjectMutation } from "@/api/hooks";
import type { BomColumn, BomRow, BomTotal } from "@/api/types";
import { RedactedItem } from "@/components/badges";
import { optionLabel } from "@/components/functional";
import { PrintLabelsDialog } from "@/components/PrintLabelsDialog";
import { BomImport } from "./BomImport";
import { BomQuickAdd } from "./BomQuickAdd";
import { useProjectCtx } from "./ProjectLayout";
import { locale, tm, tx } from "@/lib/i18n";

/** A number the way the user's language writes it (no more than six decimals, as the server rounds). */
function fmtNum(v: number | null | undefined): string {
  return v === null || v === undefined ? "" : new Intl.NumberFormat(locale(), { maximumFractionDigits: 6 }).format(v);
}

/** The cell of a model-driven column: the rolled-up value of a summed field (with the measured value and the difference
 *  to the sum on an assembly, and a flag where something below has no value), else the field's own value. */
function FieldCell({ row, column }: { row: BomRow; column: BomColumn }) {
  const { model } = useProjectCtx();
  if (column.rollup) {
    const r = row.rollup?.[column.key];
    if (!r) return null;
    return (
      <Group gap={4} justify="flex-end" wrap="nowrap" data-testid={`bom-${row.key}-${column.key}`}>
        {r.own !== null && row.has_children && (
          <Tooltip label={tx("Measured {own}, the parts add up to {sum}", { own: fmtNum(r.own), sum: fmtNum(r.children_sum) })}>
            <Badge size="xs" variant="light" color={r.delta === null ? "gray" : r.delta === 0 ? "green" : "orange"} data-testid={`bom-${row.key}-${column.key}-delta`}>
              {r.delta === null ? tx("measured {own}", { own: fmtNum(r.own) }) : tx("measured {own} (Δ {delta})", { own: fmtNum(r.own), delta: (r.delta > 0 ? "+" : "") + fmtNum(r.delta) })}
            </Badge>
          </Tooltip>
        )}
        {r.incomplete && (
          <Tooltip label={tx("At least one line below has no value: the sum is of the known values only")}>
            <Badge size="xs" variant="light" color="red" data-testid={`bom-${row.key}-${column.key}-incomplete`}>{tx("incomplete")}</Badge>
          </Tooltip>
        )}
        <Text size="sm" fw={row.has_children ? 600 : undefined}>{r.total === null ? "–" : fmtNum(r.total)}</Text>
      </Group>
    );
  }
  const value = row.fields?.[column.key];
  if (value === null || value === undefined || value === "") return null;
  const def = model.type(row.type)?.fields.find((f) => f.key === column.key);
  if (typeof value === "number") return <Text size="sm" ta="right">{fmtNum(value)}</Text>;
  if (Array.isArray(value)) return <Text size="sm">{value.map((v) => optionLabel(def, v)).join(", ")}</Text>;
  return <Text size="sm">{def?.type === "enum" ? optionLabel(def, value) : String(value)}</Text>;
}

/** The footer: the sum over the whole structure for every summed field, with the lines it could not count. */
function TotalsFooter({ columns, totals, lead }: { columns: BomColumn[]; totals: Record<string, BomTotal>; lead: number }) {
  if (!columns.some((c) => c.rollup)) return null;
  return (
    <Table.Tfoot data-testid="bom-totals">
      <Table.Tr>
        <Table.Td colSpan={lead}><Text size="sm" fw={600}>{tx("Total of the structure")}</Text></Table.Td>
        {columns.map((c) => {
          const t = totals[c.key];
          return (
            <Table.Td key={c.key} ta="right">
              {c.rollup && t ? (
                <>
                  <Text size="sm" fw={700} data-testid={`bom-sum-${c.key}`}>{t.value === null ? "–" : fmtNum(t.value)}{c.unit ? ` ${c.unit}` : ""}</Text>
                  {t.incomplete_lines > 0 && <Text size="xs" c="red" data-testid={`bom-incomplete-${c.key}`}>{tx("{n} lines without a value", { n: t.incomplete_lines })}</Text>}
                  {t.hidden_lines > 0 && <Text size="xs" c="dimmed" data-testid={`bom-hidden-${c.key}`}>{tx("{n} lines not shown (no access)", { n: t.hidden_lines })}</Text>}
                </>
              ) : null}
            </Table.Td>
          );
        })}
      </Table.Tr>
    </Table.Tfoot>
  );
}

/** Multi-level bill of materials with find numbers, quantities (rolled up), units, effectivity, the model's field
 *  columns and the roll-up of its numeric fields. */
export function BomView({ rootKey, view }: { rootKey: string; view?: string }) {
  const { key, can } = useProjectCtx();
  const [effective, setEffective] = useState<string>("");
  const { data } = useBom(key, rootKey, effective || null, view ?? null);
  const editable = can("contributor");
  const [importing, setImporting] = useState(false);
  const [labeling, setLabeling] = useState(false);
  const columns = data?.columns ?? [];
  return (
    <Stack gap="sm" data-testid="bom-view">
      <Group justify="space-between" wrap="wrap">
        <Group gap="xs">
          <TextInput type="date" size="xs" label={tx("Effective on")} value={effective} onChange={(e) => setEffective(e.currentTarget.value)}
            data-testid="bom-effective" />
          {effective && <Button size="compact-xs" variant="subtle" mt={18} onClick={() => setEffective("")}>{tx("all dates")}</Button>}
        </Group>
        <Group gap="xs">
        {editable && <Button size="xs" variant="default" leftSection={<IconUpload size={14} />} onClick={() => setImporting(true)} data-testid="bom-import-open">{tx("Import BOM")}</Button>}
        <Menu>
          <Menu.Target><Button size="xs" variant="default" leftSection={<IconDownload size={14} />} data-testid="bom-export">{tx("Export BOM")}</Button></Menu.Target>
          <Menu.Dropdown>
            <Menu.Item component="a" href={downloadUrl(`/projects/${key}/items/${rootKey}/bom.xlsx${qs({ effective: effective || null, view })}`)}>{tx("Excel (.xlsx)")}</Menu.Item>
            <Menu.Item component="a" href={downloadUrl(`/projects/${key}/items/${rootKey}/bom.csv${qs({ effective: effective || null, view })}`)}>{tx("CSV")}</Menu.Item>
          </Menu.Dropdown>
        </Menu>
        <Button size="xs" variant="default" leftSection={<IconPrinter size={14} />} onClick={() => setLabeling(true)} data-testid="bom-labels">{tx("Print labels")}</Button>
        </Group>
      </Group>
      {importing && <BomImport rootKey={rootKey} view={view} opened onClose={() => setImporting(false)} />}
      {labeling && <PrintLabelsDialog opened onClose={() => setLabeling(false)} source={{ bom_root: rootKey, view }} scopeText={tx("The structure below {key}, every element once", { key: rootKey })} />}
      {editable && <BomQuickAdd rootKey={rootKey} view={view} rows={data?.rows ?? []} />}
      <Table.ScrollContainer minWidth={820}>
        <Table striped highlightOnHover data-testid="bom-table">
          <Table.Thead>
            <Table.Tr><Table.Th>{tx("Lvl")}</Table.Th><Table.Th>{tx("Find no.")}</Table.Th><Table.Th>{tx("Item")}</Table.Th><Table.Th>{tx("Rev")}</Table.Th><Table.Th>{tx("State")}</Table.Th>
              <Table.Th ta="right">{tx("Qty")}</Table.Th><Table.Th>{tx("Unit")}</Table.Th><Table.Th ta="right">{tx("Total")}</Table.Th><Table.Th>{tx("Effectivity")}</Table.Th>
              {columns.map((c) => <Table.Th key={c.key} ta={c.rollup || c.type === "number" || c.type === "integer" ? "right" : undefined} data-testid={`bom-col-${c.key}`}>{tm(c.label)}</Table.Th>)}
              <Table.Th /></Table.Tr>
          </Table.Thead>
          <Table.Tbody>
            {(data?.rows ?? []).map((r) => r.redacted ? (
              <Table.Tr key={r.link_id} data-testid="bom-redacted">
                <Table.Td><Text size="xs" className="mono">{".".repeat(r.level)}{r.level}</Text></Table.Td>
                <Table.Td><Text size="sm" className="mono">{r.find_number ?? ""}</Text></Table.Td>
                <Table.Td style={{ paddingLeft: 8 + (r.level - 1) * 14 }}><RedactedItem project={r.project} /></Table.Td>
                <Table.Td /><Table.Td />
                <Table.Td ta="right"><Text size="sm">{r.quantity ?? 1}</Text></Table.Td>
                <Table.Td><Text size="sm">{r.unit ?? ""}</Text></Table.Td>
                <Table.Td ta="right"><Text size="sm" fw={600}>{r.total_quantity}</Text></Table.Td>
                <Table.Td />{columns.map((c) => <Table.Td key={c.key} />)}<Table.Td />
              </Table.Tr>
            ) : <BomLine key={r.link_id} row={r} editable={editable} columns={columns} />)}
            {data && data.rows.length === 0 && <Table.Tr><Table.Td colSpan={10 + columns.length}><Text c="dimmed" ta="center" py="md">{tx("No components{v}.", { v: effective ? tx(" effective on this date") : "" })}</Text></Table.Td></Table.Tr>}
          </Table.Tbody>
          {data && data.rows.length > 0 && <TotalsFooter columns={columns} totals={data.totals ?? {}} lead={9} />}
        </Table>
      </Table.ScrollContainer>
    </Stack>
  );
}

function BomLine({ row, editable, columns }: { row: BomRow; editable: boolean; columns: BomColumn[] }) {
  const { key, model } = useProjectCtx();
  // the units a line may have are the options of the `unit` attribute of the line's link type in the model
  const unitAttr = model.config.link_types.find((lt) => lt.key === row.link_type)?.attributes?.find((a) => a.key === "unit");
  const unitOptions = (unitAttr?.options ?? []).map((o) => ({ value: o.key, label: o.label }));
  const [open, setOpen] = useState(false);
  const [attrs, setAttrs] = useState({ quantity: row.quantity, unit: row.unit, find_number: row.find_number ?? "",
    effective_from: row.effective_from ?? "", effective_to: row.effective_to ?? "" });
  const save = useProjectMutation(key, () => api.patch(`/projects/${key}/links/${row.link_id}`, {
    attributes: { quantity: attrs.quantity, unit: attrs.unit, find_number: attrs.find_number || null,
      effective_from: attrs.effective_from || null, effective_to: attrs.effective_to || null },
  }), { success: tx("Updated {key} in the BOM", { key: row.key }), onSuccess: () => setOpen(false) });
  return (
    <Table.Tr data-testid={`bom-${row.key}`}>
      <Table.Td><Text size="xs" className="mono">{".".repeat(row.level)}{row.level}</Text></Table.Td>
      <Table.Td><Text size="sm" className="mono">{row.find_number ?? ""}</Text></Table.Td>
      <Table.Td style={{ paddingLeft: 8 + (row.level - 1) * 14 }}>
        <Link to={`/p/${row.project}/items/${row.key}`} className="item-key">{row.key}</Link> <Text span size="sm" fw={row.has_children ? 600 : undefined}>{row.title}</Text>
      </Table.Td>
      <Table.Td><Text size="xs" className="mono">{row.version}</Text></Table.Td>
      <Table.Td>{row.state && <Badge size="xs" variant="light" color={row.state_category === "released" ? "green" : "gray"}>{row.state}</Badge>}</Table.Td>
      <Table.Td ta="right"><Text size="sm">{row.quantity ?? 1}</Text></Table.Td>
      <Table.Td><Text size="sm">{row.unit ?? ""}</Text></Table.Td>
      <Table.Td ta="right"><Text size="sm" fw={600} data-testid={`bom-total-${row.key}`}>{row.total_quantity}</Text></Table.Td>
      <Table.Td><Text size="xs">{row.effective_from || row.effective_to ? `${row.effective_from ?? "…"} → ${row.effective_to ?? "…"}` : ""}</Text></Table.Td>
      {columns.map((c) => <Table.Td key={c.key}><FieldCell row={row} column={c} /></Table.Td>)}
      <Table.Td w={40}>
        {editable && (
          <Popover opened={open} onChange={setOpen} position="left" withArrow shadow="md">
            <Popover.Target><ActionIcon size="sm" variant="subtle" onClick={() => setOpen((o) => !o)} data-testid={`bom-edit-${row.key}`}><IconEdit size={14} /></ActionIcon></Popover.Target>
            <Popover.Dropdown>
              <Stack gap="xs" w={240}>
                <Text size="sm" fw={600}>{tx("{key} in its parent", { key: row.key })}</Text>
                <NumberInput size="xs" label={tx("Quantity")} min={0} value={attrs.quantity ?? ""} onChange={(v) => setAttrs({ ...attrs, quantity: v === "" ? null : Number(v) })} data-testid="bom-qty" />
                {unitAttr && unitOptions.length === 0
                  ? <TextInput size="xs" label={tx("Unit")} value={attrs.unit ?? ""} onChange={(e) => setAttrs({ ...attrs, unit: e.currentTarget.value || null })} />
                  : <Select size="xs" label={tx("Unit")} clearable data={unitOptions.length ? unitOptions : ["pcs", "set", "m", "kg", "l"]} value={attrs.unit} onChange={(v) => setAttrs({ ...attrs, unit: v })} />}
                <TextInput size="xs" label={tx("Find number")} value={attrs.find_number} onChange={(e) => setAttrs({ ...attrs, find_number: e.currentTarget.value })} />
                <TextInput size="xs" type="date" label={tx("Effective from")} value={attrs.effective_from} onChange={(e) => setAttrs({ ...attrs, effective_from: e.currentTarget.value })} />
                <TextInput size="xs" type="date" label={tx("Effective until")} value={attrs.effective_to} onChange={(e) => setAttrs({ ...attrs, effective_to: e.currentTarget.value })} />
                <Button size="xs" onClick={() => save.mutate(undefined)} loading={save.isPending} data-testid="bom-save">{tx("Save")}</Button>
              </Stack>
            </Popover.Dropdown>
          </Popover>
        )}
      </Table.Td>
    </Table.Tr>
  );
}
