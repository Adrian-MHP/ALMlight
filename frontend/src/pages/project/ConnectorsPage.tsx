import { useState } from "react";
import {
  ActionIcon, Alert, Badge, Button, Card, Checkbox, FileInput, Group, Loader, Modal, MultiSelect, PasswordInput, Select,
  SimpleGrid, Stack, Table, Text, TextInput, Title,
} from "@mantine/core";
import { notifications } from "@mantine/notifications";
import {
  IconCube, IconDownload, IconFileSpreadsheet, IconGitBranch, IconPlugConnected, IconPlus, IconRefresh, IconSettings,
  IconShieldCheck, IconTransform, IconTrash, IconUpload, IconWaveSine,
} from "@tabler/icons-react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { api, ApiError, downloadUrl, fileNameOf } from "@/api/client";
import { pk, useProjectMutation, useRepos } from "@/api/hooks";
import type { ConnectorResult, ConnectorInfo, SimulinkLine, SimulinkSettings, SysmlSettings } from "@/api/types";
import { ItemPicker } from "@/components/ItemPicker";
import { PageHeader } from "@/components/PageHeader";
import { RepoList } from "@/components/RepoList";
import { fmtDateTime } from "@/lib/format";
import { NO_FILL } from "@/lib/forms";
import { locale, tm, tx } from "@/lib/i18n";
import { useProjectCtx } from "./ProjectLayout";
import { ErpHandover } from "./ErpHandover";

/** Simulink: ``line`` synchronises a model line from Git, without one a model is uploaded. */
type Wizard = { system: "ea" | "medini" | "sysml" | "simulink"; kind?: "hara" | "fmea"; title: string; line?: SimulinkLine; cleanup?: boolean };

/** Exchange with tools outside Ariadne: Git, Enterprise Architect, medini analyze, SysML v2 servers, ReqIF. */
export function ConnectorsPage() {
  const { key, can } = useProjectCtx();
  const catalogue = useQuery<ConnectorInfo[]>({ queryKey: ["connectors"], queryFn: () => api.get("/connectors") }).data ?? [];
  const [wizard, setWizard] = useState<Wizard | null>(null);
  const [writeback, setWriteback] = useState(false);
  const info = (k: string) => catalogue.find((c) => c.key === k);
  const contributor = can("contributor");
  return (
    <>
      <PageHeader title={tx("Connectors")} subtitle={tx("Exchange with the engineering tools around Ariadne — every import is previewed, mapped onto the information model and repeatable")} />
      <SimpleGrid cols={{ base: 1, md: 2 }}>
        <ToolCard icon={<IconGitBranch size={22} />} name={tx("Git repositories")} vendor="GitHub · GitLab · Bitbucket · Azure Repos" info={info("git")}
          description={tx("Commits that mention an item key become linked revisions; browse code, diffs and branches.")}>
          <RepoList projectKey={key} compact />
          <Button component={Link} to={`/p/${key}/code`} variant="light" size="xs" data-testid="conn-git">{tx("Open Code page")}</Button>
        </ToolCard>
        <ToolCard icon={<IconCube size={22} />} name="Enterprise Architect" vendor="Sparx Systems" info={info("ea")}
          description={tx("Requirements, blocks, components, activities and their traces from EA models (.qea, XMI). Export as EA XMI or write back into the .qea model.")}>
          <Group gap="xs">
            {contributor && <Button size="xs" leftSection={<IconUpload size={14} />} onClick={() => setWizard({ system: "ea", title: tx("Import from Enterprise Architect") })} data-testid="conn-ea-import">{tx("Import model…")}</Button>}
            <Button size="xs" variant="default" component="a" href={downloadUrl(`/projects/${key}/connectors/ea/export.xmi`)} leftSection={<IconDownload size={14} />} data-testid="conn-ea-export">{tx("Export XMI")}</Button>
            {contributor && <Button size="xs" variant="default" leftSection={<IconTransform size={14} />} onClick={() => setWriteback(true)} data-testid="conn-ea-writeback">{tx("Write back into .qea…")}</Button>}
          </Group>
        </ToolCard>
        <ToolCard icon={<IconShieldCheck size={22} />} name="medini analyze" vendor="Ansys" info={info("medini")}
          description={tx("Hazard analysis (HARA) with ASIL per ISO 26262, FMEA worksheets and safety requirements. Tables go back in the same layout.")}>
          <Group gap="xs">
            {contributor && <Button size="xs" leftSection={<IconUpload size={14} />} onClick={() => setWizard({ system: "medini", kind: "hara", title: tx("Import HARA from medini analyze") })} data-testid="conn-medini-hara">{tx("Import HARA…")}</Button>}
            {contributor && <Button size="xs" leftSection={<IconUpload size={14} />} onClick={() => setWizard({ system: "medini", kind: "fmea", title: tx("Import FMEA from medini analyze") })} data-testid="conn-medini-fmea">{tx("Import FMEA…")}</Button>}
            <Button size="xs" variant="default" component="a" href={downloadUrl(`/projects/${key}/connectors/medini/hara.xlsx`)} leftSection={<IconFileSpreadsheet size={14} />}>{tx("Export HARA")}</Button>
            <Button size="xs" variant="default" component="a" href={downloadUrl(`/projects/${key}/connectors/medini/fmea.xlsx`)} leftSection={<IconFileSpreadsheet size={14} />}>{tx("Export FMEA")}</Button>
          </Group>
          <Text size="xs" c="dimmed">{tx("Safety requirements: ReqIF import and export under Settings → Import / Export (attributes ASIL, Safe state and FTTI map automatically).")}</Text>
        </ToolCard>
        <SysmlCard onImport={() => setWizard({ system: "sysml", title: tx("Import from the SysML v2 server") })} />
        <SimulinkCard info={info("simulink")}
          onSync={(line, cleanup) => setWizard({ system: "simulink", line, cleanup, title: tx("Synchronise model line {name}", { name: line.name }) })}
          onUpload={(cleanup) => setWizard({ system: "simulink", cleanup, title: tx("Import a Simulink model") })} />
        <ErpHandover />
        <ToolCard icon={<IconPlugConnected size={22} />} name="ReqIF" vendor="DOORS · Polarion · codebeamer · OEM portals" info={info("reqif")}
          description={tx("Requirements interchange with the mapping wizard; re-imports update the same items.")}>
          <Button component={Link} to={`/p/${key}/settings?tab=io`} variant="light" size="xs">{tx("Open Import / Export")}</Button>
        </ToolCard>
      </SimpleGrid>
      {wizard && <ImportWizard wizard={wizard} onClose={() => setWizard(null)} />}
      {writeback && <WritebackModal onClose={() => setWriteback(false)} />}
    </>
  );
}

function ToolCard({ icon, name, vendor, description, info, children }: {
  icon: React.ReactNode; name: string; vendor: string; description: string; info?: ConnectorInfo; children: React.ReactNode;
}) {
  return (
    <Card withBorder padding="md" data-testid={`tool-${info?.key ?? name}`}>
      <Group gap="sm" mb="xs" wrap="nowrap">
        {icon}
        <div style={{ minWidth: 0 }}>
          <Title order={5}>{name}</Title>
          <Text size="xs" c="dimmed">{vendor}</Text>
        </div>
        <Group gap={4} ml="auto">{info?.formats.slice(0, 4).map((f) => <Badge key={f} size="xs" variant="outline" style={{ textTransform: "none" }}>{f}</Badge>)}</Group>
      </Group>
      <Text size="sm" c="dimmed" mb="sm">{description}</Text>
      <Stack gap="xs">{children}</Stack>
    </Card>
  );
}

function SysmlCard({ onImport }: { onImport: () => void }) {
  const { key, can } = useProjectCtx();
  const qc = useQueryClient();
  const settings = useQuery<SysmlSettings>({ queryKey: pk(key, "sysml"), queryFn: () => api.get(`/projects/${key}/connectors/sysml/settings`) }).data;
  const [base, setBase] = useState<string | null>(null);
  const [token, setToken] = useState("");
  const [link, setLink] = useState<string | null>(null);
  const [projects, setProjects] = useState<{ id: string; name: string }[] | null>(null);
  const save = useProjectMutation(key, (v: { project_id?: string | null }) => api.put<SysmlSettings & { projects: { id: string; name: string }[] }>(
    `/projects/${key}/connectors/sysml/settings`, {
      base_url: base ?? settings?.base_url ?? "", token: token || null, ...(link !== null ? { link_template: link } : {}), ...v,
    }), {
    success: (r) => r.project_name ? tx("SysML v2 project {name} connected", { name: r.project_name }) : tx("Server reached: {n} project(s)", { n: r.projects.length }),
    onSuccess: (r) => { setProjects(r.projects); setToken(""); setLink(null); qc.invalidateQueries({ queryKey: pk(key, "sysml") }); },
  });
  const url = base ?? settings?.base_url ?? "http://host.docker.internal:8080";
  return (
    <Card withBorder padding="md" data-testid="tool-sysml">
      <Group gap="sm" mb="xs"><IconTransform size={22} /><div><Title order={5}>{tx("SysML v2 API")}</Title><Text size="xs" c="dimmed">SysON · Cameo · Capella</Text></div></Group>
      <Text size="sm" c="dimmed" mb="sm">{tx("Requirement, part, action, interface and verification definitions and usages with satisfy relations from a SysML v2 server (OMG Systems Modeling API).")}</Text>
      {settings?.configured && settings.project_id ? (
        <Group justify="space-between" mb="xs">
          <Text size="sm">{tx("Project {name} on {url}", { name: settings.project_name ?? settings.project_id, url: settings.base_url ?? "" })}</Text>
          {can("contributor") && <Button size="xs" leftSection={<IconUpload size={14} />} onClick={onImport} data-testid="conn-sysml-import">{tx("Import…")}</Button>}
        </Group>
      ) : <Text size="sm" mb="xs">{tx("Not connected yet.")}</Text>}
      {can("manager") && (
        <Stack gap="xs">
          <Group align="flex-end" gap="xs" wrap="wrap">
            <TextInput size="xs" label={tx("Server URL")} value={url} onChange={(e) => setBase(e.currentTarget.value)} style={{ flex: 1, minWidth: 220 }} data-testid="sysml-url" {...NO_FILL} />
            <PasswordInput size="xs" label={tx("Token (optional)")} value={token} onChange={(e) => setToken(e.currentTarget.value)} w={160} {...NO_FILL} autoComplete="new-password" />
            <Button size="xs" variant="default" onClick={() => save.mutate({})} loading={save.isPending} data-testid="sysml-connect">{tx("Connect")}</Button>
          </Group>
          <TextInput size="xs" label={tx("Link to an element (optional)")} value={link ?? settings?.link_template ?? ""} onChange={(e) => setLink(e.currentTarget.value)}
            placeholder={settings?.default_link} data-testid="sysml-link" {...NO_FILL}
            description={tx("Where the Development tab of an imported item points. Placeholders: {base}, {project}, {commit}, {element}. Empty: the API address of the element.")} />
          {projects && (
            <Select size="xs" label={tx("Project")} data={projects.map((p) => ({ value: p.id, label: p.name }))} value={settings?.project_id ?? null}
              onChange={(v) => v && save.mutate({ project_id: v })} data-testid="sysml-project" placeholder={tx("Choose the model project")} />
          )}
        </Stack>
      )}
    </Card>
  );
}

/** MATLAB/Simulink: model lines (a model file on a branch of a connected repository) synchronised into surrogate items;
 * an upload for models outside Git. */
function SimulinkCard({ info, onSync, onUpload }: {
  info?: ConnectorInfo; onSync: (line: SimulinkLine, cleanup: boolean) => void; onUpload: (cleanup: boolean) => void;
}) {
  const { key, can } = useProjectCtx();
  const settings = useQuery<SimulinkSettings>({ queryKey: pk(key, "simulink"), queryFn: () => api.get(`/projects/${key}/connectors/simulink/settings`) }).data;
  const [editing, setEditing] = useState(false);
  const lines = settings?.lines ?? [];
  const cleanup = settings?.cleanup ?? false;
  return (
    <ToolCard icon={<IconWaveSine size={22} />} name="MATLAB/Simulink" vendor={tx("MathWorks · R2026a and R2026b")} info={info}
      description={tx("Subsystems, components, charts and the blocks linked to requirements become surrogate items per model line — a model file on a branch — with the Implement and Verify links of the Requirements Toolbox. Every surrogate names the commit it was read at.")}>
      {lines.length === 0 ? <Text size="sm" c="dimmed">{tx("No model lines yet.")}</Text> : (
        <Table verticalSpacing={4} data-testid="simulink-lines">
          <Table.Tbody>
            {lines.map((ln) => (
              <Table.Tr key={ln.id}>
                <Table.Td>
                  <Text size="sm" fw={500}>{ln.name}</Text>
                  <Text size="xs" c="dimmed">{ln.repository ?? "?"} · {ln.path} @ {ln.branch ?? tx("default branch")}
                    {ln.document_branch ? ` · ${tx("document branch {name}", { name: ln.document_branch })}` : ""}</Text>
                  {ln.last && <Text size="xs" c="dimmed">{tx("Last sync {at}: commit {commit} ({release}), {created} new, {updated} updated", {
                    at: fmtDateTime(ln.last.at), commit: ln.last.commit.slice(0, 10), release: ln.last.release ?? "?", created: ln.last.created, updated: ln.last.updated })}</Text>}
                </Table.Td>
                <Table.Td w={140} ta="right">{can("contributor") && (
                  <Button size="xs" variant="light" leftSection={<IconRefresh size={14} />} onClick={() => onSync(ln, cleanup)} data-testid={`simulink-sync-${ln.name}`}>{tx("Synchronise…")}</Button>
                )}</Table.Td>
              </Table.Tr>
            ))}
          </Table.Tbody>
        </Table>
      )}
      <Group gap="xs">
        {can("contributor") && <Button size="xs" variant="default" leftSection={<IconUpload size={14} />} onClick={() => onUpload(cleanup)} data-testid="simulink-upload">{tx("Upload model…")}</Button>}
        {can("manager") && settings && <Button size="xs" variant="default" leftSection={<IconSettings size={14} />} onClick={() => setEditing(true)} data-testid="simulink-settings">{tx("Model lines and settings…")}</Button>}
      </Group>
      {editing && settings && <SimulinkSettingsModal settings={settings} onClose={() => setEditing(false)} />}
    </ToolCard>
  );
}

type LineDraft = { id?: string; name: string; repository_id: string | null; path: string; branch: string; document_branch_id: string | null };
const DEFAULT = "__default";

/** The manager's configuration: model lines, scope, protected workflow states, cleanup and the stored mapping. */
function SimulinkSettingsModal({ settings, onClose }: { settings: SimulinkSettings; onClose: () => void }) {
  const { key, model } = useProjectCtx();
  const repos = useRepos(key).data ?? [];
  const docBranches = useQuery<{ id: string; name: string }[]>({ queryKey: pk(key, "doc-branches"), queryFn: () => api.get(`/projects/${key}/branches`) }).data ?? [];
  const [lines, setLines] = useState<LineDraft[]>(settings.lines.map((l) => ({
    id: l.id, name: l.name, repository_id: l.repository_id, path: l.path, branch: l.branch ?? "", document_branch_id: l.document_branch_id })));
  const [scope, setScope] = useState<string>(settings.scope);
  const [protectedStates, setProtectedStates] = useState<string[]>(settings.protected_states);
  const [cleanup, setCleanup] = useState(settings.cleanup);
  const [types, setTypes] = useState<Record<string, string>>(settings.mapping.types);
  const [relations, setRelations] = useState<Record<string, string>>(settings.mapping.relations);
  const save = useProjectMutation(key, () => api.put(`/projects/${key}/connectors/simulink/settings`, {
    lines: lines.map((l) => ({ ...(l.id ? { id: l.id } : {}), name: l.name, repository_id: l.repository_id ?? "", path: l.path,
      branch: l.branch.trim() || null, document_branch_id: l.document_branch_id })),
    scope, protected_states: protectedStates, cleanup, mapping: { types, relations },
  }), { success: tx("Simulink settings saved"), onSuccess: onClose });
  const set = (i: number, patch: Partial<LineDraft>) => setLines(lines.map((l, j) => (j === i ? { ...l, ...patch } : l)));
  const label = (k: string | null | undefined, kinds: { key: string; label: string }[]) => {
    if (!k) return tx("— skip —");
    const name = tm(kinds.find((t) => t.key === k.split(":")[0])?.label ?? k);
    return k.endsWith(":reverse") ? tx("{label} (reverse)", { label: name }) : name;
  };
  const typeOptions = (kind: string) => [{ value: DEFAULT, label: tx("Default: {type}", { type: label(settings.suggestion.types[kind], model.config.item_types) }) },
    { value: SKIP, label: tx("— skip —") }, ...model.config.item_types.map((t) => ({ value: t.key, label: tm(t.label) }))];
  const linkOptions = (kind: string) => [{ value: DEFAULT, label: tx("Default: {type}", { type: label(settings.suggestion.relations[kind], model.config.link_types) }) },
    { value: SKIP, label: tx("— skip —") }, ...model.config.link_types.flatMap((l) => [
      { value: l.key, label: tm(l.label) }, { value: `${l.key}:reverse`, label: tx("{label} (reverse)", { label: tm(l.label) }) }])];
  const chosen = (map: Record<string, string>, kind: string, v: string | null) => {
    const next = { ...map };
    if (!v || v === DEFAULT) delete next[kind]; else next[kind] = v;
    return next;
  };
  return (
    <Modal opened onClose={onClose} title={tx("Simulink connector")} size="xl">
      <Stack data-testid="simulink-settings-modal">
        <Text fw={600} size="sm">{tx("Model lines")}</Text>
        <Text size="xs" c="dimmed">{tx("A model line is one model file on one branch: each branch gets surrogates and links of its own. Pair a line with a document branch to link to the branch copies of the requirements.")}</Text>
        {lines.map((l, i) => (
          <Card key={l.id ?? `new-${i}`} withBorder padding="xs" data-testid={`simulink-line-${i}`}>
            <Group gap="xs" align="flex-end" wrap="wrap">
              <TextInput size="xs" label={tx("Name")} value={l.name} onChange={(e) => set(i, { name: e.currentTarget.value })} w={150} data-testid="line-name" {...NO_FILL} />
              <Select size="xs" label={tx("Repository")} data={repos.map((r) => ({ value: r.id, label: r.name }))} value={l.repository_id}
                onChange={(v) => set(i, { repository_id: v })} w={150} data-testid="line-repo" />
              <TextInput size="xs" label={tx("Model file")} placeholder="models/cruise_control.slx" value={l.path} onChange={(e) => set(i, { path: e.currentTarget.value })}
                style={{ flex: 1, minWidth: 200 }} data-testid="line-path" {...NO_FILL} />
              <TextInput size="xs" label={tx("Branch")} placeholder={tx("default branch")} value={l.branch} onChange={(e) => set(i, { branch: e.currentTarget.value })}
                w={140} data-testid="line-branch" {...NO_FILL} />
              <Select size="xs" label={tx("Document branch")} placeholder={tx("none")} clearable data={docBranches.map((b) => ({ value: b.id, label: b.name }))}
                value={l.document_branch_id} onChange={(v) => set(i, { document_branch_id: v })} w={160} />
              <ActionIcon variant="subtle" color="red" aria-label={tx("Remove")} onClick={() => setLines(lines.filter((_, j) => j !== i))}><IconTrash size={14} /></ActionIcon>
            </Group>
          </Card>
        ))}
        <Group>
          <Button size="xs" variant="default" leftSection={<IconPlus size={14} />} data-testid="simulink-add-line"
            onClick={() => setLines([...lines, { name: "", repository_id: repos[0]?.id ?? null, path: "", branch: "", document_branch_id: null }])}>{tx("Add model line")}</Button>
          {repos.length === 0 && <Text size="xs" c="dimmed">{tx("Connect the repository on the Code page first.")}</Text>}
        </Group>
        <Select label={tx("Scope")} value={scope} onChange={(v) => v && setScope(v)} allowDeselect={false} data-testid="simulink-scope" data={[
          { value: "structure", label: tx("Structure: subsystems, components, charts and model references, plus every element with a requirement link") },
          { value: "linked", label: tx("Linked: the model and the elements with requirement links only") },
          { value: "all", label: tx("All: every block, port, state and transition") }]} />
        <MultiSelect label={tx("Protected states")} description={tx("Surrogates in these workflow states are not updated, re-linked or deleted by a sync.")}
          data={settings.states.map((s) => ({ value: s.key, label: tm(s.label) }))} value={protectedStates} onChange={setProtectedStates} data-testid="simulink-protected" />
        <Checkbox label={tx("Delete the items of elements that left the model (protected, frozen and released items are kept)")} checked={cleanup}
          onChange={(e) => setCleanup(e.currentTarget.checked)} />
        <Text fw={600} size="sm">{tx("Mapping")}</Text>
        <Table.ScrollContainer minWidth={560} mah={300}>
          <Table verticalSpacing={2}>
            <Table.Tbody>
              {settings.kinds.map((k) => (
                <Table.Tr key={k}><Table.Td><Text size="sm">{k}</Text></Table.Td><Table.Td w={280}>
                  <Select size="xs" data={typeOptions(k)} value={types[k] ?? DEFAULT} allowDeselect={false} onChange={(v) => setTypes(chosen(types, k, v))} /></Table.Td></Table.Tr>
              ))}
              {settings.link_kinds.map((k) => (
                <Table.Tr key={`link-${k}`}><Table.Td><Text size="sm">{tx("Link: {kind}", { kind: k })}</Text></Table.Td><Table.Td w={280}>
                  <Select size="xs" data={linkOptions(k)} value={relations[k] ?? DEFAULT} allowDeselect={false} onChange={(v) => setRelations(chosen(relations, k, v))} /></Table.Td></Table.Tr>
              ))}
            </Table.Tbody>
          </Table>
        </Table.ScrollContainer>
        <Group justify="flex-end">
          <Button variant="default" onClick={onClose}>{tx("Cancel")}</Button>
          <Button onClick={() => save.mutate(undefined)} loading={save.isPending} data-testid="simulink-save">{tx("Save")}</Button>
        </Group>
      </Stack>
    </Modal>
  );
}

const SKIP = "skip";
type MatchMode = "ids" | "all" | "off";
/** What the server is told to recognise existing items by; the item key and the ReqIF ID attribute only on request. */
const MATCH_BY: Record<Exclude<MatchMode, "off">, { by: string[] }> = {
  ids: { by: ["id_field", "reqif"] }, all: { by: ["id_field", "reqif", "reqif_ident", "key"] },
};
const matchSource = (b: string): string => (
  { id_field: tx("ID field"), reqif: tx("ReqIF identifier"), reqif_ident: tx("ReqIF ID attribute"), key: tx("Item key") } as Record<string, string>
)[b] ?? b;

/** Upload (or fetch), analyse, map source kinds onto item and link types, preview, import. */
function ImportWizard({ wizard, onClose }: { wizard: Wizard; onClose: () => void }) {
  const { key, model } = useProjectCtx();
  const qc = useQueryClient();
  const [file, setFile] = useState<File | null>(null);
  const [files, setFiles] = useState<File[]>([]);
  const [doc, setDoc] = useState<string | null>(null);
  const [refresh, setRefresh] = useState(false);
  const [match, setMatch] = useState<MatchMode>("ids");
  const [differing, setDiffering] = useState(false);
  const [fetchFirst, setFetchFirst] = useState(true);
  const [cleanup, setCleanup] = useState(wizard.cleanup ?? false);
  const [types, setTypes] = useState<Record<string, string>>({});
  const [relations, setRelations] = useState<Record<string, string>>({});
  const [result, setResult] = useState<ConnectorResult | null>(null);
  const [busy, setBusy] = useState<"preview" | "import" | null>(null);
  const simulink = wizard.system === "simulink";
  const needsFile = wizard.system !== "sysml" && !wizard.line;
  const hasFile = simulink ? files.length > 0 : file !== null;
  const docTypes = model.config.item_types.filter((t) => t.document).map((t) => t.key);
  const mapping = { types, relations, ...(doc ? { document: doc } : {}), ...(wizard.system === "sysml" ? { match: match === "off" ? "off" : { ...MATCH_BY[match], ...(differing ? { differing: true } : {}) } } : {}) };
  // what the preview on screen was made with: an import may only apply exactly that (a changed mapping, matching
  // option or "read again" would otherwise import something nobody has seen)
  const settings = JSON.stringify([mapping, refresh]);
  const [previewedWith, setPreviewedWith] = useState<string | null>(null);
  const stale = result !== null && previewedWith !== settings;
  async function run(dryRun: boolean) {
    setBusy(dryRun ? "preview" : "import");
    try {
      let r: ConnectorResult;
      if (wizard.system === "sysml") {
        r = await api.post<ConnectorResult>(`/projects/${key}/connectors/sysml/import`, { mapping, dry_run: dryRun, refresh });
      } else if (simulink && wizard.line) {
        // the import applies the commit the preview showed: fetching happens with the preview only
        r = await api.post<ConnectorResult>(`/projects/${key}/connectors/simulink/lines/${wizard.line.id}/sync`,
          { mapping, dry_run: dryRun, fetch: dryRun && fetchFirst, cleanup });
      } else if (simulink) {
        const form = new FormData();
        files.forEach((f) => form.append("files", f));
        form.append("dry_run", dryRun ? "true" : "false");
        form.append("cleanup", cleanup ? "true" : "false");
        form.append("mapping", JSON.stringify(mapping));
        r = await api.upload<ConnectorResult>(`/projects/${key}/connectors/simulink/import`, form);
      } else {
        const form = new FormData();
        form.append("file", file!);
        form.append("dry_run", dryRun ? "true" : "false");
        form.append("mapping", JSON.stringify(mapping));
        if (wizard.kind) form.append("kind", wizard.kind);
        r = await api.upload<ConnectorResult>(`/projects/${key}/connectors/${wizard.system}/import`, form);
      }
      setResult(r);
      if (dryRun) setPreviewedWith(settings);
      if (!dryRun && r.applied) {
        notifications.show({ color: "teal", message: tx("Imported: {created} created, {updated} updated, {links} links", r.summary)
          + (r.summary.matched ? tx(", {matched} linked to existing items", r.summary) : "") });
        qc.invalidateQueries({ queryKey: pk(key) });
        onClose();
      }
    } catch (e) {
      notifications.show({ color: "red", title: tx("Import failed"), message: e instanceof ApiError ? e.message : String(e) });
    } finally {
      setBusy(null);
    }
  }
  const typeOptions = [{ value: SKIP, label: tx("— skip —") }, ...model.config.item_types.map((t) => ({ value: t.key, label: tm(t.label) }))];
  const linkOptions = [{ value: SKIP, label: tx("— skip —") }, ...model.config.link_types.flatMap((l) => [
    { value: l.key, label: tm(l.label) }, { value: `${l.key}:reverse`, label: tx("{label} (reverse)", { label: tm(l.label) }) }])];
  return (
    <Modal opened onClose={onClose} title={wizard.title} size="xl">
      <Stack data-testid="conn-wizard">
        {needsFile && !simulink && (
          <FileInput label={tx("File")} placeholder={wizard.system === "ea" ? ".qea, .qeax, .xmi" : ".xlsx, .csv"} value={file} clearable
            onChange={(f) => { setFile(f); setResult(null); }} accept={wizard.system === "ea" ? ".qea,.qeax,.xmi,.xml,.eap,.eapx" : ".xlsx,.xlsm,.csv"} data-testid="conn-file" />
        )}
        {needsFile && simulink && (
          <FileInput multiple label={tx("Files")} placeholder=".slx, .slmx, .slreqx" value={files} clearable
            description={tx("One model (.slx, saved by MATLAB R2026a or R2026b) with its link set (~mdl.slmx) and the requirement sets it links to (.slreqx).")}
            onChange={(f) => { setFiles(f); setResult(null); }} accept=".slx,.slmx,.slreqx" data-testid="conn-file" />
        )}
        {simulink && wizard.line && (
          <Text size="sm" c="dimmed">{wizard.line.repository ?? "?"} · {wizard.line.path} @ {wizard.line.branch ?? tx("default branch")}</Text>
        )}
        {simulink && wizard.line && <Checkbox label={tx("Fetch the repository first (otherwise the branch as last fetched)")} checked={fetchFirst}
          onChange={(e) => { setFetchFirst(e.currentTarget.checked); setResult(null); }} data-testid="simulink-fetch" />}
        {simulink && <Checkbox label={tx("Delete the items of elements that left the model (protected, frozen and released items are kept)")} checked={cleanup}
          onChange={(e) => { setCleanup(e.currentTarget.checked); setResult(null); }} data-testid="simulink-cleanup" />}
        {wizard.system === "sysml" && <Checkbox label={tx("Read the model again from the server (otherwise a copy of the last hour is used)")} checked={refresh} onChange={(e) => setRefresh(e.currentTarget.checked)} />}
        {wizard.system === "sysml" && (
          <Select label={tx("Items that exist already")} data={[
            { value: "ids", label: tx("Link them by requirement id (ID field, ReqIF identifier)") },
            { value: "all", label: tx("Also by ReqIF ID attribute and by item key") },
            { value: "off", label: tx("Always create new items") },
          ]} value={match} allowDeselect={false} onChange={(v) => setMatch((v as MatchMode) ?? "ids")} data-testid="conn-match" w={460}
          description={tx("A matching item is linked and left as it is; the preview lists every match before anything is written.")} />
        )}
        {wizard.system === "sysml" && match !== "off" && (
          <Checkbox label={tx("Also link when the text is not the same as in the model")} checked={differing} onChange={(e) => setDiffering(e.currentTarget.checked)}
            description={tx("Otherwise an id alone does not link an item: the text must agree too, so a coincidence of ids cannot merge two different requirements.")}
            data-testid="conn-match-differing" />
        )}
        {wizard.system === "ea" && docTypes.length > 0 && (
          <ItemPicker label={tx("Put new requirements into document (optional)")} types={docTypes} value={doc} onChange={setDoc} w={420} testId="conn-doc"
            description={tx("Headings are created for the EA packages.")} />
        )}
        {result && (
          <>
            <Text fw={600} size="sm">{tx("Element types")}</Text>
            <Table.ScrollContainer minWidth={600}>
              <Table verticalSpacing={4} data-testid="conn-types">
                <Table.Thead><Table.Tr><Table.Th>{tx("In the source")}</Table.Th><Table.Th w={70} ta="right">{tx("Count")}</Table.Th><Table.Th w={240}>{tx("Import as")}</Table.Th></Table.Tr></Table.Thead>
                <Table.Tbody>
                  {result.analysis.types.map((t) => (
                    <Table.Tr key={t.kind}>
                      <Table.Td><Text size="sm" fw={500}>{t.kind}</Text><Text size="xs" c="dimmed" truncate>{t.sample}</Text>
                        {Object.entries(t.attributes).length > 0 && <Text size="xs" c="dimmed">{Object.entries(t.attributes).map(([a, f]) => f ? `${a} → ${f}` : a).join(" · ")}</Text>}</Table.Td>
                      <Table.Td ta="right">{t.count}</Table.Td>
                      <Table.Td><Select size="xs" data={typeOptions} value={types[t.kind] ?? t.mapped ?? SKIP} allowDeselect={false}
                        onChange={(v) => setTypes({ ...types, [t.kind]: v ?? SKIP })} data-testid={`map-type-${t.kind}`} /></Table.Td>
                    </Table.Tr>
                  ))}
                </Table.Tbody>
              </Table>
            </Table.ScrollContainer>
            {result.analysis.relations.length > 0 && <>
              <Text fw={600} size="sm">{tx("Relations")}</Text>
              <Table verticalSpacing={4} data-testid="conn-relations">
                <Table.Tbody>
                  {result.analysis.relations.map((r) => (
                    <Table.Tr key={r.kind}>
                      <Table.Td><Text size="sm">{r.kind}</Text></Table.Td><Table.Td w={70} ta="right">{r.count}</Table.Td>
                      <Table.Td w={240}><Select size="xs" data={linkOptions} value={relations[r.kind] ?? r.mapped ?? SKIP} allowDeselect={false}
                        onChange={(v) => setRelations({ ...relations, [r.kind]: v ?? SKIP })} /></Table.Td>
                    </Table.Tr>
                  ))}
                </Table.Tbody>
              </Table>
            </>}
            {(result.matches ?? []).length > 0 && <>
              <Text fw={600} size="sm">{tx("Existing items that are linked instead of created again")}</Text>
              <Table.ScrollContainer minWidth={600}>
                <Table verticalSpacing={4} data-testid="conn-matches">
                  <Table.Thead><Table.Tr><Table.Th w={110}>{tx("Id")}</Table.Th><Table.Th>{tx("In the source")}</Table.Th><Table.Th>{tx("Item in the project")}</Table.Th><Table.Th w={160}>{tx("Found by")}</Table.Th></Table.Tr></Table.Thead>
                  <Table.Tbody>
                    {result.matches.map((m) => (
                      <Table.Tr key={m.element} data-testid={`match-${m.id}`}>
                        <Table.Td><Text size="sm" fw={500}>{m.id}</Text></Table.Td>
                        <Table.Td><Text size="sm" truncate maw={220}>{m.name}</Text></Table.Td>
                        <Table.Td><Text size="sm" truncate maw={260}>{m.item} · {m.title}</Text>
                          {m.differs && <Badge size="xs" color="orange" variant="light">{tx("text differs, item kept")}</Badge>}</Table.Td>
                        <Table.Td><Text size="xs">{m.by.split("+").map(matchSource).join(" + ")}</Text></Table.Td>
                      </Table.Tr>
                    ))}
                  </Table.Tbody>
                </Table>
              </Table.ScrollContainer>
            </>}
            <Alert color={result.errors.length ? "red" : "blue"} data-testid="conn-preview">
              <Text size="sm" fw={600}>{tx("Preview: {created} new, {updated} updated, {unchanged} unchanged, {links} links", result.summary)}
                {result.summary.matched ? tx(", {matched} linked to existing items", result.summary) : ""}
                {result.summary.conflicts ? tx(", {conflicts} conflict(s)", result.summary) : ""}{result.summary.frozen ? tx(", {frozen} frozen", result.summary) : ""}
                {result.summary.protected ? tx(", {protected} protected", result.summary) : ""}{result.summary.removed ? tx(", {removed} no longer in the model", result.summary) : ""}
                {result.summary.links_removed ? tx(", {links_removed} links removed", result.summary) : ""}</Text>
              {result.commit && <Text size="xs" data-testid="conn-commit">{tx("Commit {commit} on {branch} · MATLAB {release}", { commit: result.commit.slice(0, 10), branch: result.branch ?? "", release: result.release ?? "?" })}</Text>}
              {[...result.errors, ...result.warnings].slice(0, 12).map((w, i) => <Text key={i} size="xs">{w}</Text>)}
            </Alert>
            {stale && <Alert color="orange" data-testid="conn-stale">{tx("The settings changed after this preview. Preview again: only what the preview shows is imported.")}</Alert>}
          </>
        )}
        <Group justify="flex-end">
          <Button variant="default" onClick={onClose}>{tx("Cancel")}</Button>
          <Button variant={result ? "default" : "filled"} onClick={() => run(true)} disabled={needsFile && !hasFile} loading={busy === "preview"} data-testid="conn-preview-run">{result ? tx("Preview again") : tx("Analyse")}</Button>
          <Button onClick={() => run(false)} disabled={!result || result.errors.length > 0 || stale} loading={busy === "import"} data-testid="conn-apply">{tx("Import")}</Button>
        </Group>
      </Stack>
    </Modal>
  );
}

function WritebackModal({ onClose }: { onClose: () => void }) {
  const { key } = useProjectCtx();
  const [file, setFile] = useState<File | null>(null);
  const [packages, setPackages] = useState<{ id: string; name: string; path: string }[] | null>(null);
  const [pkg, setPkg] = useState<string | null>(null);
  const [ql, setQl] = useState("");
  const [busy, setBusy] = useState(false);
  async function load(f: File | null) {
    setFile(f);
    setPackages(null);
    if (!f) return;
    const form = new FormData();
    form.append("file", f);
    form.append("dry_run", "true");
    try {
      const r = await api.upload<ConnectorResult>(`/projects/${key}/connectors/ea/import`, form);
      setPackages(r.analysis.packages);
    } catch (e) {
      notifications.show({ color: "red", message: e instanceof ApiError ? e.message : String(e) });
    }
  }
  async function write() {
    setBusy(true);
    try {
      const form = new FormData();
      form.append("file", file!);
      form.append("package", pkg!);
      if (ql.trim()) form.append("ql", ql.trim());
      const res = await fetch(`/api/v1/projects/${key}/connectors/ea/writeback`, { method: "POST", body: form, credentials: "same-origin", headers: { "Accept-Language": locale() } });
      if (!res.ok) throw new Error((await res.json()).error?.message ?? res.statusText);
      const counts = JSON.parse(res.headers.get("X-Ariadne-Counts") ?? "{}");
      const blob = await res.blob();
      const a = document.createElement("a");
      a.href = URL.createObjectURL(blob);
      a.download = fileNameOf(res, file!.name.replace(/\.(qea|qeax)$/i, "") + "-ariadne.qea");
      a.click();
      notifications.show({ color: "teal", message: tx("Model written: {created} created, {updated} updated, {connectors} connectors", counts) });
      onClose();
    } catch (e) {
      notifications.show({ color: "red", message: String((e as Error).message) });
    } finally {
      setBusy(false);
    }
  }
  return (
    <Modal opened onClose={onClose} title={tx("Write back into an Enterprise Architect model")} size="lg">
      <Stack data-testid="conn-writeback">
        <Text size="sm" c="dimmed">{tx("Ariadne writes into a copy of your .qea model: elements it knows by GUID are updated, new items are created in the chosen package, traces become connectors. Open the downloaded file in EA.")}</Text>
        <FileInput label={tx("EA model (.qea / .qeax)")} value={file} onChange={load} accept=".qea,.qeax" data-testid="wb-file" />
        {file && !packages && <Loader size="sm" />}
        {packages && <Select label={tx("Package for new elements")} searchable data={packages.map((p) => ({ value: p.id, label: p.path }))} value={pkg} onChange={setPkg} data-testid="wb-package" />}
        <TextInput label={tx("Which items (query, optional)")} placeholder="type:system_requirement" value={ql} onChange={(e) => setQl(e.currentTarget.value)}
          description={tx("Empty: all requirements, elements, functions, interfaces and tests")} />
        <Group justify="flex-end">
          <Button variant="default" onClick={onClose}>{tx("Cancel")}</Button>
          <Button onClick={write} disabled={!file || !pkg} loading={busy} data-testid="wb-run">{tx("Write and download")}</Button>
        </Group>
      </Stack>
    </Modal>
  );
}
