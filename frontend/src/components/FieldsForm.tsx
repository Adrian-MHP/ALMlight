import { useState } from "react";
import { ActionIcon, Badge, Button, Checkbox, Group, Input, MultiSelect, NumberInput, Select, SimpleGrid, Stack, TagsInput, Text, Textarea, TextInput } from "@mantine/core";
import { IconPlus, IconX } from "@tabler/icons-react";
import type { FieldDef, KeyValue, TestStep } from "@/api/types";
import { StepsEditor } from "./TestSteps";
import { useDirectory } from "@/api/hooks";
import { fmtKeyValue, fmtValue } from "@/lib/format";
import { withComputed } from "@/lib/formula";
import { tx } from "@/lib/i18n";

/** Form inputs generated from the configured field definitions of an item type. */
export function FieldsForm({ defs, values, onChange }: {
  defs: FieldDef[];
  values: Record<string, unknown>;
  onChange: (key: string, value: unknown) => void;
}) {
  const users = useDirectory().data ?? [];
  if (!defs.length) return null;
  const shown = withComputed(defs, values);
  const wide = defs.filter((f) => f.type === "text" || f.type === "keyvalue");
  const steps = defs.filter((f) => f.type === "steps");
  // a diagram canvas has its own editor; it is not a value anybody types into this form
  const narrow = defs.filter((f) => f.type !== "text" && f.type !== "keyvalue" && f.type !== "steps" && f.type !== "diagram");
  return (
    <>
      <SimpleGrid cols={{ base: 1, sm: 2 }} spacing="sm">
        {narrow.map((f) => <FieldInput key={f.key} def={f} value={shown[f.key]} onChange={(v) => onChange(f.key, v)} users={users} defs={defs} shown={shown} />)}
      </SimpleGrid>
      {wide.map((f) => <FieldInput key={f.key} def={f} value={shown[f.key]} onChange={(v) => onChange(f.key, v)} users={users} defs={defs} shown={shown} />)}
      {steps.map((f) => <StepsEditor key={f.key} label={f.label} value={values[f.key] as TestStep[]} onChange={(v) => onChange(f.key, v)} />)}
    </>
  );
}

function FieldInput({ def, value, onChange, users, defs, shown }: {
  def: FieldDef; value: unknown; onChange: (v: unknown) => void; users: { id: string; display_name: string }[];
  defs: FieldDef[]; shown: Record<string, unknown>;
}) {
  const common = { label: def.label, description: def.help ?? undefined, required: def.required, "data-testid": `field-${def.key}` };
  if (def.matrix) {
    // a rating from a table: the result as a coloured badge, and which inputs are still missing
    const labelOf = (k: string) => defs.find((d) => d.key === k)?.label ?? k;
    const missing = [def.matrix.rows, def.matrix.cols].filter((k) => shown[k] === undefined || shown[k] === null || shown[k] === "");
    const option = def.options.find((o) => o.key === value);
    return (
      <Input.Wrapper label={def.label} data-testid={`field-${def.key}`}
        description={missing.length ? tx("Needs: {fields}", { fields: missing.map(labelOf).join(", ") })
          : tx("Calculated from {rows} x {cols}", { rows: labelOf(def.matrix.rows), cols: labelOf(def.matrix.cols) })}>
        <Group gap={6} mt={6} wrap="nowrap">
          {option ? <Badge color={option.color ?? "gray"} variant="light" size="lg" data-testid={`calc-${def.key}`}>{option.label}</Badge>
            : <Text size="sm" c="dimmed" data-testid={`calc-${def.key}`}>–</Text>}
          <Badge size="xs" variant="light" color="gray">{tx("calc")}</Badge>
        </Group>
      </Input.Wrapper>
    );
  }
  if (def.formula || def.classify) {
    const shown = def.type === "enum" ? def.options.find((o) => o.key === value)?.label ?? (value as string) : value;
    return (
      <TextInput {...common} readOnly value={shown === undefined || shown === null ? "–" : String(shown)}
        description={def.formula ? tx("Calculated: {formula}", { formula: def.formula }) : tx("Calculated from {field}", { field: def.classify?.field })}
        rightSection={<Badge size="xs" variant="light" color="gray">{tx("calc")}</Badge>} rightSectionWidth={52} />
    );
  }
  switch (def.type) {
    case "text":
      return <Textarea {...common} autosize minRows={2} maxRows={10} value={(value as string) ?? ""} onChange={(e) => onChange(e.currentTarget.value)} />;
    case "integer":
    case "number":
      return <NumberInput {...common} value={(value as number) ?? ""} allowDecimal={def.type === "number"}
        min={def.min ?? undefined} max={def.max ?? undefined}
        onChange={(v) => onChange(v === "" ? null : v)} />;
    case "boolean":
      return <Checkbox {...common} mt="lg" checked={!!value} onChange={(e) => onChange(e.currentTarget.checked)} />;
    case "date":
      return <TextInput {...common} type="date" value={(value as string) ?? ""} onChange={(e) => onChange(e.currentTarget.value || null)} />;
    case "enum":
      return <Select {...common} clearable data={def.options.map((o) => ({ value: o.key, label: o.label }))}
        value={(value as string) ?? null} onChange={(v) => onChange(v)} />;
    case "multienum":
      return <MultiSelect {...common} data={def.options.map((o) => ({ value: o.key, label: o.label }))}
        value={(value as string[]) ?? []} onChange={(v) => onChange(v)} />;
    case "tags":
      return <TagsInput {...common} value={(value as string[]) ?? []} onChange={(v) => onChange(v)} />;
    case "keyvalue":
      return <KeyValueEditor label={def.label} help={def.help ?? undefined} testId={`field-${def.key}`} value={value} onChange={onChange} />;
    case "user":
      return <Select {...common} clearable searchable data={users.map((u) => ({ value: u.id, label: u.display_name }))}
        value={(value as string) ?? null} onChange={(v) => onChange(v)} />;
    default:
      return <TextInput {...common} value={(value as string) ?? ""} onChange={(e) => onChange(e.currentTarget.value)} />;
  }
}

/** Editor of a `keyvalue` field: an ordered list of key / value pairs (e.g. test run parameters). Rows without a key are not sent. */
export function KeyValueEditor({ label, help, value, onChange, testId }: {
  label?: string; help?: string; value: unknown; onChange: (v: KeyValue[]) => void; testId?: string;
}) {
  const [rows, setRows] = useState<KeyValue[]>(() => asPairs(value));
  const commit = (next: KeyValue[]) => { setRows(next); onChange(next.filter((r) => r.key.trim() !== "")); };
  const set = (i: number, patch: Partial<KeyValue>) => commit(rows.map((r, j) => (j === i ? { ...r, ...patch } : r)));
  return (
    <Input.Wrapper label={label} description={help} data-testid={testId}>
      <Stack gap={6} mt={4}>
        {rows.map((r, i) => (
          <Group key={i} gap={6} wrap="nowrap">
            <TextInput size="xs" style={{ flex: 1 }} placeholder={tx("Key")} value={r.key} onChange={(e) => set(i, { key: e.currentTarget.value })}
              data-testid={`kv-key-${i}`} aria-label={tx("Key")} />
            <TextInput size="xs" style={{ flex: 2 }} placeholder={tx("Value")} value={r.value} onChange={(e) => set(i, { value: e.currentTarget.value })}
              data-testid={`kv-value-${i}`} aria-label={tx("Value")} />
            <ActionIcon variant="subtle" color="gray" onClick={() => commit(rows.filter((_, j) => j !== i))} aria-label={tx("Remove")}><IconX size={14} /></ActionIcon>
          </Group>
        ))}
        <Group><Button size="compact-xs" variant="subtle" leftSection={<IconPlus size={12} />} onClick={() => commit([...rows, { key: "", value: "" }])}
          data-testid="kv-add">{tx("Add pair")}</Button></Group>
      </Stack>
    </Input.Wrapper>
  );
}

/** A keyvalue value as a list of pairs; an object {"OS": "Linux"} is accepted as well. */
export function asPairs(value: unknown): KeyValue[] {
  if (Array.isArray(value)) return value.filter((x) => x && typeof x === "object").map((x) => ({ key: String((x as KeyValue).key ?? ""), value: String((x as KeyValue).value ?? "") }));
  if (value && typeof value === "object") return Object.entries(value).map(([key, v]) => ({ key, value: String(v ?? "") }));
  return [];
}

/** Read-only display of field values. */
export function FieldsView({ defs, values }: { defs: FieldDef[]; values: Record<string, unknown> }) {
  const users = useDirectory().data ?? [];
  const shown = defs.filter((f) => f.type !== "text" && f.type !== "steps" && f.type !== "diagram");
  if (!shown.length) return null;
  return (
    <SimpleGrid cols={{ base: 2, md: 3 }} spacing="xs" verticalSpacing="xs">
      {shown.map((f) => {
        let v = values[f.key];
        if (f.type === "enum") v = f.options.find((o) => o.key === v)?.label ?? v;
        if (f.type === "multienum" && Array.isArray(v)) v = v.map((x) => f.options.find((o) => o.key === x)?.label ?? x);
        if (f.type === "user") v = users.find((u) => u.id === v)?.display_name ?? v;
        const option = f.type === "enum" ? f.options.find((o) => o.key === values[f.key]) : undefined;
        return (
          <div key={f.key}>
            <Text size="xs" c="dimmed">{f.label}</Text>
            {option?.color ? <Badge color={option.color} variant="light" data-testid={`value-${f.key}`}>{option.label}</Badge>
              : f.type === "keyvalue" ? (
                <Group gap={4} data-testid={`value-${f.key}`}>
                  {asPairs(v).map((p) => <Badge key={p.key} variant="outline" color="gray" style={{ textTransform: "none" }}>{fmtKeyValue(p)}</Badge>)}
                  {asPairs(v).length === 0 && <Text size="sm">–</Text>}
                </Group>
              )
              : <Text size="sm" data-testid={`value-${f.key}`} fw={f.formula ? 600 : undefined}>{fmtValue(v)}</Text>}
          </div>
        );
      })}
    </SimpleGrid>
  );
}
