import { useState } from "react";
import { ActionIcon, Anchor, Badge, Button, Card, Group, Select, Table, Text, TextInput } from "@mantine/core";
import { IconBrandGithub, IconBrandAzure, IconBulb, IconLink, IconPlus, IconTrash, IconWaveSine } from "@tabler/icons-react";
import { api } from "@/api/client";
import { useProjectMutation, useRefs } from "@/api/hooks";
import type { ExternalRef, ItemDetail } from "@/api/types";
import { fmtDateTime } from "@/lib/format";
import { ItemLink } from "@/components/badges";
import { useProjectCtx } from "../ProjectLayout";
import { RevisionsSection } from "./RevisionsSection";
import { tx } from "@/lib/i18n";

const SYSTEMS = [
  { value: "github", label: tx("GitHub") }, { value: "gitlab", label: tx("GitLab") }, { value: "azure_devops", label: tx("Azure DevOps") },
  { value: "git", label: tx("Git") }, { value: "cad", label: tx("CAD") }, { value: "pdm", label: tx("PDM") }, { value: "ci", label: tx("CI/CD") },
  { value: "url", label: tx("Web link") }, { value: "other", label: tx("Other") },
];

function SystemIcon({ system }: { system: string }) {
  if (system === "github") return <IconBrandGithub size={16} />;
  if (system === "azure_devops") return <IconBrandAzure size={16} />;
  if (system === "simulink") return <IconWaveSine size={16} />;
  return <IconLink size={16} />;
}

/** A Simulink surrogate: the element, the model file and branch, the commit it was read at and the one it last changed in. */
function simulinkInfo(r: ExternalRef): string {
  const d = r.data as Record<string, string | undefined>;
  const where = d.path ? `${d.path} @ ${d.branch ?? ""}` : d.file ?? "";
  return [d.sid, where, d.seen ? tx("read at {commit}", { commit: d.seen.slice(0, 10) }) : null,
    d.changed_in && d.changed_in !== d.seen ? tx("changed in {commit}", { commit: d.changed_in.slice(0, 10) }) : null,
    d.release ? `MATLAB ${d.release}` : null].filter(Boolean).join(" · ");
}

/** MATLAB's own navigation URL (embedded web server of a MATLAB running on this computer), nothing else. */
const MATLAB_NAV = "http://127.0.0.1:31415/matlab/feval/rmiobjnavigate?";

export function DevelopmentTab({ item }: { item: ItemDetail }) {
  const { key, can } = useProjectCtx();
  const allRefs = useRefs(key, item.key).data ?? [];
  const derived = allRefs.filter((r) => r.system === "derive");  // provenance of a derivation rule (docs/24), not an external artefact
  const refs = allRefs.filter((r) => r.system !== "derive");
  const [system, setSystem] = useState<string | null>("url");
  const [kind, setKind] = useState("link");
  const [url, setUrl] = useState("");
  const [title, setTitle] = useState("");
  const add = useProjectMutation(key, () => api.post(`/projects/${key}/items/${item.key}/external-refs`, { system, kind, url: url || null, title: title || null }),
    { success: tx("Reference added"), onSuccess: () => { setUrl(""); setTitle(""); } });
  const del = useProjectMutation(key, (id: string) => api.del(`/projects/${key}/items/${item.key}/external-refs/${id}`));
  return (
    <>
      <RevisionsSection item={item} />
      {derived.map((r) => <DerivedFrom key={r.id} data={r.data} />)}
      <Text fw={600} mb={4}>{tx("Other references")}</Text>
      <Text size="sm" c="dimmed" mb="sm">
        {tx("Artefacts of other systems linked to")} {item.key}{tx(": CAD and PDM models, builds, work items and anything with a URL. Pull requests and work items are added automatically when they mention")} <span className="item-key">{item.key}</span>{tx(". Commits of a connected repository belong above, under Linked revisions.")}
      </Text>
      {can("contributor") && (
        <Card withBorder padding="sm" mb="md" bg="var(--mantine-color-default-hover)">
          <Group align="flex-end" wrap="wrap">
            <Select label={tx("System")} data={SYSTEMS} value={system} onChange={setSystem} w={150} allowDeselect={false} />
            <TextInput label={tx("Kind")} value={kind} onChange={(e) => setKind(e.currentTarget.value)} w={130} placeholder={tx("cad_model")} />
            <TextInput label={tx("URL")} value={url} onChange={(e) => setUrl(e.currentTarget.value)} style={{ flex: 1, minWidth: 220 }} placeholder={tx("https://…")} />
            <TextInput label={tx("Title")} value={title} onChange={(e) => setTitle(e.currentTarget.value)} w={220} />
            <Button leftSection={<IconPlus size={16} />} onClick={() => add.mutate(undefined)} disabled={!url && !title}>{tx("Add")}</Button>
          </Group>
        </Card>
      )}
      {refs.length === 0 ? <Text c="dimmed">{tx("No external references.")}</Text> : (
        <Card withBorder padding={0}>
          <Table>
            <Table.Tbody>
              {refs.map((r) => (
                <Table.Tr key={r.id}>
                  <Table.Td w={30}><SystemIcon system={r.system} /></Table.Td>
                  <Table.Td w={120}><Badge variant="light" size="sm">{r.kind}</Badge></Table.Td>
                  <Table.Td>{r.url ? <Anchor href={r.url} target="_blank" rel="noopener noreferrer" size="sm">{r.title || r.url}</Anchor> : <Text size="sm">{r.title}</Text>}
                    <Text size="xs" c="dimmed">{r.system === "simulink" ? simulinkInfo(r) : [r.data.repository, r.external_id].filter(Boolean).join(" · ")}</Text>
                    {r.system === "simulink" && typeof r.data.navigate === "string" && r.data.navigate.startsWith(MATLAB_NAV) && (
                      <Anchor href={r.data.navigate} size="xs" data-testid="open-in-simulink"
                        title={tx("Opens the element in a MATLAB running on this computer (the model must be on the MATLAB path)")}>{tx("Open in Simulink")}</Anchor>
                    )}</Table.Td>
                  <Table.Td w={110}>{r.status && <Badge size="sm" variant="outline">{r.system === "simulink" && r.status === "removed" ? tx("not in the model") : r.status}</Badge>}</Table.Td>
                  <Table.Td w={150}><Text size="xs">{fmtDateTime(r.updated_at)}</Text></Table.Td>
                  <Table.Td w={40}>{can("contributor") && <ActionIcon variant="subtle" color="red" onClick={() => del.mutate(r.id)}><IconTrash size={14} /></ActionIcon>}</Table.Td>
                </Table.Tr>
              ))}
            </Table.Tbody>
          </Table>
        </Card>
      )}
    </>
  );
}

/** Where a derived item comes from: the rule, the sources with their versions, who confirmed it and when. */
function DerivedFrom({ data }: { data: Record<string, unknown> }) {
  const sources = (data.sources as { key: string; version: string }[] | undefined) ?? [];
  return (
    <Card withBorder padding="sm" mb="md" data-testid="derived-from">
      <Group gap={6} mb={4}><IconBulb size={16} /><Text fw={600}>{data.source === "model" ? tx("Suggested by a language model") : tx("Derived by a rule")}</Text></Group>
      {data.source === "model"
        ? <Text size="sm" data-testid="derived-model">{tx("suggested by {model}", { model: String(data.model ?? "") })} <Text span size="xs" c="dimmed">— {String(data.rule_label ?? "")}</Text></Text>
        : <Text size="sm">{String(data.rule_label ?? data.rule)} <Text span size="xs" c="dimmed" className="mono">({String(data.rule)})</Text></Text>}
      <Group gap={6} mt={4}>
        <Text size="xs" c="dimmed">{tx("Derived from")}</Text>
        {sources.map((s) => <Group key={s.key} gap={2}><ItemLink item={{ key: s.key }} /><Text size="xs" c="dimmed">{s.version}</Text></Group>)}
      </Group>
      <Text size="xs" c="dimmed" mt={4}>
        {tx("Confirmed by {who}", { who: String(data.confirmed_by ?? "") })}{data.confirmed_at ? ` · ${fmtDateTime(String(data.confirmed_at))}` : ""}
        {" · "}{tx("derived at version {v}", { v: String(data.version_label ?? data.version ?? "") })}
      </Text>
    </Card>
  );
}
