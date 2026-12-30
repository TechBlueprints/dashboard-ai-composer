/**
 * The dashboard's side of the LCARS kit.
 *
 * The frames, blocks, widgets and themes are the kit's (the package
 * `lcars-ai-composer`, github.com/TechBlueprints/lcars-ai-composer). What
 * is here is what only a dashboard has: a feed behind a lamp, behind a
 * Refresh key and behind a word on its age, the address's &theme= and
 * &frames=, and the key that opens a part with more room. The dashboard's
 * own screens import these beside the kit's parts.
 */

import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import {
  Caption,
  KeySeg,
  displayScale as kitDisplayScale,
  installAudit,
  Lamp as KitLamp,
  LcarsScreen as KitScreen,
  Pill,
  readRules,
  RefreshSeg as KitRefreshSeg,
  stateFor,
  type StateName,
  type Subject,
} from "lcars-ai-composer";
import "lcars-ai-composer/lcars.css";
import "lcars-ai-composer/themes/ziggy.css";
import "lcars-ai-composer/themes/ziggy.own.css";
import "lcars-ai-composer/themes/slate.css";
import "lcars-ai-composer/themes/slate.alerts.css";
import "lcars-ai-composer/themes/amber.css";
import "lcars-ai-composer/themes/amber.own.css";
import "lcars-ai-composer/themes/amber.alerts.css";
import "lcars-ai-composer/themes/ice.css";
import "lcars-ai-composer/themes/ice.own.css";
import "lcars-ai-composer/themes/ice.alerts.css";
import "lcars-ai-composer/themes/violet.css";
import "lcars-ai-composer/themes/violet.own.css";
import "@fontsource-variable/antonio";
import { staleWords } from "../lib/feedAge";
import { useFeedEnvelope, useOldData } from "../lib/useFeed";
import { nowDate } from "./clock";
import { LCARS_THEMES, type LcarsTheme } from "./themes";
import "./own.css";

export { LCARS_THEMES, type LcarsTheme };

/** A state, in the kit's words or the older ones ("caution", "alert"). */
export type Tone = StateName;
/** What a piece is about. */
export type Signal = Subject;

/** The class a state is drawn with. */
export const toneClass = (tone: Tone) => `t-${stateFor(tone)}`;

/** The kit's name for each of the dashboard's themes: the grey look is
 *  "picard" in an address and a layout, and "slate" in the kit. */
const KIT_THEME: Record<LcarsTheme, string> = { ziggy: "ziggy", picard: "slate", amber: "amber", ice: "ice", violet: "violet" };
export const kitTheme = (theme: LcarsTheme) => KIT_THEME[theme];

/** A lamp for a feed: off with no data, and with data too old to be shown as
 *  now; lit for 90 s after the feed delivers a reading; otherwise on. */
export function Lamp({ feed, signal, width }: { feed: string; signal: Signal; width?: string }) {
  const envelope = useFeedEnvelope(feed);
  const old = useOldData(feed);
  const read = envelope?.source?.read ?? envelope?.updated;
  const delivered = !envelope || old ? null : read ? new Date(String(read)) : undefined;
  return <KitLamp about={signal} delivered={delivered} width={width} />;
}

/** The smallest a name is drawn on one line of a bar, as a share of a
 *  caption's size; under it the name takes two lines. */
const ONE_LINE_AT_LEAST = 72;
const TWO_LINES_AT_LEAST = 48;

/** A name from data, set inside a bar: where its block has too little room
 *  it is drawn smaller, then on two lines. Never cut. */
export function FitCaption({ children }: { children: ReactNode }) {
  const ref = useRef<HTMLSpanElement>(null);
  useLayoutEffect(() => {
    const words = ref.current;
    const cap = words?.parentElement;
    const block = words?.closest<HTMLElement>(".lc-seg");
    if (!words || !cap || !block) return;
    const range = document.createRange();
    range.selectNodeContents(words);
    /** Whether the name stands out of its block: the caption with its own margins, and the words in it. All
     *  three are measured as drawn, so a screen drawn larger or smaller than its own units changes nothing. */
    const over = () => {
      const [drawn, held, box] = [range.getBoundingClientRect(), cap.getBoundingClientRect(), block.getBoundingClientRect()];
      // In parts of a pixel: a block cuts what stands a hair out of it
      if (held.left < box.left - 0.02 || held.right > box.right + 0.02) return true;
      if (drawn.left < held.left - 0.02 || drawn.right > held.right + 0.02) return true;
      // One line is as high as the bar's own captions. Two are held to the bar by their lines' height
      if (!cap.classList.contains("lc-cap-two")) return false;
      return held.top < box.top - 0.02 || held.bottom > box.bottom + 0.02;
    };
    const fit = () => {
      cap.style.fontSize = "";
      cap.classList.remove("lc-cap-two");
      // The caption's own size is set, so that a line is as high as its letters ask
      const usual = parseFloat(getComputedStyle(cap).fontSize);
      const at = (share: number) => (cap.style.fontSize = `${((usual * share) / 100).toFixed(2)}px`);
      for (let share = 96; over() && share >= ONE_LINE_AT_LEAST; share -= 4) at(share);
      if (!over()) return;
      cap.classList.add("lc-cap-two");
      for (let share = ONE_LINE_AT_LEAST; share >= TWO_LINES_AT_LEAST; share -= 4) {
        at(share);
        if (!over()) return;
      }
    };
    fit();
    void document.fonts.ready.then(fit);
    const seen = new ResizeObserver(fit);
    seen.observe(block);
    return () => seen.disconnect();
  }, [children]);
  return (
    <Caption>
      <span ref={ref}>{children}</span>
    </Caption>
  );
}

/** A warning, in a segment of a frame's bar, that what the frame shows is not
 *  from now, and since when; nothing while it is good (lib/feedAge.ts). The
 *  owner, 2026-12-25: "it should say it's stale somewhere as a warning". */
export function Stale({ feed }: { feed: string }) {
  const old = useOldData(feed);
  return (
    old && (
      <Caption>
        <Pill state="concern">{staleWords(old, new Date())}</Pill>
      </Caption>
    )
  );
}

/** A bar segment that asks the server to read a feed's source again. */
export function RefreshSeg({ feed }: { feed: string }) {
  return (
    <KitRefreshSeg
      onRefresh={() =>
        fetch(`/api/refresh?feed=${encodeURIComponent(feed)}`, {
          method: "POST",
          headers: { "X-Dashboard-Action": "refresh" },
        }).then((r) => r.ok)
      }
    />
  );
}


/** A bar segment that shows a part alone with more room (`View`), and
 *  puts the screen back (`Close`). The owner, 2026-12-26, of parts with
 *  more in them than their place can show: "the ones too dense, it would
 *  be good if they were clickable to see". */
export function ViewSeg({ open, onPress }: { open: boolean; onPress: () => void }) {
  return <KeySeg onPress={onPress}>{open ? "Close" : "View"}</KeySeg>;
}

/** How two frames side by side stand, as the address asks (&frames=):
 *  back to back unless it says "hand" (every arm on the left) or "face"
 *  (each as its pane was written). */
export const LCARS_FRAMES = ["spine", "hand"] as const;
export type LcarsFrames = (typeof LCARS_FRAMES)[number];
export function askedFrames(): LcarsFrames | undefined {
  const asked = new URLSearchParams(window.location.search).get("frames");
  if (asked === "face") return undefined;
  return LCARS_FRAMES.find((name) => name === asked) ?? "spine";
}

/** How much smaller a display far from its reader draws: the kit's
 *  reckoning, unless the address gives one (&scale=). */
export function displayScale(): number {
  const asked = Number(new URLSearchParams(window.location.search).get("scale"));
  if (asked > 0) return Math.max(0.25, Math.min(1.5, asked));
  return kitDisplayScale();
}
export function useDisplayScale(): number {
  const [scale, setScale] = useState(displayScale);
  useEffect(() => {
    const look = () => setScale(displayScale());
    window.addEventListener("resize", look);
    return () => window.removeEventListener("resize", look);
  }, []);
  return scale;
}

/** The columns of each of the dashboard's screens: the Airstream's three
 *  frames, the travel kiosk's photo and stack, a message, the television's
 *  board and its column, the camera wall's pictures and weather. */
const COLUMNS = {
  air: [1.1, 0.95, 1.1],
  travel: [3, 2],
  "travel-r": [2, 3],
  whole: [1],
  board: ["minmax(0, 1fr)", "min(77.4vh, 26%)"],
  cameras: ["minmax(0, 1fr)", "54vh"],
} as const;

/** Each theme's rules, fetched when its screen is drawn. */
const RULES: Record<string, () => Promise<{ default: unknown }>> = {
  ziggy: () => import("lcars-ai-composer/themes/ziggy.rules.json"),
  slate: () => import("lcars-ai-composer/themes/slate.rules.json"),
  amber: () => import("lcars-ai-composer/themes/amber.rules.json"),
  ice: () => import("lcars-ai-composer/themes/ice.rules.json"),
  violet: () => import("lcars-ai-composer/themes/violet.rules.json"),
};

export const themeRules = (theme: LcarsTheme) => RULES[kitTheme(theme)]().then((rules) => readRules(rules.default));

/** The check of the drawn screen against the theme's rules: lcarsAudit() in
 *  the console, and in a development build as the screen changes. */
export function useAudit(theme: LcarsTheme) {
  useEffect(() => {
    let undo = () => {};
    let live = true;
    themeRules(theme).then((rules) => {
      if (live) undo = installAudit(rules, { watch: import.meta.env.DEV });
    });
    return () => {
      live = false;
      undo();
    };
  }, [theme]);
}

/** One of the dashboard's screens: the kit's screen in the theme the
 *  dashboard names, at the hour the address holds the clock at (&at=),
 *  with the dashboard's own columns. The wrapper takes no room: it only
 *  names the screen for the dashboard's own styles (own.css). */
export function LcarsScreen({
  theme = "ziggy",
  cols = "air",
  frames,
  scale,
  children,
}: {
  theme?: LcarsTheme;
  cols?: keyof typeof COLUMNS;
  frames?: LcarsFrames;
  scale?: number;
  children: ReactNode;
}) {
  useAudit(theme);
  return (
    <div className={`dash-lcars cols-${cols}${frames ? ` frames-${frames}` : ""}`} style={{ display: "contents" }}>
      <KitScreen theme={kitTheme(theme)} columns={[...COLUMNS[cols]]} scale={scale} clock={nowDate}>
        {children}
      </KitScreen>
    </div>
  );
}
