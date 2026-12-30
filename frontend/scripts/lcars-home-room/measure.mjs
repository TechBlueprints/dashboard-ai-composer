// The room the dashboard's own LCARS widgets need (src/lcars/home/room.json), by drawing each alone
// at many sizes with made-up data until something is wrong with it. The kit has the same for its own
// widgets (its room:sweep and room:verify).
//
//   node scripts/lcars-home-room/measure.mjs            the least width at each number of rows
//   node scripts/lcars-home-room/measure.mjs --verify   holds room.json to the drawing, in every theme
//     --widgets=a,b    only these       --shots=dir   a picture of each case that is wrong
//
// Run it in frontend/. It builds the bench beside it, serves it on this machine and starts the
// Chrome the machine has (CHROME names another). The map has no tiles here: nothing leaves the
// machine. The camera wall has drawn pictures (public/go2rtc/) and asks no camera. A deployment's own
// widgets are listed in a *.widgets.json beside this file: run it in the staged folder for them
// (src/deployment/README.md). It exits 1 where --verify finds a size that does not hold.
import { spawn } from "node:child_process";
import { mkdirSync, mkdtempSync, readFileSync, readdirSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { build, preview } from "vite";

const opt = (name) => process.argv.find((a) => a.startsWith(`--${name}=`))?.split("=").slice(1).join("=");
const HERE = fileURLToPath(new URL(".", import.meta.url));
const ROOM = JSON.parse(readFileSync(join(HERE, "../../src/lcars/home/room.json"), "utf8")).widgets;
const DATA = {
  "place-photo": { reads: "activities", tv: true },
  "photo-board": { photos: "area-photos", places: "activities" },
  "board-map": { cards: "board", home: "gps" },
  "weather-days": { reads: "weather" },
  "day-plan": { reads: "itinerary" },
  "weather-now": { reads: "weather" },
  "motion-speed": { position: "gps", motion: "motion", stop: "nearby-place" },
  "here-map": { position: "gps", places: "activities" },
  "network-links": { reads: "peplink", model: "llm-status" },
  "power-stores": { reads: "victron", upright: true },
  "power-distribution": { reads: "victron" },
  "power-pair-stores": { reads: "victron" },
  "power-pair-readings": { reads: "victron" },
  "camera-wall": {},
};
/** Rows each is drawn at, and how high one is there. */
const ROWS = { "place-photo": [4, 5, 6, 8, 15], "photo-board": [1], "board-map": [1], "weather-days": [3, 4, 5, 7, 9], "day-plan": [3, 4, 6, 8, 12, 16], "motion-speed": [3, 4, 5, 6, 9], "network-links": [3, 5, 6, 7, 9], "power-stores": [4, 5, 6, 7, 8, 12], "power-distribution": [16], "camera-wall": [24] };
/** A whole frame of one row is as high as that row: these heights for it. */
const HIGH = { "photo-board": [30, 45, 60, 90, 180], "board-map": [8, 12, 20, 40, 60], "here-map": [8, 12, 20, 40], "weather-now": [50, 60, 70, 80], "power-pair-stores": [50, 60, 70, 80], "power-pair-readings": [50, 60, 70, 80] };
// A deployment's: { "room": its room.json from here, "widgets": { <name>: { "data": …, "rows": [those it is drawn at] } } }
for (const file of readdirSync(HERE).filter((f) => f.endsWith(".widgets.json"))) {
  const brought = JSON.parse(readFileSync(join(HERE, file), "utf8"));
  Object.assign(ROOM, JSON.parse(readFileSync(join(HERE, brought.room), "utf8")).widgets);
  for (const [name, { data, rows }] of Object.entries(brought.widgets)) [DATA[name], ROWS[name]] = [data, rows];
}
const WIDTHS = [24, 28, 32, 36, 40, 44, 48, 54, 60, 68, 76, 86, 100, 120, 135, 150, 170, 200, 240];
const THEMES = ["ziggy", "picard", "amber", "ice", "violet"];
const widgets = opt("widgets")?.split(",") ?? Object.keys(DATA);

const out = mkdtempSync(join(tmpdir(), "home-room-"));
const config = { configFile: join(HERE, "vite.config.ts"), logLevel: "error", build: { outDir: join(out, "page") } };
await build(config);
const server = await preview({ ...config, preview: { port: 0, host: "127.0.0.1" } });
const url = server.resolvedUrls.local[0];

const chrome = spawn(process.env.CHROME ?? "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", ["--headless=new", "--remote-debugging-pipe", `--user-data-dir=${join(out, "profile")}`, "--no-first-run", "--hide-scrollbars", "--mute-audio", "--disable-renderer-backgrounding", "--disable-backgrounding-occluded-windows", "about:blank"], { stdio: ["ignore", "ignore", "ignore", "pipe", "pipe"] });
let id = 0;
let rest = "";
const waiting = new Map();
chrome.stdio[4].setEncoding("utf8").on("data", (d) => {
  const parts = (rest + d).split("\0");
  rest = parts.pop();
  for (const m of parts.map((p) => JSON.parse(p))) if (m.id) waiting.get(m.id)?.(m);
});
const send = (method, params = {}, sessionId) => new Promise((done) => {
  waiting.set(++id, done);
  chrome.stdio[3].write(`${JSON.stringify({ id, method, params, ...(sessionId ? { sessionId } : {}) })}\0`);
});
/** Every page has the day whose date is widest in the clock's block, MON MAR 22: a bar may have
 *  room for one day's date and none for the next one's. */
const DAY = `{ const Real = Date, by = new Real(2027, 2, 22, 10).getTime() - Real.now(); window.Date = class extends Real {
  constructor(...a) { if (a.length) super(...a); else super(Real.now() + by); }
  static now() { return Real.now() + by; }
}; }`;
async function openPage() {
  const { result: { targetId } } = await send("Target.createTarget", { url: "about:blank", newWindow: true });
  const { result: { sessionId } } = await send("Target.attachToTarget", { targetId, flatten: true });
  const run = async (js) => {
    const { result } = await send("Runtime.evaluate", { expression: js, awaitPromise: true, returnByValue: true }, sessionId);
    if (result.exceptionDetails) throw new Error(result.exceptionDetails.exception?.description ?? "the page failed");
    return result.result.value;
  };
  // The board has the thirteen places of a large display (&scale=).
  // The map's tiles are asked for from other hosts: not from here
  await send("Network.enable", {}, sessionId);
  await send("Network.setBlockedURLs", { urls: ["https://*"] }, sessionId);
  await send("Page.enable", {}, sessionId);
  await send("Page.addScriptToEvaluateOnNewDocument", { source: DAY }, sessionId);
  await send("Page.navigate", { url: `${url}?at=10:10&pos=0&scale=0.5&reveal=100` }, sessionId);
  while (!(await run("typeof window.bench === 'function'"))) await new Promise((r) => setTimeout(r, 50));
  return async (c) => {
    const [width, height] = await run(`windowFor(${JSON.stringify(c)})`);
    await send("Emulation.setDeviceMetricsOverride", { width, height, deviceScaleFactor: 1, mobile: false }, sessionId);
    const found = await run(`bench(${JSON.stringify(c)})`);
    if (found.length && opt("shots")) {
      mkdirSync(opt("shots"), { recursive: true });
      const { result } = await send("Page.captureScreenshot", { format: "png" }, sessionId);
      writeFileSync(join(opt("shots"), `${c.widget}-${c.long ? "long" : "usual"}-${c.rows}r-${Math.round(c.m)}m-${Math.round(c.w)}w-${c.theme}.png`), Buffer.from(result.data, "base64"));
    }
    return found;
  };
}
const pages = await Promise.all(Array.from({ length: 6 }, openPage));
/** Every job done, six at a time, the answers in order. */
async function each(jobs, work) {
  const answers = [];
  let next = 0;
  await Promise.all(pages.map(async (draw) => { while (next < jobs.length) { const i = next++; answers[i] = await work(draw, jobs[i]); } }));
  return answers;
}
const base = (widget, long) => ({ widget, long, data: DATA[widget], theme: "ziggy" });
let wrong = 0;

if (!process.argv.includes("--verify")) {
  const jobs = widgets.flatMap((widget) => [false, true].flatMap((long) => (HIGH[widget] ? HIGH[widget].map((m) => ({ ...base(widget, long), rows: 1, m })) : ROWS[widget].map((rows) => ({ ...base(widget, long), rows, m: 3.8 })))));
  const least = await each(jobs, async (draw, job) => {
    let [lo, hi, why] = [0, WIDTHS.length, []];
    while (lo < hi) {
      const mid = (lo + hi) >> 1;
      const found = await draw({ ...job, w: WIDTHS[mid] });
      if (found.length) [lo, why] = [mid + 1, found];
      else hi = mid;
    }
    return `${lo === WIDTHS.length ? "never" : WIDTHS[lo]}${why.length ? `  (under it: ${why[0].slice(0, 90)})` : ""}`;
  });
  jobs.forEach((j, i) => console.log(`${j.widget.padEnd(13)} ${j.long ? "long " : "usual"} ${String(j.rows).padStart(2)} rows of ${j.m}: ${least[i]}`));
} else {
  // Its least width at its least rows, and what it wants at what it wants, usual and long, in every theme
  const jobs = widgets.flatMap((widget) => {
    const r = ROOM[widget];
    return ["least", "want"].flatMap((kind) => [false, true].flatMap((long) => THEMES.map((theme) => ({ ...base(widget, long), theme, kind, rows: r.rows[kind], m: HIGH[widget] ? r.high[kind] : kind === "least" ? 3.6 : 4.6, w: r.width[kind] }))));
  });
  const found = await each(jobs, (draw, job) => draw(job));
  for (const widget of widgets) {
    const mine = jobs.map((j, i) => ({ ...j, found: found[i] })).filter((j) => j.widget === widget);
    const bad = mine.filter((j) => j.found.length);
    wrong += bad.length;
    console.log(`${widget.padEnd(13)} ${mine.length - bad.length} of ${mine.length} hold`);
    for (const b of bad.slice(0, 6)) console.log(`   ${b.kind} ${b.long ? "long" : "usual"} ${b.theme}: ${b.found.slice(0, 2).join(" | ").slice(0, 200)}`);
  }
}
chrome.kill();
await new Promise((r) => { chrome.on("exit", r); setTimeout(r, 2000); });
rmSync(out, { recursive: true, force: true, maxRetries: 5 });
process.exit(wrong ? 1 : 0);
