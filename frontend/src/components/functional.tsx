// Shared building blocks of the function-orientation pages (evidence reuse, functional chains, the shelf).

import type { ReactNode } from "react";
import { Alert, Badge, Button, Group, Text, Tooltip } from "@mantine/core";
import { IconAlertTriangle, IconCircleCheck, IconCircleDashed, IconCircleHalf2, IconCircleX, IconClockHour4, IconInfoCircle, IconRefresh, type Icon } from "@tabler/icons-react";
import type { ApplicabilityFlag, EvidenceScope, EvidenceStatus, FieldDef, PickerVariant, ShelfStatus, VariantRef } from "@/api/types";
import { ApiError } from "@/api/client";
import { PageHeader } from "@/components/PageHeader";
import type { Model } from "@/lib/model";
import { tm, tx } from "@/lib/i18n";

interface StatusStyle { color: string; label: string; hint: string; icon: Icon }

/** The evidence standing of a compliance requirement (docs/21 §21.5.2). */
export const EVIDENCE_STATUS: Record<EvidenceStatus, StatusStyle> = {
  available: { color: "green", label: tx("In place"), icon: IconCircleCheck,
    hint: tx("Applicable evidence is released and its link is up to date — it can be reused for this configuration.") },
  in_progress: { color: "blue", label: tx("In work"), icon: IconClockHour4,
    hint: tx("Applicable evidence exists but is not released yet.") },
  recheck: { color: "orange", label: tx("Recheck"), icon: IconRefresh,
    hint: tx("Applicable evidence is released, but the requirement, or the test or run the evidence rests on, changed after it was linked — review the links.") },
  missing: { color: "red", label: tx("Missing"), icon: IconCircleX,
    hint: tx("No applicable evidence for this configuration — it has to be demonstrated anew.") },
};

/** The readiness of a shelf cell or row (docs/21 §21.5.8). */
export const SHELF_STATUS: Record<ShelfStatus, StatusStyle> = {
  available: { color: "green", label: tx("Evidenced"), icon: IconCircleCheck,
    hint: tx("Every configuration that contains the feature has all evidence for the function in place.") },
  partial: { color: "yellow", label: tx("Partly evidenced"), icon: IconCircleHalf2,
    hint: tx("Some configurations that contain the feature have all evidence in place, others do not.") },
  missing: { color: "red", label: tx("Not evidenced"), icon: IconCircleX,
    hint: tx("None of the configurations that contain the feature has all evidence in place.") },
  none: { color: "gray", label: tx("Nothing to judge"), icon: IconCircleDashed,
    hint: tx("No stored configuration contains the feature, or the function needs no evidence.") },
};

/** The style of an evidence status. Without a configuration (`scope` any) "available" cannot mean "valid for this
 *  configuration": it only says accepted evidence with a scope exists for at least one — and the wording says so. */
export function evidenceStyle(status: EvidenceStatus, scope: EvidenceScope = "configuration", long = false): StatusStyle {
  const base = EVIDENCE_STATUS[status];
  if (scope === "configuration") return base;
  if (status === "available") {
    return { ...base, label: long ? tx("Evidence exists – for at least one configuration") : tx("Evidence exists"),
      hint: tx("Accepted evidence with a scope exists for at least one configuration — not necessarily for a particular one. Choose a configuration to see whether it is valid for it.") };
  }
  if (status === "missing") return { ...base, hint: tx("No evidence with a scope exists — it has to be demonstrated.") };
  return base;
}

export function EvidenceStatusBadge({ status, size = "sm", testId, scope = "configuration", long = false }: {
  status: EvidenceStatus | "not_required"; size?: "xs" | "sm" | "md"; testId?: string; scope?: EvidenceScope; long?: boolean;
}) {
  if (status === "not_required") {
    return <Badge size={size} variant="outline" color="gray" data-testid={testId}>{tx("No evidence needed")}</Badge>;
  }
  const s = evidenceStyle(status, scope, long);
  return (
    <Tooltip label={s.hint} multiline maw={300}>
      <Badge size={size} variant="light" color={s.color} leftSection={<s.icon size={11} />} data-testid={testId} data-status={status} style={long ? { maxWidth: "100%" } : undefined}>{s.label}</Badge>
    </Tooltip>
  );
}

/** One line near the configuration picker of the chain pages: without a configuration the evidence statuses are weaker. */
export function EvidenceScopeHint() {
  return (
    <Group gap={6} wrap="nowrap" align="flex-start" mb="sm" data-testid="evidence-scope-hint">
      <IconInfoCircle size={15} style={{ flexShrink: 0, marginTop: 2 }} color="var(--mantine-color-dimmed)" />
      <Text size="sm" c="dimmed">
        {tx("No configuration chosen: “evidence exists” means accepted evidence with a scope exists for at least one configuration. Choose a configuration to see whether it is valid for it.")}
      </Text>
    </Group>
  );
}

/** The configuration violates the feature model: the view is computed all the same, and says so. */
export function ConfigurationErrors({ errors, testId }: { errors: string[] | undefined; testId: string }) {
  if (!errors || errors.length === 0) return null;
  return (
    <Alert color="red" mb="md" icon={<IconAlertTriangle size={16} />} title={tx("Invalid configuration")} data-testid={testId}>
      {errors.map((e) => <Text key={e} size="sm">{e}</Text>)}
      <Text size="xs" c="dimmed" mt={4}>{tx("The result below is computed for the selection as it is.")}</Text>
    </Alert>
  );
}

/** An obsolete configuration can still be asked for: say that it is obsolete. */
export function ObsoleteNotice({ variant, testId }: { variant: VariantRef | null | undefined; testId: string }) {
  if (!variant?.obsolete) return null;
  return (
    <Alert color="yellow" mb="md" icon={<IconAlertTriangle size={16} />} data-testid={testId}>
      {tx("Configuration {title} is obsolete: it is no longer offered in the lists of configurations.", { title: variant.title })}
    </Alert>
  );
}

/** Whether a request failed because the configuration (variant) asked for does not exist in the project. */
export function isVariantNotFound(error: unknown): boolean {
  return error instanceof ApiError && error.status === 404 && error.details?.entity === "variant";
}

/** The configuration in the address (``?variant=``) does not exist, e.g. it was deleted: say so, do not fall back. */
export function VariantNotFound({ variantKey, onClear }: { variantKey: string; onClear: () => void }) {
  return (
    <Alert color="orange" mb="md" icon={<IconAlertTriangle size={16} />} title={tx("Configuration not found")} data-testid="variant-not-found">
      <Text size="sm">{tx("Configuration {key} does not exist in this project; it may have been deleted.", { key: variantKey })}</Text>
      <Button size="compact-xs" variant="light" mt="xs" onClick={onClear} data-testid="variant-not-found-clear">{tx("Show without a configuration")}</Button>
    </Alert>
  );
}

/** A configuration in a picker; one that violates the feature model is marked. */
export function configurationLabel(c: PickerVariant): string {
  return `${c.key} — ${c.title}${c.errors ? ` ⚠ ${tx("invalid")}` : ""}`;
}

/** An applicability expression over feature codes, as everywhere in the product. */
export function Expr({ code }: { code: string }) {
  return <Text span size="xs" className="mono" c="pink" style={{ overflowWrap: "anywhere" }}>{code}</Text>;
}

/** What a defective applicability expression (unreadable, or naming feature codes that do not exist) means for the view:
 *  evidence with one is never applicable; every other item counts as applying — nothing drops out silently. */
export function applicabilityReason(flag: ApplicabilityFlag, evidence: boolean): string {
  const codes = (flag.unknown_codes ?? []).join(", ");
  const reason = flag.applicability_issue === "unknown_code"
    ? tx("The applicability expression names unknown feature codes: {codes}.", { codes })
    : tx("The applicability expression cannot be read.");
  return `${reason} ${evidence ? tx("The evidence is never counted as applicable.") : tx("It counts as applying to every configuration.")}`;
}

/** An item whose applicability expression is defective: the mark says why, and what the view did about it. */
export function ApplicabilityWarning({ flag, evidence = false, testId = "applicability-error" }: { flag: ApplicabilityFlag; evidence?: boolean; testId?: string }) {
  if (!flag.applicability_error) return null;
  const unknown = flag.applicability_issue === "unknown_code";
  return (
    <Tooltip label={applicabilityReason(flag, evidence)} multiline maw={320}>
      <Badge size="xs" color="orange" variant="light" leftSection={<IconAlertTriangle size={10} />} data-testid={testId} data-issue={flag.applicability_issue ?? "unreadable"}
        data-codes={(flag.unknown_codes ?? []).join(",")}>
        {unknown ? tx("unknown feature code") : tx("expression unreadable")}
      </Badge>
    </Tooltip>
  );
}

/** The notice a project gets when its information model does not bind the view (as on the Risks page). */
export function FunctionalDisabled({ title, subtitle, children }: { title: string; subtitle: string; children: ReactNode }) {
  return (
    <>
      <PageHeader title={title} subtitle={subtitle} />
      <Text c="dimmed" data-testid="functional-disabled">{children}</Text>
    </>
  );
}

/** The label of an enum option of a model field (already in the user's language), else the translated value. */
export function optionLabel(field: FieldDef | undefined, value: unknown): string {
  const v = String(value);
  const o = field?.options?.find((x) => x.key === v);
  return o ? o.label : (tm(v) ?? v);
}

/** The regulation fields of a requirement: every enum, multi-enum and string field that has a value, in the order of
 *  the type, with the label of the field as a hint. Free text and numbers are left out. */
export function FieldChips({ model, type, fields }: { model: Model; type: string; fields: Record<string, unknown> }) {
  const chips: { key: string; label: string; text: string; outline: boolean }[] = [];
  for (const f of model.type(type)?.fields ?? []) {
    const raw = fields[f.key];
    if (raw === null || raw === undefined || raw === "") continue;
    if (f.type === "enum") chips.push({ key: f.key, label: f.label, text: optionLabel(f, raw), outline: false });
    else if (f.type === "multienum" && Array.isArray(raw)) raw.forEach((v) => chips.push({ key: `${f.key}-${v}`, label: f.label, text: optionLabel(f, v), outline: false }));
    else if (f.type === "string") chips.push({ key: f.key, label: f.label, text: String(raw), outline: true });
  }
  if (!chips.length) return null;
  return (
    <Group gap={4} wrap="wrap">
      {chips.map((c) => (
        <Tooltip key={c.key} label={c.label}>
          <Badge size="xs" radius="xs" variant={c.outline ? "outline" : "light"} color={c.outline ? "gray" : "navy"} style={{ textTransform: "none" }} data-field={c.key}>{c.text}</Badge>
        </Tooltip>
      ))}
    </Group>
  );
}

/** How a function is offered on a feature (the value of the shelf link's attribute) and its colour. */
export const OFFERING_STYLE: Record<string, { color: string; variant: "filled" | "outline" | "light" }> = {
  standard: { color: "petrol", variant: "filled" },
  option: { color: "petrol", variant: "outline" },
  premium: { color: "grape", variant: "filled" },
};

/** "3 compliance requirements" (singular and plural are separate interface texts). */
export function complianceCount(n: number): string {
  return n === 1 ? tx("{n} compliance requirement", { n: 1 }) : tx("{n} compliance requirements", { n });
}
