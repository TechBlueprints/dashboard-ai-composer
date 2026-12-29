/**
 * Airstream banner — decorative full-bleed banner cycling slowly (30s)
 * through Airstream photos with a subtle dark gradient overlay and a
 * source-attribution chip. Ported from welcome.html's airstream banner;
 * like the legacy code it accepts photo objects or plain URL strings.
 * Feed: airstream-photos ({photos: [...]}).
 */

import { useEffect, useMemo, useState } from "react";
import { useBroken } from "../lib/useBroken";
import { useFeed } from "../lib/useFeed";

type RawPhoto =
  | string
  | { url?: string; title?: string; source?: string; video_url?: string }
  | null;

interface AirstreamPhotosData {
  photos?: RawPhoto[];
}

interface BannerPhoto {
  url: string;
  title?: string;
  source: string;
  videoUrl?: string;
}

const ADVANCE_MS = 30000;

function guessSource(url: string): string {
  if (url.includes("flickr")) return "flickr";
  if (url.includes("wikimedia")) return "wikimedia";
  if (url.includes("unsplash")) return "unsplash";
  return "unknown";
}

export function AirstreamBannerPane() {
  const data = useFeed<AirstreamPhotosData>("airstream-photos");
  const [index, setIndex] = useState(0);
  const [broken, markBroken] = useBroken();

  const photos = useMemo<BannerPhoto[]>(() => {
    const raw = data?.photos ?? [];
    const normalized: BannerPhoto[] = [];
    for (const p of raw) {
      // Legacy payloads may be plain URL strings; current API returns objects.
      const url = typeof p === "string" ? p : p?.url;
      if (!url || broken.has(url)) continue;
      const source =
        (typeof p === "object" && p?.source) || guessSource(url);
      normalized.push({
        url,
        title: typeof p === "object" ? p?.title : undefined,
        source,
        videoUrl: typeof p === "object" ? p?.video_url : undefined,
      });
    }
    return normalized;
  }, [data, broken]);
  const count = photos.length;

  useEffect(() => {
    if (count < 2) return;
    const timer = window.setInterval(() => setIndex((i) => i + 1), ADVANCE_MS);
    return () => clearInterval(timer);
  }, [count]);

  if (count === 0) {
    return (
      <div className="pane">
        <div className="pane-empty">Waiting for Airstream photos…</div>
      </div>
    );
  }

  const current = ((index % count) + count) % count;
  const prev = (current - 1 + count) % count;
  const next = (current + 1) % count;
  const visible = new Set([prev, current, next]);
  const photo = photos[current];

  return (
    <div className="pane pane-borderless airstream-banner-pane">
      {photos.map((p, i) => {
        if (!visible.has(i)) return null;
        // Play the clip only while it's the active slide; prev/next show the
        // still poster so a 3-up preload doesn't stream three videos at once.
        if (p.videoUrl && i === current) {
          return (
            <video
              key={`${p.url}-video`}
              src={p.videoUrl}
              poster={p.url}
              className="ab-img ab-active"
              muted
              autoPlay
              loop
              playsInline
              onError={() => markBroken(p.url)}
            />
          );
        }
        return (
          <img
            key={p.url}
            src={p.url}
            alt={p.title ?? "Airstream"}
            className={`ab-img${i === current ? " ab-active" : ""}`}
            onError={() => markBroken(p.url)}
          />
        );
      })}
      <div className="ab-shade" />
      <div className="ab-source">📷 {photo.source}</div>
      <style>{`
        .airstream-banner-pane { position: relative; border-radius: var(--radius);
                                 overflow: hidden; background: rgba(0, 0, 0, 0.3); }
        .ab-img { position: absolute; inset: 0; width: 100%; height: 100%;
                  object-fit: cover; opacity: 0; transition: opacity 1s ease-in-out; }
        .ab-img.ab-active { opacity: 1; }
        .ab-shade { position: absolute; inset: 0; pointer-events: none;
                    background: linear-gradient(rgba(0, 0, 0, 0.15),
                                                rgba(0, 0, 0, 0.45)); }
        .ab-source { position: absolute; right: 1.2vh; bottom: 1vh;
                     font-size: 1.4vh; color: rgba(255, 255, 255, 0.85);
                     background: rgba(0, 0, 0, 0.45); padding: 0.2vh 0.9vh;
                     border-radius: 999px; }
      `}</style>
    </div>
  );
}
