/**
 * When data is old, and the words for when it is from.
 *
 *     node --test "frontend/tests/*.test.ts"     (Node 22.18 or later)
 */

import assert from "node:assert/strict";
import { readdirSync, readFileSync } from "node:fs";
import { test } from "node:test";
import { asOfWords, oldData, staleWords } from "../src/lib/feedAge.ts";
import { feedStore, type FeedEnvelope } from "../src/lib/feedStore.ts";

const NOW = new Date("2027-04-14T10:42:00");
const envelope = (updated: string, source: Record<string, unknown> = {}): FeedEnvelope =>
  ({ feed: "victron", version: "1", updated, source, data: {}, card: { title: "Power", old_after_minutes: 30, gone_after_minutes: 1440, fields: {}, lines: {} } });

test("data is good while its source answers, and old after its time", () => {
  assert.equal(oldData(envelope("2027-04-14T10:15:00"), NOW), null);
  assert.deepEqual(oldData(envelope("2027-04-14T10:11:00"), NOW), { asOf: new Date("2027-04-14T10:11:00"), standIn: false, gone: false });
});

test("the time the readings are from goes before the time they were fetched", () => {
  const off = envelope("2027-04-14T10:40:00", { read: "2027-04-12T18:05:00" });
  assert.deepEqual(oldData(off, NOW), { asOf: new Date("2027-04-12T18:05:00"), standIn: false, gone: true });
});

test("a stand-in never counts as now, with or without a date", () => {
  assert.equal(oldData(envelope("2027-04-14T10:41:00", { stand_in: true, read: "2027-04-14T10:41:00" }), NOW)?.standIn, true);
  assert.deepEqual(oldData(envelope("", { stand_in: true }), NOW), { asOf: null, standIn: true, gone: true });
});

test("after a day, or when nothing was ever read, data says nothing of now", () => {
  const read = (at: string, more = {}) => oldData(envelope("2027-04-14T10:40:00", { read: at, ...more }), NOW);
  assert.equal(read("2027-04-13T10:43:00")?.gone, false);
  assert.equal(read("2027-04-13T10:41:00")?.gone, true);
  assert.equal(read("2027-04-14T10:41:00", { stand_in: true })?.gone, true);
});

test("nothing is said of a feed without a limit, without data or without a time", () => {
  const old = envelope("2020-01-01T00:00:00");
  assert.equal(oldData({ ...old, card: { title: "Photos", fields: {}, lines: {} } }, NOW), null);
  assert.equal(oldData(null, NOW), null);
  assert.equal(oldData(envelope("never"), NOW), null);
});

test("a feed that came without a card, as a browser kept it from before, is good for a day", () => {
  const bare = (updated: string) => oldData({ ...envelope(updated), card: undefined }, NOW);
  assert.equal(bare("2027-04-13T10:43:00"), null);
  assert.equal(bare("2027-04-13T10:41:00")?.gone, true);
});

test("every feed on a pane has a card with a limit, or that says why it has none", () => {
  const { panes } = JSON.parse(readFileSync(new URL("../src/panes/catalog.json", import.meta.url), "utf8"));
  const shown = new Set<string>(panes.flatMap((pane: { feeds?: string[] }) => pane.feeds ?? []));
  const server = new URL("../../server/", import.meta.url);
  const cards = readdirSync(server, { recursive: true, encoding: "utf8" })
    .filter((name) => name.endsWith(".card.json"))
    .map((name) => JSON.parse(readFileSync(new URL(name, server), "utf8")));
  const limited = new Set(cards.filter((card) => card.old_after_minutes).map((card) => card.feed));
  const free = cards.filter((card) => card.never_old_because).map((card) => card.feed);
  assert.deepEqual([...shown].filter((feed) => !limited.has(feed)).sort(),
    ["activities", "airstream-photos", "config", "llm-status", "nearby-place", "photos"]);
  assert.deepEqual([...shown].filter((feed) => !limited.has(feed) && !free.includes(feed)), []);
});

test("a moment is said so that nobody takes it for another", () => {
  assert.equal(asOfWords(new Date("2027-04-14T09:05:00"), NOW), "9:05 AM");
  assert.equal(asOfWords(new Date("2027-04-13T21:30:00"), NOW), "Tue 9:30 PM");
  assert.equal(asOfWords(new Date("2027-04-07T12:00:00"), NOW), "Apr 7");
  assert.equal(asOfWords(new Date("2026-02-10T21:30:00"), NOW), "Feb 10, 2026");
});

test("a pane says since when its data is old, or that it is not live", () => {
  assert.equal(staleWords(oldData(envelope("2027-04-14T07:42:00"), NOW)!, NOW), "Stale since 7:42 AM");
  assert.equal(staleWords(oldData(envelope("2027-04-14T10:40:00", { stand_in: true, read: "2026-02-10T21:30:00" }), NOW)!, NOW), "Stale since Feb 10, 2026");
  assert.equal(staleWords(oldData(envelope("", { stand_in: true }), NOW)!, NOW), "Not live");
});

test("a feed fetched again with the same data gets the newer time, and nobody is told", () => {
  let told = 0;
  feedStore.set(envelope("2027-04-14T08:00:00", { provider: "p" }));
  feedStore.subscribe("victron", () => { told += 1; });
  feedStore.stamp("victron", { updated: "2027-04-14T10:40:00" });
  assert.equal(feedStore.get("victron")?.updated, "2027-04-14T10:40:00");
  assert.equal(feedStore.get("victron")?.source.provider, "p");
  assert.equal(told, 0);
  // Its readings are from earlier, then it answers again
  feedStore.stamp("victron", { updated: "2027-04-14T10:40:00", read: "2027-04-12T18:05:00" });
  assert.equal(oldData(feedStore.get("victron")!, NOW)?.standIn, false);
  feedStore.stamp("victron", { updated: "2027-04-14T10:41:00" });
  assert.equal(oldData(feedStore.get("victron")!, NOW), null);
  // A feed the page does not have yet is fetched, not stamped
  feedStore.stamp("unknown", { updated: "2027-04-14T10:41:00" });
  assert.equal(feedStore.get("unknown"), undefined);
});
