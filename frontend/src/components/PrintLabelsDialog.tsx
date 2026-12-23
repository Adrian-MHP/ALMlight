import { useState } from "react";
import { Alert, Button, Group, Modal, MultiSelect, Select, Stack, Text } from "@mantine/core";
import { IconPrinter } from "@tabler/icons-react";
import { downloadUrl, fileNameOf } from "@/api/client";
import { useProjectCtx } from "@/pages/project/ProjectLayout";
import { locale, tx } from "@/lib/i18n";

/** What to print: keys of items, the item list's filter (its whole result), or a structure from its root. */
export interface LabelSource {
  keys?: string[];
  query?: { q?: string; conditions?: unknown[]; types?: string[]; ql?: string };
  bom_root?: string;
  view?: string;
}

const MAX_FIELDS = 3; // the server's limit for the extra lines of a label
const PRINTABLE = ["string", "integer", "number", "boolean", "date", "enum", "multienum", "tags", "url"];
const STORE = "ariadne.labels.layout";

const layouts = () => [
  { value: "a4_3x8", label: tx("A4 sheet, 3 x 8 labels (63.5 x 33.9 mm)") },
  { value: "a4_2x5", label: tx("A4 sheet, 2 x 5 labels (99.1 x 57 mm)") },
  { value: "roll_62mm", label: tx("Roll, one label per page (62 x 29 mm)") },
  { value: "25x50", label: tx("Roll, one label per page (50 x 25 mm)") },
];

function storedLayout(): string {
  try { const v = localStorage.getItem(STORE); if (v && layouts().some((l) => l.value === v)) return v; } catch { /* storage blocked */ }
  return "a4_3x8";
}

/** Asks for the layout and the extra lines of a label sheet and downloads it as a PDF; a refusal of the server (an unknown
 *  key, too many labels) shows in the dialog, nothing is downloaded. */
export function PrintLabelsDialog({ opened, onClose, source, scopeText }: {
  opened: boolean; onClose: () => void; source: LabelSource; scopeText: string;
}) {
  const { key, model } = useProjectCtx();
  const [layout, setLayout] = useState<string>(storedLayout);
  const [fields, setFields] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const options = new Map<string, string>();
  for (const t of model.config.item_types) for (const f of t.fields) if (PRINTABLE.includes(f.type) && !options.has(f.key)) options.set(f.key, f.label);

  async function print() {
    setBusy(true);
    setError(null);
    try {
      try { localStorage.setItem(STORE, layout); } catch { /* storage blocked */ }
      const res = await fetch(downloadUrl(`/projects/${key}/labels.pdf`), {
        method: "POST", credentials: "same-origin",
        headers: { "Content-Type": "application/json", "Accept-Language": locale() },
        body: JSON.stringify({ ...source, layout, fields }),
      });
      if (!res.ok) {
        let message = `${res.status} ${res.statusText}`;
        try { message = (await res.json())?.error?.message ?? message; } catch { /* not JSON */ }
        setError(message);
        return;
      }
      const url = URL.createObjectURL(await res.blob());
      const a = document.createElement("a");
      a.href = url;
      a.download = fileNameOf(res, `${key}-labels.pdf`);
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 10_000);
      onClose();
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal opened={opened} onClose={onClose} title={tx("Print labels")}>
      <Stack gap="sm" data-testid="labels-dialog">
        <Text size="sm" c="dimmed">{scopeText}</Text>
        <Select label={tx("Label stock")} data={layouts()} value={layout} onChange={(v) => v && setLayout(v)} allowDeselect={false}
          comboboxProps={{ withinPortal: false }} data-testid="labels-layout" />
        <MultiSelect label={tx("Extra lines (up to {n} fields)", { n: MAX_FIELDS })} data={[...options].map(([value, label]) => ({ value, label }))}
          value={fields} onChange={(v) => setFields(v.slice(0, MAX_FIELDS))} searchable clearable comboboxProps={{ withinPortal: false }}
          data-testid="labels-fields" />
        <Text size="xs" c="dimmed">{tx("Each label shows a QR code that opens the item, its key, title and type. The QR code holds the address of the item when the server's public URL is set, else the key.")}</Text>
        {error && <Alert color="red" data-testid="labels-error">{error}</Alert>}
        <Group justify="flex-end">
          <Button variant="default" onClick={onClose}>{tx("Cancel")}</Button>
          <Button leftSection={<IconPrinter size={16} />} onClick={print} loading={busy} data-testid="labels-print">{tx("Print labels")}</Button>
        </Group>
      </Stack>
    </Modal>
  );
}
