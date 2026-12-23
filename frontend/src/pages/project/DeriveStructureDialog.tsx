import { useState } from "react";
import { Alert, Badge, Button, Group, Modal, SegmentedControl, Select, Stack, Table, Text, TextInput } from "@mantine/core";
import { IconAlertTriangle, IconCheck } from "@tabler/icons-react";
import { useNavigate } from "react-router-dom";
import { api } from "@/api/client";
import { useProjectMutation } from "@/api/hooks";
import type { BomViewDef, DeriveStructureResult } from "@/api/types";
import { tm, tx } from "@/lib/i18n";
import { useProjectCtx } from "./ProjectLayout";

/** Derive a structure by reference (docs/12): a new root and lines over the *same* items, in another view. "Copy" keeps
 *  the hierarchy, "flat" puts every leaf item with its total quantity below the new root. The preview writes nothing;
 *  applying creates the root and its lines or, when there is a problem, nothing. */
export function DeriveStructureDialog({ rootKey, sourceView, views, onClose }: {
  rootKey: string; sourceView: string; views: BomViewDef[]; onClose: () => void;
}) {
  const { key, model } = useProjectCtx();
  const navigate = useNavigate();
  const targets = views.filter((v) => v.key !== sourceView);
  const [target, setTarget] = useState<string>(targets[0]?.key ?? sourceView);
  const [mode, setMode] = useState<"copy" | "flat">("flat");
  const [title, setTitle] = useState("");
  const [rootType, setRootType] = useState<string | null>(null);
  const [through, setThrough] = useState<string | null>(null);  // map the items through a link (serial unit -> catalogue item)
  const [direction, setDirection] = useState<"out" | "in">("out");
  const [preview, setPreview] = useState<DeriveStructureResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  // the root types: the item types the link types of the target view start at
  const targetLinks = views.find((v) => v.key === target)?.links ?? [];
  const sources = new Set(model.config.link_types.filter((l) => targetLinks.includes(l.key)).flatMap((l) => l.sources));
  // the types of the other view's own roots come first (manufacturing assembly for the manufacturing view): the types
  // the source view's lines start at as well are offered after them
  const sourceSources = new Set(model.config.link_types.filter((l) => (views.find((v) => v.key === sourceView)?.links ?? []).includes(l.key)).flatMap((l) => l.sources));
  const shared = (k: string) => sourceSources.has("*") || sourceSources.has(k);
  const types = model.config.item_types.filter((t) => sources.has("*") || sources.has(t.key))
    .sort((a, b) => Number(shared(a.key)) - Number(shared(b.key)));
  const type = rootType && types.some((t) => t.key === rootType) ? rootType : types[0]?.key ?? null;
  const fields = type && model.type(type)?.fields.some((f) => f.key === "level" && f.options?.some((o) => o.key === "product")) ? { level: "product" } : {};
  const body = (dry_run: boolean) => ({ target_view: target, source_view: sourceView, mode, dry_run, root: { type, title: title.trim(), fields },
    ...(through ? { map_through: { link: through, direction } } : {}) });
  const linkTypes = model.config.link_types.filter((l) => !l.structural).map((l) => ({ value: l.key, label: tm(l.label) }));
  const reset = () => { setPreview(null); setError(null); };

  const run = useProjectMutation(key, (dry: boolean) => api.post<DeriveStructureResult>(`/projects/${key}/items/${rootKey}/derive-structure`, body(dry)), {
    success: (r) => r.dry_run ? "" : tx("Derived {key}: {n} lines over the same items", { key: r.root.key ?? "", n: r.counts.lines }),
    onSuccess: (r) => {
      setPreview(r); setError(null);
      if (!r.dry_run && r.root.key) { onClose(); navigate(`/p/${key}/structure?${new URLSearchParams({ root: r.root.key, sview: r.target_view, view: "bom" })}`); }
    },
    silentError: true,
  });
  const failed = run.error?.full ?? run.error?.message ?? error;
  const ready = !!type && !!title.trim() && targets.length > 0;
  const blocked = !!preview && preview.problems.length > 0;
  return (
    <Modal opened onClose={onClose} size="xl" title={tx("Derive structure from {key}", { key: rootKey })} data-testid="derive-structure">
      <Stack>
        <Text size="xs" c="dimmed">{tx("A new root and new lines over the same items: nothing is copied. Then reorganise the new structure — move lines below stations, change quantities.")}</Text>
        <Group grow align="flex-start">
          <Select label={tx("Target view")} value={target} onChange={(v) => { if (v) { setTarget(v); setRootType(null); reset(); } }}
            data={targets.map((v) => ({ value: v.key, label: tm(v.label) }))} allowDeselect={false} data-testid="derive-structure-view" />
          <Select label={tx("Type of the new root")} value={type} onChange={(v) => { setRootType(v); reset(); }}
            data={types.map((t) => ({ value: t.key, label: tm(t.label) }))} allowDeselect={false} data-testid="derive-structure-type" />
        </Group>
        <TextInput label={tx("Title of the new root")} value={title} onChange={(e) => { setTitle(e.currentTarget.value); reset(); }}
          data-testid="derive-structure-title" />
        <SegmentedControl value={mode} onChange={(v) => { setMode(v as "copy" | "flat"); reset(); }} data-testid="derive-structure-mode"
          data={[{ value: "flat", label: tx("Flat: every leaf item with its total quantity") }, { value: "copy", label: tx("Copy: keep the hierarchy") }]} />
        {linkTypes.length > 0 && (
          <Group grow align="flex-end">
            <Select label={tx("Map through a link")} clearable placeholder={tx("No: the items themselves")} value={through}
              description={tx("Replace each item by the one it is linked to, for example a serial unit by its catalogue item")}
              onChange={(v) => { setThrough(v); reset(); }} data={linkTypes} data-testid="derive-structure-through" />
            {through && (
              <SegmentedControl value={direction} onChange={(v) => { setDirection(v as "out" | "in"); reset(); }} data-testid="derive-structure-direction"
                data={[{ value: "out", label: tx("from the item") }, { value: "in", label: tx("to the item") }]} />
            )}
          </Group>
        )}
        {failed && <Alert color="red" icon={<IconAlertTriangle size={16} />}>{failed}</Alert>}
        {preview && (
          <Stack gap="xs" data-testid="derive-structure-preview">
            <Group gap="xs">
              <Badge color="green" variant="light">{tx("{n} lines", { n: preview.counts.lines })}</Badge>
              <Badge variant="light">{tx("{n} items", { n: preview.counts.items })}</Badge>
              {preview.counts.existing > 0 && <Badge color="teal" variant="light">{tx("{n} already there", { n: preview.counts.existing })}</Badge>}
              {preview.counts.hidden > 0 && <Badge color="gray" variant="light">{tx("{n} lines not shown (no access)", { n: preview.counts.hidden })}</Badge>}
              {preview.counts.foreign > 0 && <Badge color="gray" variant="light">{tx("{n} lines of other projects stay theirs", { n: preview.counts.foreign })}</Badge>}
            </Group>
            {preview.mapping && (
              <Group gap="xs" data-testid="derive-structure-mapping">
                <Badge color="teal" variant="light">{tx("{n} mapped", { n: preview.mapping.mapped })}</Badge>
                {preview.mapping.unmapped > 0 && <Badge color="gray" variant="light" title={preview.mapping.unmapped_items.join(", ")}>{tx("{n} without a target, skipped", { n: preview.mapping.unmapped })}</Badge>}
                {preview.mapping.merged > 0 && <Badge color="blue" variant="light" title={preview.mapping.merged_into.map((m) => `${m.target} ← ${m.sources.join(", ")}`).join("; ")}>{tx("{n} merged", { n: preview.mapping.merged })}</Badge>}
                {preview.mapping.same_as_parent > 0 && <Badge color="gray" variant="light">{tx("{n} the same as the one above, skipped", { n: preview.mapping.same_as_parent })}</Badge>}
                {preview.mapping.ambiguous > 0 && <Badge color="red" variant="light">{tx("{n} with several targets", { n: preview.mapping.ambiguous })}</Badge>}
                {preview.mapping.redacted > 0 && <Badge color="gray" variant="outline">{tx("{n} point outside this project, skipped", { n: preview.mapping.redacted })}</Badge>}
              </Group>
            )}
            {preview.problems.length > 0 && (
              <Alert color="orange" icon={<IconAlertTriangle size={16} />} title={tx("Cannot be derived as it is")}>
                <Stack gap={2}>{preview.problems.map((p) => <Text key={p} size="sm">{p}</Text>)}</Stack>
              </Alert>
            )}
            <Table.ScrollContainer minWidth={500}>
              <Table striped>
                <Table.Thead><Table.Tr><Table.Th>{tx("Below")}</Table.Th><Table.Th>{tx("Item")}</Table.Th><Table.Th ta="right">{tx("Qty")}</Table.Th><Table.Th>{tx("Unit")}</Table.Th></Table.Tr></Table.Thead>
                <Table.Tbody>
                  {preview.preview.map((l, i) => (
                    <Table.Tr key={i}>
                      <Table.Td><Text size="sm" className="mono">{l.parent ?? tx("new root")}</Text></Table.Td>
                      <Table.Td><Text size="sm"><span className="item-key">{l.key}</span> {l.title}</Text></Table.Td>
                      <Table.Td ta="right">{l.quantity ?? ""}</Table.Td><Table.Td>{l.unit ?? ""}</Table.Td>
                    </Table.Tr>
                  ))}
                </Table.Tbody>
              </Table>
            </Table.ScrollContainer>
            {preview.counts.lines > preview.preview.length && <Text size="xs" c="dimmed">{tx("The first {n} lines are shown", { n: preview.preview.length })}</Text>}
          </Stack>
        )}
        <Group justify="flex-end">
          <Button variant="default" onClick={onClose}>{tx("Cancel")}</Button>
          <Button variant="light" disabled={!ready} loading={run.isPending && run.variables === true} onClick={() => run.mutate(true)} data-testid="derive-structure-preview-btn">{tx("Preview")}</Button>
          <Button leftSection={<IconCheck size={16} />} disabled={!ready || !preview || blocked} loading={run.isPending && run.variables === false}
            onClick={() => run.mutate(false)} data-testid="derive-structure-apply">{tx("Derive")}</Button>
        </Group>
      </Stack>
    </Modal>
  );
}
