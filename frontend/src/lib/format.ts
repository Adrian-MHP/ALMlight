import { intlLocale, tx } from "@/lib/i18n";

export function fmtDate(iso: string | null | undefined): string {
  if (!iso) return "–";
  return new Date(iso).toLocaleDateString(intlLocale(), { year: "numeric", month: "short", day: "2-digit" });
}

export function fmtDateTime(iso: string | null | undefined): string {
  if (!iso) return "–";
  return new Date(iso).toLocaleString(intlLocale(), { year: "numeric", month: "short", day: "2-digit", hour: "2-digit", minute: "2-digit" });
}

export function fmtRelative(iso: string | null | undefined): string {
  if (!iso) return "–";
  const diff = (Date.now() - new Date(iso).getTime()) / 1000;
  if (diff < 60) return tx("just now");
  if (diff < 3600) return tx("{Math} min ago", { Math: Math.floor(diff / 60) });
  if (diff < 86400) return tx("{Math} h ago", { Math: Math.floor(diff / 3600) });
  if (diff < 86400 * 7) return tx("{Math} d ago", { Math: Math.floor(diff / 86400) });
  return fmtDate(iso);
}

export function fmtBytes(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / 1024 / 1024).toFixed(1)} MB`;
}

export function humanize(key: string): string {
  return key.replace(/_/g, " ").replace(/^\w/, (c) => c.toUpperCase());
}

/** One pair of a keyvalue field as text: `OS = Linux`. */
export function fmtKeyValue(p: { key: string; value: string }): string {
  return `${p.key} = ${p.value}`;
}

/** A field value as one line of text — lists, test steps and a diagram canvas included. */
export function fmtValue(v: unknown, empty = "–"): string {
  if (v === null || v === undefined || v === "") return empty;
  if (Array.isArray(v)) {
    return v.map((x) => {
      if (x && typeof x === "object") {
        const pair = x as { key?: unknown; value?: unknown };   // a keyvalue pair
        if (typeof pair.key === "string" && typeof pair.value === "string" && Object.keys(pair).length === 2) return `${pair.key} = ${pair.value}`;
        return Object.values(x).join(" → ");
      }
      return String(x);
    }).join(", ");
  }
  if (typeof v === "boolean") return v ? tx("Yes") : tx("No");
  if (typeof v === "object") {
    const canvas = v as { nodes?: unknown[]; edges?: unknown[] };
    if (Array.isArray(canvas.nodes) && Array.isArray(canvas.edges)) {
      return tx("{n} elements, {m} relationships", { n: canvas.nodes.length, m: canvas.edges.length });
    }
    return Object.entries(v).map(([k, x]) => `${k}: ${String(x)}`).join(", ");
  }
  return String(v);
}
