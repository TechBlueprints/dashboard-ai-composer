/**
 * The saved descriptions of home screens. A deployment keeps one for each
 * display of a dashboard beside that dashboard's layout,
 * layouts/home/<dashboard>.<display>[.<state>][.portrait].json, and
 * stage-frontend.sh lays them here (deployment/README.md, "A home screen as a description").
 */

import type { ScreenDoc, SetScreen } from "lcars-ai-composer";

/** What such a file holds: a set screen (the kit's spec.ts). */
export type HomeDoc = Pick<ScreenDoc, "ask" | "edited" | "touch"> & {
  set: SetScreen;
  /** How large it is drawn (the kit's LcarsScreen). "width": as large as a
   *  display as high as this one is wide, which is how a tall one is read. */
  scale?: number | "width";
  /** Read from across a room, as a second display is: drawn as large as one
   *  (useDisplayScale), and with `scale: "width"` by that and its shape. */
  far?: boolean;
};

const files = import.meta.glob<HomeDoc>("../../deployment/home/*.json", { eager: true, import: "default" });
const SAVED = new Map(Object.entries(files).map(([path, doc]) => [path.replace(/^.*\/|\.json$/g, ""), doc]));

/** The one for this display of the dashboard: for the layout's state and for the
 *  way it stands where there is one, else the plainer. */
export function savedHome(dashboard: string, display: number, state?: string, portrait = false): HomeDoc | undefined {
  const any = `${dashboard}.${display}`;
  const names = [...(state ? [`${any}.${state}`] : []), any];
  for (const name of names) {
    const found = (portrait && SAVED.get(`${name}.portrait`)) || SAVED.get(name);
    if (found) return found;
  }
  return undefined;
}
