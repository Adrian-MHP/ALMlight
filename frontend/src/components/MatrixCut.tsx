import { Alert } from "@mantine/core";
import { tx } from "@/lib/i18n";

/** A traceability matrix larger than the server sends is cut: say so, with its full size. */
export function MatrixCut({ rows, cols, totalRows, totalCols }: { rows: number; cols: number; totalRows: number; totalCols: number }) {
  return (
    <Alert color="yellow" mb="md" data-testid="matrix-cut">
      {tx("Shows the first {rows} of {total_rows} rows and {cols} of {total_cols} columns: a larger matrix cannot be displayed.",
        { rows, total_rows: totalRows, cols, total_cols: totalCols })}
    </Alert>
  );
}
