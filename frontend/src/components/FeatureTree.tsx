import { Badge, Checkbox, Group, Radio, Text } from "@mantine/core";
import type { FeatureNode } from "@/api/types";
import { tx } from "@/lib/i18n";

/** The feature model as a tree of checkboxes (radio buttons inside an alternative group) — shared by the
 *  configurator of the Variants page and the free selection of the evidence page. */

export function removeTree(node: FeatureNode, set: Set<string>) {
  set.delete(node.code);
  node.children.forEach((c) => removeTree(c, set));
}

/** The selection after switching one feature on or off; choosing one of an alternative group drops its siblings. */
export function toggleFeature(selected: Set<string>, node: FeatureNode, parent: FeatureNode | null, on: boolean): string[] {
  const next = new Set(selected);
  if (on) {
    next.add(node.code);
    if (parent?.group === "alternative") parent.children.forEach((c) => c.code !== node.code && removeTree(c, next));
  } else {
    removeTree(node, next);
  }
  return [...next];
}

export function FeatureRow({ node, parent, depth, selected, onToggle }: {
  node: FeatureNode; parent: FeatureNode | null; depth: number; selected: Set<string>;
  onToggle: (n: FeatureNode, p: FeatureNode | null, on: boolean) => void;
}) {
  const checked = selected.has(node.code);
  const label = (
    <Group gap={6} wrap="nowrap">
      <Text size="sm" className="mono" fw={600}>{node.code}</Text>
      <Text size="sm">{node.title}</Text>
      {node.kind === "mandatory" && <Badge size="xs" variant="outline">{tx("mandatory")}</Badge>}
      {node.group !== "none" && <Badge size="xs" color="grape" variant="light">{node.group === "alternative" ? tx("choose one") : tx("choose ≥1")}</Badge>}
      {node.obsolete && <Badge size="xs" color="gray">{tx("obsolete")}</Badge>}
    </Group>
  );
  return (
    <div style={{ marginLeft: depth * 18, marginTop: 4 }}>
      {parent?.group === "alternative" ? (
        <Radio label={label} checked={checked} onChange={() => onToggle(node, parent, true)} disabled={node.obsolete} data-testid={`feature-${node.code}`} />
      ) : (
        <Checkbox label={label} checked={checked} onChange={(e) => onToggle(node, parent, e.currentTarget.checked)} disabled={node.obsolete} data-testid={`feature-${node.code}`} />
      )}
      {node.children.map((c) => <FeatureRow key={c.code} node={c} parent={node} depth={depth + 1} selected={selected} onToggle={onToggle} />)}
    </div>
  );
}
