/**
 * Manifest poller — the single change-detection loop.
 *
 * Polls /api/manifest every few seconds with If-None-Match; a 304 (the common
 * case) costs nothing. When a feed's version differs from what the store
 * holds, that feed is refetched from /api/feed/<name> and pushed into the
 * store — in place, per pane. A full page reload happens ONLY when
 * deploy_version changes (an actual deployment).
 */

import { feedStore, type FeedEnvelope, type FeedTimes } from "./feedStore";
import { comesByEvents, startMessageEvents, stopMessageEvents } from "./messageEvents";

export interface Manifest {
  deploy_version: string;
  server_start: string;
  feeds: Record<string, FeedTimes & { version: string }>;
}

const POLL_INTERVAL_MS = 3000;
/** The ETag covers versions only, so a 304 also hides that a feed was fetched
 *  again with the same data. This often the manifest is asked for whole, for
 *  those times (feedStore.stamp). */
const WHOLE_EVERY_MS = 60_000;
const FETCH_TIMEOUT_MS = 10000;

/** Past the browser's own cache, which would answer with the old times: it
 *  asks with the same ETag, and hands the page its copy on a 304. */
async function fetchWithTimeout(url: string, init?: RequestInit) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), FETCH_TIMEOUT_MS);
  try {
    return await fetch(url, { cache: "no-store", ...init, signal: controller.signal });
  } finally {
    clearTimeout(timer);
  }
}

export class ManifestPoller {
  private etag: string | null = null;
  private wholeAt = 0;
  private deployVersion: string | null = null;
  private timer: number | null = null;
  private inflight = new Set<string>();
  private offlineListeners = new Set<(offline: boolean) => void>();
  private consecutiveFailures = 0;

  start(): void {
    if (this.timer !== null) return;
    startMessageEvents();
    void this.tick();
    this.timer = window.setInterval(() => void this.tick(), POLL_INTERVAL_MS);
  }

  stop(): void {
    stopMessageEvents();
    if (this.timer !== null) {
      clearInterval(this.timer);
      this.timer = null;
    }
  }

  onOfflineChange(listener: (offline: boolean) => void): () => void {
    this.offlineListeners.add(listener);
    return () => this.offlineListeners.delete(listener);
  }

  private setOffline(offline: boolean): void {
    this.offlineListeners.forEach((l) => l(offline));
  }

  private async tick(): Promise<void> {
    let response: Response;
    try {
      const headers: HeadersInit = {};
      if (this.etag && Date.now() - this.wholeAt < WHOLE_EVERY_MS) headers["If-None-Match"] = this.etag;
      response = await fetchWithTimeout("/api/manifest", { headers });
    } catch {
      if (++this.consecutiveFailures >= 3) this.setOffline(true);
      return;
    }

    this.consecutiveFailures = 0;
    this.setOffline(false);
    if (response.ok || response.status === 304) startMessageEvents(); // if it was given up

    if (response.status === 304) return; // nothing changed

    if (!response.ok) return;
    this.etag = response.headers.get("ETag");

    let manifest: Manifest;
    try {
      manifest = (await response.json()) as Manifest;
    } catch {
      return;
    }
    this.wholeAt = Date.now();

    // Hard reload ONLY on deployment. First manifest just records it.
    if (this.deployVersion === null) {
      this.deployVersion = manifest.deploy_version;
    } else if (manifest.deploy_version !== this.deployVersion) {
      window.location.reload();
      return;
    }

    for (const [feed, info] of Object.entries(manifest.feeds)) {
      if (feedStore.version(feed) !== info.version) {
        void this.refetch(feed);
      } else {
        feedStore.stamp(feed, info);
      }
    }
  }

  private async refetch(feed: string): Promise<void> {
    if (this.inflight.has(feed) || comesByEvents(feed)) return;
    this.inflight.add(feed);
    try {
      const response = await fetchWithTimeout(
        `/api/feed/${encodeURIComponent(feed)}`,
      );
      if (!response.ok) return;
      const envelope = (await response.json()) as FeedEnvelope;
      if (!comesByEvents(feed)) feedStore.set(envelope);
    } catch {
      /* transient — next manifest diff retries */
    } finally {
      this.inflight.delete(feed);
    }
  }
}

export const manifestPoller = new ManifestPoller();
