/**
 * The dashboard's own frames as widgets a description can name, beside the
 * kit's (the kit's own.ts). Each is a whole frame, because its arm says
 * what its rows are or has its keys. Nothing is drawn here: each hands a
 * pane its place, its rows and the feeds its description names.
 *
 * A widget's page and its data's schema are in widgets/, its room in
 * room.json.
 */

import { createContext, useContext, type ReactNode } from "react";
import { KeySeg, ownWidget, RailClock, SIDE_ARM, type OwnFrameProps, type OwnRoom, type OwnRows } from "lcars-ai-composer";
import { feedStore } from "../../lib/feedStore";
import { nowDate } from "../clock";
import { LcarsBoardMapPane } from "../LcarsBoardMapPane";
import { LcarsBoardPane, useBoardState, type BoardFeeds, type BoardState } from "../LcarsBoardPane";
import { CameraFrame } from "../LcarsCameraWall";
import { LcarsEnvironmentPane } from "../LcarsEnvironmentPane";
import { LcarsHereMapPane } from "../LcarsHereMapPane";
import { LcarsMotionPane, MOTION_FEEDS } from "../LcarsMotionPane";
import { LcarsNetworkPane } from "../LcarsNetworkPane";
import { LcarsPhotoPane } from "../LcarsPhotoPane";
import { LcarsPlanPane, planDemand, planRoomyRows, type Itinerary } from "../LcarsPlanPane";
import { DISTRIBUTION_ROWS, LcarsDistributionPane, LcarsStoresPane, STORES_FLAT } from "../LcarsPowerFrames";
import { LcarsPairReadings, LcarsPairStores } from "../LcarsPowerPane";
import { useTvCast } from "../TvCast";
import { TvInputKeys } from "../TvInputKeys";
import ROOM from "./room.json";

/** The feed a description names, or the one the pane reads anyway. */
const feedIn = (data: Record<string, unknown>, field = "reads") => (typeof data[field] === "string" ? (data[field] as string) : undefined);

/** What a frame may need to know of the screen it stands on. */
export interface HomeSetting {
  display: number;
  scale: number;
  /** The layout's states that take turns, and the way to show another. */
  turns?: readonly string[];
  onShow?: (state: string) => void;
}
const HomeContext = createContext<HomeSetting>({ display: 1, scale: 1 });
export const HomeSettings = HomeContext.Provider;

/** The weather beside the photo board has sunrise and sunset up to this scale:
 *  a 1080 px display is drawn larger, and its columns are too narrow. */
export const BOARD_SUN_SCALE = 0.6;

/** A key in a bottom bar for another of the screens that take turns
 *  (`"key": { "shows": <state>, "words": ... }`); nothing where that one does not. */
function TurnKey({ data }: { data: Record<string, unknown> }) {
  const { turns, onShow } = useContext(HomeContext);
  const { shows, words } = (data.key ?? {}) as { shows?: string; words?: string };
  return shows && turns?.includes(shows) && onShow ? <KeySeg onPress={() => onShow(shows)}>{words ?? shows}</KeySeg> : null;
}

/** What the photo board shows now: the map marks the same cards. */
const BoardContext = createContext<BoardState | null>(null);
export function SharedBoard({ feeds, children }: { feeds: BoardFeeds; children: ReactNode }) {
  return <BoardContext.Provider value={useBoardState(feeds)}>{children}</BoardContext.Provider>;
}

/** One place nearby at a time: its strip over its picture. */
function PlacePhoto({ data, rows, arm, shade, railLead, railEnd }: OwnFrameProps) {
  const cast = useTvCast(rows);
  return (
    <LcarsPhotoPane
      arm={arm}
      shade={shade}
      rows={rows}
      feed={feedIn(data)}
      railLead={railLead}
      railEnd={railEnd}
      foot={
        data.tv === true ? (
          <>
            <TvInputKeys />
            {cast.bar}
          </>
        ) : (
          <TurnKey data={data} />
        )
      }
      list={data.tv === true ? cast.list : null}
    />
  );
}

function PhotoBoard({ arm, shade, railLead, railEnd }: OwnFrameProps) {
  const board = useContext(BoardContext);
  return board && <LcarsBoardPane board={board} arm={arm} shade={shade} railLead={railLead ?? null} railEnd={railEnd ?? null} />;
}

function BoardMap({ data, arm, shade }: OwnFrameProps) {
  const board = useContext(BoardContext);
  return board && <LcarsBoardMapPane board={board} arm={arm} shade={shade} home={feedIn(data, "home")} />;
}

function WeatherDays({ data, rows, arm, shade, railLead, railEnd }: OwnFrameProps) {
  const { display, scale } = useContext(HomeContext);
  // Fewer rows than its frame has are drawn higher, for its large lines
  const drawn = Math.min(rows, typeof data.rows === "number" ? data.rows : rows);
  return <LcarsEnvironmentPane arm={arm} armWidth={SIDE_ARM} layout="wide" rows={drawn} sun={display === 1 || scale <= BOARD_SUN_SCALE} shade={shade} feed={feedIn(data)} place={feedIn(data, "place") || undefined} railLead={railLead} railEnd={railEnd} />;
}

/** The weather in a tall frame of its own column: a row a reading, over the days. */
function WeatherNow({ data, arm, shade, railLead, railEnd }: OwnFrameProps) {
  // Its bar is short: the clock stands at its end, with no cap after it
  return <LcarsEnvironmentPane arm={arm} shade={shade} feed={feedIn(data)} railLead={railLead} railEnd={railEnd && <RailClock />} />;
}

function MotionSpeed({ data, rows, arm, shade, railLead, railEnd }: OwnFrameProps) {
  const feeds = { position: feedIn(data, "position") ?? MOTION_FEEDS.position, motion: feedIn(data, "motion") ?? MOTION_FEEDS.motion, stop: feedIn(data, "stop") ?? MOTION_FEEDS.stop };
  return <LcarsMotionPane arm={arm} shade={shade} rows={rows} feeds={feeds} railLead={railLead} railEnd={railEnd} />;
}

function HereMap({ data, arm, shade, railLead, railEnd }: OwnFrameProps) {
  const { scale } = useContext(HomeContext);
  return <LcarsHereMapPane follow={data.follow === true} arm={arm} shade={shade} scale={scale} feed={feedIn(data, "position")} places={feedIn(data, "places")} railLead={railLead} railEnd={railEnd} />;
}

function NetworkLinks({ data, rows, arm, shade }: OwnFrameProps) {
  return <LcarsNetworkPane arm={arm} shade={shade} rows={rows} columns={typeof data.columns === "number" ? data.columns : 1} feed={feedIn(data)} model={feedIn(data, "model")} />;
}

function PowerStores({ data, rows, arm, shade, railLead, railEnd }: OwnFrameProps) {
  return <LcarsStoresPane arm={arm} shade={shade} rows={data.upright === true ? rows : undefined} feed={feedIn(data)} railLead={railLead} railEnd={railEnd} foot={<TurnKey data={data} />} />;
}

function PowerDistribution({ data, arm, shade, railLead, railEnd }: OwnFrameProps) {
  return <LcarsDistributionPane arm={arm} shade={shade} feed={feedIn(data)} railLead={railLead} railEnd={railEnd} />;
}

/** The two halves of one instrument, back to back on two columns: which side
 *  the arm of each is on is part of it. */
function PowerPairStores({ data, shade, railLead, railEnd }: OwnFrameProps) {
  return <LcarsPairStores shade={shade} feed={feedIn(data)} railLead={railLead} railEnd={railEnd} foot={<TurnKey data={data} />} />;
}
function PowerPairReadings({ data, shade, railLead, railEnd }: OwnFrameProps) {
  return <LcarsPairReadings shade={shade} feed={feedIn(data)} railLead={railLead} railEnd={railEnd} />;
}

function DayPlan({ data, rows, arm, shade, railLead, railEnd, alone, onOpen, onClose }: OwnFrameProps) {
  const view = onOpen && { open: alone, onOpen, onClose: onClose ?? (() => {}) };
  return <LcarsPlanPane arm={arm} shade={shade} rows={rows} feed={feedIn(data)} touch={!!onOpen} roomy={alone || data.roomy === true} view={view} railLead={railLead} railEnd={railEnd} />;
}
/** The plan's rows follow the day: the fewer bookings are left, the fewer. */
function planRows(data: Record<string, unknown>): OwnRows {
  const day = (feedStore.get(feedIn(data) ?? "itinerary")?.data ?? null) as Itinerary | null;
  const { min, want, max, urgent } = planDemand(day, nowDate());
  if (data.roomy === true) {
    // It folds a day that is too full for that (LcarsPlanPane), down to its least
    const roomy = planRoomyRows(day, nowDate());
    return { least: min, want: roomy, most: roomy };
  }
  return { least: min, want, most: max, urgent };
}

/** Live video: which cameras are up is worked out in the frame, not in a feed. */
function CameraWall({ arm, shade, railLead, railEnd }: OwnFrameProps) {
  return <CameraFrame arm={arm} shade={shade} railLead={railLead ?? null} railEnd={railEnd ?? null} />;
}

const room = (name: keyof typeof ROOM.widgets) => ROOM.widgets[name] as OwnRoom;

ownWidget("place-photo", { frame: PlacePhoto, room: room("place-photo") });
ownWidget("photo-board", { frame: PhotoBoard, room: room("photo-board") });
ownWidget("board-map", { frame: BoardMap, room: room("board-map") });
ownWidget("weather-days", { frame: WeatherDays, room: room("weather-days") });
ownWidget("weather-now", { frame: WeatherNow, room: room("weather-now") });
// The speed, then the lines under it
ownWidget("motion-speed", { frame: MotionSpeed, room: room("motion-speed"), breaks: 1 });
ownWidget("here-map", { frame: HereMap, room: room("here-map") });
ownWidget("network-links", { frame: NetworkLinks, room: room("network-links") });
ownWidget("power-stores", {
  frame: PowerStores,
  room: room("power-stores"),
  // Lying down they are a row each, under the bank's
  rows: (data) => (data.upright === true ? { least: 6, want: 8, most: 12 } : { least: STORES_FLAT.n, want: STORES_FLAT.n, most: STORES_FLAT.n }),
});
ownWidget("power-distribution", { frame: PowerDistribution, room: room("power-distribution"), breaks: DISTRIBUTION_ROWS.k });
ownWidget("power-pair-stores", { frame: PowerPairStores, room: room("power-pair-stores") });
ownWidget("power-pair-readings", { frame: PowerPairReadings, room: room("power-pair-readings") });
// One break more than it draws, as its place on the screen has always had
ownWidget("day-plan", { frame: DayPlan, room: room("day-plan"), rows: planRows, breaks: 1 });
ownWidget("camera-wall", { frame: CameraWall, room: room("camera-wall") });

// And those a deployment brings (deployment/README.md)
import.meta.glob("../../deployment/*.home.tsx", { eager: true });
