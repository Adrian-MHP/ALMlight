import { useMemo, useRef, useState } from "react";
import { ActionIcon, Badge, Button, FileButton, Group, NumberInput, Paper, Select, Text, TextInput, Tooltip } from "@mantine/core";
import { IconCamera, IconPlus, IconX } from "@tabler/icons-react";
import { notifications } from "@mantine/notifications";
import { api } from "@/api/client";
import { useItem, useProjectMutation } from "@/api/hooks";
import type { BomRow, ItemDetail } from "@/api/types";
import { childTypes, lineLinkType } from "@/lib/structure";
import { tx } from "@/lib/i18n";
import { ItemFormModal } from "./ItemFormModal";
import { useProjectCtx } from "./ProjectLayout";

/** The add-line row of the BOM, made for a tablet at a workbench: title, type, quantity, unit and find number create the
 *  item and its line in one step; Enter adds it and keeps the cursor in the title for the next line; photos taken or
 *  chosen at the same time are attached to the new item in one step. "More fields…" opens the full form instead. */
export function BomQuickAdd({ rootKey, view, rows }: { rootKey: string; view?: string; rows: BomRow[] }) {
  const { key, model } = useProjectCtx();
  const root = useItem(key, rootKey).data;
  const titleInput = useRef<HTMLInputElement>(null);
  const [parent, setParent] = useState<string>(rootKey);
  const [type, setType] = useState<string | null>(null);
  const [title, setTitle] = useState("");
  const [quantity, setQuantity] = useState<number | string>(1);
  const [unit, setUnit] = useState<string | null>(null);
  const [findNumber, setFindNumber] = useState("");
  const [photos, setPhotos] = useState<File[]>([]);
  const [more, setMore] = useState(false);

  // the elements a line can go under: the root and every line of this project that may contain something
  const parents = useMemo(() => {
    const list = root ? [{ key: root.key, title: root.title, type: root.type_key }] : [];
    for (const r of rows) if (!r.redacted && r.project === key && !list.some((p) => p.key === r.key)) list.push({ key: r.key, title: r.title, type: r.type });
    return list.filter((p) => childTypes(model, p.type, view).length > 0);
  }, [root, rows, key, model, view]);
  const parentType = parents.find((p) => p.key === parent)?.type;
  const types = childTypes(model, parentType, view);
  const chosen = type && types.includes(type) ? type : (types[0] ?? null);
  const lineType = lineLinkType(model, parentType, chosen, view);
  const unitAttr = lineType?.attributes.find((a) => a.key === "unit");
  const hasField = (k: string) => !!lineType?.attributes.some((a) => a.key === k);

  const add = useProjectMutation(key, async () => {
    const attrs: Record<string, unknown> = {};
    if (hasField("quantity") && quantity !== "" && quantity !== null) attrs.quantity = Number(quantity);
    if (hasField("unit") && unit) attrs.unit = unit;
    if (hasField("find_number") && findNumber.trim()) attrs.find_number = findNumber.trim();
    const created = await api.post<ItemDetail>(`/projects/${key}/items`, {
      type: chosen, title: title.trim(), parent, view: view || undefined, parent_attributes: attrs,
    });
    if (photos.length) {
      const form = new FormData();
      photos.forEach((f) => form.append("files", f));
      try {
        await api.upload(`/projects/${key}/items/${created.key}/attachments`, form);
      } catch (e) {  // the line exists; only the photos did not arrive
        notifications.show({ color: "orange", title: tx("Photos not attached"), message: tx("{key} was added, but its photos could not be attached: {error}", { key: created.key, error: (e as Error).message }) });
      }
    }
    return created;
  }, {
    success: (r) => tx("Added {key} to the structure", { key: r.key }),
    onSuccess: () => {
      setTitle(""); setFindNumber(""); setPhotos([]); setQuantity(1);
      titleInput.current?.focus();  // the next line
    },
  });
  const ready = !!chosen && !!title.trim() && !add.isPending;
  const submit = () => { if (ready) add.mutate(undefined); };

  if (parents.length === 0) return null;
  return (
    <Paper withBorder p="xs" data-testid="bom-quick-add">
      <Group gap="xs" align="flex-end" wrap="wrap">
        <Select size="xs" label={tx("Under")} w={190} searchable value={parent} onChange={(v) => v && setParent(v)} allowDeselect={false}
          data={parents.map((p) => ({ value: p.key, label: `${p.key} — ${p.title}` }))} data-testid="quick-parent" />
        <Select size="xs" label={tx("Type")} w={150} value={chosen} onChange={setType} allowDeselect={false}
          data={types.map((t) => ({ value: t, label: model.typeLabel(t) }))} data-testid="quick-type" />
        <TextInput size="xs" label={tx("Title")} placeholder={tx("e.g. Water pump")} w={220} ref={titleInput} value={title} data-autofocus
          onChange={(e) => setTitle(e.currentTarget.value)} onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); submit(); } }}
          data-testid="quick-title" />
        {hasField("quantity") && (
          <NumberInput size="xs" label={tx("Qty")} w={80} min={0} value={quantity} onChange={setQuantity}
            onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); submit(); } }} data-testid="quick-qty" />
        )}
        {unitAttr && (
          <Select size="xs" label={tx("Unit")} w={90} clearable value={unit} onChange={setUnit}
            data={unitAttr.options.map((o) => ({ value: o.key, label: o.label }))} data-testid="quick-unit" />
        )}
        {hasField("find_number") && (
          <TextInput size="xs" label={tx("Find no.")} w={90} value={findNumber} onChange={(e) => setFindNumber(e.currentTarget.value)}
            onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); submit(); } }} data-testid="quick-find" />
        )}
        <FileButton onChange={(f) => setPhotos((p) => [...p, ...f])} accept="image/*" capture="environment" multiple>
          {(props) => (
            <Tooltip label={tx("Take photos or choose images")}>
              <Button {...props} size="xs" variant="default" leftSection={<IconCamera size={14} />} data-testid="quick-photos">
                {photos.length ? tx("{n} photos", { n: photos.length }) : tx("Photos")}
              </Button>
            </Tooltip>
          )}
        </FileButton>
        {photos.length > 0 && (
          <Badge variant="light" rightSection={<ActionIcon size="xs" variant="transparent" onClick={() => setPhotos([])} aria-label={tx("Remove")}><IconX size={10} /></ActionIcon>}>
            {photos.map((f) => f.name).join(", ").slice(0, 40)}
          </Badge>
        )}
        <Button size="xs" leftSection={<IconPlus size={14} />} onClick={submit} loading={add.isPending} disabled={!ready} data-testid="quick-add">{tx("Add line")}</Button>
        <Button size="xs" variant="subtle" onClick={() => setMore(true)} disabled={!chosen} data-testid="quick-more">{tx("More fields…")}</Button>
      </Group>
      <Text size="xs" c="dimmed" mt={4}>{tx("Enter adds the line and keeps the cursor here for the next one.")}</Text>
      {more && (
        <ItemFormModal opened onClose={() => setMore(false)} parent={parent} view={view} defaultType={chosen ?? undefined}
          types={types} navigateOnCreate={false} onSaved={() => { setTitle(""); setFindNumber(""); }} />
      )}
    </Paper>
  );
}
