import { useMemo, useState } from "react";
import { Alert, Badge, Card, Group, SegmentedControl, Select, SimpleGrid, Stack, Switch, Text } from "@mantine/core";
import { IconInfoCircle } from "@tabler/icons-react";
import { useNavigate } from "react-router-dom";
import { useMatrices, useMatrix } from "@/api/hooks";
import type { Condition } from "@/api/types";
import { MatrixGrid } from "@/components/MatrixGrid";
import { PageHeader } from "@/components/PageHeader";
import { useProjectCtx } from "./ProjectLayout";
import { tm, tx } from "@/lib/i18n";

/**
 * Rating matrices: every matrix field of the information model (a rating computed from two other ratings by a table,
 * such as a risk value from impact and feasibility) as a heat map of how many items sit in each cell, before and after
 * treatment where the model names the matrix that shows the state after treatment.
 */
export function RatingMatricesPage() {
  const { key, model } = useProjectCtx();
  const navigate = useNavigate();
  const { data: overview } = useMatrices(key);
  const [selected, setSelected] = useState<string | null>(null);
  const [view, setView] = useState<"before" | "after">("before");
  const [obsolete, setObsolete] = useState(false);
  // a matrix that another one names as its "after" matrix is reached through that one's switch
  const listed = useMemo(() => {
    const all = overview?.matrices ?? [];
    const afters = new Set(all.filter((m) => m.after).map((m) => `${m.type}/${m.after}`));
    return all.filter((m) => !afters.has(`${m.type}/${m.field}`));
  }, [overview]);
  const head = listed.find((m) => `${m.type}/${m.field}` === selected) ?? listed[0];
  const fieldKey = head ? (view === "after" && head.after ? head.after : head.field) : null;
  const { data } = useMatrix(key, head?.type ?? null, fieldKey, obsolete);

  if (!overview) return null;
  if (!overview.enabled || !head) {
    return (
      <>
        <PageHeader title={tx("Rating matrices")} />
        <Text c="dimmed" data-testid="matrices-empty">{tx("This project's information model has no rating matrix. A rating matrix is an enum field computed from two other enum fields with a table (Settings → Information model).")}</Text>
      </>
    );
  }

  const choose = (value: string | null) => { setSelected(value); setView("before"); };
  const open = (row: string, col: string) => {
    if (!data) return;
    const conditions: Condition[] = [
      { field: "type", op: "in", values: [data.type] },
      { field: `field.${data.rows.field}`, op: "in", values: [row] },
      { field: `field.${data.cols.field}`, op: "in", values: [col] },
    ];
    navigate(`/p/${key}/items?cond=${encodeURIComponent(JSON.stringify(conditions))}`);
  };
  // items per result (the rating), from the cells
  const perResult: Record<string, number> = {};
  if (data) {
    for (const [r, cols] of Object.entries(data.cells)) {
      for (const [c, v] of Object.entries(cols)) {
        const res = data.table[r]?.[c];
        if (res) perResult[res] = (perResult[res] ?? 0) + v.count;
      }
    }
  }

  return (
    <>
      <PageHeader title={tx("Rating matrices")}
        subtitle={tx("How many items sit in each cell of a rating table; a click lists them")} />
      <Group mb="md" align="flex-end" justify="space-between">
        <Group align="flex-end">
          <Select label={tx("Matrix")} w={340} allowDeselect={false} value={`${head.type}/${head.field}`} onChange={choose}
            data={listed.map((m) => ({ value: `${m.type}/${m.field}`, label: `${tm(m.type_label)}: ${tm(m.label)}` }))} data-testid="matrix-select" />
          {head.after && (
            <SegmentedControl size="sm" value={view} onChange={(v) => setView(v as "before" | "after")}
              data={[{ value: "before", label: tx("Initial") }, { value: "after", label: tx("After treatment") }]} data-testid="matrix-view" />
          )}
        </Group>
        <Switch label={tx("Include obsolete items")} checked={obsolete} onChange={(e) => setObsolete(e.currentTarget.checked)} data-testid="matrix-obsolete" />
      </Group>
      {data && (
        <>
          <SimpleGrid cols={{ base: 1, lg: 3 }} spacing="md">
            <Card withBorder style={{ gridColumn: "span 2" }}>
              <Text fw={600} mb={4}>{tm(data.label)}</Text>
              {model.field(data.type, data.field)?.help && (
                <Alert variant="light" color="yellow" icon={<IconInfoCircle size={16} />} py={6} mb="sm" data-testid="matrix-help">
                  {model.field(data.type, data.field)?.help}
                </Alert>
              )}
              <MatrixGrid field={data.field} rows={data.rows} cols={data.cols} results={data.results} table={data.table} counts={data.cells}
                onCell={open} />
            </Card>
            <Stack>
              <Card withBorder data-testid="matrix-summary">
                <Text size="xs" tt="uppercase" fw={600} c="dimmed" mb={6}>{tx("Items per rating")}</Text>
                <Stack gap={6}>
                  {[...data.results].reverse().map((r) => (
                    <Group key={r.key} justify="space-between">
                      <Badge color={r.color ?? "gray"} variant="light">{tm(r.label)}</Badge>
                      <Text fw={600} data-testid={`matrix-total-${r.key}`}>{perResult[r.key] ?? 0}</Text>
                    </Group>
                  ))}
                  <Group justify="space-between" mt={4}>
                    <Text size="sm" c="dimmed">{tx("Not rated")}</Text>
                    <Text fw={600} data-testid="matrix-unrated">{data.unrated}</Text>
                  </Group>
                </Stack>
              </Card>
              {data.unrated > 0 && (
                <Alert variant="light" color="gray" icon={<IconInfoCircle size={16} />}>
                  {tx("{n} items are not rated: one of {rows} and {cols} is empty.", { n: data.unrated, rows: tm(data.rows.label), cols: tm(data.cols.label) })}
                </Alert>
              )}
              {data.stale > 0 && (
                <Alert variant="light" color="yellow" icon={<IconInfoCircle size={16} />} data-testid="matrix-stale">
                  {tx("{n} items carry a rating that differs from the current table. It is refreshed when the item is saved.", { n: data.stale })}
                </Alert>
              )}
            </Stack>
          </SimpleGrid>
        </>
      )}
    </>
  );
}
