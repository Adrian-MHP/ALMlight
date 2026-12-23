import type { LinkTypeDef } from "@/api/types";
import type { Model } from "@/lib/model";

const fits = (list: string[], key: string) => list.includes("*") || list.includes(key);

/** The structural link types a structure view is made of (all structural ones without a view). */
function inView(model: Model, view?: string | null): LinkTypeDef[] {
  const structural = model.config.link_types.filter((l) => l.structural);
  const links = view ? model.config.semantics.bom_views?.find((v) => v.key === view)?.links : undefined;
  return links ? structural.filter((l) => links.includes(l.key)) : structural;
}

/** The link type a line below `parentType` is made of, the way the server picks it: the first structural link type of
 *  the view (else of the default view, else any) that allows the pair. Its attributes are the line's attributes. */
export function lineLinkType(model: Model, parentType: string | undefined, childType: string | null | undefined,
  view?: string | null): LinkTypeDef | undefined {
  if (!parentType || !childType) return undefined;
  const preferred = view ? [] : (model.config.semantics.bom_views?.[0]?.links ?? []);
  return inView(model, view)
    .filter((l) => fits(l.sources, parentType) && fits(l.targets, childType))
    .sort((a, b) => Number(!preferred.includes(a.key)) - Number(!preferred.includes(b.key)))[0];
}

/** The item types that may be placed below an item of `parentType` in the structure (view). */
export function childTypes(model: Model, parentType: string | undefined, view?: string | null): string[] {
  if (!parentType) return [];
  const links = inView(model, view).filter((l) => fits(l.sources, parentType));
  const elements = model.config.semantics.element_types ?? [];  // the building blocks of a product come first: the usual pick in a BOM
  return model.config.item_types.filter((t) => links.some((l) => fits(l.targets, t.key))).map((t) => t.key)
    .sort((a, b) => Number(!elements.includes(a)) - Number(!elements.includes(b)));
}
