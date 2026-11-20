import { useState } from "react";
import { Button, Menu, Progress, Tooltip } from "@mantine/core";
import { notifications } from "@mantine/notifications";
import { IconDownload } from "@tabler/icons-react";
import { downloadUrl } from "@/api/client";
import type { RunResult } from "@/api/types";
import { locale, tx } from "@/lib/i18n";

export const RESULT_COLORS: Record<string, string> = { passed: "green", failed: "red", blocked: "orange", skipped: "gray", not_run: "gray.3" };

export const RESULT_LABELS: Record<RunResult, string> = {
  passed: tx("Passed"), failed: tx("Failed"), blocked: tx("Blocked"), skipped: tx("Skipped"), not_run: tx("Not run"),
};

/** A duration in milliseconds as "29 s", "15 min" or "2 h 4 min". */
export function fmtDuration(ms: number | null | undefined): string {
  if (ms === null || ms === undefined) return "–";
  const s = Math.round(ms / 1000);
  if (s < 60) return `${s} s`;
  const m = Math.round(s / 60);
  if (m < 60) return `${m} min`;
  const h = Math.floor(m / 60);
  const rest = m % 60;
  if (h < 48) return rest ? `${h} h ${rest} min` : `${h} h`;
  return `${Math.round(h / 24)} d`;
}

/** Stacked bar of a run: passed / failed / blocked / skipped of all records, the rest is not yet run. */
export function RunProgressBar({ total, passed, failed, blocked, skipped = 0, size = "md", testId }: {
  total: number; passed: number; failed: number; blocked: number; skipped?: number; size?: "sm" | "md" | "lg" | "xl"; testId?: string;
}) {
  const part = (n: number) => (total > 0 ? (100 * n) / total : 0);
  const sections: [string, number, string][] = [["passed", passed, "green"], ["failed", failed, "red"], ["blocked", blocked, "orange"], ["skipped", skipped, "gray"]];
  return (
    <Progress.Root size={size} data-testid={testId}>
      {sections.map(([k, n, color]) => n > 0 && (
        <Tooltip key={k} label={`${RESULT_LABELS[k as RunResult]}: ${n}`}>
          <Progress.Section value={part(n)} color={color} />
        </Tooltip>
      ))}
    </Progress.Root>
  );
}

/** Downloads a file through fetch so that a refusal (e.g. too many step rows) shows as a message in the app instead of
 *  navigating the browser to the raw error answer. */
export async function downloadFile(path: string, fallbackName: string, hint?: string): Promise<void> {
  try {
    const res = await fetch(downloadUrl(path), { credentials: "same-origin", headers: { "Accept-Language": locale() } });
    if (!res.ok) {
      let message = `${res.status} ${res.statusText}`;
      try { message = (await res.json())?.error?.message ?? message; } catch { /* not JSON */ }
      notifications.show({ color: "red", title: tx("Export failed"), message: res.status === 422 && hint ? `${message} ${hint}` : message });
      return;
    }
    const name = /filename\*?=(?:UTF-8'')?"?([^";]+)"?/i.exec(res.headers.get("content-disposition") ?? "")?.[1];
    const url = URL.createObjectURL(await res.blob());
    const a = document.createElement("a");
    a.href = url;
    a.download = name ? decodeURIComponent(name) : fallbackName;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 10_000);
  } catch (e) {
    notifications.show({ color: "red", title: tx("Export failed"), message: String(e) });
  }
}

/** Export of one run: Excel, CSV and JSON of the results (also without the step rows), JUnit XML for CI tools. */
export function RunExportMenu({ projectKey, runKey, size = "xs", compact = false }: {
  projectKey: string; runKey: string; size?: "xs" | "sm"; compact?: boolean;
}) {
  const [busy, setBusy] = useState(false);
  const get = async (suffix: string, name: string, hint?: string) => {
    setBusy(true);
    try { await downloadFile(`/projects/${projectKey}/test-runs/${runKey}/${suffix}`, `${runKey}-${name}`, hint); } finally { setBusy(false); }
  };
  const noSteps = tx("Export without the step results instead.");
  return (
    <Menu position="bottom-end">
      <Menu.Target>
        <Button size={compact ? "compact-xs" : size} variant="default" leftSection={<IconDownload size={14} />} data-testid="run-export"
          loading={busy} aria-label={tx("Export")}>{tx("Export")}</Button>
      </Menu.Target>
      <Menu.Dropdown>
        <Menu.Item onClick={() => get("export.xlsx", "results.xlsx", noSteps)} data-testid="export-xlsx">{tx("Excel")}</Menu.Item>
        <Menu.Item onClick={() => get("export.csv", "results.csv")} data-testid="export-csv">{tx("CSV")}</Menu.Item>
        <Menu.Item onClick={() => get("export.json", "results.json", noSteps)} data-testid="export-json">{tx("JSON")}</Menu.Item>
        <Menu.Item onClick={() => get("export.xlsx?steps=false", "results.xlsx")} data-testid="export-xlsx-nosteps">{tx("Excel without step results")}</Menu.Item>
        <Menu.Item onClick={() => get("export.json?steps=false", "results.json")} data-testid="export-json-nosteps">{tx("JSON without step results")}</Menu.Item>
        <Menu.Divider />
        <Menu.Item onClick={() => get("export-junit", "junit.xml")} data-testid="export-junit">{tx("JUnit XML")}</Menu.Item>
        <Menu.Divider />
        <Menu.Label>{tx("PDF test report")}</Menu.Label>
        <Menu.Item onClick={() => get("export.pdf?steps=failed", "report.pdf")} data-testid="export-pdf">{tx("PDF report, steps of failed tests")}</Menu.Item>
        <Menu.Item onClick={() => get("export.pdf?steps=all", "report.pdf")} data-testid="export-pdf-all">{tx("PDF report, all steps")}</Menu.Item>
        <Menu.Item onClick={() => get("export.pdf?steps=none", "report.pdf")} data-testid="export-pdf-none">{tx("PDF report without steps")}</Menu.Item>
      </Menu.Dropdown>
    </Menu>
  );
}
