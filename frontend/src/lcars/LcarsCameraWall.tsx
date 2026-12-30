/**
 * The camera wall in the LCARS look: live video in one frame, and the weather
 * in another beside it (landscape) or under it (portrait).
 *
 * Which cameras are up, and go2rtc's player: lib/cameraWall.ts, the same as
 * the plain pane's (panes/CameraWallPane.tsx). The frame and its place never
 * change; only the pictures in it do.
 *  - Each picture is a card: a strip with the camera's name over the video.
 *    The name is lit while a person is moving there; a camera still up from
 *    the last minutes says how long ago that was. No picture is cropped and
 *    nothing is written on one: the cameras print their own clock.
 *  - The bottom bar says why these cameras are up.
 *  - What cannot be trusted says so: a camera whose picture has stopped, a
 *    detector that does not answer (the wall then shows the default cameras
 *    whatever is going on, which would look like a quiet house), a player
 *    that did not load, and old weather.
 *
 * A playing <video> must never be moved in the page (lib/cameraWall.ts), so
 * the cards stay in the order they came and CSS `order` places them.
 */

import { memo, useEffect, useLayoutEffect, useRef, useState, type CSSProperties, type ReactNode } from "react";
import {
  ArmBlock,
  ArmFill,
  Caption,
  Frame,
  frameRows,
  KeyStrip,
  LcarsStack,
  RAIL_CAP,
  RAIL_END,
  RAIL_LEAD,
  RailClock,
  RailTitle,
  Seg,
  SIDE_ARM,
  StripName,
  StripValue,
  columnHeight,
  type FrameShade,
} from "lcars-ai-composer";
import {
  bestGrid,
  cameraTitle,
  createPlayer,
  HOLD,
  READY_EVENT,
  URL_DEFAULT,
  watchCameras,
  whenPlayerReady,
  type CameraWatch,
} from "../lib/cameraWall";
import { useFormFactor } from "../lib/formFactor";
import { useFeed } from "../lib/useFeed";
import { LcarsEnvironmentPane } from "./LcarsEnvironmentPane";
import { LcarsScreen, useDisplayScale, type LcarsTheme } from "./kit";
import "./LcarsCameraWall.css";

/** A card's strip, the gap between two cards and a picture's outline
 *  (lcars.css), in vh. */
const STRIP_VH = 4;
const GAP_VH = 1;
const LINE_VH = 0.3;
/** Rows of the camera frame's arm: one is a block when something is wrong. */
const ROWS = 24;
/** Portrait: the weather frame's height in vh of the screen's scale, and its
 *  rows (the header row and four of forecast). */
const WEATHER_VH = 40;
const WEATHER_ROWS = 5;
/** A picture that has not moved on for this long has stopped. */
const STOPPED_MS = 10_000;

interface Shown {
  cam: string;
  moving: boolean;
  /** Minutes since a person was last seen moving; null for a default camera. */
  ago: number | null;
}

interface Wall {
  /** In the order they are to stand. */
  cams: Shown[];
  defaulted: boolean;
  player: "loading" | "failed" | "ready";
  detector: boolean;
}

const START: Wall = { cams: [], defaulted: true, player: "loading", detector: true };
/** The detector's websocket may take a moment, and is opened again after a
 *  short break: only a longer silence is worth a warning. */
const DETECTOR_GRACE_MS = 10_000;

function useCameraWall(): Wall {
  const [wall, setWall] = useState(START);
  const fromConfig = useFeed<{ camera_wall_default?: string[] }>("config")?.camera_wall_default;
  const defaults = useRef<string[]>([]);
  defaults.current = URL_DEFAULT ?? (Array.isArray(fromConfig) ? fromConfig : []);

  useEffect(() => {
    let watch: CameraWatch | null = null;
    let answered = Date.now();
    let last = "";
    const show = (next: Wall) => {
      const key = JSON.stringify(next);
      if (key === last) return;
      last = key;
      setWall(next);
    };
    const look = () => {
      if (!watch) return;
      const now = Date.now();
      if (watch.answering()) answered = now;
      const { cams, defaulted } = watch.shown(defaults.current);
      const all = cams.map((cam) => {
        const moving = !defaulted && watch!.isMoving(cam);
        const seen = watch!.lastSeen(cam);
        return { cam, moving, ago: defaulted || moving || seen == null ? null : Math.max(1, Math.round((now - seen) / 60_000)) };
      });
      show({
        // Now comes before a minute ago: someone still there may have been
        // seen first longer ago than someone who has just left
        cams: [...all.filter((c) => c.moving), ...all.filter((c) => !c.moving)],
        defaulted,
        player: "ready",
        detector: now - answered < DETECTOR_GRACE_MS,
      });
    };
    const stopPlayer = whenPlayerReady(
      () => {
        answered = Date.now();
        watch = watchCameras(look);
        look();
      },
      () => show({ ...START, player: "failed" }),
    );
    const tick = window.setInterval(look, 1000);
    return () => {
      clearInterval(tick);
      stopPlayer();
      watch?.stop();
    };
  }, []);
  return wall;
}

/** One camera's picture. The player is put in once and stays. */
const Picture = memo(function Picture({ cam }: { cam: string }) {
  const box = useRef<HTMLDivElement>(null);
  const [is, setIs] = useState<"connecting" | "playing" | "stopped">("connecting");
  useEffect(() => {
    const el = box.current;
    if (!el) return;
    const player = createPlayer(cam);
    let ready = false;
    let at = -1;
    let movedOn = Date.now();
    const onReady = () => {
      ready = true;
      setIs("playing");
    };
    el.addEventListener(READY_EVENT, onReady);
    el.append(player);
    const timer = window.setInterval(() => {
      const time = player.querySelector("video")?.currentTime ?? 0;
      if (time !== at) movedOn = Date.now();
      at = time;
      setIs(Date.now() - movedOn >= STOPPED_MS ? "stopped" : ready ? "playing" : "connecting");
    }, 1000);
    return () => {
      clearInterval(timer);
      el.removeEventListener(READY_EVENT, onReady);
      player.remove();
    };
  }, [cam]);
  return (
    <div className={`lc-panel lc-pic cam-pic is-${is}`}>
      <div className="cam-video" ref={box} />
      {is !== "playing" && (
        <div className={`lc-line ${is === "stopped" ? "t-concern" : "t-normal"}`}>
          {is === "stopped" ? "No picture" : "Connecting"}
        </div>
      )}
    </div>
  );
});

/** The pictures, packed against the frame's arm and its top bar. */
function Pictures({ cams, arm }: { cams: Shown[]; arm: "left" | "right" }) {
  const box = useRef<HTMLDivElement>(null);
  const [size, setSize] = useState({ w: 0, h: 0 });
  useLayoutEffect(() => {
    const el = box.current!;
    const look = () => setSize({ w: el.clientWidth, h: el.clientHeight });
    look();
    const watch = new ResizeObserver(look);
    watch.observe(el);
    return () => watch.disconnect();
  }, []);
  // The cards in the order they came: one that stays never moves in the page
  const came = useRef<string[]>([]);
  const up = cams.map((c) => c.cam);
  came.current = [...came.current.filter((cam) => up.includes(cam)), ...up.filter((cam) => !came.current.includes(cam))];

  const vh = window.innerHeight / 100;
  const grid = bestGrid(cams.length, size.w, size.h, GAP_VH * vh, STRIP_VH * vh);
  const high = ((grid.width - 2 * LINE_VH * vh) * 9) / 16 + (STRIP_VH + LINE_VH) * vh;
  return (
    <div
      ref={box}
      className="cam-cards"
      style={{
        gridTemplateColumns: `repeat(${grid.cols}, ${grid.width}px)`,
        gridAutoRows: `${high}px`,
        justifyContent: arm === "right" ? "end" : "start",
      }}
    >
      {size.w > 0 &&
        came.current.map((cam) => {
          const at = up.indexOf(cam);
          const { moving, ago } = cams[at];
          return (
            <div key={cam} className="lc-card" style={{ order: at, "--strip": `${STRIP_VH}vh` } as CSSProperties}>
              <div className="lc-strip">
                <StripName key={`${grid.width}|${moving}|${ago}`} lit={moving} min={0.5}>
                  {cameraTitle(cam)}
                </StripName>
                {moving && <StripValue>Now</StripValue>}
                {ago != null && <StripValue>{ago} min ago</StripValue>}
              </div>
              <Picture cam={cam} />
            </div>
          );
        })}
    </div>
  );
}

/** Why these cameras are up. */
function reason({ cams, defaulted, player, detector }: Wall): string {
  if (player === "failed") return "Camera server not answering";
  if (player === "loading") return "";
  if (!detector) return defaulted ? "Motion unknown · usual cameras" : "Motion unknown";
  if (defaulted) return "Nobody moving";
  return `People seen · last ${Math.round(HOLD / 60_000)} min · ${cams.length} camera${cams.length === 1 ? "" : "s"}`;
}

/** The cameras in their frame. The title and the clock stand in its top bar;
 *  a screen that says them itself (home/widgets.tsx) gives its own. */
export function CameraFrame({
  arm,
  shade = "a",
  railLead = (
    <>
      <Seg width={arm === "right" ? RAIL_CAP : RAIL_LEAD} />
      <RailTitle>Cameras</RailTitle>
    </>
  ),
  // The clock is here in both: the weather's bar has no room for it beside
  // its own name
  railEnd = (
    <>
      <RailClock />
      <Seg width={arm === "right" ? RAIL_END : RAIL_CAP} />
    </>
  ),
}: {
  arm: "left" | "right";
  shade?: FrameShade;
  railLead?: ReactNode;
  railEnd?: ReactNode;
}) {
  const wall = useCameraWall();
  const rows = frameRows([ROWS]);
  // What does not answer is a block of the arm, which is otherwise solid
  const wrong = wall.player === "failed" ? "Cameras" : wall.detector ? null : "Detector";
  const words = <Seg grow>{reason(wall) && <Caption>{reason(wall)}</Caption>}</Seg>;
  return (
    <Frame
      arm={arm}
      shade={shade}
      // The house's own cameras, sent to this screen
      about="talk"
      rows={rows}
      armWidth={SIDE_ARM}
      top={
        <>
          {railLead}
          <Seg grow />
          {railEnd}
        </>
      }
      bottom={
        arm === "right" ? (
          <>
            <KeyStrip />
            {words}
          </>
        ) : (
          <>
            {words}
            <KeyStrip />
          </>
        )
      }
    >
      {wrong ? (
        <>
          <ArmFill from={2} to={3} notch />
          <ArmBlock row={rows.at(0)} kind="label" state="await">
            {wrong}
          </ArmBlock>
          <ArmFill from={rows.at(1)} to={rows.tail + 1} />
        </>
      ) : (
        <ArmFill from={2} to={rows.tail + 1} />
      )}
      <div className="lc-b cam-body" style={{ gridRow: `2 / ${rows.tail + 1}` }}>
        {wall.player === "failed" ? (
          <div className="lc-line t-concern cam-none">Waiting for the cameras</div>
        ) : (
          <Pictures cams={wall.cams} arm={arm} />
        )}
      </div>
    </Frame>
  );
}

export function LcarsCameraWall({ theme }: { theme: LcarsTheme }) {
  const portrait = useFormFactor() === "portrait";
  // A display nobody touches; its parts are the same size whichever way up it
  // stands, so the scale goes by its shorter side
  const base = useDisplayScale();
  const scale = portrait ? (base * window.innerWidth) / window.innerHeight : base;
  if (portrait) {
    return (
      <LcarsScreen theme={theme} cols="whole" scale={scale}>
        <LcarsStack heights={[columnHeight(2, scale) - WEATHER_VH, WEATHER_VH]}>
          <CameraFrame arm="left" />
          <LcarsEnvironmentPane arm="left" armWidth={SIDE_ARM} layout="wide" rows={WEATHER_ROWS} shade="b" />
        </LcarsStack>
      </LcarsScreen>
    );
  }
  // Back to back: the two arms stand together, and each frame opens to its
  // side of the screen
  return (
    <LcarsScreen theme={theme} cols="cameras" frames="spine" scale={scale}>
      <CameraFrame arm="right" />
      <LcarsEnvironmentPane arm="left" armWidth={SIDE_ARM} shade="b" />
    </LcarsScreen>
  );
}
