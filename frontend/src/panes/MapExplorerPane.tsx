/**
 * Map explorer — a Leaflet map (same tiles/night handling and markers as
 * MapPane) showing the rig's position plus numbered category-colored pins
 * for all activities, with a compact spotlight card overlaid in a corner
 * (bottom strip in tall boxes) that cycles through the activities. The map
 * pans to the spotlighted marker, which gets a pulsing highlight ring.
 *
 * The spotlight index comes from the shared wall-clock spotlight
 * (lib/useSpotlight), so any other POI pane on screen (poi-spotlight,
 * a photo card) features the SAME activity at the same time.
 * Feeds: gps, activities.
 */

import "leaflet/dist/leaflet.css";
import L from "leaflet";
import { useEffect, useMemo, useState } from "react";
import { MapContainer, Marker, TileLayer, useMap } from "react-leaflet";

import { cssUrl } from "../lib/cssUrl";
import { MapCredit } from "../lib/MapCredit";
import { DARK_LABELS, DARK_MAX_NATIVE_ZOOM, DARK_TILES, SATELLITE_TILES } from "../lib/mapTiles";
import { useFeed } from "../lib/useFeed";
import { useSpotlight } from "../lib/useSpotlight";
import { isNightTime } from "../lib/theme";

interface GpsData {
  latitude?: number;
  longitude?: number;
  speed_mph?: number;
}

interface Activity {
  name?: string;
  category?: string;
  lat?: number;
  lon?: number;
  distance?: string | number;
  drive_time?: string | number | null;
  photo_url?: string;
}

interface ActivitiesData {
  location_name?: string;
  activities?: Activity[];
}

const CATEGORY_COLORS: Record<string, string> = {
  restaurant: "#ff6b6b",
  outdoor: "#4ecdc4",
  kids: "#a855f7",
  museum: "#f59e0b",
  unique: "#10b981",
};

const CATEGORY_LABELS: Record<string, string> = {
  restaurant: "Restaurant",
  outdoor: "Outdoor",
  kids: "Kids",
  museum: "Museum",
  unique: "Unique",
};

function categoryColor(category?: string): string {
  return CATEGORY_COLORS[category ?? ""] ?? CATEGORY_COLORS.unique;
}

function formatDrive(activity: Activity): string {
  const dt = activity.drive_time;
  if (typeof dt === "number") return `${Math.round(dt)} min drive`;
  if (typeof dt === "string" && dt) return dt;
  if (typeof activity.distance === "string" && activity.distance)
    return activity.distance;
  return "";
}

/** Red teardrop pin marking the Airstream's position (MapPane style). */
function homeIcon(): L.DivIcon {
  return L.divIcon({
    className: "custom-marker",
    html: `<div class="center-marker">
      <svg viewBox="0 0 24 36" xmlns="http://www.w3.org/2000/svg">
        <path d="M12 0C5.4 0 0 5.4 0 12c0 9 12 24 12 24s12-15 12-24c0-6.6-5.4-12-12-12z" fill="#ef4444"/>
        <circle cx="12" cy="12" r="5" fill="#fff"/>
      </svg>
    </div>`,
    iconSize: [32, 40],
    iconAnchor: [16, 40],
  });
}

/** Numbered category-colored pin (MapPane style); bigger when spotlighted. */
function numberIcon(
  index: number,
  category?: string,
  highlighted = false,
): L.DivIcon {
  const color = categoryColor(category);
  const w = highlighted ? 42 : 32;
  const h = highlighted ? 63 : 48;
  return L.divIcon({
    className: "custom-marker",
    html: `<div class="marker-pin${highlighted ? " me-pin-highlight" : ""}">
      <svg viewBox="0 0 30 45" width="${w}" height="${h}" xmlns="http://www.w3.org/2000/svg">
        <path d="M15 0C6.75 0 0 6.75 0 15c0 11.25 15 30 15 30s15-18.75 15-30c0-8.25-6.75-15-15-15z" fill="${color}" stroke="white" stroke-width="1.5"/>
        <circle cx="15" cy="13" r="10" fill="rgba(255,255,255,0.9)"/>
        <text x="15" y="17" text-anchor="middle" fill="${color}" font-size="12" font-weight="bold" font-family="Arial, sans-serif">${index}</text>
      </svg>
    </div>`,
    iconSize: [w, h],
    iconAnchor: [w / 2, h],
  });
}

/** Pulsing highlight ring rendered under the spotlighted pin. */
function ringIcon(color: string): L.DivIcon {
  return L.divIcon({
    className: "custom-marker",
    html: `<div class="me-ring" style="border-color: ${color}"></div>`,
    iconSize: [44, 44],
    iconAnchor: [22, 22],
  });
}

/** Pans the map to the spotlighted activity (animated). */
function PanTo({ lat, lon }: { lat: number; lon: number }) {
  const map = useMap();
  useEffect(() => {
    // Re-measure first — fixes blank-map-on-init when Leaflet mounts
    // before the grid slot has established dimensions.
    const timer = window.setTimeout(() => {
      map.invalidateSize();
      map.setView([lat, lon], map.getZoom(), { animate: true, duration: 1.2 });
    }, 100);
    return () => clearTimeout(timer);
  }, [map, lat, lon]);
  return null;
}

export function MapExplorerPane() {
  const gps = useFeed<GpsData>("gps");
  const activitiesData = useFeed<ActivitiesData>("activities");

  // Re-evaluate day/night every minute so tiles flip at 8pm / 7am.
  const [night, setNight] = useState(() => isNightTime());
  useEffect(() => {
    const timer = window.setInterval(() => setNight(isNightTime()), 60_000);
    return () => clearInterval(timer);
  }, []);

  const markerEntries = useMemo(() => {
    const activities = activitiesData?.activities ?? [];
    return activities
      .map((activity, i) => ({ activity, index: i + 1 }))
      .filter(
        (
          entry,
        ): entry is { activity: Activity & { lat: number; lon: number }; index: number } =>
          typeof entry.activity.lat === "number" &&
          typeof entry.activity.lon === "number",
      );
  }, [activitiesData]);

  // Shared wall-clock spotlight: the same index every POI pane derives,
  // so map highlight + any sibling POI/photo cards stay in lockstep.
  // markerEntries and the hook's list apply the same has-coords filter in
  // the same feed order, so the index maps 1:1.
  const { index: spot } = useSpotlight();

  const home: [number, number] | null =
    gps?.latitude != null && gps?.longitude != null
      ? [gps.latitude, gps.longitude]
      : null;

  const spotEntry = markerEntries.length
    ? markerEntries[spot % markerEntries.length]
    : null;

  const center: [number, number] | null =
    home ??
    (spotEntry ? [spotEntry.activity.lat, spotEntry.activity.lon] : null);

  if (!center) {
    return (
      <div className="pane">
        <div className="pane-empty">Waiting for GPS…</div>
      </div>
    );
  }

  const panTarget: [number, number] = spotEntry
    ? [spotEntry.activity.lat, spotEntry.activity.lon]
    : center;
  const spotColor = spotEntry ? categoryColor(spotEntry.activity.category) : "";
  const spotLabel = spotEntry
    ? CATEGORY_LABELS[spotEntry.activity.category ?? ""] ?? "Unique"
    : "";
  const spotDrive = spotEntry ? formatDrive(spotEntry.activity) : "";

  return (
    <div className="pane pane-borderless map-explorer-pane">
      <MapContainer
        center={center}
        zoom={13}
        zoomControl={false}
        attributionControl={false}
        dragging={false}
        scrollWheelZoom={false}
        doubleClickZoom={false}
        touchZoom={false}
        keyboard={false}
      >
        <TileLayer
          key={night ? "night-tiles" : "day-tiles"}
          url={night ? DARK_TILES : SATELLITE_TILES}
          maxZoom={19}
          maxNativeZoom={night ? DARK_MAX_NATIVE_ZOOM : 19}
        />
        {night && (
          <TileLayer url={DARK_LABELS} maxZoom={19} maxNativeZoom={DARK_MAX_NATIVE_ZOOM} />
        )}
        <PanTo lat={panTarget[0]} lon={panTarget[1]} />
        {home && <Marker position={home} icon={homeIcon()} />}
        {spotEntry && (
          <Marker
            key={`ring-${spotEntry.index}`}
            position={[spotEntry.activity.lat, spotEntry.activity.lon]}
            icon={ringIcon(spotColor)}
            zIndexOffset={900}
            interactive={false}
          />
        )}
        {markerEntries.map(({ activity, index }) => (
          <Marker
            key={`${index}-${activity.name ?? ""}`}
            position={[activity.lat, activity.lon]}
            icon={numberIcon(index, activity.category, spotEntry?.index === index)}
            zIndexOffset={spotEntry?.index === index ? 1000 : 0}
          />
        ))}
      </MapContainer>
      <MapCredit of={night ? "dark" : "satellite"} />
      {spotEntry && (
        <div className="me-card" key={`card-${spot}`}>
          {spotEntry.activity.photo_url && (
            <div
              className="me-thumb"
              style={{
                backgroundImage: cssUrl(spotEntry.activity.photo_url),
              }}
            />
          )}
          <div className="me-info">
            <div className="me-name">{spotEntry.activity.name}</div>
            {spotDrive && <div className="me-drive">🚗 {spotDrive}</div>}
            <span
              className="me-chip"
              style={{ background: `${spotColor}33`, color: spotColor }}
            >
              {spotLabel}
            </span>
          </div>
        </div>
      )}
      <style>{`
        .map-explorer-pane {
          position: relative;
          border-radius: var(--radius);
          overflow: hidden;
        }
        .map-explorer-pane .custom-marker { background: none; border: none; }
        .map-explorer-pane .center-marker { width: 4vh; height: 5vh; }
        .map-explorer-pane .center-marker svg { width: 100%; height: 100%; filter: drop-shadow(0 0.3vh 0.5vh rgba(0, 0, 0, 0.5)); }
        .map-explorer-pane .marker-pin { filter: drop-shadow(0 2px 4px rgba(0, 0, 0, 0.5)); }
        .map-explorer-pane .me-pin-highlight { filter: drop-shadow(0 2px 6px rgba(0, 0, 0, 0.7)); }
        .map-explorer-pane .leaflet-control-attribution { display: none; }
        /* The card has the lower corners: the credit goes to an upper one */
        .map-explorer-pane .map-credit > p { top: 0; bottom: auto; }
        .map-explorer-pane .me-ring {
          width: 100%; height: 100%;
          border-radius: 50%;
          border: 3px solid #fff;
          animation: me-pulse 1.6s ease-out infinite;
        }
        @keyframes me-pulse {
          0% { transform: scale(0.45); opacity: 0.9; }
          100% { transform: scale(1.35); opacity: 0; }
        }
        .me-card {
          position: absolute;
          right: 1.4vh; bottom: 1.4vh;
          width: 35%;
          z-index: 1000;
          display: flex; gap: 1.2vh;
          padding: 1.2vh;
          border-radius: var(--radius);
          background: rgba(12, 12, 24, 0.85);
          border: 1px solid var(--panel-border);
          backdrop-filter: blur(6px);
          box-shadow: 0 0.6vh 2vh rgba(0, 0, 0, 0.45);
          animation: me-card-in 0.5s ease-out both;
        }
        @keyframes me-card-in {
          from { opacity: 0; transform: translateY(1vh); }
          to { opacity: 1; transform: translateY(0); }
        }
        .me-thumb {
          flex: 0 0 32%;
          min-height: 8vh;
          border-radius: calc(var(--radius) - 6px);
          background-size: cover;
          background-position: center;
        }
        .me-info {
          flex: 1; min-width: 0;
          display: flex; flex-direction: column;
          gap: 0.5vh;
        }
        .me-name {
          font-size: 2vh; font-weight: 600; color: #fff; line-height: 1.2;
          display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical;
          overflow: hidden;
        }
        .me-drive { font-size: 1.5vh; color: rgba(255, 255, 255, 0.7); }
        .me-chip {
          align-self: flex-start;
          margin-top: auto;
          font-size: 1.1vh; text-transform: uppercase; letter-spacing: 0.12em;
          font-weight: 600; white-space: nowrap;
          padding: 0.4vh 1vh; border-radius: 2vh;
        }
        /* Tall boxes: dock the spotlight as a full-width bottom strip. */
        @container (aspect-ratio < 1) {
          .me-card {
            left: 0; right: 0; bottom: 0;
            width: 100%; height: 30%;
            border-radius: 0;
            border-left: none; border-right: none; border-bottom: none;
          }
          .me-thumb { flex: 0 0 26%; min-height: 0; }
        }
      `}</style>
    </div>
  );
}
