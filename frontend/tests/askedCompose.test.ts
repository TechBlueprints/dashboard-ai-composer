/**
 * The making of a screen that was asked for, with a pretend server and model.
 * With the kit's own steps where the kit is installed.
 */

import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { makeScreen, type Making } from "../src/lcars/asked/compose.ts";
import { Refused } from "../src/lib/askedScreen.ts";

const job = { id: "1-1", sentence: "How warm is the pool?", feeds: { pool: { temp: 71 }, feed_health: { pool: "read 2 minutes ago" } }, notes: "pool: a pool\n- temp: how warm the water is (°F)" };
const brief = (title: string) => ({ title, frames: [{ id: "a", title, about: "load", widgets: [{ widget: "big-figure", data: { label: "Water", value: "{pool.temp}", unit: "F" } }] }] });
type Sent = Record<string, any>;

/** A server that says yes, and answers each question with the next of `answers`. */
function server(answers: (string | null)[], more: { yours?: boolean; stumbles?: number; goneAt?: string } = {}) {
  const sent: Sent[] = [];
  let [n, stumbles] = [0, more.stumbles ?? 0];
  const post = async (path: string, body: Sent) => {
    sent.push({ path, ...body });
    if (more.goneAt && more.goneAt in body) throw new Refused("no longer", true);
    if (path === "/job") return "claim" in body ? { yours: more.yours ?? true } : {};
    if ("kind" in body) return { number: n++ };
    if (stumbles-- > 0) throw new TypeError("no connection");
    return { done: true, text: answers[body.number as number] };
  };
  return { sent, post, told: (what: string) => sent.find((body) => what in body)?.[what], asked: () => sent.filter((body) => "kind" in body) };
}
const drawn = (faults: string[] = []) => ({ screen: { title: "Pool", columns: [{ width: 1, frames: [{ title: "Water" }] }] }, words: [], faults });

const steps = {
  firstAnswer: async ({ ask, request }: any) => {
    const text = await ask({ kind: "screen", system: "s", user: `Asked: ${request.ask}`, turns: [], schema: {} });
    return { brief: JSON.parse(text), wrong: text.includes("Wrong") ? ["no such widget"] : [], text, calls: 1, sentBack: [] };
  },
  secondLook: async ({ first, ask, draw }: any) => {
    await draw(first.brief);
    const second = JSON.parse(await ask({ kind: "look", system: "s", user: "u", turns: [], schema: {} }));
    if (second) await draw(second);
    return { brief: second ?? first.brief, took: second ? "second" : "first", why: "", missing: [], unmarked: [], extra: [], calls: 1 };
  },
};
const make = (it: ReturnType<typeof server>, more: Partial<Making> = {}) =>
  makeScreen({ job, page: "p", kit: steps, guide: async () => ({}), draw: async () => drawn(), post: it.post, signal: new AbortController().signal, pause: 1, ...more } as unknown as Making);

test("the first screen is told as soon as it is drawn, then what the look at it brought", async () => {
  const it = server([JSON.stringify(brief("Pool")), JSON.stringify(brief("Pool again"))]);
  let draws = 0;
  assert.equal(await make(it, { draw: async () => (draws++, drawn()) as never }), true);
  assert.deepEqual([it.told("first").brief.title, it.told("first").report.frames, it.told("look").brief.title], ["Pool", ["Water"], "Pool again"]);
  assert.equal(draws, 2); // the first is not drawn again to be looked at
});

test("where the first stays, no other brief is sent", async () => {
  const it = server([JSON.stringify(brief("Pool")), "null"]);
  await make(it);
  assert.equal(it.told("look").brief, null);
  assert.equal(it.told("look").report.took, "first");
});

test("the model is told what each field is, before the kit's words", async () => {
  const it = server([JSON.stringify(brief("Pool")), "null"]);
  await make(it);
  const { user } = it.asked()[0];
  assert.ok(user.indexOf("how warm the water is") > 0 && user.indexOf("how warm the water is") < user.indexOf("Asked: How warm"));
});

test("another page has it: this one asks nothing", async () => {
  const it = server([], { yours: false });
  assert.equal(await make(it), false);
  assert.equal(it.sent.length, 1);
});

test("an answer that cannot be used, or none, is told as a failure", async () => {
  for (const [answer, why] of [[JSON.stringify(brief("Wrong")), /no such widget/], [null, /no answer/]] as const) {
    const it = server([answer]);
    await make(it);
    assert.match(it.told("failed"), why);
    assert.equal(it.told("first"), undefined);
  }
});

test("one that somebody ended is let go without a word", async () => {
  const it = server([JSON.stringify(brief("Pool"))], { goneAt: "first" });
  assert.equal(await make(it), true);
  assert.equal(it.told("failed"), undefined);
});

test("a lost connection does not lose the answer", async () => {
  const it = server([JSON.stringify(brief("Pool")), "null"], { stumbles: 2 });
  await make(it);
  assert.equal(it.told("first").brief.title, "Pool");
  assert.equal(it.asked().length, 2);
});

const KIT = new URL("../node_modules/lcars-ai-composer/", import.meta.url);
const kit = await import(new URL("dist/index.js", KIT).href).catch(() => null);
const placed = async (made: never) => ({ ...drawn(), screen: kit.arrange(kit.follow(made, job.feeds), kit.sizeOf(1920, 1080)).screen });
test("with the kit's own steps a fault goes back, and the mended screen is told", { skip: !kit }, async () => {
  const guide = async () => JSON.parse(readFileSync(new URL("guide/composer/guide.json", KIT), "utf8"));
  const wrong = brief("Pool");
  wrong.frames[0].widgets[0].widget = "pool-widget";
  const it = server([JSON.stringify({ widgets: ["big-figure"] }), JSON.stringify(wrong), JSON.stringify(brief("Pool")), JSON.stringify({ missing: [], unmarked: [], extra: [], screen: null })]);
  await make(it, { kit, guide, draw: placed as never });
  assert.equal(it.told("failed"), undefined);
  assert.deepEqual(it.asked().map((body) => body.kind), ["pick", "screen", "screen", "look"]);
  assert.equal(it.told("first").brief.frames[0].widgets[0].widget, "big-figure");
  assert.equal(it.told("first").report.sent_back.length > 0, true);
});

test("a model that never mends is asked for the screen three times", { skip: !kit }, async () => {
  const guide = async () => JSON.parse(readFileSync(new URL("guide/composer/guide.json", KIT), "utf8"));
  const wrong = JSON.stringify({ ...brief("Pool"), frames: [{ id: "a", title: "Pool", about: "load", widgets: [{ widget: "pool-widget", data: {} }] }] });
  const it = server([JSON.stringify({ widgets: ["big-figure"] }), wrong, wrong, wrong, wrong]);
  await make(it, { kit, guide, draw: placed as never });
  assert.equal(it.asked().filter((body) => body.kind === "screen").length, 3);
  assert.match(it.told("failed"), /cannot use/);
});
