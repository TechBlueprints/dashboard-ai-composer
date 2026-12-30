/**
 * A dashboard's home screen from its saved description (saved.ts): the
 * description says which frames there are, in which columns, how wide each is
 * and which feed each shows; the kit works out the rows by what the frames
 * hold now (setOut) and draws them (ComposedScreen). No model has a part in
 * it: a person wrote the description.
 *
 * Drawn only under &home=described (LcarsMock.tsx); every dashboard's own
 * screen is still the one written out there.
 */

import { Component, useEffect, useMemo, useState, type ReactNode } from "react";
import { ComposedScreen, NotDrawn, follow, setOut, sizeOf, type SetScreen, type WidgetUse } from "lcars-ai-composer";
import { feedStore } from "../../lib/feedStore";
import { nowDate } from "../clock";
import { kitTheme, useAudit, useDisplayScale, type LcarsTheme } from "../kit";
import { useNow } from "../LcarsPlanPane";
import { usePartAlone } from "../usePartAlone";
import type { HomeDoc } from "./saved";
import { HomeSettings, SharedBoard, type HomeSetting } from "./widgets";

/** A frame that cannot draw what it was given says so in its own place. */
class Guard extends Component<{ name: string; children: ReactNode }, { why: string | null }> {
  state = { why: null as string | null };
  static getDerivedStateFromError(error: unknown) {
    return { why: String(error) };
  }
  render() {
    return this.state.why === null ? this.props.children : <NotDrawn name={this.props.name} why={this.state.why} />;
  }
}

/** Counts the times any feed brought something new. */
function useFeedsChanged(): number {
  const [n, setN] = useState(0);
  useEffect(() => feedStore.subscribeAll(() => setN((was) => was + 1)), []);
  return n;
}

function useWindow(): [number, number] {
  const [size, setSize] = useState<[number, number]>([window.innerWidth, window.innerHeight]);
  useEffect(() => {
    const look = () => setSize([window.innerWidth, window.innerHeight]);
    window.addEventListener("resize", look);
    return () => window.removeEventListener("resize", look);
  }, []);
  return size;
}

/** The feeds a description points at: each by its name, and `here`: where
 *  the dashboard is, as a title and the place round it say it, the name of
 *  the place it stopped at, and its own name. */
function feedsNow(dashboard: string): Record<string, unknown> {
  const config = (feedStore.get("config")?.data ?? {}) as { location_name?: string; location_sub?: string };
  const stop = (feedStore.get("nearby-place")?.data as { place?: { name?: string } } | undefined)?.place?.name;
  const here = {
    title: config.location_sub || config.location_name || "Travel",
    name: dashboard.charAt(0).toUpperCase() + dashboard.slice(1).replace(/-/g, " "),
    stop: stop ?? "Nearby",
    wider: (config.location_sub && config.location_name) || "",
  };
  return new Proxy({ here } as Record<string, unknown>, {
    get: (own, name) => (typeof name !== "string" ? undefined : name in own ? own[name] : feedStore.get(name)?.data),
    has: (own, name) => typeof name === "string" && (name in own || !!feedStore.get(name)),
  });
}

const usesOf = (set: SetScreen): WidgetUse[] => set.columns.flatMap((c) => c.frames.flatMap((f) => f.widgets));

export function HomeScreen({ doc, dashboard, theme, display, turns, onShow }: { doc: HomeDoc; dashboard: string; theme: LcarsTheme } & Omit<HomeSetting, "scale">) {
  useAudit(theme);
  const changed = useFeedsChanged();
  const now = useNow();
  const [w, h] = useWindow();
  const far = useDisplayScale();
  const usual = display > 1 || doc.far ? far : 1;
  const scale = doc.scale === "width" ? (usual * w) / h : (doc.scale ?? usual);
  const size = useMemo(() => sizeOf(w, h, scale), [w, h, scale]);
  // A part shown alone, where the display is touched
  const { alone, onOpen, onClose } = usePartAlone();
  const touch = doc.touch === true && display === 1;
  const screen = useMemo(
    () => setOut(follow(doc.set, feedsNow(dashboard)), size, { alone }),
    // The feeds and the time are read as it is worked out
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [doc, dashboard, size, alone, changed, now],
  );
  const setting = useMemo<HomeSetting>(() => ({ display, scale, turns, onShow }), [display, scale, turns, onShow]);
  const cols = display > 1 ? "board" : doc.set.columns.length === 1 ? "whole" : "travel";
  const drawn = (
    // Takes no room: it names the screen for the dashboard's own styles
    // (own.css), those of a display across a room among them
    <div className={`dash-lcars cols-${cols} frames-spine`} style={{ display: "contents" }}>
      <ComposedScreen
        screen={screen}
        theme={kitTheme(theme)}
        scale={scale}
        size={size}
        clock={nowDate}
        guard={Guard}
        paired={false}
        onOpen={touch ? (frame) => onOpen(frame.id) : undefined}
        onClose={alone === undefined ? undefined : onClose}
      />
    </div>
  );
  // The board and its map show the same cards
  const board = usesOf(doc.set).find((use) => use.widget === "photo-board")?.data;
  return (
    <HomeSettings value={setting}>
      {board ? <SharedBoard feeds={{ photos: String(board.photos), places: String(board.places) }}>{drawn}</SharedBoard> : drawn}
    </HomeSettings>
  );
}
