/**
 * Camera wall — live video of the cameras where Frigate saw a moving person
 * in the last few minutes, newest first, each as its own rounded panel; with
 * nobody moving, the default cameras ([camera-wall] default_cameras in
 * dashboard.conf; with none named, nothing).
 *
 * Which cameras those are, go2rtc's player, what the host has to proxy and the
 * URL parameters: lib/cameraWall.ts. In the LCARS look the same wall is
 * lcars/LcarsCameraWall.tsx.
 *
 * The tiles are managed outside React on purpose: a playing <video> that is
 * detached or moved in the DOM pauses, and its picture smears until the next
 * keyframe. So a tile that stays on screen is never moved (CSS `order` places
 * it), and a new tile shows its picture only once it has played for a moment.
 */

import { useEffect, useRef } from "react";
import {
  bestGrid,
  cameraTitle,
  createPlayer,
  FIT_EVENT,
  READY_EVENT,
  URL_DEFAULT,
  watchCameras,
  whenPlayerReady,
  type CameraWatch,
} from "../lib/cameraWall";
import { useFeed } from "../lib/useFeed";

const GAP_PX = 12;

/** The wall itself, imperative: React renders the box once and never touches its children. */
function startWall(box: HTMLDivElement, defaults: () => string[]): () => void {
  const cells = new Map<string, HTMLDivElement>(); // camera -> cell, kept while shown, never moved
  let stopped = false;
  // No cell before go2rtc's player is defined (createPlayer), and no watch
  let watch: CameraWatch | null = null;
  let lastKey = "";

  // Size the panel to the picture (the video's own aspect, contained and
  // centred in its cell), so the rounded corners and the title sit on the
  // picture rather than around a letterbox.
  const fit = (cell: HTMLDivElement) => {
    const panel = cell.querySelector<HTMLDivElement>(".cw-panel");
    const video = cell.querySelector("video");
    if (!panel) return;
    const cw = cell.clientWidth;
    const ch = cell.clientHeight;
    const vw = video?.videoWidth || 16;
    const vh = video?.videoHeight || 9;
    const s = Math.min(cw / vw, ch / vh);
    const pw = Math.round(vw * s);
    const ph = Math.round(vh * s);
    Object.assign(panel.style, {
      width: `${pw}px`,
      height: `${ph}px`,
      left: `${Math.round((cw - pw) / 2)}px`,
      top: `${Math.round((ch - ph) / 2)}px`,
    });
  };

  const cellFor = (cam: string): HTMLDivElement => {
    const existing = cells.get(cam);
    if (existing) return existing;
    const cell = document.createElement("div");
    cell.className = "cw-cell";
    const panel = document.createElement("div");
    panel.className = "cw-panel";
    const waiting = document.createElement("div");
    waiting.className = "cw-waiting";
    waiting.textContent = "Connecting…";
    const video = createPlayer(cam);
    const title = document.createElement("div");
    title.className = "cw-title";
    title.textContent = cameraTitle(cam);
    panel.append(waiting, video, title);
    cell.append(panel);
    cell.addEventListener(FIT_EVENT, () => fit(cell));
    cell.addEventListener(READY_EVENT, () => cell.classList.add("ready"));
    cells.set(cam, cell);
    box.append(cell); // appended once; afterwards only CSS `order` moves it
    return cell;
  };

  const render = () => {
    if (stopped || !watch) return;
    const { cams, defaulted } = watch.shown(defaults());
    for (const cam of cams) cellFor(cam).classList.toggle("moving", !defaulted && watch.isMoving(cam));
    const w = box.clientWidth;
    const h = box.clientHeight;
    const key = `${cams.join(",")}|${defaulted}|${w}x${h}`;
    if (key === lastKey) return;
    lastKey = key;
    for (const [cam, cell] of cells) {
      if (!cams.includes(cam)) {
        cell.remove();
        cells.delete(cam);
      }
    }
    const g = bestGrid(cams.length, w, h, GAP_PX);
    box.style.gridTemplateColumns = `repeat(${g.cols}, minmax(0, 1fr))`;
    box.style.gridTemplateRows = `repeat(${g.rows}, minmax(0, 1fr))`;
    cams.forEach((cam, i) => {
      cells.get(cam)!.style.order = String(i);
    });
    requestAnimationFrame(() => cells.forEach(fit));
  };

  const tick = window.setInterval(render, 1000);
  const resizeObserver = new ResizeObserver(() => {
    lastKey = "";
    render();
  });
  resizeObserver.observe(box);

  const stopPlayer = whenPlayerReady(
    () => {
      box.textContent = "";
      box.classList.remove("cw-error");
      watch = watchCameras(render);
      render();
    },
    () => {
      box.textContent = "Waiting for the cameras…";
      box.classList.add("cw-error");
    },
  );

  return () => {
    stopped = true;
    clearInterval(tick);
    stopPlayer();
    resizeObserver.disconnect();
    watch?.stop();
    cells.forEach((cell) => cell.remove());
    cells.clear();
  };
}

export function CameraWallPane() {
  const boxRef = useRef<HTMLDivElement>(null);
  // The wall asks for these each second, so cameras that arrive with the config
  // feed are shown without starting it again.
  const fromConfig = useFeed<{ camera_wall_default?: string[] }>("config")?.camera_wall_default;
  const defaults = useRef<string[]>([]);
  defaults.current = URL_DEFAULT ?? (Array.isArray(fromConfig) ? fromConfig : []);

  useEffect(() => {
    if (!boxRef.current) return;
    return startWall(boxRef.current, () => defaults.current);
  }, []);

  return (
    <div className="pane pane-borderless camera-wall-pane">
      <div className="cw-box" ref={boxRef} />
      <style>{`
        .camera-wall-pane { position: relative; }
        .cw-box { position: absolute; inset: 0; display: grid; gap: ${GAP_PX}px; }
        .cw-box.cw-error { display: flex; align-items: center; justify-content: center;
                           color: var(--text-secondary); font-size: 1.8vh; }
        .cw-cell { position: relative; min-width: 0; min-height: 0; }
        .cw-panel { position: absolute; overflow: hidden; background: var(--panel-bg);
                    border: 1px solid var(--panel-border); border-radius: var(--radius);
                    transition: border-color 0.4s, box-shadow 0.4s; }
        .cw-panel camera-wall-video, .cw-panel video { position: absolute; inset: 0; width: 100%; height: 100%;
                    display: block; object-fit: fill; }
        .cw-panel video::-webkit-media-controls { display: none !important; }
        .cw-panel camera-wall-video { opacity: 0; transition: opacity 0.4s; }
        .cw-cell.ready .cw-panel camera-wall-video { opacity: 1; }
        .cw-waiting { position: absolute; inset: 0; display: flex; align-items: center; justify-content: center;
                      color: var(--text-secondary); font-size: 1.8vh; }
        .cw-cell.ready .cw-waiting { display: none; }
        /* Bottom-left: the cameras print their own clock at the top-left. */
        .cw-title { position: absolute; left: 1.2vh; bottom: 1.2vh; padding: 0.5vh 1.2vh; border-radius: 999px;
                    font-size: 1.6vh; text-transform: uppercase; letter-spacing: 0.15em; color: var(--text-primary);
                    background: rgba(22, 33, 62, 0.72); backdrop-filter: blur(6px); white-space: nowrap; }
        .cw-cell.moving .cw-panel { border-color: var(--accent); box-shadow: 0 0 0 2px var(--accent); }
        .cw-cell.moving .cw-title { background: var(--accent); }
      `}</style>
    </div>
  );
}
