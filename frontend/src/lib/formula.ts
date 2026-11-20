import type { FieldDef } from "@/api/types";
import { tx } from "@/lib/i18n";

/**
 * Preview of computed fields while a form is edited — the same small language as the server
 * (numbers, field names, + - * / // %, parentheses, min/max/abs/round). The server stays authoritative:
 * it recomputes on save, so a preview only has to be right for the common case.
 */
const FUNCTIONS: Record<string, (...a: number[]) => number> = {
  min: Math.min, max: Math.max, abs: Math.abs, round: (v: number, nd = 0) => Math.round(v * 10 ** nd) / 10 ** nd,
};

class Missing extends Error {}

export function evalFormula(expr: string, values: Record<string, unknown>): number | null {
  const tokens = expr.match(/\d+(?:\.\d+)?|[A-Za-z_][A-Za-z0-9_]*|\/\/|[-+*/%(),]/g) ?? [];
  let i = 0;
  const peek = () => tokens[i];
  const take = (t?: string) => {
    const tok = tokens[i++];
    if (t !== undefined && tok !== t) throw new Error(tx("expected {t}", { t: t }));
    return tok;
  };
  const primary = (): number => {
    const tok = take();
    if (tok === undefined) throw new Error("end");
    if (tok === "(") { const v = sum(); take(")"); return v; }
    if (tok === "-") return -primary();
    if (tok === "+") return primary();
    if (/^\d/.test(tok)) return Number(tok);
    if (peek() === "(" && FUNCTIONS[tok]) {
      take("(");
      const args: number[] = [];
      if (peek() !== ")") { args.push(sum()); while (peek() === ",") { take(","); args.push(sum()); } }
      take(")");
      return FUNCTIONS[tok](...args);
    }
    const v = values[tok];
    if (typeof v !== "number" || Number.isNaN(v)) throw new Missing(tok);
    return v;
  };
  const product = (): number => {
    let v = primary();
    while (["*", "/", "//", "%"].includes(peek() ?? "")) {
      const op = take(), r = primary();
      if ((op === "/" || op === "//" || op === "%") && r === 0) throw new Missing(tx("division by zero"));
      v = op === "*" ? v * r : op === "/" ? v / r : op === "//" ? Math.floor(v / r) : v - r * Math.floor(v / r);
    }
    return v;
  };
  const sum = (): number => {
    let v = product();
    while (peek() === "+" || peek() === "-") v = take() === "+" ? v + product() : v - product();
    return v;
  };
  try {
    const v = sum();
    return i === tokens.length && Number.isFinite(v) ? v : null;
  } catch {
    return null;
  }
}

/** A field whose value the server computes (formula, classification or matrix): shown read-only, never sent. */
export function isComputed(d: FieldDef | undefined | null): boolean {
  return !!(d && (d.formula || d.classify || d.matrix));
}

/** Per enum field whose options all carry a score: option key -> score (what a formula computes with). */
function scoreTables(defs: FieldDef[]): Record<string, Record<string, number>> {
  const out: Record<string, Record<string, number>> = {};
  for (const d of defs) {
    if (d.type === "enum" && d.options.length && d.options.every((o) => typeof o.value === "number")) {
      out[d.key] = Object.fromEntries(d.options.map((o) => [o.key, o.value as number]));
    }
  }
  return out;
}

/** The values with every scored enum replaced by its option's score (an unknown option counts as not rated). */
function numericView(scores: Record<string, Record<string, number>>, values: Record<string, unknown>): Record<string, unknown> {
  const keys = Object.keys(scores);
  if (!keys.length) return values;
  const view = { ...values };
  for (const k of keys) {
    if (k in view) {
      const v = view[k];
      if (typeof v === "string" && Object.prototype.hasOwnProperty.call(scores[k], v)) view[k] = scores[k][v];
      else delete view[k];
    }
  }
  return view;
}

/** The values with every formula, classification and matrix field recomputed, in definition order. */
export function withComputed(defs: FieldDef[], values: Record<string, unknown>): Record<string, unknown> {
  if (!defs.some(isComputed)) return values;
  const out: Record<string, unknown> = { ...values };
  const scores = scoreTables(defs);
  for (const d of defs) {
    if (d.matrix) {
      const row = out[d.matrix.rows], col = out[d.matrix.cols];
      const own = (o: object | undefined, k: string) => !!o && Object.prototype.hasOwnProperty.call(o, k);
      const cells = typeof row === "string" && own(d.matrix.table, row) ? d.matrix.table[row] : undefined;
      const result = typeof col === "string" && cells && own(cells, col) ? cells[col] : undefined;
      if (result === undefined || !d.options.some((o) => o.key === result)) delete out[d.key];
      else out[d.key] = result;
    } else if (d.formula) {
      const v = evalFormula(d.formula, numericView(scores, out));
      if (v === null) delete out[d.key];
      else out[d.key] = d.type === "integer" ? Math.round(v) : Math.round(v * 1e6) / 1e6;
    } else if (d.classify) {
      const base = out[d.classify.field];
      let level: string | undefined;
      if (typeof base === "number") {
        for (const [threshold, option] of [...d.classify.bands].sort((a, b) => a[0] - b[0])) if (base >= threshold) level = option;
      }
      if (level === undefined) delete out[d.key];
      else out[d.key] = level;
    }
  }
  return out;
}
