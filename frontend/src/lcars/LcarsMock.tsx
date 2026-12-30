/**
 * The LCARS screen: /?mock=lcars on any dashboard, and the main display of
 * a dashboard whose layout state says "screen": "lcars" (the travel
 * dashboard's landscape layout does).
 *
 * Colours: Ziggy's (her handlink, orb and skin) unless &theme=picard asks
 * for the season 3 greys the structure was measured from, or
 * &theme=amber, ice or violet for three older looks (LCARS_THEMES).
 * A layout asks the same way with "lcars" in its "theme"; the address wins.
 * So too with whose live map is drawn: &map=openfreemap or &map=esri, and
 * "lcarsMap" in the layout's "theme" (lcars/LiveMap.tsx).
 *
 * One screen in the Picard-era LCARS look (rules: the kit's
 * rules/frames.md), made of C frames, for the dashboard the server is:
 *  - Airstream: a screen for the trailer itself, one for what is around it,
 *    and one for under way (lcars/TrailerScreens). Here &state= on the
 *    address names the one to draw: driving or nearby.
 *  - Travel, in the shape of the travel dashboard's own layout: a place
 *    nearby (the photo) has three fifths of the screen; the rest is
 *    environment over the day's plan. The title is in the photo frame's top bar and
 *    the clock in the environment frame's, at the screen's top right.
 *  - Camera wall: live video of the cameras, and the weather beside or under
 *    it (lcars/LcarsCameraWall).
 *  - A second display (a state with "display": 2, or &display=2 on the
 *    mock's address): the photo board, cards of several sizes
 *    (lcars/LcarsBoardPane), and beside it the day's plan over the map of
 *    where the photos are (lcars/LcarsBoardMapPane). A dashboard that has
 *    no trip plan has the weather in its place.
 *
 *  - Any other dashboard, if the deployment brings a screen for it by the
 *    dashboard's name (deployment/<name>.lcars.tsx; deployment/README.md).
 *
 * &home=described draws a dashboard's screen from a saved description of it
 * instead (home/HomeScreen.tsx), where there is one.
 *
 * The frames are composed here, not by the layout engine: each pane draws
 * its own frame, because the frame's arm is the pane's row labels.
 * Live data comes through the normal manifest poller, so point the dev
 * proxy at a kiosk (launch config "frontend-kiosk-data", or
 * "frontend-travel-data" for the portable dashboard). Under /?mock=lcars a
 * power or weather feed with no live or cached data shows the sample in
 * lcars/sample.ts, and its frame says "Sample data"; a kiosk's never does.
 */

import { useEffect, useMemo, useState, type ComponentType } from "react";
import { currentFormFactor } from "../lib/formFactor";
import { useFeed } from "../lib/useFeed";
import {
  allocateRows,
  columnHeight,
  LcarsStack,
  RAIL_CAP,
  RAIL_END,
  RAIL_LEAD,
  RailClock,
  RailTitle,
  rowsWithin,
  Seg,
  SIDE_ARM,
} from "lcars-ai-composer";
import { LcarsBoardMapPane } from "./LcarsBoardMapPane";
import { LcarsBoardPane, useBoardState } from "./LcarsBoardPane";
import { LcarsCameraWall } from "./LcarsCameraWall";
import { ENVIRONMENT_DEMAND, LcarsEnvironmentPane } from "./LcarsEnvironmentPane";
import { LcarsPhotoPane, ROWS as PHOTO_ROWS } from "./LcarsPhotoPane";
import { LcarsPlanPane, usePlanDemand, usePlanRoomyRows } from "./LcarsPlanPane";
import { HomeScreen } from "./home/HomeScreen";
import { savedHome } from "./home/saved";
import { BOARD_SUN_SCALE } from "./home/widgets";
import { LcarsScreen, useDisplayScale } from "./kit";
import { LCARS_THEMES, askedFrames, type LcarsTheme } from "./kit";
import { LcarsMapContext, type LcarsMap } from "./LiveMap";
import { LcarsSampleContext } from "./sample";
import { useTvCast } from "./TvCast";
import { TvInputKeys } from "./TvInputKeys";
import { usePartAlone } from "./usePartAlone";
import { TrailerScreen, type TrailerScreenProps } from "./TrailerScreens";

interface DashboardConfig {
  dashboard?: string;
  location_name?: string;
  location_sub?: string;
  /** Whether this dashboard ever has a trip plan (the itinerary feed). */
  trip_plan?: boolean;
}

/** What a deployment's own LCARS screen is given. */
export interface OwnScreenProps {
  theme: LcarsTheme;
  /** The display the browser is on: 1 is the main one. */
  display: number;
}
/** The screens a deployment brings, by its dashboard's name. */
const OWN: Record<string, ComponentType<OwnScreenProps>> = Object.assign(
  Object.create(null), // no inherited names: a screen is asked for by address
  ...Object.values(
    import.meta.glob<Record<string, ComponentType<OwnScreenProps>>>("../deployment/*.lcars.tsx", { eager: true, import: "screens" }),
  ),
);

/** How long to wait for the server to say which dashboard it is. */
const CONFIG_WAIT_MS = 2500;

/** Rows the travel screen's right-hand column has for its two frames, at
 *  the row height the rest of the screen is drawn to (3.77vh). */
const TRAVEL_STACK_ROWS = 13;
/** Rows the plan has when it is given that whole column (its `View` key):
 *  as many as the column holds at that row height. */
const TRAVEL_PLAN_OPEN_ROWS = rowsWithin(columnHeight(1), 3.77, 1);
/** The map's share of the second display's height, under the plan: at 4K
 *  its frame is about as tall as it is wide (the column is 77.4vh of the
 *  scale wide: kit.tsx, the columns of "board"). */
const BOARD_MAP_SHARE = 0.38;
/** The least and the most a row of the plan beside the photo board is
 *  tall, in vh of its scale: a booking's name and notes take two of the
 *  least (the kit's plan line), a day too full for
 *  those folds (LcarsPlanPane), and a quiet day is not stretched much past
 *  the most to fill the height. */
const BOARD_PLAN_M = [4.2, 9];

/** The second display: the photo board, and beside it the day's plan over
 *  the map, whose curve is the screen's bottom right corner. With no trip
 *  plan to show (`plan`) the weather has the plan's place. */
function SecondDisplay({ theme, plan }: { theme: LcarsTheme; plan: boolean }) {
  const scale = useDisplayScale();
  const board = useBoardState();
  const mapHeight = (BOARD_MAP_SHARE * 100) / scale;
  const planHeight = columnHeight(2, scale) - mapHeight;
  // The plan's two clusters of rows (the park, the schedule): one break
  const [most, fewest] = BOARD_PLAN_M.map((m) => rowsWithin(planHeight, m, 1));
  const planRows = Math.max(fewest, Math.min(most, usePlanRoomyRows()));
  const weatherRows = Math.min(most, ENVIRONMENT_DEMAND.max);
  // &frames=: back to back (the board's arm beside the column's), or every
  // arm on the left. Either way the column's arms stand between the photos
  // and the column, and the thin line there is not drawn
  const frames = askedFrames();
  const columnArm = frames ? "left" : "right";
  return (
    <LcarsScreen theme={theme} cols="board" frames={frames} scale={scale}>
      <LcarsBoardPane board={board} arm={frames === "spine" ? "right" : "left"} />
      <LcarsStack heights={[planHeight, mapHeight]}>
        {plan ? (
          <LcarsPlanPane arm={columnArm} shade="b" rows={planRows} touch={false} roomy />
        ) : (
          <LcarsEnvironmentPane arm={columnArm} armWidth={SIDE_ARM} layout="wide" shade="b" rows={weatherRows} sun={scale <= BOARD_SUN_SCALE} />
        )}
        <LcarsBoardMapPane board={board} arm={columnArm} />
      </LcarsStack>
    </LcarsScreen>
  );
}

/** The layout state that asked for the screen (looks/index.ts); none under
 *  /?mock=lcars. */
type Showing = Pick<TrailerScreenProps, "state" | "turns" | "onShow">;

export function LcarsMock({
  display = 1,
  theme,
  map,
  ...showing
}: {
  display?: number;
  theme?: LcarsTheme;
  map?: LcarsMap;
} & Showing) {
  return (
    <LcarsMapContext.Provider value={map}>
      <Screen display={display} theme={theme} showing={showing} />
    </LcarsMapContext.Provider>
  );
}

function Screen({ display, theme: set, showing }: { display: number; theme?: LcarsTheme; showing: Showing }) {
  const params = new URLSearchParams(window.location.search);
  // The colours: the address's theme=, else the layout's (theme.lcars)
  const asked = params.get("theme") ?? set;
  const theme: LcarsTheme = LCARS_THEMES.find(name => name === asked) ?? "ziggy";
  const config = useFeed<DashboardConfig>("config");
  const [waited, setWaited] = useState(false);
  useEffect(() => {
    const timer = window.setTimeout(() => setWaited(true), CONFIG_WAIT_MS);
    return () => window.clearTimeout(timer);
  }, []);

  // Travel: the weather and the plan share one column's rows by what each
  // needs now (the kit's allocateRows)
  const [envRows, planRows] = allocateRows(TRAVEL_STACK_ROWS, [ENVIRONMENT_DEMAND, usePlanDemand()]);

  // The TVs the second display is cast to: a key, and the list it opens
  const cast = useTvCast(PHOTO_ROWS);

  // Travel: a plan too full for its frame can be given the whole column
  // (its `View` key, lcars/LcarsPlanPane). `Close` puts the weather back,
  // and so does a minute without a touch
  const plan = usePartAlone();
  const planOpen = plan.alone !== undefined;
  const planView = useMemo(() => ({ open: planOpen, onOpen: () => plan.onOpen("plan"), onClose: plan.onClose }), [planOpen, plan.onOpen, plan.onClose]);

  // The screen follows the dashboard the server is; &dash= overrides it.
  // With no server in reach it is the Airstream's, on sample data.
  const dash = params.get("dash") ?? config?.dashboard ?? (waited ? "airstream" : null);
  if (!dash) return <LcarsScreen theme={theme}>{null}</LcarsScreen>;

  // &home=described: the same screen from its saved description, where the
  // deployment has one (home/HomeScreen). No box asks for it
  if (params.get("home") === "described") {
    const { state, turns, onShow } = showing;
    const home = savedHome(dash, display, state ?? params.get("state") ?? undefined, currentFormFactor() === "portrait");
    // Only being looked at, a trailer's screen shows samples (TrailerScreens), and no other's
    const samples = state === undefined && display === 1 && dash !== "travel" && dash !== "camera-wall" && !OWN[dash];
    if (home)
      return (
        <LcarsSampleContext.Provider value={samples}>
          <HomeScreen key={home.ask} doc={home} dashboard={dash} theme={theme} display={display} turns={turns} onShow={onShow} />
        </LcarsSampleContext.Provider>
      );
  }

  const Own = OWN[dash];
  if (Own) return <Own theme={theme} display={display} />;

  // A second display has the photo board, the day's plan (or the weather)
  // and the map, whichever dashboard it is
  if (display > 1) return <SecondDisplay theme={theme} plan={config?.trip_plan !== false} />;

  if (dash === "camera-wall") return <LcarsCameraWall theme={theme} />;

  if (dash === "travel") {
    // The title is where the family is staying; the weather frame carries
    // the wider place.
    const title = config?.location_sub || config?.location_name || "Travel";
    const place = config?.location_sub ? config.location_name : undefined;
    // Each half's arm is on the screen's outer side, so the two halves
    // bracket the screen. The title is set into the left frame's top bar,
    // after its corner; the clock into the right one's, before its corner.
    // &photo=right puts the photo on the right, as the travel dashboard's
    // own layout has it.
    const photoRight = params.get("photo") === "right";
    // Back to back (the photo on the left): the photo's arm and the stack's
    // stand together in the middle. &frames=hand gives the stack its arm on
    // the left and leaves the photo's; &frames=face puts each arm at the
    // screen's outer side. The title and the clock keep the two ends of the
    // top rail: where that end is a corner they have a run of bar between,
    // and where it is the bar's open end, a cap.
    const frames = photoRight ? undefined : askedFrames();
    const lead = (
      <>
        <Seg width={frames === "spine" ? RAIL_CAP : RAIL_LEAD} />
        <RailTitle>{title}</RailTitle>
      </>
    );
    const end = (
      <>
        <RailClock />
        <Seg width={frames ? RAIL_CAP : RAIL_END} />
      </>
    );
    const photo = (
      <LcarsPhotoPane
        arm={photoRight || frames === "spine" ? "right" : "left"}
        railLead={photoRight ? undefined : lead}
        railEnd={photoRight ? end : undefined}
        // The TV shows more of what this frame does: places nearby
        foot={
          photoRight ? undefined : (
            <>
              <TvInputKeys />
              {cast.bar}
            </>
          )
        }
        list={photoRight ? null : cast.list}
      />
    );
    // The plan has two clusters of rows (the park, the schedule), so one break
    const stackArm = photoRight || frames ? "left" : "right";
    const stack = planOpen ? (
      // The plan alone: its top bar is then the screen's top rail
      <LcarsStack frames={[{ n: TRAVEL_PLAN_OPEN_ROWS, k: 1 }]}>
        <LcarsPlanPane
          arm={stackArm}
          shade="a"
          rows={TRAVEL_PLAN_OPEN_ROWS}
          roomy
          view={planView}
          railLead={photoRight ? lead : undefined}
          railEnd={photoRight ? undefined : end}
        />
      </LcarsStack>
    ) : (
      <LcarsStack
        frames={[
          { n: envRows, k: 0 },
          { n: planRows, k: 1 },
        ]}
      >
        <LcarsEnvironmentPane
          arm={stackArm}
          // As wide as every other arm on the travel screens
          armWidth={SIDE_ARM}
          layout="wide"
          rows={envRows}
          shade="b"
          place={place}
          railLead={photoRight ? lead : undefined}
          railEnd={photoRight ? undefined : end}
        />
        <LcarsPlanPane arm={stackArm} shade="a" rows={planRows} view={planView} />
      </LcarsStack>
    );
    return (
      <LcarsScreen theme={theme} cols={photoRight ? "travel-r" : "travel"} frames={frames}>
        {photoRight ? stack : photo}
        {photoRight ? photo : stack}
      </LcarsScreen>
    );
  }

  return <TrailerScreen name={dash} theme={theme} {...showing} />;
}
