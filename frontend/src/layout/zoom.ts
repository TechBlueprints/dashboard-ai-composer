/**
 * Pane zoom — tap a pane to blow it up to the whole screen, tap again to
 * restore. Tracked by pane name (static layouts don't repeat a pane within
 * a state). Provided by LayoutEngine, consumed by PaneHost.
 */

import { createContext, useContext } from "react";

export interface ZoomState {
  zoomed: string | null;
  toggle: (name: string) => void;
}

export const ZoomContext = createContext<ZoomState | null>(null);

export function useZoom(): ZoomState | null {
  return useContext(ZoomContext);
}
