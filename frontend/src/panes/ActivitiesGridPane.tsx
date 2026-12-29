/**
 * Activities grid — ported from dashboards/activities.html. A 3x3 grid of
 * activity tiles with a small Leaflet map in the center cell showing
 * numbered pins that match the tile badges. Rotates through pages of 8
 * activities every 30 seconds. Feeds: activities, gps.
 */

import "leaflet/dist/leaflet.css";
import L from "leaflet";
import { useEffect, useMemo, useState } from "react";
import { MapContainer, Marker, TileLayer, useMap } from "react-leaflet";

import { cssUrl } from "../lib/cssUrl";
import { MapCredit } from "../lib/MapCredit";
import { DARK_LABELS, DARK_MAX_NATIVE_ZOOM, DARK_TILES } from "../lib/mapTiles";
import { useFeed } from "../lib/useFeed";

interface Activity {
  name?: string;
  category?: string;
  lat?: number;
  lon?: number;
  distance?: string | number;
  drive_time?: string | number | null;
  description?: string;
  stars?: number;
  photo_url?: string;
  photo_source?: string;
}

interface ActivitiesData {
  location_name?: string;
  location_sub?: string;
  activities?: Activity[];
}

interface GpsData {
  latitude?: number;
  longitude?: number;
}

const SLOTS_PER_PAGE = 8;
const ROTATION_INTERVAL = 30_000;

const CATEGORY_COLORS: Record<string, string> = {
  restaurant: "#ff6b6b",
  outdoor: "#4ecdc4",
  kids: "#a855f7",
  museum: "#f59e0b",
  unique: "#10b981",
  memory: "#ec4899",
};

const CATEGORY_ICONS: Record<string, string> = {
  restaurant: "🍽️",
  outdoor: "🌲",
  kids: "🎮",
  museum: "🏛️",
  unique: "✨",
  memory: "📷",
};

const CATEGORY_LABELS: Record<string, string> = {
  restaurant: "Restaurant",
  outdoor: "Outdoor",
  kids: "Kids",
  museum: "Museum",
  unique: "Unique",
  memory: "Your Photos",
};

function categoryColor(category?: string): string {
  return CATEGORY_COLORS[category ?? ""] ?? CATEGORY_COLORS.unique;
}

function renderStars(rating: number): string {
  const stars = Math.round(rating * 2) / 2;
  const full = Math.floor(stars);
  const half = stars % 1 !== 0;
  const empty = 5 - full - (half ? 1 : 0);
  return "★".repeat(full) + (half ? "½" : "") + "☆".repeat(Math.max(0, empty));
}

/** Numbered category-colored pin (same style as MapPane). */
function numberIcon(index: number, category?: string): L.DivIcon {
  const color = categoryColor(category);
  return L.divIcon({
    className: "custom-marker",
    html: `<div class="marker-pin">
      <svg viewBox="0 0 30 45" width="28" height="42" xmlns="http://www.w3.org/2000/svg">
        <path d="M15 0C6.75 0 0 6.75 0 15c0 11.25 15 30 15 30s15-18.75 15-30c0-8.25-6.75-15-15-15z" fill="${color}" stroke="white" stroke-width="1.5"/>
        <circle cx="15" cy="13" r="10" fill="rgba(255,255,255,0.9)"/>
        <text x="15" y="17" text-anchor="middle" fill="${color}" font-size="12" font-weight="bold" font-family="Arial, sans-serif">${index}</text>
      </svg>
    </div>`,
    iconSize: [28, 42],
    iconAnchor: [14, 42],
  });
}

/** White circle with blue ring marking the rig (activities.html style). */
function homeIcon(): L.DivIcon {
  return L.divIcon({
    className: "custom-marker",
    html: `<div class="ag-home-marker"></div>`,
    iconSize: [22, 22],
    iconAnchor: [11, 11],
  });
}

/** Fits the map to show home + all visible activity pins. Re-fits whenever
 *  the map container resizes (packer can hand the pane any box size).
 *  Also used by the LCARS photo board's map (lcars/LcarsBoardMapPane). */
export function FitBounds({
  positions,
  maxZoom = 13,
  padding,
}: {
  positions: [number, number][];
  /** The closest the map goes in for pins that are near each other. */
  maxZoom?: number;
  /** Room to leave around the pins, in pixels, in place of a fifth of
   *  their spread: for pins that stand above their place. */
  padding?: { top: number; side: number; bottom: number };
}) {
  const map = useMap();
  const key = JSON.stringify(positions);
  useEffect(() => {
    // animate:false — this re-runs on every feed poll (GPS jitter changes
    // `key`) and an animated fitBounds keeps getting cancelled before it
    // lands, leaving the map stuck at the initial zoom with pins off-view.
    const fit = () => {
      map.invalidateSize();
      if (positions.length >= 2) {
        if (padding) {
          map.fitBounds(L.latLngBounds(positions), {
            maxZoom,
            animate: false,
            paddingTopLeft: [padding.side, padding.top],
            paddingBottomRight: [padding.side, padding.bottom],
          });
        } else {
          map.fitBounds(L.latLngBounds(positions).pad(0.2), {
            maxZoom,
            animate: false,
          });
        }
      } else if (positions.length === 1) {
        map.setView(positions[0], 12, { animate: false });
      }
    };
    const timer = window.setTimeout(fit, 100);
    const observer = new ResizeObserver(fit);
    observer.observe(map.getContainer());
    return () => {
      clearTimeout(timer);
      observer.disconnect();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [map, key]);
  return null;
}

/** Miles for a number (family photos carry the bare figure). Places say
 *  "13 min drive" here: left out when the drive time is shown anyway. */
function formatDistance(
  distance: string | number | undefined,
  driveTime: string,
): string {
  if (typeof distance === "number") return `${distance.toFixed(1)} mi`;
  return driveTime && distance?.endsWith("drive") ? "" : (distance ?? "");
}

function formatDriveTime(value: string | number | null | undefined): string {
  if (value == null || value === "") return "";
  return typeof value === "number" ? `${Math.round(value)} min` : String(value);
}

export function ActivitiesGridPane() {
  const activitiesData = useFeed<ActivitiesData>("activities");
  const gps = useFeed<GpsData>("gps");

  // Deduplicate by name (mirrors activities.html).
  const allActivities = useMemo(() => {
    const seen = new Set<string>();
    return (activitiesData?.activities ?? []).filter((a) => {
      const name = a.name ?? "";
      if (seen.has(name)) return false;
      seen.add(name);
      return true;
    });
  }, [activitiesData]);

  // Rotate pages of 8 every 30s when there are more than 8 activities.
  const [page, setPage] = useState(0);
  const pageCount = Math.max(1, Math.ceil(allActivities.length / SLOTS_PER_PAGE));
  useEffect(() => {
    if (pageCount <= 1) return;
    const timer = window.setInterval(
      () => setPage((p) => (p + 1) % pageCount),
      ROTATION_INTERVAL,
    );
    return () => clearInterval(timer);
  }, [pageCount]);

  const visible = useMemo(() => {
    const start = (page % pageCount) * SLOTS_PER_PAGE;
    return allActivities.slice(start, start + SLOTS_PER_PAGE);
  }, [allActivities, page, pageCount]);

  const markerEntries = visible
    .map((activity, i) => ({ activity, index: i + 1 }))
    .filter(
      (
        entry,
      ): entry is { activity: Activity & { lat: number; lon: number }; index: number } =>
        typeof entry.activity.lat === "number" &&
        typeof entry.activity.lon === "number",
    );

  const home: [number, number] | null =
    gps?.latitude != null && gps?.longitude != null
      ? [gps.latitude, gps.longitude]
      : null;
  const bounds: [number, number][] = [
    ...(home ? [home] : []),
    ...markerEntries.map(
      (e) => [e.activity.lat, e.activity.lon] as [number, number],
    ),
  ];
  const mapCenter = home ?? bounds[0] ?? null;

  if (!allActivities.length) {
    return (
      <div className="pane">
        <div className="pane-empty">Waiting for activities…</div>
      </div>
    );
  }

  const renderTile = (activity: Activity | undefined, slot: number) => {
    if (!activity) {
      return (
        <div className="ag-tile ag-tile-placeholder" key={`empty-${slot}`}>
          <div className="ag-placeholder-icon">✨</div>
          <div className="ag-placeholder-text">More coming…</div>
        </div>
      );
    }
    const category = activity.category ?? "unique";
    const color = categoryColor(category);
    const icon = CATEGORY_ICONS[category] ?? "📍";
    const label = CATEGORY_LABELS[category] ?? "Unique";
    const driveTime = formatDriveTime(activity.drive_time);
    const distance = formatDistance(activity.distance, driveTime);
    return (
      <div
        className={`ag-tile${activity.photo_url ? " ag-has-photo" : ""}`}
        style={{
          borderTopColor: color,
          backgroundImage: activity.photo_url
            ? cssUrl(activity.photo_url)
            : undefined,
        }}
        key={`${activity.name}-${slot}`}
      >
        <div className="ag-tile-inner">
          <div className="ag-tile-header">
            <span className="ag-tile-icon">{icon}</span>
            <span
              className="ag-tile-number"
              style={{ color, boxShadow: `0 0 0 max(1.5px, 0.35cqh) ${color}` }}
            >
              {slot + 1}
            </span>
          </div>
          <div className="ag-tile-name">{activity.name}</div>
          {activity.stars != null && (
            <div className="ag-tile-stars">
              {renderStars(activity.stars)}{" "}
              <span className="ag-star-num">{activity.stars}</span>
            </div>
          )}
          <div className="ag-tile-description">{activity.description ?? ""}</div>
          <div className="ag-tile-footer">
            <span className="ag-tile-distance">
              {[distance && `📍 ${distance}`, driveTime && `🚗 ${driveTime}`]
                .filter(Boolean)
                .join(" · ")}
              {activity.photo_url && activity.photo_source ? (
                <> · 📷 {activity.photo_source}</>
              ) : null}
            </span>
            <span
              className="ag-tile-type"
              style={{ background: `${color}33`, color }}
            >
              {icon} {label}
            </span>
          </div>
        </div>
      </div>
    );
  };

  // Grid order: tiles 0-3, map (center), tiles 4-7.
  return (
    <div className="pane pane-borderless activities-grid-pane">
      {visible.slice(0, 4).map((a, i) => renderTile(a, i))}
      {visible.length < 4 &&
        Array.from({ length: 4 - visible.length }, (_, i) =>
          renderTile(undefined, visible.length + i),
        )}
      <div className="ag-tile ag-map-tile">
        {mapCenter ? (
          <MapContainer
            center={mapCenter}
            zoom={12}
            zoomControl={false}
            attributionControl={false}
            dragging={false}
            scrollWheelZoom={false}
            doubleClickZoom={false}
            touchZoom={false}
            keyboard={false}
          >
            <TileLayer url={DARK_TILES} maxZoom={19} maxNativeZoom={DARK_MAX_NATIVE_ZOOM} />
            <TileLayer url={DARK_LABELS} maxZoom={19} maxNativeZoom={DARK_MAX_NATIVE_ZOOM} />
            <FitBounds positions={bounds} />
            {home && <Marker position={home} icon={homeIcon()} />}
            {markerEntries.map(({ activity, index }) => (
              <Marker
                key={`${index}-${activity.name ?? ""}`}
                position={[activity.lat, activity.lon]}
                icon={numberIcon(index, activity.category)}
              />
            ))}
          </MapContainer>
        ) : (
          <div className="pane-empty">Waiting for GPS…</div>
        )}
        {mapCenter && <MapCredit of="dark" />}
      </div>
      {Array.from({ length: 4 }, (_, i) => renderTile(visible[4 + i], 4 + i))}
      <style>{`
        .activities-grid-pane {
          display: grid;
          grid-template-columns: repeat(3, minmax(0, 1fr));
          grid-template-rows: repeat(3, minmax(0, 1fr));
          gap: clamp(4px, 0.8cqh, 10px);
        }
        /* Half-screen-ish boxes: 2x2 with the map in one cell (3 tiles + map). */
        @container (max-width: 1000px) and (aspect-ratio >= 1) {
          .activities-grid-pane {
            grid-template-columns: repeat(2, minmax(0, 1fr));
            grid-template-rows: repeat(2, minmax(0, 1fr));
          }
          .activities-grid-pane > .ag-tile:nth-child(4),
          .activities-grid-pane > .ag-tile:nth-child(n + 6) {
            display: none;
          }
        }
        /* Tall boxes: map on top (~40%), 2-column tile list below. */
        @container (aspect-ratio < 1) {
          .activities-grid-pane {
            grid-template-columns: repeat(2, minmax(0, 1fr));
            grid-template-rows: 38% repeat(4, minmax(0, 1fr));
          }
          .activities-grid-pane > .ag-map-tile {
            order: -1;
            grid-column: 1 / -1;
          }
        }
        .ag-tile {
          position: relative;
          min-width: 0; min-height: 0;
          border-radius: var(--radius);
          overflow: hidden;
          background: linear-gradient(145deg, #16162a 0%, #1e1e3a 100%);
          border: 1px solid var(--panel-border);
          border-top: clamp(2px, 0.3cqh, 4px) solid transparent;
        }
        .ag-has-photo { background-size: cover; background-position: center; }
        .ag-has-photo::after {
          content: '';
          position: absolute; inset: 0;
          background: linear-gradient(to bottom, rgba(10,10,15,0.7) 0%, rgba(10,10,15,0.85) 50%, rgba(10,10,15,0.95) 100%);
        }
        .ag-tile-inner {
          position: relative; z-index: 1;
          height: 100%;
          display: flex; flex-direction: column;
          min-height: 0; overflow: hidden;
          padding: clamp(4px, 1.2cqh, 12px);
        }
        .ag-tile-header {
          display: flex; align-items: center; flex-shrink: 0;
          gap: clamp(4px, 1cqh, 10px); margin-bottom: clamp(2px, 0.8cqh, 8px);
        }
        .ag-tile-icon { font-size: clamp(11px, 2.6cqh, 24px); line-height: 1; filter: drop-shadow(0 2px 4px rgba(0,0,0,0.3)); }
        .ag-tile-number {
          width: clamp(12px, 2.6cqh, 22px); height: clamp(12px, 2.6cqh, 22px); border-radius: 50%;
          display: flex; align-items: center; justify-content: center;
          font-weight: 700; font-size: clamp(8px, 1.4cqh, 12px); background: white;
        }
        .ag-tile-name {
          font-size: clamp(9px, 1.9cqh, 17px); font-weight: 600; color: #fff; line-height: 1.2;
          margin-bottom: clamp(1px, 0.5cqh, 5px); flex-shrink: 0;
          display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical;
          overflow: hidden;
        }
        .ag-tile-stars {
          font-size: clamp(7px, 1.4cqh, 13px); color: #fbbf24;
          margin-bottom: clamp(1px, 0.4cqh, 4px); flex-shrink: 0;
        }
        .ag-star-num { font-size: clamp(6px, 1.2cqh, 11px); color: rgba(255, 255, 255, 0.5); margin-left: 0.4em; }
        .ag-tile-description {
          font-size: clamp(8px, 1.5cqh, 14px); color: rgba(255, 255, 255, 0.75); line-height: 1.4;
          flex: 1; min-height: 0;
          display: -webkit-box; -webkit-line-clamp: 3; -webkit-box-orient: vertical;
          overflow: hidden;
        }
        .ag-tile-footer {
          display: flex; justify-content: space-between; align-items: center;
          gap: clamp(2px, 0.5cqh, 5px); margin-top: clamp(1px, 0.6cqh, 6px); flex-shrink: 0;
        }
        .ag-tile-distance {
          font-size: clamp(7px, 1.3cqh, 12px); color: rgba(255, 255, 255, 0.4);
          white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
        }
        .ag-tile-type {
          font-size: clamp(6px, 1.1cqh, 10px); text-transform: uppercase; letter-spacing: 0.12em;
          padding: clamp(1px, 0.4cqh, 4px) clamp(3px, 1cqh, 9px);
          border-radius: 999px; font-weight: 600; white-space: nowrap;
        }
        .ag-tile-placeholder {
          display: flex; flex-direction: column; align-items: center; justify-content: center;
          color: rgba(255, 255, 255, 0.4);
        }
        .ag-placeholder-icon { font-size: clamp(14px, 4cqh, 34px); margin-bottom: clamp(2px, 0.8cqh, 8px); opacity: 0.5; }
        .ag-placeholder-text { font-size: clamp(8px, 1.6cqh, 14px); }
        .ag-map-tile { border: 2px solid rgba(255, 255, 255, 0.1); }
        .ag-map-tile .leaflet-container { border-radius: 0; }
        .activities-grid-pane .custom-marker { background: none; border: none; }
        .activities-grid-pane .marker-pin { filter: drop-shadow(0 2px 4px rgba(0,0,0,0.5)); }
        .activities-grid-pane .ag-home-marker {
          width: 16px; height: 16px; background: #fff;
          border: 3px solid #3b82f6; border-radius: 50%;
          box-shadow: 0 0 0 3px rgba(59, 130, 246, 0.3), 0 3px 9px rgba(0,0,0,0.3);
        }
        .activities-grid-pane .leaflet-control-attribution { display: none; }
      `}</style>
    </div>
  );
}
