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
import { ownWidget, SIDE_ARM, type OwnFrameProps, type OwnRoom, type OwnRows } from "lcars-ai-composer";
import { feedStore } from "../../lib/feedStore";
import { nowDate } from "../clock";
import { LcarsBoardMapPane } from "../LcarsBoardMapPane";
import { LcarsBoardPane, useBoardState, type BoardFeeds, type BoardState } from "../LcarsBoardPane";
import { LcarsEnvironmentPane } from "../LcarsEnvironmentPane";
import { LcarsPhotoPane } from "../LcarsPhotoPane";
import { LcarsPlanPane, planDemand, planRoomyRows, type Itinerary } from "../LcarsPlanPane";
import { useTvCast } from "../TvCast";
import { TvInputKeys } from "../TvInputKeys";
import ROOM from "./room.json";

/** The feed a description names, or the one the pane reads anyway. */
const feedIn = (data: Record<string, unknown>, field = "reads") => (typeof data[field] === "string" ? (data[field] as string) : undefined);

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
        data.tv === true && (
          <>
            <TvInputKeys />
            {cast.bar}
          </>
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
  return <LcarsEnvironmentPane arm={arm} armWidth={SIDE_ARM} layout="wide" rows={rows} shade={shade} feed={feedIn(data)} place={feedIn(data, "place") || undefined} railLead={railLead} railEnd={railEnd} />;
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

const room = (name: keyof typeof ROOM.widgets) => ROOM.widgets[name] as OwnRoom;

ownWidget("place-photo", { frame: PlacePhoto, room: room("place-photo") });
ownWidget("photo-board", { frame: PhotoBoard, room: room("photo-board") });
ownWidget("board-map", { frame: BoardMap, room: room("board-map") });
ownWidget("weather-days", { frame: WeatherDays, room: room("weather-days") });
// One break more than it draws, as its place on the screen has always had
ownWidget("day-plan", { frame: DayPlan, room: room("day-plan"), rows: planRows, breaks: 1 });
