/**
 * The live map's tiles, Esri's, in the theme's own colours. The tiles come in one
 * set of greys; here each grey is given the colour the theme has for it
 * (ThemedTiles.css): water, land, and what is drawn on the land.
 *
 * Each tile is recoloured once, when it arrives, and again only when those
 * colours change (another theme, night, a whole-screen alert). A CSS or SVG
 * filter over the map looks the same, but the browser works it out anew
 * for every frame in which anything over the map moves.
 *
 * Needs the tiles' server to let a page read their pixels. If one day it
 * does not, the tiles are shown as they come.
 */

import L from "leaflet";
import { useEffect, useLayoutEffect, useRef, type Ref } from "react";
import { useMap } from "react-leaflet";
import { DARK_LABELS, DARK_MAX_NATIVE_ZOOM, DARK_TILES } from "../lib/mapTiles";
import { useRepaint } from "./repaint";
import "./ThemedTiles.css";

export type Colour = [number, number, number];
/** The colour for each of the 256 greys, three numbers a grey. */
type Table = Uint8ClampedArray;

const mix = (a: Colour, b: Colour, t: number) => a.map((v, i) => v + (b[i] - v) * t) as Colour;

/** Colours at some greys, and even steps between them. */
function tableOf(stops: [grey: number, colour: Colour][]): Table {
  const table = new Uint8ClampedArray(256 * 3);
  for (let grey = 0; grey < 256; grey++) {
    const next = stops.findIndex(([at]) => at >= grey);
    const [a, b] = next < 0 ? [stops[stops.length - 1], stops[stops.length - 1]] : [stops[Math.max(0, next - 1)], stops[next]];
    table.set(mix(a[1], b[1], b[0] === a[0] ? 1 : (grey - a[0]) / (b[0] - a[0])), grey * 3);
  }
  return table;
}

/** The greys as counted on tiles of two places from zoom 3 to 16 (2026-12-25).
 *  The ground: water 36; land 64 seen from afar, 72 nearer, 76 to 80 in a
 *  town; roads 84 to 104. The names: a dark edge at 64, letters at 200. */
const tablesOf = (sea: Colour, land: Colour, line: Colour): [ground: Table, names: Table] => [
  tableOf([[36, sea], [62, land], [74, land], [82, mix(land, line, 0.12)], [104, mix(land, line, 0.6)]]),
  tableOf([[64, sea], [200, line]]),
];

type Tile = HTMLCanvasElement & { picture?: HTMLImageElement; complete?: boolean };

class ThemedLayer extends L.TileLayer {
  private table: Table | null = null;

  createTile(coords: L.Coords, done: L.DoneCallback): HTMLElement {
    const tile = document.createElement("canvas") as Tile;
    // Leaflet asks a tile this when the zoom changes
    tile.complete = false;
    const load = (readable: boolean) => {
      const picture = new Image();
      if (readable) picture.crossOrigin = "anonymous";
      picture.onload = () => {
        tile.picture = picture;
        tile.complete = true;
        this.paint(tile);
        done(undefined, tile);
      };
      picture.onerror = () => (readable ? load(false) : done(new Error("no tile"), tile));
      picture.src = this.getTileUrl(coords);
    };
    load(true);
    return tile;
  }

  /** Gives every tile these colours, those still to come too. Null: as they come. */
  recolour(table: Table | null) {
    this.table = table;
    const tiles = (this as unknown as { _tiles?: Record<string, { el: Tile }> })._tiles ?? {};
    for (const { el } of Object.values(tiles)) this.paint(el);
  }

  private paint(tile: Tile) {
    const { picture } = tile;
    if (!picture) return;
    tile.width = picture.naturalWidth;
    tile.height = picture.naturalHeight;
    const pen = tile.getContext("2d", { willReadFrequently: true });
    if (!pen) return;
    pen.drawImage(picture, 0, 0);
    const { table } = this;
    if (!table || !picture.crossOrigin) return;
    const image = pen.getImageData(0, 0, tile.width, tile.height);
    const d = image.data;
    for (let i = 0; i < d.length; i += 4) {
      if (d[i + 3] === 0) continue;
      const at = Math.round((d[i] + d[i + 1] + d[i + 2]) / 3) * 3;
      d[i] = table[at];
      d[i + 1] = table[at + 1];
      d[i + 2] = table[at + 2];
    }
    pen.putImageData(image, 0, 0);
  }
}

/** What a stylesheet's colour is in red, green and blue, however it is
 *  written; null for none. */
export function read(el: Element): Colour | null {
  const dot = document.createElement("canvas");
  dot.width = dot.height = 1;
  const pen = dot.getContext("2d", { willReadFrequently: true });
  if (!pen) return null;
  pen.fillStyle = getComputedStyle(el).backgroundColor;
  pen.fillRect(0, 0, 1, 1);
  const [r, g, b, a] = pen.getImageData(0, 0, 1, 1).data;
  return a === 0 ? null : [r, g, b];
}

/** The unseen pieces the stylesheet gives a map's three colours to. */
export function MapColours({ of }: { of: Ref<HTMLSpanElement> }) {
  return (
    <span ref={of} style={{ display: "none" }} aria-hidden="true">
      <i className="lc-map-sea" />
      <i className="lc-map-land" />
      <i className="lc-map-line" />
    </span>
  );
}

/** The dark map's tiles, in a MapContainer. `size` is how wide a tile is
 *  drawn, in the map's own pixels. `onDrawn` is told when all it asked for
 *  have been answered, if any came at all. */
export function ThemedTiles({ size, labels = true, onDrawn }: { size: number; labels?: boolean; onDrawn?: () => void }) {
  const map = useMap();
  const probes = useRef<HTMLSpanElement>(null);
  const layers = useRef<ThemedLayer[]>([]);
  const worn = useRef("");
  const drawn = useRef(onDrawn);
  drawn.current = onDrawn;

  useLayoutEffect(() => {
    const urls = labels ? [DARK_TILES, DARK_LABELS] : [DARK_TILES];
    layers.current = urls.map((url) => new ThemedLayer(url, { maxZoom: 19, maxNativeZoom: DARK_MAX_NATIVE_ZOOM, tileSize: size, zoomOffset: -Math.log2(size / 256) }));
    let some = false;
    layers.current[0].on("tileload", () => (some = true));
    layers.current[0].on("load", () => some && drawn.current?.());
    worn.current = "";
    return () => {
      for (const layer of layers.current) layer.remove();
      layers.current = [];
    };
  }, [map, size, labels]);

  useRepaint(probes, "i");
  useEffect(() => {
    const colours = [...(probes.current?.children ?? [])].map(read);
    const now = JSON.stringify(colours);
    if (now === worn.current) return;
    worn.current = now;
    const [sea, land, line] = colours;
    const tables = sea && land && line ? tablesOf(sea, land, line) : [null, null];
    layers.current.forEach((layer, i) => {
      layer.recolour(tables[i]);
      // On the map only now, so that no tile is painted twice
      if (!map.hasLayer(layer)) layer.addTo(map);
    });
  });

  return <MapColours of={probes} />;
}
