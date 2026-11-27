import { useMemo, useState } from "react";
import { ActionIcon, Button, Card, Group, Select, Stack, Table, Text, TextInput, Tooltip } from "@mantine/core";
import { IconCheck, IconPlus, IconTrash } from "@tabler/icons-react";
import { api } from "@/api/client";
import { useLinks, useProjectMutation } from "@/api/hooks";
import { isRedacted } from "@/api/types";
import type { ItemDetail, LinkView } from "@/api/types";
import { ItemLink, RedactedItem, StateBadge, SuspectBadge, TypeBadge } from "@/components/badges";
import { ItemPicker } from "@/components/ItemPicker";
import { useProjectCtx } from "../ProjectLayout";
import { tm, tx } from "@/lib/i18n";

export function LinksTab({ item }: { item: ItemDetail }) {
  const { key, model, can } = useProjectCtx();
  const links = useLinks(key, item.key).data ?? [];
  const groups = useMemo(() => {
    const g = new Map<string, LinkView[]>();
    for (const l of links) {
      const k = `${l.direction}:${l.type}`;
      g.set(k, [...(g.get(k) ?? []), l]);
    }
    return [...g.entries()];
  }, [links]);
  const confirm = useProjectMutation(key, (id: string) => api.post(`/projects/${key}/links/${id}/confirm`, {}), { success: tx("Link confirmed") });
  const remove = useProjectMutation(key, (id: string) => api.del(`/projects/${key}/links/${id}`), { success: tx("Link removed") });

  // remove and confirm (the same for every row; a redacted row only where the link is this project's own: outgoing)
  const actions = (l: LinkView, lt: ReturnType<typeof model.link>) => can("contributor") && (
    <Group gap={2} wrap="nowrap" justify="flex-end">
      {l.suspect && can(lt?.confirm_min_role ?? "contributor") && (
        <Tooltip label={tx("Reviewed — the link is still valid")}>
          <ActionIcon variant="subtle" color="green" onClick={() => confirm.mutate(l.id)} data-testid="confirm-link"><IconCheck size={16} /></ActionIcon>
        </Tooltip>
      )}
      <Tooltip label={tx("Remove link")}>
        <ActionIcon variant="subtle" color="red" onClick={() => remove.mutate(l.id)} data-testid="remove-link"><IconTrash size={16} /></ActionIcon>
      </Tooltip>
    </Group>
  );

  return (
    <Stack>
      {can("contributor") && <AddLink item={item} />}
      {groups.length === 0 && <Text c="dimmed">{tx("No links yet.")}</Text>}
      {groups.map(([groupKey, rows]) => {
        const lt = model.link(rows[0].type);
        return (
          <Card withBorder key={groupKey} padding="sm">
            <Text fw={600} size="sm" mb={6}>
              {item.key} <Text span c="indigo" fw={700}>{tm(rows[0].label)}</Text>{" "}
              <Text span c="dimmed" size="xs">({rows.length}){lt?.description ? ` — ${lt.description}` : ""}</Text>
            </Text>
            <Table>
              <Table.Tbody>
                {rows.map((l) => isRedacted(l.other) ? (
                  <Table.Tr key={l.id} data-testid={`link-${l.type}-redacted`}>
                    <Table.Td colSpan={5}><RedactedItem project={l.other.project} /></Table.Td>
                    <Table.Td w={200}>{l.suspect && <SuspectBadge />}</Table.Td>
                    <Table.Td w={80}>{l.direction === "outgoing" && actions(l, lt)}</Table.Td>
                  </Table.Tr>
                ) : (
                  <Table.Tr key={l.id} data-testid={`link-${l.type}-${l.other.key}`}>
                    <Table.Td w={120}><ItemLink item={l.other} /></Table.Td>
                    <Table.Td><Text size="sm" lineClamp={1}>{l.other.title}</Text></Table.Td>
                    <Table.Td w={180}><TypeBadge typeKey={l.other.type_key} /></Table.Td>
                    <Table.Td w={120}><StateBadge item={l.other} /></Table.Td>
                    <Table.Td w={70}><Text size="xs" className="mono">{l.other.version}</Text></Table.Td>
                    <Table.Td w={200}>
                      <Group gap={4} wrap="nowrap">
                        {Object.entries(l.attributes).map(([k, v]) => <Text key={k} size="xs" c="dimmed">{k}: {String(v)}</Text>)}
                        {l.applicability && <Text size="xs" className="mono" c="pink">{l.applicability}</Text>}
                        {l.suspect && <SuspectBadge reason={l.suspect_reason} />}
                      </Group>
                    </Table.Td>
                    <Table.Td w={80}>{actions(l, lt)}</Table.Td>
                  </Table.Tr>
                ))}
              </Table.Tbody>
            </Table>
          </Card>
        );
      })}
    </Stack>
  );
}

function AddLink({ item }: { item: ItemDetail }) {
  const { key, model } = useProjectCtx();
  const options = model.linkOptions(item.type_key);
  const [choice, setChoice] = useState<string | null>(null);
  const [other, setOther] = useState<string | null>(null);
  const [crossProject, setCrossProject] = useState("");
  const opt = options.find((o) => o.value === choice);
  const add = useProjectMutation(key, () => {
    if (!opt) throw new Error(tx("choose a link type"));
    const otherRef = crossProject.trim() ? crossProject.trim().toUpperCase() : other!;
    const body = opt.direction === "outgoing"
      ? { type: opt.linkType, source: item.key, target: otherRef }
      : { type: opt.linkType, source: otherRef, target: item.key };
    return api.post(`/projects/${key}/links`, body);
  }, { success: tx("Link added"), onSuccess: () => { setOther(null); setCrossProject(""); } });

  return (
    <Card withBorder padding="sm" bg="var(--mantine-color-default-hover)">
      <Group align="flex-end" wrap="wrap">
        <Select label={tx("Relation")} placeholder={tx("Choose…")} w={240} value={choice} onChange={(v) => { setChoice(v); setOther(null); }}
          data={options.map((o) => ({ value: o.value, label: `${o.label}${o.direction === "incoming" ? " (incoming)" : ""}` }))}
          data-testid="link-type" searchable />
        <div style={{ flex: 1, minWidth: 260 }}>
          <ItemPicker label={tx("Item")} types={opt?.otherTypes} value={other} onChange={setOther} exclude={[item.key]} testId="link-target" />
        </div>
        {opt?.direction === "outgoing" && (
          <TextInput label={tx("or other project")} placeholder={tx("PLAT:SE-4")} w={140} value={crossProject} onChange={(e) => setCrossProject(e.currentTarget.value)} />
        )}
        <Button leftSection={<IconPlus size={16} />} onClick={() => add.mutate(undefined)} loading={add.isPending}
          disabled={!opt || (!other && !crossProject.trim())} data-testid="link-add">{tx("Add link")}</Button>
      </Group>
      {opt && (
        <Text size="xs" c="dimmed" mt={6}>
          {tx("{v}{v1}· allowed: {otherTypes}", { v: opt.direction === "outgoing" ? `${item.key} ${opt.label} …` : `… ${model.link(opt.linkType)?.label} ${item.key}`, v1: " ", otherTypes: opt.otherTypes.map((t) => model.typeLabel(t)).join(", ") })}</Text>
      )}
    </Card>
  );
}
