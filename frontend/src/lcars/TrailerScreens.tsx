/**
 * The trailer's screens (rules: the kit's rules/frames.md). Which one is drawn
 * is the layout state's name:
 *
 *  - "driving": under way. A map that follows the trailer over its stores,
 *    beside the speed over the weather, whose gusts matter most then. It is
 *    chosen by the motion feed (the state's `when`).
 *  - "nearby": parked, what is around. A place's picture, beside the map of
 *    the places over the ways out to the internet.
 *  - any other name: parked, the trailer itself, modelled on the EPS power
 *    screen in the season 3 credits. Its stores and its power back to back
 *    on a shared spine, then the weather.
 *
 * The two parked ones take turns by the layout's `dwellSeconds`; a swipe
 * changes them too, and each has a key for the other in a bottom bar.
 *
 * Landscape is made of columns that stand back to back. Portrait is the same
 * frames in one column, every arm on the left, drawn smaller: a tall screen
 * is as wide as the wide one is high, and its letters are then as large.
 */

import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import {
  columnHeight,
  KeySeg,
  LcarsStack,
  RAIL_CAP,
  RAIL_LEAD,
  RailClock,
  RailTitle,
  Seg,
  SIDE_ARM,
  stackHeights,
} from "lcars-ai-composer";
import { currentFormFactor } from "../lib/formFactor";
import { useFeed } from "../lib/useFeed";
import { LcarsScreen, type LcarsTheme } from "./kit";
import { LcarsEnvironmentPane } from "./LcarsEnvironmentPane";
import { LcarsHereMapPane } from "./LcarsHereMapPane";
import { LcarsMotionPane } from "./LcarsMotionPane";
import { LcarsNetworkPane } from "./LcarsNetworkPane";
import { LcarsPhotoPane } from "./LcarsPhotoPane";
import { DISTRIBUTION_ROWS, LcarsDistributionPane, LcarsStoresPane, STORES_FLAT } from "./LcarsPowerFrames";
import { LcarsPowerPane } from "./LcarsPowerPane";
import { LcarsSampleContext } from "./sample";

const UNDER_WAY = "Under way";
/** The weather's rows on a tall screen: the fewest with the wind among them.
 *  It is given the height of one more, for its large lines. */
const WEATHER_ROWS = 5;
const WEATHER = { n: WEATHER_ROWS + 1, k: 0 };

/** Heights in vh for a column of frames, each with `n` rows in `k + 1`
 *  clusters, so that every row in the column is as tall as the others. The
 *  kit's stackHeights does it for a column as tall as the display; a tall
 *  screen is drawn smaller, and its rows share the room that gives. */
function heightsOf(frames: { n: number; k: number }[], scale: number): number[] {
  const rows = frames.reduce((sum, { n }) => sum + n, 0);
  const more = columnHeight(frames.length, scale) - columnHeight(frames.length);
  return stackHeights(frames).map((height, i) => height + (more * frames[i].n) / rows);
}

/** Which way up the display stands, and its width over its height. */
function useShape(): { portrait: boolean; ratio: number } {
  const look = () => ({ portrait: currentFormFactor() === "portrait", ratio: window.innerWidth / window.innerHeight });
  const [shape, setShape] = useState(look);
  useEffect(() => {
    const turned = () => setShape(look());
    window.addEventListener("resize", turned);
    return () => window.removeEventListener("resize", turned);
  }, []);
  return shape;
}

/** Whether a bar has too little room: it runs over its end, or the words of
 *  one of its blocks stand out of the block, to either side. */
function overfull(bar: HTMLElement): boolean {
  if (bar.scrollWidth > bar.clientWidth) return true;
  return [...bar.querySelectorAll<HTMLElement>(".lc-seg .lc-cap")].some((cap) => {
    const block = cap.closest(".lc-seg")!.getBoundingClientRect();
    const range = document.createRange();
    range.selectNodeContents(cap);
    const words = range.getBoundingClientRect();
    return words.width > 0 && (words.left < block.left || words.right > block.right);
  });
}

/** A screen's title, which may come from data (a camp's name): drawn smaller where
 *  its bar has too little room for all of it and for the words beside it,
 *  never cut. */
function FitTitle({ children }: { children: string }) {
  const words = useRef<HTMLSpanElement>(null);
  useLayoutEffect(() => {
    const el = words.current;
    const bar = el?.closest<HTMLElement>(".lc-bar");
    if (!el || !bar) return;
    const fit = () => {
      el.style.fontSize = "";
      for (let share = 0.96; overfull(bar) && share > 0.4; share -= 0.04) el.style.fontSize = `${share}em`;
    };
    fit();
    void document.fonts.ready.then(fit);
    const seen = new ResizeObserver(fit);
    seen.observe(bar);
    // And the title's block: another theme, set while the screen stands,
    // changes the title's size and not the bar's
    const block = el.closest(".lc-rail-title");
    if (block) seen.observe(block);
    return () => seen.disconnect();
  }, [children]);
  return (
    <RailTitle>
      <span ref={words}>{children}</span>
    </RailTitle>
  );
}

export interface TrailerScreenProps {
  /** The dashboard's name ([dashboard] name), which heads the screens of the trailer itself. */
  name: string;
  theme: LcarsTheme;
  /** The layout state showing, those that take turns with it, and the way to
   *  show another (looks/index.ts). No state: the screen is only being looked
   *  at, and a feed that is missing shows its sample. */
  state?: string;
  turns?: readonly string[];
  onShow?: (state: string) => void;
}

export function TrailerScreen({ name, theme, state, turns, onShow }: TrailerScreenProps) {
  const { portrait, ratio } = useShape();
  const asked = state ?? new URLSearchParams(window.location.search).get("state") ?? "";
  const stop = useFeed<{ place?: { name?: string } }>("nearby-place")?.place?.name;
  const title = name.charAt(0).toUpperCase() + name.slice(1).replace(/-/g, " ");

  const scale = portrait ? ratio : 1;
  const arm = portrait ? "left" : "right";
  const lead = (title: ReactNode) => (
    <>
      <Seg width={arm === "left" ? RAIL_LEAD : RAIL_CAP} />
      {title}
    </>
  );
  const clock = (
    <>
      <RailClock />
      <Seg width={RAIL_CAP} />
    </>
  );
  /** A key in a bottom bar for the other parked screen, where there is one. */
  const key = (other: string, words: string) => turns?.includes(other) && onShow && <KeySeg onPress={() => onShow(other)}>{words}</KeySeg>;

  const weather = (rows: number, shade: "a" | "b") => <LcarsEnvironmentPane arm="left" armWidth={SIDE_ARM} layout="wide" rows={rows} shade={shade} />;

  let screen: ReactNode;
  if (asked === "driving") {
    const title = lead(<FitTitle>{UNDER_WAY}</FitTitle>);
    if (portrait) {
      const heights = heightsOf([{ n: 5, k: 1 }, { n: 6, k: 0 }, STORES_FLAT, WEATHER], scale);
      screen = (
        <LcarsStack heights={heights}>
          <LcarsMotionPane arm="left" shade="a" rows={5} railLead={title} railEnd={clock} />
          <LcarsHereMapPane follow arm="left" scale={scale} />
          <LcarsStoresPane arm="left" />
          {weather(WEATHER_ROWS, "a")}
        </LcarsStack>
      );
    } else {
      const heights = heightsOf([{ n: 6, k: 1 }, STORES_FLAT], scale);
      screen = (
        <>
          <LcarsStack heights={heights}>
            <LcarsHereMapPane follow arm="right" railLead={title} />
            <LcarsStoresPane arm="right" />
          </LcarsStack>
          <LcarsStack heights={heights}>
            <LcarsMotionPane arm="left" shade="a" railEnd={clock} />
            {weather(STORES_FLAT.n, "b")}
          </LcarsStack>
        </>
      );
    }
  } else if (asked === "nearby") {
    const photo = (
      <LcarsPhotoPane
        arm={arm}
        rows={portrait ? 12 : undefined}
        railLead={lead(<FitTitle>{stop ?? "Nearby"}</FitTitle>)}
        railEnd={portrait ? clock : undefined}
        foot={key("overview", title)}
      />
    );
    if (portrait) {
      screen = (
        <LcarsStack heights={heightsOf([{ n: 12, k: 0 }, { n: 8, k: 0 }, { n: 6, k: 0 }], scale)}>
          {photo}
          <LcarsHereMapPane arm="left" scale={scale} />
          <LcarsNetworkPane arm="left" rows={6} columns={2} />
        </LcarsStack>
      );
    } else {
      screen = (
        <>
          {photo}
          <LcarsStack heights={heightsOf([{ n: 7, k: 0 }, { n: 7, k: 0 }], scale)}>
            <LcarsHereMapPane arm="left" railEnd={clock} />
            <LcarsNetworkPane arm="left" rows={7} />
          </LcarsStack>
        </>
      );
    }
  } else if (portrait) {
    screen = (
      <LcarsStack heights={heightsOf([{ n: 8, k: 0 }, DISTRIBUTION_ROWS, WEATHER], scale)}>
        <LcarsStoresPane arm="left" shade="a" rows={8} railLead={lead(<FitTitle>{title}</FitTitle>)} railEnd={clock} foot={key("nearby", "Nearby")} />
        <LcarsDistributionPane arm="left" shade="b" />
        {weather(WEATHER_ROWS, "a")}
      </LcarsStack>
    );
  } else {
    screen = (
      <>
        <LcarsPowerPane
          railLead={
            <>
              <Seg width="5vh" />
              <FitTitle>{title}</FitTitle>
            </>
          }
          foot={key("nearby", "Nearby")}
        />
        <LcarsEnvironmentPane railEnd={<RailClock />} />
      </>
    );
  }

  const home = asked !== "driving" && asked !== "nearby";
  return (
    <LcarsSampleContext.Provider value={state === undefined}>
      <LcarsScreen theme={theme} cols={portrait ? "whole" : home ? "air" : "travel"} frames={portrait || home ? undefined : "spine"} scale={scale === 1 ? undefined : scale}>
        {screen}
      </LcarsScreen>
    </LcarsSampleContext.Provider>
  );
}
