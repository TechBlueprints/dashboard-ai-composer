/**
 * A screen a model composed, from its brief: a description that points into the
 * view the server keeps up to date (lib/askedScreen.ts), so its figures follow
 * their feeds and no model is asked again. The kit places its frames anew
 * for each display and each change.
 */

import { Component, useEffect, useMemo, useState, type ReactNode } from "react";
import { arrange, ComposedScreen, follow, NotDrawn, sizeOf, type Brief } from "lcars-ai-composer";
import { useNightMode } from "../../lib/theme";
import { useFeed } from "../../lib/useFeed";
import type { LookAskedProps } from "../../looks";
import { nowDate } from "../clock";
import { kitTheme, LCARS_THEMES, useAudit, useDisplayScale, type LcarsTheme } from "../kit";
import { crisesIn, withCrises, type Alerts } from "./crisis";

/** A widget that cannot draw what it was given says so in its own place. */
class Guard extends Component<{ name: string; children: ReactNode }, { why: string | null }> {
  state = { why: null as string | null };
  static getDerivedStateFromError(error: unknown) {
    return { why: String(error) };
  }
  render() {
    return this.state.why === null ? this.props.children : <NotDrawn name={this.props.name} why={this.state.why} />;
  }
}

export interface Placing {
  w: number;
  h: number;
  scale: number;
}

/** The display's size, and how large it is drawn: a second display smaller,
 *  and an upright one as much smaller as it is narrower than high. */
export function usePlacing(display: number): Placing {
  const far = useDisplayScale();
  const [[w, h], setSize] = useState([window.innerWidth, window.innerHeight]);
  useEffect(() => {
    const look = () => setSize([window.innerWidth, window.innerHeight]);
    window.addEventListener("resize", look);
    return () => window.removeEventListener("resize", look);
  }, []);
  const scale = Math.min(display > 1 ? far : 1, w / h);
  return useMemo(() => ({ w, h, scale }), [w, h, scale]);
}

export const placed = (brief: Brief, feeds: Record<string, unknown>, { w, h, scale }: Placing) => arrange(follow(brief, feeds), sizeOf(w, h, scale));

/** The colours the address asks for, else the layout's, else the first. */
export function askedTheme(theme?: string): LcarsTheme {
  const wanted = new URLSearchParams(window.location.search).get("theme");
  return LCARS_THEMES.find((name) => name === wanted) ?? LCARS_THEMES.find((name) => name === theme) ?? LCARS_THEMES[0];
}

/** `onClose`: the first frame's arm has a key that ends it. */
export function BriefScreen({ brief, feeds, placing, theme, onClose }: { brief: Brief; feeds: Record<string, unknown>; placing: Placing; theme: LcarsTheme; onClose?: () => void }) {
  const { screen, larger } = useMemo(() => placed(brief, feeds, placing), [brief, feeds, placing]);
  const size = sizeOf(placing.w, placing.h, placing.scale * larger);
  return <ComposedScreen key={larger} screen={screen} theme={kitTheme(theme)} scale={placing.scale * larger} size={size} clock={nowDate} guard={Guard} onClose={onClose} />;
}

const NOTHING = {};

export function AskedScreen({ asked, display, theme, night, onClose }: LookAskedProps) {
  const brief = asked.brief as Brief;
  const feeds = asked.feeds ?? NOTHING;
  useNightMode(night ?? "auto");
  const colours = askedTheme(theme);
  useAudit(colours);
  const placing = usePlacing(display);
  const crises = crisesIn(useFeed<Alerts>("alerts")).join("\n");
  const shown = useMemo(() => withCrises(brief, crises ? crises.split("\n") : []), [brief, crises]);
  return <BriefScreen brief={shown} feeds={feeds} placing={placing} theme={colours} onClose={onClose} />;
}
