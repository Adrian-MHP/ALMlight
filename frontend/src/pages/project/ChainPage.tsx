import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { Alert, Avatar, Badge, Button, Card, Group, SegmentedControl, Select, SimpleGrid, Stack, Text, Tooltip } from "@mantine/core";
import { IconAlertTriangle, IconArrowLeft, IconCircleCheck, IconStarFilled } from "@tabler/icons-react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { useChain } from "@/api/hooks";
import type { ChainColumn, ChainEdge, ChainGap, ChainNode, EvidenceScope, VerificationStatus } from "@/api/types";
import { VerificationBadge, SuspectBadge, verificationLabel } from "@/components/badges";
import { ApplicabilityWarning, ConfigurationErrors, configurationLabel, EvidenceScopeHint, EvidenceStatusBadge, Expr, FunctionalDisabled, isVariantNotFound, ObsoleteNotice, VariantNotFound } from "@/components/functional";
import { NotFound } from "@/components/NotFound";
import { PageHeader } from "@/components/PageHeader";
import { stateColor } from "@/lib/model";
import { tm, tx } from "@/lib/i18n";
import { useProjectCtx } from "./ProjectLayout";

/** Plain sentences for the gap codes of the engine (docs/21 §21.5.7), and a short name for the chip. */
function gapText(g: ChainGap, evidence = false, scope: EvidenceScope = "configuration"): { chip: string; sentence: string } {
  const status = g.status ? verificationLabel(g.status as VerificationStatus) : "";
  switch (g.kind) {
    case "function_without_requirement":
      return { chip: tx("Function without requirement"), sentence: tx("Function {key} satisfies no requirement of this chain.", { key: g.key }) };
    case "function_without_element":
      return { chip: tx("Function without element"), sentence: tx("Function {key} is realised by no element and is not a step of the chain.", { key: g.key }) };
    case "requirement_without_test":
      return { chip: tx("Requirement without test"), sentence: tx("Requirement {key} has no test case.", { key: g.key }) };
    case "test_not_passed":
      return { chip: tx("Test not passed"), sentence: tx("Test {key} has not passed: {status}.", { key: g.key, status }) };
    case "compliance_without_evidence":
      return { chip: tx("No evidence"), sentence: scope === "any"
        ? tx("Compliance requirement {key} has no evidence with a scope — to be demonstrated.", { key: g.key })
        : tx("Compliance requirement {key} has no applicable evidence — to be demonstrated anew.", { key: g.key }) };
    case "evidence_in_progress":
      return { chip: tx("Evidence in work"), sentence: tx("Evidence for compliance requirement {key} is still in work ({evidence}).", { key: g.key, evidence: (g.evidence ?? []).join(", ") }) };
    case "evidence_recheck":
      return { chip: tx("Evidence to recheck"), sentence: tx("Evidence for compliance requirement {key} has to be rechecked: the requirement, or the test or run the evidence rests on, changed after it was linked.", { key: g.key }) };
    case "evidence_unscoped":
      return { chip: tx("Evidence without scope"), sentence: tx("Evidence {key} has no applicability expression and is never reused.", { key: g.key }) };
    case "suspect_link":
      return { chip: tx("Suspect link"), sentence: tx("The link “{link}” from {key} to {target} is suspect — review it.", { link: tm(g.link_label ?? g.link_type ?? ""), key: g.key, target: g.target ?? "" }) };
    case "step_without_order":
      return { chip: tx("Step without number"), sentence: tx("Step {key} has no step number, so its place in the chain is not defined.", { key: g.key }) };
    case "applicability_invalid": {
      const expression = g.applicability ?? "";
      const consequence = evidence ? tx("The evidence is never counted as applicable.") : tx("It counts as applying to every configuration.");
      return g.applicability_issue === "unknown_code"
        ? { chip: tx("Unknown feature code"), sentence: `${tx("The applicability expression of {key} (“{expression}”) names unknown feature codes: {codes}.", { key: g.key, expression, codes: (g.unknown_codes ?? []).join(", ") })} ${consequence}` }
        : { chip: tx("Expression unreadable"), sentence: `${tx("The applicability expression of {key} (“{expression}”) cannot be read.", { key: g.key, expression })} ${consequence}` };
    }
    default:
      return { chip: g.kind, sentence: `${g.kind}: ${g.key}` };
  }
}

const GAP_COLOR: Record<string, string> = {
  suspect_link: "orange", evidence_recheck: "orange", evidence_in_progress: "blue", evidence_unscoped: "orange", applicability_invalid: "orange",
};

const COLUMN_LABEL: Record<string, string> = {
  requirements: tx("Requirements"), functions: tx("Functions"), steps: tx("Steps"), tests: tx("Tests"), evidence: tx("Evidence"),
};

/** The colour of a relationship line by link type. */
const EDGE_COLOR: Record<string, string> = {
  satisfies: "var(--mantine-color-indigo-6)", verifies: "var(--mantine-color-teal-6)", demonstrates: "var(--mantine-color-violet-6)",
  based_on: "var(--mantine-color-gray-6)", derives_from: "var(--mantine-color-cyan-6)", realizes: "var(--mantine-color-grape-6)",
  contains: "var(--mantine-color-gray-5)",
};
const edgeColor = (type: string) => EDGE_COLOR[type] ?? "var(--mantine-color-gray-6)";

/** One chain: requirements, functions, steps, tests and evidence left to right, the real links drawn between them. */
export function ChainPage() {
  const { key, model } = useProjectCtx();
  const { chainKey = "" } = useParams();
  const [params, setParams] = useSearchParams();
  const navigate = useNavigate();
  const variant = params.get("variant");
  const { data, error, isPlaceholderData } = useChain(key, chainKey.toUpperCase(), variant);
  const [focus, setFocus] = useState<string | null>(null);
  useEffect(() => setFocus(null), [chainKey]);

  if (error && variant && isVariantNotFound(error)) {
    const clear = () => { const next = new URLSearchParams(params); next.delete("variant"); setParams(next, { replace: true }); };
    return (
      <>
        <PageHeader title={chainKey.toUpperCase()} subtitle={tx("Requirements, functions, steps, tests and evidence along a chain")} />
        <VariantNotFound variantKey={variant} onClear={clear} />
      </>
    );
  }
  if (error && error.status === 404) return <NotFound message={tx("Functional chain {key} not found in this project.", { key: chainKey })} />;
  if (!data) return null;
  if (!data.enabled || !data.chain) {
    return (
      <FunctionalDisabled title={tx("Functional chains")} subtitle={tx("Along each chain: is every step specified, realised, tested and evidenced?")}>
        {tx("This project's information model has no functional chain type with an ordered step link.")}
      </FunctionalDisabled>
    );
  }
  const chain = data.chain, s = data.summary!;
  const gaps = data.gaps ?? [];
  const scope: EvidenceScope = data.evidence_scope ?? "configuration";
  const setVariant = (v: string | null) => {
    const next = new URLSearchParams(params);
    if (v) next.set("variant", v); else next.delete("variant");
    setParams(next, { replace: true });
  };
  return (
    <>
      <PageHeader
        title={<Group gap="xs" wrap="nowrap" align="baseline"><span className="item-key" style={{ fontSize: "1.05rem" }}>{chain.key}</span><span>{chain.title}</span></Group>}
        subtitle={
          <Group gap="xs" wrap="wrap">
            {chain.kind_label && <Badge size="sm" variant="outline" color="petrol" style={{ textTransform: "none" }} data-testid="chain-kind">{tm(chain.kind_label)}</Badge>}
            <Badge size="sm" variant="light" color={stateColor(model.state(chain.type, chain.state)?.color, model.state(chain.type, chain.state)?.category)}>{tm(chain.state_label)}</Badge>
            {chain.owner && <Group gap={4} wrap="nowrap"><Avatar size={20} radius="xl" color="petrol">{chain.owner.display_name.slice(0, 2).toUpperCase()}</Avatar><Text size="sm" data-testid="chain-owner">{chain.owner.display_name}</Text></Group>}
            {chain.applicability && <Text size="sm">{tx("applies to")} <Expr code={chain.applicability} /></Text>}
            <Group gap={4} wrap="nowrap" data-testid="chain-rollup">
              <Text size="sm" c="dimmed">{tx("Verification")}</Text>
              <span data-testid="chain-rollup-verification" data-status={s.verification}><VerificationBadge status={s.verification} /></span>
              <Text size="sm" c="dimmed" ml={4}>{tx("Evidence")}</Text>
              <span data-testid="chain-rollup-evidence" data-status={s.evidence_status}><EvidenceStatusBadge status={s.evidence_status} scope={scope} /></span>
            </Group>
            <ApplicabilityWarning flag={chain} />
            <Text size="sm" c="dimmed">{tx("Delivers")}</Text>
            {chain.functions.map((f) => <Link key={f.key} to={`/p/${key}/items/${f.key}`} className="item-key">{f.key} {f.title}</Link>)}
          </Group>
        }
        actions={
          <>
            <Select label={tx("Configuration")} placeholder={tx("All configurations (nothing filtered)")} clearable searchable w={{ base: "100%", sm: 400 }} value={variant}
              onChange={setVariant} data-testid="chain-variant"
              data={[...(data.variants ?? []), ...(variant && data.variant && !(data.variants ?? []).some((v) => v.key === variant) ? [data.variant] : [])]
                .map((v) => ({ value: v.key, label: configurationLabel(v) }))} />
            <Button variant="light" leftSection={<IconArrowLeft size={14} />} onClick={() => navigate(`/p/${key}/chains${variant ? `?variant=${encodeURIComponent(variant)}` : ""}`)} mt={22} data-testid="chain-back">
              {tx("All chains")}
            </Button>
            <Button variant="subtle" component={Link} to={`/p/${key}/items/${chain.key}`} mt={22}>{tx("Open the chain item")}</Button>
          </>
        } />

      {scope === "any" && <EvidenceScopeHint />}
      <ObsoleteNotice variant={data.variant} testId="chain-obsolete" />
      <ConfigurationErrors errors={data.errors} testId="chain-errors" />
      {data.variant && !chain.applicable && (
        <Alert color="orange" icon={<IconAlertTriangle size={16} />} mb="md" data-testid="chain-not-applicable">
          {tx("This chain does not apply to {title}.", { title: data.variant.title })} {chain.applicability && <>{tx("It applies to")} <Expr code={chain.applicability} />.</>}
        </Alert>
      )}
      {data.variant && (
        <Text size="sm" c="dimmed" mb="sm" data-testid="chain-config-note">
          {tx("Shown for {title}.", { title: data.variant.title })}{" "}
          <Text span fw={600} data-testid="chain-excluded">{tx("{n} item(s) left out because they do not apply.", { n: data.excluded ?? 0 })}</Text>{" "}
          {tx("Evidence that does not apply stays visible, marked.")}
        </Text>
      )}

      <SimpleGrid cols={{ base: 2, sm: 4, lg: 7 }} spacing="xs" mb="md" data-testid="chain-kpis" style={{ opacity: isPlaceholderData ? 0.55 : 1 }}>
        <Kpi id="functions" label={tx("Functions")} value={s.functions} />
        <Kpi id="steps" label={tx("Steps")} value={s.steps} />
        <Kpi id="requirements" label={tx("Requirements")} value={s.requirements} caption={tx("{n} compliance-relevant", { n: s.compliance_requirements })} />
        <Kpi id="tests" label={tx("Tests passed")} value={`${s.tests_passed} / ${s.tests}`} color={s.tests && s.tests_passed < s.tests ? "orange" : "green"} />
        <Kpi id="evidence" label={scope === "any" ? tx("Evidence for at least one configuration") : tx("Evidence in place")} value={`${s.evidence_available} / ${s.evidence}`} color={s.evidence_available < s.evidence ? "orange" : "green"} />
        <Kpi id="gaps" label={tx("Gaps")} value={s.gaps} color={s.gaps ? "red" : "green"} />
        <Kpi id="suspect" label={tx("Suspect links")} value={s.suspect_links} color={s.suspect_links ? "orange" : "green"} />
      </SimpleGrid>

      <GapsPanel gaps={gaps} onShow={(k) => setFocus(k)} evidenceKeys={new Set((data.columns ?? []).filter((c) => c.id === "evidence").flatMap((c) => c.nodes.map((n) => n.key)))} scope={scope} />

      <ChainGraph key={chain.key} columns={data.columns ?? []} edges={data.edges ?? []} gaps={gaps} focus={focus} setFocus={setFocus} variant={data.variant?.key ?? null} scope={scope} />
    </>
  );
}

function Kpi({ id, label, value, caption, color }: { id: string; label: string; value: number | string; caption?: string; color?: string }) {
  return (
    <Card withBorder padding="xs" data-testid={`chain-kpi-${id}`} style={{ borderTop: `3px solid var(--mantine-color-${color ?? "navy"}-6)` }}>
      <Text size="xs" tt="uppercase" fw={600} c="dimmed" lh={1.2} mih={30} className="kpi-label">{label}</Text>
      <Text fz={24} fw={650} lh={1.15} c={color}>{value}</Text>
      {caption && <Text size="xs" c="dimmed" className="kpi-label">{caption}</Text>}
    </Card>
  );
}

function GapsPanel({ gaps, onShow, evidenceKeys, scope }: { gaps: ChainGap[]; onShow: (key: string) => void; evidenceKeys: Set<string>; scope: EvidenceScope }) {
  const { key } = useProjectCtx();
  return (
    <Card withBorder mb="md" data-testid="chain-gaps">
      <Group justify="space-between" mb={gaps.length ? "xs" : 0}>
        <Text fw={600}>{tx("Gaps along the chain")}</Text>
        <Badge color={gaps.length ? "red" : "green"} variant="light" data-testid="chain-gaps-count">{gaps.length}</Badge>
      </Group>
      {gaps.length === 0 && (
        <Group gap="xs"><IconCircleCheck size={16} color="var(--mantine-color-green-6)" /><Text size="sm">{tx("No gaps: every function, step and requirement of this chain is specified, realised, tested and evidenced.")}</Text></Group>
      )}
      <SimpleGrid cols={{ base: 1, lg: 2 }} spacing="xs" verticalSpacing="xs">
        {gaps.map((g, i) => {
          const t = gapText(g, evidenceKeys.has(g.key), scope);
          return (
            <div key={`${g.kind}-${g.key}-${i}`} className="gap-entry" data-testid={`gap-${g.kind}-${g.key}`} data-gap-kind={g.kind} data-gap-key={g.key}>
              <Group gap="xs" wrap="nowrap" align="flex-start">
                <IconAlertTriangle size={16} color={`var(--mantine-color-${GAP_COLOR[g.kind] ?? "red"}-6)`} style={{ flexShrink: 0, marginTop: 2 }} />
                <div style={{ flex: 1, minWidth: 0 }}>
                  <Group gap={6} wrap="nowrap" align="baseline">
                    <Badge size="xs" variant="light" color={GAP_COLOR[g.kind] ?? "red"} style={{ textTransform: "none", flexShrink: 0 }}>{t.chip}</Badge>
                    <Link to={`/p/${key}/items/${g.key}`} className="item-key">{g.key}</Link>
                    <Text size="xs" c="dimmed" truncate>{g.title}</Text>
                  </Group>
                  <Text size="sm" lh={1.35} mt={2}>{t.sentence}</Text>
                </div>
                <Button size="compact-xs" variant="subtle" onClick={() => onShow(g.key)} data-testid={`gap-show-${g.kind}-${g.key}`}>{tx("Show in chain")}</Button>
              </Group>
            </div>
          );
        })}
      </SimpleGrid>
    </Card>
  );
}

// --- the chain: five columns and the links between the nodes -------------------------------------------------------

interface Rect { x: number; y: number; w: number; h: number; col: number }

function linePath(a: Rect, b: Rect): string {
  const y1 = a.y + a.h / 2, y2 = b.y + b.h / 2;
  if (a.col === b.col) { // two nodes of one column: an arc on the left of the column
    const bulge = 22 + Math.min(40, Math.abs(y2 - y1) / 10);
    return `M ${a.x} ${y1} C ${a.x - bulge} ${y1}, ${b.x - bulge} ${y2}, ${b.x} ${y2}`;
  }
  const rightwards = a.col < b.col;
  const x1 = rightwards ? a.x + a.w : a.x;
  const x2 = rightwards ? b.x : b.x + b.w;
  const dx = Math.max(24, Math.abs(x2 - x1) * 0.45) * (rightwards ? 1 : -1);
  return `M ${x1} ${y1} C ${x1 + dx} ${y1}, ${x2 - dx} ${y2}, ${x2} ${y2}`;
}

function ChainGraph({ columns, edges, gaps, focus, setFocus, variant, scope }: {
  columns: ChainColumn[]; edges: ChainEdge[]; gaps: ChainGap[]; focus: string | null; setFocus: (k: string | null) => void;
  variant: string | null; scope: EvidenceScope;
}) {
  const containerRef = useRef<HTMLDivElement>(null);
  const els = useRef(new Map<string, HTMLElement>());
  const [rects, setRects] = useState<Record<string, Rect>>({});
  const [hover, setHover] = useState<string | null>(null);
  const [showAll, setShowAll] = useState<string>("all");

  const colOf = useMemo(() => {
    const m = new Map<string, number>();
    columns.forEach((c, i) => c.nodes.forEach((n) => m.set(n.key, i)));
    return m;
  }, [columns]);
  // only the links between nodes that are on the page (the links from the chain itself are shown as "delivers"/step numbers)
  const drawn = useMemo(() => edges.filter((e) => colOf.has(e.from) && colOf.has(e.to) && e.from !== e.to), [edges, colOf]);
  const neighbours = useMemo(() => {
    const m = new Map<string, Set<string>>();
    for (const e of drawn) {
      (m.get(e.from) ?? m.set(e.from, new Set()).get(e.from)!).add(e.to);
      (m.get(e.to) ?? m.set(e.to, new Set()).get(e.to)!).add(e.from);
    }
    return m;
  }, [drawn]);
  const gapsByKey = useMemo(() => {
    const m = new Map<string, ChainGap[]>();
    for (const g of gaps) (m.get(g.key) ?? m.set(g.key, []).get(g.key)!).push(g);
    return m;
  }, [gaps]);

  const measure = useCallback(() => {
    const box = containerRef.current;
    if (!box) return;
    const cb = box.getBoundingClientRect();
    const next: Record<string, Rect> = {};
    els.current.forEach((el, k) => {
      const r = el.getBoundingClientRect();
      next[k] = { x: r.left - cb.left, y: r.top - cb.top, w: r.width, h: r.height, col: colOf.get(k) ?? 0 };
    });
    setRects((prev) => (JSON.stringify(prev) === JSON.stringify(next) ? prev : next));
  }, [colOf]);

  useLayoutEffect(() => { measure(); });
  useEffect(() => {
    const box = containerRef.current;
    if (!box) return;
    const ro = new ResizeObserver(measure);
    ro.observe(box);
    window.addEventListener("resize", measure);
    document.fonts?.ready.then(measure).catch(() => undefined);
    return () => { ro.disconnect(); window.removeEventListener("resize", measure); };
  }, [measure]);

  useEffect(() => { // "Show in chain" from the gaps panel: bring the node into view
    if (focus) els.current.get(focus)?.scrollIntoView({ block: "center", behavior: "smooth" });
  }, [focus]);

  const active = focus ?? hover; // a pinned node wins over a hover preview
  const related = active ? neighbours.get(active) ?? new Set<string>() : new Set<string>();
  const linkTypes = useMemo(() => [...new Map(drawn.map((e) => [e.type, e.label])).entries()], [drawn]);

  return (
    <Card withBorder padding="sm" data-testid="chain-graph">
      <Group justify="space-between" mb="xs" wrap="wrap">
        <Group gap="md" wrap="wrap" data-testid="chain-legend">
          {linkTypes.map(([type, label]) => (
            <Group key={type} gap={4} wrap="nowrap">
              <svg width="26" height="8"><line x1="1" y1="4" x2="25" y2="4" stroke={edgeColor(type)} strokeWidth="2.2" /></svg>
              <Text size="xs" c="dimmed">{tm(label)}</Text>
            </Group>
          ))}
          {drawn.some((e) => e.suspect) && (
            <Group gap={4} wrap="nowrap"><svg width="26" height="8"><line x1="1" y1="4" x2="25" y2="4" stroke="var(--mantine-color-orange-6)" strokeWidth="2.2" strokeDasharray="4 3" /></svg><Text size="xs" c="orange">{tx("suspect link")}</Text></Group>
          )}
        </Group>
        <Group gap="xs">
          <Text size="xs" c="dimmed">{tx("Click a node to trace its relationships")}</Text>
          <SegmentedControl size="xs" value={showAll} onChange={setShowAll} data-testid="chain-connections"
            data={[{ value: "all", label: tx("All links") }, { value: "focus", label: tx("Selected node only") }]} />
        </Group>
      </Group>
      <div className="chain-scroll">
        <div className="chain-graph" ref={containerRef} onClick={() => setFocus(null)}>
          {[false, true].map((front) => (
            <svg key={String(front)} className={front ? "chain-lines chain-lines-front" : "chain-lines"} data-testid={front ? "chain-lines" : "chain-lines-back"}>
              {drawn.map((e, i) => {
                const a = rects[e.from], b = rects[e.to];
                if (!a || !b) return null;
                const touches = !!active && (e.from === active || e.to === active);
                if (touches !== front) return null;
                const opacity = touches ? 1 : active ? 0.05 : showAll === "all" ? (e.suspect ? 0.8 : 0.4) : 0;
                const color = e.suspect ? "var(--mantine-color-orange-6)" : edgeColor(e.type);
                return (
                  <path key={`${e.type}-${e.from}-${e.to}-${i}`} d={linePath(a, b)} fill="none" stroke={color} strokeWidth={touches ? 2.4 : e.suspect ? 1.8 : 1.3}
                    strokeDasharray={e.suspect ? "5 4" : undefined} opacity={opacity} markerEnd={touches ? "url(#chain-arrow)" : undefined}
                    data-testid={`edge-${e.from}-${e.to}`} data-type={e.type} data-suspect={String(e.suspect)} data-active={touches ? "true" : undefined} />
                );
              })}
              {front && (
                <defs>
                  <marker id="chain-arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" markerUnits="userSpaceOnUse" orient="auto-start-reverse">
                    <path d="M 0 0 L 10 5 L 0 10 z" fill="context-stroke" />
                  </marker>
                </defs>
              )}
            </svg>
          ))}
          <div className="chain-cols">
            {columns.map((col) => (
              <div key={col.id} className="chain-col" data-testid={`chain-col-${col.id}`}>
                <Group justify="space-between" mb={8} wrap="nowrap">
                  <Text size="xs" tt="uppercase" fw={700} c="dimmed" style={{ letterSpacing: "0.04em" }}>{COLUMN_LABEL[col.id] ?? tm(col.label)}</Text>
                  <Badge size="xs" variant="light" color="gray" data-testid={`chain-col-count-${col.id}`}>{col.nodes.length}</Badge>
                </Group>
                <Stack gap={col.id === "steps" ? 12 : 8}>
                  {col.nodes.map((n) => (
                    <NodeCard key={n.key} node={n} column={col.id} gaps={gapsByKey.get(n.key) ?? []} state={n.key === active ? "active" : related.has(n.key) ? "related" : active ? "dim" : "idle"}
                      register={(el) => { if (el) els.current.set(n.key, el); else els.current.delete(n.key); }}
                      onToggle={() => setFocus(focus === n.key ? null : n.key)} onHover={(on) => setHover(on ? n.key : null)} variant={variant} scope={scope} />
                  ))}
                  {col.nodes.length === 0 && <Text size="xs" c="dimmed">{tx("none")}</Text>}
                </Stack>
              </div>
            ))}
          </div>
        </div>
      </div>
    </Card>
  );
}

function NodeCard({ node: n, column, gaps, state, register, onToggle, onHover, variant, scope }: {
  node: ChainNode; column: string; gaps: ChainGap[]; state: "idle" | "active" | "related" | "dim";
  register: (el: HTMLElement | null) => void; onToggle: () => void; onHover: (on: boolean) => void; variant: string | null; scope: EvidenceScope;
}) {
  const { key } = useProjectCtx();
  const off = column === "evidence" && n.applicable === false;
  const status = column === "evidence"
    ? (n.status === "not_applicable" ? <Badge size="xs" variant="outline" color="gray">{tx("Not applicable")}</Badge> : <EvidenceStatusBadge size="xs" status={(n.status ?? "missing") as "available"} scope={scope} />)
    : <VerificationBadge status={(n.status ?? "none") as VerificationStatus} />;
  return (
    <div ref={register} className={`chain-node is-${state}${off ? " is-off" : ""}`} tabIndex={0} role="button" aria-pressed={state === "active"}
      onClick={(e) => { e.stopPropagation(); onToggle(); }} onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); onToggle(); } }}
      onMouseEnter={() => onHover(true)} onMouseLeave={() => onHover(false)}
      data-testid={`chain-node-${n.key}`} data-column={column} data-status={n.status ?? ""} data-state={state} data-applicable={n.applicable === undefined ? undefined : String(n.applicable)}>
      <Group gap={5} wrap="nowrap" align="center">
        {column === "steps" && <span className="step-no" data-testid={`step-no-${n.key}`}>{n.step ?? "?"}</span>}
        <Link to={`/p/${key}/items/${n.key}`} className="item-key" onClick={(e) => e.stopPropagation()} data-testid={`chain-node-link-${n.key}`}>{n.key}</Link>
        {gaps.length > 0 && (
          <Tooltip label={<Stack gap={2}>{gaps.map((g, i) => <Text key={i} size="xs">{gapText(g, column === "evidence", scope).sentence}</Text>)}</Stack>} multiline maw={320}>
            <Badge size="xs" color="red" variant="filled" circle data-testid={`node-gaps-${n.key}`}>{gaps.length}</Badge>
          </Tooltip>
        )}
      </Group>
      <Text size="xs" lh={1.3} mt={3} lineClamp={2} title={n.title}>{n.title}</Text>
      {column === "steps" && n.role && <Text size="xs" fs="italic" c="petrol.7" lh={1.3} mt={2} data-testid={`step-role-${n.key}`}>{n.role}</Text>}
      <Group gap={4} mt={5} wrap="wrap">
        <span data-testid={`node-status-${n.key}`} data-status={n.status ?? ""}>{status}</span>
        {column === "requirements" && n.compliance && n.evidence_status && <EvidenceStatusBadge size="xs" status={n.evidence_status} scope={scope} testId={`node-evidence-${n.key}`} />}
        {column === "functions" && n.delivered && (
          <Tooltip label={tx("The chain delivers this function")}><Badge size="xs" variant="light" color="petrol" leftSection={<IconStarFilled size={9} />}>{tx("delivered")}</Badge></Tooltip>
        )}
        {column === "tests" && typeof n.physical_tests === "number" && (
          <Text size="10px" c="dimmed">{n.physical_tests === 0 ? tx("no physical test") : n.physical_tests === 1 ? tx("{n} physical test", { n: 1 }) : tx("{n} physical tests", { n: n.physical_tests })}</Text>
        )}
        {column === "evidence" && n.unscoped && (
          <Tooltip label={tx("The evidence has no applicability expression, so it is never counted as reusable.")} multiline maw={280}>
            <Badge size="xs" color="orange" variant="filled" leftSection={<IconAlertTriangle size={9} />} data-testid={`evidence-unscoped-${n.key}`}>{tx("no scope")}</Badge>
          </Tooltip>
        )}
        {column === "evidence" && n.suspect && <SuspectBadge />}
        {column === "evidence" && n.basis_suspect && (
          <Tooltip label={tx("The test case or run this evidence rests on changed after the link was made — review the link.")} multiline maw={280}>
            <Badge size="xs" color="orange" variant="light" leftSection={<IconAlertTriangle size={9} />} data-testid={`node-basis-suspect-${n.key}`}>{tx("basis changed")}</Badge>
          </Tooltip>
        )}
        <ApplicabilityWarning flag={n} evidence={column === "evidence"} testId={`node-applicability-error-${n.key}`} />
      </Group>
      {column === "functions" && (n.realized_by ?? []).length > 0 && (
        <Text size="10px" c="dimmed" mt={3} lh={1.2}>{tx("realised by")} {(n.realized_by ?? []).map((e) => e.key).join(", ")}</Text>
      )}
      {column === "evidence" && !n.unscoped && n.applicability && (
        <Text size="10px" mt={3} lh={1.2} data-testid={`node-scope-${n.key}`}>{off && variant ? <>{tx("exists, but only for")} </> : null}<Expr code={n.applicability} /></Text>
      )}
      <Text size="10px" c="dimmed" mt={3} lh={1.2}>{tm(n.type_label)} · {tm(n.state_label)}</Text>
    </div>
  );
}
