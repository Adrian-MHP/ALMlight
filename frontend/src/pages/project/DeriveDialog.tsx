import { useEffect, useMemo, useState } from "react";
import { Alert, Badge, Button, Card, Checkbox, Group, Loader, Modal, SegmentedControl, Select, Stack, Table, Text } from "@mantine/core";
import { IconAlertTriangle, IconCheck, IconInfoCircle } from "@tabler/icons-react";
import { useMutation } from "@tanstack/react-query";
import { api, ApiError } from "@/api/client";
import { useDerivationRules, useProjectMutation } from "@/api/hooks";
import type { DeriveAction, DeriveEnd, DeriveProposal, DeriveResult, DeriveScope } from "@/api/types";
import { ItemLink } from "@/components/badges";
import { tx } from "@/lib/i18n";
import { useProjectCtx } from "./ProjectLayout";

/** What happens to a proposal, in the order the preview lists it. Only some can be unticked: the others change nothing. */
const ACTIONS: { action: DeriveAction; label: string; color: string; hint: string }[] = [
  { action: "create", label: tx("New"), color: "green", hint: tx("will be created") },
  { action: "update", label: tx("Update"), color: "blue", hint: tx("the source changed; nobody edited the derived item since") },
  { action: "reuse", label: tx("Reuse"), color: "teal", hint: tx("an existing item is used as it is and linked") },
  { action: "conflict", label: tx("Conflict"), color: "orange", hint: tx("edited by a person since it was derived — never overwritten") },
  { action: "frozen", label: tx("Frozen"), color: "yellow", hint: tx("frozen or released — revise it to take over the change") },
  { action: "ambiguous", label: tx("Ambiguous"), color: "red", hint: tx("more than one candidate — nothing is guessed") },
  { action: "skipped", label: tx("Skipped"), color: "gray", hint: tx("not proposed, with the reason") },
  { action: "unchanged", label: tx("Unchanged"), color: "gray", hint: tx("already derived, nothing to do") },
];
const APPLICABLE = new Set<DeriveAction>(["create", "update", "reuse", "unchanged"]);

function end(e: DeriveEnd) {
  return e.key ? <ItemLink item={{ key: e.key }} /> : <Text span size="xs" fs="italic">{tx("new: {title}", { title: e.title })}</Text>;
}

/** Derivation rules (docs/24): the rules of the project's model evaluated over a structure or a selection. The dialog shows
 *  exactly what they propose — grouped by what would happen — and writes only what is ticked when "Apply" is pressed.
 *  Mount it when it is wanted (its state starts fresh every time); it opens itself. */
export function DeriveDialog({ onClose, scope, scopeText, onDone }: {
  onClose: () => void; scope: DeriveScope; scopeText: string; onDone?: () => void;
}) {
  const { key } = useProjectCtx();
  const rules = useDerivationRules(key);
  const [picked, setPicked] = useState<string[] | null>(null);
  const [preview, setPreview] = useState<DeriveResult | null>(null);
  const [applied, setApplied] = useState<DeriveResult | null>(null);
  const [excluded, setExcluded] = useState<Set<string>>(new Set());
  const [error, setError] = useState<string | null>(null);
  const [showUnchanged, setShowUnchanged] = useState(false);
  const [stale, setStale] = useState(false);
  const [source, setSource] = useState<"rules" | "model">("rules");
  const [modelId, setModelId] = useState<string | null>(null);
  const [onlyUnmatched, setOnlyUnmatched] = useState(true);
  const chosen = picked ?? rules.data?.rules.map((r) => r.key) ?? [];
  // an apply names what the person looked at (id -> digest); the server refuses it when anything else would change
  const confirm = () => Object.fromEntries((preview?.proposals ?? []).map((p) => [p.id, p.digest]));
  const info = rules.data?.model ?? null;
  const models = info?.models ?? [];
  const model = models.find((m) => m.id === modelId) ?? models[0] ?? null;
  const viaModel = source === "model";
  // a language-model run names the model; its apply sends back the answers the preview showed, so the model is not asked again
  const modelBody = (dry_run: boolean) => ({ id: model?.id, only_unmatched: onlyUnmatched, ...(dry_run ? {} : { answers: preview?.model_run?.answers }) });
  const body = (dry_run: boolean) => ({
    scope, dry_run, exclude: dry_run ? [] : [...excluded], ...(dry_run ? {} : { confirm: confirm() }),
    ...(viaModel ? { source: "model", model: modelBody(dry_run) } : { rules: chosen }),
  });

  const dry = useMutation<DeriveResult, ApiError, void>({
    mutationFn: () => api.post<DeriveResult>(`/projects/${key}/derivation/run`, body(true)),
    onSuccess: (r) => { setPreview(r); setExcluded(new Set()); setError(null); },
    onError: (e) => { setPreview(null); setError(e.full ?? e.message); },
  });
  const apply = useProjectMutation(key, async () => {
    try {
      return await api.post<DeriveResult>(`/projects/${key}/derivation/run`, body(false));
    } catch (e) {
      if (e instanceof ApiError && e.status === 409) { setStale(true); dry.mutate(); } // the preview is out of date: show the new one
      throw e;
    }
  }, {
    success: (r) => r.applied ? tx("Derived: {created} created, {updated} updated, {links} link(s)", { created: r.done?.created ?? 0, updated: r.done?.updated ?? 0, links: r.done?.links ?? 0 }) : tx("Nothing was applied"),
    onSuccess: (r) => { setApplied(r); if (r.applied) onDone?.(); },
    silentError: true,
  });
  // the first preview of the rules runs as soon as they are known; a language model is asked only when the person says so
  const ready = !!rules.data && rules.data.rules.length > 0;
  useEffect(() => { if (ready) dry.mutate(); }, [ready]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { if (rules.data && !ready && rules.data.model) setSource("model"); }, [rules.data, ready]);
  const pick = (next: "rules" | "model") => { setSource(next); setPreview(null); setError(null); setStale(false); };

  const toggle = (id: string) => setExcluded((cur) => { const next = new Set(cur); if (next.has(id)) next.delete(id); else next.add(id); return next; });
  const groups = useMemo(() => ACTIONS.map((a) => ({ ...a, rows: (preview?.proposals ?? []).filter((p) => p.action === a.action) })).filter((g) => g.rows.length), [preview]);
  const summary = preview?.summary;
  const todo = summary ? summary.create + summary.update + summary.links_create : 0;
  const anyRule = (rules.data?.rules.length ?? 0) > 0;
  const nothing = !!rules.data && !anyRule && !info;

  return (
    <Modal opened onClose={onClose} size="xl" title={tx("Derive from the project's rules")}>
      <Stack gap="sm" data-testid="derive-dialog">
        <Text size="sm" c="dimmed">{scopeText}</Text>
        {rules.isLoading && <Loader size="sm" />}
        {nothing && <Alert color="gray" icon={<IconInfoCircle size={16} />}>{tx("This project's information model has no derivation rules.")}</Alert>}
        {info && anyRule && !applied && (
          <SegmentedControl size="xs" value={source} onChange={(v) => pick(v as "rules" | "model")} data-testid="derive-source"
            data={[{ value: "rules", label: tx("Rules") }, { value: "model", label: tx("Language model") }]} />
        )}
        {viaModel && info && !applied && (
          <Card withBorder padding="xs" data-testid="derive-model">
            <Stack gap={6}>
              <Text size="sm" fw={500}>{info.label}</Text>
              {info.description && <Text size="xs" c="dimmed">{info.description}</Text>}
              {info.state !== "valid" && <Alert color="red" icon={<IconAlertTriangle size={16} />}>{info.problems[0]}</Alert>}
              {models.length === 0 && <Alert color="orange" icon={<IconAlertTriangle size={16} />}>{info.local_only ? tx("This project allows local language models only, and none is available — start the local model server or ask a manager") : tx("No language model is configured on this installation")}</Alert>}
              {models.length > 0 && (
                <Select size="xs" label={tx("Language model")} value={model?.id ?? null} allowDeselect={false} data-testid="derive-model-pick"
                  onChange={(v) => { setModelId(v); setPreview(null); }}
                  data={models.map((m) => ({ value: m.id, label: m.local ? `${m.label} (${tx("local")})` : m.label }))} />
              )}
              {info.local_only && <Text size="xs" c="teal">{tx("This project uses local language models only.")}</Text>}
              <Checkbox size="xs" checked={onlyUnmatched} onChange={(e) => { setOnlyUnmatched(e.currentTarget.checked); setPreview(null); }}
                label={tx("Only items no rule covers")} data-testid="derive-only-unmatched" />
              <Text size="xs" c="dimmed">
                {model && !model.local ? tx("The preview sends the key, type, title and the listed fields of each item to {model}, which runs outside this installation.", { model: model.label })
                  : tx("The preview sends the key, type, title and the listed fields of each item to the language model on this installation. With a local model this can take a minute.")}
              </Text>
              <Group><Button size="xs" variant="light" loading={dry.isPending} disabled={!model || info.state !== "valid"} onClick={() => dry.mutate()} data-testid="derive-ask-model">{tx("Ask the model")}</Button></Group>
            </Stack>
          </Card>
        )}
        {!viaModel && anyRule && !applied && (
          <Card withBorder padding="xs">
            <Checkbox.Group value={chosen} onChange={(v) => { setPicked(v); setPreview(null); }} label={tx("Rules")}>
              <Stack gap={4} mt={4}>
                {rules.data!.rules.map((r) => (
                  <Checkbox key={r.key} value={r.key} disabled={r.state !== "valid"} data-testid={`derive-rule-${r.key}`}
                    label={<><Text span size="sm" fw={500}>{r.label}</Text>{r.description && <Text size="xs" c="dimmed">{r.description}</Text>}</>} />
                ))}
              </Stack>
            </Checkbox.Group>
            <Group mt="xs"><Button size="xs" variant="light" loading={dry.isPending} disabled={!chosen.length} onClick={() => dry.mutate()} data-testid="derive-preview-run">{tx("Preview")}</Button></Group>
          </Card>
        )}
        {error && <Alert color="red" icon={<IconAlertTriangle size={16} />} data-testid="derive-error">{error}</Alert>}
        {dry.isPending && <Group gap="xs"><Loader size="xs" /><Text size="sm" c="dimmed">{viaModel ? tx("Asking the model — this can take a minute with a local model…") : tx("Evaluating the rules…")}</Text></Group>}
        {preview && !applied && summary && (
          <Stack gap="xs" data-testid="derive-preview">
            <Group gap={6}>
              <Text size="sm" fw={600}>{tx("Preview")}</Text>
              <Badge variant="light" color="green" data-testid="derive-count-create">{tx("{n} new", { n: summary.create })}</Badge>
              <Badge variant="light" color="blue" data-testid="derive-count-update">{tx("{n} to update", { n: summary.update })}</Badge>
              <Badge variant="light" color="gray">{tx("{n} unchanged", { n: summary.unchanged })}</Badge>
              {summary.conflict > 0 && <Badge variant="light" color="orange">{tx("{n} conflict(s)", { n: summary.conflict })}</Badge>}
              {summary.frozen > 0 && <Badge variant="light" color="yellow">{tx("{n} frozen", { n: summary.frozen })}</Badge>}
              {summary.skipped + summary.ambiguous > 0 && <Badge variant="light" color="gray">{tx("{n} skipped", { n: summary.skipped + summary.ambiguous })}</Badge>}
              <Badge variant="light" color="grape" data-testid="derive-count-links">{tx("{n} link(s) to create", { n: summary.links_create })}</Badge>
            </Group>
            {preview.proposals.length === 0 && <Text c="dimmed" size="sm">{viaModel ? tx("The model proposes nothing for this scope.") : tx("The rules propose nothing for this scope.")}</Text>}
            {preview.warnings.map((w, i) => <Text key={i} size="xs" c="orange">{w}</Text>)}
            {groups.map((g) => {
              const collapsed = g.action === "unchanged" && !showUnchanged;
              return (
                <Card key={g.action} withBorder padding={0} data-testid={`derive-group-${g.action}`}>
                  <Group gap={8} p="xs" justify="space-between">
                    <Group gap={8}>
                      <Badge color={g.color} variant="light">{g.label}</Badge>
                      <Text size="sm" fw={600}>{g.rows.length}</Text>
                      <Text size="xs" c="dimmed">{g.hint}</Text>
                    </Group>
                    {g.action === "unchanged" && <Button size="compact-xs" variant="subtle" onClick={() => setShowUnchanged(!showUnchanged)}>{showUnchanged ? tx("Hide") : tx("Show")}</Button>}
                  </Group>
                  {!collapsed && (
                    <Table.ScrollContainer minWidth={640}>
                      <Table verticalSpacing={4}>
                        <Table.Tbody>
                          {g.rows.map((p) => <ProposalRow key={p.id} p={p} checked={!excluded.has(p.id)} onToggle={() => toggle(p.id)} />)}
                        </Table.Tbody>
                      </Table>
                    </Table.ScrollContainer>
                  )}
                </Card>
              );
            })}
          </Stack>
        )}
        {applied && (
          <Stack gap="xs" data-testid="derive-result">
            <Alert color={applied.applied ? "teal" : "red"} icon={applied.applied ? <IconCheck size={16} /> : <IconAlertTriangle size={16} />}>
              {applied.applied
                ? tx("Derived: {created} created, {updated} updated, {links} link(s)", { created: applied.done?.created ?? 0, updated: applied.done?.updated ?? 0, links: applied.done?.links ?? 0 })
                : tx("Nothing was applied")}
            </Alert>
            {applied.errors.map((e, i) => <Text key={i} size="sm" c="red">{e}</Text>)}
            {applied.warnings.map((w, i) => <Text key={i} size="xs" c="orange">{w}</Text>)}
            <Group gap={6}>
              {applied.proposals.filter((p) => p.action === "create" && !p.excluded && p.key).map((p) => <ItemLink key={p.id} item={{ key: p.key! }} />)}
            </Group>
          </Stack>
        )}
        {stale && !applied && <Alert color="orange" icon={<IconAlertTriangle size={16} />} data-testid="derive-stale">{tx("The model changed since you made the preview. Nothing was applied; the preview was refreshed — check it and apply again.")}</Alert>}
        {apply.error && apply.error.status !== 409 && <Alert color="red" icon={<IconAlertTriangle size={16} />}>{apply.error.full ?? apply.error.message}</Alert>}
        <Group justify="space-between">
          <Text size="xs" c="dimmed">{tx("A preview writes nothing. Applying creates versions, links and an audit entry as if you had done it by hand; a re-run never overwrites what a person changed.")}</Text>
          <Group gap="xs">
            <Button variant="default" onClick={onClose}>{applied ? tx("Close") : tx("Cancel")}</Button>
            {!applied && (
              <Button onClick={() => apply.mutate(undefined)} loading={apply.isPending} disabled={!preview || todo === 0} data-testid="derive-apply">{tx("Apply")}</Button>
            )}
          </Group>
        </Group>
      </Stack>
    </Modal>
  );
}

function ProposalRow({ p, checked, onToggle }: { p: DeriveProposal; checked: boolean; onToggle: () => void }) {
  const fields = Object.entries(p.fields).filter(([, v]) => typeof v !== "object").map(([k, v]) => `${k}: ${String(v)}`).join(" · ");
  const links = p.links.filter((l) => l.action !== "exists");
  return (
    <Table.Tr data-testid={`derive-row-${p.id}`}>
      <Table.Td w={30}>{APPLICABLE.has(p.action) && <Checkbox size="xs" checked={checked} onChange={onToggle} aria-label={tx("Apply {title}", { title: p.title })} data-testid={`derive-check-${p.id}`} />}</Table.Td>
      <Table.Td>
        <Group gap={6} wrap="nowrap" align="baseline">
          <Badge size="xs" variant="outline" color="gray" style={{ textTransform: "none" }}>{p.type_label}</Badge>
          <Text size="sm" fw={500}>{p.title}</Text>
          {p.key && <ItemLink item={{ key: p.key }} />}
        </Group>
        {fields && <Text size="xs" c="dimmed" lineClamp={1}>{fields}</Text>}
        {p.reason && <Text size="xs" c={p.action === "conflict" || p.action === "ambiguous" ? "orange" : "dimmed"}>{p.reason}</Text>}
        <Text size="xs" c="dimmed">
          {p.source === "model" ? <Badge size="xs" variant="light" color="grape" mr={4} style={{ textTransform: "none" }} data-testid={`derive-model-badge-${p.id}`}>{tx("suggested by {model}", { model: p.model ?? "" })}</Badge> : <>{tx("Rule")}: {p.rule_label} · </>}
          {tx("from")} {p.sources.map((s) => s.key).join(", ")}
        </Text>
        {links.map((l, i) => (
          <Text key={i} size="xs" c={l.action === "skipped" ? "dimmed" : undefined}>
            <Badge size="xs" variant="light" color={l.action === "skipped" ? "gray" : "grape"} mr={4}>{l.type_label}</Badge>
            {end(l.from)} → {end(l.to)}{l.reason ? ` — ${l.reason}` : ""}
          </Text>
        ))}
      </Table.Td>
    </Table.Tr>
  );
}
