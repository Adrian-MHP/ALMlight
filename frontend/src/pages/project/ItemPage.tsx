import { useState } from "react";
import {
  Alert, Anchor, Badge, Box, Breadcrumbs, Button, Card, Center, Grid, Group, Loader, Menu, Modal, Stack, Tabs, Text, TextInput, Title,
  Tooltip,
} from "@mantine/core";
import {
  IconArrowBackUp, IconDots, IconHistory, IconDownload, IconEdit, IconFileText, IconGitBranch, IconLock, IconPrinter, IconSitemap, IconTrash,
} from "@tabler/icons-react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { api, downloadUrl } from "@/api/client";
import { useItem, useItemApprovals, useLinks, useProjectMutation, useTransitions, useVersion } from "@/api/hooks";
import type { ItemDetail, TransitionOption, Version } from "@/api/types";
import { ApprovalCard } from "@/components/ApprovalCard";
import { StateBadge, TypeBadge } from "@/components/badges";
import { MarkingBadge } from "@/components/MarkingBanner";
import { FieldsView } from "@/components/FieldsForm";
import { ItemPicker } from "@/components/ItemPicker";
import { PrintLabelsDialog } from "@/components/PrintLabelsDialog";
import { RichText } from "@/components/rich/RichText";
import { LiveEditor, ParticipantAvatars } from "@/collab/LiveEditor";
import { useLive, usePresenceLocation } from "@/live/LiveProvider";
import { StepsView } from "@/components/TestSteps";
import { WatchButton } from "@/components/WatchButton";
import { WhereUsedTab } from "./item/WhereUsedTab";
import { NotFound } from "@/components/NotFound";
import { ActionPrompt } from "@/components/PasswordPrompt";
import { fmtDateTime } from "@/lib/format";
import { itemMarking } from "@/lib/marking";
import { CATEGORY_COLORS } from "@/lib/model";
import { useRemember } from "@/lib/recent";
import { ItemFormModal } from "./ItemFormModal";
import { WorkflowViewer } from "@/components/WorkflowViewer";
import { useProjectCtx } from "./ProjectLayout";
import { LinksTab } from "./item/LinksTab";
import { HistoryTab } from "./item/HistoryTab";
import { ImpactTab } from "./item/ImpactTab";
import { AttachmentsTab } from "./item/AttachmentsTab";
import { CommentsTab } from "./item/CommentsTab";
import { DevelopmentTab } from "./item/DevelopmentTab";
import { VerificationTab } from "./item/VerificationTab";
import { RecordsTab } from "./item/RecordsTab";
import { TestHistoryTab } from "./item/TestHistoryTab";
import { RunOverview } from "./item/RunOverview";
import { TemplateRuleTab } from "./RunTemplates";
import { TimeTab } from "./item/TimeTab";
import { StructureTree } from "./StructurePage";
import { tm, tx } from "@/lib/i18n";

export function ItemPage() {
  const { itemKey = "" } = useParams();
  const { key, model, project } = useProjectCtx();
  const { data: item, isLoading, isError } = useItem(key, itemKey.toUpperCase());
  const [vparams] = useSearchParams();
  const requested = vparams.get("version") ? Number(vparams.get("version")) : null;
  const viewVersion = useVersion(key, itemKey.toUpperCase(), requested).data ?? null;
  const [params, setParams] = useSearchParams();
  const [editing, setEditing] = useState(false);
  const live = useLive();
  usePresenceLocation(key, { item: item?.key ?? null, editing: editing && item ? item.key : null });
  useRemember(item ? { project: key, key: item.key, title: item.title, kind: "item" } : null);
  if (isLoading) return <Center mt={80}><Loader /></Center>;
  if (isError || !item) return <NotFound message={tx("Item {itemKey} not found.", { itemKey: itemKey })} />;
  const typeDef = model.type(item.type_key);
  const tab = params.get("tab") ?? "overview";
  const versionNo = params.get("version") && Number(params.get("version")) !== item.version_no ? Number(params.get("version")) : null;
  const sem = model.config.semantics;
  const verifiable = model.link(sem.verifies_link)?.targets.some((t) => t === "*" || t === item.type_key) ?? false;
  const isRun = sem.test_run_type === item.type_key;
  const hasTestHistory = sem.test_case_types.includes(item.type_key) && !!sem.test_run_type && !!model.type(sem.test_run_type);
  const isTemplate = !!sem.test_run_template_type && sem.test_run_template_type === item.type_key;
  const timed = item.type_key === sem.task_type || !!typeDef?.fields.some((f) => f.key === sem.estimate_field);
  const hasStructure = model.config.link_types.some((lt) => lt.structural && lt.sources.includes(item.type_key));
  const canBeUsed = model.structureTargets.includes(item.type_key);
  const itemLevel = itemMarking(model.config, project, item);
  return (
    <>
      <Breadcrumbs mb="xs" separator="›">
        <Anchor component={Link} to={`/p/${key}`} size="sm">{key}</Anchor>
        <Anchor component={Link} to={`/p/${key}/items?type=${item.type_key}`} size="sm">{typeDef?.label ?? item.type_key}</Anchor>
        <Text size="sm" className="item-key">{item.key}</Text>
      </Breadcrumbs>
      <Group justify="space-between" align="flex-start" mb="sm" wrap="wrap" className="object-header">
        <Group gap="sm" align="flex-start" wrap="nowrap" style={{ minWidth: 0, flex: 1 }}>
        <Box className="type-tile" style={{ background: `var(--mantine-color-${typeColor(typeDef?.color, typeDef?.category)}-7)` }}>
          {(typeDef?.label ?? item.type_key).slice(0, 2).toUpperCase()}
        </Box>
        <Stack gap={6} style={{ minWidth: 0, flex: 1 }}>
          <Group gap="xs">
            <Text className="item-key" size="lg" data-testid="item-key">{item.key}</Text>
            <TypeBadge typeKey={item.type_key} />
            <StateBadge item={item} size="md" />
            {itemLevel && <MarkingBadge level={itemLevel} />}
            <Tooltip label={tx("Revision.iteration — revisions are released generations, iterations are saves in between")}>
              <Badge variant="default" className="mono" data-testid="item-version">{item.version}</Badge>
            </Tooltip>
            {item.released_version && item.released_version !== item.version && (
              <Badge variant="light" color="green">{tx("released: {released_version}", { released_version: item.released_version })}</Badge>
            )}
            {typeDef?.change_controlled && (
              <Tooltip label={tx("Change-controlled: new revisions need a change order")}>
                <Badge variant="outline" color="orange" leftSection={<IconLock size={10} />}>{tx("change-controlled")}</Badge>
              </Tooltip>
            )}
            {item.change_order && (
              <Badge variant="light" color="orange" component={Link} to={`/p/${key}/items/${item.change_order}`} className="clickable">
                {tx("under {change_order}", { change_order: item.change_order })}</Badge>
            )}
          </Group>
          <Title order={2} size="h3" data-testid="item-title-heading">{versionNo !== null && viewVersion ? viewVersion.title : item.title}</Title>
          <Group gap="xs">
            <Text size="xs" c="dimmed">
              {tx("Owner {display_name} · created {created_at} by {display_name1} · updated {updated_at} by {display_name2}", { display_name: item.owner?.display_name ?? "–", created_at: fmtDateTime(item.created_at), display_name1: item.created_by?.display_name ?? "–", updated_at: fmtDateTime(item.updated_at), display_name2: item.updated_by?.display_name ?? "–" })}</Text>
            <ParticipantAvatars size={20} people={uniqueUsers(live.presence(key).filter((u) => u.item === item.key || u.editing === item.key))} />
          </Group>
        </Stack>
        </Group>
        <WorkflowBar item={item} />
      </Group>
      {versionNo !== null && <VersionBanner item={item} versionNo={versionNo} version={viewVersion} />}
      <PendingApprovals itemKey={item.key} />
      <Tabs value={tab} onChange={(v) => { const p = new URLSearchParams(params); p.set("tab", v ?? "overview"); setParams(p, { replace: true }); }} keepMounted={false}>
        <Tabs.List mb="md">
          <Tabs.Tab value="overview">{tx("Overview")}</Tabs.Tab>
          <Tabs.Tab value="links" data-testid="tab-links"><LinksTabLabel itemKey={item.key} /></Tabs.Tab>
          <Tabs.Tab value="impact" data-testid="tab-impact">{tx("Impact")}</Tabs.Tab>
          {hasStructure && <Tabs.Tab value="structure">{tx("Structure")}</Tabs.Tab>}
          {canBeUsed && <Tabs.Tab value="where-used" data-testid="tab-where-used">{tx("Where used")}</Tabs.Tab>}
          {verifiable && <Tabs.Tab value="verification" data-testid="tab-verification">{tx("Verification")}</Tabs.Tab>}
          {isRun && <Tabs.Tab value="records" data-testid="tab-records">{tx("Test records")}</Tabs.Tab>}
          {hasTestHistory && <Tabs.Tab value="test-history" data-testid="tab-test-history">{tx("Test history")}</Tabs.Tab>}
          {isTemplate && <Tabs.Tab value="rule" data-testid="tab-rule">{tx("Selection rule")}</Tabs.Tab>}
          {timed && <Tabs.Tab value="time" data-testid="tab-time">{tx("Time")}</Tabs.Tab>}
          <Tabs.Tab value="history" data-testid="tab-history">{tx("History")}</Tabs.Tab>
          <Tabs.Tab value="approvals">{tx("Approvals")}</Tabs.Tab>
          <Tabs.Tab value="files" data-testid="tab-files">
            <Group gap={4} wrap="nowrap">{tx("Files")}{item.attachments.length > 0 && <Badge size="xs" circle color={item.attachments.some((a) => a.checked_out_by) ? "orange" : undefined}>{item.attachments.length}</Badge>}</Group>
          </Tabs.Tab>
          <Tabs.Tab value="comments">{tx("Comments")}</Tabs.Tab>
          <Tabs.Tab value="development">{tx("Development")}</Tabs.Tab>
        </Tabs.List>
        <Tabs.Panel value="overview"><Overview item={item} version={versionNo !== null ? viewVersion : null} editing={editing} setEditing={setEditing} /></Tabs.Panel>
        <Tabs.Panel value="links"><LinksTab item={item} /></Tabs.Panel>
        <Tabs.Panel value="impact"><ImpactTab item={item} /></Tabs.Panel>
        {hasStructure && <Tabs.Panel value="structure"><Card withBorder><StructureTree rootKey={item.key} /></Card></Tabs.Panel>}
        {canBeUsed && <Tabs.Panel value="where-used"><WhereUsedTab item={item} /></Tabs.Panel>}
        {verifiable && <Tabs.Panel value="verification"><VerificationTab item={item} /></Tabs.Panel>}
        {isRun && <Tabs.Panel value="records"><RecordsTab item={item} /></Tabs.Panel>}
        {hasTestHistory && <Tabs.Panel value="test-history"><TestHistoryTab item={item} /></Tabs.Panel>}
        {isTemplate && <Tabs.Panel value="rule"><TemplateRuleTab item={item} /></Tabs.Panel>}
        {timed && <Tabs.Panel value="time"><TimeTab item={item} /></Tabs.Panel>}
        <Tabs.Panel value="history"><HistoryTab item={item} /></Tabs.Panel>
        <Tabs.Panel value="approvals"><ApprovalsTab itemKey={item.key} /></Tabs.Panel>
        <Tabs.Panel value="files"><AttachmentsTab item={item} /></Tabs.Panel>
        <Tabs.Panel value="comments"><CommentsTab item={item} /></Tabs.Panel>
        <Tabs.Panel value="development"><DevelopmentTab item={item} /></Tabs.Panel>
      </Tabs>
    </>
  );
}

function typeColor(color?: string | null, category?: string | null): string {
  return color ?? CATEGORY_COLORS[category ?? "other"] ?? "gray";
}

function uniqueUsers(list: { user_id: string; name: string; color: string; editing: string | null }[]) {
  const m = new Map<string, { id: string; name: string; color: string; editing: boolean }>();
  for (const u of list) {
    const prev = m.get(u.user_id);
    m.set(u.user_id, { id: u.user_id, name: u.name, color: u.color, editing: (prev?.editing ?? false) || !!u.editing });
  }
  return Array.from(m.values());
}

function LinksTabLabel({ itemKey }: { itemKey: string }) {
  const { key } = useProjectCtx();
  const links = useLinks(key, itemKey).data ?? [];
  const suspects = links.filter((l) => l.suspect).length;
  return (
    <Group gap={4} wrap="nowrap">
      {tx("Links")}
      {links.length > 0 && <Badge size="xs" circle>{links.length}</Badge>}
      {suspects > 0 && <Badge size="xs" color="orange" circle>{suspects}</Badge>}
    </Group>
  );
}

function Overview({ item, version, editing, setEditing }: {
  item: ItemDetail; version?: Version | null; editing: boolean; setEditing: (v: boolean) => void;
}) {
  const { key, model, can } = useProjectCtx();
  const live = useLive();
  const defs = model.type(item.type_key)?.fields ?? [];
  const canWrite = can("contributor") && !item.lifecycle.frozen;
  const editors = live.presence(key).filter((u) => u.editing === item.key);
  if (version) item = { ...item, title: version.title, description: version.description, fields: version.fields, applicability: version.applicability };
  const texts = defs.filter((f) => f.type === "text" && item.fields[f.key]);
  const isRun = model.config.semantics.test_run_type === item.type_key && !version;
  return (
    <>
    {isRun && <RunOverview item={item} />}
    <Grid>
      <Grid.Col span={{ base: 12, lg: 8 }}>
        <Card withBorder mb="md" className="text-card">
          {editing && !version ? (
            <LiveEditor target={item} projectKey={key} canWrite={canWrite} onClose={() => setEditing(false)} />
          ) : (
            <>
              <Group justify="space-between" mb={6}>
                <Group gap={6}>
                  <Text size="xs" c="dimmed" tt="uppercase" fw={600}>{tx("Text")}</Text>
                  {editors.length > 0 && (
                    <Badge size="xs" color="orange" variant="light" data-testid="item-editing-badge">
                      {tx("{editors} editing live", { editors: editors.map((u) => u.name).join(", ") })}</Badge>
                  )}
                </Group>
                {!version && (
                  <Button size="xs" variant="light" leftSection={<IconEdit size={14} />} onClick={() => setEditing(true)}
                    data-testid="edit-text">{canWrite ? (editors.length ? tx("Join live editing") : tx("Edit text")) : tx("Live view")}</Button>
                )}
              </Group>
              <RichText html={item.description} testId="item-description-view" />
            </>
          )}
        </Card>
        {texts.map((f) => (
          <Card withBorder mb="md" key={f.key}>
            <Text size="xs" c="dimmed" mb={4}>{f.label}</Text>
            <Text size="sm" style={{ whiteSpace: "pre-wrap" }}>{item.fields[f.key] as string}</Text>
          </Card>
        ))}
        {model.workflow(item.type_key) && !version && (
          <Card withBorder mb="md" data-testid="workflow-card">
            <Text size="xs" c="dimmed" tt="uppercase" fw={600} mb={6}>{tx("Workflow · {label}", { label: model.workflow(item.type_key)?.label })}</Text>
            <WorkflowViewer projectKey={key} item={item} model={model} />
          </Card>
        )}
        {defs.filter((f) => f.type === "steps").map((f) => (
          <Card withBorder mb="md" key={f.key}>
            <Text size="xs" c="dimmed" mb={6} tt="uppercase" fw={600}>{f.label}</Text>
            <StepsView steps={(item.fields[f.key] as { step: string; expected: string }[]) ?? []} />
          </Card>
        ))}
      </Grid.Col>
      <Grid.Col span={{ base: 12, lg: 4 }}>
        <Card withBorder>
          <Stack gap="sm">
            <FieldsView defs={defs} values={item.fields} />
            <div>
              <Text size="xs" c="dimmed">{tx("Applicability")}</Text>
              {item.applicability ? <Text size="sm" className="mono" data-testid="value-applicability">{item.applicability}</Text>
                : <Text size="sm">{tx("All variants")}</Text>}
            </div>
          </Stack>
        </Card>
      </Grid.Col>
    </Grid>
    </>
  );
}

function PendingApprovals({ itemKey }: { itemKey: string }) {
  const { key } = useProjectCtx();
  const pending = (useItemApprovals(key, itemKey).data ?? []).filter((r) => r.status === "pending");
  if (!pending.length) return null;
  return <Stack gap="xs" mb="md">{pending.map((r) => <ApprovalCard key={r.id} req={r} showItem={false} />)}</Stack>;
}

function ApprovalsTab({ itemKey }: { itemKey: string }) {
  const { key } = useProjectCtx();
  const reqs = useItemApprovals(key, itemKey).data ?? [];
  if (!reqs.length) return <Text c="dimmed">{tx("No approvals requested yet.")}</Text>;
  return <Stack gap="xs">{reqs.map((r) => <ApprovalCard key={r.id} req={r} showItem={false} />)}</Stack>;
}

function WorkflowBar({ item }: { item: ItemDetail }) {
  const { key, model, can } = useProjectCtx();
  const navigate = useNavigate();
  const transitions = useTransitions(key, item.key).data ?? [];
  const [editing, setEditing] = useState(false);
  const [labeling, setLabeling] = useState(false);
  const [pending, setPending] = useState<TransitionOption | null>(null);
  const [revising, setRevising] = useState(false);
  const typeDef = model.type(item.type_key);
  const run = useProjectMutation(key, (v: { t: string; comment: string; password: string }) =>
    api.post<{ status: string }>(`/projects/${key}/items/${item.key}/transitions/${v.t}`, { comment: v.comment || null, password: v.password || null }), {
    success: (r) => (r.status === "approval_requested" ? tx("Approval requested") : tx("State changed")),
    onSuccess: () => setPending(null),
  });
  const del = useProjectMutation(key, () => api.del(`/projects/${key}/items/${item.key}`), {
    success: tx("{key} deleted", { key: item.key }), onSuccess: () => navigate(`/p/${key}/items`),
  });

  function start(t: TransitionOption) {
    if (t.comment_required || t.signature) setPending(t);
    else run.mutate({ t: t.key, comment: "", password: "" });
  }

  return (
    <Group gap="xs" wrap="wrap" data-testid="workflow-bar">
      <WatchButton projectKey={key} itemKey={item.key} document={!!typeDef?.document} />
      {transitions.map((t) => {
        const tip = t.blocked_by.length ? t.blocked_by.join(" · ") : t.approval
          ? tx("Needs {count} approval(s) by {roles}{v}", { count: t.approval.count, roles: t.approval.roles.join("/"), v: t.approval.signature ? tx(" with e-signature") : "" })
          : `→ ${tm(t.to_label)}`;
        return (
          <Tooltip key={t.key} label={tip} multiline maw={320}>
            <Button size="sm" variant={t.approval ? "filled" : "light"} disabled={!t.allowed || !!t.pending_request_id}
              onClick={() => start(t)} loading={run.isPending && run.variables?.t === t.key} data-testid={`transition-${t.key}`}>
              {tm(t.label)}{t.pending_request_id ? tx(" (pending)") : ""}
            </Button>
          </Tooltip>
        );
      })}
      {item.lifecycle.released && typeDef?.workflow && can("contributor") && (
        <Tooltip label={tx("Start a new revision; the released revision stays valid until the new one is released")}>
          <Button size="sm" variant="light" color="orange" leftSection={<IconGitBranch size={16} />} onClick={() => setRevising(true)}
            data-testid="revise">{tx("Revise")}</Button>
        </Tooltip>
      )}
      {can("contributor") && (
        <Tooltip label={item.lifecycle.frozen ? tx("Frozen in state '{label}'", { label: tm(item.lifecycle.label) }) : tx("Edit title, attributes and applicability (creates a new iteration)")}>
          <Button size="sm" variant="default" leftSection={<IconEdit size={16} />} disabled={item.lifecycle.frozen}
            onClick={() => setEditing(true)} data-testid="edit-item">{tx("Properties")}</Button>
        </Tooltip>
      )}
      <Menu position="bottom-end">
        <Menu.Target><Button size="sm" variant="default" px={8}><IconDots size={16} /></Button></Menu.Target>
        <Menu.Dropdown>
          {typeDef?.document && <Menu.Item leftSection={<IconFileText size={16} />} component={Link} to={`/p/${key}/documents/${item.key}`}>{tx("Open document view")}</Menu.Item>}
          {model.config.link_types.some((lt) => lt.structural && lt.sources.includes(item.type_key)) &&
            <Menu.Item leftSection={<IconSitemap size={16} />} component={Link} to={`/p/${key}/structure?root=${item.key}`}>{tx("Open in structure")}</Menu.Item>}
          {typeDef?.document && <Menu.Item leftSection={<IconDownload size={16} />} component="a" href={downloadUrl(`/projects/${key}/items/${item.key}/export.docx`)}>{tx("Export Word")}</Menu.Item>}
          {typeDef?.document && <Menu.Item leftSection={<IconDownload size={16} />} component="a" href={downloadUrl(`/projects/${key}/items/${item.key}/export.pdf`)}>{tx("Export PDF")}</Menu.Item>}
          <Menu.Item leftSection={<IconDownload size={16} />} component="a" href={downloadUrl(`/projects/${key}/items/${item.key}/reqif`)}>{tx("Export ReqIF (sub-tree)")}</Menu.Item>
          <Menu.Item leftSection={<IconPrinter size={16} />} onClick={() => setLabeling(true)} data-testid="item-print-label">{tx("Print label")}</Menu.Item>
          {can("manager") && !item.released_version && (
            <Menu.Item color="red" leftSection={<IconTrash size={16} />} onClick={() => { if (confirm(tx("Delete {key}?", { key: item.key }))) del.mutate(undefined); }}>{tx("Delete")}</Menu.Item>
          )}
        </Menu.Dropdown>
      </Menu>
      <ItemFormModal opened={editing} onClose={() => setEditing(false)} item={item} />
      {labeling && <PrintLabelsDialog opened onClose={() => setLabeling(false)} source={{ keys: [item.key] }} scopeText={tx("Label for {key}", { key: item.key })} />}
      {pending && (
        <ActionPrompt opened onClose={() => setPending(null)} title={tm(pending.label)} signature={pending.signature}
          commentRequired={pending.comment_required} meaning={`${tm(pending.label)}: ${item.key} ${item.version} → ${tm(pending.to_label)}`}
          loading={run.isPending} onConfirm={(r) => run.mutate({ t: pending.key, comment: r.comment, password: r.password })} />
      )}
      <ReviseModal opened={revising} onClose={() => setRevising(false)} item={item} />
    </Group>
  );
}

function ReviseModal({ opened, onClose, item }: { opened: boolean; onClose: () => void; item: ItemDetail }) {
  const { key, model } = useProjectCtx();
  const [co, setCo] = useState<string | null>(null);
  const [note, setNote] = useState("");
  const controlled = model.type(item.type_key)?.change_controlled;
  const coTypes = model.config.item_types.filter((t) => t.category === "change" &&
    model.workflow(t.key)?.states.some((s) => s.implementation_open)).map((t) => t.key);
  const revise = useProjectMutation(key, () => api.post(`/projects/${key}/items/${item.key}/revise`, { change_order: co, change_note: note || null }), {
    success: tx("New revision started"), onSuccess: onClose,
  });
  return (
    <Modal opened={opened} onClose={onClose} title={tx("Revise {key}", { key: item.key })}>
      <Stack>
        <Text size="sm">
          {tx("Starts the next revision after {revision} in the initial lifecycle state. Revision {revision} stays the released configuration until the new revision is released.", { revision: item.revision })}</Text>
        <ItemPicker label={tx("Change order")} types={coTypes} value={co} onChange={setCo} required={controlled}
          description={controlled ? tx("Required: the change order must be in work and list this item as affected.") : tx("Optional")} testId="revise-co" />
        <TextInput label={tx("Change note (optional)")} value={note} onChange={(e) => setNote(e.currentTarget.value)} />
        <Group justify="flex-end">
          <Button variant="default" onClick={onClose}>{tx("Cancel")}</Button>
          <Button leftSection={<IconArrowBackUp size={16} />} onClick={() => revise.mutate(undefined)} loading={revise.isPending}
            disabled={controlled && !co} data-testid="revise-confirm">{tx("Revise")}</Button>
        </Group>
      </Stack>
    </Modal>
  );
}

/** Read-only view of an older version (time travel for a single item). */
function VersionBanner({ item, versionNo, version }: { item: ItemDetail; versionNo: number; version: Version | null }) {
  const { key, can } = useProjectCtx();
  const navigate = useNavigate();
  const restore = useProjectMutation(key, () => api.post(`/projects/${key}/items/${item.key}/restore`, { version_no: versionNo, expected_version: item.version_no }),
    { success: tx("Restored as a new version"), onSuccess: () => navigate(`/p/${key}/items/${item.key}?tab=history`) });
  const go = (n: number) => navigate(`/p/${key}/items/${item.key}?version=${n}`);
  return (
    <Alert color="violet" mb="md" icon={<IconHistory size={18} />} data-testid="version-banner"
      title={tx("Version {version} — read-only (current: {version1})", { version: version?.version ?? versionNo, version1: item.version })}>
      <Group justify="space-between">
        <Text size="sm">{version ? tx("{kind} by {display_name} on {created_at}{v}", { kind: version.kind, display_name: version.created_by?.display_name ?? "?", created_at: fmtDateTime(version.created_at), v: version.change_note ? ` — ${version.change_note}` : "" }) : tx("Loading…")}</Text>
        <Group gap="xs">
          <Button size="xs" variant="default" disabled={versionNo <= 1} onClick={() => go(versionNo - 1)} data-testid="version-prev">{tx("← Older")}</Button>
          <Button size="xs" variant="default" disabled={versionNo >= item.version_no - 1} onClick={() => go(versionNo + 1)} data-testid="version-next">{tx("Newer →")}</Button>
          <Button size="xs" variant="light" onClick={() => navigate(`/p/${key}/items/${item.key}?tab=history&from=${versionNo}`)}>{tx("Compare with current")}</Button>
          {can("contributor") && !item.lifecycle.frozen && <Button size="xs" variant="light" color="orange" onClick={() => restore.mutate(undefined)} loading={restore.isPending}>{tx("Restore")}</Button>}
          <Button size="xs" onClick={() => navigate(`/p/${key}/items/${item.key}`)} data-testid="version-current">{tx("Current version")}</Button>
        </Group>
      </Group>
    </Alert>
  );
}
