import { useMemo, useState } from "react";
import { ActionIcon, Badge, Button, Card, Grid, Group, SegmentedControl, Select, Stack, Text, Tooltip } from "@mantine/core";
import { IconBulb, IconChevronDown, IconChevronRight, IconCopyPlus, IconPlus, IconSwitchHorizontal } from "@tabler/icons-react";
import { Link, useSearchParams } from "react-router-dom";
import { useFeatureModel, useItems, useMaturity, useTree } from "@/api/hooks";
import type { MaturityRow, TreeNode } from "@/api/types";
import { ItemLink, MaturityDot, RedactedItem, StateBadge } from "@/components/badges";
import { PageHeader } from "@/components/PageHeader";
import { useProjectCtx } from "./ProjectLayout";
import { BomView } from "./BomView";
import { ItemFormModal } from "./ItemFormModal";
import { DeriveDialog } from "./DeriveDialog";
import { DeriveStructureDialog } from "./DeriveStructureDialog";
import { api } from "@/api/client";
import { useQuery } from "@tanstack/react-query";
import { childTypes, lineLinkType } from "@/lib/structure";
import { tm, tx } from "@/lib/i18n";

const REUSE_COLORS: Record<string, string> = { new: "red", modified: "orange", reused: "green", standard: "teal", purchased: "blue" };

/** Product / system structure (decomposition) with reuse strategy, maturity and a variant filter. */
export function StructurePage() {
  const { key, model, can } = useProjectCtx();
  const [params, setParams] = useSearchParams();
  const [deriving, setDeriving] = useState(false);
  const [derivingStructure, setDerivingStructure] = useState(false);
  const [addUnder, setAddUnder] = useState<TreeNode | null>(null);  // "+" on a node: a new item below it
  // several structures over the same items (docs/12): the switch is offered only when the model defines more than one
  const views = model.config.semantics.bom_views ?? [];
  const sview = views.length > 1 ? (views.find((v) => v.key === params.get("sview")) ?? views[0]).key : undefined;
  const elementTypes = model.config.semantics.element_types.filter((t) => model.type(t));
  // with views, the root of another structure may be an item of a type of its own: any type with a product level
  const rootTypes = sview ? model.config.item_types.filter((t) => t.fields.some((f) => f.key === "level" && f.options?.some((o) => o.key === "product"))).map((t) => t.key) : [];
  const found = useItems(key, { type: [...new Set([...elementTypes, ...rootTypes])], limit: 200, fields: { level: "product" } }).data?.items ?? [];
  // the roots of the active view: items of a type its link types start at, those the view alone starts at first (the
  // manufacturing root before an engineering element that may also carry manufacturing lines)
  const startsAt = (viewKey: string | undefined, type: string) => {
    const links = model.config.link_types.filter((l) => views.find((v) => v.key === viewKey)?.links.includes(l.key));
    return links.some((l) => l.sources.includes("*") || l.sources.includes(type));
  };
  const own = (viewKey: string | undefined, type: string) => startsAt(viewKey, type) && !(viewKey !== views[0]?.key && startsAt(views[0]?.key, type));
  const ofView = sview ? found.filter((r) => startsAt(sview, r.type_key)) : found;
  const roots = sview ? [...ofView].sort((a, b) => Number(own(sview, b.type_key)) - Number(own(sview, a.type_key))) : found;
  const root = params.get("root") ?? roots[0]?.key ?? null;
  const features = useFeatureModel(key).data;
  const [variant, setVariant] = useState<string | null>(null);
  const view = params.get("view") ?? "tree";
  const setView = (v: string) => { const p = new URLSearchParams(params); p.set("view", v); if (root) p.set("root", root); setParams(p); };
  const setStructureView = (v: string) => {
    const p = new URLSearchParams(params);
    p.set("sview", v);
    const current = found.find((r) => r.key === root);
    if (root && (!current || startsAt(v, current.type_key))) p.set("root", root); else p.delete("root");  // a root of the other view: pick that view's own
    setParams(p);
  };
  return (
    <>
      <PageHeader title={tx("Structure")} subtitle={tx("System decomposition (product › system › subsystem › module › component) with reuse and maturity — or as a bill of materials with quantities and effectivity")} />
      <Grid>
        <Grid.Col span={{ base: 12, md: 3 }}>
          <Card withBorder>
            <Stack>
              <SegmentedControl value={view} onChange={setView} fullWidth data-testid="structure-view"
                data={[{ value: "tree", label: tx("Structure") }, { value: "bom", label: tx("BOM") }]} />
              {sview && (
                <SegmentedControl value={sview} onChange={setStructureView} fullWidth data-testid="structure-sview"
                  data={views.map((v) => ({ value: v.key, label: tm(v.label) }))} />
              )}
              <Select label={tx("Root element")} value={root} onChange={(v) => v && setParams({ root: v, view, ...(sview ? { sview } : {}) })}
                data={roots.map((r) => ({ value: r.key, label: `${r.key} — ${r.title}` }))} searchable data-testid="structure-root" />
              {can("contributor") && (!!model.config.derivation_rules?.length || !!model.config.derivation_model) && root && (
                <Button variant="light" leftSection={<IconBulb size={16} />} onClick={() => setDeriving(true)} data-testid="structure-derive">{tx("Derive…")}</Button>
              )}
              {sview && root && (
                <Button variant="light" component={Link} leftSection={<IconSwitchHorizontal size={16} />} data-testid="structure-compare"
                  to={`/p/${key}/structure-compare?${new URLSearchParams({ left: root, left_view: sview, right_view: views.find((v) => v.key !== sview)?.key ?? sview })}`}>{tx("Compare structures…")}</Button>
              )}
              {sview && can("contributor") && root && (
                <Button variant="light" leftSection={<IconCopyPlus size={16} />} onClick={() => setDerivingStructure(true)} data-testid="structure-derive-structure">{tx("Derive structure…")}</Button>
              )}
              <Select label={tx("Variant filter")} placeholder={tx("150% — all variants")} clearable value={variant} onChange={setVariant}
                data={(features?.variants ?? []).map((v) => ({ value: v.key, label: `${v.key} — ${v.title}` }))} data-testid="structure-variant" />
              <Stack gap={4}>
                <Text size="xs" c="dimmed">{tx("Maturity (per element)")}</Text>
                <Text size="xs">{tx("● specified · realised · verified · validated")}</Text>
                <Text size="xs" c="dimmed">{tx("Reuse strategy")}</Text>
                <Group gap={4}>{Object.entries(REUSE_COLORS).map(([k, c]) => <Badge key={k} size="xs" color={c} variant="light">{k}</Badge>)}</Group>
              </Stack>
            </Stack>
          </Card>
        </Grid.Col>
        <Grid.Col span={{ base: 12, md: 9 }}>
          <Card withBorder>
            {!root ? <Text c="dimmed">{tx("No product-level element yet. Create a system element with level “product”.")}</Text>
              : view === "bom" ? <BomView rootKey={root} view={sview} /> : <StructureTree rootKey={root} variant={variant} view={sview} onAdd={can("contributor") ? setAddUnder : undefined} />}
          </Card>
        </Grid.Col>
      </Grid>
      {addUnder && (
        <ItemFormModal opened onClose={() => setAddUnder(null)} parent={addUnder.key} view={sview}
          types={childTypes(model, addUnder.type_key, sview)} navigateOnCreate={false}
          defaultType={childTypes(model, addUnder.type_key, sview).length === 1 ? childTypes(model, addUnder.type_key, sview)[0] : undefined} />
      )}
      {derivingStructure && root && sview && (
        <DeriveStructureDialog rootKey={root} sourceView={sview} views={views} onClose={() => setDerivingStructure(false)} />
      )}
      {deriving && root && (
        <DeriveDialog onClose={() => setDeriving(false)} scope={{ root }}
          scopeText={tx("Scope: {root} and everything below it in the structure", { root })} />
      )}
    </>
  );
}

export function StructureTree({ rootKey, variant, view, onAdd }: {
  rootKey: string; variant?: string | null; view?: string; onAdd?: (node: TreeNode) => void;
}) {
  const { key } = useProjectCtx();
  const tree = useTree(key, rootKey, false, view ?? null).data;
  const maturity = useMaturity(key, variant).data ?? [];
  const resolved = useQuery<{ excluded: { key: string }[]; excluded_link_ids: string[] }>({
    queryKey: ["p", key, "resolve-variant", variant],
    queryFn: () => api.get(`/projects/${key}/variants/${variant}/resolve`),
    enabled: !!variant,
  }).data;
  const byKey = useMemo(() => new Map(maturity.map((m) => [m.key, m])), [maturity]);
  const hidden = useMemo(() => new Set([...(resolved?.excluded.map((e) => e.key) ?? [])]), [resolved]);
  const hiddenLinks = useMemo(() => new Set(resolved?.excluded_link_ids ?? []), [resolved]);
  if (!tree) return null;
  return <Node node={tree} depth={0} maturity={byKey} hidden={variant ? hidden : new Set()} hiddenLinks={variant ? hiddenLinks : new Set()} view={view} onAdd={onAdd} />;
}

function Node({ node, depth, maturity, hidden, hiddenLinks, view, onAdd }: {
  node: TreeNode; depth: number; maturity: Map<string, MaturityRow>; hidden: Set<string>; hiddenLinks: Set<string>;
  view?: string; onAdd?: (node: TreeNode) => void;
}) {
  const { model } = useProjectCtx();
  const [open, setOpen] = useState(depth < 3);
  if (node.redacted) {  // a platform module of a project the user cannot read: the place in the structure, nothing of the item
    return (
      <Group className="tree-row" gap="xs" wrap="nowrap" style={{ paddingLeft: depth * 20 }} data-testid="tree-redacted">
        <span style={{ width: 28 }} />
        <RedactedItem project={node.project ?? ""} />
        {node.link?.attributes?.quantity ? <Text size="xs" c="dimmed">× {String(node.link.attributes.quantity)}</Text> : null}
      </Group>
    );
  }
  const m = maturity.get(node.key);
  const level = node.fields.level as string | undefined;
  const reuse = node.fields.reuse_strategy as string | undefined;
  // "+" offers a new item below the node when the model lets this type contain something in this structure, and
  // the node may change (a frozen element only where the line is metadata of the view)
  const addable = !!onAdd && childTypes(model, node.type_key, view).length > 0
    && (!node.lifecycle.frozen || childTypes(model, node.type_key, view).some((t) => lineLinkType(model, node.type_key, t, view)?.editable_on_frozen_source));
  const kids = node.children.filter((c) => !hidden.has(c.key) && !(c.link && hiddenLinks.has(c.link.id)));
  return (
    <div>
      <Group className="tree-row" gap="xs" wrap="nowrap" style={{ paddingLeft: depth * 20 }} data-testid={`tree-${node.key}`}>
        {kids.length ? (
          <ActionIcon size="sm" variant="subtle" onClick={() => setOpen(!open)}>{open ? <IconChevronDown size={14} /> : <IconChevronRight size={14} />}</ActionIcon>
        ) : <span style={{ width: 28 }} />}
        <ItemLink item={node} />
        <Text size="sm" truncate style={{ flex: 1 }}>{node.title}</Text>
        {node.link?.attributes?.quantity ? <Text size="xs" c="dimmed">× {String(node.link.attributes.quantity)}</Text> : null}
        {node.applicability && <Badge size="xs" color="pink" variant="light" className="mono" style={{ textTransform: "none" }}>{node.applicability}</Badge>}
        {level && <Badge size="xs" variant="outline" color="gray">{level}</Badge>}
        {reuse && <Badge size="xs" variant="light" color={REUSE_COLORS[reuse] ?? "gray"}>{reuse}</Badge>}
        <StateBadge item={node} size="xs" />
        {addable && (
          <Tooltip label={tx("Add an item below")}>
            <ActionIcon size="sm" variant="subtle" onClick={() => onAdd?.(node)} aria-label={tx("Add an item below")} data-testid={`tree-add-${node.key}`}><IconPlus size={14} /></ActionIcon>
          </Tooltip>
        )}
        {m && (
          <Group gap={2} wrap="nowrap">
            <MaturityDot value={m.specified} label={tx("Specified")} />
            <MaturityDot value={m.realised} label={tx("Realised")} />
            <MaturityDot value={m.verified} label={tx("Verified")} />
            <MaturityDot value={m.validated} label={tx("Validated")} />
          </Group>
        )}
      </Group>
      {open && kids.map((c) => <Node key={`${c.id}-${c.link?.id}`} node={c} depth={depth + 1} maturity={maturity} hidden={hidden} hiddenLinks={hiddenLinks} view={view} onAdd={onAdd} />)}
    </div>
  );
}
