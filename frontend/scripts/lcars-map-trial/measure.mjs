/**
 * What each map costs, on the built page:
 *   node node_modules/.bin/vite build --config scripts/lcars-map-trial/vite.config.ts
 *   node node_modules/.bin/vite preview --config scripts/lcars-map-trial/vite.config.ts --port 5186
 *   node scripts/lcars-map-trial/measure.mjs http://localhost:5186 [--soft] [--slow=4] [--runs=3] [--size=1920x1080] [--page='scale=1&…']
 * --soft: no graphics card, all drawn by the processor. --slow: the page's
 * main thread held to one part in so many. Each run has a browser and a
 * cache of its own, so the bytes are those of a first look.
 *
 * It tells, for the frame with no map, Esri's map and OpenFreeMap's: when
 * the map was all there, the bytes the map's server sent, the longest the
 * page stood still, and the processor time of all the browser's processes
 * until 8 seconds in, then over 5 more seconds with nothing happening.
 */
import { spawn } from "node:child_process";
import { existsSync, mkdtempSync, readFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const flag = (name, or) => process.argv.find((a) => a.startsWith(`--${name}=`))?.slice(name.length + 3) ?? or;
const soft = process.argv.includes("--soft");
const slow = Number(flag("slow", 1));
const [width, height] = flag("size", "1920x1080").split("x").map(Number);
const chrome = process.env.CHROME ?? "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function look(map) {
  const profile = mkdtempSync(join(tmpdir(), "map-"));
  const browser = spawn(chrome, ["--headless=new", "--remote-debugging-port=0", `--user-data-dir=${profile}`, "--no-first-run", "--enable-precise-memory-info", ...(soft ? ["--disable-gpu", "--enable-unsafe-swiftshader"] : []), "about:blank"], { stdio: "ignore" });
  const file = join(profile, "DevToolsActivePort");
  while (!existsSync(file)) await sleep(100);
  await sleep(300);
  const [port, path] = readFileSync(file, "utf8").split("\n");
  const ws = new WebSocket(`ws://127.0.0.1:${port}${path}`);
  await new Promise((r) => (ws.onopen = r));
  let id = 0;
  const waiting = {};
  const from = {};
  let bytes = 0;
  let files = 0;
  const send = (method, params = {}, sessionId) =>
    new Promise((r) => {
      waiting[++id] = r;
      ws.send(JSON.stringify({ id, method, params, sessionId }));
    });
  ws.onmessage = ({ data }) => {
    const m = JSON.parse(data);
    if (m.id) return waiting[m.id](m.result ?? m.error);
    const key = `${m.sessionId} ${m.params.requestId}`;
    if (m.method === "Target.attachedToTarget") {
      // A worker of the page's: it fetches the shapes
      send("Network.enable", {}, m.params.sessionId);
      send("Runtime.runIfWaitingForDebugger", {}, m.params.sessionId);
    } else if (m.method === "Network.responseReceived") from[key] = !m.params.response.url.includes("localhost") && /^http/.test(m.params.response.url);
    else if (m.method === "Network.loadingFinished" && from[key]) {
      bytes += m.params.encodedDataLength;
      files++;
    }
  };
  const { targetId } = await send("Target.createTarget", { url: "about:blank" });
  const { sessionId } = await send("Target.attachToTarget", { targetId, flatten: true });
  const page = (method, params) => send(method, params, sessionId);
  const ask = async (expression) => (await page("Runtime.evaluate", { expression, returnByValue: true })).result?.value;
  const busy = async () => (await send("SystemInfo.getProcessInfo")).processInfo.reduce((sum, p) => sum + p.cpuTime, 0);
  await page("Emulation.setDeviceMetricsOverride", { width, height, deviceScaleFactor: 1, mobile: false });
  await page("Network.enable");
  await page("Target.setAutoAttach", { autoAttach: true, waitForDebuggerOnStart: true, flatten: true });
  await page("Page.enable");
  await page("Page.addScriptToEvaluateOnNewDocument", { source: "window.still=0;new PerformanceObserver(l=>{for(const e of l.getEntries())still=Math.max(still,e.duration)}).observe({type:'longtask',buffered:true})" });
  if (slow > 1) await page("Emulation.setCPUThrottlingRate", { rate: slow });
  const start = await busy();
  await page("Page.navigate", { url: `${process.argv[2]}/?map=${map}&${flag("page", "scale=1&at=37.8,-122.35&zoom=10")}` });
  await sleep(8000);
  const drawn = await busy();
  await sleep(5000);
  const rest = await busy();
  const said = { drawn: await ask("window.mapDrawn"), still: await ask("window.still"), heap: (await ask("performance.memory.usedJSHeapSize")) / 2 ** 20, kb: bytes / 1024, files, work: (drawn - start) * 1000, rest: (rest - drawn) * 1000 };
  await send("Browser.close");
  browser.kill();
  return said;
}

const middle = (list) => [...list].sort((a, b) => a - b)[Math.floor(list.length / 2)];
console.log(`${width}x${height}${soft ? ", no graphics card" : ""}${slow > 1 ? `, main thread at 1/${slow}` : ""}; the middle of ${flag("runs", 3)}`);
for (const map of ["none", "esri", "openfreemap"]) {
  const runs = [];
  for (let i = 0; i < Number(flag("runs", 3)); i++) runs.push(await look(map));
  const m = (key) => Math.round(middle(runs.map((r) => r[key] ?? NaN)));
  console.log(`${map.padEnd(11)} all there ${m("drawn")} ms | ${m("kb")} KB in ${m("files")} files | longest stop ${m("still")} ms | processor ${m("work")} ms, at rest ${m("rest")} ms in 5 s | page memory ${m("heap")} MB`);
}
process.exit(0);
