import { useState } from "react";
import { IconAlertTriangle, IconUser } from "@tabler/icons-react";
import { Alert, Avatar, Badge, Card, Group, SimpleGrid, Stack, Table, Text, Tooltip } from "@mantine/core";
import { Link } from "react-router-dom";
import { useShelf } from "@/api/hooks";
import type { ShelfCell, ShelfFunction, ShelfStatus } from "@/api/types";
import { complianceCount, FunctionalDisabled, OFFERING_STYLE, SHELF_STATUS } from "@/components/functional";
import { PageHeader } from "@/components/PageHeader";
import type { Model } from "@/lib/model";
import { tm, tx } from "@/lib/i18n";
import { useProjectCtx } from "./ProjectLayout";

const SHELF_STATUS_COLOR: Record<string, string> = { concept: "gray", in_development: "blue", verified: "teal", pre_certified: "green" };

/** The label of an offering value (standard, option, premium …) from the shelf link's attribute in the model. */
function offeringLabel(model: Model, value: string | null): string {
  if (!value) return "";
  const sem = model.config.semantics;
  const attr = model.link(sem.shelf_link ?? "offered_on")?.attributes.find((a) => a.key === (sem.shelf_offering_attribute ?? "offering"));
  const option = attr?.options?.find((o) => o.key === value);
  return option ? option.label : (tm(value.charAt(0).toUpperCase() + value.slice(1)) ?? value);
}

/** The shelf: function building blocks against the features they are offered on, with the readiness of the evidence. */
export function ShelfPage() {
  const { key, model } = useProjectCtx();
  const { data } = useShelf(key);
  const [highlight, setHighlight] = useState<ShelfStatus | null>(null);
  if (!data) return null;
  if (!data.enabled) {
    return (
      <FunctionalDisabled title={tx("Shelf")} subtitle={tx("Which function building blocks we offer on which platform, and where the evidence is already in place")}>
        {tx("This project's information model has no shelf link (a function offered on a feature).")}
      </FunctionalDisabled>
    );
  }
  const columns = data.columns ?? [], functions = data.functions ?? [], s = data.summary!;
  const offerings = [...new Set(functions.flatMap((f) => Object.values(f.cells).map((c) => c.offering).filter((o): o is string => !!o)))];
  const rank = (o: string) => { const i = Object.keys(OFFERING_STYLE).indexOf(o); return i < 0 ? 99 : i; };
  offerings.sort((a, b) => rank(a) - rank(b));
  return (
    <>
      <PageHeader title={tx("Shelf")} subtitle={tx("Which function building blocks we offer on which platform, and where the evidence is already in place")} />

      {(s.invalid_configurations ?? 0) > 0 && (
        <Alert color="orange" mb="md" icon={<IconAlertTriangle size={16} />} data-testid="shelf-invalid">
          {tx("{n} of the {variants} stored configurations violate the feature model; they are counted in the cells all the same.", { n: s.invalid_configurations, variants: s.variants })}
        </Alert>
      )}
      <Card withBorder mb="md" data-testid="shelf-legend">
        <SimpleGrid cols={{ base: 1, md: 2 }} spacing="lg">
          <div>
            <Text size="xs" tt="uppercase" fw={700} c="dimmed" mb={6}>{tx("How to read a cell")}</Text>
            <Text size="sm" mb={6}>
              {tx("Each row is a function building block, each column a platform or option. The badge says how the function is offered there; the colour, the mark and the figure say how far its evidence is in place.")}
            </Text>
            <Group gap="sm" wrap="wrap" mb={4}>
              <Text size="xs" c="dimmed">{tx("Offered as")}</Text>
              {offerings.map((o) => (
                <Badge key={o} size="sm" color={OFFERING_STYLE[o]?.color ?? "gray"} variant={OFFERING_STYLE[o]?.variant ?? "light"} data-testid={`legend-offering-${o}`}>{offeringLabel(model, o)}</Badge>
              ))}
              <Text size="xs" c="dimmed">· {tx("an empty cell means not offered")}</Text>
            </Group>
            <Text size="xs" c="dimmed" mt={6}>
              {tx("2/3 = in 2 of the 3 stored configurations that contain the column's feature, all evidence for the function is in place.")}
            </Text>
          </div>
          <div>
            <Text size="xs" tt="uppercase" fw={700} c="dimmed" mb={6}>{tx("Evidence in the cell — click to highlight")}</Text>
            <Stack gap={6}>
              {(["available", "partial", "missing", "none"] as const).map((st) => {
                const m = SHELF_STATUS[st];
                return (
                  <Group key={st} gap="xs" wrap="nowrap" className="clickable" onClick={() => setHighlight(highlight === st ? null : st)} data-testid={`legend-status-${st}`}
                    style={{ outline: highlight === st ? "2px solid var(--mantine-primary-color-filled)" : undefined, borderRadius: 4, padding: "1px 4px" }}>
                    <span className={`shelf-swatch s-${st}`}><m.icon size={14} /></span>
                    <Text size="sm" fw={600} w={170}>{m.label}</Text>
                    <Text size="xs" c="dimmed" style={{ flex: 1 }}>{m.hint}</Text>
                    <Badge size="sm" variant="light" color={m.color} data-testid={`shelf-count-${st}`}>{s[st]}</Badge>
                  </Group>
                );
              })}
            </Stack>
          </div>
        </SimpleGrid>
      </Card>

      <Card withBorder padding={0}>
        <Table.ScrollContainer minWidth={1000}>
          <Table className="shelf-matrix" data-testid="shelf-matrix" verticalSpacing={6} highlightOnHover={false}>
            <Table.Thead>
              <Table.Tr>
                <Table.Th w={270}>{tx("Function building block")}</Table.Th>
                <Table.Th w={44} ta="center"><Tooltip label={tx("Owner")}><IconUser size={15} style={{ verticalAlign: "middle" }} /></Tooltip></Table.Th>
                <Table.Th w={118}>
                  <Tooltip label={tx("Maintained by hand on the function")}><span>{tx("Shelf status")}</span></Tooltip>
                </Table.Th>
                <Table.Th w={150}>
                  <Tooltip label={tx("Computed from the evidence of all offered cells")}><span>{tx("Evidence status")}</span></Tooltip>
                </Table.Th>
                {columns.map((c) => (
                  <Table.Th key={c.code} ta="center" data-testid={`shelf-col-${c.code}`}>
                    <Tooltip label={c.title}>
                      <Stack gap={0} align="center">
                        <Text fw={700} size="sm" tt="none" className="mono" c="var(--mantine-color-text)">{c.code}</Text>
                        <Text size="10px" tt="none" lineClamp={2} lh={1.2} fw={400} maw={104}>{c.title}</Text>
                      </Stack>
                    </Tooltip>
                  </Table.Th>
                ))}
              </Table.Tr>
            </Table.Thead>
            <Table.Tbody>
              {functions.map((f) => <FunctionRow key={f.key} fn={f} codes={columns.map((c) => c.code)} highlight={highlight} model={model} />)}
            </Table.Tbody>
          </Table>
        </Table.ScrollContainer>
      </Card>
      <Text size="xs" c="dimmed" mt="xs" data-testid="shelf-summary">
        {tx("{functions} function building blocks · {features} features · {offered} offered cells · {variants} stored configurations", { functions: s.functions, features: s.features, offered: s.offered, variants: s.variants })}
      </Text>
    </>
  );
}

function FunctionRow({ fn, codes, highlight, model }: { fn: ShelfFunction; codes: string[]; highlight: ShelfStatus | null; model: Model }) {
  const { key } = useProjectCtx();
  const overall = SHELF_STATUS[fn.evidence_status];
  return (
    <Table.Tr data-testid={`shelf-row-${fn.key}`}>
      <Table.Td>
        <Link to={`/p/${key}/items/${fn.key}`} style={{ color: "inherit", fontWeight: 600, fontSize: 14, textDecoration: "none" }} data-testid={`shelf-fn-${fn.key}`}>{fn.title}</Link>
        <Group gap={6} mt={2}>
          <Text size="xs" className="item-key" c="dimmed">{fn.key}</Text>
          {fn.kind_label && <Badge size="xs" variant="outline" color="gray" style={{ textTransform: "none" }} data-testid={`shelf-kind-${fn.key}`}>{tm(fn.kind_label)}</Badge>}
          {fn.compliance_requirements > 0 && <Text size="xs" c="dimmed">{complianceCount(fn.compliance_requirements)}</Text>}
        </Group>
      </Table.Td>
      <Table.Td ta="center">
        {fn.owner && <Tooltip label={fn.owner.display_name}><Avatar size={24} radius="xl" color="petrol" mx="auto" data-testid={`shelf-owner-${fn.key}`}>{fn.owner.display_name.slice(0, 2).toUpperCase()}</Avatar></Tooltip>}
      </Table.Td>
      <Table.Td>
        {fn.shelf_status && <Badge size="sm" variant="light" color={SHELF_STATUS_COLOR[fn.shelf_status] ?? "gray"} data-testid={`shelf-status-${fn.key}`} data-value={fn.shelf_status}>{tm(fn.shelf_status_label)}</Badge>}
      </Table.Td>
      <Table.Td>
        <Tooltip label={overall.hint} multiline maw={280}>
          <Badge size="xs" variant="light" color={overall.color} leftSection={<overall.icon size={10} />} data-testid={`shelf-evidence-${fn.key}`} data-status={fn.evidence_status}>{overall.label}</Badge>
        </Tooltip>
      </Table.Td>
      {codes.map((code) => <Cell key={code} fn={fn} code={code} cell={fn.cells[code]} highlight={highlight} model={model} />)}
    </Table.Tr>
  );
}

function Cell({ fn, code, cell, highlight, model }: { fn: ShelfFunction; code: string; cell: ShelfCell | undefined; highlight: ShelfStatus | null; model: Model }) {
  if (!cell || !cell.offered) {
    return <Table.Td className="shelf-cell s-empty" data-testid={`shelf-cell-${fn.key}-${code}`} data-offered="false" data-status="none" aria-label={tx("not offered")}><span className="shelf-empty">·</span></Table.Td>;
  }
  const m = SHELF_STATUS[cell.status];
  const style = OFFERING_STYLE[cell.offering ?? ""] ?? { color: "gray", variant: "light" as const };
  const label = offeringLabel(model, cell.offering);
  const dim = highlight !== null && highlight !== cell.status;
  const tip = cell.configurations === 0
    ? tx("{offering} on {code}. No stored configuration contains {code}.", { offering: label, code })
    : tx("{offering} on {code}. Evidence for {title} is complete in {evidenced} of {configurations} stored configuration(s) with {code}.", { offering: label, code, title: fn.title, evidenced: cell.evidenced, configurations: cell.configurations });
  return (
    <Table.Td className={`shelf-cell s-${cell.status}`} style={{ opacity: dim ? 0.28 : 1 }}
      data-testid={`shelf-cell-${fn.key}-${code}`} data-offered="true" data-offering={cell.offering ?? ""} data-status={cell.status} data-evidenced={cell.evidenced} data-configurations={cell.configurations}>
      <Tooltip label={tip} multiline maw={300}>
        <Stack gap={3} align="center">
          <Badge size="xs" color={style.color} variant={style.variant} data-testid={`shelf-offering-${fn.key}-${code}`}>{label}</Badge>
          <Group gap={3} wrap="nowrap">
            <m.icon size={14} />
            <Text size="xs" fw={700} data-testid={`shelf-figure-${fn.key}-${code}`}>{cell.evidenced}/{cell.configurations}</Text>
          </Group>
        </Stack>
      </Tooltip>
    </Table.Td>
  );
}
