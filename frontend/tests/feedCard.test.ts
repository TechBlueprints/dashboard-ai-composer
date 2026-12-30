/**
 * A reading's unit, line and level, as the server's card gives them.
 *
 *     node --test "frontend/tests/*.test.ts"     (Node 22.18 or later)
 */

import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { crisisRange, levelAt, levelIn, lineOf, shownAt, type FeedCard } from "../src/lib/feedCard.ts";

/** The cards the server sends with the sample feeds; a server test holds them up to date. */
const cards = JSON.parse(readFileSync(new URL("../src/lcars/sample-cards.json", import.meta.url), "utf8")) as Record<string, FeedCard>;
const { victron, weather } = cards;

test("a reading's level is its line's worst step", () => {
  const levels = [50, 49, 29, 19, 9].map((soc) => levelAt(victron, "batteries[].soc", soc));
  assert.deepEqual(levels, ["normal", "concern", "warning", "serious", "crisis"]);
  assert.equal(levelIn(victron.lines.load, 91), "crisis");
});

test("a tank's line goes by what it holds, and an unknown one is fresh water", () => {
  const at20 = (type?: string) => levelAt(victron, "tanks[].level", 20, { type });
  assert.deepEqual(["Fresh water", "LPG", "Black water (sewage)", "Oil", undefined].map(at20), ["serious", "warning", "normal", "serious", "serious"]);
  assert.deepEqual([crisisRange(lineOf(victron, "tanks[].level", { type: "Waste" })), crisisRange(lineOf(victron, "tanks[].level", { type: "LPG" }))],
    [{ from: 90, to: 100 }, { from: 0, to: 10 }]);
});

test("a reading is shown, and held to its line, in the unit people read", () => {
  assert.equal(shownAt(weather, "current_conditions.air_temperature", 0), 32);
  assert.equal(levelAt(weather, "current_conditions.air_temperature", 0), "serious");
  // 10 m/s is 22 mph
  assert.equal(shownAt(weather, "current_conditions.wind_gust", 10), 22);
  assert.equal(levelAt(weather, "current_conditions.wind_gust", 10), "concern");
});

test("a figure whose unit is not known is not shown, and has no level", () => {
  const unknown: FeedCard = { ...weather, fields: { "current_conditions.wind_gust": { shown: "mph", line: "gusts" } } };
  for (const card of [unknown, null, undefined]) {
    assert.equal(shownAt(card, "current_conditions.wind_gust", 60), null);
    assert.equal(levelAt(card, "current_conditions.wind_gust", 60), "normal");
  }
  assert.equal(shownAt(weather, "current_conditions.wind_gust", null), null);
});
