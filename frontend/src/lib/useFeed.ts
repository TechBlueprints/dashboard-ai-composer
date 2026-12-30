/**
 * useFeed — subscribe a component to one spooled feed.
 *
 *   const weather = useFeed<WeatherData>("weather");
 *
 * Returns the feed's data payload (or null before first data). The component
 * re-renders only when this feed's version changes.
 */

import { useCallback, useEffect, useState, useSyncExternalStore } from "react";
import type { FeedCard } from "./feedCard";
import { oldData, type OldData } from "./feedAge";
import { feedStore, type FeedEnvelope } from "./feedStore";

export function useFeedEnvelope<T = unknown>(
  feed: string,
): FeedEnvelope<T> | null {
  const subscribe = useCallback(
    (listener: () => void) => feedStore.subscribe(feed, listener),
    [feed],
  );
  const getSnapshot = useCallback(
    () => (feedStore.get(feed) as FeedEnvelope<T> | undefined) ?? null,
    [feed],
  );
  return useSyncExternalStore(subscribe, getSnapshot);
}

export function useFeed<T = unknown>(feed: string): T | null {
  const envelope = useFeedEnvelope<T>(feed);
  return envelope ? envelope.data : null;
}

/** What the server says of a feed's readings: their units and lines (feedCard.ts). */
export function useFeedCard(feed: string): FeedCard | null {
  return useFeedEnvelope(feed)?.card ?? null;
}

/** How often a pane that says how old its data is looks at the clock. */
const LOOK_EVERY_MS = 20_000;

/** When a feed's data is from, if that is too long ago to be shown as now;
 *  null while it is good, and while there is none (feedAge.ts). */
export function useOldData(feed: string): OldData | null {
  const envelope = useFeedEnvelope(feed);
  const [, look] = useState(0);
  useEffect(() => {
    const timer = window.setInterval(() => look((n) => n + 1), LOOK_EVERY_MS);
    return () => window.clearInterval(timer);
  }, []);
  return oldData(envelope, new Date());
}
