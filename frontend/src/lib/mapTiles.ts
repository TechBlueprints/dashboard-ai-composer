/**
 * Where the maps' tiles come from, and whose they are. The one place these
 * addresses stand: every map here takes them from this file, and shows the
 * credit that goes with what it draws (MapCredit.tsx).
 *
 * What the dashboards draw is Esri's, no key needed. What is known of that
 * (looked up 2026-12-25):
 *  - Esri's terms for these tiles without a key are NOT confirmed. The
 *    dark map's own page says only that it is "licensed under the Esri
 *    Master License Agreement".
 *  - The dark map is no longer updated, and its page says it retires in
 *    December 2029. Its successor needs a key, which the owner does not
 *    want to sign up for.
 *  - Its credit is to be shown; the owner does not mind that.
 *  - Another, free of all this, is built for the LCARS screens and off
 *    until the owner says otherwise (lcars/LiveMap.tsx).
 *  - So this is for these dashboards. It must not become a default of
 *    anything published for others to use, such as the LCARS kit.
 */
const ESRI = "https://server.arcgisonline.com/ArcGIS/rest/services";

/**
 * Dark basemap, base plus labels. CARTO's dark_all tiles, used before, now
 * come back as "API KEY REQUIRED" images (with HTTP 200, so nothing logs an
 * error). Real tiles stop at zoom 16. The service's own page says at zoom 10
 * in Europe and much of Asia, but in seventeen places tried, cities and open
 * country, ten of them there, every zoom from 9 to 16 came (2026-12-25).
 */
export const DARK_TILES = `${ESRI}/Canvas/World_Dark_Gray_Base/MapServer/tile/{z}/{y}/{x}`;
export const DARK_LABELS = `${ESRI}/Canvas/World_Dark_Gray_Reference/MapServer/tile/{z}/{y}/{x}`;
export const DARK_MAX_NATIVE_ZOOM = 16;

/** Satellite pictures. */
export const SATELLITE_TILES = `${ESRI}/World_Imagery/MapServer/tile/{z}/{y}/{x}`;

/** OpenFreeMap: where the list stands that says where its shapes are. No key,
 *  no account, any use allowed, nothing promised (lcars/openMap.ts). */
export const OPEN_SHAPES = "https://tiles.openfreemap.org/planet";

/** Whose data each is, in the service's own words. Esri's: `copyrightText` at
 *  the service's address with ?f=json. OpenFreeMap's: what its front page
 *  asks for. Read 2026-12-25. */
export const MAP_SOURCES = {
  dark: "Esri, HERE, Garmin, © OpenStreetMap contributors, and the GIS user community",
  satellite: "Source: Esri, Vantor, Earthstar Geographics, and the GIS User Community",
  open: "OpenFreeMap © OpenMapTiles | Data from OpenStreetMap",
} as const;
export type MapKind = keyof typeof MAP_SOURCES;
