/**
 * What a display has of a screen that was asked for, and a crisis on it.
 *
 *     node --test "frontend/tests/*.test.ts"     (Node 22.18 or later)
 */

import assert from "node:assert/strict";
import { test } from "node:test";
import { crisesIn, withCrises } from "../src/lcars/asked/crisis.ts";
import { makesIt, placeOf, type AskedScreen } from "../src/lib/askedScreen.ts";

const asked = (more: Partial<AskedScreen>): AskedScreen => ({ id: "1-1", state: "working", step: "compose", sentence: "How is the pool?", until: 1000, displays: { all: { kind: "working" } }, ...more });

test("every display has a new screen, a saved one only its own", () => {
  assert.deepEqual([1, 2].map((d) => placeOf(asked({}), d, 0)?.kind), ["working", "working"]);
  const saved = asked({ state: "standing", step: "done", displays: { "2": { kind: "saved", screen: "garden" } } });
  assert.deepEqual([1, 2].map((d) => placeOf(saved, d, 0)?.screen), [undefined, "garden"]);
  assert.equal(placeOf(null, 1, 0), null);
});

test("nothing is drawn of it after its time, whatever the server says", () => {
  assert.equal(placeOf(asked({}), 1, 999)?.kind, "working");
  assert.equal(placeOf(asked({}), 1, 1000), null);
  assert.equal(makesIt(asked({}), 1, 1000), false);
});

test("one display's page makes it: the first, or the only one it is for", () => {
  assert.deepEqual([1, 2].map((d) => makesIt(asked({}), d, 0)), [true, false]);
  assert.deepEqual([1, 2].map((d) => makesIt(asked({ displays: { "2": { kind: "working" } } }), d, 0)), [false, true]);
  assert.deepEqual((["route", "compose", "look", "done"] as const).map((step) => makesIt(asked({ step }), 1, 0)), [false, true, true, false]);
});

test("a crisis by the rules is put before all else, once, and nothing less is", () => {
  const alerts = { panes: { pool: [{ message: "Pump off", severity: "critical" }, { message: "Leaves", severity: "warning" }], garden: [{ message: "Pump off", severity: "critical" }] } };
  assert.deepEqual(crisesIn(alerts), ["Pump off"]);
  assert.deepEqual([crisesIn(null), crisesIn({}), crisesIn({ panes: {} })], [[], [], []]);
  const brief = { title: "Pool", frames: [{ id: "a", title: "Water", about: "load" as const, widgets: [] }] };
  assert.equal(withCrises(brief, []), brief);
  assert.deepEqual(withCrises(brief, ["Pump off", "Gate open"]).frames.map((f) => f.title), ["Alerts", "Water"]);
});
