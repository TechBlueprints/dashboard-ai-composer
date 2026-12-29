/**
 * The camera wall's workings, shared by the plain pane
 * (panes/CameraWallPane.tsx) and the LCARS screen (lcars/LcarsCameraWall.tsx):
 * which cameras are up, go2rtc's player, and how the pictures are arranged.
 *
 * The host's nginx proxies:
 *   /frigate/  → Frigate (its websocket /ws gives `<camera>/<label>/active`
 *                counts as they change, and a `camera_activity` snapshot on
 *                request)
 *   /go2rtc/   → Frigate's go2rtc (video-rtc.js, the MSE player, and the
 *                `<camera>_wall` streams: each camera re-encoded on the GPU,
 *                because the cameras' own H.264 makes Chrome's decoder fail
 *                every 10-20 s)
 *
 * URL parameters (on the dashboard URL): hold (seconds, 300), default
 * (cameras, in place of the config's), labels (person), reveal (ms, 1500), raw=1 (the cameras' own
 * streams), force=cam1,cam2 (treat those as moving: for checking the layout).
 */

const params = new URLSearchParams(window.location.search);
/** How long a camera stays up after it last had a moving person. */
export const HOLD = Number(params.get("hold") || 300) * 1000;
/** Cameras named on the URL win over the config's; null = none named there. */
export const URL_DEFAULT = params.get("default") ? params.get("default")!.split(",").filter(Boolean) : null;
const LABELS = (params.get("labels") || "person").split(",");
const REVEAL = Number(params.get("reveal") || 1500);
const FORCE = (params.get("force") || "").split(",").filter(Boolean);
const RAW = Boolean(params.get("raw"));
const RESYNC_MS = 60 * 1000;
const RECONNECT_MS = 3000;
const PLAYER_RETRY_MS = 5000;

/** "porch_camera_left" → "Porch Left": the cameras' names without "camera". */
export function cameraTitle(cam: string): string {
  return cam
    .split("_")
    .filter((w) => w && w.toLowerCase() !== "camera")
    .map((w) => w[0].toUpperCase() + w.slice(1))
    .join(" ");
}

export interface Grid {
  cols: number;
  rows: number;
  /** How wide each 16:9 picture is then, in the box's own measure. */
  width: number;
}

/** Columns x rows that give each 16:9 picture the most area in a w x h box,
 *  with `gap` between the tiles and `strip` of each tile's height for its name. */
export function bestGrid(n: number, w: number, h: number, gap: number, strip = 0): Grid {
  let best = { cols: 1, rows: Math.max(n, 1), width: 0, area: -1 };
  for (let cols = 1; cols <= Math.max(n, 1); cols++) {
    const rows = Math.ceil(n / cols);
    const cw = (w - gap * (cols - 1)) / cols;
    const ch = (h - gap * (rows - 1)) / rows - strip;
    const width = Math.min(cw, (ch * 16) / 9);
    const area = width * ((width * 9) / 16);
    if (width > 0 && area > best.area) best = { cols, rows, width, area };
  }
  return { cols: best.cols, rows: best.rows, width: best.width };
}

/** The player's element. It sends two events of its own, which bubble:
 *  FIT_EVENT when the picture's own size is known or changes, and
 *  READY_EVENT once it has played for REVEAL ms (before that its first
 *  pictures are smeared). */
export const FIT_EVENT = "cw-fit";
export const READY_EVENT = "cw-ready";
const PLAYER_TAG = "camera-wall-video";

// go2rtc's player is an ES module served by go2rtc itself, so it is loaded at
// runtime (not bundled) and subclassed once per page.
// A variable, not a literal, so neither tsc nor Vite tries to resolve it.
const PLAYER_URL = "/go2rtc/video-rtc.js";
let playerReady: Promise<void> | null = null;
let playerAttempts = 0;
function loadPlayer(): Promise<void> {
  if (!playerReady) {
    // A retry gets its own URL: the browser may keep a failed module fetch.
    const url = playerAttempts++ ? `${PLAYER_URL}?retry=${Date.now()}` : PLAYER_URL;
    playerReady = import(/* @vite-ignore */ url).then((mod: any) => {
      if (customElements.get(PLAYER_TAG)) return;
      const VideoRTC = mod.VideoRTC;
      class WallVideo extends VideoRTC {
        oninit() {
          super.oninit();
          const self = this as any;
          self.video.controls = false;
          self.video.muted = true;
          const tell = (name: string) => (self as HTMLElement).dispatchEvent(new Event(name, { bubbles: true }));
          self.video.addEventListener("loadedmetadata", () => tell(FIT_EVENT));
          self.video.addEventListener("resize", () => tell(FIT_EVENT));
          self.video.addEventListener("playing", () => setTimeout(() => tell(READY_EVENT), REVEAL));
        }
      }
      customElements.define(PLAYER_TAG, WallVideo as unknown as CustomElementConstructor);
    });
    // Forget a failure so the next call fetches again.
    playerReady.catch(() => {
      playerReady = null;
    });
  }
  return playerReady;
}

/**
 * Calls `ready` once go2rtc's player is loaded, and `failed` for each try
 * that did not load it. Returns what stops it.
 *
 * After a boot the kiosk is up before go2rtc (Frigate's first start fails
 * until the NVIDIA driver has made /dev/nvidia-modeset, and systemd starts it
 * again 10 s later), so a failed load is retried, never final. 2026-12-04 it
 * was final and the wall showed no cameras from 08:51 until the next reload.
 */
export function whenPlayerReady(ready: () => void, failed: () => void): () => void {
  let stopped = false;
  let timer: number | undefined;
  const start = () => {
    loadPlayer()
      .then(() => !stopped && ready())
      .catch((err) => {
        if (stopped) return;
        console.error("camera-wall: go2rtc player failed to load, retrying in 5 s", err);
        failed();
        timer = window.setTimeout(start, PLAYER_RETRY_MS);
      });
  };
  start();
  return () => {
    stopped = true;
    clearTimeout(timer);
  };
}

/** A player showing one camera. Only after whenPlayerReady: an element created
 *  earlier is a plain HTMLElement whose mode/src become own properties that
 *  shadow the player's setters once it upgrades, so it never connects (seen
 *  2026-12-03). A playing <video> that is detached or moved in the DOM pauses,
 *  and its picture smears until the next keyframe: put it in the page once. */
export function createPlayer(cam: string): HTMLElement {
  const video = document.createElement(PLAYER_TAG) as any;
  video.mode = "mse";
  // No audio track: the wall is silent, and the cameras' audio (PCMU sent
  // as FLAC) made Chrome reset the stream.
  video.media = "video";
  video.visibilityCheck = false;
  video.src = new URL(
    "/go2rtc/api/ws?src=" + encodeURIComponent(cam + (RAW ? "" : "_wall")),
    window.location.href,
  );
  return video;
}

/** Which cameras are up: the ones with a moving person now or in the last
 *  HOLD, newest first, by Frigate's websocket. */
export interface CameraWatch {
  /** Nobody moving in that time: `defaults`, and `defaulted` is true. */
  shown(defaults: string[]): { cams: string[]; defaulted: boolean };
  isMoving(cam: string): boolean;
  /** When the camera last had a moving person; undefined = not since the start. */
  lastSeen(cam: string): number | undefined;
  /** Whether Frigate's websocket is open. */
  answering(): boolean;
  stop(): void;
}

export function watchCameras(onChange: () => void): CameraWatch {
  const activeNow = new Map<string, Map<string, number>>(); // camera -> label -> active count
  const lastSeen = new Map<string, number>(); // camera -> ms it last had a moving object
  let stopped = false;
  let ws: WebSocket | null = null;
  let resyncTimer: number | undefined;
  let reconnectTimer: number | undefined;

  const isMoving = (cam: string): boolean => {
    if (FORCE.includes(cam)) return true;
    const m = activeNow.get(cam);
    if (!m) return false;
    for (const [label, n] of m) if (LABELS.includes(label) && n > 0) return true;
    return false;
  };

  const setCount = (cam: string, label: string, n: number) => {
    if (!activeNow.has(cam)) activeNow.set(cam, new Map());
    const before = isMoving(cam);
    activeNow.get(cam)!.set(label, n);
    if (before || isMoving(cam)) lastSeen.set(cam, Date.now());
  };

  const shown = (defaults: string[]) => {
    const now = Date.now();
    for (const cam of FORCE) lastSeen.set(cam, now);
    const live = [...lastSeen.keys()].filter(
      (c) => isMoving(c) || now - (lastSeen.get(c) ?? 0) < HOLD,
    );
    live.sort((a, b) => (lastSeen.get(b) ?? 0) - (lastSeen.get(a) ?? 0));
    return live.length ? { cams: live, defaulted: false } : { cams: defaults, defaulted: true };
  };

  const read = (text: string): boolean => {
    let msg: any;
    try {
      msg = JSON.parse(text);
    } catch {
      return false;
    }
    const topic: string = msg.topic || "";
    if (topic === "camera_activity") {
      let snap = msg.payload;
      if (typeof snap === "string") {
        try {
          snap = JSON.parse(snap);
        } catch {
          return false;
        }
      }
      for (const [cam, st] of Object.entries<any>(snap || {})) {
        const counts = new Map<string, number>();
        for (const o of (st && st.objects) || []) {
          if (!o.stationary) counts.set(o.label, (counts.get(o.label) || 0) + 1);
        }
        for (const label of LABELS) setCount(cam, label, counts.get(label) || 0);
      }
    } else {
      const m = topic.match(/^([^/]+)\/([^/]+)\/active$/);
      if (m) setCount(m[1], m[2], Number(msg.payload) || 0);
    }
    return true;
  };

  const connect = () => {
    if (stopped) return;
    const url = new URL("/frigate/ws", window.location.href).href.replace(/^http/, "ws");
    const sock = new WebSocket(url);
    ws = sock;
    const resync = () =>
      sock.readyState === WebSocket.OPEN &&
      sock.send(JSON.stringify({ topic: "onConnect", payload: "" }));
    sock.onopen = () => {
      resync();
      resyncTimer = window.setInterval(resync, RESYNC_MS);
      onChange();
    };
    sock.onmessage = (ev) => {
      if (read(ev.data)) onChange();
    };
    sock.onclose = () => {
      clearInterval(resyncTimer);
      if (stopped) return;
      reconnectTimer = window.setTimeout(connect, RECONNECT_MS);
      onChange();
    };
    sock.onerror = () => sock.close();
  };
  connect();

  return {
    shown,
    isMoving,
    lastSeen: (cam) => lastSeen.get(cam),
    answering: () => ws?.readyState === WebSocket.OPEN,
    stop() {
      stopped = true;
      clearInterval(resyncTimer);
      clearTimeout(reconnectTimer);
      ws?.close();
    },
  };
}
