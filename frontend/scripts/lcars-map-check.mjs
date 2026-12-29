// Checks the LCARS screens' live map (src/lcars/LiveMap.tsx) in headless Chrome: whose map is
// drawn by which setting, and what becomes of the screen when OpenFreeMap's cannot be had.
//
//   node frontend/scripts/lcars-map-check.mjs [base] [--only=words] [--shots=dir]
//
//   base            a server of the app, default http://localhost:5173 (the dev server), or a
//                   built one: npx vite preview
//   --only=words    only the cases whose name has these words
//   --shots=dir     save a picture of each case at its end (keep it out of the repo)
//
// The page is a travel dashboard's second display on made-up places, by the app's own path. All it
// asks of the map services goes through this script, which asks them for a thing once, remembers
// it for the run, and can refuse it or leave it unanswered. So a service is cut off here, in the
// browser, and is not troubled. The half hour's rest after a failure is four seconds in the page.
// It exits 1 if anything is wrong.
import { spawn } from "node:child_process";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const args = process.argv.slice(2);
const opt = (name) => args.find((a) => a.startsWith(`--${name}=`))?.split("=").slice(1).join("=");
const base = args.find((a) => !a.startsWith("--")) ?? "http://localhost:5173";
const shots = opt("shots");
const chrome = process.env.CHROME ?? "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const OPEN = "tiles.openfreemap.org";
const ESRI = "server.arcgisonline.com";

// ---- what the page is given in place of its server ----
const places = (lat, lon) => ({
  activities: Array.from({ length: 12 }, (_, i) => ({ name: `Place ${i + 1}`, lat: lat + 0.05 * Math.sin(i), lon: lon + 0.08 * Math.cos(i * 1.7), drive: 5 + i, photo_url: `/none/${i}.jpg`, source: "osm" })),
});
const given = (setting) => `(() => {
  const at = { lat: 37.8, lon: -122.35 };
  const places = ${places};
  let version = Date.now();
  const layout = { schema: "layout/v2", dashboard: "travel", formFactor: "landscape", theme: ${JSON.stringify({ nightMode: "off", ...setting })},
    states: { overview: { screen: "lcars", dwellSeconds: 60, slots: [{ pane: "welcome" }] }, explore: { display: 2, screen: "lcars", dwellSeconds: 60, slots: [{ pane: "welcome" }] } } };
  const feeds = {
    "layout.landscape": () => layout,
    config: () => ({ dashboard: "travel", location_name: "Test" }),
    gps: () => ({ latitude: at.lat, longitude: at.lon }),
    activities: () => places(at.lat, at.lon),
  };
  const real = window.fetch;
  const say = (body) => Promise.resolve(new Response(JSON.stringify(body), { headers: { "Content-Type": "application/json" } }));
  window.fetch = (url, init) => {
    const path = String(url?.url ?? url);
    if (path.startsWith("/api/manifest")) return say({ deploy_version: "1", server_start: "1", feeds: Object.fromEntries(Object.keys(feeds).map((f) => [f, { version: f + version, updated: "" }])) });
    const feed = decodeURIComponent(path.match(/^\\/api\\/feed\\/(.+)$/)?.[1] ?? "");
    if (feeds[feed]) return say({ feed, version: feed + version, updated: "", data: feeds[feed](), source: { provider: "check" } });
    if (path.startsWith("/api/")) return Promise.resolve(new Response("", { status: 404 }));
    return real(url, init);
  };
  /** The family is somewhere else, and so are the places. */
  window.move = (lat, lon) => { Object.assign(at, { lat, lon }); version++; };
  const later = window.setTimeout;
  window.setTimeout = (f, ms, ...more) => later(f, ms === 1800000 ? 4000 : ms, ...more);
})();`;

// ---- the browser ----
const profile = mkdtempSync(join(tmpdir(), "lcars-map-"));
const browser = spawn(chrome, ["--headless=new", "--remote-debugging-port=0", `--user-data-dir=${profile}`, "--no-first-run", "--hide-scrollbars", "--disable-backgrounding-occluded-windows", "--disable-renderer-backgrounding", "about:blank"], { stdio: "ignore" });
const cut = setTimeout(() => { console.log("cut off after ten minutes"); browser.kill("SIGKILL"); process.exit(1); }, 600_000);
const portFile = join(profile, "DevToolsActivePort");
while (!existsSync(portFile)) await sleep(100);
await sleep(300);
const [port, path] = readFileSync(portFile, "utf8").split("\n");
const ws = new WebSocket(`ws://127.0.0.1:${port}${path}`);
await new Promise((r) => (ws.onopen = r));
let id = 0;
const waiting = new Map();
const sessions = new Map();
const send = (method, params = {}, sessionId) => new Promise((r) => { waiting.set(++id, r); ws.send(JSON.stringify({ id, method, params, sessionId })); });
ws.onmessage = ({ data }) => {
  const m = JSON.parse(data);
  if (m.id) { waiting.get(m.id)?.(m.result ?? { error: m.error }); waiting.delete(m.id); } else sessions.get(m.sessionId)?.(m);
};

const known = new Map();
/** The services' own answer, asked for once a run. */
const answer = (url) => {
  if (!known.has(url)) known.set(url, fetch(url).then(async (r) => ({ responseCode: r.status, type: r.headers.get("content-type") ?? "", body: Buffer.from(await r.arrayBuffer()).toString("base64") })));
  return known.get(url);
};

async function visit({ address = "", setting = {}, before = "", rules = {} }) {
  const { browserContextId } = await send("Target.createBrowserContext");
  const { targetId } = await send("Target.createTarget", { url: "about:blank", browserContextId, newWindow: true, width: 1920, height: 1080 });
  const { sessionId } = await send("Target.attachToTarget", { targetId, flatten: true });
  const asked = { [OPEN]: 0, [ESRI]: 0, library: 0 };
  const errors = [];
  const rule = { [OPEN]: "yes", [ESRI]: "yes", library: "yes", worker: "yes", ...rules };
  const hear = (from) => async ({ method, params }) => {
    if (method === "Target.attachedToTarget") {
      const s = params.sessionId;
      sessions.set(s, hear(s));
      await send("Fetch.enable", { patterns: [{ urlPattern: "*" }] }, s);
      await send("Runtime.runIfWaitingForDebugger", {}, s);
    } else if (method === "Fetch.requestPaused") {
      const { requestId, request } = params;
      const host = new URL(request.url).host;
      const kind = host === OPEN || host === ESRI ? host : /maplibre-gl-worker/.test(request.url) ? "worker" : /openMap/.test(request.url) ? "library" : null;
      if (kind in asked) asked[kind]++;
      const may = kind ? rule[kind] : "yes";
      if (may === "silence") return;
      if (may === "no") return void send("Fetch.failRequest", { requestId, errorReason: "ConnectionRefused" }, from);
      if (kind !== host) return void send("Fetch.continueRequest", { requestId }, from);
      if (may !== "yes") return void send("Fetch.fulfillRequest", { requestId, ...may, responseHeaders: [{ name: "Access-Control-Allow-Origin", value: "*" }] }, from);
      const { type, body, responseCode } = await answer(request.url);
      send("Fetch.fulfillRequest", { requestId, responseCode, body, responseHeaders: [{ name: "Content-Type", value: type }, { name: "Access-Control-Allow-Origin", value: "*" }] }, from);
    } else if (method === "Runtime.exceptionThrown") errors.push(params.exceptionDetails.exception?.description ?? params.exceptionDetails.text);
    else if (method === "Runtime.consoleAPICalled" && params.type === "warning") warnings.push(params.args.map((a) => a.value ?? a.description).join(" "));
  };
  const warnings = [];
  sessions.set(sessionId, hear(sessionId));
  const page = (method, params) => send(method, params, sessionId);
  await page("Runtime.enable");
  await page("Page.enable");
  await page("Emulation.setDeviceMetricsOverride", { width: 1920, height: 1080, deviceScaleFactor: 1, mobile: false });
  await page("Fetch.enable", { patterns: [{ urlPattern: "*" }] });
  await page("Target.setAutoAttach", { autoAttach: true, waitForDebuggerOnStart: true, flatten: true });
  await page("Page.addScriptToEvaluateOnNewDocument", { source: given(setting) + before });
  await page("Page.navigate", { url: `${base}/?display=2&pos=0${address}` });
  const ask = async (expression) => { const r = await page("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true }); return r.exceptionDetails ? `threw: ${r.exceptionDetails.exception?.description}` : r.result?.value; };
  /** What is on the screen: the credit, each map there and how much of it, the marks, and the screen itself. */
  const look = () => ask(`(() => {
    const canvas = document.querySelector(".lc-map .maplibregl-canvas");
    const tiles = [...document.querySelectorAll(".lc-map .leaflet-tile")];
    return {
      credit: document.querySelector(".lc-map .map-credit")?.textContent ?? "",
      open: !!canvas,
      tiles: tiles.filter((t) => t.classList.contains("leaflet-tile-loaded") && t.width > 0).length,
      marks: document.querySelectorAll(".lc-map .lw-pin").length,
      screen: !!document.querySelector(".lcars-screen .lc-map") && !/Dashboard error/.test(document.body.textContent),
    };
  })()`);
  const until = async (test, seconds, what) => {
    const start = Date.now();
    let now;
    do {
      now = await look();
      if (now && test(now)) return { ...now, after: (Date.now() - start) / 1000 };
      await sleep(150);
    } while (Date.now() - start < seconds * 1000);
    throw new Error(`${what}: not in ${seconds} s; ${JSON.stringify(now)}`);
  };
  return {
    asked, errors, warnings, rule, ask, look, until,
    shot: async (name) => { if (shots) { mkdirSync(shots, { recursive: true }); writeFileSync(join(shots, `${name.replace(/\W+/g, "-")}.png`), Buffer.from((await page("Page.captureScreenshot", { format: "png" })).data, "base64")); } },
    close: () => send("Target.disposeBrowserContext", { browserContextId }),
  };
}

// (Esri's may lie over the other, while that is tried again)
const isEsri = (n) => n.screen && n.tiles > 0 && n.credit.startsWith("Powered by Esri");
const isOpen = (n) => n.screen && n.open && n.tiles === 0 && n.credit.startsWith("OpenFreeMap");
/** Everything it asked OpenFreeMap for has come, and it has asked for nothing more. */
async function settled(v) {
  await v.until((n) => isOpen(n) && v.asked[OPEN] > 1, 15, "OpenFreeMap's map");
  for (let was = -1; was !== v.asked[OPEN]; ) { was = v.asked[OPEN]; await sleep(1500); }
}
const must = (yes, what) => { if (!yes) throw new Error(what); };
const open = { address: "&map=openfreemap" };
const lose = `document.querySelector(".lc-map .maplibregl-canvas").getContext("webgl2").getExtension("WEBGL_lose_context")`;

const cases = {
  "nothing set: Esri": [{}, async (v) => {
    await v.until(isEsri, 15, "Esri's map");
    must(v.asked[OPEN] === 0 && v.asked.library === 0, "OpenFreeMap or its library was asked for");
  }],
  "the layout asks for OpenFreeMap": [{ setting: { lcarsMap: "openfreemap" } }, async (v) => {
    await settled(v);
    must(v.asked[ESRI] === 0, "Esri was asked too");
  }],
  "the address wins, back to Esri": [{ setting: { lcarsMap: "openfreemap" }, address: "&map=esri" }, async (v) => {
    await v.until(isEsri, 15, "Esri's map");
    must(v.asked[OPEN] === 0 && v.asked.library === 0, "OpenFreeMap or its library was asked for");
  }],
  "no WebGL 2": [{ ...open, before: `const real = HTMLCanvasElement.prototype.getContext; HTMLCanvasElement.prototype.getContext = function (kind, ...more) { return kind === "webgl2" ? null : real.call(this, kind, ...more); };` }, async (v) => {
    const { after } = await v.until(isEsri, 15, "Esri's map");
    must(v.asked.library === 0, "the library was asked for");
    return `Esri after ${after.toFixed(1)} s`;
  }],
  "the library does not come": [{ ...open, rules: { library: "no" } }, async (v) => `Esri after ${(await v.until(isEsri, 15, "Esri's map")).after.toFixed(1)} s`],
  "the library's worker does not come": [{ ...open, rules: { worker: "no" } }, async (v) => `Esri after ${(await v.until(isEsri, 40, "Esri's map")).after.toFixed(1)} s`],
  "the service refuses": [{ ...open, rules: { [OPEN]: "no" } }, async (v) => {
    const { after } = await v.until(isEsri, 15, "Esri's map");
    return `Esri after ${after.toFixed(1)} s`;
  }],
  "the service has a fault": [{ ...open, rules: { [OPEN]: { responseCode: 503, body: "" } } }, async (v) => `Esri after ${(await v.until(isEsri, 15, "Esri's map")).after.toFixed(1)} s`],
  "another page answers for the service": [{ ...open, rules: { [OPEN]: { responseCode: 200, body: Buffer.from("<html>Sign in to the network</html>").toString("base64") } } }, async (v) => `Esri after ${(await v.until(isEsri, 15, "Esri's map")).after.toFixed(1)} s`],
  "the service is silent": [{ ...open, rules: { [OPEN]: "silence" } }, async (v) => `Esri after ${(await v.until(isEsri, 40, "Esri's map")).after.toFixed(1)} s`],
  "lost while up, nothing new wanted": [open, async (v) => {
    await settled(v);
    v.rule[OPEN] = "no";
    const before = v.asked[OPEN];
    await v.ask(`document.documentElement.classList.add("night")`);
    await v.ask(`document.documentElement.classList.replace("lcars-ziggy", "lcars-ice")`);
    await sleep(3000);
    must(isOpen(await v.look()), "the map went");
    must(v.asked[OPEN] === before, `asked the service ${v.asked[OPEN] - before} times more`);
    return "stays whole through a change of colours, and asks for nothing";
  }],
  "lost while up, then a new place": [open, async (v) => {
    await settled(v);
    v.rule[OPEN] = "no";
    await v.ask("move(47.6, -122.3)");
    await v.until(isEsri, 25, "Esri's map");
    return "Esri's comes, at the new place";
  }],
  "all networks lost, then a new place, then back": [open, async (v) => {
    await settled(v);
    v.rule[OPEN] = v.rule[ESRI] = "no";
    await v.ask("move(47.6, -122.3)");
    for (let i = 0; i < 100 && !v.warnings.length; i++) await sleep(100);
    must(v.warnings.length, "the loss was not noticed");
    await sleep(2000);
    const during = await v.look();
    must(during.screen && during.open && during.marks > 0 && during.credit.startsWith("OpenFreeMap"), `the old map went: ${JSON.stringify(during)}`);
    v.rule[OPEN] = v.rule[ESRI] = "yes";
    await v.until(isEsri, 20, "Esri's map when the network is back");
    await v.until(isOpen, 20, "OpenFreeMap's after the rest");
    return "the old map stays, and heals by itself";
  }],
  "after a rest it comes back": [{ ...open, rules: { [OPEN]: "no" } }, async (v) => {
    await v.until(isEsri, 15, "Esri's map");
    const refused = v.asked[OPEN];
    for (const end = Date.now() + 9000; Date.now() < end; await sleep(100)) must(isEsri(await v.look()), "Esri's map did not hold while OpenFreeMap was tried again");
    must(v.asked[OPEN] > refused, "it was not tried again");
    v.rule[OPEN] = "yes";
    await v.until(isOpen, 20, "OpenFreeMap's map");
    return "Esri's holds through a second refusal, then OpenFreeMap's";
  }],
  "the graphics process ends and comes back": [open, async (v) => {
    await settled(v);
    await v.ask(`(window.lost = ${lose}).loseContext()`);
    await sleep(1500);
    await v.ask("lost.restoreContext()");
    await sleep(22000);
    must(isOpen(await v.look()), "OpenFreeMap's map went");
    return "OpenFreeMap's map draws itself again";
  }],
  "the graphics process ends for good": [open, async (v) => {
    await settled(v);
    await v.ask(`${lose}.loseContext()`);
    return `Esri after ${(await v.until(isEsri, 40, "Esri's map")).after.toFixed(1)} s`;
  }],
};

let wrong = 0;
await Promise.all(Object.entries(cases).filter(([name]) => name.includes(opt("only") ?? "")).map(async ([name, [how, test]], i) => {
  await sleep(i * 700);
  const v = await visit(how);
  let says;
  try {
    says = await test(v);
    await v.until((n) => n.marks > 0, 10, "the places' marks");
    if (v.errors.length) throw new Error(`thrown in the page: ${v.errors[0].slice(0, 300)}`);
    console.log(`ok     ${name}${says ? `: ${says}` : ""}`);
  } catch (e) {
    wrong++;
    console.log(`WRONG  ${name}: ${e.message}\n       asked ${JSON.stringify(v.asked)}; warned ${JSON.stringify(v.warnings.slice(0, 3))}; ${v.errors.slice(0, 2).join(" ").slice(0, 400)}`);
  }
  await v.shot(name);
  await v.close();
}));
console.log(wrong ? `${wrong} wrong` : "nothing wrong");
await send("Browser.close");
browser.kill();
clearTimeout(cut);
await sleep(500);
rmSync(profile, { recursive: true, force: true });
process.exit(wrong ? 1 : 0);
