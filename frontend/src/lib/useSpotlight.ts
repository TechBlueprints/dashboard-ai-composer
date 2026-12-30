/**
 * Shared POI spotlight — every pane using this hook spotlights the SAME
 * activity at the same moment.
 *
 * The index is derived from the wall clock (floor(now / dwell) % count)
 * over the same feed-ordered activity list, so panes need no cross-pane
 * wiring to stay synchronized: the map's highlighted marker, the spotlight
 * card, and any photo pane all advance together, even across separate
 * layout slots.
 */

import { useEffect, useMemo, useState } from "react";
import { useFeed } from "./useFeed";

export const SPOTLIGHT_DWELL_SECONDS = 20;

/**
 * Stepping by hand (a touch on Back or Next). Kept outside the hook so every
 * pane of this browser moves together, as it does by the clock. A step also
 * restarts the dwell, so the place that was asked for gets its full time.
 */
let shift = 0;
let phase = 0;
const steppers = new Set<() => void>();

function tickAt(now: number, dwellMs: number): number {
  return Math.floor((now - phase) / dwellMs) + shift;
}

export function stepSpotlight(
  by: number,
  dwellSeconds: number = SPOTLIGHT_DWELL_SECONDS,
): void {
  const dwellMs = dwellSeconds * 1000;
  const now = Date.now();
  const target = tickAt(now, dwellMs) + by;
  phase = now % dwellMs;
  shift += target - tickAt(now, dwellMs);
  steppers.forEach((update) => update());
}

export interface SpotlightActivity {
  name?: string;
  category?: string;
  lat?: number;
  lon?: number;
  drive_time?: number | string;
  distance?: string;
  description?: string;
  /** Who wrote the description: "ai" and "ai-photo" are the house LLM. */
  description_source?: string;
  stars?: number;
  photo_url?: string;
  photo_source?: string;
  /** One of the family's own photos, shown as a place of its own. */
  is_memory?: boolean;
  /** A place found over the network whose picture is one of the family's
   *  own photos, taken there. */
  memory_photo?: boolean;
}

interface ActivitiesData {
  activities?: SpotlightActivity[];
  location_name?: string;
}

export interface Spotlight {
  /** Mappable activities (have coordinates), in feed order. */
  activities: SpotlightActivity[];
  index: number;
  activity: SpotlightActivity | null;
  locationName?: string;
}

export function useSpotlight(
  dwellSeconds: number = SPOTLIGHT_DWELL_SECONDS,
  feed = "activities",
): Spotlight {
  const data = useFeed<ActivitiesData>(feed);

  const activities = useMemo(
    () =>
      (data?.activities ?? []).filter(
        (a) => a.lat != null && a.lon != null,
      ),
    [data],
  );

  const dwellMs = dwellSeconds * 1000;
  const [tick, setTick] = useState(() => tickAt(Date.now(), dwellMs));

  useEffect(() => {
    // Check every second; setState with an unchanged value is a no-op, so
    // re-renders only happen on the dwell boundary.
    const update = () => setTick(tickAt(Date.now(), dwellMs));
    const timer = window.setInterval(update, 1000);
    steppers.add(update);
    return () => {
      clearInterval(timer);
      steppers.delete(update);
    };
  }, [dwellMs]);

  const count = activities.length;
  const index = count > 0 ? ((tick % count) + count) % count : 0;

  return {
    activities,
    index,
    activity: activities[index] ?? null,
    locationName: data?.location_name,
  };
}
