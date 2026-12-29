/**
 * The pane catalogue the page is built with: this tree's panes
 * (catalog.json) and the panes a deployment brings
 * (../deployment/<name>.catalog.json, see ../deployment/README.md).
 *
 * The server merges the same files by the same rules
 * (server/providers/layout/catalog.py), so the page and the server agree on
 * which panes there are.
 */

import rawCatalog from "./catalog.json";
import type { CatalogEntry } from "../layout/types";

const LEVELS = ["procedural", "recommended", "required"];

type CatalogFile = { panes?: CatalogEntry[] };

/** This tree's entries, then each file's in name order; refusals as sentences. */
export function mergeCatalogue(
  own: CatalogEntry[],
  brought: Array<[string, CatalogEntry[]]>,
): { panes: CatalogEntry[]; refusals: string[] } {
  const panes = [...own];
  const names = new Set(panes.map((p) => p.name));
  const refusals: string[] = [];
  for (const [source, entries] of brought) {
    for (const entry of entries) {
      if (!entry?.name) refusals.push(`${source}: an entry has no name`);
      else if (names.has(entry.name)) refusals.push(`${source}: pane "${entry.name}" is already in the catalogue`);
      else if (!LEVELS.includes(entry.inference?.level ?? "") || (entry.inference?.why ?? "").trim().length < 12)
        refusals.push(`${source}: pane "${entry.name}": it does not say whether it needs a model`);
      else {
        names.add(entry.name);
        // "after": the pane it stands behind; without it, at the end
        const { after, ...rest } = entry as CatalogEntry & { after?: string };
        const at = panes.findIndex((p) => p.name === after);
        panes.splice(at < 0 ? panes.length : at + 1, 0, rest);
      }
    }
  }
  return { panes, refusals };
}

const files = import.meta.glob<CatalogFile>("../deployment/*.catalog.json", { eager: true, import: "default" });

const merged = mergeCatalogue(
  rawCatalog.panes as CatalogEntry[],
  Object.keys(files)
    .sort()
    .map((path) => [path.split("/").pop() ?? path, files[path].panes ?? []]),
);
for (const refusal of merged.refusals) console.error(`pane catalogue: ${refusal}`);

export const CATALOGUE: CatalogEntry[] = merged.panes;
