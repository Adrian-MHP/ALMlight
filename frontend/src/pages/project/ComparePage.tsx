import { useMemo, useState } from "react";
import { Alert, Badge, Button, Card, Group, Menu, Select, Stack, Table, Text, TextInput } from "@mantine/core";
import { IconAlertTriangle, IconArrowsDiff, IconDownload } from "@tabler/icons-react";
import { useQuery } from "@tanstack/react-query";
import { useSearchParams } from "react-router-dom";
import { api, ApiError, downloadUrl, qs } from "@/api/client";
import type { CompareCategory, CompareEntry, StructureCompare } from "@/api/types";
import { PageHeader } from "@/components/PageHeader";
import { tm, tx } from "@/lib/i18n";
import { useProjectCtx } from "./ProjectLayout";

const CATEGORIES: { key: CompareCategory; label: () => string; color: string; hint: () => string }[] = [
  { key: "only_left", label: () => tx("Only on the left"), color: "red", hint: () => tx("no counterpart on the right") },
  { key: "only_right", label: () => tx("Only on the right"), color: "grape", hint: () => tx("no counterpart on the left") },
  { key: "quantity_differs", label: () => tx("Quantity differs"), color: "orange", hint: () => tx("on both sides, but not the same total quantity") },
  { key: "multiple", label: () => tx("Several items"), color: "yellow", hint: () => tx("more than one item shares this match: check by hand") },
  { key: "matched", label: () => tx("Matched"), color: "green", hint: () => tx("the same total quantity on both sides") },
];

/** Fields an item can be matched by (everything a cell can hold), by key, first definition wins. */
function matchFields(config: ReturnType<typeof useProjectCtx>["model"]["config"]) {
  const seen = new Map<string, string>();
  for (const t of config.item_types) for (const f of t.fields) {
    if (!seen.has(f.key) && ["string", "integer", "number", "enum", "date"].includes(f.type)) seen.set(f.key, f.label);
  }
  return [...seen].map(([value, label]) => ({ value, label: tm(label) }));
}

function Entries({ entries }: { entries: CompareEntry[] }) {
  if (!entries.length) return <Text size="sm" c="dimmed">–</Text>;
  return (
    <Stack gap={0}>
      {entries.map((e) => (
        <Text size="sm" key={`${e.project}-${e.key}`}><span className="item-key">{e.key}</span> {e.title}{entries.length > 1 ? ` × ${e.quantity}` : ""}</Text>
      ))}
    </Stack>
  );
}

/** Structure compare / accountability check (docs/12): two roots (or one root in two views) compared by what each needs in
 *  total of every matched item. The rows are coloured by what they found; the export carries the same table. */
export function ComparePage() {
  const { key, model } = useProjectCtx();
  const [params, setParams] = useSearchParams();
  const views = model.config.semantics.bom_views ?? [];
  const viewData = (views.length ? views : [{ key: "structure", label: tx("Structure"), links: [] }]).map((v) => ({ value: v.key, label: tm(v.label) }));
  const [form, setForm] = useState({
    left: params.get("left") ?? "", right: params.get("right") ?? "",
    left_view: params.get("left_view") ?? viewData[0].value, right_view: params.get("right_view") ?? viewData[viewData.length - 1].value,
    match: (params.get("match") ?? "identity").split(":")[0], arg: (params.get("match") ?? "").split(":")[1] ?? "",
    dir: (params.get("match") ?? "").split(":")[2] === "in" ? "in" : "out",
    exclude: params.get("exclude") ?? "", scope: params.get("scope") ?? "leaves", effective: params.get("effective") ?? "",
  });
  const [applied, setApplied] = useState<Record<string, string> | null>(null);
  const [only, setOnly] = useState<CompareCategory | null>(null);
  const set = (patch: Partial<typeof form>) => setForm((f) => ({ ...f, ...patch }));
  const fields = useMemo(() => matchFields(model.config), [model.config]);
  const linkTypes = model.config.link_types.map((l) => ({ value: l.key, label: tm(l.label) }));
  const sharedLinks = model.config.link_types.filter((l) => !l.structural).map((l) => ({ value: l.key, label: tm(l.label) }));
  const matchValue = form.match === "identity" ? "identity" : form.match === "shared" ? `shared:${form.arg}:${form.dir}`
    : `${form.match}:${form.arg || (form.match === "field" ? "part_number" : "")}`;
  const query = (): Record<string, string> => ({
    left: form.left.trim(), right: form.right.trim(), left_view: form.left_view, right_view: form.right_view, match: matchValue,
    exclude: form.exclude.trim(), scope: form.scope, effective: form.effective,
  });
  const ready = !!form.left.trim() && !!form.right.trim() && (!["link", "shared"].includes(form.match) || !!form.arg);
  const run = () => { const q = query(); setApplied(q); setParams(new URLSearchParams(Object.entries(q).filter(([, v]) => v)), { replace: true }); };
  // a link from another page (Structure → Compare structures) arrives with both roots: show the result at once
  const auto = !applied && !!params.get("left") && !!params.get("right") ? query() : null;
  const active = applied ?? auto;
  const result = useQuery<StructureCompare, ApiError>({
    queryKey: ["p", key, "structure-compare", active],
    queryFn: () => api.get<StructureCompare>(`/projects/${key}/structure-compare${qs(active ?? {})}`),
    enabled: !!active, retry: false,
  });
  const data = result.data;
  const rows = (data?.rows ?? []).filter((r) => !only || r.category === only);
  const color = (c: CompareCategory) => CATEGORIES.find((x) => x.key === c)?.color ?? "gray";
  return (
    <>
      <PageHeader title={tx("Compare structures")}
        subtitle={tx("Two structures (or one in two views) compared by what each needs in total of every matched item — for example the engineering structure against the manufacturing structure")} />
      <Card withBorder mb="md">
        <Stack>
          <Group grow align="flex-start">
            <TextInput label={tx("Left root")} placeholder="SE-1" value={form.left} onChange={(e) => set({ left: e.currentTarget.value })} data-testid="compare-left" />
            <Select label={tx("Left view")} value={form.left_view} data={viewData} allowDeselect={false} onChange={(v) => v && set({ left_view: v })} data-testid="compare-left-view" />
            <TextInput label={tx("Right root")} placeholder="MA-1" value={form.right} onChange={(e) => set({ right: e.currentTarget.value })} data-testid="compare-right" />
            <Select label={tx("Right view")} value={form.right_view} data={viewData} allowDeselect={false} onChange={(v) => v && set({ right_view: v })} data-testid="compare-right-view" />
          </Group>
          <Group grow align="flex-start">
            <Select label={tx("Match by")} value={form.match} allowDeselect={false} onChange={(v) => v && set({ match: v, arg: v === "field" ? "part_number" : "" })} data-testid="compare-match"
              data={[{ value: "identity", label: tx("the same item") }, { value: "field", label: tx("an equal field value") }, { value: "link", label: tx("a link from the right item to the left one") },
                { value: "shared", label: tx("a shared target of a link") }]} />
            {form.match === "field" && <Select label={tx("Field")} searchable value={form.arg || "part_number"} data={fields} allowDeselect={false} onChange={(v) => v && set({ arg: v })} data-testid="compare-field" />}
            {form.match === "link" && <Select label={tx("Link type")} searchable value={form.arg || null} data={linkTypes} onChange={(v) => v && set({ arg: v })} data-testid="compare-link" />}
            {form.match === "shared" && <Select label={tx("Link type")} searchable value={form.arg || null} data={sharedLinks} onChange={(v) => v && set({ arg: v })} data-testid="compare-shared" />}
            {form.match === "shared" && <Select label={tx("Direction")} value={form.dir} allowDeselect={false} onChange={(v) => v && set({ dir: v as "in" | "out" })}
              data={[{ value: "out", label: tx("from the item to the target") }, { value: "in", label: tx("from the target to the item") }]} />}
            <Select label={tx("Compare")} value={form.scope} allowDeselect={false} onChange={(v) => v && set({ scope: v })}
              data={[{ value: "leaves", label: tx("the parts (leaves)") }, { value: "all", label: tx("all lines, assemblies too") }]} />
            <TextInput label={tx("Effective on")} type="date" value={form.effective} onChange={(e) => set({ effective: e.currentTarget.value })} />
          </Group>
          <TextInput label={tx("Lines that need no counterpart (query)")} placeholder="part_number:G-1" value={form.exclude}
            description={tx("A query of conditions, for example consumables; the lines it selects are left out on both sides")}
            onChange={(e) => set({ exclude: e.currentTarget.value })} data-testid="compare-exclude" />
          <Group>
            <Button leftSection={<IconArrowsDiff size={16} />} disabled={!ready} onClick={run} loading={result.isFetching} data-testid="compare-run">{tx("Compare")}</Button>
            {data && (
              <Menu>
                <Menu.Target><Button variant="default" leftSection={<IconDownload size={16} />} data-testid="compare-export">{tx("Export")}</Button></Menu.Target>
                <Menu.Dropdown>
                  <Menu.Item component="a" href={downloadUrl(`/projects/${key}/structure-compare.xlsx${qs(active ?? {})}`)}>{tx("Excel (.xlsx)")}</Menu.Item>
                  <Menu.Item component="a" href={downloadUrl(`/projects/${key}/structure-compare.csv${qs(active ?? {})}`)}>{tx("CSV")}</Menu.Item>
                </Menu.Dropdown>
              </Menu>
            )}
          </Group>
        </Stack>
      </Card>
      {result.error && <Alert color="red" icon={<IconAlertTriangle size={16} />} data-testid="compare-error">{result.error.full ?? result.error.message}</Alert>}
      {data && (
        <Stack data-testid="compare-result">
          <Group gap="xs">
            {CATEGORIES.map((c) => (
              <Badge key={c.key} size="lg" color={c.color} variant={only === c.key ? "filled" : "light"} style={{ cursor: "pointer" }} title={c.hint()}
                onClick={() => setOnly(only === c.key ? null : c.key)} data-testid={`compare-summary-${c.key}`}>
                {c.label()}: {data.summary[c.key]}
              </Badge>
            ))}
            {data.summary.excluded > 0 && <Badge size="lg" color="gray" variant="light" data-testid="compare-summary-excluded">{tx("Left out: {n}", { n: data.summary.excluded })}</Badge>}
            {data.summary.hidden > 0 && <Badge size="lg" color="gray" variant="outline" data-testid="compare-summary-hidden">{tx("{n} lines not shown (no access)", { n: data.summary.hidden })}</Badge>}
          </Group>
          {data.partial && <Alert color="gray" icon={<IconAlertTriangle size={16} />}>{tx("Lines of items you cannot read are not compared: the result is partial.")}</Alert>}
          <Text size="sm" c="dimmed">
            {tx("{left} ({lv}) against {right} ({rv})", { left: data.left.key, lv: tm(data.left.view_label), right: data.right.key, rv: tm(data.right.view_label) })}
          </Text>
          <Table.ScrollContainer minWidth={760}>
            <Table highlightOnHover data-testid="compare-table">
              <Table.Thead><Table.Tr>
                <Table.Th>{tx("Result")}</Table.Th><Table.Th>{tx("Match")}</Table.Th><Table.Th>{tx("Left")}</Table.Th><Table.Th ta="right">{tx("Qty")}</Table.Th>
                <Table.Th>{tx("Right")}</Table.Th><Table.Th ta="right">{tx("Qty")}</Table.Th><Table.Th ta="right">{tx("Difference")}</Table.Th>
              </Table.Tr></Table.Thead>
              <Table.Tbody>
                {rows.map((r) => (
                  <Table.Tr key={`${r.category}-${r.match}`} data-testid={`compare-row-${r.match}`} data-category={r.category}
                    style={{ background: `var(--mantine-color-${color(r.category)}-light)` }}>
                    <Table.Td><Badge size="sm" color={color(r.category)} variant="filled">{CATEGORIES.find((c) => c.key === r.category)?.label()}</Badge></Table.Td>
                    <Table.Td><Text size="sm" className="mono">{r.match}</Text>{r.note && <Text size="xs" c="dimmed">{r.note}</Text>}</Table.Td>
                    <Table.Td><Entries entries={r.left} /></Table.Td>
                    <Table.Td ta="right">{r.left_quantity ?? ""}{r.left[0]?.unit ? ` ${r.left[0].unit}` : ""}</Table.Td>
                    <Table.Td><Entries entries={r.right} /></Table.Td>
                    <Table.Td ta="right">{r.right_quantity ?? ""}{r.right[0]?.unit ? ` ${r.right[0].unit}` : ""}</Table.Td>
                    <Table.Td ta="right">{r.difference === null ? "" : r.difference > 0 ? `+${r.difference}` : r.difference}{r.unit_differs ? ` (${tx("unit differs")})` : ""}</Table.Td>
                  </Table.Tr>
                ))}
                {rows.length === 0 && <Table.Tr><Table.Td colSpan={7}><Text c="dimmed" ta="center" py="md">{tx("Nothing to show")}</Text></Table.Td></Table.Tr>}
              </Table.Tbody>
            </Table>
          </Table.ScrollContainer>
        </Stack>
      )}
    </>
  );
}
