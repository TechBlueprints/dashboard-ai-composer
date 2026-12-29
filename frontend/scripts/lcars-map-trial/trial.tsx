/**
 * The measuring page: the LCARS screens' own live map in a frame, whichever of
 * the two it draws, at the same place and zoom. On the address:
 *   ?map=esri | openfreemap | none   which map (none: the frame alone)
 *   &theme=picard               the colours
 *   &at=37.8,-122.35&zoom=10    where, with the zoom as Leaflet counts it
 *   &widget=1                   a track plot of the kit over Esri's map, round a mountain lake
 *   &scale=1                    as a kiosk draws it; 0.5 as a television does
 */

import L from "leaflet";
import { StrictMode, useEffect, type ReactNode } from "react";
import { createRoot } from "react-dom/client";
import { useMap } from "react-leaflet";
import { ArmFill, Caption, Frame, LiveGround, Seg, TrackPlot, frameRows, type GroundBounds } from "lcars-ai-composer";
import "../../src/styles/global.css";
import { DARK_MAX_NATIVE_ZOOM, DARK_TILES, MAP_SOURCES } from "../../src/lib/mapTiles";
import { displayScale, LCARS_THEMES, LcarsScreen, useDisplayScale, type LcarsTheme } from "../../src/lcars/kit";
import { LiveMap } from "../../src/lcars/LiveMap";

const asked = new URLSearchParams(window.location.search);
const which = asked.get("map") ?? "esri";
const theme: LcarsTheme = LCARS_THEMES.find((name) => name === asked.get("theme")) ?? "picard";
const at = (asked.get("at") ?? "37.8,-122.35").split(",").map(Number) as [number, number];
const zoom = Number(asked.get("zoom") ?? 10);

/** Keeps the place in the middle when the map's room changes. */
function Held() {
  const map = useMap();
  useEffect(() => {
    const room = new ResizeObserver(() => {
      map.invalidateSize({ animate: false });
      map.setView(at, zoom, { animate: false });
    });
    room.observe(map.getContainer());
    return () => room.disconnect();
  }, [map]);
  useDrawn();
  return null;
}

/** Notes when the map is all there, for measure.mjs. */
function useDrawn() {
  useEffect(() => {
    let frame = 0;
    const look = () => {
      const tiles = [...document.querySelectorAll(".leaflet-tile")];
      if (document.querySelector("[data-drawn]") || (tiles.length && tiles.every((t) => t.classList.contains("leaflet-tile-loaded")))) (window as unknown as { mapDrawn: number }).mapDrawn = performance.now();
      else frame = requestAnimationFrame(look);
    };
    look();
    return () => cancelAnimationFrame(frame);
  }, []);
}

/** As on the board (LcarsBoardMapPane.tsx). */
function Board() {
  const size = 2 ** Math.round(Math.log2((window.innerHeight >= 1600 ? 512 : 256) / useDisplayScale()));
  return (
    <LiveMap center={at} zoom={zoom} size={size}>
      <Held />
    </LiveMap>
  );
}

const lake: GroundBounds = { north: 43, south: 42.88, west: -122.21, east: -121.99 };
const round = {
  tracks: [{ id: "drive", points: [[42.9098, -122.1402], [42.9287, -122.1686], [42.9625, -122.1476], [42.9813, -122.0838], [42.9585, -122.0318]] as [number, number][], state: "active" as const, marker: { at: 1.6, name: "Us", own: true } }],
  marks: [
    { id: "lodge", name: "Lodge", at: [42.9098, -122.1402] as [number, number], rank: "major" as const },
    { id: "island", name: "Island", at: [42.9386, -122.1475] as [number, number] },
    { id: "peak", name: "Highest point", at: [42.9229, -122.0162] as [number, number] },
  ],
};
/** Under a widget the kit lays the map itself: it is handed the library and
 *  whose pictures to draw. Esri's only; OpenFreeMap's is the board's own. */
const ESRI = { library: L, tiles: DARK_TILES, credit: MAP_SOURCES.dark, deepest: DARK_MAX_NATIVE_ZOOM };
function Under({ children }: { children: (view: GroundBounds, under: ReactNode) => ReactNode }) {
  return which === "none" ? <>{children(lake, null)}</> : <LiveGround bounds={lake} map={ESRI}>{children}</LiveGround>;
}

const ROWS = 10;
const rows = frameRows([ROWS]);

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <LcarsScreen theme={theme} cols="whole" scale={displayScale()}>
      <Frame
        arm="left"
        shade="a"
        about="link"
        rows={rows}
        top={
          <Seg grow>
            <Caption>Area map</Caption>
          </Seg>
        }
        bottom={<Seg grow />}
      >
        <ArmFill from={2} to={rows.tail + 1} />
        {asked.get("widget") ? (
          <Under>{(view, under) => <TrackPlot row={rows.span(0, ROWS - 1)} data={{ ...round, view }} under={under} />}</Under>
        ) : (
          <div className="lc-b lc-panel lc-map" style={{ gridRow: rows.span(0, ROWS - 1), position: "relative" }}>
            {which !== "none" && <Board />}
          </div>
        )}
      </Frame>
    </LcarsScreen>
  </StrictMode>,
);
