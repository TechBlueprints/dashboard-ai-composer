/**
 * LayoutEngine — renders a layout/v2 document.
 *
 * State selection (unchanged from v1):
 *   1. The first state (document order) whose `when` matches live feed data
 *      wins — e.g. the "driving" state while the RV moves.
 *   2. Otherwise the states WITHOUT `when` form a ring cycled by their
 *      dwellSeconds.
 *   A state somebody asked for in a sentence (`held`, lib/askedScreen.ts) goes
 *   before both while it is asked for, except that a crisis by the rules has the
 *   display's own states back.
 *
 * Geometry: v2 documents carry no grid — the deterministic packer computes
 * rectangles from the pane catalog's size/aspect constraints and each
 * slot's weight, so gaps and overlaps cannot happen. Slots render as
 * absolutely-positioned CSS containers (container-type: size), letting
 * any-aspect panes reflow themselves with container queries.
 *
 * A state with "screen": "<look>" is the exception: that look (looks/index.ts;
 * "lcars" is this tree's own) draws the whole display itself, and the state's
 * slots are not packed.
 */

import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  useSyncExternalStore,
} from "react";
import type { LayoutDocument, LayoutState, Slot, WhenCondition } from "./types";
import { feedStore } from "../lib/feedStore";
import { useNightMode } from "../lib/theme";
import { useFeed } from "../lib/useFeed";
import { PaneErrorBoundary, PaneHost } from "../panes/registry";
import { RotationSlot } from "./RotationSlot";
import { GroupBox, useElementSize } from "./GroupBox";
import { pack } from "./packer";
import { slotConstraints } from "./constraints";
import { ZoomContext } from "./zoom";
import { LOOKS, lookTheme } from "../looks";

function getPath(obj: unknown, path: string): unknown {
  let current: unknown = obj;
  for (const part of path.split(".")) {
    if (current === null || typeof current !== "object") return undefined;
    current = (current as Record<string, unknown>)[part];
  }
  return current;
}

function whenMatches(when: WhenCondition): boolean {
  const envelope = feedStore.get(when.feed);
  if (!envelope) return false;
  return getPath(envelope.data, when.path) === when.equals;
}

function useMatchedConditionalState(doc: LayoutDocument): string | null {
  const conditionalNames = useMemo(
    () =>
      Object.entries(doc.states)
        .filter(([, s]) => s.when)
        .map(([name]) => name),
    [doc],
  );

  return useSyncExternalStore(
    (listener) => feedStore.subscribeAll(listener),
    () => {
      for (const name of conditionalNames) {
        if (whenMatches(doc.states[name].when!)) return name;
      }
      return null;
    },
  );
}

function useStateRing(
  doc: LayoutDocument,
  active: boolean,
): [string | null, (delta: number) => void, string[], (name: string) => void] {
  const ring = useMemo(
    () =>
      Object.entries(doc.states)
        .filter(([, s]) => !s.when)
        .map(([name, s]) => ({ name, dwell: s.dwellSeconds ?? 0 })),
    [doc],
  );

  const [index, setIndex] = useState(0);
  const [cycle, setCycle] = useState(0); // bump restarts the dwell timer

  useEffect(() => setIndex(0), [doc]);

  useEffect(() => {
    if (!active || ring.length < 2) return;
    const dwell = ring[index % ring.length]?.dwell || 45;
    const timer = window.setTimeout(
      () => setIndex((i) => (i + 1) % ring.length),
      dwell * 1000,
    );
    return () => clearTimeout(timer);
  }, [active, ring, index, cycle]);

  // Manual advance (swipe), like the old rotator: move and restart the dwell
  const advance = useCallback(
    (delta: number) => {
      if (ring.length < 2) return;
      setIndex((i) => (i + delta + ring.length) % ring.length);
      setCycle((c) => c + 1);
    },
    [ring.length],
  );

  // Another of them by its name (a key on a look's screen)
  const names = useMemo(() => ring.map((s) => s.name), [ring]);
  const show = useCallback(
    (asked: string) => {
      const at = names.indexOf(asked);
      if (at < 0) return;
      setIndex(at);
      setCycle((c) => c + 1);
    },
    [names],
  );

  const name = ring.length === 0 ? null : ring[index % ring.length].name;
  return [name, advance, names, show];
}

function SlotContent({ slot }: { slot: Slot }) {
  if (slot.pane) return <PaneHost name={slot.pane} />;
  if (slot.group)
    return <GroupBox panes={slot.group} direction={slot.direction} />;
  if (slot.rotation) return <RotationSlot rotation={slot.rotation} />;
  return null;
}

function PackedState({ state }: { state: LayoutState }) {
  const [ref, size] = useElementSize();

  const rects = useMemo(() => {
    const items = state.slots.map((slot, i) => slotConstraints(slot, i));
    return pack(items, size.width || 1, size.height || 1);
  }, [state, size.width, size.height]);

  return (
    <div ref={ref} className="packed-state">
      {state.slots.map((slot, i) => {
        const rect = rects.get(`slot-${i}`);
        if (!rect) return null;
        return (
          <div
            key={`slot-${i}`}
            className="packed-slot"
            style={{
              left: `${rect.x * 100}%`,
              top: `${rect.y * 100}%`,
              width: `${rect.w * 100}%`,
              height: `${rect.h * 100}%`,
            }}
          >
            <SlotContent slot={slot} />
          </div>
        );
      })}
    </div>
  );
}

const SWIPE_MIN_PX = 60;
const SWIPE_MAX_MS = 600;

/** Today's date by the display's own clock, as YYYY-MM-DD. */
function localDate(): string {
  const now = new Date();
  const two = (n: number) => String(n).padStart(2, "0");
  return `${now.getFullYear()}-${two(now.getMonth() + 1)}-${two(now.getDate())}`;
}

/** The colours the layout asks of a look today: theme.<look>, through the
 *  day theme.<look>Until names if it names one, and nothing after it (the
 *  look then draws its own). Looked at again every minute, so a display
 *  left running changes at midnight. */
export function useLookTheme(theme: LayoutDocument["theme"] | undefined, look: string | undefined) {
  const [today, setToday] = useState(localDate);
  useEffect(() => {
    const timer = window.setInterval(() => setToday(localDate()), 60_000);
    return () => window.clearInterval(timer);
  }, []);
  return lookTheme(theme, look, today);
}

/** Whether a rule finds a crisis now ("alerts" feed, server/spool/alerts.py). */
function useCrisis(): boolean {
  const alerts = useFeed<{ panes?: Record<string, { severity: string }[]> }>("alerts");
  return Object.values(alerts?.panes ?? {}).some((pane) => pane.some((alert) => alert.severity === "critical"));
}

/** `held`: the state that is asked for, and `onLeave`: somebody turned to
 *  another one at the display. */
export function LayoutEngine({ doc, held, onLeave }: { doc: LayoutDocument; held?: string; onLeave?: () => void }) {
  useNightMode(doc.theme?.nightMode ?? "auto");

  // A pane tapped to fullscreen. While zoomed, the state ring pauses and
  // swipes are ignored so unzooming returns to the same view.
  const [zoomed, setZoomed] = useState<string | null>(null);
  const toggleZoom = useCallback(
    (name: string) => setZoomed((cur) => (cur === name ? null : name)),
    [],
  );
  // A layout change (deploy/regeneration) clears any zoom.
  useEffect(() => setZoomed(null), [doc]);

  const crisis = useCrisis();
  const pinned = held && doc.states[held] && !crisis ? held : null;
  const conditional = useMatchedConditionalState(doc);
  const [ringState, advanceRing, turns, showState] = useStateRing(
    doc,
    pinned === null && conditional === null && zoomed === null,
  );
  const activeName = pinned ?? conditional ?? ringState;
  const leaveTo = useCallback(
    (name: string) => {
      showState(name);
      onLeave?.();
    },
    [showState, onLeave],
  );
  // The look that draws this state, if it asks for one the page has
  const activeScreen = activeName ? doc.states[activeName]?.screen : undefined;
  const Look = activeScreen ? LOOKS[activeScreen] : undefined;
  const lookColours = useLookTheme(doc.theme, activeScreen);

  // Swipe left/right anywhere advances the state ring (the old full-screen
  // rotator gesture). Swipes inside a RotationSlot stay local to the slot
  // (it stops propagation). Conditional states (driving) and the zoomed
  // view ignore swipes.
  const touchStart = useRef<{ x: number; t: number } | null>(null);
  const onTouchStart = (e: React.TouchEvent) => {
    touchStart.current = { x: e.touches[0].clientX, t: Date.now() };
  };
  const onTouchEnd = (e: React.TouchEvent) => {
    const start = touchStart.current;
    touchStart.current = null;
    if (!start || (conditional !== null && pinned === null) || zoomed !== null) return;
    const dx = e.changedTouches[0].clientX - start.x;
    const dt = Date.now() - start.t;
    if (Math.abs(dx) >= SWIPE_MIN_PX && dt <= SWIPE_MAX_MS) {
      const step = dx < 0 ? 1 : -1;
      if (pinned === null) advanceRing(step);
      else if (turns.length > 1) leaveTo(turns[(turns.indexOf(pinned) + step + turns.length) % turns.length]);
    }
  };

  if (!activeName || !doc.states[activeName]) {
    return <div className="layout-empty">No layout state available</div>;
  }

  return (
    <ZoomContext.Provider value={{ zoomed, toggle: toggleZoom }}>
      <div
        className="layout-engine"
        onTouchStart={onTouchStart}
        onTouchEnd={onTouchEnd}
      >
        <div key={activeName} className="layout-state fade-in">
          {Look ? (
            // A look that fails gives way to the same state's packed panes
            <PaneErrorBoundary name={doc.states[activeName].screen ?? "look"} instead={<PackedState state={doc.states[activeName]} />}>
              <Look.Screen
                display={doc.states[activeName].display ?? 1}
                state={activeName}
                turns={pinned !== null || conditional === null ? turns : undefined}
                onShow={pinned === null ? showState : leaveTo}
                theme={lookColours}
                settings={doc.theme ?? {}}
              />
            </PaneErrorBoundary>
          ) : (
            <PackedState state={doc.states[activeName]} />
          )}
        </div>
      </div>
      {zoomed && (
        <div className="pane-zoom-overlay fade-in">
          <PaneHost name={zoomed} />
        </div>
      )}
    </ZoomContext.Provider>
  );
}
