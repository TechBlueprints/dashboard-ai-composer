/**
 * Whose map it is. Esri asks for "Powered by Esri" and the data's sources
 * wherever its tiles are shown, OpenFreeMap for a line of its own, and
 * Leaflet's credit is switched off on every map here, so each map carries
 * this. Put it in the map's own box, which must be positioned.
 *
 * `data-label` is for a map widget's names (the kit's names.tsx): they keep
 * off it.
 */

import { MAP_SOURCES, type MapKind } from "./mapTiles";
import "./MapCredit.css";

/** The credit's words: the same wherever it stands. */
export function mapCreditWords(of: MapKind): string {
  return (of !== "open" ? "Powered by Esri | " : "") + MAP_SOURCES[of];
}

export function MapCredit({ of }: { of: MapKind }) {
  return (
    <div className="map-credit">
      <p data-label="fixed">{mapCreditWords(of)}</p>
    </div>
  );
}
