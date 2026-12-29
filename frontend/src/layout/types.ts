/** layout/v2 document types (mirrors server/providers/layout/schema.py). */

import type { Aspect } from "./packer";

export interface WhenCondition {
  feed: string;
  path: string;
  equals: unknown;
}

/** A group member: a bare pane name, or a pane with an explicit weight
 *  controlling how much of the group's box it claims. */
export type GroupMember = string | { pane: string; weight?: number };

export interface RotationMember {
  pane?: string;
  group?: GroupMember[];
  /** Stacking for group members: "column" = top-to-bottom, "row" = side by side. */
  direction?: "column" | "row";
}

export interface Rotation {
  dwellSeconds: number;
  members: RotationMember[];
}

export interface Slot {
  pane?: string;
  group?: GroupMember[];
  rotation?: Rotation;
  weight?: number;
  /** Stacking for groups: "column" = top-to-bottom in document order,
   *  "row" = left-to-right; omitted = packer decides by aspect/weight. */
  direction?: "column" | "row";
}

export interface LayoutState {
  when?: WhenCondition;
  /** The display this state is for; omitted = 1, the main one. A browser on
   *  a second display opens the app with ?display=2. */
  display?: number;
  dwellSeconds?: number;
  /** A look: a whole-screen design that draws this state in place of its
   *  packed slots (looks/index.ts). "lcars" is this tree's own. Where the
   *  page has no look of that name, the slots are packed as usual. */
  screen?: string;
  slots: Slot[];
}

export interface LayoutDocument {
  schema: "layout/v2";
  dashboard: string;
  formFactor: string;
  /** nightMode: day and night colours (lib/theme.ts). look: the look that
   *  draws what covers a whole display (a message) where no state names
   *  one. And for each look, by its name (here "lcars"): `lcars`, its
   *  colours on every display, omitted = its own; `lcarsUntil`, the last
   *  day (YYYY-MM-DD, by the display's own clock) those colours are drawn;
   *  and its own settings, as its catalogue entry lists them (`lcarsMap`:
   *  whose live map its screens draw, lcars/LiveMap.tsx). */
  theme?: {
    nightMode?: "auto" | "on" | "off";
    look?: string;
    [lookSetting: string]: string | undefined;
  };
  states: Record<string, LayoutState>;
}

/** Pane catalog entry (frontend/src/panes/catalog.json). */
export interface CatalogEntry {
  name: string;
  topic: string;
  description: string;
  feeds: string[];
  size: { min: number; max: number };
  aspect: Aspect;
  preference?: string;
  conflictsWith?: string[];
  alertHint?: string;
  /** Whether the pane needs a model (server/providers/inference.py). */
  inference?: { level: "procedural" | "recommended" | "required"; why: string };
}
