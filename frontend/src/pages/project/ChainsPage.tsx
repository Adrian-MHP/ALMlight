import { Avatar, Badge, Card, Group, Select, SimpleGrid, Stack, Text, Tooltip } from "@mantine/core";
import { IconAlertTriangle, IconCircleCheck } from "@tabler/icons-react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { useChains } from "@/api/hooks";
import type { ChainSummary, EvidenceScope } from "@/api/types";
import { VerificationBadge } from "@/components/badges";
import { ApplicabilityWarning, ConfigurationErrors, configurationLabel, EvidenceScopeHint, EvidenceStatusBadge, Expr, FunctionalDisabled, isVariantNotFound, ObsoleteNotice, VariantNotFound } from "@/components/functional";
import { PageHeader } from "@/components/PageHeader";
import { stateColor } from "@/lib/model";
import { tm, tx } from "@/lib/i18n";
import { useProjectCtx } from "./ProjectLayout";

/** The functional chains of the project: one card per chain with its roll-up, gaps and suspect links. */
export function ChainsPage() {
  const { key } = useProjectCtx();
  const [params, setParams] = useSearchParams();
  const variant = params.get("variant");
  const { data, error, isPlaceholderData } = useChains(key, variant);
  const clearVariant = () => { const next = new URLSearchParams(params); next.delete("variant"); setParams(next, { replace: true }); };
  if (error && variant && isVariantNotFound(error)) {
    return (
      <>
        <PageHeader title={tx("Functional chains")} subtitle={tx("Along each chain: is every step specified, realised, tested and evidenced — and where are the gaps?")} />
        <VariantNotFound variantKey={variant} onClear={clearVariant} />
      </>
    );
  }
  if (!data) return null;
  if (!data.enabled) {
    return (
      <FunctionalDisabled title={tx("Functional chains")} subtitle={tx("Along each chain: is every step specified, realised, tested and evidenced?")}>
        {tx("This project's information model has no functional chain type with an ordered step link.")}
      </FunctionalDisabled>
    );
  }
  const chains = data.chains ?? [];
  const total = (f: (c: ChainSummary) => number) => chains.reduce((n, c) => n + f(c), 0);
  const withGaps = chains.filter((c) => c.gaps > 0).length;
  return (
    <>
      <PageHeader title={tx("Functional chains")} subtitle={tx("Along each chain: is every step specified, realised, tested and evidenced — and where are the gaps?")}
        actions={
          <Select placeholder={tx("All configurations (nothing filtered)")} label={tx("Configuration")} clearable searchable w={{ base: "100%", sm: 420 }}
            value={variant} data-testid="chains-variant"
            onChange={(v) => { const next = new URLSearchParams(params); if (v) next.set("variant", v); else next.delete("variant"); setParams(next, { replace: true }); }}
            data={[...(data.variants ?? []), ...(variant && data.variant && !(data.variants ?? []).some((v) => v.key === variant) ? [data.variant] : [])]
              .map((v) => ({ value: v.key, label: configurationLabel(v) }))} />
        } />
      {data.evidence_scope === "any" && <EvidenceScopeHint />}
      <ObsoleteNotice variant={data.variant} testId="chains-obsolete" />
      <ConfigurationErrors errors={data.errors} testId="chains-errors" />
      <SimpleGrid cols={{ base: 2, md: 4 }} spacing="xs" mb="md" data-testid="chains-kpis">
        {[
          ["chains", tx("Chains"), chains.length, "navy"],
          ["with-gaps", tx("Chains with gaps"), withGaps, withGaps ? "red" : "green"],
          ["gaps", tx("Gaps"), total((c) => c.gaps), total((c) => c.gaps) ? "red" : "green"],
          ["suspect", tx("Suspect links"), total((c) => c.suspect_links), total((c) => c.suspect_links) ? "orange" : "green"],
        ].map(([id, label, value, color]) => (
          <Card key={id as string} withBorder padding="xs" style={{ borderTop: `3px solid var(--mantine-color-${color}-6)` }} data-testid={`chains-kpi-${id}`}>
            <Text size="xs" tt="uppercase" fw={600} c="dimmed">{label}</Text>
            <Text fz={26} fw={650} lh={1.15} c={value ? (color as string) : "dimmed"}>{value}</Text>
          </Card>
        ))}
      </SimpleGrid>
      {data.variant && (
        <Text size="sm" c="dimmed" mb="sm" data-testid="chains-config-note">
          {tx("Counts for {title}: items that do not apply to this configuration are left out.", { title: data.variant.title })}
        </Text>
      )}
      <SimpleGrid cols={{ base: 1, lg: 2 }} spacing="md" style={{ opacity: isPlaceholderData ? 0.55 : 1, transition: "opacity .15s" }}>
        {chains.map((c) => <ChainCard key={c.key} chain={c} variant={variant} scope={data.evidence_scope ?? "configuration"} />)}
      </SimpleGrid>
      {chains.length === 0 && <Text c="dimmed">{tx("No functional chains yet. Create items of the chain type and link the functions and steps.")}</Text>}
    </>
  );
}

function Stat({ label, value }: { label: string; value: number }) {
  return (
    <div>
      <Text fz={20} fw={650} lh={1.1}>{value}</Text>
      <Text size="xs" c="dimmed">{label}</Text>
    </div>
  );
}

function ChainCard({ chain: c, variant, scope }: { chain: ChainSummary; variant: string | null; scope: EvidenceScope }) {
  const { key, model } = useProjectCtx();
  const navigate = useNavigate();
  const to = `/p/${key}/chains/${encodeURIComponent(c.key)}${variant ? `?variant=${encodeURIComponent(variant)}` : ""}`;
  return (
    <Card withBorder className="clickable chain-card" onClick={() => navigate(to)} data-testid={`chain-${c.key}`} data-applicable={String(c.applicable)}
      style={{ opacity: c.applicable ? 1 : 0.62, borderLeft: `4px solid var(--mantine-color-${c.gaps ? "red" : "green"}-6)` }}>
      <Group justify="space-between" wrap="nowrap" align="flex-start" gap="xs">
        <Group gap={8} wrap="nowrap" align="baseline">
          <Link to={to} className="item-key" onClick={(e) => e.stopPropagation()} data-testid={`chain-link-${c.key}`}>{c.key}</Link>
          <Text fw={600} lh={1.3}>{c.title}</Text>
        </Group>
        <Badge size="sm" variant="light" color={stateColor(model.state(c.type, c.state)?.color, model.state(c.type, c.state)?.category)} style={{ flexShrink: 0 }}>{tm(c.state_label)}</Badge>
      </Group>
      <Group gap="xs" mt={6}>
        {c.kind_label && <Badge size="sm" variant="outline" color="petrol" style={{ textTransform: "none" }} data-testid={`chain-kind-${c.key}`}>{tm(c.kind_label)}</Badge>}
        {c.owner && (
          <Group gap={4} wrap="nowrap">
            <Avatar size={20} radius="xl" color="petrol">{c.owner.display_name.slice(0, 2).toUpperCase()}</Avatar>
            <Text size="xs" c="dimmed" data-testid={`chain-owner-${c.key}`}>{c.owner.display_name}</Text>
          </Group>
        )}
        <ApplicabilityWarning flag={c} testId={`chain-applicability-error-${c.key}`} />
        {c.applicability && (
          <Text size="xs" c="dimmed">{tx("applies to")} <Expr code={c.applicability} />{!c.applicable && <> — <Text span size="xs" c="orange" fw={600}>{tx("not this configuration")}</Text></>}</Text>
        )}
      </Group>
      <Group gap={4} mt={8} align="baseline">
        <Text size="xs" c="dimmed">{tx("Delivers")}</Text>
        {c.functions.map((f) => (
          <Tooltip key={f.key} label={f.title}>
            <Badge size="sm" variant="light" color="navy" component={Link} to={`/p/${key}/items/${f.key}`} onClick={(e: React.MouseEvent) => e.stopPropagation()}
              style={{ textTransform: "none", cursor: "pointer" }}>{f.key} · {f.title}</Badge>
          </Tooltip>
        ))}
        {c.functions.length === 0 && <Text size="xs" c="dimmed">{tx("none")}</Text>}
      </Group>
      <SimpleGrid cols={4} mt="sm" spacing="xs">
        <Stat label={tx("Steps")} value={c.steps} /><Stat label={tx("Requirements")} value={c.requirements} />
        <Stat label={tx("Tests")} value={c.tests} /><Stat label={tx("Evidence")} value={c.evidence} />
      </SimpleGrid>
      <Stack gap={6} mt="sm">
        <Group gap="xs">
          <Text size="xs" c="dimmed" w={78}>{tx("Verification")}</Text>
          <span data-testid={`chain-verification-${c.key}`} data-status={c.verification}><VerificationBadge status={c.verification} /></span>
          <Text size="xs" c="dimmed" ml="xs">{tx("Evidence")}</Text>
          <span data-testid={`chain-evidence-${c.key}`} data-status={c.evidence_status}><EvidenceStatusBadge status={c.evidence_status} scope={scope} long /></span>
        </Group>
        <Group gap="xs">
          {c.gaps > 0
            ? <Badge color="red" variant="light" leftSection={<IconAlertTriangle size={11} />} data-testid={`chain-gaps-${c.key}`}>{c.gaps === 1 ? tx("{n} gap", { n: 1 }) : tx("{n} gaps", { n: c.gaps })}</Badge>
            : <Badge color="green" variant="light" leftSection={<IconCircleCheck size={11} />} data-testid={`chain-gaps-${c.key}`}>{tx("no gaps")}</Badge>}
          {c.suspect_links > 0 && (
            <Badge color="orange" variant="light" leftSection={<IconAlertTriangle size={11} />} data-testid={`chain-suspect-${c.key}`}>
              {c.suspect_links === 1 ? tx("{n} suspect link", { n: 1 }) : tx("{n} suspect links", { n: c.suspect_links })}
            </Badge>
          )}
        </Group>
      </Stack>
    </Card>
  );
}
