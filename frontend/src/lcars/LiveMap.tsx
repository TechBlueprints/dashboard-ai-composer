/**
 * The live map of the LCARS screens: a still one, to put marks on. Every
 * live map of theirs is this piece, the photo board's (LcarsBoardMapPane)
 * and the one under a map widget (the kit's LiveGround).
 *
 * Whose map it draws is a setting. Esri's tiles (ThemedTiles) unless the
 * layout's `theme.lcarsMap` says "openfreemap"; the address wins over it:
 * &map=openfreemap, or &map=esri. The owner, 2026-12-25: no dashboard
 * changes to OpenFreeMap until he has seen it on one kiosk.
 *
 * OpenFreeMap promises nothing and needs WebGL 2, so Esri's tiles stand in
 * for it, by themselves, when it cannot be drawn, does not answer, or
 * answers with a fault. The map that is up stays until the other is all
 * there, and the credit is that of the one that is seen: on the map, or
 * where a frame says its own line of it, in the frame (`onCredit`; the
 * owner, 2026-12-27: "for credit I think we could always show it in the
 * bottom rail rather than on top of the map"). After a while the
 * page tries again. With nothing new to ask for, a map that is up asks for
 * nothing, and stays whole when the service is lost.
 */

import "leaflet/dist/leaflet.css";
import { Component, createContext, useCallback, useContext, useEffect, useState, type ReactNode } from "react";
import { MapContainer } from "react-leaflet";
import { MapCredit, mapCreditWords } from "../lib/MapCredit";
import type { MapKind } from "../lib/mapTiles";
import "./LiveMap.css";
import { OpenTiles } from "./OpenTiles";
import { ThemedTiles } from "./ThemedTiles";

export const LCARS_MAPS = ["esri", "openfreemap"] as const;
export type LcarsMap = (typeof LCARS_MAPS)[number];

/** The map the layout asks for (theme.lcarsMap). */
export const LcarsMapContext = createContext<LcarsMap | undefined>(undefined);

function useLcarsMap(): LcarsMap {
  const set = useContext(LcarsMapContext);
  const asked = new URLSearchParams(window.location.search).get("map") ?? set;
  return LCARS_MAPS.find((name) => name === asked) ?? "esri";
}

/** The map's credit as a frame's bottom bar says it: goes in a segment of
 *  that bar (the kit's Seg), beside whatever else the bar says. */
export function MapCreditLine({ of }: { of: MapKind }) {
  return (
    <span className="lc-cap lc-map-credit" data-label="fixed">
      {mapCreditWords(of)}
    </span>
  );
}

/** How long a page leaves OpenFreeMap alone once it has failed. */
const REST_MS = 30 * 60_000;
/** Until when, for every map of the page. */
let resting = 0;

/** open: OpenFreeMap's alone. leaving: it failed, and Esri's is coming over
 *  it. esri: Esri's alone. returning: OpenFreeMap's is coming, under Esri's. */
type Phase = "open" | "leaving" | "esri" | "returning";

/** A fault while the map is drawn ends here, and not at the page's root. */
class Guard extends Component<{ onLost: (why: string) => void; children: ReactNode }, { failed: boolean }> {
  state = { failed: false };
  static getDerivedStateFromError() {
    return { failed: true };
  }
  componentDidCatch(error: unknown) {
    this.props.onLost(String(error));
  }
  render() {
    return this.state.failed ? null : this.props.children;
  }
}

export function LiveMap({
  center,
  zoom,
  size,
  labels = true,
  onCredit,
  children,
}: {
  center: [number, number];
  zoom: number;
  /** How wide one of Esri's tiles is drawn, in the map's own pixels. */
  size: number;
  labels?: boolean;
  /** Whose map is seen, for a frame that says the credit in its own bar: the
   *  map then carries none. */
  onCredit?: (of: MapKind) => void;
  children?: ReactNode;
}) {
  const open = useLcarsMap() === "openfreemap";
  const [phase, setPhase] = useState<Phase>(() => (Date.now() < resting ? "esri" : "open"));
  const [tries, setTries] = useState(0);
  const now = open ? phase : "esri";

  const lost = useCallback((why: string) => {
    console.warn(`OpenFreeMap: ${why}. Esri's map stands in.`);
    resting = Date.now() + REST_MS;
    setPhase((was) => (was === "open" ? "leaving" : was === "returning" ? "esri" : was));
  }, []);
  const openDrawn = useCallback(() => setPhase((was) => (was === "returning" ? "open" : was)), []);
  const esriDrawn = useCallback(() => setPhase((was) => (was === "leaving" ? "esri" : was)), []);

  // After a rest: OpenFreeMap again, or if Esri's never came either, that
  useEffect(() => {
    if (!open || phase === "open" || phase === "returning") return;
    const timer = window.setTimeout(() => (phase === "esri" ? setPhase("returning") : setTries((n) => n + 1)), REST_MS);
    return () => window.clearTimeout(timer);
  }, [open, phase, tries]);

  const credit: MapKind = now === "open" || now === "leaving" ? "open" : "dark";
  useEffect(() => onCredit?.(credit), [onCredit, credit]);

  return (
    <>
      <MapContainer
        center={center}
        zoom={zoom}
        zoomSnap={0.25}
        zoomControl={false}
        attributionControl={false}
        dragging={false}
        scrollWheelZoom={false}
        doubleClickZoom={false}
        touchZoom={false}
        keyboard={false}
      >
        {now !== "esri" && (
          <Guard key="open" onLost={lost}>
            <OpenTiles names={labels} onDrawn={openDrawn} onLost={lost} />
          </Guard>
        )}
        {now !== "open" && <ThemedTiles key={`esri ${tries}`} size={size} labels={labels} onDrawn={esriDrawn} />}
        {children}
      </MapContainer>
      {!onCredit && <MapCredit of={credit} />}
    </>
  );
}
