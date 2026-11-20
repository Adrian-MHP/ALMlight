import { Text, Tooltip } from "@mantine/core";
import type { MatrixAxis, MatrixOption } from "@/api/types";
import { tm } from "@/lib/i18n";

interface Counts { [row: string]: { [col: string]: { count: number; keys: string[] } } }

/** Background of a cell for the colour of its result option: a Mantine colour name, or a CSS colour as it is. */
function tint(color: string | null | undefined): string {
  if (!color) return "var(--mantine-color-gray-light)";
  return /^[a-z]+$/.test(color) ? `var(--mantine-color-${color}-light)` : color;
}

function solid(color: string | null | undefined): string {
  if (!color) return "var(--mantine-color-gray-6)";
  return /^[a-z]+$/.test(color) ? `var(--mantine-color-${color}-6)` : color;
}

/**
 * A rating table as a grid: the rows' options grow upwards, the columns' options to the right, every cell takes the colour
 * of its result. With `counts` the cells show how many items are in them (a click selects the cell); without, the result.
 */
export function MatrixGrid({ field, rows, cols, results, table, counts, onCell, active }: {
  field: string;
  rows: MatrixAxis;
  cols: MatrixAxis;
  results: MatrixOption[];
  table: Record<string, Record<string, string>>;
  counts?: Counts;
  onCell?: (row: string, col: string) => void;
  active?: { row: string; col: string } | null;
}) {
  const result = (key: string | undefined) => results.find((r) => r.key === key);
  const rowOptions = [...rows.options].reverse();
  return (
    <div className="matrix-grid" data-testid={`matrix-${field}`}>
      <div className="matrix-axis-y">{tm(rows.label)} →</div>
      <table>
        <tbody>
          {rowOptions.map((r) => (
            <tr key={r.key}>
              <th scope="row" title={tm(r.label)}>{tm(r.label)}</th>
              {cols.options.map((c) => {
                const res = result(table[r.key]?.[c.key]);
                const n = counts?.[r.key]?.[c.key]?.count ?? 0;
                const isActive = !!active && active.row === r.key && active.col === c.key;
                const clickable = !!counts && !!onCell && n > 0;
                const label = `${tm(r.label)} × ${tm(c.label)}: ${tm(res?.label ?? "")}`;
                return (
                  <Tooltip key={c.key} label={label} openDelay={300}>
                    <td style={{ background: tint(res?.color), outline: isActive ? "2px solid var(--mantine-primary-color-filled)" : undefined }}
                      className={clickable ? "clickable" : undefined} onClick={clickable ? () => onCell!(r.key, c.key) : undefined}
                      data-testid={`matrix-cell-${r.key}-${c.key}`} data-count={counts ? n : undefined} data-result={res?.key}>
                      {counts
                        ? (n ? <span className="risk-count" style={{ background: solid(res?.color) }}>{n}</span> : "")
                        : <Text span size="xs" fw={600}>{tm(res?.label ?? "")}</Text>}
                    </td>
                  </Tooltip>
                );
              })}
            </tr>
          ))}
          <tr><th />{cols.options.map((c) => <th key={c.key} title={tm(c.label)}>{tm(c.label)}</th>)}</tr>
        </tbody>
      </table>
      <div className="matrix-axis-x">{tm(cols.label)} →</div>
    </div>
  );
}
