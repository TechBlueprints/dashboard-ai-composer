/**
 * The "message" feed over a connection the server holds open
 * (/api/message/events), so that a message an LLM is still writing grows on
 * the displays as it is written, and on all of them at once. The manifest
 * poller, which asks every few seconds, is what is left when there is no
 * such connection: an older server, or while one is opened again. The
 * browser does that itself when a connection drops, but not after an answer
 * that is an error (502 from nginx while the server restarts, 404 from an
 * older server): then the poller asks here for a new one.
 */

import { feedStore, type FeedEnvelope } from "./feedStore";

/** Between two attempts after an error, so that an older server is not asked at every look. */
const RETRY_MS = 10_000;

let source: EventSource | null = null;
let opened = 0;

/** Opens the connection, or opens it again if the browser gave it up. */
export function startMessageEvents(): void {
  if (typeof EventSource === "undefined") return;
  if (source && (source.readyState !== source.CLOSED || Date.now() - opened < RETRY_MS)) return;
  opened = Date.now();
  source = new EventSource("/api/message/events");
  source.onmessage = (event) => {
    try {
      feedStore.set(JSON.parse(event.data) as FeedEnvelope);
    } catch {
      /* not an envelope: the next one, or the poller, puts it right */
    }
  };
}

export function stopMessageEvents(): void {
  source?.close();
  source = null;
}

/** Whether a feed is being delivered here. What the poller fetches of it
 *  could then be older than what has come, and would take words back. */
export function comesByEvents(feed: string): boolean {
  return feed === "message" && source !== null && source.readyState === source.OPEN;
}
