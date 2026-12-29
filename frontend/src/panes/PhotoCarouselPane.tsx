/**
 * Photo carousel — cross-fading slideshow of photos taken near the current
 * location (ported from welcome.html's .photos-section). Advances every 12s
 * with a 1s opacity cross-fade; the next image is kept mounted (opacity 0)
 * so it preloads. A picture that does not load is skipped for a minute.
 * Feed: photos ({photos: [{url, title, source, ...}], location_name}).
 */

import { useEffect, useMemo, useState } from "react";
import { useBroken } from "../lib/useBroken";
import { useFeed } from "../lib/useFeed";

interface Photo {
  url?: string;
  title?: string;
  source?: string;
  lat?: number;
  lon?: number;
}

interface PhotosData {
  photos?: Photo[];
  location_name?: string;
}

const ADVANCE_MS = 12000;

export function PhotoCarouselPane() {
  const data = useFeed<PhotosData>("photos");
  const [index, setIndex] = useState(0);
  const [broken, markBroken] = useBroken();

  const photos = useMemo(
    () => (data?.photos ?? []).filter((p): p is Photo & { url: string } =>
      !!p.url && !broken.has(p.url),
    ),
    [data, broken],
  );
  const count = photos.length;

  useEffect(() => {
    if (count < 2) return;
    const timer = window.setInterval(() => setIndex((i) => i + 1), ADVANCE_MS);
    return () => clearInterval(timer);
  }, [count]);

  if (count === 0) {
    return (
      <div className="pane">
        <div className="pane-empty">Waiting for photos…</div>
      </div>
    );
  }

  const current = ((index % count) + count) % count;
  const prev = (current - 1 + count) % count;
  const next = (current + 1) % count;
  // Keep prev mounted so it can fade out, and next mounted so it preloads.
  const visible = new Set([prev, current, next]);
  const photo = photos[current];

  return (
    <div className="pane pane-borderless photo-carousel-pane">
      {photos.map((p, i) =>
        visible.has(i) ? (
          <img
            key={p.url}
            src={p.url}
            alt={p.title ?? ""}
            className={`pc-img${i === current ? " pc-active" : ""}`}
            onError={() => markBroken(p.url)}
          />
        ) : null,
      )}
      <div className="pc-overlay">
        {photo.title && <div className="pc-caption">{photo.title}</div>}
        <div className="pc-footer">
          {data?.location_name && <span className="pc-location">📍 {data.location_name}</span>}
          {photo.source && <span className="pc-source">📷 {photo.source}</span>}
        </div>
      </div>
      <style>{`
        .photo-carousel-pane { position: relative; border-radius: var(--radius);
                               overflow: hidden; background: rgba(0, 0, 0, 0.3); }
        .pc-img { position: absolute; inset: 0; width: 100%; height: 100%;
                  object-fit: cover; opacity: 0; transition: opacity 1s ease-in-out; }
        .pc-img.pc-active { opacity: 1; }
        .pc-overlay { position: absolute; left: 0; right: 0; bottom: 0;
                      padding: 3vh 1.5vh 1.2vh;
                      background: linear-gradient(transparent, rgba(0, 0, 0, 0.75)); }
        .pc-caption { font-size: 2.1vh; font-weight: 600; color: #fff;
                      white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
                      text-shadow: 0 1px 4px rgba(0, 0, 0, 0.6); }
        .pc-footer { display: flex; align-items: center; gap: 1.2vh; margin-top: 0.4vh;
                     font-size: 1.6vh; color: rgba(255, 255, 255, 0.85); }
        .pc-source { background: rgba(0, 0, 0, 0.45); padding: 0.2vh 0.9vh;
                     border-radius: 999px; }
      `}</style>
    </div>
  );
}
