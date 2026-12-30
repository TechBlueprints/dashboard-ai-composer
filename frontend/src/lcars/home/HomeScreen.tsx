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
import { SharedBoard } from "./widgets";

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

/** The feeds a description points at: each by its name, and `here`, where
 *  the dashboard is as a title and the place round it say it. */
function feedsNow(): Record<string, unknown> {
  const config = (feedStore.get("config")?.data ?? {}) as { location_name?: string; location_sub?: string };
  const here = {
    title: config.location_sub || config.location_name || "Travel",
    wider: (config.location_sub && config.location_name) || "",
  };
  return new Proxy({ here } as Record<string, unknown>, {
    get: (own, name) => (typeof name !== "string" ? undefined : name in own ? own[name] : feedStore.get(name)?.data),
    has: (own, name) => typeof name === "string" && (name in own || !!feedStore.get(name)),
  });
}

const usesOf = (set: SetScreen): WidgetUse[] => set.columns.flatMap((c) => c.frames.flatMap((f) => f.widgets));

export function HomeScreen({ doc, theme, display }: { doc: HomeDoc; theme: LcarsTheme; display: number }) {
  useAudit(theme);
  const changed = useFeedsChanged();
  const now = useNow();
  const [w, h] = useWindow();
  const far = useDisplayScale();
  const scale = doc.scale ?? (display > 1 ? far : 1);
  const size = useMemo(() => sizeOf(w, h, scale), [w, h, scale]);
  // A part shown alone, where the display is touched
  const { alone, onOpen, onClose } = usePartAlone();
  const touch = doc.touch === true && display === 1;
  const screen = useMemo(
    () => setOut(follow(doc.set, feedsNow()), size, { alone }),
    // The feeds and the time are read as it is worked out
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [doc, size, alone, changed, now],
  );
  const drawn = (
    // Takes no room: it names the screen for the dashboard's own styles
    // (own.css), those of a display across a room among them
    <div className={`dash-lcars cols-${display > 1 ? "board" : "travel"} frames-spine`} style={{ display: "contents" }}>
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
  return board ? <SharedBoard feeds={{ photos: String(board.photos), places: String(board.places) }}>{drawn}</SharedBoard> : drawn;
}
