/**
 * Feed store — one client-side cache of spooled feed data.
 *
 * The ManifestPoller pushes envelopes in as their versions change; panes
 * subscribe to individual feeds via useFeed(). Only components subscribed to
 * a feed re-render when it updates — data NEVER reloads the page.
 *
 * Last-known data is mirrored to localStorage so panes render instantly on
 * boot (offline resilience, same role as the old safeFetch cache).
 */

import type { FeedCard } from "./feedCard";

export interface FeedEnvelope<T = unknown> {
  feed: string;
  version: string;
  /** When the server last fetched this data, changed or not. */
  updated: string;
  /** `read`: when the readings are from, where that is not when they were
   *  fetched; `stand_in`: they are a fixed copy and no reading (feedAge.ts). */
  source: Record<string, unknown>;
  /** How old the data may be, and the units and lines of its readings (feedCard.ts). */
  card?: FeedCard;
  data: T;
}

/** What the manifest says of a feed besides its version. */
export interface FeedTimes {
  updated: string;
  read?: string;
  stand_in?: boolean;
}

type Listener = () => void;

const CACHE_PREFIX = "feed:";

class FeedStore {
  private envelopes = new Map<string, FeedEnvelope>();
  private listeners = new Map<string, Set<Listener>>();
  private globalListeners = new Set<Listener>();

  constructor() {
    // Hydrate from localStorage for instant first paint
    try {
      for (let i = 0; i < localStorage.length; i++) {
        const key = localStorage.key(i);
        if (!key || !key.startsWith(CACHE_PREFIX)) continue;
        const raw = localStorage.getItem(key);
        if (!raw) continue;
        const envelope = JSON.parse(raw) as FeedEnvelope;
        this.envelopes.set(envelope.feed, envelope);
      }
    } catch {
      /* localStorage unavailable or corrupt — start cold */
    }
  }

  get(feed: string): FeedEnvelope | undefined {
    return this.envelopes.get(feed);
  }

  version(feed: string): string | undefined {
    return this.envelopes.get(feed)?.version;
  }

  set(envelope: FeedEnvelope): void {
    const prev = this.envelopes.get(envelope.feed);
    if (prev && prev.version === envelope.version) return; // no re-render
    this.envelopes.set(envelope.feed, envelope);
    try {
      localStorage.setItem(
        CACHE_PREFIX + envelope.feed,
        JSON.stringify(envelope),
      );
    } catch {
      /* quota/unavailable — memory copy still works */
    }
    this.emit(envelope.feed);
  }

  /**
   * The server has fetched the same data again: keep the newer times, or the
   * data would look as old as its last change. Nobody is told (a pane is drawn
   * again for new data only) and nothing is written to localStorage: a pane
   * that says how old its data is looks for itself every so often (feedAge.ts).
   */
  stamp(feed: string, { updated, read, stand_in }: FeedTimes): void {
    const kept = this.envelopes.get(feed);
    if (!kept) return;
    this.envelopes.set(feed, { ...kept, updated, source: { ...kept.source, read, stand_in } });
  }

  subscribe(feed: string, listener: Listener): () => void {
    let set = this.listeners.get(feed);
    if (!set) {
      set = new Set();
      this.listeners.set(feed, set);
    }
    set.add(listener);
    return () => set!.delete(listener);
  }

  /** Subscribe to any feed change (LayoutEngine state matching). */
  subscribeAll(listener: Listener): () => void {
    this.globalListeners.add(listener);
    return () => this.globalListeners.delete(listener);
  }

  private emit(feed: string): void {
    this.listeners.get(feed)?.forEach((l) => l());
    this.globalListeners.forEach((l) => l());
  }
}

export const feedStore = new FeedStore();
