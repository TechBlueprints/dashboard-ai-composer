/**
 * POI spotlight — one nearby activity as a hero card: full-bleed photo
 * with a dark bottom gradient, big name bottom-left, drive time below it,
 * photo-source chip bottom-center, category chip bottom-right, 1s
 * cross-fade between cards (name-only cards over the dark gradient when an
 * activity has no photo).
 *
 * The featured activity comes from the shared wall-clock spotlight
 * (lib/useSpotlight), so a map pane on the same screen highlights the SAME
 * POI at the same time. Feed: activities.
 */

import { useEffect, useRef, useState } from "react";

import { cssUrl } from "../lib/cssUrl";
import { useSpotlight } from "../lib/useSpotlight";

interface Activity {
  name?: string;
  category?: string;
  distance?: string | number;
  drive_time?: string | number | null;
  description?: string;
  photo_url?: string;
  photo_source?: string;
  video_url?: string;
}

const FADE_MS = 1_000;

// Slow Ken Burns drift is parked for now (see kb-* keyframes below). Flip to
// true to re-enable it on the blurred backdrop layer.
const ENABLE_DRIFT = false;

const CATEGORY_COLORS: Record<string, string> = {
  restaurant: "#ff6b6b",
  outdoor: "#4ecdc4",
  kids: "#a855f7",
  museum: "#f59e0b",
  unique: "#10b981",
  memory: "#ec4899",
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

// Pick a Ken Burns drift variant deterministically from the photo URL, so each
// photo gets a stable-but-varied pan direction ("misc angle") across renders.
function kenBurnsClass(seed?: string): string {
  let h = 0;
  const s = seed ?? "";
  for (let i = 0; i < s.length; i++) h = (h * 31 + s.charCodeAt(i)) >>> 0;
  return `kb-${(h % 6) + 1}`;
}

function formatDrive(activity: Activity): string {
  const dt = activity.drive_time;
  if (typeof dt === "number") return `${Math.round(dt)} min drive`;
  if (typeof dt === "string" && dt) return dt;
  if (typeof activity.distance === "string" && activity.distance)
    return activity.distance;
  return "";
}

// A live/motion photo plays like an iOS live photo: still during the card's
// fade-in, then the clip runs MAX_PLAYS times and settles back on the still.
const MAX_PLAYS = 3;

function SpotlightVideo({
  videoUrl,
  poster,
  fadeIn,
}: {
  videoUrl: string;
  poster?: string;
  fadeIn: boolean;
}) {
  const ref = useRef<HTMLVideoElement>(null);
  const plays = useRef(0);
  const [done, setDone] = useState(false);

  useEffect(() => {
    plays.current = 0;
    setDone(false);
    // Start only once the card has finished fading in (poster shows until then).
    const timer = window.setTimeout(
      () => ref.current?.play().catch(() => {}),
      fadeIn ? FADE_MS : 0,
    );
    return () => clearTimeout(timer);
  }, [videoUrl, fadeIn]);

  if (done && poster) {
    return (
      <div
        className="ps-photo-fit"
        style={{ backgroundImage: cssUrl(poster) }}
      />
    );
  }
  return (
    <video
      ref={ref}
      className="ps-photo-video"
      src={videoUrl}
      poster={poster}
      muted
      playsInline
      preload="auto"
      onEnded={() => {
        plays.current += 1;
        if (plays.current >= MAX_PLAYS) setDone(true);
        else ref.current?.play().catch(() => {});
      }}
    />
  );
}

function SpotlightCard({
  activity,
  fadeIn,
}: {
  activity: Activity;
  fadeIn: boolean;
}) {
  const color = categoryColor(activity.category);
  const label = CATEGORY_LABELS[activity.category ?? ""] ?? "Unique";
  const drive = formatDrive(activity);
  return (
    <div className={`ps-card${fadeIn ? " ps-fade-in" : ""}`}>
      {activity.photo_url && (
        <>
          <div
            className={`ps-photo-blur ${ENABLE_DRIFT ? kenBurnsClass(activity.photo_url) : ""}`}
            style={{ backgroundImage: cssUrl(activity.photo_url) }}
          />
          {activity.video_url ? (
            // Live/motion photo or short clip — plays where the sharp fit
            // layer would sit, over the blurred still backdrop.
            <SpotlightVideo
              key={activity.video_url}
              videoUrl={activity.video_url}
              poster={activity.photo_url}
              fadeIn={fadeIn}
            />
          ) : (
            <div
              className="ps-photo-fit"
              style={{ backgroundImage: cssUrl(activity.photo_url) }}
            />
          )}
        </>
      )}
      <div className="ps-shade" />
      <div className="ps-bottom">
        <div className="ps-headline">
          <div className="ps-name">{activity.name}</div>
          {drive && <div className="ps-drive">📍 {drive}</div>}
          {activity.description && (
            <div className="ps-desc">{activity.description}</div>
          )}
        </div>
        <div className="ps-source">
          {activity.photo_source ? <span>📷 {activity.photo_source}</span> : null}
        </div>
        <span
          className="ps-chip"
          style={{ background: `${color}33`, color, borderColor: `${color}66` }}
        >
          {label}
        </span>
      </div>
    </div>
  );
}

export function PoiSpotlightPane() {
  // Shared wall-clock spotlight — same activity as the map pane, same moment.
  const { activities: items, index } = useSpotlight();

  // prev >= 0 while the 1s cross-fade from the previous card is in flight.
  const [prev, setPrev] = useState(-1);
  const lastIndex = useRef(index);

  useEffect(() => {
    if (index === lastIndex.current) return;
    setPrev(lastIndex.current);
    lastIndex.current = index;
    const timer = window.setTimeout(() => setPrev(-1), FADE_MS);
    return () => clearTimeout(timer);
  }, [index]);

  if (!items.length) {
    return (
      <div className="pane">
        <div className="pane-empty">Waiting for activities…</div>
      </div>
    );
  }

  const current = items[index % items.length];
  const previous = prev >= 0 ? items[prev % items.length] : null;

  return (
    <div className="pane pane-borderless poi-spotlight-pane">
      {previous && (
        <SpotlightCard activity={previous} fadeIn={false} key={`prev-${prev}`} />
      )}
      <SpotlightCard
        activity={current}
        fadeIn={previous != null}
        key={`cur-${index}`}
      />
      <style>{`
        .poi-spotlight-pane {
          position: relative;
          border-radius: var(--radius);
          overflow: hidden;
        }
        .ps-card {
          position: absolute; inset: 0;
          background: linear-gradient(145deg, #16162a 0%, #1e1e3a 100%);
        }
        /* Apple-style fit: the whole photo (fit to height or width, never
           cropped) sits sharp and centered over a blurred, zoomed copy of
           itself that fills the rest of the tile — no black letterbox bars.
           When the photo already fits the tile, the sharp copy covers the blur
           and it looks like a plain full-bleed photo. */
        .ps-photo-blur {
          position: absolute; inset: 0;
          background-size: cover;
          background-position: center;
          filter: blur(30px) saturate(1.1);
          transform: scale(1.2);          /* push blurred edges out of frame */
        }
        .ps-photo-fit {
          position: absolute; inset: 0;
          background-size: contain;
          background-position: center;
          background-repeat: no-repeat;
        }
        /* Video variant of the fit layer — same contain geometry. */
        .ps-photo-video {
          position: absolute; inset: 0;
          width: 100%; height: 100%;
          object-fit: contain;
        }
        /* Parked drift option (ENABLE_DRIFT): applied to .ps-photo-blur. */
        @keyframes kb-1 { from { transform: scale(1.08) translate(-3%, -2%); } to { transform: scale(1.20) translate(3%, 2%); } }
        @keyframes kb-2 { from { transform: scale(1.20) translate(3%, -2%); } to { transform: scale(1.08) translate(-3%, 2%); } }
        @keyframes kb-3 { from { transform: scale(1.10) translate(-3%, 2%); } to { transform: scale(1.22) translate(3%, -2%); } }
        @keyframes kb-4 { from { transform: scale(1.08) translate(0, -3.5%); } to { transform: scale(1.22) translate(0, 3.5%); } }
        @keyframes kb-5 { from { transform: scale(1.10) translate(-4%, 0); } to { transform: scale(1.20) translate(4%, 0); } }
        @keyframes kb-6 { from { transform: scale(1.22) translate(2%, 3%); } to { transform: scale(1.08) translate(-2%, -3%); } }
        .kb-1 { animation: kb-1 32s ease-in-out infinite alternate; }
        .kb-2 { animation: kb-2 36s ease-in-out infinite alternate; }
        .kb-3 { animation: kb-3 34s ease-in-out infinite alternate; }
        .kb-4 { animation: kb-4 30s ease-in-out infinite alternate; }
        .kb-5 { animation: kb-5 38s ease-in-out infinite alternate; }
        .kb-6 { animation: kb-6 33s ease-in-out infinite alternate; }
        @media (prefers-reduced-motion: reduce) {
          .ps-photo-blur { animation: none; }
        }
        .ps-fade-in { animation: ps-fade ${FADE_MS}ms ease-in-out both; }
        @keyframes ps-fade {
          from { opacity: 0; }
          to { opacity: 1; }
        }
        .ps-shade {
          position: absolute; inset: 0;
          background: linear-gradient(to bottom,
            rgba(10, 10, 15, 0) 35%,
            rgba(10, 10, 15, 0.55) 65%,
            rgba(10, 10, 15, 0.92) 100%);
        }
        .ps-bottom {
          position: absolute; left: 0; right: 0; bottom: 0;
          display: grid;
          grid-template-columns: 1fr auto 1fr;
          align-items: end;
          gap: 0.6vh 1.2vh;
          padding: 1.8vh;
        }
        /* Name/description get the full card width (row 1); the source and
           category chips keep their center/right spots on their own row. */
        .ps-headline { grid-column: 1 / -1; min-width: 0; }
        .ps-name {
          font-size: 3.4vh; font-weight: 700; color: #fff; line-height: 1.15;
          text-shadow: 0 0.3vh 0.8vh rgba(0, 0, 0, 0.6);
          display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical;
          overflow: hidden;
        }
        .ps-drive {
          font-size: 1.9vh; color: rgba(255, 255, 255, 0.85);
          margin-top: 0.5vh;
          text-shadow: 0 0.2vh 0.5vh rgba(0, 0, 0, 0.6);
        }
        /* Description overlays the photo's bottom gradient (and fills the
           card for photoless activities). */
        .ps-desc {
          font-size: 1.7vh; line-height: 1.5;
          color: rgba(255, 255, 255, 0.8);
          text-shadow: 0 0.2vh 0.5vh rgba(0, 0, 0, 0.7);
          margin-top: 1vh;
          display: -webkit-box; -webkit-line-clamp: 3; -webkit-box-orient: vertical;
          overflow: hidden;
        }
        /* Short boxes: name + drive only */
        @container (max-height: 260px) {
          .ps-desc { display: none; }
        }
        .ps-source {
          grid-column: 2; grid-row: 2;
          justify-self: center;
          font-size: 1.3vh; color: rgba(255, 255, 255, 0.55);
          background: rgba(0, 0, 0, 0.45);
          padding: 0.4vh 1vh; border-radius: 2vh;
          white-space: nowrap;
        }
        .ps-source:empty { visibility: hidden; }
        .ps-chip {
          grid-column: 3; grid-row: 2;
          justify-self: end;
          font-size: 1.3vh; text-transform: uppercase; letter-spacing: 0.12em;
          font-weight: 600; white-space: nowrap;
          padding: 0.6vh 1.4vh; border-radius: 2vh;
          border: 1px solid transparent;
          backdrop-filter: blur(4px);
        }
        /* Narrow boxes; a tall pane half a screen wide has room for it all */
        @container (aspect-ratio < 1) and (max-width: 700px) {
          .ps-name { font-size: 2.6vh; }
          .ps-bottom { grid-template-columns: 1fr auto; }
          .ps-source { display: none; }
          .ps-chip { grid-column: 2; }
        }
      `}</style>
    </div>
  );
}
