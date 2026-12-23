import { Badge, Tooltip } from "@mantine/core";
import { IconTag } from "@tabler/icons-react";
import type { MarkingLevel } from "@/api/types";
import { markingText } from "@/lib/marking";
import { tx } from "@/lib/i18n";

const NOTE = () => tx("Marking is a label, not access control: it does not change who can read or export anything.");

/** A band across the top or the bottom of the project pages: the project's default marking. */
export function MarkingBanner({ level, position }: { level: MarkingLevel; position: "top" | "bottom" }) {
  const dark = ["yellow", "green", "teal", "orange"].includes(level.color);
  return (
    <div role="note" title={NOTE()} data-testid={`marking-banner-${position}`} data-marking={level.key}
      style={{
        background: `var(--mantine-color-${level.color}-6)`, color: dark ? "#111" : "#fff", textAlign: "center",
        fontWeight: 700, fontSize: 12, letterSpacing: 0.4, padding: "3px 8px", textTransform: "uppercase",
        ...(position === "bottom" ? { position: "sticky", bottom: 0, zIndex: 20, marginTop: 24 } : { marginBottom: 12 }),
      }}>
      {markingText(level)}
    </div>
  );
}

/** The marking of one item (or of an export) as a badge. */
export function MarkingBadge({ level, size = "md" }: { level: MarkingLevel; size?: "xs" | "sm" | "md" | "lg" }) {
  return (
    <Tooltip label={NOTE()} multiline w={260}>
      <Badge size={size} color={level.color} variant="filled" leftSection={<IconTag size={11} />} data-testid="marking-badge"
        data-marking={level.key}>
        {level.label}
      </Badge>
    </Tooltip>
  );
}
