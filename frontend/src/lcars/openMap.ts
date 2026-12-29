/**
 * OpenFreeMap's map in the theme's colours, drawn with MapLibre GL. This
 * file holds all that knows of that library, and is loaded only by a page
 * that draws this map (OpenTiles.tsx).
 *
 * The server sends shapes, not pictures: here is said how each is drawn.
 * The style is this repository's own, written against the names the shapes
 * have (the OpenMapTiles schema). It is not one of the ready-made styles,
 * which have licences of their own.
 *
 * Its three colours are those Esri's tiles are recoloured with
 * (ThemedTiles.css). Its names are in the screen's own typeface: with no
 * `glyphs` in the style MapLibre draws them from the page's fonts.
 */

/// <reference types="vite/client" />
import { Map as OpenMap, setWorkerUrl, type LayerSpecification, type StyleSpecification } from "maplibre-gl";
import workerUrl from "maplibre-gl/dist/maplibre-gl-worker.mjs?worker&url";
import "maplibre-gl/dist/maplibre-gl.css";
import { OPEN_SHAPES } from "../lib/mapTiles";
import type { Colour } from "./ThemedTiles";

setWorkerUrl(workerUrl);

const FONT = "Antonio Variable";

const mix = (a: Colour, b: Colour, t: number) => `rgb(${a.map((v, i) => Math.round(v + (b[i] - v) * t)).join(" ")})`;

/** Wider as one comes nearer: pixels at some zooms, for a screen whose
 *  hundredth is `vh` pixels high. */
const width = (vh: number, ...stops: number[]) => ["interpolate", ["exponential", 1.5], ["zoom"], ...stops.map((n, i) => (i % 2 ? (n * vh) / 10.8 : n))] as unknown as number;
const is = (...names: string[]) => ["match", ["get", "class"], names, true, false] as never;

function styleOf([sea, land, line]: Colour[], vh: number, names: boolean): StyleSpecification {
  const from = { source: "open" };
  const road = (id: string, classes: string[], minzoom: number, tint: number, ...stops: number[]): LayerSpecification[] => [false, true].map((tunnel) => ({
    id: tunnel ? `${id}, under the ground` : id,
    type: "line",
    ...from,
    "source-layer": "transportation",
    minzoom,
    filter: ["all", is(...classes), [tunnel ? "==" : "!=", ["get", "brunnel"], "tunnel"]] as never,
    layout: { "line-cap": tunnel ? "butt" : "round", "line-join": "round" },
    paint: { "line-color": mix(land, line, tunnel ? tint * 0.7 : tint), "line-width": width(vh, ...stops), ...(tunnel ? { "line-dasharray": [1.5, 1] } : {}) },
  }));
  const border = (id: string, level: number, tint: number, wide: number, dash?: number[]): LayerSpecification => ({
    id,
    type: "line",
    ...from,
    "source-layer": "boundary",
    filter: ["all", ["==", ["get", "admin_level"], level], ["!=", ["get", "maritime"], 1]] as never,
    paint: { "line-color": mix(land, line, tint), "line-width": (wide * vh) / 10.8, ...(dash ? { "line-dasharray": dash } : {}) },
  });
  const name = (id: string, layer: string, filter: unknown, size: number, tint: number, zooms: [number, number], more: object = {}): LayerSpecification => ({
    id,
    type: "symbol",
    ...from,
    "source-layer": layer,
    minzoom: zooms[0],
    maxzoom: zooms[1],
    filter: filter as never,
    layout: {
      "text-field": ["coalesce", ["get", "name:en"], ["get", "name"]],
      "text-font": [FONT],
      "text-transform": "uppercase",
      "text-letter-spacing": 0.05,
      "text-size": size * vh,
      "text-max-width": 8,
      "text-padding": 0.6 * vh,
      // Beside its place when there is no room upon it
      ...("symbol-placement" in more ? {} : { "text-variable-anchor": ["center", "left", "right", "top", "bottom"] }),
      ...more,
    } as never,
    paint: { "text-color": mix(land, line, tint), "text-halo-color": mix(land, sea, 0.6), "text-halo-width": 0.16 * vh },
  });
  return {
    version: 8,
    sources: { open: { type: "vector", url: OPEN_SHAPES } },
    layers: [
      { id: "land", type: "background", paint: { "background-color": mix(land, land, 0) } },
      { id: "water", type: "fill", ...from, "source-layer": "water", filter: ["!=", ["get", "brunnel"], "tunnel"] as never, paint: { "fill-color": mix(sea, sea, 0) } },
      { id: "stream", type: "line", ...from, "source-layer": "waterway", minzoom: 8, paint: { "line-color": mix(sea, sea, 0), "line-width": width(vh, 8, 0.6, 14, 2.4) } },
      { id: "runway", type: "line", ...from, "source-layer": "aeroway", minzoom: 10, filter: is("runway"), paint: { "line-color": mix(land, line, 0.2), "line-width": width(vh, 10, 1, 14, 9) } },
      ...road("lane", ["minor", "service"], 12, 0.12, 12, 0.6, 14, 1.4, 16, 5),
      ...road("street", ["tertiary"], 11, 0.2, 11, 0.6, 14, 2.4, 16, 7),
      ...road("avenue", ["secondary"], 9, 0.27, 9, 0.5, 14, 3, 16, 9),
      ...road("highway", ["primary", "trunk"], 6.5, 0.34, 6.5, 0.5, 10, 1.2, 14, 3.6, 16, 11),
      ...road("motorway", ["motorway"], 4, 0.5, 4, 0.5, 8, 1.3, 14, 4.2, 16, 13),
      border("state", 4, 0.36, 1, [3, 3]),
      border("country", 2, 0.62, 1.4),
      ...(names
        ? [
            name("road names", "transportation_name", is("primary", "secondary", "trunk"), 1.25, 0.6, [13, 20], { "symbol-placement": "line", "symbol-spacing": 45 * vh }),
            name("small places", "place", is("village", "suburb", "neighbourhood"), 1.35, 0.72, [11.5, 20]),
            name("towns", "place", is("town"), 1.5, 0.82, [9, 20]),
            name("water names", "water_name", ["==", ["geometry-type"], "Point"], 1.45, 0.55, [2, 20]),
            name("states", "place", ["all", is("state"), ["<=", ["get", "rank"], 4]], 1.5, 0.6, [3.5, 7]),
            name("cities", "place", is("city"), 1.9, 1, [3, 20], { "symbol-sort-key": ["get", "rank"] }),
            name("countries", "place", is("country"), 2, 0.9, [1, 6.5], { "symbol-sort-key": ["get", "rank"] }),
          ]
        : []),
    ],
  };
}

/** Where a map looks, as Leaflet counts: the middle, and the zoom, which
 *  here is one less for the same ground (its tiles are twice as wide). */
export interface View {
  lat: number;
  lng: number;
  zoom: number;
}
const camera = ({ lat, lng, zoom }: View) => ({ center: [lng, lat] as [number, number], zoom: zoom - 1 });

export interface OpenMapHandle {
  look(view: View): void;
  resize(): void;
  /** Takes the colours as they are now. */
  wear(): void;
  remove(): void;
}

/** Draws the map in this box. Throws when the browser cannot. */
export async function openMap(
  box: HTMLElement,
  of: { view: () => View; colours: () => Colour[]; names: boolean; onAsked: () => void; onDrawn: () => void; onFault: (why: string) => void },
): Promise<OpenMapHandle> {
  const vh = window.innerHeight / 100;
  // The names are drawn once, in whatever the page has of this typeface then
  await document.fonts.load(`20px "${FONT}"`).catch(() => []);
  const style = () => styleOf(of.colours(), vh, of.names);
  const map = new OpenMap({
    container: box,
    style: style(),
    ...camera(of.view()),
    interactive: false,
    attributionControl: false,
    fadeDuration: 0,
    trackResize: false,
    // The map stays where Leaflet has it, past the poles too
    transformConstrain: (center, zoom) => ({ center, zoom: zoom ?? 0 }),
    // What is drawn stays. It is not asked for again when its time is up
    refreshExpiredTiles: false,
    // On a screen drawn at half size, no more dots than it shows
    pixelRatio: window.devicePixelRatio * ((box as { currentCSSZoom?: number }).currentCSSZoom ?? 1),
  });
  map.on("error", (e) => of.onFault(e.error?.message ?? "a fault with no name"));
  map.on("sourcedataloading", of.onAsked);
  // It draws itself again when the graphics process comes back, if it does
  map.on("webglcontextlost", of.onAsked);
  map.on("idle", of.onDrawn);
  return {
    look: (view) => void map.jumpTo(camera(view)),
    resize: () => void map.resize(),
    // Only the colours differ, so nothing is asked of the server
    wear: () => void map.setStyle(style()),
    remove: () => map.remove(),
  };
}
