import { useMemo, useState } from "react";
import { Alert, Badge, Button, Card, Grid, Group, Progress, SegmentedControl, Select, SimpleGrid, Stack, Switch, Table, Text, Tooltip } from "@mantine/core";
import { IconAlertTriangle, IconChevronDown, IconChevronUp, IconCircleCheck, IconInfoCircle, IconReplace } from "@tabler/icons-react";
import { Link, useSearchParams } from "react-router-dom";
import { useEvidence, useEvidenceSelection, useFeatureModel } from "@/api/hooks";
import type { ConfigurationStat, EvidenceEntry, EvidenceRow, EvidenceStatus, EvidenceTest, EvidenceView, NearestConfiguration } from "@/api/types";
import { SuspectBadge, VerificationBadge } from "@/components/badges";
import { FeatureRow, toggleFeature } from "@/components/FeatureTree";
import { ApplicabilityWarning, ConfigurationErrors, configurationLabel, EVIDENCE_STATUS, EvidenceStatusBadge, Expr, FieldChips, FunctionalDisabled, isVariantNotFound, ObsoleteNotice, VariantNotFound } from "@/components/functional";
import { PageHeader } from "@/components/PageHeader";
import { stateColor, type Model } from "@/lib/model";
import { tm, tx } from "@/lib/i18n";
import { useProjectCtx } from "./ProjectLayout";

type Filter = "all" | EvidenceStatus | "tests_reused" | "tests_open";

const pctColor = (p: number | null) => (p === null ? "gray" : p >= 90 ? "green" : p >= 50 ? "yellow" : "red");

/** Evidence reuse: for one configuration (stored, or an ad-hoc selection of features) which compliance
 *  evidence is available, in work or has to be demonstrated anew, and what that means in physical tests. */
export function EvidencePage() {
  const { key } = useProjectCtx();
  const [params, setParams] = useSearchParams();
  const mode = params.get("mode") === "free" ? "free" : "config";
  const variant = params.get("variant");
  const selParam = params.get("sel") ?? "";
  const selection = useMemo(() => selParam.split(",").filter(Boolean), [selParam]);
  const fm = useFeatureModel(key).data;
  const list = useEvidence(key, null);
  const stored = useEvidence(key, mode === "config" ? variant : null);
  const adhoc = useEvidenceSelection(key, mode === "free" && selection.length ? selection : null);

  const patch = (changes: Record<string, string | null>) => {
    const next = new URLSearchParams(params);
    for (const [k, v] of Object.entries(changes)) (v ? next.set(k, v) : next.delete(k));
    setParams(next, { replace: true });
  };

  if (!list.data) return null;
  if (!list.data.enabled) {
    return (
      <FunctionalDisabled title={tx("Evidence reuse")} subtitle={tx("Which evidence is already valid for a configuration, and what has to be demonstrated anew")}>
        {tx("This project's information model does not bind evidence reuse (an evidence type, a compliance requirement type and the link between them).")}
      </FunctionalDisabled>
    );
  }
  const configurations = list.data.variants ?? [];
  const view: EvidenceView | undefined = mode === "free" ? (selection.length ? adhoc.data : undefined) : (variant ? stored.data : undefined);
  const refreshing = mode === "free" ? adhoc.isPlaceholderData : stored.isPlaceholderData;
  const loading = mode === "free" ? (selection.length > 0 && adhoc.isFetching && !view) : (!!variant && stored.isFetching && !view);

  function setMode(m: string) {
    if (m === "free") patch({ mode: "free", sel: (view?.selection ?? selection).join(",") || null });
    else patch({ mode: null, sel: null });
  }

  const startFrom = (codes: string[]) => patch({ mode: "free", sel: codes.join(",") || null });
  const selected = new Set(selection);

  return (
    <>
      <PageHeader title={tx("Evidence reuse")}
        subtitle={tx("Which evidence is already valid for a configuration, what is in work, what has to be demonstrated anew — and what that means in physical tests")} />
      <Card withBorder mb="md" data-testid="ev-config">
        <Group justify="space-between" align="flex-end" wrap="wrap">
          <SegmentedControl value={mode} onChange={setMode} data-testid="ev-mode"
            data={[{ value: "config", label: tx("Configuration") }, { value: "free", label: tx("Free selection") }]} />
          {mode === "config" ? (
            <Select label={tx("Configuration")} placeholder={tx("Choose a stored configuration")} searchable clearable w={{ base: "100%", sm: 560 }}
              value={variant} onChange={(v) => patch({ variant: v })} data-testid="ev-variant"
              data={[...configurations, ...(variant && view?.variant && !configurations.some((c) => c.key === variant) ? [view.variant] : [])]
                .map((c) => ({ value: c.key, label: configurationLabel(c) }))} />
          ) : (
            <Select label={tx("Start from a stored configuration")} placeholder={tx("Optional — copies its features")} searchable clearable w={{ base: "100%", sm: 560 }}
              value={null} onChange={(v) => { const c = configurations.find((x) => x.key === v); if (c) startFrom(c.selection); }} data-testid="ev-start"
              data={configurations.map((c) => ({ value: c.key, label: configurationLabel(c) }))} />
          )}
        </Group>
        {mode === "free" && (
          <>
            <Text size="sm" c="dimmed" mt="sm" mb={4}>
              {tx("Offer phase: choose the features of the new configuration. Nothing is stored — the result is computed from the stored evidence.")}
            </Text>
            <div className="feature-columns" data-testid="ev-features">
              {fm?.roots.map((r) => (
                <div key={r.code} className="feature-group">
                  <FeatureRow node={r} parent={null} depth={0} selected={selected}
                    onToggle={(n, p, on) => patch({ sel: toggleFeature(selected, n, p, on).join(",") || null })} />
                </div>
              ))}
            </div>
            {selection.length > 0 && <Button size="compact-xs" variant="subtle" mt="xs" onClick={() => patch({ sel: null })} data-testid="ev-clear">{tx("Clear selection")}</Button>}
          </>
        )}
        {view?.selection && view.selection.length > 0 && mode === "config" && (
          <Group gap={4} mt="sm" data-testid="ev-selection">
            <Text size="xs" c="dimmed">{tx("Features")}</Text>
            {view.selection.map((c) => <Badge key={c} variant="light" color="gray" className="mono" style={{ textTransform: "none" }}>{c}</Badge>)}
            <Button size="compact-xs" variant="subtle" leftSection={<IconReplace size={12} />} onClick={() => startFrom(view.selection ?? [])} data-testid="ev-edit-as-free">
              {tx("Edit as free selection")}
            </Button>
          </Group>
        )}
      </Card>

      {mode === "config" && variant && isVariantNotFound(stored.error) && (
        <VariantNotFound variantKey={variant} onClear={() => patch({ variant: null })} />
      )}
      {!view && !loading && !(mode === "config" && variant && stored.error) && (
        <Overview configurations={configurations} free={mode === "free"} onOpen={(k) => patch({ variant: k })} />
      )}
      {view && (
        <div style={{ opacity: refreshing ? 0.55 : 1, transition: "opacity .15s" }}>
          <Results key={mode === "free" ? `free:${selParam}` : `cfg:${variant}`} view={view} configurations={configurations} onOpen={(k) => patch({ mode: null, sel: null, variant: k })}
            onStartFrom={startFrom} />
        </div>
      )}
    </>
  );
}

/** Before a configuration is chosen: every stored configuration with its reuse rate — where is the evidence strongest? */
function Overview({ configurations, free, onOpen }: { configurations: ConfigurationStat[]; free: boolean; onOpen: (key: string) => void }) {
  if (free) return <Text c="dimmed" data-testid="ev-empty">{tx("Tick the features of the configuration to see which evidence applies.")}</Text>;
  return (
    <Card withBorder padding={0} data-testid="ev-overview">
      <Group px="md" py="sm" gap="xs">
        <IconInfoCircle size={16} />
        <Text size="sm" c="dimmed">{tx("Choose a configuration above, or compare them here: the share of compliance requirements whose evidence can be reused.")}</Text>
      </Group>
      <Table>
        <Table.Thead><Table.Tr>
          <Table.Th>{tx("Configuration")}</Table.Th><Table.Th ta="right">{tx("Requirements")}</Table.Th>
          <Table.Th ta="right">{tx("Missing")}</Table.Th><Table.Th w={220}>{tx("Reuse")}</Table.Th>
        </Table.Tr></Table.Thead>
        <Table.Tbody>
          {configurations.map((c) => (
            <Table.Tr key={c.key} className="clickable" onClick={() => onOpen(c.key)} data-testid={`ev-config-${c.key}`}>
              <Table.Td>
                <Text span className="item-key">{c.key}</Text> <Text span size="sm">{c.title}</Text>
                {(c.errors ?? 0) > 0 && (
                  <Tooltip label={tx("The selection violates the feature model ({n}); the figures are computed all the same.", { n: c.errors })}>
                    <Badge size="xs" color="orange" variant="light" ml={6} leftSection={<IconAlertTriangle size={10} />} data-testid={`ev-config-invalid-${c.key}`}>{tx("invalid")}</Badge>
                  </Tooltip>
                )}
              </Table.Td>
              <Table.Td ta="right">{c.requirements}</Table.Td>
              <Table.Td ta="right"><Text span c={c.missing ? "red" : undefined} fw={c.missing ? 600 : undefined}>{c.missing}</Text></Table.Td>
              <Table.Td>
                <Group gap="xs" wrap="nowrap">
                  <Progress value={c.reuse_pct ?? 0} color={pctColor(c.reuse_pct)} style={{ flex: 1 }} />
                  <Text size="sm" fw={600} w={44} ta="right">{c.reuse_pct === null ? "–" : `${c.reuse_pct} %`}</Text>
                </Group>
              </Table.Td>
            </Table.Tr>
          ))}
        </Table.Tbody>
      </Table>
    </Card>
  );
}

function Results({ view, configurations, onOpen, onStartFrom }: { view: EvidenceView; configurations: ConfigurationStat[]; onOpen: (key: string) => void; onStartFrom: (codes: string[]) => void }) {
  const [filter, setFilter] = useState<Filter>("all");
  const s = view.summary!;
  const rows = view.rows ?? [];
  const shown = rows.filter((r) => {
    if (filter === "all") return true;
    if (filter === "tests_reused") return r.tests.some((t) => t.counted_as === "reused" && t.physical_tests > 0);
    if (filter === "tests_open") return r.tests.some((t) => t.counted_as === "open" && t.physical_tests > 0);
    return r.status === filter;
  });
  const pick = (f: Filter) => setFilter(filter === f ? "all" : f);
  const filterLabel: Record<Filter, string> = {
    all: "", available: EVIDENCE_STATUS.available.label, in_progress: EVIDENCE_STATUS.in_progress.label, recheck: EVIDENCE_STATUS.recheck.label,
    missing: EVIDENCE_STATUS.missing.label, tests_reused: tx("Physical tests reused"), tests_open: tx("Physical tests open"),
  };
  return (
    <>
      <ObsoleteNotice variant={view.variant} testId="ev-obsolete" />
      <ConfigurationErrors errors={view.errors} testId="ev-errors" />
      {s.unscoped_evidence > 0 && (
        <Alert color="yellow" mb="md" icon={<IconAlertTriangle size={16} />} data-testid="ev-unscoped">
          {tx("Evidence without an applicability expression is never reused: {n} piece(s) in this view. Give it a scope.", { n: s.unscoped_evidence })}
        </Alert>
      )}
      {(s.invalid_applicability ?? 0) > 0 && (
        <Alert color="orange" mb="md" icon={<IconAlertTriangle size={16} />} data-testid="ev-invalid">
          {tx("{n} compliance requirement(s) carry a defective applicability expression (unreadable, or naming unknown feature codes); they count as applying to every configuration. Check them.", { n: s.invalid_applicability })}
        </Alert>
      )}

      <SimpleGrid cols={{ base: 2, sm: 4, lg: 8 }} spacing="xs" mb="md" data-testid="ev-kpis">
        <Tile id="requirements" label={tx("Requirements")} value={s.requirements} caption={tx("apply here")} color="navy" active={filter === "all"} onClick={() => setFilter("all")} />
        {(["available", "in_progress", "recheck", "missing"] as const).map((st) => (
          <Tile key={st} id={st} label={EVIDENCE_STATUS[st].label} value={s[st]} caption={tx("of {n}", { n: s.requirements })}
            color={EVIDENCE_STATUS[st].color} muted={!s[st]} active={filter === st} onClick={() => pick(st)} hint={EVIDENCE_STATUS[st].hint} />
        ))}
        <Tile id="reuse" label={tx("Reuse")} value={s.reuse_pct === null ? "–" : `${s.reuse_pct} %`} color={pctColor(s.reuse_pct)}
          caption={s.reuse_pct === null ? tx("no requirement applies") : tx("in place")} bar={s.reuse_pct ?? 0}
          hint={tx("Share of the compliance requirements whose evidence is in place for this configuration.")} />
        <Tile id="tests-reused" label={tx("Physical tests reused")} value={s.physical_tests_reused} caption={tx("do not have to be repeated")} color="green" muted={!s.physical_tests_reused}
          active={filter === "tests_reused"} onClick={() => pick("tests_reused")} hint={tx("Physical tests of test cases whose requirements are all in place.")} />
        <Tile id="tests-open" label={tx("Physical tests open")} value={s.physical_tests_open} caption={tx("still to be run")} color="orange" muted={!s.physical_tests_open}
          active={filter === "tests_open"} onClick={() => pick("tests_open")} hint={tx("Physical tests of test cases that serve at least one requirement without evidence in place.")} />
      </SimpleGrid>

      <Grid gap="md">
        <Grid.Col span={{ base: 12, lg: 9 }}>
          {filter !== "all" && (
            <Button size="compact-xs" variant="subtle" mb="xs" onClick={() => setFilter("all")} data-testid="ev-filter-clear">
              {tx("Show all (filtered: {label})", { label: filterLabel[filter] })}
            </Button>
          )}
          <RequirementTable rows={shown} total={rows.length} />
        </Grid.Col>
        <Grid.Col span={{ base: 12, lg: 3 }}>
          <Nearest nearest={view.nearest ?? []} onOpen={onOpen} onStartFrom={onStartFrom} selection={view.selection ?? []} variants={configurations} />
        </Grid.Col>
      </Grid>
    </>
  );
}

function Tile({ id, label, value, caption, color, active, onClick, muted, bar, hint }: {
  id: string; label: string; value: number | string; caption: string; color: string; active?: boolean; onClick?: () => void;
  muted?: boolean; bar?: number; hint?: string;
}) {
  const card = (
    <Card withBorder padding="xs" className={onClick ? "clickable" : undefined} onClick={onClick} data-testid={`kpi-${id}`} data-active={active ? "true" : undefined}
      style={{ borderTop: `3px solid var(--mantine-color-${color}-6)`, outline: active ? "2px solid var(--mantine-primary-color-filled)" : undefined }}>
      <Text size="xs" tt="uppercase" fw={600} c="dimmed" lh={1.2} mih={46} className="kpi-label">{label}</Text>
      <Text fz={26} fw={650} lh={1.15} c={muted ? "dimmed" : color} data-testid={`kpi-${id}-value`}>{value}</Text>
      {bar !== undefined && <Progress value={bar} color={color} size="xs" mt={4} />}
      <Text size="xs" c="dimmed" mt={2} className="kpi-label">{caption}</Text>
    </Card>
  );
  return hint ? <Tooltip label={hint} multiline maw={280} openDelay={400}>{card}</Tooltip> : card;
}

function RequirementTable({ rows, total }: { rows: EvidenceRow[]; total: number }) {
  const { key, model } = useProjectCtx();
  const [expandAll, setExpandAll] = useState(false);
  const hasOthers = rows.some((r) => r.status === "available" && r.evidence.some((e) => !e.applicable));
  return (
    <Card withBorder padding={0}>
      {hasOthers && (
        <Group justify="flex-end" px="sm" py={6} style={{ borderBottom: "1px solid var(--mantine-color-default-border)" }}>
          <Switch size="xs" checked={expandAll} onChange={(e) => setExpandAll(e.currentTarget.checked)} data-testid="ev-expand-all"
            label={tx("List evidence for other configurations on every row")} />
        </Group>
      )}
      <Table.ScrollContainer minWidth={760}>
        <Table data-testid="ev-table" verticalSpacing="xs">
          <Table.Thead>
            <Table.Tr>
              <Table.Th w="27%">{tx("Requirement")}</Table.Th><Table.Th w={108}>{tx("Evidence status")}</Table.Th>
              <Table.Th w="28%">{tx("Evidence")}</Table.Th><Table.Th>{tx("Tests")}</Table.Th>
            </Table.Tr>
          </Table.Thead>
          <Table.Tbody>
            {rows.map((r) => <RequirementRow key={r.requirement.key} r={r} expandAll={expandAll} projectKey={key} model={model} />)}
            {rows.length === 0 && (
              <Table.Tr><Table.Td colSpan={4}><Text c="dimmed" ta="center" py="md" data-testid="ev-no-rows">
                {total === 0 ? tx("No compliance requirement applies to this configuration.") : tx("No requirement matches the filter.")}
              </Text></Table.Td></Table.Tr>
            )}
          </Table.Tbody>
        </Table>
      </Table.ScrollContainer>
    </Card>
  );
}

function RequirementRow({ r, expandAll, projectKey: key, model }: { r: EvidenceRow; expandAll: boolean; projectKey: string; model: Model }) {
  const q = r.requirement;
  const color = EVIDENCE_STATUS[r.status].color;
  const [open, setOpen] = useState(false);
  const applicable = r.evidence.filter((e) => e.applicable);
  const others = r.evidence.filter((e) => !e.applicable);
  // where the requirement is in place the evidence of other configurations is noise: fold it away (it stays one click away)
  const foldable = r.status === "available" && others.length > 0;
  const showOthers = !foldable || open || expandAll;
  const state = model.state(q.type, q.state);
  return (
    <Table.Tr data-testid={`ev-row-${q.key}`} data-status={r.status} style={{ verticalAlign: "top" }}>
      <Table.Td style={{ boxShadow: `inset 4px 0 0 var(--mantine-color-${color}-6)` }}>
        <Group gap={6} wrap="nowrap" align="flex-start">
          <Link to={`/p/${key}/items/${q.key}`} className="item-key" data-testid={`ev-key-${q.key}`}>{q.key}</Link>
          <Text size="sm" fw={500} lh={1.3}>{q.title}</Text>
        </Group>
        <Group gap={4} mt={4}>
          <FieldChips model={model} type={q.type} fields={q.fields} />
          <Badge size="xs" variant="outline" color={stateColor(state?.color, state?.category)} style={{ textTransform: "none" }}>{tm(q.state_label)}</Badge>
          <ApplicabilityWarning flag={q} testId={`ev-applicability-error-${q.key}`} />
        </Group>
        {r.functions.length > 0 && (
          <Group gap={4} mt={4} data-testid={`ev-functions-${q.key}`}>
            <Text size="xs" c="dimmed">{tx("Functions")}</Text>
            {r.functions.map((f) => (
              <Tooltip key={f.key} label={f.title}><Link to={`/p/${key}/items/${f.key}`} className="item-key" style={{ fontSize: 12 }}>{f.key}</Link></Tooltip>
            ))}
          </Group>
        )}
      </Table.Td>
      <Table.Td><EvidenceStatusBadge status={r.status} testId={`ev-status-${q.key}`} /></Table.Td>
      <Table.Td>
        <Stack gap={6}>
          {applicable.map((e) => <EvidenceItem key={e.key} e={e} />)}
          {showOthers && others.map((e) => <EvidenceItem key={e.key} e={e} />)}
          {foldable && !expandAll && (
            <Button size="compact-xs" variant="subtle" color="gray" justify="flex-start" onClick={() => setOpen(!open)} leftSection={open ? <IconChevronUp size={12} /> : <IconChevronDown size={12} />} data-testid={`ev-others-${q.key}`}
              style={{ alignSelf: "flex-start" }}>
              {open ? tx("Hide evidence for other configurations") : others.length === 1 ? tx("1 evidence for other configurations") : tx("{n} evidence for other configurations", { n: others.length })}
            </Button>
          )}
          {r.evidence.length === 0 && <Text size="xs" c="dimmed">{tx("No evidence exists yet")}</Text>}
        </Stack>
      </Table.Td>
      <Table.Td>
        <Stack gap={6}>
          {r.tests.map((t) => <TestItem key={t.key} t={t} />)}
          {r.tests.length === 0 && <Text size="xs" c="dimmed">{tx("No test case")}</Text>}
        </Stack>
      </Table.Td>
    </Table.Tr>
  );
}

function EvidenceItem({ e }: { e: EvidenceEntry }) {
  const { key } = useProjectCtx();
  return (
    <div className={e.applicable ? "ev-item" : "ev-item ev-item-off"} data-testid={`evidence-${e.key}`} data-applicable={String(e.applicable)} data-unscoped={String(e.unscoped)}>
      <Group gap={6} wrap="wrap" align="center">
        <Link to={`/p/${key}/items/${e.key}`} className="item-key">{e.key}</Link>
        <Badge size="xs" variant="light" color={e.released ? "green" : "blue"} leftSection={e.released ? <IconCircleCheck size={10} /> : undefined}>{tm(e.state_label)}</Badge>
        {e.suspect && <SuspectBadge reason={tx("The requirement changed after this evidence was linked — review the link")} />}
        {e.basis_suspect && (
          <Tooltip label={tx("The test case or run this evidence rests on changed after the link was made — review the link.")} multiline maw={280}>
            <Badge size="xs" color="orange" variant="light" leftSection={<IconAlertTriangle size={10} />} data-testid={`evidence-basis-suspect-${e.key}`}>{tx("basis changed")}</Badge>
          </Tooltip>
        )}
        <ApplicabilityWarning flag={e} evidence testId={`evidence-applicability-error-${e.key}`} />
        {e.unscoped && (
          <Tooltip label={tx("The evidence has no applicability expression, so it is never counted as reusable.")} multiline maw={280}>
            <Badge size="xs" color="orange" variant="filled" leftSection={<IconAlertTriangle size={10} />} data-testid={`evidence-unscoped-${e.key}`}>{tx("no scope")}</Badge>
          </Tooltip>
        )}
        {e.applicable && !e.unscoped && e.applicability && <Expr code={e.applicability} />}
      </Group>
      <Text size="xs" lh={1.3}>{e.title}</Text>
      {!e.applicable && !e.unscoped && (
        <Text size="xs" c="dimmed" data-testid={`evidence-scope-${e.key}`}>{tx("exists, but only for")} {e.applicability && <Expr code={e.applicability} />}</Text>
      )}
    </div>
  );
}

function TestItem({ t }: { t: EvidenceTest }) {
  const { key } = useProjectCtx();
  const physical = t.physical_tests === 0 ? tx("no physical test") : t.physical_tests === 1 ? tx("{n} physical test", { n: 1 }) : tx("{n} physical tests", { n: t.physical_tests });
  return (
    <div className={t.applicable ? "ev-item" : "ev-item ev-item-off"} data-testid={`test-${t.key}`} data-counted={t.counted_as ?? "none"} data-applicable={String(t.applicable)}>
      <Group gap={6} wrap="nowrap" align="flex-start">
        <Link to={`/p/${key}/items/${t.key}`} className="item-key">{t.key}</Link>
        <Text size="xs" lh={1.3}>{t.title}</Text>
      </Group>
      <Group gap={4} mt={3} wrap="wrap">
        <VerificationBadge status={t.status} />
        {t.counted_as === "reused" && <Badge size="xs" color="green" variant="filled" data-testid={`test-counted-${t.key}`}>{tx("reused")}</Badge>}
        {t.counted_as === "open" && <Badge size="xs" color="orange" variant="filled" data-testid={`test-counted-${t.key}`}>{tx("open")}</Badge>}
        {t.suspect && <SuspectBadge />}
        <ApplicabilityWarning flag={t} testId={`test-applicability-error-${t.key}`} />
        <Text size="xs" c="dimmed">{physical}</Text>
      </Group>
      {!t.applicable && <Text size="xs" c="dimmed">{tx("not for this configuration:")} {t.applicability && <Expr code={t.applicability} />}</Text>}
    </div>
  );
}

function Nearest({ nearest, onOpen, onStartFrom, selection, variants }: {
  nearest: NearestConfiguration[]; onOpen: (key: string) => void; onStartFrom: (codes: string[]) => void; selection: string[];
  variants: ConfigurationStat[];
}) {
  const { key } = useProjectCtx();
  return (
    <Card withBorder data-testid="nearest-panel">
      <Text fw={600}>{tx("Nearest configurations")}</Text>
      <Text size="xs" c="dimmed" mb="sm">{tx("Where to start from: the stored configurations most similar to this one, with the features that differ.")}</Text>
      <Stack gap="sm">
        {nearest.map((n) => {
          const stored = variants.find((v) => v.key === n.key);
          return (
            <div key={n.key} className="nearest-item" data-testid={`nearest-${n.key}`}>
              <Group justify="space-between" wrap="nowrap" gap={6}>
                <Link to={`/p/${key}/items/${n.key}`} className="item-key">{n.key}</Link>
                <Tooltip label={tx("{shared} features in common", { shared: n.shared })}>
                  <Badge size="sm" variant="light" color="navy" data-testid={`nearest-${n.key}-similarity`}>{Math.round(n.similarity * 100)} %</Badge>
                </Tooltip>
              </Group>
              <Text size="xs" lh={1.3}>{n.title}</Text>
              <Progress value={n.reuse_pct ?? 0} color={pctColor(n.reuse_pct)} size="sm" mt={6} />
              <Text size="xs" fw={600} mt={2} data-testid={`nearest-${n.key}-reuse`}>{n.reuse_pct === null ? "–" : `${n.reuse_pct} %`} <Text span size="xs" c="dimmed" fw={400}>{tx("reuse")}</Text></Text>
              <Group gap={3} mt={4} data-testid={`nearest-${n.key}-diff`}>
                {n.only_selected.map((c) => (
                  <Tooltip key={`s${c}`} label={tx("Only in your selection")}><Badge size="xs" color="blue" variant="light" className="mono" style={{ textTransform: "none" }} data-code={c} data-side="selected">+{c}</Badge></Tooltip>
                ))}
                {n.only_variant.map((c) => (
                  <Tooltip key={`v${c}`} label={tx("Only in this configuration")}><Badge size="xs" color="gray" variant="light" className="mono" style={{ textTransform: "none" }} data-code={c} data-side="other">−{c}</Badge></Tooltip>
                ))}
                {n.only_selected.length + n.only_variant.length === 0 && <Text size="xs" c="dimmed">{tx("identical features")}</Text>}
              </Group>
              <Group gap={4} mt={4}>
                <Button size="compact-xs" variant="light" onClick={() => onOpen(n.key)} data-testid={`nearest-${n.key}-open`}>{tx("Show this configuration")}</Button>
                {stored && selection.join() !== stored.selection.join() && (
                  <Button size="compact-xs" variant="subtle" onClick={() => onStartFrom(stored.selection)} data-testid={`nearest-${n.key}-start`}>{tx("Start a selection from it")}</Button>
                )}
              </Group>
            </div>
          );
        })}
        {nearest.length === 0 && <Text size="xs" c="dimmed">{tx("No other configuration has a feature in common.")}</Text>}
      </Stack>
      <Text size="xs" c="dimmed" mt="sm">{tx("+ only in this selection, − only in the other configuration")}</Text>
    </Card>
  );
}
