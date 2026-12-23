// Information classification (marking): labelling, not access control (docs/04, ADR-0050).
// The project's default marking and an item's own value (the model's `marking_field`); the higher one counts.

import type { Item, MarkingLevel, Project, ProjectConfig } from "@/api/types";

/** The level with this key in the model's ascending order; undefined for no marking or an unknown key. */
export function markingLevel(config: ProjectConfig, key: string | null | undefined): MarkingLevel | undefined {
  return key ? config.markings?.find((m) => m.key === key) : undefined;
}

function rank(config: ProjectConfig, key: string | null | undefined): number {
  return key ? (config.markings ?? []).findIndex((m) => m.key === key) : -1;
}

/** The marking an item carries: the highest of the project's default and its own value. */
export function itemMarking(config: ProjectConfig, project: Project, item: Pick<Item, "fields">): MarkingLevel | undefined {
  const field = config.semantics.marking_field;
  const own = field ? item.fields?.[field] : undefined;
  const ownKey = typeof own === "string" ? own : null;
  const best = rank(config, ownKey) > rank(config, project.marking) ? ownKey : project.marking;
  return markingLevel(config, best);
}

/** The line a banner or a header shows: the level's own text, else its label. */
export function markingText(level: MarkingLevel): string {
  return level.text || level.label;
}
