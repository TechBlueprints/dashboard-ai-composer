/**
 * Whether a feed's data is too old to be shown as what is so now. A pane asks
 * with useOldData (useFeed.ts).
 *
 * A source that stops answering leaves its last good data on the screen (the
 * server keeps it, and so does the page when the server is gone). These say
 * when that data is from, for a pane to say so beside it (over a plain pane
 * its host says it: panes/OldReadings.tsx).
 *
 * The time is `source.read` where the feed has it (what the readings are from:
 * a router or a position last read earlier, a power system that has been off),
 * else `updated` (when they were fetched). A feed marked `source.stand_in` is a
 * fixed copy from the server's configuration and never counts as now.
 *
 * How old is too old is the server's to say, on the feed's card (feedCard.ts).
 */

import { agesOf } from "./feedCard.ts";
import type { FeedEnvelope } from "./feedStore";

export interface OldData {
  /** When the data is from. Not known for a stand-in without a date. */
  asOf: Date | null;
  /** It is a fixed copy, shown because nothing was ever read. */
  standIn: boolean;
  /** It says nothing of now: a stand-in, or older than its card allows at all (a day). A pane then
   *  draws it dark, with no warnings of its own, beside saying that it is old. */
  gone: boolean;
}

export function oldData(envelope: FeedEnvelope | null, now: Date): OldData | null {
  if (!envelope) return null;
  const { read, stand_in } = envelope.source ?? {};
  const may = agesOf(envelope.card);
  const at = new Date(typeof read === "string" ? read : envelope.updated);
  const asOf = isNaN(at.getTime()) ? null : at;
  if (stand_in) return { asOf, standIn: true, gone: true };
  const age = asOf ? (now.getTime() - asOf.getTime()) / 60_000 : 0;
  return age > may.old ? { asOf, standIn: false, gone: age > may.gone } : null;
}

/** What a pane says of old data. */
export function staleWords({ asOf }: OldData, now: Date): string {
  return asOf ? `Stale since ${asOfWords(asOf, now)}` : "Not live";
}

/** A moment, in as few words as leave no doubt which one: "10:05 AM" today,
 *  "Sat 10:05 AM" in the last days, "Feb 10" before that, and "Feb 10, 2026"
 *  once the year is another. */
export function asOfWords(at: Date, now: Date): string {
  const time = at.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
  if (at.toDateString() === now.toDateString()) return time;
  const days = (now.getTime() - at.getTime()) / 86_400_000;
  if (days < 6) return `${at.toLocaleDateString([], { weekday: "short" })} ${time}`;
  const year = at.getFullYear() === now.getFullYear() ? undefined : "numeric";
  return at.toLocaleDateString([], { month: "short", day: "numeric", year });
}
