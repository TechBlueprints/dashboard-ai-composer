/**
 * The saved descriptions of home screens. A deployment keeps one for each
 * display of a dashboard beside that dashboard's layout,
 * layouts/home/<dashboard>.<display>.json, and stage-frontend.sh lays them
 * here (deployment/README.md, "A home screen as a description").
 */

import type { ScreenDoc, SetScreen } from "lcars-ai-composer";

/** What such a file holds: a set screen (the kit's spec.ts). */
export type HomeDoc = Pick<ScreenDoc, "ask" | "edited" | "scale" | "touch"> & { set: SetScreen };

const files = import.meta.glob<HomeDoc>("../../deployment/home/*.json", { eager: true, import: "default" });
const SAVED = new Map(Object.entries(files).map(([path, doc]) => [path.replace(/^.*\/|\.json$/g, ""), doc]));

export const savedHome = (dashboard: string, display: number): HomeDoc | undefined => SAVED.get(`${dashboard}.${display}`);
