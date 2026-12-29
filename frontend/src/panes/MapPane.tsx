/**
 * Map — Leaflet map with the rig's position (red home pin) and numbered
 * activity pins, ported from welcome.html's map section. Satellite tiles by
 * day, Esri dark gray at night.
 *
 * While PARKED the map follows the shared wall-clock spotlight
 * (lib/useSpotlight): it pans to the currently featured activity and pulses
 * a ring under its pin — so a poi-spotlight pane on the same screen and
 * this map always tell one story. While MOVING it tracks the rig instead.
 * Feeds: gps, motion, activities.
 */

import "leaflet/dist/leaflet.css";
import L from "leaflet";
import { useEffect, useState } from "react";
import { MapContainer, Marker, TileLayer, useMap } from "react-leaflet";

import { useFeed } from "../lib/useFeed";
import { useSpotlight } from "../lib/useSpotlight";
import { MapCredit } from "../lib/MapCredit";
import { DARK_LABELS, DARK_MAX_NATIVE_ZOOM, DARK_TILES, SATELLITE_TILES } from "../lib/mapTiles";
import { isNightTime } from "../lib/theme";

interface MotionData {
  is_moving?: boolean;
}

interface GpsData {
  latitude?: number;
  longitude?: number;
  speed?: number;
  speed_mph?: number;
  source?: string;
}

const CATEGORY_COLORS: Record<string, string> = {
  restaurant: "#ff6b6b",
  outdoor: "#4ecdc4",
  kids: "#a855f7",
  museum: "#f59e0b",
  unique: "#10b981",
};

/** Red teardrop pin marking the Airstream's position (welcome.html style). */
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

/** Numbered category-colored pin (activities.html style). */
function numberIcon(index: number, category?: string): L.DivIcon {
  const color = CATEGORY_COLORS[category ?? ""] ?? CATEGORY_COLORS.unique;
  return L.divIcon({
    className: "custom-marker",
    html: `<div class="marker-pin">
      <svg viewBox="0 0 30 45" width="32" height="48" xmlns="http://www.w3.org/2000/svg">
        <path d="M15 0C6.75 0 0 6.75 0 15c0 11.25 15 30 15 30s15-18.75 15-30c0-8.25-6.75-15-15-15z" fill="${color}" stroke="white" stroke-width="1.5"/>
        <circle cx="15" cy="13" r="10" fill="rgba(255,255,255,0.9)"/>
        <text x="15" y="17" text-anchor="middle" fill="${color}" font-size="12" font-weight="bold" font-family="Arial, sans-serif">${index}</text>
      </svg>
    </div>`,
    iconSize: [32, 48],
    iconAnchor: [16, 48],
  });
}

/** Pulsing highlight ring rendered under the spotlighted pin. */
function ringIcon(color: string): L.DivIcon {
  return L.divIcon({
    className: "custom-marker",
    html: `<div class="mp-ring" style="border-color: ${color}"></div>`,
    iconSize: [44, 44],
    iconAnchor: [22, 22],
  });
}

/** Frames the rig, and the spotlighted POI when there is one, so both pins
 *  are visible; otherwise just centers on the rig. */
function FitView({
  homeLat,
  homeLon,
  spotLat,
  spotLon,
}: {
  homeLat: number;
  homeLon: number;
  spotLat: number | null;
  spotLon: number | null;
}) {
  const map = useMap();
  useEffect(() => {
    // Re-measure after layout settles — fixes blank-map-on-init when Leaflet
    // mounts before the grid slot has established dimensions.
    const timer = window.setTimeout(() => {
      map.invalidateSize();
      if (spotLat != null && spotLon != null) {
        map.fitBounds(
          [
            [homeLat, homeLon],
            [spotLat, spotLon],
          ],
          { padding: [48, 48], maxZoom: 14, animate: true, duration: 1.0 },
        );
      } else {
        map.setView([homeLat, homeLon], 13, { animate: true, duration: 1.0 });
      }
    }, 100);
    return () => clearTimeout(timer);
  }, [map, homeLat, homeLon, spotLat, spotLon]);
  return null;
}

export function MapPane() {
  const gps = useFeed<GpsData>("gps");
  const motion = useFeed<MotionData>("motion");
  const spotlight = useSpotlight();

  // Re-evaluate day/night every minute so tiles flip at 8pm / 7am.
  const [night, setNight] = useState(() => isNightTime());
  useEffect(() => {
    const timer = window.setInterval(() => setNight(isNightTime()), 60_000);
    return () => clearInterval(timer);
  }, []);

  if (gps?.latitude == null || gps?.longitude == null) {
    return (
      <div className="pane">
        <div className="pane-empty">Waiting for GPS…</div>
      </div>
    );
  }

  const lat = gps.latitude;
  const lon = gps.longitude;

  // Parked + spotlight available: follow the shared spotlight (synced with
  // any poi-spotlight pane on screen). Moving: track the rig.
  const spot =
    motion?.is_moving !== true && spotlight.activity ? spotlight.activity : null;
  const spotColor = spot
    ? CATEGORY_COLORS[spot.category ?? ""] ?? CATEGORY_COLORS.unique
    : "";

  return (
    <div className="pane pane-borderless map-pane">
      <MapContainer
        center={[lat, lon]}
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
        <FitView
          homeLat={lat}
          homeLon={lon}
          spotLat={spot?.lat ?? null}
          spotLon={spot?.lon ?? null}
        />
        {/* Only two pins: the rig, and the spotlighted POI. */}
        <Marker position={[lat, lon]} icon={homeIcon()} />
        {spot && spot.lat != null && spot.lon != null && (
          <>
            <Marker
              key={`ring-${spotlight.index}`}
              position={[spot.lat, spot.lon]}
              icon={ringIcon(spotColor)}
              zIndexOffset={900}
              interactive={false}
            />
            <Marker
              key={`spot-${spotlight.index}`}
              position={[spot.lat, spot.lon]}
              icon={numberIcon(spotlight.index + 1, spot.category)}
              zIndexOffset={1000}
            />
          </>
        )}
      </MapContainer>
      <MapCredit of={night ? "dark" : "satellite"} />
      <style>{`
        .map-pane { position: relative; border-radius: var(--radius); overflow: hidden; }
        .map-pane .custom-marker { background: none; border: none; }
        .map-pane .center-marker { width: 4vh; height: 5vh; }
        .map-pane .center-marker svg { width: 100%; height: 100%; filter: drop-shadow(0 0.3vh 0.5vh rgba(0, 0, 0, 0.5)); }
        .map-pane .marker-pin { filter: drop-shadow(0 2px 4px rgba(0, 0, 0, 0.5)); }
        .map-pane .leaflet-control-attribution { display: none; }
        .map-pane .mp-ring {
          width: 100%; height: 100%;
          border-radius: 50%;
          border: 3px solid #fff;
          animation: mp-pulse 1.6s ease-out infinite;
        }
        @keyframes mp-pulse {
          0% { transform: scale(0.45); opacity: 0.9; }
          100% { transform: scale(1.35); opacity: 0; }
        }
      `}</style>
    </div>
  );
}
