/**
 * Motion speed — ported from dashboards/motion.html's left panel. Pulsing
 * "IN MOTION" badge, giant gradient speed readout, location name, and decimal
 * coordinates. Feeds: motion, gps, nearby-place.
 *
 * The place's name is looked up only while standing still (server/spool/feeds.py),
 * so under way it is that of the last stop, and the pane says so.
 */

import { useFeed } from "../lib/useFeed";

interface MotionData {
  is_moving?: boolean;
  speed_mph?: number | null;
}

interface GpsData {
  latitude?: number;
  longitude?: number;
  speed_mph?: number | null;
}

interface NearbyPlaceData {
  place?: {
    name?: string;
  };
}

function formatCoord(value: number, isLat: boolean): string {
  const dir = isLat ? (value >= 0 ? "N" : "S") : (value >= 0 ? "E" : "W");
  return `${Math.abs(value).toFixed(4)}° ${dir}`;
}

export function MotionSpeedPane() {
  const motion = useFeed<MotionData>("motion");
  const gps = useFeed<GpsData>("gps");
  const nearbyPlace = useFeed<NearbyPlaceData>("nearby-place");

  if (!gps && !motion) {
    return (
      <div className="pane">
        <div className="pane-empty">Waiting for GPS…</div>
      </div>
    );
  }

  const speed = gps?.speed_mph ?? motion?.speed_mph ?? 0;
  const isMoving = motion?.is_moving ?? speed > 1;
  const locationName = nearbyPlace?.place?.name || "Locating…";

  return (
    <div className="pane motion-speed-pane">
      <div className={`ms-badge ${isMoving ? "ms-moving" : "ms-stopped"}`}>
        <span className="ms-dot" />
        <span className="ms-badge-text">{isMoving ? "In Motion" : "Stopped"}</span>
      </div>
      <div className="ms-speed">
        <div className="ms-speed-value">{Math.round(speed)}</div>
        <div className="ms-speed-unit">MPH</div>
      </div>
      <div className="ms-location">
        <div className="ms-location-label">{isMoving ? "Last Stop" : "Current Location"}</div>
        <div className="ms-location-name">{locationName}</div>
        {gps?.latitude != null && gps?.longitude != null && (
          <div className="ms-coords">
            <span>{formatCoord(gps.latitude, true)}</span>
            <span>{formatCoord(gps.longitude, false)}</span>
          </div>
        )}
      </div>
      <style>{`
        .motion-speed-pane {
          align-items: center;
          justify-content: center;
          gap: 2.5vh;
          text-align: center;
        }
        .ms-badge {
          display: flex; align-items: center; gap: 1.2vh;
          padding: 1vh 2.5vh; border-radius: 5vh;
        }
        .ms-badge.ms-moving {
          background: rgba(74, 222, 128, 0.15);
          border: 2px solid rgba(74, 222, 128, 0.4);
          animation: ms-pulse 2s ease-in-out infinite;
        }
        .ms-badge.ms-stopped {
          background: rgba(255, 255, 255, 0.06);
          border: 2px solid var(--panel-border);
        }
        @keyframes ms-pulse {
          0%, 100% { box-shadow: 0 0 0 0 rgba(74, 222, 128, 0.4); }
          50% { box-shadow: 0 0 3vh 1vh rgba(74, 222, 128, 0.2); }
        }
        .ms-dot {
          width: 1.6vh; height: 1.6vh; border-radius: 50%;
          background: var(--text-secondary);
        }
        .ms-moving .ms-dot {
          background: #4ade80;
          animation: ms-blink 1s ease-in-out infinite;
        }
        @keyframes ms-blink {
          0%, 100% { opacity: 1; }
          50% { opacity: 0.5; }
        }
        .ms-badge-text {
          font-size: 2vh; font-weight: 600; letter-spacing: 0.3em;
          text-transform: uppercase; color: var(--text-secondary);
        }
        .ms-moving .ms-badge-text { color: #4ade80; }
        .ms-speed-value {
          font-size: 16vh; font-weight: 800; line-height: 1;
          background: linear-gradient(180deg, #fff 0%, #a78bfa 100%);
          -webkit-background-clip: text;
          background-clip: text;
          -webkit-text-fill-color: transparent;
          text-shadow: 0 0 10vh rgba(167, 139, 250, 0.3);
        }
        .ms-speed-unit {
          font-size: 3.2vh; font-weight: 400; color: var(--text-secondary);
          letter-spacing: 0.2em; margin-top: 0.5vh;
        }
        .ms-location {
          padding: 1.8vh 3vh;
          background: rgba(255, 255, 255, 0.03);
          border: 1px solid var(--panel-border);
          border-radius: 2vh;
          max-width: 100%;
        }
        .ms-location-label {
          font-size: 1.4vh; color: var(--text-secondary);
          letter-spacing: 0.3em; text-transform: uppercase; margin-bottom: 0.8vh;
        }
        .ms-location-name {
          font-size: 3vh; font-weight: 600; color: var(--text-primary);
          overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
        }
        .ms-coords {
          display: flex; justify-content: center; gap: 3vh;
          margin-top: 1.2vh; font-size: 1.6vh; color: var(--text-secondary);
          font-variant-numeric: tabular-nums;
        }

        /* Short boxes: compress vertically (container-relative units so the
           pane fits its own box regardless of viewport height). */
        @container (max-height: 400px) {
          .motion-speed-pane { gap: 2cqh; }
          .ms-badge { padding: 1.5cqh 5cqh; gap: 2cqh; }
          .ms-dot { width: 3cqh; height: 3cqh; }
          .ms-badge-text { font-size: 4.5cqh; }
          .ms-speed-value { font-size: 34cqh; }
          .ms-speed-unit { font-size: 6.5cqh; margin-top: 0; }
          .ms-location { padding: 3cqh 6cqh; border-radius: 4cqh; }
          .ms-location-label { font-size: 3.5cqh; margin-bottom: 1cqh; }
          .ms-location-name { font-size: 7cqh; }
          .ms-coords { margin-top: 1.5cqh; font-size: 4.5cqh; gap: 6cqh; }
        }
      `}</style>
    </div>
  );
}
